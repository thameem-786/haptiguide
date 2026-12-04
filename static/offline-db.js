/* ==========================================================================
   HaptiGuide AI — Offline Persistence & Sync Queue (IndexedDB)
   Stores:
     - kv: floors metadata, cached A* routes, settings
     - trips: completed trips available offline
     - sync_queue: pending POST /api/trips or /api/settings created offline
   ========================================================================== */
(function (global) {
  "use strict";

  const DB_NAME = "haptiguide_offline_db";
  const DB_VER = 1;
  let _dbPromise = null;

  function openDB() {
    if (_dbPromise) return _dbPromise;
    _dbPromise = new Promise((resolve, reject) => {
      if (!global.indexedDB) {
        reject(new Error("IndexedDB unavailable"));
        return;
      }
      const req = indexedDB.open(DB_NAME, DB_VER);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("kv")) db.createObjectStore("kv");
        if (!db.objectStoreNames.contains("trips")) db.createObjectStore("trips", { keyPath: "local_id", autoIncrement: true });
        if (!db.objectStoreNames.contains("sync_queue")) db.createObjectStore("sync_queue", { keyPath: "id", autoIncrement: true });
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error);
    });
    return _dbPromise;
  }

  async function kvSet(key, value) {
    try {
      const db = await openDB();
      return await new Promise((res, rej) => {
        const tx = db.transaction("kv", "readwrite");
        tx.objectStore("kv").put(value, key);
        tx.oncomplete = () => res(true);
        tx.onerror = () => rej(tx.error);
      });
    } catch { return false; }
  }

  async function kvGet(key) {
    try {
      const db = await openDB();
      return await new Promise((res, rej) => {
        const tx = db.transaction("kv", "readonly");
        const r = tx.objectStore("kv").get(key);
        r.onsuccess = () => res(r.result ?? null);
        r.onerror = () => rej(r.error);
      });
    } catch { return null; }
  }

  async function saveCachedTrips(trips) {
    try {
      const db = await openDB();
      return await new Promise((res, rej) => {
        const tx = db.transaction("trips", "readwrite");
        const store = tx.objectStore("trips");
        store.clear();
        (trips || []).slice(0, 50).forEach((t, i) => store.put({ ...t, local_id: t.id || (i + 1) }));
        tx.oncomplete = () => res(true);
        tx.onerror = () => rej(tx.error);
      });
    } catch { return false; }
  }

  async function getCachedTrips() {
    try {
      const db = await openDB();
      return await new Promise((res, rej) => {
        const tx = db.transaction("trips", "readonly");
        const r = tx.objectStore("trips").getAll();
        r.onsuccess = () => res((r.result || []).reverse());
        r.onerror = () => rej(r.error);
      });
    } catch { return []; }
  }

  async function enqueueSync(endpoint, method, body) {
    try {
      const db = await openDB();
      return await new Promise((res, rej) => {
        const tx = db.transaction("sync_queue", "readwrite");
        tx.objectStore("sync_queue").add({
          endpoint,
          method,
          body,
          queued_at: new Date().toISOString(),
        });
        tx.oncomplete = () => res(true);
        tx.onerror = () => rej(tx.error);
      });
    } catch { return false; }
  }

  async function flushSyncQueue(apiFetchFn) {
    try {
      const db = await openDB();
      const items = await new Promise((res, rej) => {
        const tx = db.transaction("sync_queue", "readonly");
        const r = tx.objectStore("sync_queue").getAll();
        r.onsuccess = () => res(r.result || []);
        r.onerror = () => rej(r.error);
      });
      if (!items.length) return 0;
      let synced = 0;
      for (const item of items) {
        try {
          const r = await apiFetchFn(item.endpoint, {
            method: item.method,
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(item.body),
          });
          if (r.ok) {
            await new Promise((res, rej) => {
              const tx = db.transaction("sync_queue", "readwrite");
              tx.objectStore("sync_queue").delete(item.id);
              tx.oncomplete = () => res();
              tx.onerror = () => rej(tx.error);
            });
            synced++;
          }
        } catch {
          break; // stop flushing if network drops again
        }
      }
      return synced;
    } catch { return 0; }
  }

  global.HaptiOffline = {
    kvSet,
    kvGet,
    saveCachedTrips,
    getCachedTrips,
    enqueueSync,
    flushSyncQueue,
  };
})(window);
