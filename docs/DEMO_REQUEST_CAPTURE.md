# Safely capture the Binarium DEMO request contract

This is a manual investigation guide only. The Quantum AI app remains read-only and does not send orders.

## Before opening DevTools

1. Open Binarium using your own normal browser session.
2. Explicitly select the platform's DEMO account/wallet in the account selector.
3. Confirm the UI visibly identifies the selected account as DEMO. Do not infer this from a balance value or currency label.
4. Do not continue if the selected account is REAL, the account label is unclear, or the platform does not let you verify the active account.

## Capture the request

1. Open browser Developer Tools → Network.
2. Enable Preserve log and clear the existing request list.
3. Filter for `BuyOption`.
4. Only if you intentionally want to make a small DEMO test trade in the official Binarium interface, use the platform's own DEMO UI. Do not use the Quantum AI app for this.
5. Select the matching `POST /rpc/v1.Trading.BuyOption` request, if one appears.
6. Copy only:
   - Request Payload (or Request body)
   - Response body
   - HTTP status code
7. If no request appears, report that no BuyOption request was observed. Do not substitute unrelated wallet, Sentry, chart, or expiry requests.

## Remove before sharing

Never share request headers, cookies, Authorization, JWT, access/refresh tokens, session IDs, full HAR files, or browser storage. Also redact personal details and account/wallet identifiers in the payload or response. Preserve the field names and non-secret enum values; replace sensitive values with labels such as `[REDACTED_ACCOUNT_ID]`.

## What the investigation needs to establish

- The accepted `kind` value for BUY and SELL.
- How the request is bound to the selected DEMO wallet/account.
- Whether the server independently validates DEMO mode, rather than trusting a client-side currency flag.
- Required expiry, amount, asset, currency, and mode fields.
- The successful response shape and how the resulting trade can be confirmed in DEMO trade history.

Until these points are verified, order placement must remain disabled. A DEMO-looking currency string or a frontend queue branch alone is not proof of DEMO-only server routing.
