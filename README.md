# QUANTUM AI · Binarium OTC

Standalone informational signal terminal using the public read-only Binarium API. The app does not place trades and does not require a Telegram bot, browser cookies, or trading credentials.

## Data source

- `GET https://api.binarium.com/api/v1/assets` — Binarium instrument catalog.
- `GET https://api.binarium.com/api/v1/assets/{id}/candles` — historical OHLC candles.
- The scanner filters to enabled OTC instruments (`code` starts with `OTC_`). The UI shows whether Binary or Turbo mode is enabled for each instrument and displays the corresponding current payout when supplied by the catalog.
- Live quote WebSocket streaming is not yet integrated; chart and signal calculations currently use Binarium's REST candle endpoint. No prices from another exchange are substituted.

## Timeframes

The UI supports 15s, 30s, 1m, 2m, 5m, 10m, 15m and 30m when the Binarium candle API accepts the requested interval. The current forming candle is excluded from signal and backtest calculations.

## Signal and backtest methodology

The engine evaluates EMA, momentum, RSI, candle direction and Wilder ADX settings. It uses chronological validation and a later untouched test segment. BUY and SELL profiles are evaluated separately. A direction is eligible only when the independent test has at least 20 trades and at least 80% directional accuracy, with the additional walk-forward checks applied by the qualification logic. If no profile qualifies, the terminal shows NO SIGNAL rather than forcing a direction.

This is a directional candle test, not a net-profit or binary-option payout simulation. It does not include execution delay, payout economics, slippage, or future market conditions. Historical accuracy is not a guarantee of future performance. Payout is not signal accuracy.

## Run locally

```bash
pip install -r requirements.txt
python app.py
```

Open http://localhost:10000.


## Deployment

See [the Render deployment checklist](docs/RENDER_DEPLOYMENT_CHECKLIST.md). The app remains read-only; merging and deploying require explicit release approval.
