# QUANTUM AI BinoDex

Standalone signal terminal for BinoDex market data. It does not place trades.

## Data source

BinoDex does not publish an official developer API. This project uses the read-only OTCharts API adapter and requests only `venue=binodex`. It never substitutes Binance or ordinary Forex prices.

Set the Render environment variable:

- `OTCHARTS_API_KEY` — your OTCharts API key.

The provider's free API tier is limited and does not include live streaming or full-market access. If the key receives HTTP 402, the app reports the provider's access restriction instead of showing invented data.

## Timeframes

UI includes 3s through 1h. Historical REST candles are requested for supported intervals. 3-second candles require a live tick stream and are deliberately marked unavailable until a stream-enabled provider plan is configured; they are not fabricated from slower candles.

## Run locally

```bash
pip install -r requirements.txt
OTCHARTS_API_KEY=your_key python app.py
```

Open http://localhost:10000.
