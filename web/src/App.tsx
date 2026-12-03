import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import type {
  AgentNotification,
  ContextMetrics,
  ConversationItem,
  ModelItem,
  ModifiedFile,
  PendingApprovalItem,
  ProjectConversationGroup,
  ProjectItem,
  SystemStatus,
} from "./types";
import { api, ApiError, clearStoredToken, getStoredToken, type ConnectionState } from "./lib/api";
import { mirrorCache } from "./lib/cache";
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
import { NewChatSheet } from "./components/NewChatSheet";
import { FloatingBubble, NotificationBellButton } from "./components/FloatingBubble";
import { FaceIdLockScreen } from "./components/FaceIdLockScreen";

export default function App() {
  const initialPairSecret = useMemo(() => {
    const sp = new URLSearchParams(window.location.search);
    return sp.get("pair") || "";
  }, []);

  const initialDeepLinkCid = useMemo(() => {
    const sp = new URLSearchParams(window.location.search);
    return sp.get("cid") || "";
  }, []);

  const [paired, setPaired] = useState<boolean>(() => Boolean(getStoredToken()));
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [projectGroups, setProjectGroups] = useState<ProjectConversationGroup[]>([]);
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [models, setModels] = useState<ModelItem[]>([]);
  const [systemStatus, setSystemStatus] = useState<SystemStatus | null>(null);
  const [viewMode, setViewMode] = useState<"projects" | "recent">("projects");
  const [newChatPresetProjectId, setNewChatPresetProjectId] = useState<string>("");
  const [activeConversationId, setActiveConversationId] = useState<string | null>(
    () => initialDeepLinkCid || null
  );
  const [selectedConversationCache, setSelectedConversationCache] =
    useState<ConversationItem | null>(null);
  const [newChatOpen, setNewChatOpen] = useState(false);
  const [notifications, setNotifications] = useState<AgentNotification[]>([]);
  const [approvals, setApprovals] = useState<PendingApprovalItem[]>([]);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [updateAvailable, setUpdateAvailable] = useState(false);
  const [syncing, setSyncing] = useState(false);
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

  useEffect(() => {
    faceIdEnabledRef.current = faceIdEnabled;
  }, [faceIdEnabled]);

  useEffect(() => {
    activeConversationIdRef.current = activeConversationId;
  }, [activeConversationId]);

  const markConversationReadNow = useCallback((cid: string | null) => {
    if (!cid) return;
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

  // Auto-open notification drawer immediately whenever a high-risk remote approval arrives
  useEffect(() => {
    if (approvals.length > 0) {
      setNotificationsOpen(true);
    }
  }, [approvals.length]);

  // Sync root frame strictly to iOS visualViewport so tapping any input immediately lifts the
  // composer above the software keyboard (instead of being pushed behind it), and cleanly
  // restores scroll=0 only after keyboard dismissal.
  useEffect(() => {
    const vv = window.visualViewport;
    const rootStyle = document.documentElement.style;

    function syncVisualViewport() {
      if (!vv) return;
      rootStyle.setProperty("--vvh", `${Math.round(vv.height)}px`);
      rootStyle.setProperty("--vv-top", `${Math.max(0, Math.round(vv.offsetTop))}px`);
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
          rootStyle.setProperty("--vvh", `${Math.round(vv.height)}px`);
        } else {
          rootStyle.removeProperty("--vvh");
        }
      }, 90);
    }

    syncVisualViewport();
    vv?.addEventListener("resize", syncVisualViewport);
    vv?.addEventListener("scroll", syncVisualViewport);
    window.addEventListener("orientationchange", syncVisualViewport);
    window.addEventListener("focusout", handleFocusOut);
    return () => {
      vv?.removeEventListener("resize", syncVisualViewport);
      vv?.removeEventListener("scroll", syncVisualViewport);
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

  // Clean `?cid=` from URL bar once consumed
  useEffect(() => {
    if (initialDeepLinkCid) {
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
      showToast(err instanceof ApiError ? err.message : "系统推送设置失败");
    } finally {
      setPushBusy(false);
    }
  }, [pushEnabled, showToast]);

  const handleTestPush = useCallback(async () => {
    setPushBusy(true);
    try {
      const res = await api.sendTestPush();
      showToast(
        res.ok
          ? "已发出测试推送，请留意 iPhone 顶部通知"
          : `测试推送未送达：${res.error || "请确认已允许系统通知"}`
      );
    } catch (err: unknown) {
      showToast(err instanceof ApiError ? err.message : "发送测试推送失败");
    } finally {
      setPushBusy(false);
    }
  }, [showToast]);

  const handleToggleFaceId = useCallback(async () => {
    setFaceIdBusy(true);
    try {
      if (faceIdEnabled) {
        await disableFaceIdLock();
        setFaceIdEnabled(false);
        setAppLocked(false);
        showToast("已关闭 Face ID 应用锁");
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
          ? "已取消 Face ID 绑定"
          : "Face ID 设置失败，请确认使用 HTTPS 访问"
      );
    } finally {
      setFaceIdBusy(false);
    }
  }, [faceIdEnabled, showToast]);

  const handleHardReload = useCallback(async () => {
    showToast("正在拉取最新版本并刷新…");
    try {
      if ("serviceWorker" in navigator) {
        const reg = await navigator.serviceWorker.getRegistration();
        if (reg) {
          await reg.update().catch(() => {});
          if (reg.waiting) {
            reg.waiting.postMessage({ type: "SKIP_WAITING" });
          }
        }
      }
      if ("caches" in window) {
        const keys = await caches.keys();
        await Promise.all(keys.map((k) => caches.delete(k)));
      }
      await fetch("/", { cache: "reload" }).catch(() => {});
    } catch {
      // proceed to reload anyway
    }
    window.location.reload();
  }, [showToast]);

  const handleAuthExpired = useCallback(() => {
    clearStoredToken();
    setPaired(false);
    showToast("设备凭证已失效，请重新配对");
  }, [showToast]);

  const refreshHomeData = useCallback(
    async (forceServerSync = false) => {
      if (!getStoredToken()) return;
      setSyncing(true);
      try {
        const [convRes, groupRes, projRes, statusRes] = await Promise.all([
          api.listConversations({ limit: 100, refresh: forceServerSync }),
          api.listProjectsGrouped({ per_project: 3, refresh: false }),
          api.listProjects(),
          api.systemStatus(),
        ]);
        setConversations(convRes.conversations);
        setProjectGroups(groupRes.groups);
        setProjects(projRes.projects);
        setSystemStatus(statusRes);
        mirrorCache.setConversations(convRes.conversations);
        mirrorCache.setProjectGroups(groupRes.groups);
        mirrorCache.setProjects(projRes.projects);
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 401) {
          handleAuthExpired();
        }
      } finally {
        setSyncing(false);
      }
    },
    [handleAuthExpired]
  );

  // Instant boot from IndexedDB (<50ms zero blank screen), then silent background sync
  useEffect(() => {
    if (!paired) return;
    let cancelled = false;

    async function hydrateFromMirror() {
      const [cachedConvs, cachedGroups, cachedProjs, cachedModels, viewState] = await Promise.all([
        mirrorCache.getConversations(),
        mirrorCache.getProjectGroups(),
        mirrorCache.getProjects(),
        mirrorCache.getModels(),
        mirrorCache.getLastViewState(),
      ]);
      if (cancelled) return;
      if (cachedConvs?.length) setConversations(cachedConvs);
      if (cachedGroups?.length) setProjectGroups(cachedGroups);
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
      refreshHomeData(false);
      api
        .listModels()
        .then((r) => {
          if (!cancelled && r.models.length > 0) {
            setModels(r.models);
            mirrorCache.setModels(r.models);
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
        onApprovalRequest: (ap) => {
          if (cancelled) return;
          setApprovals((prev) => [ap, ...prev.filter((a) => a.id !== ap.id)]);
        },
        onApprovalResolved: ({ id }) => {
          if (cancelled) return;
          setApprovals((prev) => prev.filter((a) => a.id !== id));
        },
        onCleared: () => {
          if (!cancelled) setNotifications([]);
        },
        onStateChange: (st) => {
          if (!cancelled) setConnectionState(st);
        },
        onReconnected: () => {
          if (!cancelled) {
            setConnectionState("connected");
            refreshHomeData(false);
          }
        },
      });
    }

    connectEvents();

    function onOffline() {
      setConnectionState("reconnecting");
    }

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
    function onForegroundWake() {
      if (document.visibilityState === "visible") {
        if (activeConversationIdRef.current) {
          markConversationReadNow(activeConversationIdRef.current);
        }
        refreshHomeData(false);
        connectEvents();
      }
    }
    document.addEventListener("visibilitychange", onVisibilityChange);
    window.addEventListener("pageshow", onForegroundWake);
    window.addEventListener("online", onForegroundWake);
    window.addEventListener("offline", onOffline);

    return () => {
      cancelled = true;
      if (closeEvents) closeEvents();
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("pageshow", onForegroundWake);
      window.removeEventListener("online", onForegroundWake);
      window.removeEventListener("offline", onOffline);
    };
  }, [paired, refreshHomeData, markConversationReadNow]);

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
      const applyPatch = (c: ConversationItem) =>
        c.id === cid
          ? {
              ...c,
              run_state: patch.run_state ?? c.run_state,
              context: patch.context ?? c.context,
              modified_files: patch.modified_files ?? c.modified_files,
            }
          : c;
      setConversations((prev) => {
        const next = prev.map(applyPatch);
        mirrorCache.setConversations(next);
        return next;
      });
      setProjectGroups((prev) => {
        const next = prev.map((g) => ({
          ...g,
          conversations: g.conversations.map(applyPatch),
        }));
        mirrorCache.setProjectGroups(next);
        return next;
      });
    },
    []
  );

  const handleCreated = useCallback(
    async (newId: string) => {
      showToast("已在电脑桌面端创建任务");
      await refreshHomeData(true);
      setActiveConversationId(newId);
    },
    [refreshHomeData, showToast]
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

        setConversations((prev) => {
          const next = patch.archived
            ? prev.filter((c) => c.id !== cid)
            : prev.map(mergeConv);
          mirrorCache.setConversations(next);
          return next;
        });
        setProjectGroups((prev) => {
          const next = prev
            .map((g) => ({
              ...g,
              conversations: patch.archived
                ? g.conversations.filter((c) => c.id !== cid)
                : g.conversations.map(mergeConv),
            }))
            .filter((g) => g.conversations.length > 0);
          mirrorCache.setProjectGroups(next);
          return next;
        });
        setSelectedConversationCache((prev) => (prev && prev.id === cid ? mergeConv(prev) : prev));

        if (patch.archived) {
          if (activeConversationId === cid) setActiveConversationId(null);
          showToast("已归档隐藏该会话");
        } else if (patch.pinned !== undefined) {
          showToast(patch.pinned ? "已置顶到首页最上方" : "已取消置顶");
        } else if (patch.starred !== undefined) {
          showToast(patch.starred ? "已标为星标会话" : "已取消星标");
        } else if (patch.title !== undefined) {
          showToast("已保存新标题（桌面端已同步）");
        }
        refreshHomeData(false);
      } catch (err: unknown) {
        showToast(err instanceof ApiError ? err.message : "更新会话状态失败");
      }
    },
    [activeConversationId, refreshHomeData, showToast]
  );

  if (!paired) {
    return (
      <PairingView
        initialQrSecret={initialPairSecret}
        onPaired={() => {
          setPaired(true);
          showToast("设备配对成功");
        }}
      />
    );
  }

  const notificationBell = (
    <NotificationBellButton
      notifications={notifications}
      approvals={approvals}
      open={notificationsOpen}
      onToggle={() => setNotificationsOpen((v) => !v)}
    />
  );

  return (
    <div className="h-full w-full overflow-hidden relative lg-canvas">
      {activeConversation ? (
        <ChatView
          conversation={activeConversation}
          connectionState={connectionState}
          onBack={() => {
            setActiveConversationId(null);
            refreshHomeData(false);
          }}
          onHardReload={handleHardReload}
          updateAvailable={updateAvailable}
          notificationBell={notificationBell}
          onUpdateConversation={handleUpdateConversation}
          onToast={showToast}
          onAuthExpired={handleAuthExpired}
          onMetaUpdated={handleMetaUpdated}
        />
      ) : (
        <HomeView
          conversations={conversations}
          projectGroups={projectGroups}
          projects={projects}
          viewMode={viewMode}
          onChangeViewMode={setViewMode}
          onOpenConversation={(conv) => {
            markConversationReadNow(conv.id);
            setSelectedConversationCache(conv);
            setActiveConversationId(conv.id);
          }}
          onOpenNewChat={(presetPid) => {
            setNewChatPresetProjectId(presetPid || "");
            setNewChatOpen(true);
            if (models.length === 0) {
              api
                .listModels()
                .then((r) => {
                  if (r.models.length > 0) {
                    setModels(r.models);
                    mirrorCache.setModels(r.models);
                  }
                })
                .catch(() => {});
            }
          }}
          onRefresh={async () => {
            if ("serviceWorker" in navigator) {
              navigator.serviceWorker
                .getRegistration()
                .then((r) => r?.update())
                .catch(() => {});
            }
            await refreshHomeData(true);
            showToast("已同步最新会话列表");
          }}
          onHardReload={handleHardReload}
          updateAvailable={updateAvailable}
          syncing={syncing}
          connectionState={connectionState}
          systemStatus={systemStatus}
          notificationBell={notificationBell}
          onUpdateConversation={handleUpdateConversation}
          pushEnabled={pushEnabled}
          pushBusy={pushBusy}
          onTogglePush={handleTogglePush}
          onTestPush={handleTestPush}
          faceIdEnabled={faceIdEnabled}
          faceIdBusy={faceIdBusy}
          onToggleFaceId={handleToggleFaceId}
          onLogout={() => {
            clearStoredToken();
            setLocalFaceIdPref(false);
            setFaceIdEnabled(false);
            setAppLocked(false);
            setPaired(false);
          }}
        />
      )}

      <FloatingBubble
        open={notificationsOpen}
        onClose={() => setNotificationsOpen(false)}
        notifications={notifications}
        approvals={approvals}
        onOpenConversation={(cid, noteId) => {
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
        onDecideApproval={async (id, decision) => {
          try {
            await api.decideApproval(id, decision);
            setApprovals((prev) => prev.filter((a) => a.id !== id));
            showToast(decision === "allow" ? "已放行该命令" : "已拒绝该命令");
          } catch (err: unknown) {
            showToast(err instanceof ApiError ? err.message : "审批操作失败");
          }
        }}
        onClearNotifications={async () => {
          await api.clearNotifications().catch(() => {});
          setNotifications([]);
          showToast("已全部标为已读");
        }}
      />

      <NewChatSheet
        open={newChatOpen}
        onClose={() => setNewChatOpen(false)}
        projects={projects}
        models={models}
        defaultProjectId={newChatPresetProjectId}
        onCreated={handleCreated}
        onToast={showToast}
      />

      {appLocked && <FaceIdLockScreen onUnlocked={() => setAppLocked(false)} />}

      {/* Crisp Floating Toast */}
      <AnimatePresence>
        {toast && (
          <motion.div
            key="agy-toast"
            initial={{ opacity: 0, y: -12, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.96 }}
            transition={{ duration: 0.18 }}
            className="fixed top-4 inset-x-4 z-50 flex justify-center pointer-events-none safe-top"
          >
            <div className="px-4 py-2.5 rounded-full bg-[#1D1D1F]/88 backdrop-blur-xl border border-white/15 text-white text-[13px] font-medium shadow-[0_10px_28px_rgba(15,23,42,0.22)]">
              {toast}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
