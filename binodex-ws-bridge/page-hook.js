(() => {
  if (window.__NOVA_BINODEX_WS_HOOK__) return;
  window.__NOVA_BINODEX_WS_HOOK__ = true;
  const NativeWebSocket = window.WebSocket;
  if (!NativeWebSocket) return;

  const safeUrl = value => {
    try {
      const u = new URL(String(value), location.href);
      const keys = [...u.searchParams.keys()];
      return u.origin + u.pathname + (keys.length ? "?" + keys.map(k => encodeURIComponent(k) + "=<redacted>").join("&") : "");
    } catch (_) { return "[unparsed websocket url]"; }
  };

  window.WebSocket = new Proxy(NativeWebSocket, {
    construct(target, args) {
      const ws = Reflect.construct(target, args);
      const endpoint = safeUrl(args[0]);
      ws.addEventListener("message", event => {
        try {
          let data = event.data;
          if (typeof data !== "string") {
            if (data instanceof ArrayBuffer) data = "[binary ArrayBuffer " + data.byteLength + " bytes]";
            else if (typeof Blob !== "undefined" && data instanceof Blob) data = "[binary Blob " + data.size + " bytes]";
            else data = String(data);
          }
          window.postMessage({
            __NOVA_BINODEX_WS__: true,
            endpoint,
            data: String(data).slice(0, 12000),
            receivedAt: Date.now()
          }, location.origin);
        } catch (_) {}
      });
      return ws;
    }
  });
  window.WebSocket.prototype = NativeWebSocket.prototype;
})();