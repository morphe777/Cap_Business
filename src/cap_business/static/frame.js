// Injected by the server before any script of the page. It is the page's only way out (R-PAGE-04).
(() => {
  "use strict";
  const SHIFT = 0; // lines added above the page, set by the server
  // The page policy does not cover WebRTC. The page's scripts refuse to run while it is there.
  for (const name of ["RTCPeerConnection", "webkitRTCPeerConnection", "RTCDataChannel",
                      "RTCIceTransport", "RTCRtpTransceiver", "WebTransport"]) {
    try { Object.defineProperty(window, name, { value: undefined, writable: false, configurable: false }); }
    catch { /* already locked */ }
  }

  const shell = window.parent;
  const waiting = new Map();
  const listeners = new Set();
  let last = 0;

  const send = (message) => shell.postMessage({ cap: 1, ...message }, "*");
  const ask = (op, args) => new Promise((resolve, reject) => {
    const id = ++last;
    waiting.set(id, { resolve, reject });
    send({ id, op, ...args });
  });
  const fail = (message) => send({ op: "error", message: String(message).slice(0, 1000) });

  window.addEventListener("message", (event) => {
    const message = event.data;
    if (event.source !== shell || !message || message.cap !== 1) return;
    if (message.event === "ping") return send({ op: "pong" });
    if (message.event === "change") {
      for (const listener of listeners) {
        try { listener(message.key, message.value); }
        catch (error) { fail(error); }
      }
      return;
    }
    const request = waiting.get(message.id);
    if (!request) return;
    waiting.delete(message.id);
    if (message.ok) request.resolve(message.value);
    else request.reject(new Error(message.error));
  });

  window.addEventListener("error", (event) => {
    const place = event.lineno ? ` (ligne ${event.lineno - SHIFT})` : "";
    fail((event.message || "Erreur") + place);
  });
  window.addEventListener("unhandledrejection", (event) => fail(event.reason));
  window.addEventListener("securitypolicyviolation", (event) =>
    fail(`Accès bloqué : ${event.effectiveDirective} ${event.blockedURI}`));
  document.addEventListener("DOMContentLoaded", () => send({ op: "ready" }));

  // A plain link would replace the page inside its frame: it goes through cap.open.
  document.addEventListener("click", (event) => {
    const link = event.target instanceof Element && event.target.closest("a[href]");
    if (!link || event.defaultPrevented || link.getAttribute("href").startsWith("#")) return;
    event.preventDefault();
    cap.open(link.href).catch(fail);
  });

  const cap = Object.freeze({
    get: (key) => ask("get", { key }),
    set: (key, value) => ask("set", { key, value }),
    onChange: (listener) => { listeners.add(listener); return () => listeners.delete(listener); },
    open: (url) => ask("open", { url: String(url) }),
  });
  Object.defineProperty(window, "cap", { value: cap, writable: false, configurable: false });
})();
