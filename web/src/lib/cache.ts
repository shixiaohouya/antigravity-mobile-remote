/**
 * IndexedDB offline mirror so returning from WeChat / WeCom / Photos renders in <100ms
 * with zero blank screen, preserving conversation list, messages, drafts, and scroll positions.
 */

import type {
  AgentEngine,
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

const DRAFT_PREFIX = "agy_draft_v1:";
const SCROLL_PREFIX = "agy_scroll_v1:";
const MAX_LOCAL_ENTRIES = 40;

let lastLocalTs = 0;

function nextLocalTs(): number {
  const now = Date.now();
  lastLocalTs = now > lastLocalTs ? now : lastLocalTs + 1;
  return lastLocalTs;
}

function readLocalEnvelopeTimestamp(raw: string | null): number {
  if (!raw) return 0;
  try {
    const parsed = JSON.parse(raw) as { t?: unknown };
    return typeof parsed?.t === "number" && Number.isFinite(parsed.t) ? parsed.t : 0;
  } catch {
    return 0;
  }
}

function pruneLocalPrefix(prefix: string, maxEntries = MAX_LOCAL_ENTRIES): void {
  if (typeof localStorage === "undefined") return;
  try {
    if (localStorage.length <= maxEntries) return;
    const entries: { key: string; ts: number }[] = [];
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i);
      if (!key || !key.startsWith(prefix)) continue;
      entries.push({ key, ts: readLocalEnvelopeTimestamp(localStorage.getItem(key)) });
    }
    if (entries.length <= maxEntries) return;
    entries.sort((a, b) => a.ts - b.ts);
    const excess = entries.length - maxEntries;
    for (let i = 0; i < excess; i += 1) {
      localStorage.removeItem(entries[i].key);
    }
  } catch {
    // Ignore storage quota or private-mode failures
  }
}

function writeLocalEnvelope(prefix: string, cid: string, value: string | number): void {
  if (!cid || typeof localStorage === "undefined") return;
  const key = `${prefix}${cid}`;
  const encoded = JSON.stringify({ v: value, t: nextLocalTs() });
  try {
    localStorage.setItem(key, encoded);
    pruneLocalPrefix(prefix, MAX_LOCAL_ENTRIES);
  } catch {
    // Retry once after trimming stale keys on quota pressure
    try {
      pruneLocalPrefix(prefix, Math.max(1, Math.floor(MAX_LOCAL_ENTRIES / 2)));
      localStorage.setItem(key, encoded);
    } catch {
      // Ignore storage quota or private-mode failures
    }
  }
}

export function getDraft(cid: string): string {
  if (!cid || typeof localStorage === "undefined") return "";
  try {
    const raw = localStorage.getItem(`${DRAFT_PREFIX}${cid}`);
    if (raw === null) return "";
    try {
      const parsed = JSON.parse(raw) as { v?: unknown } | null;
      if (parsed && typeof parsed === "object" && typeof parsed.v === "string") {
        return parsed.v;
      }
    } catch {
      // Plain raw string fallback
    }
    return raw;
  } catch {
    return "";
  }
}

export function setDraft(cid: string, text: string): void {
  if (!cid || typeof localStorage === "undefined") return;
  if (!text) {
    clearDraft(cid);
    return;
  }
  writeLocalEnvelope(DRAFT_PREFIX, cid, text);
}

export function clearDraft(cid: string): void {
  if (!cid || typeof localStorage === "undefined") return;
  try {
    localStorage.removeItem(`${DRAFT_PREFIX}${cid}`);
  } catch {
    // Ignore storage failures
  }
}

export function getScrollTop(cid: string): number {
  if (!cid || typeof localStorage === "undefined") return 0;
  try {
    const raw = localStorage.getItem(`${SCROLL_PREFIX}${cid}`);
    if (raw === null) return 0;
    let value: number;
    try {
      const parsed = JSON.parse(raw) as { v?: unknown } | number | null;
      if (parsed && typeof parsed === "object" && typeof parsed.v === "number") {
        value = parsed.v;
      } else if (typeof parsed === "number") {
        value = parsed;
      } else {
        value = Number(raw);
      }
    } catch {
      value = Number(raw);
    }
    return Number.isFinite(value) && value >= 0 ? value : 0;
  } catch {
    return 0;
  }
}

export function setScrollTop(cid: string, y: number): void {
  if (!cid || typeof localStorage === "undefined") return;
  const safeY = Number.isFinite(y) && y > 0 ? Math.round(y) : 0;
  writeLocalEnvelope(SCROLL_PREFIX, cid, safeY);
}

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
    req.onerror = () => {
      dbPromise = null;
      reject(req.error || new Error("IndexedDB open error"));
    };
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

const ACTIVE_ENGINE_KEY = "agy_active_engine_v1";

function engineKey(base: string, engine: AgentEngine = "antigravity"): string {
  return engine === "codex" ? `codex:${base}` : base;
}

export function getStoredEngine(): AgentEngine {
  if (typeof localStorage === "undefined") return "antigravity";
  try {
    return localStorage.getItem(ACTIVE_ENGINE_KEY) === "codex" ? "codex" : "antigravity";
  } catch {
    return "antigravity";
  }
}

export function setStoredEngine(engine: AgentEngine): void {
  if (typeof localStorage === "undefined") return;
  try {
    localStorage.setItem(ACTIVE_ENGINE_KEY, engine);
  } catch {
    // Ignore storage failures
  }
}

export const mirrorCache = {
  getConversations: (engine: AgentEngine = "antigravity") =>
    kvGet<ConversationItem[]>(engineKey("conversations", engine)),
  setConversations: (items: ConversationItem[], engine: AgentEngine = "antigravity") =>
    kvSet(engineKey("conversations", engine), items),

  getProjects: (engine: AgentEngine = "antigravity") =>
    kvGet<ProjectItem[]>(engineKey("projects", engine)),
  setProjects: (items: ProjectItem[], engine: AgentEngine = "antigravity") =>
    kvSet(engineKey("projects", engine), items),

  getProjectGroups: (engine: AgentEngine = "antigravity") =>
    kvGet<ProjectConversationGroup[]>(engineKey("project_groups", engine)),
  setProjectGroups: (items: ProjectConversationGroup[], engine: AgentEngine = "antigravity") =>
    kvSet(engineKey("project_groups", engine), items),

  getModels: (engine: AgentEngine = "antigravity") =>
    kvGet<ModelItem[]>(engineKey("models", engine)),
  setModels: (items: ModelItem[], engine: AgentEngine = "antigravity") =>
    kvSet(engineKey("models", engine), items),

  getLastViewState: () =>
    kvGet<{
      activeConversationId: string | null;
      selectedProjectId: string;
      viewMode?: "projects" | "recent";
      activeEngine?: AgentEngine;
    }>("view_state"),
  setLastViewState: (state: {
    activeConversationId: string | null;
    selectedProjectId: string;
    viewMode?: "projects" | "recent";
    activeEngine?: AgentEngine;
  }) => kvSet("view_state", state),

  getDraft,
  setDraft,
  clearDraft,
  getScrollTop,
  setScrollTop,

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
      if (!store.indexNames.contains("updatedAt")) {
        resolve();
        return;
      }
      const index = store.index("updatedAt");
      const countReq = index.count();
      countReq.onsuccess = () => {
        if (countReq.result <= MAX_CACHED_THREADS) return;
        let seen = 0;
        const cursorReq = index.openKeyCursor(null, "prev");
        cursorReq.onsuccess = () => {
          const cursor = cursorReq.result;
          if (!cursor) return;
          seen += 1;
          if (seen > MAX_CACHED_THREADS) {
            store.delete(cursor.primaryKey);
          }
          cursor.continue();
        };
      };
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
      tx.onabort = () => resolve();
    });
  },
};
