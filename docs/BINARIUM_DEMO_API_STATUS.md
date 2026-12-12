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


## Additional observations from the browser session (2026-12-12)

The observed request `PATCH /api/v1/users/self/wallets/{wallet_id}` returned a wallet object with a numeric `type` value of `1`, a zero `balance`, and a separate nonzero `demoBalance`. This is evidence that the wallet resource can expose both balance fields at once; it is **not** evidence that the wallet is currently selected for DEMO trading. Do not treat `demoBalance` as proof of the active account or infer the order-routing target from this response.

The observed `v1.Profile.GetProfile` response contained profile details and no active trading-account selector. The frontend helper exported as `getUserCurrentAccountType` was traced to a function that ranks the user's account loyalty tier (Start, Standard, Business, Premium, VIP) using `points` and `minPoints`; it is not the DEMO/REAL selector.

The frontend setting `openDemoWalletOnStart` is set when `terminalService.shouldOpenDemoOnStart()` returns true. The observed fragment only shows startup behavior and does not establish how the active wallet is selected or how an order is routed.

These observations narrow the investigation but do not change the enablement requirements above. The next useful source is the complete public frontend JavaScript bundle, searched locally for the implementations of `shouldOpenDemoOnStart`, wallet-selection actions/getters, the demo queue branch, and the `BuyOption` serializer. No credentials, cookies, tokens, or HAR export are needed.


## Public platform behavior cross-check (2026-12-12)

The official Binarium FAQ says demo and real accounts can be used simultaneously and switched in the terminal. It also describes the visible direction labels as an increase forecast (Up or Call) and a decrease forecast (Down or Put).

Sources:
- https://binarium.com/main/faq?c=start
- https://binarium.com/main/faq?c=terminology

This confirms the user-facing concepts, but it does not document the authenticated RPC enum values, selected-wallet binding, or server-side account-routing contract. In particular, Call/Put must not be copied into the API kind field without observing the actual serialized request. The DEMO-only execution gate therefore remains unchanged.


## Repository validation and current implementation audit (2026-12-12)

The GitHub Actions run for commit `bd257357cb58b2e093b9bbec1aa76975e29c1f19` completed successfully. The `unit-tests` job completed dependency installation and `python -m unittest discover -s tests -v` with a successful conclusion.

A follow-up review of the Flask application confirms that its exposed API surface consists of read-only endpoints for bootstrap/status, symbols, candles, signals, and backtests. The app has no registered order-submission route. The browser terminal calls those analysis endpoints and displays an explicit disabled-execution banner.

The next investigation target is still the platform-owned frontend bundle, not this Flask app: trace the wallet selection action/getter, the complete `shouldOpenDemoOnStart` implementation, the demo queue publisher, and the `BuyOption` serializer. Until those are located and the server-side account binding is independently established, there is no reliable basis for adding order submission.


## Backtest cache integrity fix (2026-12-12)

The walk-forward and batch-backtest cache keys now include a BLAKE2 fingerprint of every closed candle's timestamp and OHLC values. Previously, those keys used only the series length, first/last timestamps, and last close, which could reuse stale results if an earlier candle was revised while the endpoints remained unchanged. A focused unit test now verifies that an internal OHLC revision and a timestamp revision both change the fingerprint, while an identical candle snapshot remains stable.

GitHub Actions run #11 for commit `5084ca0aad7c047dd8b0011c85077a1b4071c7a9` completed the dependency installation and full unit-test command successfully. The follow-up documentation update is subject to its own CI run.


## Candle input validation hardening (2026-12-12)

Candle normalization now rejects non-finite OHLC prices, impossible high/low ranges, and non-positive or non-finite timestamps. ISO-8601 timestamps without an explicit timezone are interpreted as UTC rather than inheriting the host machine timezone, preventing deployment-region-dependent candle shifts.

Unit tests cover NaN/Infinity prices, impossible OHLC ranges, naive ISO timestamps, and invalid timestamps. GitHub Actions run #20 for commit `0f82c1ed560ba42a8cade781dbf61909bccb9add` passed. The timestamp-normalization changes in commits `f62b6d5edbf52d66f74709c668036a5072bdd983` and `1f555bc432f8c933a871cdcec15b68c42d143917` also passed CI (runs #21 and #23 respectively).




## Official order terminology cross-check (2026-12-12)

The official Binarium Client Agreement identifies the two user-authorized order directions as CALL (buy an option) and PUT (sell an option):

- https://binarium.com/main/client-agreement

This is contractual/user-facing terminology only. It does not specify the RPC `kind` enum, protobuf/JSON serialization, wallet selector, or server-side account-routing behavior. Therefore it must not be used as a substitute for capturing and validating the actual DEMO request. The execution gate remains closed.


## Catalog response hardening (2026-12-12)

The public OTC catalog parser now skips malformed/non-object rows, rejects missing or non-numeric/non-positive asset IDs, and safely checks the nested profitability structure before treating an instrument as binary- or turbo-enabled. Payout conversion now returns zero for invalid, NaN, or infinite values instead of allowing a malformed catalog field to break the entire symbols/bootstrap response.

New unit tests cover malformed catalog rows and invalid payout values. Both GitHub Actions runs for commit `c2b955adc8537ea72d3caf53a8af188290146441` completed successfully, including the full unittest command.


## Backtest metric-label correction (2026-12-12)

The previous response exposed the validation hit rate a second time as `train_accuracy`. That label was misleading: the initial chronological segment is used to seed indicators, while parameter candidates are evaluated on the validation segment and then measured on the later untouched holdout. The API now returns `train_accuracy: null` (no training hit rate is computed) and reports the warmup, validation, and test bar counts separately. The signal explanation and batch method label now describe these segments accurately. This changes reporting only; the 80% qualification and minimum-trade gates are unchanged.


## API hardening follow-up (2026-12-12)

- The public asset catalog is cached for 15 seconds per worker to reduce duplicate upstream catalog requests during page startup and status polling. Cached rows are copied before returning so callers cannot mutate the shared cache.
- Responses include basic browser security headers: MIME sniffing protection, clickjacking protection, a restrictive referrer policy, and disabled camera/microphone/location permissions.
- /api/* responses are marked Cache-Control: no-store so browsers and intermediary caches do not retain operational API responses.
- Candle history limits are validated explicitly (30–1000). Invalid, fractional, zero, negative, and out-of-range values return HTTP 400 instead of being silently clamped.
- Unit tests cover catalog TTL reuse and copy isolation, response headers, no-store behavior, and strict candle-limit validation.
- These changes do not add trading routes or enable order execution.


- Centralized closed-candle filtering across live signal, single-asset backtest, and batch backtest routes. Tests verify the current forming candle is excluded at the exact close boundary.

- Analysis endpoints now validate requested asset IDs against the enabled OTC catalog before requesting candles; unknown or unavailable assets return HTTP 400. Tests cover candles, signal, single-asset backtest, and batch backtest routes.
