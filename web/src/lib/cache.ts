/**
 * IndexedDB offline mirror so returning from WeChat / WeCom / Photos renders in <100ms
 * with zero blank screen, preserving conversation list, messages, drafts, and scroll positions.
 */

import type {
  CachedThread,
  ConversationItem,
  ModelItem,
  ProjectConversationGroup,
  ProjectItem,
} from "../types";

const DB_NAME = "agy_mobile_mirror_v2";
const DB_VERSION = 1;
const STORE_KV = "kv";
const STORE_THREADS = "threads";
const MAX_CACHED_THREADS = 25;

let dbPromise: Promise<IDBDatabase> | null = null;

function openDb(): Promise<IDBDatabase> {
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("IndexedDB unavailable"));
      return;
    }
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE_KV)) {
        db.createObjectStore(STORE_KV);
      }
      if (!db.objectStoreNames.contains(STORE_THREADS)) {
        const s = db.createObjectStore(STORE_THREADS, { keyPath: "conversationId" });
        s.createIndex("updatedAt", "updatedAt", { unique: false });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error("IndexedDB open error"));
  });
  return dbPromise;
}

async function kvGet<T>(key: string): Promise<T | null> {
  try {
    const db = await openDb();
    return await new Promise((resolve) => {
      const tx = db.transaction(STORE_KV, "readonly");
      const req = tx.objectStore(STORE_KV).get(key);
      req.onsuccess = () => resolve((req.result as T) ?? null);
      req.onerror = () => resolve(null);
    });
  } catch {
    return null;
  }
}

async function kvSet<T>(key: string, value: T): Promise<void> {
  try {
    const db = await openDb();
    await new Promise<void>((resolve) => {
      const tx = db.transaction(STORE_KV, "readwrite");
      tx.objectStore(STORE_KV).put(value, key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    });
  } catch {
    // Ignore storage quota or private-mode failures
  }
}

export const mirrorCache = {
  getConversations: () => kvGet<ConversationItem[]>("conversations"),
  setConversations: (items: ConversationItem[]) => kvSet("conversations", items),

  getProjects: () => kvGet<ProjectItem[]>("projects"),
  setProjects: (items: ProjectItem[]) => kvSet("projects", items),

  getProjectGroups: () => kvGet<ProjectConversationGroup[]>("project_groups"),
  setProjectGroups: (items: ProjectConversationGroup[]) => kvSet("project_groups", items),

  getModels: () => kvGet<ModelItem[]>("models"),
  setModels: (items: ModelItem[]) => kvSet("models", items),

  getLastViewState: () =>
    kvGet<{
      activeConversationId: string | null;
      selectedProjectId: string;
      viewMode?: "projects" | "recent";
    }>("view_state"),
  setLastViewState: (state: {
    activeConversationId: string | null;
    selectedProjectId: string;
    viewMode?: "projects" | "recent";
  }) => kvSet("view_state", state),

  async getThread(conversationId: string): Promise<CachedThread | null> {
    try {
      const db = await openDb();
      return await new Promise((resolve) => {
        const tx = db.transaction(STORE_THREADS, "readonly");
        const req = tx.objectStore(STORE_THREADS).get(conversationId);
        req.onsuccess = () => resolve((req.result as CachedThread) ?? null);
        req.onerror = () => resolve(null);
      });
    } catch {
      return null;
    }
  },

  async saveThread(thread: CachedThread): Promise<void> {
    try {
      const db = await openDb();
      await new Promise<void>((resolve) => {
        const tx = db.transaction(STORE_THREADS, "readwrite");
        const store = tx.objectStore(STORE_THREADS);
        store.put(thread);
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
      });
      // Trim oldest cached threads asynchronously
      this._pruneThreads().catch(() => {});
    } catch {
      // Non-fatal
    }
  },

  async _pruneThreads(): Promise<void> {
    const db = await openDb();
    await new Promise<void>((resolve) => {
      const tx = db.transaction(STORE_THREADS, "readwrite");
      const store = tx.objectStore(STORE_THREADS);
      const req = store.getAll();
      req.onsuccess = () => {
        const all = (req.result as CachedThread[]) || [];
        if (all.length > MAX_CACHED_THREADS) {
          all.sort((a, b) => b.updatedAt - a.updatedAt);
          for (const stale of all.slice(MAX_CACHED_THREADS)) {
            store.delete(stale.conversationId);
          }
        }
      };
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    });
  },
};
