# NOVA BinoDex WebSocket Inspector

This is a temporary, read-only diagnostic extension. It does not send orders and does not transmit captured frames to any server. Incoming WebSocket messages are stored locally in the browser after best-effort redaction of fields whose names resemble credentials or personal identifiers.

## Install in Chrome / Brave

1. Download this repository branch as a ZIP and extract it.
2. Open `chrome://extensions` (or `brave://extensions`).
3. Enable Developer mode.
4. Choose **Load unpacked** and select the `binodex-ws-bridge` folder.
5. Open BinoDex, sign in yourself, and open a live trading chart.
6. Wait 20–30 seconds. The small NOVA panel should show captured incoming frames.
7. Click **Скачать диагностику** and share the resulting `binodex-ws-diagnostic.json` here.

## Privacy and scope

- Captures incoming WebSocket messages only; it does not record outgoing messages.
- Redacts common credential and personal-data keys before saving.
- Stores the diagnostic file only in local extension storage until you download it.
- Do not share passwords, cookies, session IDs, SSIDs, or account tokens. Review the exported file before sharing.
- The extension is diagnostic only. It does not place trades.

The WebSocket URL and payload schema are intentionally not assumed in advance. The captured sanitized frames are used to identify the actual BinoDex market-data messages before building a live candle adapter.
