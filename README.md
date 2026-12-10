# QUANTUM AI BinoDex

Standalone signal terminal for BinoDex. The application reads market data and calculates informational BUY / SELL / HOLD signals. It does not place trades.

## Data source

The application uses the public read-only BinoDex endpoints observed in the broker web client:

- `GET https://api.binodex.app/v1/pairs` — instrument catalog and trading availability.
- `GET https://api.binodex.app/v1/klines` — compact OHLC candles.

The observed public endpoints responded without a logged-in browser session. No OTCharts account, API key, browser cookie, or trading credential is configured or required by this application.

The app filters the pair catalog to instruments with `isAvailableBinary=true` and `isOpen=true`. The catalog response provided during development contained 396 total instruments, of which 135 were marked available for binary trading and open at that time. Availability can change.

## Timeframes

The interface offers 3 seconds through 1 hour. The 3-second interval is aggregated from real 1-second BinoDex candles. Other intervals are requested directly from the BinoDex klines endpoint. The endpoint must return sufficient history for a signal; if an interval is unsupported or the broker returns no candles, the UI reports that instead of fabricating data.

## Signal calculation

The current baseline uses EMA 9/21/50, RSI 14, and short momentum. BUY / SELL is emitted only when the combined score reaches the configured threshold; otherwise the result is HOLD. This is a technical indicator baseline, not a verified accuracy claim. Run chronological out-of-sample backtests before relying on any performance percentage.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

Open http://localhost:10000.
