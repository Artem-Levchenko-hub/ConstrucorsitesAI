const SESSION_LOCK = "yleum-demo-session";

export class DemoEntryError extends Error {}

// Older WebViews without Web Locks can still arbitrate between tabs using a
// serialized IndexedDB transaction. Store only a short-lived lease, never the cookie.
async function withSessionLease<T>(action: () => Promise<T>): Promise<T> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(SESSION_LOCK, 1);
    request.onupgradeneeded = () => request.result.createObjectStore("lease");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  const owner = crypto.getRandomValues(new Uint32Array(4)).join("-");
  function update(operation: "acquire" | "renew" | "release") {
    return new Promise<boolean>((resolve, reject) => {
      const transaction = db.transaction("lease", "readwrite");
      const store = transaction.objectStore("lease");
      const previous = store.get("session");
      let acquired = false;
      previous.onsuccess = () => {
        const owned = previous.result?.owner === owner;
        if (operation === "release") {
          if (owned) store.delete("session");
        } else if (operation === "renew" ? owned : !(previous.result?.until > Date.now())) {
          store.put({ owner, until: Date.now() + 90_000 }, "session");
          acquired = true;
        }
      };
      transaction.oncomplete = () => resolve(acquired);
      transaction.onabort = () => reject(transaction.error);
    });
  }
  try {
    if (!await update("acquire")) throw new DemoEntryError("Другая вкладка открывает сессию. Повторите через несколько секунд.");
    const renew = setInterval(() => { void update("renew").catch(() => undefined); }, 20_000);
    try {
      return await action();
    } finally {
      clearInterval(renew);
      await update("release").catch(() => undefined);
    }
  } finally {
    db.close();
  }
}

/** Serialize changes to the HttpOnly session across tabs on the demo origin. */
export async function withDemoSession<T>(action: () => Promise<T>, mode: "guest" | "login"): Promise<T> {
  if (typeof navigator !== "undefined" && navigator.locks) {
    return await navigator.locks.request(SESSION_LOCK, action);
  }
  if (typeof indexedDB !== "undefined") return withSessionLease(action);
  if (mode === "guest") {
    throw new DemoEntryError("Для гостевого проекта откройте демо в браузере с доступом к хранилищу сайта.");
  }
  return action();
}
