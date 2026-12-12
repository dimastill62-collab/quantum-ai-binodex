import unittest
from unittest.mock import patch

import app as app_module


class ReadOnlyExecutionTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def test_status_explicitly_disables_execution(self):
        with patch.object(app_module, "available_binary_pairs", return_value=([], [])):
            response = self.client.get("/api/status")

        self.assertEqual(response.status_code, 200)
        execution = response.get_json()["execution"]
        self.assertIs(execution["enabled"], False)
        self.assertEqual(execution["mode"], "read_only")

    def test_execution_remains_disabled_when_provider_is_unavailable(self):
        with patch.object(
            app_module, "available_binary_pairs",
            side_effect=RuntimeError("provider unavailable")
        ):
            response = self.client.get("/api/status")

        self.assertEqual(response.status_code, 200)
        self.assertIs(response.get_json()["execution"]["enabled"], False)

    def test_order_submission_endpoint_is_not_exposed(self):
        response = self.client.post(
            "/rpc/v1.Trading.BuyOption",
            json={"asset": 1, "kind": "unknown", "sum": 1}
        )
        self.assertEqual(response.status_code, 404)

    def test_no_trade_or_execution_routes_are_registered(self):
        paths = {rule.rule for rule in app_module.app.url_map.iter_rules()}
        self.assertNotIn("/api/trade", paths)
        self.assertNotIn("/api/execute", paths)
        self.assertNotIn("/rpc/v1.Trading.BuyOption", paths)

    def test_api_routes_are_read_only(self):
        for rule in app_module.app.url_map.iter_rules():
            if rule.rule.startswith("/api/"):
                unsafe_methods = set(rule.methods or ()) - {"GET", "HEAD", "OPTIONS"}
                self.assertFalse(
                    unsafe_methods,
                    f"API route {rule.rule} exposes write methods: {sorted(unsafe_methods)}"
                )


class CatalogParsingTests(unittest.TestCase):
    def test_malformed_catalog_rows_are_ignored(self):
        rows = [
            None,
            {"id": "not-an-id", "code": "OTC_BAD", "enabled": True,
             "profitability": {"binary": {"enabled": True}}},
            {"id": 12, "code": None, "enabled": True,
             "profitability": {"binary": {"enabled": True}}},
            {"id": 13, "code": "OTC_GOOD", "enabled": True,
             "profitability": {"binary": {"enabled": True}}},
            {"id": 14, "code": "OTC_BAD_MODE", "enabled": True,
             "profitability": "invalid"},
        ]
        with patch.object(app_module, "get_pairs", return_value=rows):
            _, available = app_module.available_binary_pairs()
        self.assertEqual([row["id"] for row in available], [13])

    def test_non_finite_or_invalid_payout_is_reported_as_zero(self):
        self.assertEqual(app_module.payout_percent(float("nan")), 0)
        self.assertEqual(app_module.payout_percent(float("inf")), 0)
        self.assertEqual(app_module.payout_percent("not-a-number"), 0)
        self.assertEqual(app_module.payout_percent(0.87), 87)


class AvailabilityCountTests(unittest.TestCase):
    def test_binary_and_turbo_counts_are_separate(self):
        assets = [
            {"profitability": {
                "binary": {"enabled": True},
                "turbo": {"enabled": True}
            }},
            {"profitability": {
                "binary": {"enabled": False},
                "turbo": {"enabled": "true"}
            }},
            {"profitability": {
                "binary": {"enabled": 1},
                "turbo": {"enabled": False}
            }},
        ]
        self.assertEqual(
            app_module.availability_counts(assets),
            {"otc_assets": 3, "binary_pairs": 2, "turbo_pairs": 2}
        )


class CandleSnapshotCacheTests(unittest.TestCase):
    def test_identical_candles_have_identical_fingerprints(self):
        bars = [
            {"time": 100, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": 200, "open": 1.5, "high": 2.5, "low": 1, "close": 2},
        ]
        self.assertEqual(
            app_module.candle_snapshot_signature(bars),
            app_module.candle_snapshot_signature([dict(row) for row in bars])
        )

    def test_internal_ohlc_revision_changes_fingerprint(self):
        bars = [
            {"time": 100, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": 200, "open": 1.5, "high": 2.5, "low": 1, "close": 2},
        ]
        revised = [dict(row) for row in bars]
        revised[0]["high"] = 2.1
        self.assertNotEqual(
            app_module.candle_snapshot_signature(bars),
            app_module.candle_snapshot_signature(revised)
        )

    def test_timestamp_revision_changes_fingerprint(self):
        bars = [{"time": 100, "open": 1, "high": 2, "low": 0.5, "close": 1.5}]
        revised = [dict(bars[0], time=101)]
        self.assertNotEqual(
            app_module.candle_snapshot_signature(bars),
            app_module.candle_snapshot_signature(revised)
        )


class CandleNormalizationTests(unittest.TestCase):
    def test_compact_rows_discards_non_finite_prices(self):
        payload = {"data": [
            {"time": 100, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": 200, "open": 1, "high": float("nan"), "low": 0.5, "close": 1.5},
            {"time": 300, "open": 1, "high": float("inf"), "low": 0.5, "close": 1.5},
        ]}
        self.assertEqual(
            app_module.compact_rows(payload),
            [{"time": 100, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}]
        )

    def test_compact_rows_discards_impossible_ohlc_ranges(self):
        payload = {"data": [
            {"time": 100, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": 200, "open": 2, "high": 1.5, "low": 0.5, "close": 1.2},
            {"time": 300, "open": 1, "high": 2, "low": 1.1, "close": 1.5},
        ]}
        self.assertEqual(
            app_module.compact_rows(payload),
            [{"time": 100, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5}]
        )


    def test_compact_rows_treats_naive_iso_timestamps_as_utc(self):
        payload = {"data": [
            {"time": "2026-12-12T12:00:00", "open": 1, "high": 2, "low": 0.5, "close": 1.5}
        ]}
        self.assertEqual(
            app_module.compact_rows(payload)[0]["time"],
            1797076800
        )

    def test_compact_rows_discards_invalid_timestamps(self):
        payload = {"data": [
            {"time": 0, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": -1, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": float("nan"), "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": 100, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
        ]}
        self.assertEqual([bar["time"] for bar in app_module.compact_rows(payload)], [100])



class BacktestMetricSemanticsTests(unittest.TestCase):
    def test_warmup_is_not_misreported_as_training_accuracy(self):
        metrics = app_module.backtest_segment_metadata(
            total_bars=900, validation_start=441, test_start=630
        )
        self.assertIsNone(metrics["train_accuracy"])
        self.assertEqual(metrics["warmup_bars"], 441)
        self.assertEqual(metrics["validation_bars"], 189)
        self.assertEqual(metrics["test_bars"], 270)


class ExpiryInputTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def test_expiry_parser_accepts_only_supported_integer_range(self):
        for value in ("1", "2", "3", "4", "5"):
            with self.subTest(value=value):
                self.assertEqual(app_module.parse_expiry(value), int(value))

    def test_expiry_parser_rejects_invalid_or_out_of_range_values(self):
        for value in ("", "0", "6", "-1", "1.5", "abc", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    app_module.parse_expiry(value)

    def test_signal_rejects_invalid_expiry_before_provider_request(self):
        for value in ("0", "6", "1.5", "abc"):
            with self.subTest(value=value):
                with patch.object(app_module, "fetch_candles") as fetch:
                    response = self.client.get(
                        "/api/signal?symbol=123&tf=1m&expiry=" + value
                    )
                self.assertEqual(response.status_code, 400)
                fetch.assert_not_called()

    def test_backtest_rejects_invalid_expiry_before_provider_request(self):
        for value in ("0", "6", "1.5", "abc"):
            with self.subTest(value=value):
                with patch.object(app_module, "fetch_candles") as fetch:
                    response = self.client.get(
                        "/api/backtest?symbol=123&tf=1m&expiry=" + value
                    )
                self.assertEqual(response.status_code, 400)
                fetch.assert_not_called()



class CatalogCacheTests(unittest.TestCase):
    def setUp(self):
        app_module.CATALOG_CACHE.update({"at": 0.0, "rows": None})

    def test_catalog_is_cached_for_short_ttl(self):
        payload = {"data": [{"id": 7, "code": "OTC_TEST"}]}
        with patch.object(app_module, "binarium_get", return_value=payload) as provider, \
             patch.object(app_module.time, "monotonic", side_effect=[100.0, 101.0]):
            first = app_module.get_pairs()
            second = app_module.get_pairs()
        self.assertEqual(first, second)
        provider.assert_called_once()

    def test_catalog_cache_returns_copies(self):
        app_module.CATALOG_CACHE.update({
            "at": app_module.time.monotonic(),
            "rows": [{"id": 7, "code": "OTC_TEST", "profitability": {"binary": {"enabled": True}}}]
        })
        first = app_module.get_pairs()
        first[0]["name"] = "mutated"
        first[0]["profitability"]["binary"]["enabled"] = False
        second = app_module.get_pairs()
        self.assertNotIn("name", second[0])
        self.assertIs(second[0]["profitability"]["binary"]["enabled"], True)


class ResponseSecurityHeaderTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def test_api_responses_have_security_and_no_store_headers(self):
        response = self.client.get("/health")
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(response.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        self.assertEqual(response.headers.get("Permissions-Policy"), "camera=(), microphone=(), geolocation=()")

    def test_api_responses_are_not_cached_by_browsers(self):
        with patch.object(app_module, "available_binary_pairs", return_value=([], [])):
            response = self.client.get("/api/status")
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")


class CandleLimitInputTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()

    def test_limit_parser_accepts_supported_range(self):
        self.assertEqual(app_module.parse_candle_limit("30"), 30)
        self.assertEqual(app_module.parse_candle_limit("300"), 300)
        self.assertEqual(app_module.parse_candle_limit("1000"), 1000)

    def test_limit_parser_rejects_invalid_values_without_provider_request(self):
        for value in ("0", "29", "1001", "1.5", "abc", ""):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    app_module.parse_candle_limit(value)
                with patch.object(app_module, "fetch_candles") as fetch:
                    response = self.client.get("/api/candles?symbol=123&limit=" + value)
                self.assertEqual(response.status_code, 400)
                fetch.assert_not_called()


class ClosedCandleFilterTests(unittest.TestCase):
    def test_only_fully_closed_candles_are_used(self):
        bars = [
            {"time": 100, "open": 1, "high": 2, "low": 0.5, "close": 1.5},
            {"time": 160, "open": 1.5, "high": 2, "low": 1, "close": 1.8},
            {"time": 220, "open": 1.8, "high": 2.2, "low": 1.7, "close": 2.0},
        ]
        self.assertEqual(
            [bar["time"] for bar in app_module.closed_candles(bars, "1m", now=220)],
            [100, 160]
        )

    def test_closed_candle_filter_rejects_unknown_timeframe(self):
        with self.assertRaises(ValueError):
            app_module.closed_candles([], "unknown", now=1000)


class OTCAssetGuardTests(unittest.TestCase):
    def setUp(self):
        app_module.app.config.update(TESTING=True)
        self.client = app_module.app.test_client()
        self.available = [{
            "id": 123,
            "code": "OTC_ALLOWED",
            "enabled": True,
            "profitability": {"binary": {"enabled": True}}
        }]

    def test_only_catalogued_otc_assets_reach_candle_provider(self):
        routes = (
            "/api/candles?symbol=999&limit=300",
            "/api/signal?symbol=999&tf=1m&expiry=1",
            "/api/backtest?symbol=999&tf=1m&expiry=1",
            "/api/backtest/batch?symbol=999&tf=1m",
        )
        with patch.object(app_module, "available_binary_pairs", return_value=(self.available, self.available)), \
             patch.object(app_module, "fetch_candles") as fetch:
            for path in routes:
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 400)
            fetch.assert_not_called()

    def test_catalogued_otc_asset_passes_symbol_validation(self):
        with patch.object(app_module, "available_binary_pairs", return_value=(self.available, self.available)):
            self.assertEqual(app_module.validate_otc_symbol("123"), "123")

    def test_non_numeric_symbol_is_rejected(self):
        with self.assertRaises(ValueError):
            app_module.validate_otc_symbol("OTC_ALLOWED")

if __name__ == "__main__":
    unittest.main()
