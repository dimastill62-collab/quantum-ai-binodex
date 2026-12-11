# QUANTUM AI BinoDex

Standalone informational signal terminal using the public read-only BinoDex market-data endpoints. It does not place trades and does not require a Telegram bot, OTCharts account, API key, browser cookie, or trading credential.

## Data source

- `GET https://api.binodex.app/v1/pairs` — instrument catalog and binary availability.
- `GET https://api.binodex.app/v1/klines` — compact OHLC candles.

The app filters instruments to those marked `isAvailableBinary=true` and open at the time the catalog is fetched. Availability and payouts can change.

## Timeframes

The UI offers 3s, 5s, 10s, 15s, 30s, 1m, 2m, 5m, 10m, 15m, 30m and 1h.

The app uses BinoDex 1-second candles as the base for 15s and 30s intervals, and BinoDex 1-minute candles as the base for minute/hour intervals. Larger intervals are aggregated from actual broker OHLC candles; no prices from other exchanges are substituted. Historical candles are fetched in bounded pages. If BinoDex does not return enough history or rejects a base interval, the API reports an error instead of fabricating candles. The availability of each interval should be confirmed against the live broker API.

## Signals and validation

The current signal engine always returns a direction (BUY or SELL), based on an automatically selected EMA/momentum/RSI profile. It does not emit HOLD.

For each instrument and timeframe, candidate parameters are selected on the earlier 70% of the available closed-candle history. The reported test accuracy is measured on the later 30%, which is not used for parameter selection. The target is the direction of the next candle close relative to the current close; flat candles are counted separately.

This is a directional candle test, not a net-profit or binary-option payout simulation. It does not include payout, spread, execution delay, slippage, or future market conditions. A displayed percentage is historical test performance, not a promise or guarantee. Short histories can produce unstable estimates.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

Open http://localhost:10000.
