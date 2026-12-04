/* ==========================================================================
   HaptiGuide AI — Centralized API Configuration & Connectivity Manager
   - Automatically uses window.location.origin (e.g. http://<UBUNTU-LAN-IP>:5000
     when opened on Android over Wi-Fi/Hotspot — never hardcodes localhost).
   - Supports optional custom Backend URL override in Settings.
   - Tracks backendOnline state, timeouts, and reconnection events.
   ========================================================================== */
(function (global) {
  "use strict";

  const API_BASE_KEY = "haptiguide_backend_url";
  let backendOnline = navigator.onLine;
  let lastError = null;
  const listeners = new Set();

  function sanitizeBaseUrl(url) {
    if (!url || typeof url !== "string") return "";
    const trimmed = url.trim().replace(/\/+$/, "");
    if (!/^https?:\/\/[^/\s]+/i.test(trimmed)) return "";
    return trimmed;
  }

  function getBaseUrl() {
    try {
      const saved = sanitizeBaseUrl(localStorage.getItem(API_BASE_KEY) || "");
      if (saved) return saved;
    } catch { /* ignore */ }
    if (global.location && /^https?:/i.test(global.location.protocol)) {
      return global.location.origin;
    }
    return "";
  }

  function setBaseUrl(url) {
    if (!url || !url.trim()) {
      try { localStorage.removeItem(API_BASE_KEY); } catch { /* ignore */ }
      return { ok: true, url: getBaseUrl() };
    }
    const clean = sanitizeBaseUrl(url);
    if (!clean) {
      return { ok: false, error: "Invalid Backend URL. Use http://<LAN-IP>:5000 or https://..." };
    }
    try { localStorage.setItem(API_BASE_KEY, clean); } catch { /* ignore */ }
    return { ok: true, url: clean };
  }

  function buildUrl(path) {
    if (/^https?:\/\//i.test(path)) return path;
    const base = getBaseUrl();
    const norm = path.startsWith("/") ? path : "/" + path;
    return base + norm;
  }

  function setBackendStatus(online, errMsg = null) {
    const changed = backendOnline !== online || lastError !== errMsg;
    backendOnline = online;
    lastError = errMsg;
    if (changed) {
      listeners.forEach(fn => {
        try { fn({ online: backendOnline, error: lastError, baseUrl: getBaseUrl() }); } catch { /* ignore */ }
      });
    }
  }

  async function apiFetch(path, options = {}, timeoutMs = 6000) {
    const ctrl = new AbortController();
    const externalSig = options.signal;
    if (externalSig) {
      if (externalSig.aborted) ctrl.abort();
      else externalSig.addEventListener("abort", () => ctrl.abort(), { once: true });
    }
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      const res = await fetch(buildUrl(path), { ...options, signal: ctrl.signal });
      setBackendStatus(true, null);
      return res;
    } catch (err) {
      const msg = err.name === "AbortError" ? "Request timed out" : (err.message || "Network unreachable");
      setBackendStatus(false, msg);
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }

  // Network reliability: periodic health check + LAN IP change detection
  let _lastKnownIps = null;
  let _healthTimer = null;

  async function checkHealth() {
    if (document.hidden) return backendOnline;
    try {
      const res = await apiFetch("/healthz", { cache: "no-store" }, 4000);
      return res.ok;
    } catch {
      return false;
    }
  }

  async function checkLanChange(onIpChange) {
    if (document.hidden || !backendOnline) return;
    try {
      const res = await apiFetch("/api/network-info", { cache: "no-store" }, 4000);
      const d = await res.json();
      if (d && d.ok && Array.isArray(d.lan_ips)) {
        const key = d.lan_ips.join(",");
        if (_lastKnownIps !== null && _lastKnownIps !== key && typeof onIpChange === "function") {
          onIpChange(d);
        }
        _lastKnownIps = key;
      }
    } catch { /* ignore */ }
  }

  function startHealthMonitor(onIpChange) {
    if (_healthTimer) clearInterval(_healthTimer);
    let tick = 0;
    _healthTimer = setInterval(() => {
      tick++;
      checkHealth();
      if (tick % 2 === 0) checkLanChange(onIpChange);
    }, 15000);
  }

  global.HaptiAPI = {
    getBaseUrl,
    setBaseUrl,
    buildUrl,
    apiFetch,
    checkHealth,
    startHealthMonitor,
    isBackendOnline: () => backendOnline,
    getLastError: () => lastError,
    onStatusChange: fn => { listeners.add(fn); return () => listeners.delete(fn); },
  };
})(window);
