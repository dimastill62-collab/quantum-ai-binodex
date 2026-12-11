# QUANTUM AI BinoDex

Standalone informational signal terminal using the public read-only BinoDex market-data endpoints. It does not place trades and does not require a Telegram bot, OTCharts account, API key, browser cookie, or trading credential.

## Data source

- `GET https://api.binodex.app/v1/pairs` — instrument catalog and binary availability.
- `GET https://api.binodex.app/v1/klines` — compact OHLC candles.

The app filters instruments to those marked `isAvailableBinary=true` and open at the time the catalog is fetched. Availability and payouts can change.

## Timeframes and candles

The UI offers 15s, 30s, 1m, 2m, 5m, 10m, 15m, 30m and 1h. The app uses BinoDex 1-second candles as the base for 15s and 30s intervals, and BinoDex 1-minute candles as the base for minute/hour intervals. Larger intervals are aggregated from actual broker OHLC candles; no prices from other exchanges are substituted. Historical candles are fetched in bounded pages. Incomplete current candles are excluded from signal and backtest calculations. If BinoDex does not return enough history or rejects a base interval, the API reports an error instead of fabricating candles.

## Signal and backtest methodology

The engine tests EMA, momentum, RSI and Wilder ADX settings. It uses a chronological split: an earlier segment provides indicator warm-up, a middle validation segment selects the strategy profile, and the final 30% of candles is held out for the reported test. The final test segment is not used to choose parameters.

A candidate must produce at least 30 resolved validation trades to be considered. Selection favors the strongest Wilson 95% lower confidence bound on the validation segment. The final test reports wins, losses, draws, trade count and accuracy for the next closed candle's direction. Flat candles are counted as draws and excluded from the win/loss accuracy denominator.

A BUY or SELL is displayed only when the selected profile achieves at least 90% accuracy on the untouched test segment with at least 20 resolved test trades, and the current closed-candle setup passes its score and ADX filters. Otherwise the site displays NO SIGNAL. It does not force a direction to increase signal frequency.

The 90% rule is a strict eligibility filter, not a promised result. If no instrument passes, no signal is issued. This is a directional candle test, not a net-profit or binary-option payout simulation: it does not include payout, spread, execution delay, slippage, or future market conditions. Historical accuracy is not a guarantee of future performance.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

Open http://localhost:10000.
