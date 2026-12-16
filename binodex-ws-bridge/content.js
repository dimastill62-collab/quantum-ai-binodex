(() => {
  if (window.__NOVA_BINODEX_WS_CONTENT__) return;
  window.__NOVA_BINODEX_WS_CONTENT__ = true;

  const MAX_FRAMES = 250;
  const REDACT = /(token|ssid|session|cookie|authorization|password|passwd|secret|api[_-]?key|email|phone|user[_-]?id)/i;

  function cleanValue(value, key = "") {
    if (REDACT.test(key)) return "[REDACTED]";
    if (Array.isArray(value)) return value.slice(0, 500).map(v => cleanValue(v));
    if (value && typeof value === "object") {
      const out = {};
      for (const [k, v] of Object.entries(value).slice(0, 300)) out[k] = cleanValue(v, k);
      return out;
    }
    return value;
  }

  function sanitizePayload(raw) {
    const text = String(raw).slice(0, 12000);
    // Socket.IO / Engine.IO messages often prefix JSON with a packet number.
    for (let i = 0; i < Math.min(text.length, 8); i++) {
      const candidate = text.slice(i);
      if (candidate[0] !== "{" && candidate[0] !== "[") continue;
      try {
        const parsed = JSON.parse(candidate);
        return JSON.stringify(cleanValue(parsed));
      } catch (_) {}
    }
    return text
      .replace(/("(?:token|ssid|session|cookie|authorization|password|passwd|secret|api[_-]?key|email|phone|user[_-]?id)"\s*:\s*)"[^"]*"/ig, '$1"[REDACTED]"')
      .replace(/((?:token|ssid|session|cookie|authorization|password|passwd|secret|api[_-]?key)=)[^&\s]+/ig, '$1[REDACTED]');
  }

  async function addFrame(frame) {
    const saved = await chrome.storage.local.get({ frames: [] });
    const frames = Array.isArray(saved.frames) ? saved.frames : [];
    frames.push({
      receivedAt: new Date(frame.receivedAt || Date.now()).toISOString(),
      endpoint: String(frame.endpoint || "").slice(0, 500),
      payload: sanitizePayload(frame.data)
    });
    await chrome.storage.local.set({ frames: frames.slice(-MAX_FRAMES) });
    updateCount(frames.length);
  }

  function updateCount(count) {
    const node = document.getElementById("nova-binodex-ws-count");
    if (node) node.textContent = "Собрано входящих кадров: " + Math.min(count, MAX_FRAMES);
  }

  window.addEventListener("message", event => {
    if (event.source !== window || event.origin !== location.origin) return;
    if (event.data?.__NOVA_BINODEX_WS__ !== true) return;
    addFrame(event.data).catch(() => {});
  });

  function mountPanel() {
    if (!document.documentElement || document.getElementById("nova-binodex-ws-panel")) return;
    const panel = document.createElement("div");
    panel.id = "nova-binodex-ws-panel";
    panel.style.cssText = "position:fixed;z-index:2147483647;right:12px;bottom:12px;background:#101b2b;color:#eaf3ff;border:1px solid #42bde8;border-radius:10px;padding:10px 12px;font:12px Arial;box-shadow:0 6px 24px #0008;max-width:260px";
    panel.innerHTML = '<div style="font-weight:700;margin-bottom:6px">NOVA · BINODEX WS</div><div id="nova-binodex-ws-count">Сбор входящих кадров…</div><div style="margin-top:8px;display:flex;gap:6px"><button id="nova-binodex-ws-export" style="cursor:pointer;border:0;border-radius:6px;padding:7px;background:#087eaa;color:white">Скачать диагностику</button><button id="nova-binodex-ws-clear" style="cursor:pointer;border:0;border-radius:6px;padding:7px;background:#26384d;color:white">Очистить</button></div><div style="opacity:.7;margin-top:6px">Данные хранятся локально. Ордеры не отправляются.</div>';
    (document.body || document.documentElement).appendChild(panel);
    panel.querySelector("#nova-binodex-ws-export").addEventListener("click", async () => {
      const saved = await chrome.storage.local.get({ frames: [] });
      const blob = new Blob([JSON.stringify({ site: location.origin, exportedAt: new Date().toISOString(), frames: saved.frames || [] }, null, 2)], {type:"application/json"});
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = "binodex-ws-diagnostic.json"; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    panel.querySelector("#nova-binodex-ws-clear").addEventListener("click", async () => {
      await chrome.storage.local.set({frames:[]});
      updateCount(0);
    });
    chrome.storage.local.get({frames:[]}).then(x => updateCount((x.frames || []).length));
  }

  const inject = () => {
    const root = document.documentElement || document.head;
    if (!root) return false;
    const script = document.createElement("script");
    script.src = chrome.runtime.getURL("page-hook.js");
    script.onload = () => script.remove();
    root.appendChild(script);
    return true;
  };
  if (!inject()) {
    const observer = new MutationObserver(() => {
      if (inject()) observer.disconnect();
    });
    observer.observe(document, {childList:true, subtree:true});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountPanel, {once:true});
  else mountPanel();
})();