/**
 * Typed HTTP + SSE client for Antigravity Mobile Bridge with smart image compression
 * for fast 5G uploads from iPhone WeChat / WeCom / Photos.
 */

import type {
  AgentNotification,
  BootstrapPayload,
  BootstrapResult,
  ConversationItem,
  DocumentContentPayload,
  FaceIdStatusPayload,
  FileInfoPayload,
  FilesDiffPayload,
  ModelItem,
  PendingApprovalItem,
  PendingQuestionItem,
  PreviewTicketPayload,
  ProjectConversationGroup,
  ProjectItem,
  PushConfigPayload,
  SkillItem,
  StepsPayload,
  StepsQueryOptions,
  StepThinkingPayload,
  SystemStatus,
  UploadedAttachment,
  VideoHlsPayload,
  VideoOpenPayload,
} from "../types";
import { getActiveLang, translate, type Lang } from "./i18n";

const TOKEN_STORAGE_KEY = "agy_mobile_device_token_v1";
const DEVICE_NAME_KEY = "agy_mobile_device_name_v1";
const MAX_BOOTSTRAP_ETAGS = 16;
const bootstrapEtagCache = new Map<string, string>();
let bootstrapEtagGen = 0;

// Short-lived single-flight prefetch cache for Touch-Start conversation preloading (~120ms head start)
const PREFETCH_TTL_MS = 8_000;
const MAX_PREFETCH_ENTRIES = 4;
const stepsPrefetchCache = new Map<string, { ts: number; promise: Promise<StepsPayload> }>();

export function clearBootstrapEtagCache(): void {
  bootstrapEtagGen += 1;
  bootstrapEtagCache.clear();
}

export function getStoredToken(): string {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY) || "";
  } catch {
    return "";
  }
}

export function setStoredToken(token: string, deviceName?: string): void {
  clearBootstrapEtagCache();
  stepsPrefetchCache.clear();
  try {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
    if (deviceName) localStorage.setItem(DEVICE_NAME_KEY, deviceName);
  } catch {
    // ignore
  }
}

export function clearStoredToken(): void {
  clearBootstrapEtagCache();
  stepsPrefetchCache.clear();
  try {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // ignore
  }
}

export function getStoredDeviceName(): string {
  try {
    return localStorage.getItem(DEVICE_NAME_KEY) || "iPhone";
  } catch {
    return "iPhone";
  }
}

export function detectConnectionKind(lang: Lang = getActiveLang()): {
  kind: "lan" | "remote";
  label: string;
  shortLabel: string;
} {
  const host = window.location.hostname.toLowerCase();
  const isLan =
    host === "localhost" ||
    host === "127.0.0.1" ||
    host.endsWith(".local") ||
    /^192\.168\./.test(host) ||
    /^10\./.test(host) ||
    /^172\.(1[6-9]|2\d|3[0-1])\./.test(host);
  const lanLabel = translate("conn.lan", undefined, lang);
  const remoteLabel = translate("conn.remote", undefined, lang);
  return isLan
    ? { kind: "lan", label: lanLabel, shortLabel: lanLabel }
    : { kind: "remote", label: remoteLabel, shortLabel: remoteLabel };
}

export type ConnectionState = "connected" | "reconnecting";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function rawApiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const token = getStoredToken();
  const headers = new Headers(init.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }

  let resp: Response;
  try {
    resp = await fetch(path, {
      ...init,
      headers,
      cache: "no-store",
    });
  } catch (netErr: unknown) {
    // Seamless Wi-Fi <-> 5G handoff retry: silently retry once after 650ms on transient network drop
    if (netErr instanceof TypeError) {
      await new Promise((r) => window.setTimeout(r, 650));
      try {
        resp = await fetch(path, {
          ...init,
          headers,
          cache: "no-store",
        });
      } catch {
        throw new ApiError(0, translate("api.network_switching"));
      }
    } else {
      throw netErr;
    }
  }

  if (resp.status === 401) {
    clearStoredToken();
    throw new ApiError(401, translate("app.auth_expired"));
  }

  return resp;
}

async function throwHttpError(resp: Response): Promise<never> {
  let detail = translate("api.request_failed", { status: resp.status });
  try {
    const data = await resp.json();
    if (data?.detail) detail = String(data.detail);
  } catch {
    // ignore
  }
  throw new ApiError(resp.status, detail);
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await rawApiFetch(path, init);
  if (!resp.ok) {
    await throwHttpError(resp);
  }
  return (await resp.json()) as T;
}

/**
 * Compress huge camera / WeChat photos (>1.4MB) to max 1920px JPEG (q=0.86)
 * so 5G uploads finish in ~1s while keeping screenshot text crisp for OCR.
 */
async function maybeCompressImage(file: File): Promise<File> {
  if (!file.type.startsWith("image/") || file.type === "image/gif" || file.size <= 1.4 * 1024 * 1024) {
    return file;
  }
  try {
    const bitmap = await createImageBitmap(file);
    const maxDim = 1920;
    const scale = Math.min(1, maxDim / Math.max(bitmap.width, bitmap.height));
    const w = Math.max(1, Math.round(bitmap.width * scale));
    const h = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.drawImage(bitmap, 0, 0, w, h);
    bitmap.close();

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/jpeg", 0.86)
    );
    if (!blob || blob.size >= file.size) return file;
    const newName = file.name.replace(/\.[^.]+$/, "") + ".jpg";
    return new File([blob], newName, { type: "image/jpeg", lastModified: Date.now() });
  } catch {
    return file;
  }
}

export function withAuthToken(url: string): string {
  const token = getStoredToken();
  if (!url || !token) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(token)}`;
}

function makeStepsPrefetchKey(
  id: string,
  afterStep: number,
  includeFull: boolean,
  limit: number,
  opts?: StepsQueryOptions
): string {
  const before =
    opts?.beforeStep !== undefined && Number.isFinite(opts.beforeStep)
      ? String(opts.beforeStep)
      : "";
  const slim = opts?.slim ? 1 : 0;
  const includeThinking = opts?.includeThinking === false ? 0 : 1;
  const markRead = opts?.markRead ? 1 : 0;
  return `${id}:${afterStep}:${before}:${includeFull ? 1 : 0}:${limit}:${slim}:${includeThinking}:${markRead}`;
}

function buildStepsUrl(
  id: string,
  afterStep: number,
  includeFull: boolean,
  limit: number,
  opts?: StepsQueryOptions,
  defaultMarkRead?: boolean
): string {
  const sp = new URLSearchParams();
  sp.set("after_step", String(afterStep));
  if (opts?.beforeStep !== undefined && Number.isFinite(opts.beforeStep)) {
    sp.set("before_step", String(opts.beforeStep));
  }
  sp.set("limit", String(limit));
  sp.set("include_full", String(includeFull));
  if (opts?.slim !== undefined) {
    sp.set("slim", String(opts.slim));
  }
  if (opts?.includeThinking !== undefined) {
    sp.set("include_thinking", String(opts.includeThinking));
  }
  const markRead = opts?.markRead !== undefined ? opts.markRead : defaultMarkRead;
  if (markRead !== undefined) {
    sp.set("mark_read", String(markRead));
  }
  return `/api/conversations/${encodeURIComponent(id)}/steps?${sp.toString()}`;
}

function rememberBootstrapEtag(key: string, etag: string): void {
  if (bootstrapEtagCache.has(key)) {
    bootstrapEtagCache.delete(key);
  } else if (bootstrapEtagCache.size >= MAX_BOOTSTRAP_ETAGS) {
    const oldest = bootstrapEtagCache.keys().next().value;
    if (oldest !== undefined) bootstrapEtagCache.delete(oldest);
  }
  bootstrapEtagCache.set(key, etag);
}

function pruneStepsPrefetchCache(now: number): void {
  for (const [k, entry] of stepsPrefetchCache.entries()) {
    if (now - entry.ts > PREFETCH_TTL_MS) {
      stepsPrefetchCache.delete(k);
    }
  }
  while (stepsPrefetchCache.size > MAX_PREFETCH_ENTRIES) {
    const oldestKey = stepsPrefetchCache.keys().next().value;
    if (!oldestKey) break;
    stepsPrefetchCache.delete(oldestKey);
  }
}

function createResilientEventSource(config: {
  buildUrl: () => string;
  attachListeners: (es: EventSource, markAlive: () => void) => void;
  onStateChange?: (state: ConnectionState) => void;
  onReconnected?: (wasVisibleDisconnect: boolean) => void;
}): () => void {
  const CONNECT_TIMEOUT_MS = 6_500;
  const STALL_WATCHDOG_MS = 18_500;
  const UI_RECONNECT_GRACE_MS = 2_800;
  const BACKOFF_STEPS_MS = [450, 900, 1800, 3500];

  let closed = false;
  let es: EventSource | null = null;
  let reconnectTimer: number | null = null;
  let connectTimer: number | null = null;
  let graceTimer: number | null = null;
  let netSettleTimer: number | null = null;
  let lastBeat = Date.now();
  let hasConnectedOnce = false;
  let needsReconnectSync = false;
  let visibleDisconnected = false;
  let retryAttempt = 0;

  const clearTimer = (id: number | null) => {
    if (id !== null) window.clearTimeout(id);
    return null;
  };

  const scheduleVisibleReconnecting = () => {
    if (closed || visibleDisconnected || graceTimer !== null) return;
    graceTimer = window.setTimeout(() => {
      graceTimer = null;
      if (!closed && document.visibilityState === "visible") {
        visibleDisconnected = true;
        config.onStateChange?.("reconnecting");
      }
    }, UI_RECONNECT_GRACE_MS);
  };

  const closeCurrentSocket = () => {
    connectTimer = clearTimer(connectTimer);
    if (es) {
      try {
        es.close();
      } catch {
        // ignore
      }
      es = null;
    }
  };

  const scheduleReconnect = (delayMs?: number) => {
    if (closed) return;
    reconnectTimer = clearTimer(reconnectTimer);
    const base =
      delayMs !== undefined
        ? delayMs
        : BACKOFF_STEPS_MS[Math.min(retryAttempt, BACKOFF_STEPS_MS.length - 1)];
    const jitter = delayMs !== undefined ? 0 : Math.floor(Math.random() * 250);
    retryAttempt = Math.min(retryAttempt + 1, BACKOFF_STEPS_MS.length);
    reconnectTimer = window.setTimeout(() => {
      reconnectTimer = null;
      if (!closed && document.visibilityState === "visible") {
        connect();
      }
    }, base + jitter);
  };

  const connect = () => {
    if (closed || document.visibilityState !== "visible") return;
    reconnectTimer = clearTimer(reconnectTimer);
    closeCurrentSocket();

    const nextEs = new EventSource(config.buildUrl());
    es = nextEs;

    // Guard against iOS Wi-Fi <-> 5G hung sockets stuck in EventSource.CONNECTING
    connectTimer = window.setTimeout(() => {
      connectTimer = null;
      if (closed || es !== nextEs) return;
      if (nextEs.readyState !== EventSource.OPEN) {
        if (hasConnectedOnce) needsReconnectSync = true;
        scheduleVisibleReconnecting();
        closeCurrentSocket();
        scheduleReconnect();
      }
    }, CONNECT_TIMEOUT_MS);

    const markAlive = () => {
      if (closed || es !== nextEs) return;
      lastBeat = Date.now();
      connectTimer = clearTimer(connectTimer);
      graceTimer = clearTimer(graceTimer);
      retryAttempt = 0;
      const wasVisible = visibleDisconnected;
      visibleDisconnected = false;
      config.onStateChange?.("connected");
      if (hasConnectedOnce && needsReconnectSync) {
        needsReconnectSync = false;
        config.onReconnected?.(wasVisible);
      }
      hasConnectedOnce = true;
    };

    nextEs.onopen = () => {
      markAlive();
    };

    nextEs.addEventListener("ping", () => {
      markAlive();
    });

    config.attachListeners(nextEs, markAlive);

    nextEs.onerror = () => {
      if (closed || es !== nextEs) return;
      if (hasConnectedOnce) needsReconnectSync = true;
      scheduleVisibleReconnecting();
      closeCurrentSocket();
      // If browser explicitly reports offline, let the `online` event reconnect cleanly
      // (with a gentle fallback poll in case iOS skips firing `online`).
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        scheduleReconnect(2500);
        return;
      }
      scheduleReconnect();
    };
  };

  connect();

  // Heartbeat watchdog: server sends wall-clock ping every 8s; 18.5s silence means half-open TCP stall
  const watchdog = window.setInterval(() => {
    if (closed || document.visibilityState !== "visible") return;
    if (es && es.readyState === EventSource.OPEN && Date.now() - lastBeat > STALL_WATCHDOG_MS) {
      if (hasConnectedOnce) needsReconnectSync = true;
      scheduleVisibleReconnecting();
      closeCurrentSocket();
      retryAttempt = 0;
      connect();
    }
  }, 2500);

  const triggerNetworkHandoff = (forceRecycle: boolean) => {
    if (closed || document.visibilityState !== "visible") return;
    netSettleTimer = clearTimer(netSettleTimer);
    // Wait 350ms for iOS route table + DNS handoff between Wi-Fi and 5G to finish before dialing
    netSettleTimer = window.setTimeout(() => {
      netSettleTimer = null;
      if (closed || document.visibilityState !== "visible") return;
      const freshlyAlive =
        es !== null && es.readyState === EventSource.OPEN && Date.now() - lastBeat < 1500;
      if (!forceRecycle && freshlyAlive) return;
      if (hasConnectedOnce) needsReconnectSync = true;
      scheduleVisibleReconnecting();
      retryAttempt = 0;
      connect();
    }, 350);
  };

  const onOnline = () => {
    triggerNetworkHandoff(true);
  };

  const onOffline = () => {
    if (closed || document.visibilityState !== "visible") return;
    if (hasConnectedOnce) needsReconnectSync = true;
    scheduleVisibleReconnecting();
    closeCurrentSocket();
  };

  const netInfo = (
    navigator as Navigator & {
      connection?: EventTarget;
    }
  ).connection;
  const onNetChange = () => {
    triggerNetworkHandoff(false);
  };

  window.addEventListener("online", onOnline);
  window.addEventListener("offline", onOffline);
  netInfo?.addEventListener?.("change", onNetChange);

  return () => {
    closed = true;
    window.clearInterval(watchdog);
    reconnectTimer = clearTimer(reconnectTimer);
    connectTimer = clearTimer(connectTimer);
    graceTimer = clearTimer(graceTimer);
    netSettleTimer = clearTimer(netSettleTimer);
    window.removeEventListener("online", onOnline);
    window.removeEventListener("offline", onOffline);
    netInfo?.removeEventListener?.("change", onNetChange);
    closeCurrentSocket();
  };
}

export const api = {
  async pair(payload: { pin?: string; qr_secret?: string; device_name: string }) {
    const resp = await fetch("/api/auth/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      let detail = translate("api.pair_failed");
      try {
        const j = await resp.json();
        if (j?.detail) detail = String(j.detail);
      } catch {
        // ignore
      }
      throw new ApiError(resp.status, detail);
    }
    const data = (await resp.json()) as {
      device_id: string;
      name: string;
      token: string;
      created_at: number;
    };
    setStoredToken(data.token, data.name);
    return data;
  },

  me: () => apiFetch<{ device: { device_id: string; name: string } }>("/api/auth/me"),

  systemStatus: () => apiFetch<SystemStatus>("/api/system/status"),

  async bootstrap(params?: {
    engine?: "antigravity" | "codex";
    limit?: number;
    per_project?: number;
    q?: string;
    refresh?: boolean;
  }): Promise<BootstrapResult> {
    const engine = params?.engine ?? "antigravity";
    const limit = params?.limit ?? 100;
    const perProject = params?.per_project ?? 3;
    const q = params?.q ?? "";
    const sp = new URLSearchParams();
    sp.set("engine", engine);
    sp.set("limit", String(limit));
    sp.set("per_project", String(perProject));
    if (q) sp.set("q", q);
    if (params?.refresh) sp.set("refresh", "true");

    const reqToken = getStoredToken();
    const reqGen = bootstrapEtagGen;
    const cacheKey = `${engine}:${limit}:${perProject}:${q}`;
    const cachedEtag = bootstrapEtagCache.get(cacheKey);
    const headers: HeadersInit | undefined = cachedEtag
      ? { "If-None-Match": cachedEtag }
      : undefined;

    const resp = await rawApiFetch(`/api/bootstrap?${sp.toString()}`, { headers });
    const nextEtag = resp.headers.get("etag")?.trim() || "";

    if (resp.status === 304) {
      if (bootstrapEtagGen === reqGen && getStoredToken() === reqToken && nextEtag) {
        rememberBootstrapEtag(cacheKey, nextEtag);
      }
      return { notModified: true };
    }
    if (!resp.ok) {
      await throwHttpError(resp);
    }
    const data = (await resp.json()) as BootstrapPayload;
    if (bootstrapEtagGen === reqGen && getStoredToken() === reqToken) {
      if (nextEtag) {
        rememberBootstrapEtag(cacheKey, nextEtag);
      } else {
        bootstrapEtagCache.delete(cacheKey);
      }
    }
    return { notModified: false, data };
  },

  listProjects: (engine: "antigravity" | "codex" = "antigravity") =>
    apiFetch<{ projects: ProjectItem[] }>(`/api/projects?engine=${engine}`),

  listProjectsGrouped: (params?: {
    engine?: "antigravity" | "codex";
    per_project?: number;
    q?: string;
    refresh?: boolean;
  }) => {
    const sp = new URLSearchParams();
    if (params?.engine) sp.set("engine", params.engine);
    sp.set("per_project", String(params?.per_project ?? 3));
    if (params?.q) sp.set("q", params.q);
    if (params?.refresh) sp.set("refresh", "true");
    return apiFetch<{ groups: ProjectConversationGroup[]; project_count: number }>(
      `/api/projects/grouped?${sp.toString()}`
    );
  },

  listModels: (engine: "antigravity" | "codex" = "antigravity") =>
    apiFetch<{ models: ModelItem[]; engine?: "antigravity" | "codex" }>(`/api/models?engine=${engine}`),

  listSkills: (params?: {
    engine?: "antigravity" | "codex";
    project_id?: string;
    conversation_id?: string;
    refresh?: boolean;
  }) => {
    const sp = new URLSearchParams();
    if (params?.engine) sp.set("engine", params.engine);
    if (params?.project_id) sp.set("project_id", params.project_id);
    if (params?.conversation_id) sp.set("conversation_id", params.conversation_id);
    if (params?.refresh) sp.set("refresh", "true");
    const qs = sp.toString();
    return apiFetch<{ skills: SkillItem[]; count: number; project_folder: string }>(
      `/api/skills${qs ? `?${qs}` : ""}`
    );
  },

  getDocumentContent: (params: {
    path: string;
    conversation_id?: string;
    project_id?: string;
  }) => {
    const sp = new URLSearchParams();
    sp.set("path", params.path);
    if (params.conversation_id) sp.set("conversation_id", params.conversation_id);
    if (params.project_id) sp.set("project_id", params.project_id);
    return apiFetch<DocumentContentPayload>(`/api/files/content?${sp.toString()}`);
  },

  getFileInfo: (params: {
    path: string;
    conversation_id?: string;
    project_id?: string;
  }) => {
    const sp = new URLSearchParams();
    sp.set("path", params.path);
    if (params.conversation_id) sp.set("conversation_id", params.conversation_id);
    if (params.project_id) sp.set("project_id", params.project_id);
    return apiFetch<FileInfoPayload>(`/api/files/info?${sp.toString()}`);
  },

  issuePreviewTicket: (payload: {
    path: string;
    conversation_id?: string;
    project_id?: string;
    mode?: "auto" | "html" | "raw";
  }) =>
    apiFetch<PreviewTicketPayload>("/api/preview/ticket", {
      method: "POST",
      body: JSON.stringify({
        path: payload.path,
        conversation_id: payload.conversation_id || "",
        project_id: payload.project_id || "",
        mode: payload.mode || "auto",
      }),
    }),

  openVideoPreview: (payload: {
    path: string;
    conversation_id?: string;
    project_id?: string;
    prefer_hls?: boolean;
  }) =>
    apiFetch<VideoOpenPayload>("/api/preview/video/open", {
      method: "POST",
      body: JSON.stringify({
        path: payload.path,
        conversation_id: payload.conversation_id || "",
        project_id: payload.project_id || "",
        prefer_hls: payload.prefer_hls ?? true,
      }),
    }),

  startVideoHls: (payload: {
    path: string;
    conversation_id?: string;
    project_id?: string;
  }) =>
    apiFetch<VideoHlsPayload>("/api/preview/video/hls", {
      method: "POST",
      body: JSON.stringify({
        path: payload.path,
        conversation_id: payload.conversation_id || "",
        project_id: payload.project_id || "",
      }),
    }),

  buildSmoothVideoUrl: (params: {
    path: string;
    conversation_id?: string;
    project_id?: string;
  }) => {
    const sp = new URLSearchParams();
    sp.set("path", params.path);
    if (params.conversation_id) sp.set("conversation_id", params.conversation_id);
    if (params.project_id) sp.set("project_id", params.project_id);
    return withAuthToken(`/api/files/video/smooth?${sp.toString()}`);
  },

  buildFileRawUrl: (params: {
    path: string;
    conversation_id?: string;
    project_id?: string;
    thumb?: boolean;
    download?: boolean;
  }) => {
    const sp = new URLSearchParams();
    sp.set("path", params.path);
    if (params.conversation_id) sp.set("conversation_id", params.conversation_id);
    if (params.project_id) sp.set("project_id", params.project_id);
    if (params.thumb) sp.set("thumb", "1");
    if (params.download) sp.set("download", "1");
    return withAuthToken(`/api/files/raw?${sp.toString()}`);
  },

  buildPdfPageUrl: (params: {
    path: string;
    page: number;
    dpi?: number;
    conversation_id?: string;
    project_id?: string;
  }) => {
    const sp = new URLSearchParams();
    sp.set("path", params.path);
    sp.set("page", String(params.page));
    if (params.dpi) sp.set("dpi", String(params.dpi));
    if (params.conversation_id) sp.set("conversation_id", params.conversation_id);
    if (params.project_id) sp.set("project_id", params.project_id);
    return withAuthToken(`/api/files/pdf/page?${sp.toString()}`);
  },

  getPushConfig: (endpoint?: string) => {
    const qs = endpoint ? `?endpoint=${encodeURIComponent(endpoint)}` : "";
    return apiFetch<PushConfigPayload>(`/api/push/config${qs}`);
  },

  subscribePush: (payload: { endpoint: string; keys: { p256dh: string; auth: string } }) =>
    apiFetch<{ ok: boolean; subscription_count: number }>("/api/push/subscribe", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  unsubscribePush: (endpoint?: string) =>
    apiFetch<{ ok: boolean; removed: number }>("/api/push/unsubscribe", {
      method: "POST",
      body: JSON.stringify({ endpoint: endpoint || null }),
    }),

  sendTestPush: () =>
    apiFetch<{ ok: boolean; sent: number; failed: number; error?: string }>("/api/push/test", {
      method: "POST",
    }),

  getFaceIdStatus: () => apiFetch<FaceIdStatusPayload>("/api/auth/faceid/status"),

  beginFaceIdRegister: () =>
    apiFetch<Record<string, unknown>>("/api/auth/faceid/register/options", {
      method: "POST",
    }),

  finishFaceIdRegister: (credential: Record<string, unknown>) =>
    apiFetch<{ ok: boolean; enabled: boolean }>("/api/auth/faceid/register/verify", {
      method: "POST",
      body: JSON.stringify({ credential }),
    }),

  beginFaceIdAuth: () =>
    apiFetch<Record<string, unknown>>("/api/auth/faceid/auth/options", {
      method: "POST",
    }),

  finishFaceIdAuth: (credential: Record<string, unknown>) =>
    apiFetch<{ ok: boolean; verified_at: number }>("/api/auth/faceid/auth/verify", {
      method: "POST",
      body: JSON.stringify({ credential }),
    }),

  unlockFaceIdWithPin: (pin: string) =>
    apiFetch<{ ok: boolean }>("/api/auth/faceid/unlock-pin", {
      method: "POST",
      body: JSON.stringify({ pin }),
    }),

  disableFaceId: () =>
    apiFetch<{ ok: boolean; enabled: boolean }>("/api/auth/faceid", {
      method: "DELETE",
    }),

  listConversations: (params?: {
    engine?: "antigravity" | "codex";
    project_id?: string;
    q?: string;
    refresh?: boolean;
    limit?: number;
  }) => {
    const sp = new URLSearchParams();
    if (params?.engine) sp.set("engine", params.engine);
    if (params?.project_id) sp.set("project_id", params.project_id);
    if (params?.q) sp.set("q", params.q);
    if (params?.refresh) sp.set("refresh", "true");
    sp.set("limit", String(params?.limit ?? 80));
    return apiFetch<{ conversations: ConversationItem[]; count: number }>(
      `/api/conversations?${sp.toString()}`
    );
  },

  getConversation: (id: string) =>
    apiFetch<{ conversation: ConversationItem }>(`/api/conversations/${encodeURIComponent(id)}`),

  updateConversation: (
    conversationId: string,
    patch: {
      title?: string;
      pinned?: boolean;
      starred?: boolean;
      archived?: boolean;
      approval_mode?: string;
      reasoning_effort?: string;
    }
  ) =>
    apiFetch<{ conversation: ConversationItem }>(
      `/api/conversations/${encodeURIComponent(conversationId)}`,
      {
        method: "PATCH",
        body: JSON.stringify(patch),
      }
    ),

  getSteps: (
    id: string,
    afterStep = -1,
    includeFull = false,
    limit = 60,
    opts?: StepsQueryOptions
  ) => apiFetch<StepsPayload>(buildStepsUrl(id, afterStep, includeFull, limit, opts)),

  getStepThinking: (conversationId: string, stepIndex: number) =>
    apiFetch<StepThinkingPayload>(
      `/api/conversations/${encodeURIComponent(conversationId)}/steps/${encodeURIComponent(String(stepIndex))}/thinking`
    ),

  prefetchSteps: (
    id: string,
    afterStep = -1,
    includeFull = true,
    limit = 60,
    opts?: StepsQueryOptions
  ): void => {
    if (!id || !getStoredToken()) return;
    const now = Date.now();
    pruneStepsPrefetchCache(now);
    const key = makeStepsPrefetchKey(id, afterStep, includeFull, limit, opts);
    const existing = stepsPrefetchCache.get(key);
    if (existing && now - existing.ts <= PREFETCH_TTL_MS) return;

    const promise = apiFetch<StepsPayload>(
      buildStepsUrl(id, afterStep, includeFull, limit, opts, false)
    ).catch((err) => {
      const cur = stepsPrefetchCache.get(key);
      if (cur && cur.promise === promise) {
        stepsPrefetchCache.delete(key);
      }
      throw err;
    });
    // Prevent unhandled rejection warnings if the user cancels the tap (e.g. starts scrolling)
    promise.catch(() => {});
    stepsPrefetchCache.set(key, { ts: now, promise });
  },

  consumePrefetchedSteps: (
    id: string,
    afterStep = -1,
    includeFull = true,
    limit = 60,
    opts?: StepsQueryOptions
  ): Promise<StepsPayload> | null => {
    const key = makeStepsPrefetchKey(id, afterStep, includeFull, limit, opts);
    const entry = stepsPrefetchCache.get(key);
    if (!entry) return null;
    stepsPrefetchCache.delete(key);
    if (Date.now() - entry.ts > PREFETCH_TTL_MS) return null;
    return entry.promise;
  },

  createConversation: (payload: {
    engine?: "antigravity" | "codex";
    project_id?: string;
    cwd?: string;
    title?: string;
    model?: string;
    reasoning_effort?: string;
    approval_policy?: string;
    prompt: string;
    attachment_ids?: string[];
    client_id?: string;
  }) =>
    apiFetch<{ conversation: ConversationItem }>("/api/conversations", {
      method: "POST",
      headers: payload.client_id ? { "Idempotency-Key": payload.client_id } : undefined,
      body: JSON.stringify(payload),
    }),

  sendMessage: (
    conversationId: string,
    payload: {
      content: string;
      attachment_ids?: string[];
      model?: string;
      reasoning_effort?: string;
      approval_policy?: string;
      client_id?: string;
    }
  ) =>
    apiFetch<{ ok: boolean; conversation_id: string }>(
      `/api/conversations/${encodeURIComponent(conversationId)}/messages`,
      {
        method: "POST",
        headers: payload.client_id ? { "Idempotency-Key": payload.client_id } : undefined,
        body: JSON.stringify(payload),
      }
    ),

  stopConversation: (conversationId: string) =>
    apiFetch<{ ok: boolean; conversation_id: string; stop_requested: boolean; signal_sent: boolean }>(
      `/api/conversations/${encodeURIComponent(conversationId)}/stop`,
      {
        method: "POST",
      }
    ),

  compactConversation: (conversationId: string) =>
    apiFetch<{ ok: boolean }>(`/api/conversations/${encodeURIComponent(conversationId)}/compact`, {
      method: "POST",
    }),

  getFilesDiff: (conversationId: string) =>
    apiFetch<FilesDiffPayload>(`/api/conversations/${encodeURIComponent(conversationId)}/files`),

  async reattachFiles(payload: {
    paths: string[];
    conversation_id?: string;
    project_id?: string;
  }): Promise<{ attachments: UploadedAttachment[]; skipped: string[] }> {
    return apiFetch<{ attachments: UploadedAttachment[]; skipped: string[] }>(
      "/api/attachments/reattach",
      {
        method: "POST",
        body: JSON.stringify(payload),
      }
    );
  },

  async uploadFiles(
    rawFiles: File[],
    opts: { project_id?: string; conversation_id?: string } = {}
  ): Promise<UploadedAttachment[]> {
    const fd = new FormData();
    if (opts.project_id) fd.append("project_id", opts.project_id);
    if (opts.conversation_id) fd.append("conversation_id", opts.conversation_id);
    for (const raw of rawFiles) {
      const prepared = await maybeCompressImage(raw);
      fd.append("files", prepared, prepared.name);
    }
    const res = await apiFetch<{ attachments: UploadedAttachment[] }>("/api/attachments/upload", {
      method: "POST",
      body: fd,
    });
    return res.attachments;
  },

  openStepsStream(
    conversationId: string,
    getAfterStep: () => number,
    onUpdate: (payload: StepsPayload) => void,
    opts?: {
      slim?: boolean;
      includeThinking?: boolean;
      onStateChange?: (state: ConnectionState) => void;
      onReconnected?: (wasVisibleDisconnect: boolean) => void;
    }
  ): () => void {
    return createResilientEventSource({
      buildUrl: () => {
        const sp = new URLSearchParams();
        sp.set("after_step", String(getAfterStep()));
        if (opts?.slim !== undefined) {
          sp.set("slim", String(opts.slim));
        }
        if (opts?.includeThinking !== undefined) {
          sp.set("include_thinking", String(opts.includeThinking));
        }
        return withAuthToken(
          `/api/conversations/${encodeURIComponent(conversationId)}/stream?${sp.toString()}`
        );
      },
      attachListeners: (nextEs, markAlive) => {
        nextEs.addEventListener("update", (ev) => {
          markAlive();
          try {
            const parsed = JSON.parse((ev as MessageEvent).data) as StepsPayload;
            onUpdate(parsed);
          } catch {
            // ignore malformed chunk
          }
        });
      },
      onStateChange: opts?.onStateChange,
      onReconnected: opts?.onReconnected,
    });
  },

  getPendingEvents: () =>
    apiFetch<{
      notifications: AgentNotification[];
      unread_count: number;
      approvals: PendingApprovalItem[];
      questions?: PendingQuestionItem[];
      online_clients: number;
    }>("/api/events/pending"),

  decideApproval: (approvalId: string, decision: "allow" | "deny", reason?: string) =>
    apiFetch<{ ok: boolean }>(`/api/approvals/${encodeURIComponent(approvalId)}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, reason }),
    }),

  answerQuestion: (
    questionId: string,
    answers: Record<string, string[]>,
    cancelled = false,
    reason?: string
  ) =>
    apiFetch<{ ok: boolean }>(`/api/questions/${encodeURIComponent(questionId)}/answer`, {
      method: "POST",
      body: JSON.stringify({ answers, cancelled, reason }),
    }),

  markNotificationRead: (notificationId: string) =>
    apiFetch<{ ok: boolean }>(`/api/notifications/${encodeURIComponent(notificationId)}/read`, {
      method: "POST",
    }),

  markConversationNotificationsRead: (conversationId: string) =>
    apiFetch<{ ok: boolean; marked: number }>(
      `/api/notifications/read-conversation/${encodeURIComponent(conversationId)}`,
      {
        method: "POST",
      }
    ),

  clearNotifications: () =>
    apiFetch<{ ok: boolean }>("/api/notifications/clear", { method: "POST" }),

  openGlobalEventsStream(handlers: {
    onInit?: (data: {
      notifications: AgentNotification[];
      approvals: PendingApprovalItem[];
      questions?: PendingQuestionItem[];
    }) => void;
    onNotification?: (item: AgentNotification) => void;
    onNotificationsRead?: (data: { ids: string[]; conversation_id: string }) => void;
    onConversationState?: (data: { conversation_id: string; run_state: string }) => void;
    onApprovalRequest?: (item: PendingApprovalItem) => void;
    onApprovalResolved?: (data: { id: string; decision: string }) => void;
    onQuestionRequest?: (item: PendingQuestionItem) => void;
    onQuestionResolved?: (data: { id: string; answered: boolean; mode: string }) => void;
    onCleared?: () => void;
    onStateChange?: (state: ConnectionState) => void;
    onReconnected?: (wasVisibleDisconnect: boolean) => void;
  }): () => void {
    return createResilientEventSource({
      buildUrl: () => withAuthToken("/api/events/stream"),
      attachListeners: (nextEs, markAlive) => {
        nextEs.addEventListener("init", (ev) => {
          markAlive();
          try {
            handlers.onInit?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("notification", (ev) => {
          markAlive();
          try {
            handlers.onNotification?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("notifications_read", (ev) => {
          markAlive();
          try {
            handlers.onNotificationsRead?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("conversation_state", (ev) => {
          markAlive();
          try {
            handlers.onConversationState?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("approval_request", (ev) => {
          markAlive();
          try {
            handlers.onApprovalRequest?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("approval_resolved", (ev) => {
          markAlive();
          try {
            handlers.onApprovalResolved?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("question_request", (ev) => {
          markAlive();
          try {
            handlers.onQuestionRequest?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("question_resolved", (ev) => {
          markAlive();
          try {
            handlers.onQuestionResolved?.(JSON.parse((ev as MessageEvent).data));
          } catch {
            // ignore
          }
        });
        nextEs.addEventListener("notifications_cleared", () => {
          markAlive();
          handlers.onCleared?.();
        });
      },
      onStateChange: handlers.onStateChange,
      onReconnected: handlers.onReconnected,
    });
  },
};
