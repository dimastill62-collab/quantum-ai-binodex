# Binarium API integration status

## Current application behavior

The Flask app is read-only. It reads the public instrument catalog and historical candles, computes signals, and runs chronological backtests. It does not submit orders.

The `/api/status` response explicitly reports:

- `execution.enabled: false`
- `execution.mode: read_only`

## Frontend investigation findings

The Binarium frontend bundle contains the order service method:

```js
POST /rpc/v1.Trading.BuyOption
```

The service calls the endpoint with a serialized argument object. The Vuex action builds a payload with these fields:

```js
{
  asset,
  kind,
  sum,
  source,
  currency,
  profitabilityType,
  mode,
  expirationDuration, // timer expiry
  expirationType      // 2 for timer; 1 for date expiry
}
```

For date expiry, the frontend supplies `expirationDate` instead of `expirationDuration`.

The wallet type constants found in the frontend are:

- REAL: `1`
- TOURNAMENT: `2`
- DEMO: `-1`

The frontend also exposes a separate `demoWallet` getter that selects a wallet with `type === -1`. Its `defaultWalletData` getter selects REAL (`type === 1`).

## Important unresolved details

These findings are not sufficient to enable order placement safely:

1. The observed `BuyOption` payload contains `currency: s.currency.id`; it does not visibly contain the wallet ID or `wallet.type`. The exact server-side account-routing behavior has not been verified.
2. The frontend's DEMO queue branch checks `t.currency.id === "demo"`, while the subsequent order payload uses `s.currency.id`. This distinction must be traced through the live store state before implementation.
3. The accepted `kind` values (direction encoding) have not yet been confirmed.
4. The request serialization helper and authenticated session requirements have not been fully verified.
5. The successful response shape and resulting trade-history state have not been verified against a DEMO-only test.

## Enablement requirements

Keep order placement disabled until all of the following are established:

- The exact selected account and wallet can be independently verified as DEMO.
- The API request is proven to route to DEMO and cannot route to REAL.
- Direction, expiry, mode, amount, and currency fields are validated against the platform's accepted schema.
- The app has an explicit fail-closed guard: if DEMO cannot be positively verified, no order request is sent.
- A minimal DEMO-only test is explicitly approved and verified by reading the resulting trade history and DEMO balance.

Never put browser cookies, JWTs, authorization headers, or session credentials in source control or logs. Use a secure secret store if authenticated access is later implemented.
