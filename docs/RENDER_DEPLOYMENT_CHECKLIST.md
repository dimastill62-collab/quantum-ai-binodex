# Render deployment checklist

This project is currently read-only. The checklist below is a controlled release procedure, not a deployment action.

## Before release

- Confirm the pull request has been reviewed and explicitly approved for merge.
- Confirm the latest GitHub Actions run is green on the exact commit being released.
- Confirm the Render service is connected to this repository and the intended branch.
- Do not add Binarium cookies, browser storage, JWTs, account IDs, or trading credentials as environment variables.
- Keep order execution disabled. The application does not implement a trade-submission endpoint.

## Render service configuration

The repository Blueprint defines:
- Runtime: Python 3.12.8
- Build: `pip install -r requirements.txt`
- Start: Gunicorn serving `app:app` on Render's `$PORT`
- Health check: `/health`
- Plan: Free

If using an existing Render service rather than the Blueprint, verify its settings match the repository configuration before deploying.

## Post-deploy smoke checks

1. Open `/health`; expect HTTP 200 and `ok: true`.
2. Open `/api/status`; expect `execution.enabled: false` and `execution.mode: read_only`.
3. Open `/api/bootstrap`; confirm the Binarium catalog is reachable and the OTC count is plausible.
4. Open the root page; confirm the visible banner says that trades are disabled.
5. Load one asset's candles and run one single-asset backtest.
6. Confirm no trade/execute endpoint exists and no order is submitted.

## Rollback

If health checks fail or the UI cannot load, roll back to the previously healthy Render deployment. Do not work around a failed read-only check by enabling order routes or adding account credentials.
