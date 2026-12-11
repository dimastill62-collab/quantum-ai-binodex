# QUANTUM AI BinoDex

Standalone informational signal terminal using the public read-only BinoDex market-data endpoints. It does not place trades and does not require a Telegram bot, OTCharts account, API key, browser cookie, or trading credential.

## Data source

- `GET https://api.binodex.app/v1/pairs` — instrument catalog and binary availability.
- `GET https://api.binodex.app/v1/klines` — compact OHLC candles.

The app filters instruments to those marked `isAvailableBinary=true` and open at the time the catalog is fetched. Availability and payouts can change.

## Timeframes

The UI offers 15s, 30s, 1m, 2m, 5m, 10m, 15m, 30m and 1h.

The app uses BinoDex 1-second candles as the base for 15s and 30s intervals, and BinoDex 1-minute candles as the base for minute/hour intervals. Larger intervals are aggregated from actual broker OHLC candles; no prices from other exchanges are substituted. Historical candles are fetched in bounded pages. If BinoDex does not return enough history or rejects a base interval, the API reports an error instead of fabricating candles. The availability of each interval should be confirmed against the live broker API.

## Signals and validation

The signal engine displays BUY or SELL only when the selected EMA/momentum/RSI profile passes the historical qualification gate and the current setup meets its entry threshold. Otherwise it displays NO SIGNAL; it does not force a direction.

For each instrument and timeframe, candidate EMA/momentum settings and entry thresholds are selected on the earlier 70% of the available closed-candle history. Candidates need at least 20 training trades. Among profiles within 3 percentage points of the best training accuracy, the engine prefers the one with more training entries to improve signal frequency; the later test segment remains untouched and still controls eligibility. The reported test accuracy is measured on the later 30%, which is not used for parameter selection. A profile is eligible only with at least 20 test trades and at least 90% test accuracy. Flat candles are excluded from the win/loss denominator.

The mass-test ranking counts only profiles that meet the same ≥90% accuracy and ≥20 test-trade gate. This is a directional candle test, not a net-profit or binary-option payout simulation. It does not include payout, spread, execution delay, slippage, or future market conditions. A displayed percentage is historical test performance, not a promise or guarantee. Short histories can produce unstable estimates, and some instruments may have no qualified signals.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

Open http://localhost:10000.
