import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  AgentEngine,
  AgentNotification,
  ContextMetrics,
  ConversationItem,
  ModelItem,
  ModifiedFile,
  PendingApprovalItem,
  PendingQuestionItem,
  ProjectConversationGroup,
  ProjectItem,
  SystemStatus,
  UploadedAttachment,
} from "./types";
import { api, ApiError, clearStoredToken, getStoredToken, type ConnectionState } from "./lib/api";
import { useI18n } from "./lib/i18n";
import { getStoredEngine, mirrorCache, setStoredEngine } from "./lib/cache";
import {
  disableFaceIdLock,
  getLocalFaceIdPref,
  registerFaceIdLock,
  setCachedFaceIdCredIds,
  setLocalFaceIdPref,
} from "./lib/faceid";
import {
  disableSystemPush,
  enableSystemPush,
  getCurrentPushSubscription,
} from "./lib/push";
import { PairingView } from "./components/PairingView";
import { HomeView } from "./components/HomeView";
import { ChatView } from "./components/ChatView";
import { FloatingBubble, NotificationBellButton } from "./components/FloatingBubble";
import { ApprovalModal } from "./components/ApprovalModal";
import { QuestionModal } from "./components/QuestionModal";
import { FaceIdLockScreen } from "./components/FaceIdLockScreen";
import { DynamicIslandToast } from "./components/DynamicIslandToast";
import { lazyWithChunkRetry, SheetErrorBoundary } from "./lib/lazyRetry";
import { ViewErrorBoundary } from "./components/ViewErrorBoundary";
import { useBackHandler } from "./lib/backStack";
import {
  isAndroidDevice,
  isLowEndAndroid,
  type BeforeInstallPromptEvent,
} from "./lib/platform";

const LazyNewChatSheet = lazyWithChunkRetry(() =>
  import("./components/NewChatSheet").then((m) => ({ default: m.NewChatSheet }))
);

function sameContextMetrics(
  a: Partial<ContextMetrics> | null | undefined,
  b: ContextMetrics | undefined
): boolean {
  if (b === undefined) return true;
  if (a === b) return true;
  if (!a) return false;
  return (
    a.model === b.model &&
    a.context_used_tokens === b.context_used_tokens &&
    a.context_limit_tokens === b.context_limit_tokens &&
    a.context_used_percent === b.context_used_percent &&
    a.cache_hit_rate === b.cache_hit_rate &&
    a.cache_read_tokens === b.cache_read_tokens &&
    a.last_input_tokens === b.last_input_tokens &&
    a.last_output_tokens === b.last_output_tokens &&
    a.cumulative_total_tokens === b.cumulative_total_tokens &&
    a.cumulative_new_tokens === b.cumulative_new_tokens &&
    a.model_calls === b.model_calls &&
    a.user_turns === b.user_turns
  );
}

function sameModifiedFiles(
  a: ModifiedFile[] | undefined,
  b: ModifiedFile[] | undefined
): boolean {
  if (b === undefined) return true;
  if (a === b) return true;
  if (!a || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (
      a[i].path !== b[i].path ||
      a[i].name !== b[i].name ||
      a[i].edit_count !== b[i].edit_count ||
      a[i].last_step !== b[i].last_step ||
      a[i].last_tool !== b[i].last_tool ||
      a[i].updated_at !== b[i].updated_at
    ) {
      return false;
    }
  }
  return true;
}

function hasConversationMetaDiff(
  c: ConversationItem,
  patch: { run_state?: string; context?: ContextMetrics; modified_files?: ModifiedFile[] }
): boolean {
  if (patch.run_state !== undefined && patch.run_state !== c.run_state) return true;
  if (!sameContextMetrics(c.context, patch.context)) return true;
  if (!sameModifiedFiles(c.modified_files, patch.modified_files)) return true;
  return false;
}

function applyConversationMetaPatch(
  c: ConversationItem,
  patch: { run_state?: string; context?: ContextMetrics; modified_files?: ModifiedFile[] }
): ConversationItem {
  return {
    ...c,
    run_state: patch.run_state ?? c.run_state,
    context: patch.context ?? c.context,
    context_used_percent: patch.context?.context_used_percent ?? c.context_used_percent,
    modified_files: patch.modified_files ?? c.modified_files,
  };
}

export default function App() {
  const { t } = useI18n();
  const tRef = useRef(t);
  tRef.current = t;
  const initialPairSecret = useMemo(() => {
    const sp = new URLSearchParams(window.location.search);
    return sp.get("pair") || "";
  }, []);

  const initialDeepLinkCid = useMemo(() => {
    const sp = new URLSearchParams(window.location.search);
    return sp.get("cid") || "";
  }, []);

  const [paired, setPaired] = useState<boolean>(() => Boolean(getStoredToken()));
  const [activeEngine, setActiveEngine] = useState<AgentEngine>(() => getStoredEngine());
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [projectGroups, setProjectGroups] = useState<ProjectConversationGroup[]>([]);
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [models, setModels] = useState<ModelItem[]>([]);
  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null);
  const [viewMode, setViewMode] = useState<"projects" | "recent">("projects");
  const [homeSearchText, setHomeSearchText] = useState("");
  const [collapsedProjects, setCollapsedProjects] = useState<Record<string, boolean>>({});
  const [expandedAllByProject, setExpandedAllByProject] = useState<
    Record<string, ConversationItem[]>
  >({});
  const homeScrollTopRef = useRef<number>(0);
  const [newChatPresetProjectId, setNewChatPresetProjectId] = useState<string>("");
  const [activeConversationId, setActiveConversationId] = useState<string | null>(
    () => initialDeepLinkCid || null
  );
  const [selectedConversationCache, setSelectedConversationCache] =
    useState<ConversationItem | null>(null);
  const [newChatOpen, setNewChatOpen] = useState(false);
  const [newChatEverOpened, setNewChatEverOpened] = useState(false);
  const [notifications, setNotifications] = useState<AgentNotification[]>([]);
  const [approvals, setApprovals] = useState<PendingApprovalItem[]>([]);
  const [questions, setQuestions] = useState<PendingQuestionItem[]>([]);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [updateAvailable, setUpdateAvailable] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [connectionState, setConnectionState] = useState<ConnectionState>("connected");
  const [pushEnabled, setPushEnabled] = useState(false);
  const [pushBusy, setPushBusy] = useState(false);
  const [faceIdEnabled, setFaceIdEnabled] = useState<boolean>(() => getLocalFaceIdPref());
  const [faceIdBusy, setFaceIdBusy] = useState(false);
  const [appLocked, setAppLocked] = useState<boolean>(
    () => Boolean(getStoredToken()) && getLocalFaceIdPref() && window.isSecureContext
  );
  const [toast, setToast] = useState<string>("");
  const toastTimerRef = useRef<number | null>(null);
  const activeConversationIdRef = useRef<string | null>(null);
  const hiddenAtRef = useRef<number>(0);
  const faceIdEnabledRef = useRef<boolean>(faceIdEnabled);
  const conversationsRef = useRef<ConversationItem[]>(conversations);
  const projectGroupsRef = useRef<ProjectConversationGroup[]>(projectGroups);
  const notificationsRef = useRef<AgentNotification[]>(notifications);
  const modelsCountRef = useRef<number>(models.length);
  const visibleSyncCountRef = useRef<number>(0);
  const lastSavedConvsRef = useRef<ConversationItem[]>(conversations);
  const lastSavedGroupsRef = useRef<ProjectConversationGroup[]>(projectGroups);
  const lastSwUpdateCheckRef = useRef<number>(0);
  const metaCacheTimerRef = useRef<number | null>(null);
  const activeEngineRef = useRef<AgentEngine>(activeEngine);
  const engineSwitchGenRef = useRef<number>(0);

  activeEngineRef.current = activeEngine;
  conversationsRef.current = conversations;
  projectGroupsRef.current = projectGroups;
  notificationsRef.current = notifications;
  modelsCountRef.current = models.length;

  const availableEngines = useMemo<AgentEngine[]>(() => {
    const raw = systemStatus?.available_engines;
    if (raw && raw.length > 0) return raw;
    if (systemStatus?.codex_bridge?.available || activeEngine === "codex") {
      return ["antigravity", "codex"];
    }
    return ["antigravity"];
  }, [systemStatus, activeEngine]);

  const flushMetaCacheNow = useCallback(() => {
    if (metaCacheTimerRef.current !== null) {
      window.clearTimeout(metaCacheTimerRef.current);
      metaCacheTimerRef.current = null;
    }
    const eng = activeEngineRef.current;
    if (conversationsRef.current !== lastSavedConvsRef.current) {
      lastSavedConvsRef.current = conversationsRef.current;
      mirrorCache.setConversations(conversationsRef.current, eng);
    }
    if (projectGroupsRef.current !== lastSavedGroupsRef.current) {
      lastSavedGroupsRef.current = projectGroupsRef.current;
      mirrorCache.setProjectGroups(projectGroupsRef.current, eng);
    }
  }, []);

  // Debounced 1000ms mirrorCache persistence strictly outside React setState updaters
  useEffect(() => {
    const convDirty = conversations !== lastSavedConvsRef.current;
    const groupDirty = projectGroups !== lastSavedGroupsRef.current;
    if (!convDirty && !groupDirty) return;
    if (metaCacheTimerRef.current !== null) {
      window.clearTimeout(metaCacheTimerRef.current);
    }
    const engAtSchedule = activeEngineRef.current;
    metaCacheTimerRef.current = window.setTimeout(() => {
      metaCacheTimerRef.current = null;
      if (activeEngineRef.current !== engAtSchedule) return;
      if (conversationsRef.current !== lastSavedConvsRef.current) {
        lastSavedConvsRef.current = conversationsRef.current;
        mirrorCache.setConversations(conversationsRef.current, engAtSchedule);
      }
      if (projectGroupsRef.current !== lastSavedGroupsRef.current) {
        lastSavedGroupsRef.current = projectGroupsRef.current;
        mirrorCache.setProjectGroups(projectGroupsRef.current, engAtSchedule);
      }
    }, 1000);
  }, [conversations, projectGroups]);

  useEffect(() => {
    return () => {
      flushMetaCacheNow();
    };
  }, [flushMetaCacheNow]);

  useEffect(() => {
    faceIdEnabledRef.current = faceIdEnabled;
  }, [faceIdEnabled]);

  useEffect(() => {
    activeConversationIdRef.current = activeConversationId;
  }, [activeConversationId]);

  const markConversationReadNow = useCallback((cid: string | null) => {
    if (!cid) return;
    const hasUnread = notificationsRef.current.some(
      (n) => !n.read && n.conversation_id === cid
    );
    if (!hasUnread) return;
    notificationsRef.current = notificationsRef.current.filter(
      (n) => n.conversation_id !== cid
    );
    setNotifications((prev) => {
      const hasAny = prev.some((n) => n.conversation_id === cid);
      return hasAny ? prev.filter((n) => n.conversation_id !== cid) : prev;
    });
    api.markConversationNotificationsRead(cid).catch(() => {});
  }, []);

  // Automatically clear all unread notifications for the conversation being viewed
  useEffect(() => {
    if (!paired || !activeConversationId) return;
    markConversationReadNow(activeConversationId);
  }, [paired, activeConversationId, markConversationReadNow]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => setToast(""), 2400);
  }, []);

  // Derive per-conversation unread status & timestamp directly from unread task notifications
  // so HomeView green dots stay 100% synced with the top-bar bell and newly finished tasks jump to #1.
  const unreadMetaByConvId = useMemo(() => {
    const map: Record<string, { kind: "task_done" | "task_error"; createdAt: number }> = {};
    for (const n of notifications) {
      if (n.read || !n.conversation_id) continue;
      const cur = map[n.conversation_id];
      const kind: "task_done" | "task_error" = n.kind === "task_error" ? "task_error" : "task_done";
      const createdAt = Number(n.created_at || 0);
      if (!cur) {
        map[n.conversation_id] = { kind, createdAt };
      } else {
        map[n.conversation_id] = {
          kind: cur.kind === "task_error" || kind === "task_error" ? "task_error" : "task_done",
          createdAt: Math.max(cur.createdAt, createdAt),
        };
      }
    }
    return map;
  }, [notifications]);

  // Tag low-end Android devices for lighter backdrop blur & capture Chromium PWA install prompt
  useEffect(() => {
    const html = document.documentElement;
    if (isAndroidDevice()) {
      html.classList.add("agy-android");
    }
    if (isLowEndAndroid()) {
      html.classList.add("agy-android-lite");
    }
    const onBeforeInstall = (ev: Event) => {
      ev.preventDefault();
      setInstallPrompt(ev as BeforeInstallPromptEvent);
    };
    const onAppInstalled = () => {
      setInstallPrompt(null);
      showToast(tRef.current("home.installed_ok"));
    };
    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    window.addEventListener("appinstalled", onAppInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
      window.removeEventListener("appinstalled", onAppInstalled);
    };
  }, [showToast]);

  const handleInstallApp = useCallback(async () => {
    if (!installPrompt) return;
    try {
      await installPrompt.prompt();
      const choice = await installPrompt.userChoice;
      if (choice.outcome === "accepted") {
        setInstallPrompt(null);
      }
    } catch {
      // ignore dismissed or expired install prompt
    }
  }, [installPrompt]);

  // Sync root frame strictly to iOS & Android visualViewport so tapping any input lifts the
  // composer cleanly above the software keyboard and restores full height after dismissal.
  useEffect(() => {
    const vv = window.visualViewport;
    const rootStyle = document.documentElement.style;

    function syncVisualViewport() {
      const h = vv ? vv.height : window.innerHeight;
      const top = vv ? vv.offsetTop : 0;
      if (h > 0) {
        rootStyle.setProperty("--vvh", `${Math.max(200, Math.round(h))}px`);
      }
      rootStyle.setProperty("--vv-top", `${Math.max(0, Math.round(top))}px`);
    }

    function handleFocusOut() {
      window.setTimeout(() => {
        const ae = document.activeElement;
        const stillEditing =
          ae instanceof HTMLInputElement ||
          ae instanceof HTMLTextAreaElement ||
          ae instanceof HTMLSelectElement;
        if (stillEditing) return;
        if (window.scrollY !== 0 || window.scrollX !== 0) {
          window.scrollTo(0, 0);
        }
        rootStyle.setProperty("--vv-top", "0px");
        if (vv) {
          rootStyle.setProperty("--vvh", `${Math.max(200, Math.round(vv.height))}px`);
        } else {
          rootStyle.removeProperty("--vvh");
        }
      }, 90);
    }

    syncVisualViewport();
    vv?.addEventListener("resize", syncVisualViewport);
    vv?.addEventListener("scroll", syncVisualViewport);
    window.addEventListener("resize", syncVisualViewport);
    window.addEventListener("orientationchange", syncVisualViewport);
    window.addEventListener("focusout", handleFocusOut);
    return () => {
      vv?.removeEventListener("resize", syncVisualViewport);
      vv?.removeEventListener("scroll", syncVisualViewport);
      window.removeEventListener("resize", syncVisualViewport);
      window.removeEventListener("orientationchange", syncVisualViewport);
      window.removeEventListener("focusout", handleFocusOut);
    };
  }, []);

  // Listen for new Service Worker versions so users never have to swipe-kill the PWA
  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;
    let regRef: ServiceWorkerRegistration | null = null;
    navigator.serviceWorker
      .getRegistration()
      .then((reg) => {
        if (!reg) return;
        regRef = reg;
        if (reg.waiting) setUpdateAvailable(true);
        reg.addEventListener("updatefound", () => {
          const nw = reg.installing;
          if (!nw) return;
          nw.addEventListener("statechange", () => {
            if (nw.state === "installed" && navigator.serviceWorker.controller) {
              setUpdateAvailable(true);
            }
          });
        });
      })
      .catch(() => {});

    const onController = () => setUpdateAvailable(true);
    const onSwMessage = (ev: MessageEvent) => {
      if (ev.data?.type === "OPEN_CONVERSATION" && ev.data?.conversation_id) {
        const cid = String(ev.data.conversation_id);
        setNotificationsOpen(false);
        setActiveConversationId(cid);
      }
    };
    navigator.serviceWorker.addEventListener("controllerchange", onController);
    navigator.serviceWorker.addEventListener("message", onSwMessage);
    return () => {
      navigator.serviceWorker.removeEventListener("controllerchange", onController);
      navigator.serviceWorker.removeEventListener("message", onSwMessage);
      void regRef;
    };
  }, []);

  // Clean `?cid=` or cache-busting `?_r=` from URL bar once consumed
  useEffect(() => {
    const sp = new URLSearchParams(window.location.search);
    if (initialDeepLinkCid || sp.has("_r")) {
      window.history.replaceState({}, "", "/");
    }
  }, [initialDeepLinkCid]);

  // Sync Push & Face ID state from server after pairing
  useEffect(() => {
    if (!paired) return;
    let cancelled = false;
    (async () => {
      try {
        const sub = await getCurrentPushSubscription();
        const pushCfg = await api.getPushConfig(sub?.endpoint);
        if (!cancelled) {
          setPushEnabled(Boolean(sub && pushCfg.subscribed));
        }
      } catch {
        // ignore
      }
      if (window.isSecureContext) {
        try {
          const fid = await api.getFaceIdStatus();
          if (!cancelled) {
            setFaceIdEnabled(Boolean(fid.enabled));
            setLocalFaceIdPref(Boolean(fid.enabled));
            if (fid.enabled && Array.isArray(fid.credential_ids) && fid.credential_ids.length > 0) {
              setCachedFaceIdCredIds(fid.credential_ids);
            }
            if (!fid.enabled) setAppLocked(false);
          }
        } catch {
          // ignore
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [paired]);

  const handleTogglePush = useCallback(async () => {
    setPushBusy(true);
    try {
      if (pushEnabled) {
        const res = await disableSystemPush();
        if (res.ok) setPushEnabled(false);
        showToast(res.message);
      } else {
        const res = await enableSystemPush();
        if (res.ok) setPushEnabled(true);
        showToast(res.message);
      }
    } catch (err: unknown) {
      showToast(err instanceof ApiError ? err.message : t("push.setup_failed"));
    } finally {
      setPushBusy(false);
    }
  }, [pushEnabled, showToast, t]);

  const handleTestPush = useCallback(async () => {
    setPushBusy(true);
    try {
      const res = await api.sendTestPush();
      showToast(
        res.ok
          ? t("push.test_ok")
          : t("push.test_fail", { reason: res.error || t("push.test_fail_default") })
      );
    } catch (err: unknown) {
      showToast(err instanceof ApiError ? err.message : t("push.test_err"));
    } finally {
      setPushBusy(false);
    }
  }, [showToast, t]);

  const handleToggleFaceId = useCallback(async () => {
    setFaceIdBusy(true);
    try {
      if (faceIdEnabled) {
        await disableFaceIdLock();
        setFaceIdEnabled(false);
        setAppLocked(false);
        showToast(t("faceid.disabled_ok"));
      } else {
        const res = await registerFaceIdLock();
        if (res.ok) setFaceIdEnabled(true);
        showToast(res.message);
      }
    } catch (err: unknown) {
      showToast(
        err instanceof ApiError
          ? err.message
          : err instanceof Error && err.name === "NotAllowedError"
          ? t("faceid.bind_canceled")
          : t("faceid.setup_failed")
      );
    } finally {
      setFaceIdBusy(false);
    }
  }, [faceIdEnabled, showToast, t]);

  const handleHardReload = useCallback(async () => {
    showToast(t("app.reloading"));
    try {
      // Only clear unhashed shell caches; preserve `agy-mobile-assets-v2` (content-hashed
      // immutable vendor/chunk bundles + icons) so reloads don't re-download ~130kB of unchanged JS.
      if ("caches" in window) {
        const keys = await caches.keys();
        await Promise.all(
          keys.filter((k) => k !== "agy-mobile-assets-v2").map((k) => caches.delete(k))
        );
      }
      if ("serviceWorker" in navigator) {
        const reg = await navigator.serviceWorker.getRegistration();
        if (reg) {
          const activateWorker = (worker: ServiceWorker, capMs: number) =>
            new Promise<void>((resolve) => {
              let settled = false;
              const onCtrl = () => {
                if (!settled) {
                  settled = true;
                  window.clearTimeout(timer);
                  navigator.serviceWorker.removeEventListener("controllerchange", onCtrl);
                  resolve();
                }
              };
              const timer = window.setTimeout(() => {
                if (!settled) {
                  settled = true;
                  navigator.serviceWorker.removeEventListener("controllerchange", onCtrl);
                  resolve();
                }
              }, capMs);
              navigator.serviceWorker.addEventListener("controllerchange", onCtrl);
              if (worker.state === "installed") {
                worker.postMessage({ type: "SKIP_WAITING" });
              } else {
                worker.addEventListener("statechange", () => {
                  if (worker.state === "installed") {
                    worker.postMessage({ type: "SKIP_WAITING" });
                  } else if (worker.state === "activated") {
                    onCtrl();
                  }
                });
              }
            });

          if (reg.waiting) {
            // New SW is already downloaded & waiting — activate immediately without an extra /sw.js RTT
            await activateWorker(reg.waiting, 450);
          } else {
            // Bound reg.update() so high-RTT tunnels never stall navigation reload
            await Promise.race([
              reg.update().catch(() => {}),
              new Promise<void>((resolve) => window.setTimeout(resolve, 900)),
            ]);
            const targetSw = reg.waiting || reg.installing;
            if (targetSw) {
              await activateWorker(targetSw, 450);
            }
          }
        }
      }
    } catch {
      // proceed to reload anyway
    }
    // Single cache-busting navigation directly fetches fresh index.html (no wasted duplicate fetch)
    window.location.replace(`/?_r=${Date.now()}`);
  }, [showToast, t]);

  const handleAuthExpired = useCallback(() => {
    clearStoredToken();
    setPaired(false);
    showToast(tRef.current("app.auth_expired"));
  }, [showToast]);

  const refreshHomeData = useCallback(
    async (forceServerSync = false, explicitEngine?: AgentEngine) => {
      if (!getStoredToken()) return;
      const targetEngine = explicitEngine ?? activeEngineRef.current;
      const reqGen = engineSwitchGenRef.current;
      const showSpinner =
        forceServerSync ||
        (conversationsRef.current.length === 0 && projectGroupsRef.current.length === 0);
      if (showSpinner) {
        visibleSyncCountRef.current += 1;
        setSyncing(true);
      }
      try {
        const res = await api.bootstrap({
          engine: targetEngine,
          limit: 100,
          per_project: 3,
          refresh: forceServerSync,
        });
        if (engineSwitchGenRef.current !== reqGen || activeEngineRef.current !== targetEngine) {
          return;
        }
        if (res.notModified) {
          return;
        }
        const boot = res.data;
        const byId = new Map<string, ConversationItem>();
        for (const c of boot.conversations) {
          byId.set(c.id, c);
        }
        const nextConvs: ConversationItem[] = [];
        for (const id of boot.recent_ids) {
          const item = byId.get(id);
          if (item) nextConvs.push(item);
        }
        const nextGroups: ProjectConversationGroup[] = boot.groups.map((g) => {
          const groupConvs: ConversationItem[] = [];
          for (const id of g.conversation_ids) {
            const item = byId.get(id);
            if (item) groupConvs.push(item);
          }
          return {
            project_id: g.project_id,
            project_name: g.project_name,
            primary_folder: g.primary_folder,
            total_count: g.total_count,
            running_count: g.running_count,
            last_active_at: g.last_active_at,
            has_more: g.has_more,
            conversations: groupConvs,
          };
        });
        conversationsRef.current = nextConvs;
        projectGroupsRef.current = nextGroups;
        lastSavedConvsRef.current = nextConvs;
        lastSavedGroupsRef.current = nextGroups;
        if (metaCacheTimerRef.current !== null) {
          window.clearTimeout(metaCacheTimerRef.current);
          metaCacheTimerRef.current = null;
        }
        setConversations(nextConvs);
        setProjectGroups(nextGroups);
        setProjects(boot.projects);
        setSystemStatus(boot.system_status);
        mirrorCache.setConversations(nextConvs, targetEngine);
        mirrorCache.setProjectGroups(nextGroups, targetEngine);
        mirrorCache.setProjects(boot.projects, targetEngine);
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 401) {
          handleAuthExpired();
        }
      } finally {
        if (showSpinner) {
          visibleSyncCountRef.current = Math.max(0, visibleSyncCountRef.current - 1);
          if (visibleSyncCountRef.current === 0) {
            setSyncing(false);
          }
        }
      }
    },
    [handleAuthExpired]
  );

  // Instant boot from IndexedDB (<50ms zero blank screen), then silent background sync
  useEffect(() => {
    if (!paired) return;
    let cancelled = false;

    async function hydrateFromMirror() {
      const bootEngine = activeEngineRef.current;
      const [cachedConvs, cachedGroups, cachedProjs, cachedModels, viewState] = await Promise.all([
        mirrorCache.getConversations(bootEngine),
        mirrorCache.getProjectGroups(bootEngine),
        mirrorCache.getProjects(bootEngine),
        mirrorCache.getModels(bootEngine),
        mirrorCache.getLastViewState(),
      ]);
      if (cancelled) return;
      if (cachedConvs?.length) {
        conversationsRef.current = cachedConvs;
        lastSavedConvsRef.current = cachedConvs;
        setConversations(cachedConvs);
      }
      if (cachedGroups?.length) {
        projectGroupsRef.current = cachedGroups;
        lastSavedGroupsRef.current = cachedGroups;
        setProjectGroups(cachedGroups);
      }
      if (cachedProjs?.length) setProjects(cachedProjs);
      if (cachedModels?.length) setModels(cachedModels);
      if (viewState) {
        if (viewState.viewMode === "recent" || viewState.viewMode === "projects") {
          setViewMode(viewState.viewMode);
        }
        if (!initialDeepLinkCid) {
          setActiveConversationId(viewState.activeConversationId || null);
        }
      }
      // Background network sync (never blanks existing list)
      refreshHomeData(false, bootEngine);
      api
        .listModels(bootEngine)
        .then((r) => {
          if (!cancelled && activeEngineRef.current === bootEngine && r.models.length > 0) {
            setModels(r.models);
            mirrorCache.setModels(r.models, bootEngine);
          }
        })
        .catch(() => {});
    }

    hydrateFromMirror();

    // Silent foreground refresh + zero-power background SSE disconnect
    let closeEvents: (() => void) | null = null;
    function connectEvents() {
      if (closeEvents) closeEvents();
      closeEvents = api.openGlobalEventsStream({
        onInit: (data) => {
          if (cancelled) return;
          const activeId = activeConversationIdRef.current;
          const incomingUnread = (data.notifications || []).filter((n) => !n.read);
          if (activeId && document.visibilityState === "visible") {
            const hasActiveUnread = incomingUnread.some((n) => n.conversation_id === activeId);
            if (hasActiveUnread) {
              api.markConversationNotificationsRead(activeId).catch(() => {});
            }
            setNotifications(incomingUnread.filter((n) => n.conversation_id !== activeId));
          } else {
            setNotifications(incomingUnread);
          }
          setApprovals(data.approvals || []);
          setQuestions(data.questions || []);
        },
        onNotification: (item) => {
          if (cancelled) return;
          const activeId = activeConversationIdRef.current;
          // If the user is actively reading this exact conversation in foreground, mark read immediately
          if (
            activeId &&
            item.conversation_id === activeId &&
            document.visibilityState === "visible"
          ) {
            api.markConversationNotificationsRead(activeId).catch(() => {});
            setNotifications((prev) => prev.filter((n) => n.conversation_id !== activeId));
            refreshHomeData(false);
            return;
          }
          setNotifications((prev) =>
            [
              item,
              ...prev.filter(
                (n) => n.id !== item.id && n.conversation_id !== item.conversation_id
              ),
            ].slice(0, 30)
          );
          refreshHomeData(false);
        },
        onNotificationsRead: ({ ids, conversation_id }) => {
          if (cancelled) return;
          const idSet = new Set(ids || []);
          setNotifications((prev) =>
            prev.filter(
              (n) =>
                !idSet.has(n.id) &&
                (!conversation_id || n.conversation_id !== conversation_id)
            )
          );
        },
        onConversationState: ({ conversation_id, run_state }) => {
          if (cancelled || !conversation_id || !run_state) return;
          setConversations((prev) => {
            let touched = false;
            const next = prev.map((c) => {
              if (c.id !== conversation_id || c.run_state === run_state) return c;
              touched = true;
              return { ...c, run_state };
            });
            return touched ? next : prev;
          });
          setProjectGroups((prev) => {
            let anyTouched = false;
            const next = prev.map((g) => {
              let touched = false;
              let runningDelta = 0;
              const nextConvs = g.conversations.map((c) => {
                if (c.id !== conversation_id || c.run_state === run_state) return c;
                touched = true;
                const wasRunning = c.run_state === "RUN_STATE_RUNNING";
                const isNowRunning = run_state === "RUN_STATE_RUNNING";
                if (wasRunning && !isNowRunning) runningDelta -= 1;
                else if (!wasRunning && isNowRunning) runningDelta += 1;
                return { ...c, run_state };
              });
              if (!touched) return g;
              anyTouched = true;
              const runningCount =
                runningDelta !== 0
                  ? Math.max(0, g.running_count + runningDelta)
                  : g.running_count;
              return { ...g, conversations: nextConvs, running_count: runningCount };
            });
            return anyTouched ? next : prev;
          });
        },
        onApprovalRequest: (ap) => {
          if (cancelled) return;
          setApprovals((prev) => [ap, ...prev.filter((a) => a.id !== ap.id)]);
        },
        onApprovalResolved: ({ id }) => {
          if (cancelled) return;
          setApprovals((prev) => prev.filter((a) => a.id !== id));
        },
        onQuestionRequest: (q) => {
          if (cancelled) return;
          setQuestions((prev) => [q, ...prev.filter((x) => x.id !== q.id)]);
        },
        onQuestionResolved: ({ id }) => {
          if (cancelled) return;
          setQuestions((prev) => prev.filter((x) => x.id !== id));
        },
        onCleared: () => {
          if (!cancelled) setNotifications([]);
        },
        onStateChange: (st) => {
          if (!cancelled) setConnectionState(st);
        },
        onReconnected: (wasVisibleDisconnect) => {
          if (!cancelled) {
            setConnectionState("connected");
            if (wasVisibleDisconnect) {
              showToast(tRef.current("app.reconnected"));
            }
            refreshHomeData(false);
          }
        },
      });
    }

    connectEvents();

    let lastWakeAt = Date.now();

    function onVisibilityChange() {
      if (document.visibilityState === "hidden") {
        hiddenAtRef.current = Date.now();
        if (closeEvents) {
          closeEvents();
          closeEvents = null;
        }
        return;
      }
      if (document.visibilityState === "visible") {
        lastWakeAt = Date.now();
        // Re-lock with Face ID if backgrounded for >= 15s (avoids locking during brief iOS Photo/File pickers)
        if (
          faceIdEnabledRef.current &&
          window.isSecureContext &&
          hiddenAtRef.current > 0 &&
          Date.now() - hiddenAtRef.current >= 15_000
        ) {
          setAppLocked(true);
        }
        hiddenAtRef.current = 0;
        if (activeConversationIdRef.current) {
          markConversationReadNow(activeConversationIdRef.current);
        }
        refreshHomeData(false);
        connectEvents();
      }
    }
    function onPageShow(ev: PageTransitionEvent) {
      if (!ev.persisted || document.visibilityState !== "visible") return;
      if (Date.now() - lastWakeAt < 800 && closeEvents) return;
      lastWakeAt = Date.now();
      if (activeConversationIdRef.current) {
        markConversationReadNow(activeConversationIdRef.current);
      }
      refreshHomeData(false);
      connectEvents();
    }
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("pageshow", onPageShow);

    return () => {
      cancelled = true;
      if (closeEvents) closeEvents();
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("pageshow", onPageShow);
    };
  }, [paired, refreshHomeData, markConversationReadNow, showToast]);

  // Persist current view position so iOS killing background PWA restores the exact screen
  useEffect(() => {
    if (!paired) return;
    mirrorCache.setLastViewState({
      activeConversationId,
      selectedProjectId: "",
      viewMode,
    });
  }, [paired, activeConversationId, viewMode]);

  const activeConversation = useMemo(() => {
    if (!activeConversationId) return null;
    const fromFlat = conversations.find((c) => c.id === activeConversationId);
    if (fromFlat) return fromFlat;
    for (const g of projectGroups) {
      const hit = g.conversations.find((c) => c.id === activeConversationId);
      if (hit) return hit;
    }
    if (selectedConversationCache?.id === activeConversationId) {
      return selectedConversationCache;
    }
    return null;
  }, [conversations, projectGroups, activeConversationId, selectedConversationCache]);

  const handleMetaUpdated = useCallback(
    (
      cid: string,
      patch: { run_state?: string; context?: ContextMetrics; modified_files?: ModifiedFile[] }
    ) => {
      // Pure functional updaters: return prev unchanged when shallow-equal (0 re-render, 0 disk write).
      // Any real change is persisted via the 1000ms debounced effect above, never inside setState.
      setConversations((prev) => {
        let touched = false;
        const next = prev.map((c) => {
          if (c.id !== cid || !hasConversationMetaDiff(c, patch)) return c;
          touched = true;
          return applyConversationMetaPatch(c, patch);
        });
        return touched ? next : prev;
      });
      setProjectGroups((prev) => {
        let anyTouched = false;
        const next = prev.map((g) => {
          let groupTouched = false;
          let runningDelta = 0;
          const nextConvs = g.conversations.map((c) => {
            if (c.id !== cid || !hasConversationMetaDiff(c, patch)) return c;
            groupTouched = true;
            if (patch.run_state !== undefined && patch.run_state !== c.run_state) {
              const wasRunning = c.run_state === "RUN_STATE_RUNNING";
              const isNowRunning = patch.run_state === "RUN_STATE_RUNNING";
              if (wasRunning && !isNowRunning) runningDelta -= 1;
              else if (!wasRunning && isNowRunning) runningDelta += 1;
            }
            return applyConversationMetaPatch(c, patch);
          });
          if (!groupTouched) return g;
          anyTouched = true;
          const runningCount =
            runningDelta !== 0
              ? Math.max(0, g.running_count + runningDelta)
              : g.running_count;
          return {
            ...g,
            running_count: runningCount,
            conversations: nextConvs,
          };
        });
        return anyTouched ? next : prev;
      });
    },
    []
  );

  const handleCreated = useCallback(
    async (
      createdConv: ConversationItem,
      initialPrompt: string,
      initialAttachments: UploadedAttachment[]
    ) => {
      showToast(t("app.created_task"));

      // 1. Seed initial user turn into IndexedDB immediately so the brand-new ChatView
      //    displays the prompt bubble & live running pill in <16ms (cursor stays -1 so server step 0 cleanly replaces it)
      if (initialPrompt || initialAttachments.length > 0) {
        await mirrorCache.saveThread({
          conversationId: createdConv.id,
          steps: [
            {
              step_index: 0,
              kind: "user",
              origin: "mobile",
              status: "done",
              content: initialPrompt,
              media: [],
              attachments: initialAttachments.map((a) => ({
                filename: a.filename,
                mime_type: a.mime_type,
                path: a.stored_path,
                is_image: a.mime_type.startsWith("image/"),
              })),
              tool_calls: [],
              created_at: new Date().toISOString(),
            },
          ],
          latestStepIndex: -1,
          runState: "RUN_STATE_RUNNING",
          context: null,
          modifiedFiles: [],
          draft: "",
          scrollTop: 0,
          updatedAt: Date.now(),
        });
      }

      // 2. Optimistically prepend into HomeView & open the new conversation IMMEDIATELY (0ms wait!)
      setConversations((prev) => [createdConv, ...prev.filter((c) => c.id !== createdConv.id)]);
      setProjectGroups((prev) => {
        const pid = createdConv.project_id || "";
        let matched = false;
        const next = prev.map((g) => {
          if ((g.project_id || "") !== pid) return g;
          matched = true;
          const convs = [createdConv, ...g.conversations.filter((c) => c.id !== createdConv.id)];
          return {
            ...g,
            total_count:
              g.total_count + (g.conversations.some((c) => c.id === createdConv.id) ? 0 : 1),
            running_count: convs.filter((c) => c.run_state === "RUN_STATE_RUNNING").length,
            last_active_at: createdConv.updated_at || new Date().toISOString(),
            conversations: convs.slice(0, 3),
          };
        });
        if (!matched) {
          next.unshift({
            project_id: pid,
            project_name: createdConv.project_name || t("home.other_chats"),
            primary_folder: "",
            total_count: 1,
            running_count: createdConv.run_state === "RUN_STATE_RUNNING" ? 1 : 0,
            last_active_at: createdConv.updated_at || new Date().toISOString(),
            has_more: false,
            conversations: [createdConv],
          });
        }
        return next;
      });
      setSelectedConversationCache(createdConv);
      setActiveConversationId(createdConv.id);

      // 3. Silently sync HomeView in background without blocking entry
      window.setTimeout(() => void refreshHomeData(false), 1200);
    },
    [refreshHomeData, showToast, t]
  );

  const handleUpdateConversation = useCallback(
    async (
      cid: string,
      patch: { title?: string; pinned?: boolean; starred?: boolean; archived?: boolean }
    ) => {
      try {
        const res = await api.updateConversation(cid, patch);
        const updated = res.conversation;
        const mergeConv = (c: ConversationItem): ConversationItem =>
          c.id === cid
            ? {
                ...c,
                ...(updated || {}),
                title: patch.title ?? updated?.title ?? c.title,
                pinned: patch.pinned ?? updated?.pinned ?? c.pinned,
                starred: patch.starred ?? updated?.starred ?? c.starred,
                archived: patch.archived ?? updated?.archived ?? c.archived,
              }
            : c;

        setConversations((prev) =>
          patch.archived ? prev.filter((c) => c.id !== cid) : prev.map(mergeConv)
        );
        setProjectGroups((prev) =>
          prev
            .map((g) => {
              const hadConv = g.conversations.some((c) => c.id === cid);
              const nextConvs = patch.archived
                ? g.conversations.filter((c) => c.id !== cid)
                : g.conversations.map(mergeConv);
              return {
                ...g,
                total_count:
                  patch.archived && hadConv ? Math.max(0, g.total_count - 1) : g.total_count,
                conversations: nextConvs,
              };
            })
            .filter((g) => g.conversations.length > 0 || g.total_count > 0)
        );
        setExpandedAllByProject((prev) => {
          let changed = false;
          const next: Record<string, ConversationItem[]> = {};
          for (const [k, items] of Object.entries(prev)) {
            if (items.some((c) => c.id === cid)) {
              changed = true;
              const updatedItems = patch.archived
                ? items.filter((c) => c.id !== cid)
                : items.map(mergeConv);
              if (updatedItems.length > 0) next[k] = updatedItems;
            } else {
              next[k] = items;
            }
          }
          return changed ? next : prev;
        });
        setSelectedConversationCache((prev) => (prev && prev.id === cid ? mergeConv(prev) : prev));

        if (patch.archived) {
          setNotifications((prev) => prev.filter((n) => n.conversation_id !== cid));
          if (activeConversationId === cid) setActiveConversationId(null);
          showToast(t("app.archived_conv"));
        } else if (patch.pinned !== undefined) {
          showToast(patch.pinned ? t("app.pinned_conv") : t("app.unpinned_conv"));
        } else if (patch.starred !== undefined) {
          showToast(patch.starred ? t("app.starred_conv") : t("app.unstarred_conv"));
        } else if (patch.title !== undefined) {
          showToast(t("app.renamed_conv"));
        }
        refreshHomeData(false);
      } catch (err: unknown) {
        showToast(err instanceof ApiError ? err.message : t("app.update_conv_failed"));
      }
    },
    [activeConversationId, refreshHomeData, showToast, t]
  );

  const handleDecideApproval = useCallback(
    async (id: string, decision: "allow" | "deny") => {
      try {
        await api.decideApproval(id, decision);
        setApprovals((prev) => prev.filter((a) => a.id !== id));
        showToast(decision === "allow" ? t("app.approval_allowed") : t("app.approval_denied"));
      } catch (err: unknown) {
        showToast(err instanceof ApiError ? err.message : t("app.approval_failed"));
      }
    },
    [showToast, t]
  );

  const handleAnswerQuestion = useCallback(
    async (id: string, answers: Record<string, string[]>, cancelled = false) => {
      try {
        await api.answerQuestion(id, answers, cancelled);
        setQuestions((prev) => prev.filter((q) => q.id !== id));
        showToast(cancelled ? t("question.deferred_toast") : t("question.submitted_toast"));
      } catch (err: unknown) {
        showToast(err instanceof ApiError ? err.message : t("question.submit_failed"));
      }
    },
    [showToast, t]
  );

  const handleChangeViewMode = useCallback((m: "projects" | "recent") => {
    homeScrollTopRef.current = 0;
    setViewMode(m);
  }, []);

  const handleOpenConversation = useCallback(
    (conv: ConversationItem) => {
      markConversationReadNow(conv.id);
      setSelectedConversationCache(conv);
      setActiveConversationId(conv.id);
    },
    [markConversationReadNow]
  );

  const handleChangeEngine = useCallback(
    async (nextEngine: AgentEngine) => {
      if (nextEngine === activeEngineRef.current) return;
      flushMetaCacheNow();
      engineSwitchGenRef.current += 1;
      const gen = engineSwitchGenRef.current;
      activeEngineRef.current = nextEngine;
      setStoredEngine(nextEngine);
      setActiveEngine(nextEngine);
      setHomeSearchText("");
      setExpandedAllByProject({});
      homeScrollTopRef.current = 0;

      const [cachedConvs, cachedGroups, cachedProjs, cachedModels] = await Promise.all([
        mirrorCache.getConversations(nextEngine),
        mirrorCache.getProjectGroups(nextEngine),
        mirrorCache.getProjects(nextEngine),
        mirrorCache.getModels(nextEngine),
      ]);
      if (engineSwitchGenRef.current !== gen) return;

      const nextConvs = cachedConvs || [];
      const nextGroups = cachedGroups || [];
      conversationsRef.current = nextConvs;
      projectGroupsRef.current = nextGroups;
      lastSavedConvsRef.current = nextConvs;
      lastSavedGroupsRef.current = nextGroups;
      setConversations(nextConvs);
      setProjectGroups(nextGroups);
      setProjects(cachedProjs || []);
      setModels(cachedModels || []);

      void refreshHomeData(false, nextEngine);
      api
        .listModels(nextEngine)
        .then((r) => {
          if (engineSwitchGenRef.current === gen && r.models.length > 0) {
            setModels(r.models);
            mirrorCache.setModels(r.models, nextEngine);
          }
        })
        .catch(() => {});
    },
    [flushMetaCacheNow, refreshHomeData]
  );

  const handleOpenNewChat = useCallback((presetPid?: string) => {
    setNewChatPresetProjectId(presetPid || "");
    setNewChatEverOpened(true);
    setNewChatOpen(true);
    const eng = activeEngineRef.current;
    if (modelsCountRef.current === 0) {
      api
        .listModels(eng)
        .then((r) => {
          if (activeEngineRef.current === eng && r.models.length > 0) {
            setModels(r.models);
            mirrorCache.setModels(r.models, eng);
          }
        })
        .catch(() => {});
    }
  }, []);

  const handleRefreshHome = useCallback(async () => {
    // Prioritize /api/bootstrap?refresh=true without competing against /sw.js over high-RTT tunnels
    await refreshHomeData(true);
    showToast(tRef.current("app.synced_list"));
    const now = Date.now();
    if ("serviceWorker" in navigator && now - lastSwUpdateCheckRef.current >= 60_000) {
      lastSwUpdateCheckRef.current = now;
      navigator.serviceWorker
        .getRegistration()
        .then((r) => r?.update())
        .catch(() => {});
    }
  }, [refreshHomeData, showToast]);

  const handleHomeScrollChange = useCallback((y: number) => {
    homeScrollTopRef.current = y;
  }, []);

  const handleLogout = useCallback(() => {
    flushMetaCacheNow();
    clearStoredToken();
    setLocalFaceIdPref(false);
    setFaceIdEnabled(false);
    setAppLocked(false);
    setPaired(false);
  }, [flushMetaCacheNow]);

  const handleToggleNotifications = useCallback(() => {
    setNotificationsOpen((v) => !v);
  }, []);

  const handleCloseActiveChat = useCallback(() => {
    setActiveConversationId(null);
    window.setTimeout(() => refreshHomeData(false), 220);
  }, [refreshHomeData]);

  // Register Android/browser Back-button navigation for top-level ChatView & drawers
  useBackHandler(Boolean(activeConversationId) && paired, handleCloseActiveChat);
  useBackHandler(newChatOpen && paired, () => setNewChatOpen(false));
  useBackHandler(notificationsOpen && paired, () => setNotificationsOpen(false));

  const notificationBell = useMemo(
    () => (
      <NotificationBellButton
        notifications={notifications}
        open={notificationsOpen}
        onToggle={handleToggleNotifications}
      />
    ),
    [notifications, notificationsOpen, handleToggleNotifications]
  );

  if (!paired) {
    return (
      <PairingView
        initialQrSecret={initialPairSecret}
        onPaired={() => {
          setPaired(true);
          showToast(t("app.paired_ok"));
        }}
      />
    );
  }

  return (
    <div className="h-full w-full overflow-hidden relative lg-canvas">
      {/* Persistent HomeView Base Layer: isolated z-0 stacking context so its internal z-30 header
          can NEVER bleed over ChatView (z-20), and kept 100% static during swipe for zero GPU blur repaint */}
      <div
        aria-hidden={Boolean(activeConversation)}
        className={`relative z-0 isolate h-full w-full ${
          activeConversation ? "pointer-events-none select-none" : ""
        }`}
      >
        <ViewErrorBoundary
          title={t("app.view_error_title")}
          description={t("app.view_error_desc")}
          retryLabel={t("chat.retry")}
          onRetry={() => void refreshHomeData(true)}
        >
          <HomeView
            activeEngine={activeEngine}
            availableEngines={availableEngines}
            onChangeEngine={handleChangeEngine}
            conversations={conversations}
            projectGroups={projectGroups}
            projects={projects}
            viewMode={viewMode}
            onChangeViewMode={handleChangeViewMode}
            onOpenConversation={handleOpenConversation}
            onOpenNewChat={handleOpenNewChat}
            onRefresh={handleRefreshHome}
            onHardReload={handleHardReload}
            onToast={showToast}
            updateAvailable={updateAvailable}
            syncing={syncing}
            connectionState={connectionState}
            systemStatus={systemStatus}
            notificationBell={notificationBell}
            unreadMetaByConvId={unreadMetaByConvId}
            searchText={homeSearchText}
            onChangeSearchText={setHomeSearchText}
            collapsedProjects={collapsedProjects}
            onChangeCollapsedProjects={setCollapsedProjects}
            expandedAllByProject={expandedAllByProject}
            onChangeExpandedAllByProject={setExpandedAllByProject}
            initialScrollTop={homeScrollTopRef.current}
            onScrollPositionChange={handleHomeScrollChange}
            isBackground={Boolean(activeConversation)}
            onUpdateConversation={handleUpdateConversation}
            pushEnabled={pushEnabled}
            pushBusy={pushBusy}
            onTogglePush={handleTogglePush}
            onTestPush={handleTestPush}
            faceIdEnabled={faceIdEnabled}
            faceIdBusy={faceIdBusy}
            onToggleFaceId={handleToggleFaceId}
            canInstallApp={Boolean(installPrompt)}
            onInstallApp={handleInstallApp}
            onLogout={handleLogout}
          />
        </ViewErrorBoundary>
      </div>

      {/* Interactive ChatView Top Layer (isolated z-20 GPU layer above static z-0 HomeView) */}
      {activeConversation && (
        <div className="absolute inset-0 z-20 isolate">
          <ViewErrorBoundary
            resetKey={activeConversation.id}
            title={t("app.view_error_title")}
            description={t("app.view_error_desc")}
            retryLabel={t("chat.retry")}
            secondaryLabel={t("app.view_error_back")}
            onSecondary={handleCloseActiveChat}
          >
            <ChatView
              key={activeConversation.id}
              conversation={activeConversation}
              connectionState={connectionState}
              onBack={handleCloseActiveChat}
              onHardReload={handleHardReload}
              updateAvailable={updateAvailable}
              notificationBell={notificationBell}
              onUpdateConversation={handleUpdateConversation}
              onToast={showToast}
              onAuthExpired={handleAuthExpired}
              onMetaUpdated={handleMetaUpdated}
            />
          </ViewErrorBoundary>
        </div>
      )}

      <FloatingBubble
        open={notificationsOpen}
        onClose={() => setNotificationsOpen(false)}
        notifications={notifications}
        onOpenConversation={(cid, noteId) => {
          const matchedNote = notifications.find(
            (n) => (noteId && n.id === noteId) || (cid && n.conversation_id === cid)
          );
          if (matchedNote?.engine && matchedNote.engine !== activeEngineRef.current) {
            void handleChangeEngine(matchedNote.engine);
          }
          if (cid) {
            markConversationReadNow(cid);
          } else if (noteId) {
            setNotifications((prev) => prev.filter((n) => n.id !== noteId));
            api.markNotificationRead(noteId).catch(() => {});
          }
          if (cid && cid !== activeConversationId) {
            setActiveConversationId(cid);
          }
        }}
        onClearNotifications={async () => {
          await api.clearNotifications().catch(() => {});
          setNotifications([]);
          showToast(t("app.marked_all_read"));
        }}
      />

      {/* Centered Standalone Chinese Permission Approval Modal (decoupled from bell drawer) */}
      <ApprovalModal approvals={approvals} onDecide={handleDecideApproval} />

      {/* Centered Interactive Multi-Choice Question Modal (Antigravity ask_question & Codex requestUserInput) */}
      <QuestionModal questions={questions} onSubmit={handleAnswerQuestion} />

      {newChatEverOpened && (
        <SheetErrorBoundary
          onError={() => {
            setNewChatOpen(false);
            showToast(t("app.view_error_title"));
          }}
        >
          <Suspense fallback={null}>
            <LazyNewChatSheet
              open={newChatOpen}
              engine={activeEngine}
              onClose={() => setNewChatOpen(false)}
              projects={projects}
              models={models}
              defaultProjectId={newChatPresetProjectId}
              onCreated={handleCreated}
              onToast={showToast}
            />
          </Suspense>
        </SheetErrorBoundary>
      )}

      {appLocked && <FaceIdLockScreen onUnlocked={() => setAppLocked(false)} />}

      {/* Apple Dynamic Island Style Elastic Status Capsule */}
      <DynamicIslandToast message={toast} />
    </div>
  );
}
