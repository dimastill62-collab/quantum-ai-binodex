import os
import time
import json
import threading
import requests
import websocket
from flask import Flask, jsonify, request, send_from_directory

app = Flask(__name__, static_folder="static")
BINARIUM_API = "https://api.binarium.com/api/v1"
TIMEFRAMES = {
    "15s": 15, "30s": 30, "1m": 60, "2m": 120, "5m": 300,
    "10m": 600, "15m": 900, "30m": 1800
}
BINARIUM_INTERVALS = {
    "15s": "15s", "30s": "30s", "1m": "1m", "2m": "2m",
    "5m": "5m", "10m": "10m", "15m": "15m", "30m": "30m"
}
SESSION = requests.Session()
SESSION.headers.update({
    "Accept": "application/json",
    "User-Agent": "QUANTUM-AI-Binarium/1.0",
    "Origin": "https://binarium.com",
    "Referer": "https://binarium.com/"
})

def binarium_get(path, params=None, timeout=25):
    response = SESSION.get(BINARIUM_API + path, params=params, timeout=timeout)
    if response.status_code >= 400:
        detail = (response.text or "").strip().replace("\\n", " ")[:700]
        app.logger.error(
            "Binarium API error status=%s path=%s params=%s body=%s",
            response.status_code, path, params, detail
        )
        error = requests.HTTPError(
            f"Binarium API HTTP {response.status_code}: {detail}",
            response=response
        )
        raise error
    payload = response.json()
    if isinstance(payload, dict) and payload.get("error"):
        raise RuntimeError(str(payload.get("error")))
    return payload

def get_pairs():
    """BinoDex symbols explicitly observed in the user's live browser session."""
    return [{
        "code": "USD/JPY-OTC",
        "name": "USD/JPY OTC",
        "symbol": "USD/JPY-OTC",
        "enabled": True,
        "id": "USD/JPY-OTC",
        "category": "OTC",
        "profitability": {"binary": {"enabled": True, "current": 0}, "turbo": {"enabled": False}}
    }]


def flag_is_true(value, default=False):
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)

def available_binary_pairs():
    pairs = get_pairs()
    return pairs, pairs

def public_symbol_rows(available):
    return [{
        "symbol": "USD/JPY-OTC",
        "name": "USD/JPY OTC",
        "label": "USD/JPY OTC",
        "category": "OTC",
        "isOTC": True,
        "mode": "binary",
        "payout": None,
        "binary_enabled": True,
        "turbo_enabled": False,
        "code": "USD/JPY-OTC"
    } for _ in available]


def compact_rows(payload):
    rows = payload.get("data", payload) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise RuntimeError("Binarium вернул неизвестный формат свечей.")
    result = []
    from datetime import datetime
    for row in rows:
        try:
            if not isinstance(row, dict):
                continue
            stamp = row.get("time", row.get("timestamp"))
            if isinstance(stamp, str):
                stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            else:
                stamp = float(stamp)
                if stamp > 100000000000:
                    stamp /= 1000
            result.append({
                "time": int(stamp), "open": float(row["open"]),
                "high": float(row["high"]), "low": float(row["low"]),
                "close": float(row["close"])
            })
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    result.sort(key=lambda candle: candle["time"])
    deduped = {}
    for candle in result:
        deduped[candle["time"]] = candle
    return list(deduped.values())

def aggregate_candles(candles, target_seconds):
    grouped = {}
    for candle in candles:
        bucket = candle["time"] - candle["time"] % target_seconds
        if bucket not in grouped:
            grouped[bucket] = {
                "time": bucket, "open": candle["open"], "high": candle["high"],
                "low": candle["low"], "close": candle["close"]
            }
        else:
            bar = grouped[bucket]
            bar["high"] = max(bar["high"], candle["high"])
            bar["low"] = min(bar["low"], candle["low"])
            bar["close"] = candle["close"]
    return [grouped[key] for key in sorted(grouped)]


CANDLE_CACHE = {}
# Remember the coarsest native detail required by each Binarium asset after
# receiving the provider's explicit "Quote detalization too high" response.
ASSET_MIN_INTERVAL = {}

# Cache completed batch backtests for the same closed-candle snapshot.
BATCH_BACKTEST_CACHE = {}



# BinoDex live graphic stream. Only the symbol observed in the user's browser
# session is advertised until additional symbols are confirmed from the broker.
BINODEX_WS_URL = os.getenv("BINODEX_WS_URL", "wss://api-coins.binodex.app/market/?EIO=4&transport=websocket")
LIVE_LOCK = threading.RLock()
LIVE_CANDLES = {}
LIVE_STATE = {
    "connected": False, "namespace_ready": False, "last_tick": None,
    "last_error": None, "desired_symbol": "USD/JPY-OTC",
    "desired_interval": "1m", "subscribed": None
}
LIVE_WS = None
LIVE_THREAD = None

def _binodex_base_symbol(symbol):
    value = str(symbol or "").strip()
    return value[:-4] if value.upper().endswith("-OTC") else value

def _binodex_send_subscription():
    with LIVE_LOCK:
        client = LIVE_WS
        ready = LIVE_STATE["namespace_ready"]
        symbol = LIVE_STATE["desired_symbol"]
        interval = LIVE_STATE["desired_interval"]
        if not client or not ready:
            return False
        key = (symbol, interval)
        if LIVE_STATE["subscribed"] == key:
            return True
        payload = ["graphic", {
            "method": "SUBSCRIBE",
            "symbol": _binodex_base_symbol(symbol),
            "interval": interval,
            "otc": True
        }]
        client.send("42/graphic," + json.dumps(payload, separators=(",", ":")))
        LIVE_STATE["subscribed"] = key
        app.logger.info("BinoDex SUBSCRIBE sent: %s %s OTC", symbol, interval)
        return True

def _binodex_on_open(ws):
    with LIVE_LOCK:
        LIVE_STATE["connected"] = True
        LIVE_STATE["namespace_ready"] = False
        LIVE_STATE["subscribed"] = None
        LIVE_STATE["last_error"] = None
    # Wait for the Engine.IO OPEN packet before connecting the Socket.IO namespace.

def _binodex_on_message(ws, message):
    if message.startswith("0{"):
        # Engine.IO v4 handshake received; now join the /graphic namespace.
        ws.send("40/graphic,")
        return
    if message == "2":
        ws.send("3")
        return
    if message.startswith("40/graphic"):
        with LIVE_LOCK:
            LIVE_STATE["namespace_ready"] = True
        _binodex_send_subscription()
        return
    if message.startswith("42/graphic,"):
        raw = message[len("42/graphic,"):]
        ack_id = ""
        while raw and raw[0].isdigit():
            ack_id += raw[0]
            raw = raw[1:]
        try:
            packet = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(packet, list) or not packet:
            return
        event = packet[0]
        if event == "time_ping":
            # Browser capture showed packet id 0 and an acknowledgement frame.
            if ack_id:
                try:
                    ws.send("43/graphic," + ack_id + "[" + str(int(time.time() * 1000)) + "]")
                except Exception:
                    pass
            return
        if len(packet) < 2:
            return
        payload = packet[1]
        if event != "graphic" or not isinstance(payload, dict):
            return
        try:
            symbol = str(payload["symbol"])
            stamp_ms = int(payload["timestamp"])
            price = float(payload["price"])
            if not (price > 0):
                return
        except (KeyError, TypeError, ValueError, OverflowError):
            return
        with LIVE_LOCK:
            if symbol.upper() != LIVE_STATE["desired_symbol"].upper():
                return
            interval = LIVE_STATE["desired_interval"]
            seconds = TIMEFRAMES.get(interval)
            if not seconds:
                return
            stamp = stamp_ms // 1000
            bucket = stamp - stamp % seconds
            key = (symbol, interval, bucket)
            bar = LIVE_CANDLES.get(key)
            if bar is None:
                LIVE_CANDLES[key] = {
                    "time": bucket, "open": price, "high": price,
                    "low": price, "close": price
                }
            else:
                bar["high"] = max(bar["high"], price)
                bar["low"] = min(bar["low"], price)
                bar["close"] = price
            LIVE_STATE["last_tick"] = {
                "symbol": symbol, "timestamp": stamp_ms, "price": price
            }
            if len(LIVE_CANDLES) > 5000:
                oldest = sorted(LIVE_CANDLES, key=lambda x: x[2])[:1000]
                for old_key in oldest:
                    LIVE_CANDLES.pop(old_key, None)

def _binodex_on_error(ws, error):
    with LIVE_LOCK:
        LIVE_STATE["last_error"] = str(error)[:400]
        LIVE_STATE["connected"] = False
        LIVE_STATE["namespace_ready"] = False
        LIVE_STATE["subscribed"] = None
    app.logger.warning("BinoDex WebSocket error: %s", error)

def _binodex_on_close(ws, status_code, message):
    with LIVE_LOCK:
        LIVE_STATE["connected"] = False
        LIVE_STATE["namespace_ready"] = False
        LIVE_STATE["subscribed"] = None
    app.logger.warning("BinoDex WebSocket closed: %s %s", status_code, message)

def _binodex_worker():
    global LIVE_WS
    while True:
        try:
            client = websocket.WebSocketApp(
                BINODEX_WS_URL,
                header=["Origin: https://binodex.app", "User-Agent: Mozilla/5.0"],
                on_open=_binodex_on_open,
                on_message=_binodex_on_message,
                on_error=_binodex_on_error,
                on_close=_binodex_on_close
            )
            with LIVE_LOCK:
                LIVE_WS = client
            client.run_forever(ping_interval=20, ping_timeout=10)
        except Exception as exc:
            with LIVE_LOCK:
                LIVE_STATE["last_error"] = str(exc)[:400]
                LIVE_STATE["connected"] = False
                LIVE_STATE["namespace_ready"] = False
                LIVE_STATE["subscribed"] = None
            app.logger.exception("BinoDex WebSocket worker failed")
        time.sleep(3)

def ensure_binodex_stream(symbol, timeframe):
    global LIVE_THREAD
    if timeframe not in TIMEFRAMES:
        raise ValueError("Неподдерживаемый таймфрейм BinoDex.")
    if str(symbol).upper() != "USD/JPY-OTC":
        raise ValueError("Пока подтверждён только USD/JPY-OTC из живого потока BinoDex.")
    with LIVE_LOCK:
        LIVE_STATE["desired_symbol"] = "USD/JPY-OTC"
        LIVE_STATE["desired_interval"] = timeframe
        if LIVE_STATE["subscribed"] != ("USD/JPY-OTC", timeframe):
            LIVE_STATE["subscribed"] = None
        if LIVE_THREAD is None or not LIVE_THREAD.is_alive():
            LIVE_THREAD = threading.Thread(target=_binodex_worker, daemon=True, name="binodex-market-stream")
            LIVE_THREAD.start()
    _binodex_send_subscription()

def fetch_candles(symbol, timeframe, limit=300, category=None):
    """Return OHLC bars aggregated from actual BinoDex graphic ticks."""
    ensure_binodex_stream(symbol, timeframe)
    with LIVE_LOCK:
        rows = [
            dict(bar) for (bar_symbol, bar_tf, _bucket), bar in LIVE_CANDLES.items()
            if bar_symbol.upper() == "USD/JPY-OTC" and bar_tf == timeframe
        ]
    rows.sort(key=lambda candle: candle["time"])
    return rows[-min(max(int(limit), 1), 1000):], timeframe


@app.get("/")
def index():
    return send_from_directory("static", "index.html")

@app.get("/health")
def health():
    return jsonify({"ok": True, "service": "QUANTUM AI BinoDex", "provider": "BinoDex live WebSocket"})

@app.get("/api/bootstrap")
def bootstrap():
    try:
        pairs, available = available_binary_pairs()
        ensure_binodex_stream("USD/JPY-OTC", "1m")
        with LIVE_LOCK:
            connected = bool(LIVE_STATE["connected"] and LIVE_STATE["namespace_ready"])
        return jsonify({
            "connected": connected,
            "venue_access": connected,
            "total_pairs": len(pairs),
            "otc_assets": len(available),
            "binary_pairs": len(available),
            "symbols": public_symbol_rows(available),
            "count": len(available),
            "source": "BinoDex live WebSocket",
            "message": "Подключаем живой поток BinoDex. Подтверждённый актив: USD/JPY OTC."
        })
    except Exception as exc:
        return jsonify({"connected": False, "error": str(exc), "message": str(exc)}), 503


@app.get("/api/live-status")
def live_status():
    with LIVE_LOCK:
        state = dict(LIVE_STATE)
        bars = sum(1 for (symbol, tf, _bucket) in LIVE_CANDLES
                   if symbol.upper() == state["desired_symbol"].upper()
                   and tf == state["desired_interval"])
    return jsonify({
        "provider": "BinoDex live WebSocket",
        "connected": bool(state["connected"] and state["namespace_ready"]),
        "namespace_ready": state["namespace_ready"],
        "symbol": state["desired_symbol"],
        "interval": state["desired_interval"],
        "last_tick": state["last_tick"],
        "candles": bars,
        "last_error": state["last_error"]
    })

@app.get("/api/status")
def status():
    result = {
        "service": "QUANTUM AI BinoDex",
        "provider": "BinoDex live WebSocket",
        "key_required": False
    }
    try:
        pairs, available = available_binary_pairs()
        result.update({
            "connected": True,
            "venue_access": True,
            "total_pairs": len(pairs),
            "binary_pairs": len(available),
            "message": f"Поток BinoDex настроен. Подтверждённый инструмент: USD/JPY OTC."
        })
    except Exception as exc:
        result.update({"connected": False, "venue_access": False, "message": str(exc)})
    return jsonify(result)


@app.get("/api/symbols")
def symbols():
    try:
        pairs, available = available_binary_pairs()
        return jsonify({
            "symbols": public_symbol_rows(available),
            "count": len(available),
            "source": "Binarium direct API"
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

@app.get("/api/candles")
def candles():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    category = request.args.get("category", "").strip() or None
    try:
        limit = min(max(int(request.args.get("limit", 300)), 30), 1000)
    except ValueError:
        return jsonify({"error": "Некорректный limit."}), 400
    if not symbol:
        return jsonify({"error": "Выберите подтверждённый инструмент BinoDex."}), 400
    try:
        bars, actual_tf = fetch_candles(symbol, tf, limit, category)
        if not bars:
            return jsonify({"error": "BinoDex пока не передал достаточно тиков для свечей этого таймфрейма."}), 502
        return jsonify({"candles": bars, "symbol": symbol, "timeframe": actual_tf, "requested_timeframe": tf, "count": len(bars), "source": "Binarium direct API"})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        return jsonify({"error": f"BinoDex stream error {code}. Проверьте доступность интервала для этого инструмента."}), 502
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502

def ema(values, period):
    if len(values) < period:
        return None
    alpha = 2 / (period + 1)
    value = sum(values[:period]) / period
    for price in values[period:]:
        value = price * alpha + value * (1 - alpha)
    return value

def rsi(values, period=14):
    if len(values) <= period:
        return None
    gains, losses = [], []
    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    return 50.0 if avg_gain == 0 and avg_loss == 0 else (100.0 if avg_loss == 0 else (0.0 if avg_gain == 0 else 100 - 100 / (1 + avg_gain / avg_loss)))

def candle_vote(bar, min_body_ratio=0.25):
    """Directional vote from a completed candle; ignore doji-like bodies."""
    spread = float(bar["high"]) - float(bar["low"])
    body = float(bar["close"]) - float(bar["open"])
    if spread <= 0 or abs(body) / spread < min_body_ratio:
        return 0
    return 1 if body > 0 else -1


def strategy_score(trend, momentum, rv, trend_weight=2, rsi_threshold=55,
                   rsi_weight=1, candle=0, candle_weight=0, entry_mode="continuation"):
    rsi_vote = 1 if rv is not None and rv > rsi_threshold else (
        -1 if rv is not None and rv < 100 - rsi_threshold else 0
    )
    if entry_mode == "pullback":
        momentum = -momentum
        rsi_vote = -rsi_vote
    return (trend_weight * trend + momentum + rsi_weight * rsi_vote
            + candle_weight * candle)


def strategy_direction(closes, fast, slow, momentum_period,
                       trend_weight=2, rsi_threshold=55, rsi_weight=1,
                       candle=0, candle_weight=0, entry_mode="continuation"):
    e_fast = ema(closes, fast)
    e_slow = ema(closes, slow)
    trend = 1 if e_fast > e_slow else (-1 if e_fast < e_slow else 0)
    momentum = 1 if closes[-1] > closes[-1 - momentum_period] else (-1 if closes[-1] < closes[-1 - momentum_period] else 0)
    rv = rsi(closes)
    score = strategy_score(trend, momentum, rv, trend_weight, rsi_threshold,
                            rsi_weight, candle, candle_weight, entry_mode)
    return (1 if score > 0 else (-1 if score < 0 else 0)), score, rv, e_fast, e_slow

def ema_series(values, period):
    """EMA values aligned to candle indices; None until the seed is available."""
    result = [None] * len(values)
    if len(values) < period:
        return result
    current = sum(values[:period]) / period
    result[period - 1] = current
    alpha = 2 / (period + 1)
    for i in range(period, len(values)):
        current = values[i] * alpha + current * (1 - alpha)
        result[i] = current
    return result


def rsi_series(values, period=14):
    """Wilder RSI aligned to candle indices."""
    result = [None] * len(values)
    if len(values) <= period:
        return result
    gains = [0.0] * len(values)
    losses = [0.0] * len(values)
    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains[i] = max(change, 0.0)
        losses[i] = max(-change, 0.0)
    avg_gain = sum(gains[1:period + 1]) / period
    avg_loss = sum(losses[1:period + 1]) / period
    result[period] = 50.0 if avg_gain == 0 and avg_loss == 0 else (100.0 if avg_loss == 0 else (0.0 if avg_gain == 0 else 100 - 100 / (1 + avg_gain / avg_loss)))
    for i in range(period + 1, len(values)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        result[i] = 50.0 if avg_gain == 0 and avg_loss == 0 else (100.0 if avg_loss == 0 else (0.0 if avg_gain == 0 else 100 - 100 / (1 + avg_gain / avg_loss)))
    return result


def adx_series(bars, period=14):
    """Wilder ADX aligned to candle indices; uses OHLC only from closed bars."""
    size = len(bars)
    result = [None] * size
    if size <= period * 2:
        return result
    tr = [0.0] * size
    plus_dm = [0.0] * size
    minus_dm = [0.0] * size
    for i in range(1, size):
        high, low = float(bars[i]["high"]), float(bars[i]["low"])
        prev_high, prev_low = float(bars[i - 1]["high"]), float(bars[i - 1]["low"])
        prev_close = float(bars[i - 1]["close"])
        tr[i] = max(high - low, abs(high - prev_close), abs(low - prev_close))
        up_move, down_move = high - prev_high, prev_low - low
        plus_dm[i] = up_move if up_move > down_move and up_move > 0 else 0.0
        minus_dm[i] = down_move if down_move > up_move and down_move > 0 else 0.0

    smooth_tr = sum(tr[1:period + 1])
    smooth_plus = sum(plus_dm[1:period + 1])
    smooth_minus = sum(minus_dm[1:period + 1])
    dx_values = [None] * size
    for i in range(period, size):
        if i > period:
            smooth_tr = smooth_tr - smooth_tr / period + tr[i]
            smooth_plus = smooth_plus - smooth_plus / period + plus_dm[i]
            smooth_minus = smooth_minus - smooth_minus / period + minus_dm[i]
        if smooth_tr <= 0:
            continue
        plus_di = 100.0 * smooth_plus / smooth_tr
        minus_di = 100.0 * smooth_minus / smooth_tr
        denominator = plus_di + minus_di
        dx_values[i] = 0.0 if denominator <= 0 else 100.0 * abs(plus_di - minus_di) / denominator

    first_adx_index = period * 2 - 1
    initial = [x for x in dx_values[period:first_adx_index + 1] if x is not None]
    if len(initial) < period:
        return result
    current = sum(initial) / len(initial)
    result[first_adx_index] = current
    for i in range(first_adx_index + 1, size):
        if dx_values[i] is not None:
            current = (current * (period - 1) + dx_values[i]) / period
            result[i] = current
    return result


def optimize_strategy(bars, expiry_bars=1, fast_mode=False):
    """Tune BUY and SELL independently on validation, then score each once on a
    chronologically later, untouched test segment.
    """
    closes = [float(x["close"]) for x in bars]
    if len(closes) < 120:
        raise ValueError(f"Для проверки стратегии нужно не менее 120 закрытых свечей; получено {len(closes)}.")

    test_start = max(90, int(len(closes) * 0.70))
    validation_start = max(60, int(test_start * (0.50 if fast_mode else 0.70)))
    if test_start - validation_start < 25 or len(closes) - test_start < 25:
        raise ValueError("Недостаточно свечей для раздельной проверки стратегии.")

    # The short walk-forward training windows contain fewer validation bars.
    # Lower only the inner candidate minimum there; the outer WF folds still
    # require >=5 trades each, and the final untouched holdout still requires
    # >=20 trades at >=80% accuracy.
    minimum_validation_trades = 9 if fast_mode else 30

    if fast_mode:
        # Broader but still bounded candidate grid for walk-forward folds.
        # This explores more than one EMA regime and score mix without
        # relaxing the outer 80% / minimum-sample qualification rules.
        # Broader candidate search for short WF training windows. The
        # untouched outer folds remain the gate against overfitting.
        fast_periods = (5, 7, 9, 12)
        slow_periods = (18, 26, 34)
        momentum_periods = (3, 5, 8)
        score_thresholds = (1, 2)
        score_variants = (
            (1, 50, 0, 0),
            (1, 55, 1, 0),
            (2, 55, 1, 1),
            (3, 60, 1, 1)
        )
    else:
        fast_periods = (5, 9, 12)
        slow_periods = (18, 26, 34)
        momentum_periods = (3, 5)
        score_thresholds = (1, 2)
        base_score_variants = ((1, 50, 0), (1, 55, 1), (2, 55, 1), (3, 60, 1))
        score_variants = tuple(
            (tw, rt, rw, cw)
            for tw, rt, rw in base_score_variants
            for cw in (0, 1)
        )
    adx_thresholds = (18, 24)
    min_gap_bps_values = (0.0, 3.0)

    emas = {p: ema_series(closes, p) for p in set(fast_periods + slow_periods)}
    rsis = rsi_series(closes)
    adxs = adx_series(bars, 14)
    candidates = {1: [], -1: []}

    for fast in fast_periods:
        for slow in slow_periods:
            if fast >= slow:
                continue
            fast_values, slow_values = emas[fast], emas[slow]
            for momentum_period in momentum_periods:
                warmup = max(slow + 2, momentum_period + 15, 29)
                # Calculate indicator state once per EMA/momentum combination.
                # The same rows are reused across every score/filter candidate.
                feature_rows = []
                for i in range(max(warmup, validation_start), test_start - expiry_bars):
                    rv, adx_value = rsis[i], adxs[i]
                    if rv is None or adx_value is None:
                        continue
                    gap_bps = abs(fast_values[i] - slow_values[i]) / max(abs(closes[i]), 1e-12) * 10000
                    trend = 1 if fast_values[i] > slow_values[i] else (-1 if fast_values[i] < slow_values[i] else 0)
                    momentum = 1 if closes[i] > closes[i - momentum_period] else (-1 if closes[i] < closes[i - momentum_period] else 0)
                    feature_rows.append((i, rv, adx_value, gap_bps, trend, momentum, candle_vote(bars[i]), closes[i + expiry_bars] - closes[i]))

                for trend_weight, rsi_threshold, rsi_weight, candle_weight in score_variants:
                    for min_adx in adx_thresholds:
                        for min_gap_bps in min_gap_bps_values:
                            for min_score in score_thresholds:
                                for selected_direction in (1, -1):
                                    for entry_mode in ("continuation", "pullback"):
                                        wins = losses = 0
                                        fold_wins = [0, 0, 0]
                                        fold_losses = [0, 0, 0]
                                        for row_index, rv, adx_value, gap_bps, trend, momentum, candle, delta in feature_rows:
                                            if adx_value < min_adx or gap_bps < min_gap_bps or trend != selected_direction:
                                                continue
                                            if entry_mode == "continuation" and momentum != selected_direction:
                                                continue
                                            if entry_mode == "pullback" and (momentum != -selected_direction or
                                                    (selected_direction > 0 and rv > 50) or
                                                    (selected_direction < 0 and rv < 50)):
                                                continue
                                            score = strategy_score(
                                                trend, momentum, rv, trend_weight, rsi_threshold,
                                                rsi_weight, candle, candle_weight, entry_mode
                                            )
                                            if abs(score) < min_score or score == 0:
                                                continue
                                            direction = 1 if score > 0 else -1
                                            if direction != selected_direction or delta == 0:
                                                continue
                                            fold_index = min(2, max(0, int((row_index - validation_start) * 3 / max(1, test_start - validation_start))))
                                            if (delta > 0 and direction > 0) or (delta < 0 and direction < 0):
                                                wins += 1
                                                fold_wins[fold_index] += 1
                                            else:
                                                losses += 1
                                                fold_losses[fold_index] += 1
                                        trades = wins + losses
                                        # Require meaningful observations in every chronological
                                        # validation slice; do not let an empty/weak slice disappear
                                        # from the stability score.
                                        fold_trades = [fold_wins[j] + fold_losses[j] for j in range(3)]
                                        minimum_fold_trades = 2 if fast_mode else 5
                                        if trades < minimum_validation_trades or any(n < minimum_fold_trades for n in fold_trades):
                                            continue
                                        p = wins / trades
                                        candidates[selected_direction].append({
                                            "entry_mode": entry_mode,
                                            "fast": fast, "slow": slow, "momentum": momentum_period,
                                            "trend_weight": trend_weight, "rsi_threshold": rsi_threshold,
                                            "rsi_weight": rsi_weight, "min_adx": min_adx,
                                            "min_score": min_score, "min_gap_bps": min_gap_bps, "candle_weight": candle_weight,
                                            "selected_direction": selected_direction,
                                            "validation_wins": wins, "validation_losses": losses,
                                            "validation_trades": trades, "validation_accuracy": p,
                                            "validation_lower_bound": wilson_lower_bound(wins, trades),
                                            "validation_fold_results": [
                                                {"trades": fold_wins[j] + fold_losses[j],
                                                 "accuracy": (round(fold_wins[j] / (fold_wins[j] + fold_losses[j]) * 100, 2)
                                                              if fold_wins[j] + fold_losses[j] else None)}
                                                for j in range(3)
                                            ],
                                            "validation_stability_floor": min(
                                                fold_wins[j] / fold_trades[j] for j in range(3)
                                            )
                                        })

    profiles = {}
    for selected_direction in (1, -1):
        pool = candidates[selected_direction]
        if not pool:
            continue
        # Prefer candidates that remain directionally consistent across
        # chronological validation subwindows, rather than a single lucky run.
        # The stability floor is a tie-break/penalty, never a qualification claim.
        best_validation = max(x["validation_lower_bound"] for x in pool)
        competitive = [x for x in pool if x["validation_lower_bound"] >= best_validation - 0.05]
        best = max(competitive, key=lambda x: (
            0.50 * x["validation_lower_bound"] + 0.50 * x["validation_stability_floor"],
            x["validation_lower_bound"], x["validation_accuracy"], x["validation_trades"]
        ))
        wins = losses = draws = 0
        for i in range(test_start, len(closes) - expiry_bars):
            rv, adx_value = rsis[i], adxs[i]
            if rv is None or adx_value is None or adx_value < best["min_adx"]:
                continue
            gap_bps = abs(emas[best["fast"]][i] - emas[best["slow"]][i]) / max(abs(closes[i]), 1e-12) * 10000
            if gap_bps < best["min_gap_bps"]:
                continue
            trend = 1 if emas[best["fast"]][i] > emas[best["slow"]][i] else (-1 if emas[best["fast"]][i] < emas[best["slow"]][i] else 0)
            momentum = 1 if closes[i] > closes[i - best["momentum"]] else (-1 if closes[i] < closes[i - best["momentum"]] else 0)
            mode = best.get("entry_mode", "continuation")
            if trend != selected_direction:
                continue
            if mode == "continuation" and momentum != selected_direction:
                continue
            if mode == "pullback" and (momentum != -selected_direction or
                    (selected_direction > 0 and rv > 50) or
                    (selected_direction < 0 and rv < 50)):
                continue
            score = strategy_score(
                trend, momentum, rv, best["trend_weight"], best["rsi_threshold"],
                best["rsi_weight"], candle_vote(bars[i]), best["candle_weight"], mode
            )
            if abs(score) < best["min_score"] or score == 0:
                continue
            direction = 1 if score > 0 else -1
            if direction != selected_direction:
                continue
            delta = closes[i + expiry_bars] - closes[i]
            if delta == 0:
                draws += 1
            elif (delta > 0 and direction > 0) or (delta < 0 and direction < 0):
                wins += 1
            else:
                losses += 1

        tested = wins + losses
        accuracy = wins / tested * 100 if tested else None
        best.update({
            "test_wins": wins, "test_losses": losses, "test_draws": draws,
            "test_trades": tested,
            "test_accuracy": round(accuracy, 2) if accuracy is not None else None,
            "test_confidence_floor": round(wilson_lower_bound(wins, tested) * 100, 2) if tested else None,
            "validation_accuracy": round(best["validation_accuracy"] * 100, 2),
            "validation_confidence_floor": round(best["validation_lower_bound"] * 100, 2),
            "train_accuracy": round(best["validation_accuracy"] * 100, 2),
            "minimum_validation_trades": minimum_validation_trades,
            "required_accuracy": 80, "minimum_test_trades": 20,
            "expiry_bars": expiry_bars, "minimum_score": best["min_score"],
            "minimum_adx": best["min_adx"],
            "selected_direction_label": "BUY" if selected_direction > 0 else "SELL",
            "qualified": bool(
                tested >= 20 and accuracy is not None and accuracy >= 80
                and wilson_lower_bound(wins, tested) * 100 >= 80
            )
        })
        profiles[selected_direction] = best

    if not profiles:
        raise ValueError(f"Недостаточно {minimum_validation_trades} сделок выбранного направления на валидационном отрезке.")

    eligible = [p for p in profiles.values() if p["qualified"]]
    primary = max(eligible or list(profiles.values()), key=lambda x: (
        x["validation_confidence_floor"], x["validation_accuracy"], x["validation_trades"]
    ))
    primary = dict(primary)
    primary["direction_profiles"] = {
        ("BUY" if side > 0 else "SELL"): dict(profile)
        for side, profile in profiles.items()
    }
    buy = profiles.get(1)
    sell = profiles.get(-1)
    primary.update({
        "buy_wins": buy["test_wins"] if buy else 0,
        "buy_losses": buy["test_losses"] if buy else 0,
        "buy_trades": buy["test_trades"] if buy else 0,
        "buy_accuracy": buy["test_accuracy"] if buy else None,
        "sell_wins": sell["test_wins"] if sell else 0,
        "sell_losses": sell["test_losses"] if sell else 0,
        "sell_trades": sell["test_trades"] if sell else 0,
        "sell_accuracy": sell["test_accuracy"] if sell else None,
        "test_wins": primary["test_wins"],
        "test_losses": primary["test_losses"],
        "test_draws": primary["test_draws"],
        "test_trades": primary["test_trades"],
        "test_accuracy": primary["test_accuracy"],
        "qualified": any(p["qualified"] for p in profiles.values()),
        "selected_direction_label": primary["selected_direction_label"],
        "test_start_index": test_start,
        "validation_start_index": validation_start
    })
    return closes, primary

def wilson_lower_bound(wins, total, z=1.96):
    """95% Wilson lower confidence bound for a measured hit rate."""
    if total <= 0:
        return None
    p = wins / total
    denom = 1 + z * z / total
    center = p + z * z / (2 * total)
    margin = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5)
    return max(0.0, (center - margin) / denom)



WALK_FORWARD_CACHE = {}


def walk_forward_validate(bars, expiry_bars=1):
    """Three expanding-window, strictly forward tests; every fold must clear 80%."""
    if len(bars) < 400:
        reason = f"Недостаточно истории для walk-forward: нужно 400 закрытых свечей, получено {len(bars)}."
        return {
            side: {"wins": 0, "losses": 0, "trades": 0, "accuracy": None,
                   "folds_passed": 0, "folds_total": 3, "qualified": False,
                   "fold_results": [
                       {"fold": n, "trades": 0, "wins": 0, "losses": 0,
                        "accuracy": None, "passed": False,
                        "training_status": "not_run", "training_error": reason}
                       for n in (1, 2, 3)
                   ]}
            for side in ("BUY", "SELL")
        }

    cache_key = (len(bars), bars[0]["time"], bars[-1]["time"],
                 bars[-1]["close"], expiry_bars)
    cached = WALK_FORWARD_CACHE.get(cache_key)
    now_mono = time.monotonic()
    if cached and now_mono - cached[0] < 300:
        return cached[1]

    closes = [float(x["close"]) for x in bars]
    emas = {p: ema_series(closes, p) for p in (5, 9, 12, 18, 26, 34)}
    rsis = rsi_series(closes)
    adxs = adx_series(bars, 14)
    totals = {
        "BUY": {"wins": 0, "losses": 0, "folds_passed": 0, "fold_results": []},
        "SELL": {"wins": 0, "losses": 0, "folds_passed": 0, "fold_results": []}
    }

    # Keep the final 30% completely untouched for the separate holdout test
    # performed by optimize_strategy/analyze_direction.
    fold_specs = ((0.40, 0.50), (0.50, 0.60), (0.60, 0.70))
    for fold_number, (train_fraction, end_fraction) in enumerate(fold_specs, 1):
        train_end = int(len(bars) * train_fraction)
        fold_end = min(int(len(bars) * end_fraction), len(bars))
        training_error = None
        try:
            _, trained_profile = optimize_strategy(bars[:train_end], expiry_bars, fast_mode=True)
            trained_sides = trained_profile.get("direction_profiles", {})
            training_status = "trained" if trained_sides else "no_direction_candidates"
        except ValueError as exc:
            trained_sides = {}
            training_error = str(exc)
            training_status = "training_rejected"

        for side_name in ("BUY", "SELL"):
            profile = trained_sides.get(side_name)
            wins = losses = 0
            if profile:
                side = 1 if side_name == "BUY" else -1
                fast_values = emas[profile["fast"]]
                slow_values = emas[profile["slow"]]
                for i in range(train_end, max(train_end, fold_end - expiry_bars)):
                    rv, adx_value = rsis[i], adxs[i]
                    if rv is None or adx_value is None or adx_value < profile["min_adx"]:
                        continue
                    gap_bps = abs(fast_values[i] - slow_values[i]) / max(abs(closes[i]), 1e-12) * 10000
                    if gap_bps < profile["min_gap_bps"]:
                        continue
                    trend = 1 if fast_values[i] > slow_values[i] else (-1 if fast_values[i] < slow_values[i] else 0)
                    momentum = 1 if closes[i] > closes[i - profile["momentum"]] else (-1 if closes[i] < closes[i - profile["momentum"]] else 0)
                    mode = profile.get("entry_mode", "continuation")
                    if trend != side:
                        continue
                    if mode == "continuation" and momentum != side:
                        continue
                    if mode == "pullback" and (momentum != -side or
                            (side > 0 and rv > 50) or (side < 0 and rv < 50)):
                        continue
                    score = strategy_score(
                        trend, momentum, rv, profile["trend_weight"],
                        profile["rsi_threshold"], profile["rsi_weight"],
                        candle_vote(bars[i]), profile["candle_weight"], mode
                    )
                    if abs(score) < profile["min_score"] or score == 0:
                        continue
                    direction = 1 if score > 0 else -1
                    if direction != side:
                        continue
                    delta = closes[i + expiry_bars] - closes[i]
                    if delta == 0:
                        continue
                    if (delta > 0 and direction > 0) or (delta < 0 and direction < 0):
                        wins += 1
                    else:
                        losses += 1

            trades = wins + losses
            accuracy = wins / trades * 100 if trades else None
            fold_passed = bool(trades >= 5 and accuracy is not None and accuracy >= 80)
            item = totals[side_name]
            item["wins"] += wins
            item["losses"] += losses
            item["folds_passed"] += int(fold_passed)
            item["fold_results"].append({
                "fold": fold_number, "trades": trades,
                "wins": wins, "losses": losses,
                "accuracy": round(accuracy, 2) if accuracy is not None else None,
                "passed": fold_passed,
                "training_status": training_status,
                "training_error": training_error,
                "train_bars": train_end,
                "test_bars": max(0, fold_end - train_end)
            })

    results = {}
    for side_name, item in totals.items():
        trades = item["wins"] + item["losses"]
        accuracy = item["wins"] / trades * 100 if trades else None
        item.update({
            "trades": trades,
            "accuracy": round(accuracy, 2) if accuracy is not None else None,
            "confidence_floor": round(wilson_lower_bound(item["wins"], trades) * 100, 2) if trades else None,
            "folds_total": 3,
            "qualified": bool(
                trades >= 20 and accuracy is not None and accuracy >= 80
                and wilson_lower_bound(item["wins"], trades) * 100 >= 80
                and item["folds_passed"] == 3
            )
        })
        results[side_name] = item

    if len(WALK_FORWARD_CACHE) > 500:
        WALK_FORWARD_CACHE.clear()
    WALK_FORWARD_CACHE[cache_key] = (now_mono, results)
    return results


def analyze_direction(bars, expiry_bars=1):
    closes, profile = optimize_strategy(bars, expiry_bars)
    current_adx = adx_series(bars, 14)[-1]
    direction_profiles = profile.get("direction_profiles", {})
    walk_forward = walk_forward_validate(bars, expiry_bars)
    for side_name, side_profile in direction_profiles.items():
        wf = walk_forward.get(side_name, {})
        side_profile["walk_forward_accuracy"] = wf.get("accuracy")
        side_profile["walk_forward_confidence_floor"] = wf.get("confidence_floor")
        side_profile["walk_forward_trades"] = wf.get("trades", 0)
        side_profile["walk_forward_folds_passed"] = wf.get("folds_passed", 0)
        side_profile["walk_forward_folds_total"] = wf.get("folds_total", 3)
        side_profile["walk_forward_fold_results"] = wf.get("fold_results", [])
        side_profile["qualified"] = bool(side_profile["qualified"] and wf.get("qualified"))
    evaluated = []
    for side_name, side_profile in direction_profiles.items():
        direction, score, rv, e_fast, e_slow = strategy_direction(
            closes, side_profile["fast"], side_profile["slow"], side_profile["momentum"],
            side_profile["trend_weight"], side_profile["rsi_threshold"],
            side_profile["rsi_weight"], candle_vote(bars[-1]), side_profile["candle_weight"],
            side_profile.get("entry_mode", "continuation")
        )
        side = 1 if side_name == "BUY" else -1
        live_trend = 1 if e_fast > e_slow else (-1 if e_fast < e_slow else 0)
        live_momentum = 1 if closes[-1] > closes[-1 - side_profile["momentum"]] else (-1 if closes[-1] < closes[-1 - side_profile["momentum"]] else 0)
        entry_mode = side_profile.get("entry_mode", "continuation")
        momentum_matches = (
            live_momentum == side if entry_mode == "continuation"
            else live_momentum == -side and rv is not None and
                 ((side > 0 and rv <= 50) or (side < 0 and rv >= 50))
        )
        setup = (
            direction == side and live_trend == side and momentum_matches
            and abs(score) >= side_profile["min_score"]
            and current_adx is not None and current_adx >= side_profile["min_adx"]
            and abs(e_fast - e_slow) / max(abs(closes[-1]), 1e-12) * 10000 >= side_profile["min_gap_bps"]
        )
        evaluated.append((side_profile, side_name, direction, score, rv, e_fast, e_slow, setup))

    qualified_setups = [
        item for item in evaluated
        if item[0]["qualified"] and item[7]
    ]
    # If both directions qualify, prefer the profile with the stronger
    # conservative evidence across the untouched holdout and walk-forward
    # folds. This avoids an implicit BUY-first bias from dictionary order.
    def setup_quality(item):
        profile, _side_name, _direction, score, _rv, _fast, _slow, _setup = item
        test_floor = profile.get("test_confidence_floor")
        wf_floor = profile.get("walk_forward_confidence_floor")
        evidence = [
            float(value) for value in (test_floor, wf_floor)
            if value is not None
        ]
        conservative_floor = min(evidence) if evidence else 0.0
        return (
            conservative_floor,
            min(int(profile.get("test_trades", 0)),
                int(profile.get("walk_forward_trades", 0))),
            abs(float(score))
        )
    chosen = max(qualified_setups, key=setup_quality) if qualified_setups else None
    if chosen:
        p, side_name, direction, score, rv, e_fast, e_slow, _ = chosen
        return {
            "direction": side_name, "selected_direction": side_name,
            "status": "QUALIFIED", "required_accuracy": 80,
            "minimum_score": p["min_score"], "score": score,
            "max_score": p["trend_weight"] + 1 + p["rsi_weight"] + p["candle_weight"],
            "strength": round(abs(score) / (p["trend_weight"] + 1 + p["rsi_weight"] + p["candle_weight"]) * 100),
            "strength_label": "Сильный" if abs(score) >= 3 else "Умеренный",
            "price": closes[-1], "rsi": round(rv, 2) if rv is not None else None,
            "adx": round(current_adx, 2) if current_adx is not None else None,
            "ema9": round(ema(closes, 9), 8), "ema21": round(ema(closes, 21), 8),
            "ema_fast": round(e_fast, 8), "ema_slow": round(e_slow, 8),
            "strategy": {"ema_fast": p["fast"], "ema_slow": p["slow"],
                         "momentum_period": p["momentum"], "trend_weight": p["trend_weight"],
                         "rsi_threshold": p["rsi_threshold"], "rsi_weight": p["rsi_weight"],
                         "candle_weight": p["candle_weight"], "minimum_adx": p["min_adx"], "minimum_ema_gap_bps": p["min_gap_bps"]},
            "train_accuracy": p["train_accuracy"],
            "test_accuracy": p["test_accuracy"],
            "test_confidence_floor": p["test_confidence_floor"],
            "test_trades": p["test_trades"], "test_wins": p["test_wins"],
            "test_losses": p["test_losses"], "test_draws": p["test_draws"],
            "walk_forward_accuracy": p.get("walk_forward_accuracy"),
            "walk_forward_trades": p.get("walk_forward_trades", 0),
            "walk_forward_folds_passed": p.get("walk_forward_folds_passed", 0),
            "walk_forward_folds_total": p.get("walk_forward_folds_total", 3),
            "walk_forward_fold_results": p.get("walk_forward_fold_results", []),
            "buy_accuracy": profile["buy_accuracy"], "buy_trades": profile["buy_trades"],
            "sell_accuracy": profile["sell_accuracy"], "sell_trades": profile["sell_trades"]
        }

    p = profile
    primary_eval = next((x for x in evaluated if x[1] == p["selected_direction_label"]), None)
    if primary_eval:
        _, _, direction, score, rv, e_fast, e_slow, _ = primary_eval
    else:
        direction, score, rv, e_fast, e_slow = strategy_direction(
            closes, p["fast"], p["slow"], p["momentum"], p["trend_weight"],
            p["rsi_threshold"], p["rsi_weight"], candle_vote(bars[-1]), p["candle_weight"]
        )
    return {
        "direction": None, "status": "NO_80_PERCENT_SETUP",
        "message": "Сигнал скрыт: ни одно из независимо проверенных направлений не прошло порог 80% и 20 сделок либо текущие условия не совпали с подтверждённым профилем.",
        "required_accuracy": 80, "minimum_score": p["min_score"],
        "test_accuracy": p["test_accuracy"], "test_trades": p["test_trades"],
        "test_wins": p["test_wins"], "test_losses": p["test_losses"],
        "walk_forward_accuracy": p.get("walk_forward_accuracy"),
        "walk_forward_trades": p.get("walk_forward_trades", 0),
        "walk_forward_folds_passed": p.get("walk_forward_folds_passed", 0),
        "walk_forward_folds_total": p.get("walk_forward_folds_total", 3),
        "walk_forward_fold_results": p.get("walk_forward_fold_results", []),
        "train_accuracy": p["train_accuracy"],
        "buy_accuracy": p["buy_accuracy"], "buy_trades": p["buy_trades"],
        "sell_accuracy": p["sell_accuracy"], "sell_trades": p["sell_trades"],
        "selected_direction": p["selected_direction_label"],
        "price": closes[-1], "rsi": round(rv, 2) if rv is not None else None,
        "adx": round(current_adx, 2) if current_adx is not None else None,
        "strategy": {"ema_fast": p["fast"], "ema_slow": p["slow"],
                     "momentum_period": p["momentum"], "trend_weight": p["trend_weight"],
                     "rsi_threshold": p["rsi_threshold"], "rsi_weight": p["rsi_weight"],
                     "candle_weight": p["candle_weight"], "minimum_adx": p["min_adx"], "minimum_ema_gap_bps": p["min_gap_bps"]}
    }

@app.get("/api/signal")
def signal():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    category = request.args.get("category", "").strip() or None
    if tf not in TIMEFRAMES:
        return jsonify({"error": "Неподдерживаемый таймфрейм."}), 400
    if not symbol:
        return jsonify({"error": "Выберите инструмент."}), 400
    try:
        bars, actual_tf = fetch_candles(symbol, tf, 900, category)
        seconds = TIMEFRAMES[actual_tf]
        now = int(time.time())
        closed_bars = [bar for bar in bars if int(bar["time"]) + seconds <= now]
        try:
            expiry_bars = min(max(int(request.args.get("expiry", "1")), 1), 5)
        except ValueError:
            return jsonify({"error": "Некорректная экспирация."}), 400
        analysis = analyze_direction(closed_bars, expiry_bars)
        analysis["expiry_bars"] = expiry_bars
        analysis.update({
            "symbol": symbol, "timeframe": actual_tf, "requested_timeframe": tf, "bars_used": len(closed_bars),
            "source": "Binarium direct API",
            "note": "Стратегия автоматически подобрана на обучающей части истории. Точность показана на отдельном хронологическом тестовом отрезке; это не гарантия будущих сделок.",
            "candles": closed_bars
        })
        return jsonify(analysis)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        detail = str(exc)[:700]
        app.logger.error("Binarium candles request failed: %s", detail)
        return jsonify({"error": detail, "provider_status": code}), 502
    except Exception as exc:
        app.logger.exception("Binarium signal calculation failed: symbol=%s timeframe=%s", symbol, tf)
        return jsonify({"error": str(exc)}), 502


def select_validated_direction(profile, walk_forward_results):
    """Select BUY or SELL only after checking each side against its own WF folds."""
    enriched = {}
    for side_name, side_profile in profile.get("direction_profiles", {}).items():
        side = dict(side_profile)
        wf = walk_forward_results.get(side_name, {})
        side["walk_forward_accuracy"] = wf.get("accuracy")
        side["walk_forward_confidence_floor"] = wf.get("confidence_floor")
        side["walk_forward_trades"] = wf.get("trades", 0)
        side["walk_forward_folds_passed"] = wf.get("folds_passed", 0)
        side["walk_forward_folds_total"] = wf.get("folds_total", 3)
        side["walk_forward_fold_results"] = wf.get("fold_results", [])
        side["qualified"] = bool(side.get("qualified") and wf.get("qualified"))
        enriched[side_name] = side

    if not enriched:
        return profile

    eligible = [side for side in enriched.values() if side.get("qualified")]

    def evidence_quality(side):
        floors = [
            float(value) for value in (
                side.get("test_confidence_floor"),
                side.get("walk_forward_confidence_floor")
            ) if value is not None
        ]
        conservative_floor = min(floors) if floors else 0.0
        test_trades = int(side.get("test_trades", 0))
        wf_trades = int(side.get("walk_forward_trades", 0))
        return (
            conservative_floor,
            min(test_trades, wf_trades),
            float(side.get("validation_confidence_floor") or 0.0),
            float(side.get("test_accuracy") or 0.0)
        )

    selected = max(eligible or list(enriched.values()), key=evidence_quality)
    result = dict(profile)
    # Copy the chosen side's metrics to the top-level result while retaining
    # aggregate BUY/SELL diagnostics and both fully evaluated side profiles.
    side_fields = (
        "selected_direction_label", "entry_mode", "fast", "slow", "momentum",
        "trend_weight", "rsi_threshold", "rsi_weight", "min_adx", "min_score",
        "min_gap_bps", "candle_weight", "validation_wins", "validation_losses",
        "validation_trades", "validation_accuracy", "validation_lower_bound",
        "validation_confidence_floor", "train_accuracy", "minimum_validation_trades",
        "test_wins", "test_losses", "test_draws", "test_trades", "test_accuracy",
        "test_confidence_floor", "required_accuracy", "minimum_test_trades",
        "expiry_bars", "minimum_score", "minimum_adx", "test_start_index",
        "validation_start_index", "walk_forward_accuracy",
        "walk_forward_confidence_floor", "walk_forward_trades",
        "walk_forward_folds_passed", "walk_forward_folds_total",
        "walk_forward_fold_results", "qualified"
    )
    for field in side_fields:
        if field in selected:
            result[field] = selected[field]
    result["direction_profiles"] = enriched
    result["qualified"] = bool(selected.get("qualified"))
    return result

@app.get("/api/backtest/batch")
def backtest_batch():
    """Run all supported expiries for one asset after fetching its candle history once."""
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    category = request.args.get("category", "").strip() or None
    if tf not in TIMEFRAMES:
        return jsonify({"error": "Неподдерживаемый таймфрейм."}), 400
    if not symbol:
        return jsonify({"error": "Выберите инструмент."}), 400
    try:
        bars, actual_tf = fetch_candles(symbol, tf, 900, category)
        seconds = TIMEFRAMES[actual_tf]
        now = int(time.time())
        closed_bars = [bar for bar in bars if int(bar["time"]) + seconds <= now]
        snapshot = (
            symbol, actual_tf, category, len(closed_bars),
            closed_bars[-1]["time"] if closed_bars else None,
            closed_bars[-1]["close"] if closed_bars else None
        )
        cached = BATCH_BACKTEST_CACHE.get(snapshot)
        if cached and now - cached[0] < seconds:
            return jsonify(cached[1])
        results = []
        for expiry_bars in (1, 2, 3, 5):
            try:
                _, profile = optimize_strategy(closed_bars, expiry_bars)
                wf_results = walk_forward_validate(closed_bars, expiry_bars)
                profile = select_validated_direction(profile, wf_results)
                selected_wf = wf_results.get(profile["selected_direction_label"], {})
                results.append({
                    "symbol": symbol, "timeframe": actual_tf, "requested_timeframe": tf, "expiry_bars": expiry_bars,
                    "wins": profile["test_wins"], "losses": profile["test_losses"],
                    "draws": profile["test_draws"], "trades": profile["test_trades"],
                    "buy_wins": profile["buy_wins"], "buy_losses": profile["buy_losses"],
                    "buy_trades": profile["buy_trades"], "buy_accuracy": profile["buy_accuracy"],
                    "sell_wins": profile["sell_wins"], "sell_losses": profile["sell_losses"],
                    "sell_trades": profile["sell_trades"], "sell_accuracy": profile["sell_accuracy"],
                    "accuracy": profile["test_accuracy"],
                    "test_confidence_floor": profile["test_confidence_floor"],
                    "required_accuracy": 80, "minimum_test_trades": 20,
                    "minimum_score": profile["min_score"],
                    "selected_direction": profile["selected_direction_label"],
                    "qualified": profile["qualified"],
                    "walk_forward_accuracy": selected_wf.get("accuracy"),
                    "walk_forward_trades": selected_wf.get("trades", 0),
                    "walk_forward_folds_passed": selected_wf.get("folds_passed", 0),
                    "walk_forward_folds_total": selected_wf.get("folds_total", 3),
                    "walk_forward_fold_results": selected_wf.get("fold_results", []),
                    "train_accuracy": profile["train_accuracy"],
                    "validation_accuracy": profile["validation_accuracy"],
                    "validation_trades": profile["validation_trades"],
                    "minimum_validation_trades": profile["minimum_validation_trades"],
                    "validation_confidence_floor": profile["validation_confidence_floor"],
                    "bars_used": len(closed_bars),
                    "strategy": {"ema_fast": profile["fast"], "ema_slow": profile["slow"],
                                 "momentum_period": profile["momentum"], "candle_weight": profile["candle_weight"],
                                 "minimum_adx": profile["min_adx"], "minimum_ema_gap_bps": profile["min_gap_bps"]},
                    "method": "chronological train/validation/final-test split; direction selected on validation; close-to-close direction after expiry bars",
                    "source": "Binarium direct API"
                })
            except ValueError as exc:
                message = str(exc)
                results.append({
                    "symbol": symbol, "timeframe": actual_tf, "requested_timeframe": tf, "expiry_bars": expiry_bars,
                    "skipped": ("Недостаточно" in message),
                    "error": message
                })
        payload = {"symbol": symbol, "timeframe": actual_tf, "requested_timeframe": tf, "bars_used": len(closed_bars), "results": results}
        BATCH_BACKTEST_CACHE[snapshot] = (now, payload)
        if len(BATCH_BACKTEST_CACHE) > 500:
            cutoff = now - max(TIMEFRAMES.values())
            for key, value in list(BATCH_BACKTEST_CACHE.items()):
                if value[0] < cutoff:
                    BATCH_BACKTEST_CACHE.pop(key, None)
        return jsonify(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        detail = str(exc)[:700]
        app.logger.error("BinoDex signal stream request failed: %s", detail)
        return jsonify({"error": detail, "provider_status": code}), 502
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502


@app.get("/api/backtest")
def backtest():
    symbol = request.args.get("symbol", "").strip()
    tf = request.args.get("tf", "1m")
    category = request.args.get("category", "").strip() or None
    if tf not in TIMEFRAMES:
        return jsonify({"error": "Неподдерживаемый таймфрейм."}), 400
    if not symbol:
        return jsonify({"error": "Выберите инструмент."}), 400
    try:
        bars, actual_tf = fetch_candles(symbol, tf, 900, category)
        seconds = TIMEFRAMES[actual_tf]
        now = int(time.time())
        closed_bars = [bar for bar in bars if int(bar["time"]) + seconds <= now]
        try:
            expiry_bars = min(max(int(request.args.get("expiry", "1")), 1), 5)
        except ValueError:
            return jsonify({"error": "Некорректная экспирация."}), 400
        _, profile = optimize_strategy(closed_bars, expiry_bars)
        wf_results = walk_forward_validate(closed_bars, expiry_bars)
        profile = select_validated_direction(profile, wf_results)
        selected_wf = wf_results.get(profile["selected_direction_label"], {})
        return jsonify({
            "symbol": symbol, "timeframe": actual_tf, "requested_timeframe": tf, "expiry_bars": expiry_bars,
            "wins": profile["test_wins"], "losses": profile["test_losses"],
            "draws": profile["test_draws"], "trades": profile["test_trades"],
            "buy_wins": profile["buy_wins"], "buy_losses": profile["buy_losses"],
            "buy_trades": profile["buy_trades"], "buy_accuracy": profile["buy_accuracy"],
            "sell_wins": profile["sell_wins"], "sell_losses": profile["sell_losses"],
            "sell_trades": profile["sell_trades"], "sell_accuracy": profile["sell_accuracy"],
            "accuracy": profile["test_accuracy"],
            "test_confidence_floor": profile["test_confidence_floor"],
            "required_accuracy": 80,
            "minimum_test_trades": 20,
            "minimum_score": profile["min_score"],
            "selected_direction": profile["selected_direction_label"],
            "qualified": profile["qualified"],
            "walk_forward_accuracy": selected_wf.get("accuracy"),
            "walk_forward_trades": selected_wf.get("trades", 0),
            "walk_forward_folds_passed": selected_wf.get("folds_passed", 0),
            "walk_forward_folds_total": selected_wf.get("folds_total", 3),
            "walk_forward_fold_results": selected_wf.get("fold_results", []),
            "train_accuracy": profile["train_accuracy"],
            "validation_accuracy": profile["validation_accuracy"],
            "validation_trades": profile["validation_trades"],
            "minimum_validation_trades": profile["minimum_validation_trades"],
            "validation_confidence_floor": profile["validation_confidence_floor"],
            "bars_used": len(closed_bars),
            "strategy": {"ema_fast": profile["fast"], "ema_slow": profile["slow"],
                         "momentum_period": profile["momentum"], "candle_weight": profile["candle_weight"],
                         "minimum_adx": profile["min_adx"], "minimum_ema_gap_bps": profile["min_gap_bps"]},
            "method": "chronological train/validation/final-test split; direction selected on validation; close-to-close direction after expiry bars",
            "source": "Binarium direct API"
        })
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 422
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "unknown"
        return jsonify({"error": f"Binarium candles HTTP {code}. Этот интервал может быть недоступен."}), 502
    except Exception as exc:
        return jsonify({"error": str(exc)}), 502

@app.errorhandler(404)
def not_found(_):
    return jsonify({"error": "Not found"}), 404

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")))