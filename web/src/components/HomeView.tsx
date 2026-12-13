import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import {
  Archive,
  ArrowDown,
  BellRing,
  ChevronDown,
  Clock,
  Download,
  Fingerprint,
  FolderOpen,
  Languages,
  Layers,
  Loader2,
  LogOut,
  MoreHorizontal,
  Pencil,
  Pin,
  Plus,
  RefreshCw,
  RotateCw,
  ScanFace,
  Search,
  Server,
  Star,
  X,
} from "lucide-react";
import type {
  AgentEngine,
  ConversationItem,
  ProjectConversationGroup,
  ProjectItem,
  SystemStatus,
} from "../types";
import { api, detectConnectionKind, type ConnectionState } from "../lib/api";
import { useDelayedVisible } from "../lib/useDelayedVisible";
import { useBackHandler } from "../lib/backStack";
import { isAndroidDevice } from "../lib/platform";
import { mirrorCache } from "../lib/cache";
import { formatRelativeTime } from "../lib/format";
import { localizeProjectName, translate, useI18n, type LangPref } from "../lib/i18n";
import { SwipeableRow } from "./SwipeableRow";

interface HomeViewProps {
  activeEngine: AgentEngine;
  availableEngines: AgentEngine[];
  onChangeEngine: (engine: AgentEngine) => void;
  conversations: ConversationItem[];
  projectGroups: ProjectConversationGroup[];
  projects: ProjectItem[];
  viewMode: "projects" | "recent";
  onChangeViewMode: (mode: "projects" | "recent") => void;
  onOpenConversation: (conversation: ConversationItem) => void;
  onOpenNewChat: (presetProjectId?: string) => void;
  onRefresh: () => Promise<void>;
  onHardReload: () => Promise<void>;
  onToast?: (msg: string) => void;
  updateAvailable: boolean;
  syncing: boolean;
  connectionState: ConnectionState;
  systemStatus: SystemStatus | null;
  notificationBell?: ReactNode;
  unreadMetaByConvId?: Record<string, { kind: "task_done" | "task_error"; createdAt: number }>;
  searchText: string;
  onChangeSearchText: (text: string) => void;
  collapsedProjects: Record<string, boolean>;
  onChangeCollapsedProjects: Dispatch<SetStateAction<Record<string, boolean>>>;
  expandedAllByProject: Record<string, ConversationItem[]>;
  onChangeExpandedAllByProject: Dispatch<SetStateAction<Record<string, ConversationItem[]>>>;
  initialScrollTop: number;
  onScrollPositionChange: (y: number) => void;
  isBackground?: boolean;
  onUpdateConversation: (
    conversationId: string,
    patch: { title?: string; pinned?: boolean; starred?: boolean; archived?: boolean }
  ) => Promise<void>;
  pushEnabled: boolean;
  pushBusy: boolean;
  onTogglePush: () => Promise<void>;
  onTestPush: () => Promise<void>;
  faceIdEnabled: boolean;
  faceIdBusy: boolean;
  onToggleFaceId: () => Promise<void>;
  canInstallApp?: boolean;
  onInstallApp?: () => Promise<void>;
  onLogout: () => void;
}

function areHomePropsEqual(prev: HomeViewProps, next: HomeViewProps): boolean {
  // Isolate background HomeView under ChatView (z-0 isolate) to avoid wasted re-renders
  // during active chat streaming & swipe-back. Always flush synchronously when returning
  // to foreground (isBackground true -> false) or hydrating the very first list payload.
  if (prev.isBackground && next.isBackground) {
    const hydratedConvs = prev.conversations.length === 0 && next.conversations.length > 0;
    const hydratedGroups = prev.projectGroups.length === 0 && next.projectGroups.length > 0;
    return !hydratedConvs && !hydratedGroups;
  }
  if (prev.isBackground !== next.isBackground) {
    return false;
  }
  return (
    prev.activeEngine === next.activeEngine &&
    prev.availableEngines === next.availableEngines &&
    prev.onChangeEngine === next.onChangeEngine &&
    prev.conversations === next.conversations &&
    prev.projectGroups === next.projectGroups &&
    prev.projects === next.projects &&
    prev.viewMode === next.viewMode &&
    prev.onChangeViewMode === next.onChangeViewMode &&
    prev.onOpenConversation === next.onOpenConversation &&
    prev.onOpenNewChat === next.onOpenNewChat &&
    prev.onRefresh === next.onRefresh &&
    prev.onHardReload === next.onHardReload &&
    prev.onToast === next.onToast &&
    prev.updateAvailable === next.updateAvailable &&
    prev.syncing === next.syncing &&
    prev.connectionState === next.connectionState &&
    prev.systemStatus === next.systemStatus &&
    prev.notificationBell === next.notificationBell &&
    prev.unreadMetaByConvId === next.unreadMetaByConvId &&
    prev.searchText === next.searchText &&
    prev.onChangeSearchText === next.onChangeSearchText &&
    prev.collapsedProjects === next.collapsedProjects &&
    prev.onChangeCollapsedProjects === next.onChangeCollapsedProjects &&
    prev.expandedAllByProject === next.expandedAllByProject &&
    prev.onChangeExpandedAllByProject === next.onChangeExpandedAllByProject &&
    prev.initialScrollTop === next.initialScrollTop &&
    prev.onScrollPositionChange === next.onScrollPositionChange &&
    prev.onUpdateConversation === next.onUpdateConversation &&
    prev.pushEnabled === next.pushEnabled &&
    prev.pushBusy === next.pushBusy &&
    prev.onTogglePush === next.onTogglePush &&
    prev.onTestPush === next.onTestPush &&
    prev.faceIdEnabled === next.faceIdEnabled &&
    prev.faceIdBusy === next.faceIdBusy &&
    prev.onToggleFaceId === next.onToggleFaceId &&
    prev.canInstallApp === next.canInstallApp &&
    prev.onInstallApp === next.onInstallApp &&
    prev.onLogout === next.onLogout
  );
}

export const HomeView = memo(function HomeView({
  activeEngine,
  availableEngines,
  onChangeEngine,
  conversations,
  projectGroups,
  projects,
  viewMode,
  onChangeViewMode,
  onOpenConversation,
  onOpenNewChat,
  onRefresh,
  onHardReload,
  onToast,
  updateAvailable,
  syncing,
  connectionState,
  systemStatus,
  notificationBell,
  unreadMetaByConvId = {},
  searchText,
  onChangeSearchText: setSearchText,
  collapsedProjects,
  onChangeCollapsedProjects: setCollapsedProjects,
  expandedAllByProject,
  onChangeExpandedAllByProject: setExpandedAllByProject,
  initialScrollTop,
  onScrollPositionChange,
  isBackground = false,
  onUpdateConversation,
  pushEnabled,
  pushBusy,
  onTogglePush,
  onTestPush,
  faceIdEnabled,
  faceIdBusy,
  onToggleFaceId,
  canInstallApp = false,
  onInstallApp,
  onLogout,
}: HomeViewProps) {
  const isAndroid = useMemo(() => isAndroidDevice(), []);
  const [infoOpen, setInfoOpen] = useState(false);
  const [loadingMoreKey, setLoadingMoreKey] = useState<string>("");
  const [actionConv, setActionConv] = useState<ConversationItem | null>(null);
  useBackHandler(infoOpen && !isBackground, () => setInfoOpen(false));
  useBackHandler(Boolean(actionConv) && !isBackground, () => setActionConv(null));
  const [renamingInSheet, setRenamingInSheet] = useState(false);
  const [renameValue, setRenameValue] = useState("");
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [openSwipeKey, setOpenSwipeKey] = useState<string | null>(null);
  const [pullY, setPullY] = useState(0);
  const [pullActive, setPullActive] = useState(false);
  const [pullRefreshing, setPullRefreshing] = useState(false);
  const listScrollRef = useRef<HTMLElement>(null);
  const pullTrackRef = useRef<{ tracking: boolean; startY: number; startX: number; lastPull: number }>({
    tracking: false,
    startY: 0,
    startX: 0,
    lastPull: 0,
  });
  const { lang, pref, setPref, toggleLang, t } = useI18n();
  const actionDragControls = useDragControls();
  const conn = detectConnectionKind(lang);
  const [debouncedSearch, setDebouncedSearch] = useState(searchText);
  const showSkeleton = useDelayedVisible(!searchText && syncing, 300);

  useEffect(() => {
    if (!searchText) {
      setDebouncedSearch("");
      return;
    }
    const timer = window.setTimeout(() => setDebouncedSearch(searchText), 300);
    return () => window.clearTimeout(timer);
  }, [searchText]);

  // Restore exact scroll position synchronously when returning to foreground
  useLayoutEffect(() => {
    if (isBackground) return;
    const el = listScrollRef.current;
    if (!el || initialScrollTop <= 0) return;
    if (Math.abs(el.scrollTop - initialScrollTop) > 4) {
      el.scrollTop = initialScrollTop;
    }
  }, [isBackground]);

  const lastOpenedConvRef = useRef<{ id: string; ts: number }>({ id: "", ts: 0 });

  function openConversationPreservingScroll(conv: ConversationItem) {
    lastOpenedConvRef.current = { id: conv.id, ts: Date.now() };
    if (listScrollRef.current) {
      onScrollPositionChange(listScrollRef.current.scrollTop);
    }
    onOpenConversation(conv);
  }

  function handlePrefetchConversation(
    convId: string,
    e: React.PointerEvent<HTMLButtonElement>
  ) {
    if (openSwipeKey || (e.pointerType === "mouse" && e.button !== 0)) return;
    void mirrorCache
      .getThread(convId)
      .then((cached) => {
        // Avoid firing a late duplicate fetch if onClick already mounted ChatView
        if (
          lastOpenedConvRef.current.id === convId &&
          Date.now() - lastOpenedConvRef.current.ts < 1500
        ) {
          return;
        }
        const cursor = cached && cached.steps.length > 0 ? cached.latestStepIndex : -1;
        const limit = cursor < 0 ? 60 : 200;
        api.prefetchSteps(convId, cursor, true, limit, {
          slim: true,
          includeThinking: false,
        });
      })
      .catch(() => {
        if (
          lastOpenedConvRef.current.id === convId &&
          Date.now() - lastOpenedConvRef.current.ts < 1500
        ) {
          return;
        }
        api.prefetchSteps(convId, -1, true, 60, {
          slim: true,
          includeThinking: false,
        });
      });
  }

  function handlePullStart(e: React.TouchEvent<HTMLElement>) {
    if (e.touches.length !== 1 || pullRefreshing) return;
    const scroller = listScrollRef.current;
    if (!scroller || scroller.scrollTop > 2) return;
    const t = e.touches[0];
    pullTrackRef.current = { tracking: true, startY: t.clientY, startX: t.clientX, lastPull: 0 };
  }

  function handlePullMove(e: React.TouchEvent<HTMLElement>) {
    const st = pullTrackRef.current;
    if (!st.tracking || e.touches.length !== 1) return;
    const scroller = listScrollRef.current;
    if (!scroller || scroller.scrollTop > 2) {
      st.tracking = false;
      setPullActive(false);
      setPullY(0);
      return;
    }
    const t = e.touches[0];
    const dy = t.clientY - st.startY;
    const dx = Math.abs(t.clientX - st.startX);
    if (dy <= 0 || dx > dy * 1.1) {
      if (st.lastPull === 0) st.tracking = false;
      return;
    }
    // Apple rubber-band diminishing resistance curve
    const damped = Math.min(96, (dy * 0.46) / (1 + dy / 260));
    st.lastPull = damped;
    setPullActive(true);
    setPullY(damped);
  }

  async function handlePullEnd() {
    const st = pullTrackRef.current;
    if (!st.tracking) return;
    const pulled = st.lastPull;
    st.tracking = false;
    st.lastPull = 0;
    setPullActive(false);

    if (pulled >= 56) {
      setPullRefreshing(true);
      setPullY(46);
      try {
        await onRefresh();
      } finally {
        setPullRefreshing(false);
        setPullY(0);
      }
    } else {
      setPullY(0);
    }
  }

  // Deduplicated pinned & starred priority conversations shown right at the top of HomeView
  const priorityConversations = useMemo(() => {
    const byId = new Map<string, ConversationItem>();
    for (const c of conversations) {
      if (!c.archived && (c.pinned || c.starred)) byId.set(c.id, c);
    }
    for (const g of projectGroups) {
      for (const c of g.conversations) {
        if (!c.archived && (c.pinned || c.starred)) byId.set(c.id, c);
      }
    }
    return Array.from(byId.values()).sort((a, b) => {
      if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
      if (a.starred !== b.starred) return a.starred ? -1 : 1;
      return (b.updated_at || "").localeCompare(a.updated_at || "");
    });
  }, [conversations, projectGroups]);

  function openActionMenu(conv: ConversationItem, e: React.MouseEvent) {
    e.stopPropagation();
    setActionConv(conv);
    setRenamingInSheet(false);
    setRenameValue(conv.title);
    setConfirmArchive(false);
  }

  async function runAction(patch: {
    title?: string;
    pinned?: boolean;
    starred?: boolean;
    archived?: boolean;
  }) {
    if (!actionConv) return;
    setBusyAction(true);
    try {
      await onUpdateConversation(actionConv.id, patch);
      setActionConv(null);
      setRenamingInSheet(false);
      setConfirmArchive(false);
    } finally {
      setBusyAction(false);
    }
  }

  const runningCount = useMemo(() => {
    if (projectGroups.length > 0) {
      return projectGroups.reduce((acc, g) => acc + g.running_count, 0);
    }
    return conversations.filter((c) => c.run_state === "RUN_STATE_RUNNING").length;
  }, [projectGroups, conversations]);

  const sortConversationsForDisplay = (items: ConversationItem[]): ConversationItem[] => {
    return [...items].sort((a, b) => {
      const ua = unreadMetaByConvId[a.id]?.createdAt || 0;
      const ub = unreadMetaByConvId[b.id]?.createdAt || 0;
      if (ua !== ub) return ub - ua;
      const ra = a.run_state === "RUN_STATE_RUNNING" ? 1 : 0;
      const rb = b.run_state === "RUN_STATE_RUNNING" ? 1 : 0;
      if (ra !== rb) return rb - ra;
      if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
      if (a.starred !== b.starred) return a.starred ? -1 : 1;
      return (b.updated_at || "").localeCompare(a.updated_at || "");
    });
  };

  const filteredGroups = useMemo(() => {
    const q = debouncedSearch.trim().toLowerCase();
    const out: ProjectConversationGroup[] = [];
    for (const g of projectGroups) {
      const key = g.project_id || "__ungrouped__";
      const sourceList = expandedAllByProject[key] || g.conversations;
      if (!q) {
        out.push({
          ...g,
          conversations: sortConversationsForDisplay(g.conversations),
        });
        continue;
      }
      const nameHit = g.project_name.toLowerCase().includes(q);
      const matchedConvs = nameHit
        ? sourceList
        : sourceList.filter(
            (c) =>
              c.title.toLowerCase().includes(q) ||
              c.summary.toLowerCase().includes(q)
          );
      if (nameHit || matchedConvs.length > 0) {
        out.push({
          ...g,
          conversations: sortConversationsForDisplay(matchedConvs),
        });
      }
    }
    return out.sort((a, b) => {
      const aItems = expandedAllByProject[a.project_id || "__ungrouped__"] || a.conversations;
      const bItems = expandedAllByProject[b.project_id || "__ungrouped__"] || b.conversations;
      const aUnread = aItems.reduce((mx, c) => Math.max(mx, unreadMetaByConvId[c.id]?.createdAt || 0), 0);
      const bUnread = bItems.reduce((mx, c) => Math.max(mx, unreadMetaByConvId[c.id]?.createdAt || 0), 0);
      if (aUnread !== bUnread) return bUnread - aUnread;
      const aRun = a.running_count > 0 || aItems.some((c) => c.run_state === "RUN_STATE_RUNNING") ? 1 : 0;
      const bRun = b.running_count > 0 || bItems.some((c) => c.run_state === "RUN_STATE_RUNNING") ? 1 : 0;
      if (aRun !== bRun) return bRun - aRun;
      const aReal = a.project_id ? 1 : 0;
      const bReal = b.project_id ? 1 : 0;
      if (aReal !== bReal) return bReal - aReal;
      return (b.last_active_at || "").localeCompare(a.last_active_at || "");
    });
  }, [projectGroups, debouncedSearch, expandedAllByProject, unreadMetaByConvId]);

  const filteredFlat = useMemo(() => {
    const q = debouncedSearch.trim().toLowerCase();
    const list = !q
      ? conversations
      : conversations.filter(
          (c) =>
            c.title.toLowerCase().includes(q) ||
            c.summary.toLowerCase().includes(q) ||
            c.project_name.toLowerCase().includes(q)
        );
    return sortConversationsForDisplay(list);
  }, [conversations, debouncedSearch, unreadMetaByConvId]);

  async function handleToggleExpandMore(group: ProjectConversationGroup) {
    const key = group.project_id || "__ungrouped__";
    if (expandedAllByProject[key]) {
      setExpandedAllByProject((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      return;
    }
    if (!group.project_id) {
      // Ungrouped bucket: filter from full conversation list
      const projectIds = new Set(projects.map((p) => p.id));
      const ungrouped = conversations.filter((c) => !projectIds.has(c.project_id));
      setExpandedAllByProject((prev) => ({
        ...prev,
        [key]: ungrouped.length > 0 ? ungrouped : group.conversations,
      }));
      return;
    }
    setLoadingMoreKey(key);
    try {
      const res = await api.listConversations({
        engine: activeEngine,
        project_id: group.project_id,
        limit: 60,
      });
      setExpandedAllByProject((prev) => ({ ...prev, [key]: res.conversations }));
    } catch {
      // keep existing 3 items on transient error
    } finally {
      setLoadingMoreKey("");
    }
  }

  return (
    <div className="h-full flex flex-col lg-canvas">
      {/* Translucent Floating Liquid Glass Top Header */}
      <header className="shrink-0 bg-gradient-to-b from-[#F2F5FA]/95 via-[#F2F5FA]/80 to-transparent backdrop-blur-md safe-top px-3.5 pb-2.5 z-30">
        <div className="flex items-center justify-between gap-1.5">
          <div className="flex items-center gap-1.5 min-w-0">
            <h1 className="text-[18px] font-semibold tracking-tight text-[#1D1D1F] shrink-0">
              {activeEngine === "codex" ? t("engine.codex") : t("app.brand_home")}
            </h1>
            <button
              type="button"
              onClick={() => setInfoOpen((v) => !v)}
              className={`inline-flex items-center gap-1 h-8 px-2.5 rounded-full lg-pill text-[11.5px] font-medium whitespace-nowrap shrink-0 active:scale-[0.97] transition-transform cursor-pointer touch-manipulation ${
                connectionState === "reconnecting" ? "text-[#A85800]" : "text-[#167936]"
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                  connectionState === "reconnecting"
                    ? "bg-[#D9822B] animate-pulse"
                    : activeEngine === "codex"
                    ? systemStatus?.codex_bridge?.available === false
                      ? "bg-[#E0312B]"
                      : "bg-[#1F9D45]"
                    : systemStatus?.desktop_bridge.ls_reachable === false
                    ? "bg-[#E0312B]"
                    : "bg-[#1F9D45]"
                }`}
              />
              {connectionState === "reconnecting" ? t("conn.reconnecting") : conn.shortLabel}
              {runningCount > 0 && connectionState !== "reconnecting" && (
                <span className="text-[11px] tabular-nums text-[#0058B3]">
                  ·{runningCount}
                </span>
              )}
            </button>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {notificationBell}
            <button
              type="button"
              onClick={() => {
                const next = toggleLang();
                onToast?.(translate("lang.switched_toast", undefined, next));
              }}
              aria-label={t("lang.switch_aria")}
              title={t("lang.switch_aria")}
              className="w-11 h-11 rounded-full lg-pill flex items-center justify-center text-[12.5px] font-semibold tracking-tight text-[#1D1D1F] active:scale-[0.94] transition-transform cursor-pointer touch-manipulation"
            >
              {lang === "zh" ? "EN" : "中"}
            </button>
            <button
              type="button"
              onClick={() => onRefresh()}
              aria-label={t("home.refresh_aria")}
              className="w-11 h-11 rounded-full lg-pill flex items-center justify-center text-[#515154] active:scale-[0.94] transition-transform cursor-pointer touch-manipulation"
            >
              <RefreshCw className={`w-4 h-4 ${syncing ? "animate-spin text-[#0071E3]" : ""}`} />
            </button>
            <button
              type="button"
              onClick={() => onOpenNewChat("")}
              className="inline-flex items-center gap-1 h-11 px-3.5 rounded-full bg-[#0071E3] text-white text-[13.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.28)] active:scale-[0.96] transition-transform cursor-pointer touch-manipulation"
            >
              <Plus className="w-4 h-4" />
              {t("home.new")}
            </button>
          </div>
        </div>

        {/* Collapsible Mac connection detail strip */}
        <div className="collapse-grid" data-open={infoOpen ? "true" : "false"}>
          <div>
            <div className="mt-2.5 p-3.5 rounded-[22px] lg-dock text-[12.5px] text-[#515154] space-y-2">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 font-semibold text-[#1D1D1F]">
                  <Server className="w-3.5 h-3.5 text-[#0071E3]" />
                  {systemStatus?.hostname || t("conn.mac_default")}
                </span>
                <span className="text-[11.5px] font-medium text-[#167936]">
                  {activeEngine === "codex"
                    ? systemStatus?.codex_bridge?.available
                      ? t("engine.codex_ready")
                      : t("engine.codex_offline")
                    : systemStatus?.desktop_bridge.ls_reachable
                    ? t("conn.desktop_connected")
                    : t("conn.local_log_only")}
                </span>
              </div>
              {systemStatus?.codex_bridge?.available && (
                <div className="font-mono text-[11.5px] text-[#636366] truncate">
                  {t("engine.codex_cli_label")}
                  {systemStatus.codex_bridge.version || "Codex CLI"} · {systemStatus.codex_bridge.default_model}
                </div>
              )}
              {isAndroid ? (
                <>
                  {systemStatus?.lan_url && (
                    <div className="font-mono text-[11.5px] text-[#636366] truncate">
                      {t("conn.lan_label")}{systemStatus.lan_url}
                    </div>
                  )}
                  {systemStatus?.bonjour_url && (
                    <div className="font-mono text-[11.5px] text-[#636366] truncate">
                      {t("conn.bonjour_label")}{systemStatus.bonjour_url}
                    </div>
                  )}
                </>
              ) : (
                <>
                  {systemStatus?.bonjour_url && (
                    <div className="font-mono text-[11.5px] text-[#636366] truncate">
                      {t("conn.bonjour_label")}{systemStatus.bonjour_url}
                    </div>
                  )}
                  {systemStatus?.lan_url && (
                    <div className="font-mono text-[11.5px] text-[#636366] truncate">
                      {t("conn.lan_label")}{systemStatus.lan_url}
                    </div>
                  )}
                </>
              )}

              {/* Language, System Push Notifications & Face ID Biometric Lock controls */}
              <div className="pt-2 space-y-2 border-t border-[#0F172A]/8">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0 flex items-center gap-2">
                    <Languages className="w-4 h-4 text-[#0071E3] shrink-0" />
                    <div className="min-w-0">
                      <div className="text-[12.5px] font-semibold text-[#1D1D1F]">
                        {t("lang.title")}
                      </div>
                      <div className="text-[11px] text-[#636366] truncate">
                        {t("lang.subtitle")}
                      </div>
                    </div>
                  </div>
                  <div className="shrink-0 inline-flex p-0.5 rounded-full bg-[#F2F5FA] border border-[#0F172A]/6">
                    {(["auto", "zh", "en"] as LangPref[]).map((opt) => (
                      <button
                        key={opt}
                        type="button"
                        onClick={() => setPref(opt)}
                        className={`h-7 px-2.5 rounded-full text-[11px] font-semibold transition-colors cursor-pointer touch-manipulation ${
                          pref === opt
                            ? "bg-white text-[#0058B3] shadow-[0_1px_4px_rgba(15,23,42,0.10)]"
                            : "text-[#515154]"
                        }`}
                      >
                        {opt === "auto" ? t("lang.auto") : opt === "zh" ? t("lang.zh") : t("lang.en")}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0 flex items-center gap-2">
                    <BellRing className="w-4 h-4 text-[#0071E3] shrink-0" />
                    <div className="min-w-0">
                      <div className="text-[12.5px] font-semibold text-[#1D1D1F]">
                        {t("settings.push_title")}
                      </div>
                      <div className="text-[11px] text-[#636366] truncate">
                        {isAndroid ? t("settings.push_sub_android") : t("settings.push_sub")}
                      </div>
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    {pushEnabled && (
                      <button
                        type="button"
                        disabled={pushBusy}
                        onClick={() => void onTestPush()}
                        className="h-8 px-2.5 rounded-full bg-[#F2F5FA] text-[11.5px] font-semibold text-[#0058B3] active:scale-[0.96] cursor-pointer touch-manipulation"
                      >
                        {t("settings.push_test")}
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={pushBusy}
                      onClick={() => void onTogglePush()}
                      className={`h-8 px-3 rounded-full text-[11.5px] font-semibold active:scale-[0.96] cursor-pointer touch-manipulation ${
                        pushEnabled
                          ? "bg-[#E6F7EC] text-[#177A35]"
                          : "bg-[#0071E3] text-white"
                      }`}
                    >
                      {pushBusy
                        ? t("settings.status_busy")
                        : pushEnabled
                        ? t("settings.status_on")
                        : t("settings.status_enable")}
                    </button>
                  </div>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0 flex items-center gap-2">
                    {isAndroid ? (
                      <Fingerprint className="w-4 h-4 text-[#0071E3] shrink-0" />
                    ) : (
                      <ScanFace className="w-4 h-4 text-[#0071E3] shrink-0" />
                    )}
                    <div className="min-w-0">
                      <div className="text-[12.5px] font-semibold text-[#1D1D1F]">
                        {isAndroid ? t("settings.faceid_title_android") : t("settings.faceid_title")}
                      </div>
                      <div className="text-[11px] text-[#636366] truncate">
                        {isAndroid ? t("settings.faceid_sub_android") : t("settings.faceid_sub")}
                      </div>
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={faceIdBusy}
                    onClick={() => void onToggleFaceId()}
                    className={`shrink-0 h-8 px-3 rounded-full text-[11.5px] font-semibold active:scale-[0.96] cursor-pointer touch-manipulation ${
                      faceIdEnabled
                        ? "bg-[#E6F7EC] text-[#177A35]"
                        : "bg-[#F2F5FA] text-[#1D1D1F]"
                    }`}
                  >
                    {faceIdBusy
                      ? t("settings.status_verifying")
                      : faceIdEnabled
                      ? t("settings.status_on")
                      : t("settings.status_enable")}
                  </button>
                </div>

                {canInstallApp && onInstallApp && (
                  <div className="flex items-center justify-between gap-2">
                    <div className="min-w-0 flex items-center gap-2">
                      <Download className="w-4 h-4 text-[#0071E3] shrink-0" />
                      <div className="min-w-0">
                        <div className="text-[12.5px] font-semibold text-[#1D1D1F]">
                          {t("home.install_title")}
                        </div>
                        <div className="text-[11px] text-[#636366] truncate">
                          {t("home.install_sub")}
                        </div>
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void onInstallApp()}
                      className="shrink-0 h-8 px-3 rounded-full bg-[#0071E3] text-white text-[11.5px] font-semibold active:scale-[0.96] cursor-pointer touch-manipulation"
                    >
                      {t("home.install_btn")}
                    </button>
                  </div>
                )}
              </div>

              <div className="pt-2 flex items-center justify-between gap-2 border-t border-[#0F172A]/8">
                <button
                  type="button"
                  onClick={() => {
                    setInfoOpen(false);
                    onHardReload();
                  }}
                  className="inline-flex items-center gap-1.5 h-9 px-3 rounded-full bg-[#E8F2FD] text-[12px] font-semibold text-[#0058B3] active:scale-[0.97] cursor-pointer touch-manipulation"
                >
                  <RotateCw className="w-3.5 h-3.5" />
                  {t("home.update_reload")}
                </button>
                <button
                  type="button"
                  onClick={onLogout}
                  className="inline-flex items-center gap-1.5 h-9 px-3 rounded-full bg-[#FDECEB] text-[12px] font-semibold text-[#C42520] active:scale-[0.97] cursor-pointer touch-manipulation"
                >
                  <LogOut className="w-3.5 h-3.5" />
                  {t("home.unpair")}
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* One-tap update banner when a newer PWA bundle is detected */}
        {updateAvailable && (
          <button
            type="button"
            onClick={() => onHardReload()}
            className="mt-2 w-full h-10 px-3.5 rounded-full bg-[#0071E3] text-white text-[12.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.26)] flex items-center justify-center gap-1.5 active:scale-[0.98] cursor-pointer touch-manipulation"
          >
            <RotateCw className="w-3.5 h-3.5" />
            {t("home.update_banner")}
          </button>
        )}

        {/* Dual-Workbench Switcher (Antigravity <-> Codex, completely isolated lists) */}
        {availableEngines.includes("codex") && (
          <div
            role="tablist"
            aria-label={t("engine.switch_aria")}
            className="mt-2.5 grid grid-cols-2 p-1 rounded-full lg-pill h-11"
          >
            {(["antigravity", "codex"] as AgentEngine[]).map((eng) => {
              const selected = activeEngine === eng;
              const codexCount = systemStatus?.codex_bridge?.counts?.conversations;
              return (
                <button
                  key={eng}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  onClick={() => {
                    if (!selected) onChangeEngine(eng);
                  }}
                  className={`relative h-9 rounded-full text-[13px] font-semibold transition-[color,transform] active:scale-[0.98] flex items-center justify-center gap-1.5 cursor-pointer touch-manipulation ${
                    selected ? "text-[#1D1D1F]" : "text-[#636366]"
                  }`}
                >
                  {selected && (
                    <motion.span
                      layoutId="agy-engine-tab-pill"
                      transition={{ type: "spring", stiffness: 460, damping: 34 }}
                      className="absolute inset-0 rounded-full bg-white shadow-[0_2px_8px_rgba(15,23,42,0.10)] border border-white"
                    />
                  )}
                  <span className="relative z-10 flex items-center gap-1.5">
                    <span
                      className={`w-1.5 h-1.5 rounded-full ${
                        eng === "codex"
                          ? selected
                            ? "bg-[#1D1D1F]"
                            : "bg-[#8E8E93]"
                          : selected
                          ? "bg-[#0071E3]"
                          : "bg-[#8E8E93]"
                      }`}
                    />
                    {eng === "codex" ? t("engine.codex") : t("engine.antigravity")}
                    {eng === "codex" && typeof codexCount === "number" && codexCount > 0 && (
                      <span className="text-[11px] tabular-nums text-[#636366] font-medium">
                        {codexCount}
                      </span>
                    )}
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {/* Search Input + Liquid Glass Segmented Toggle */}
        <div className="mt-2.5 flex items-center gap-2">
          <div className="relative flex-1 min-w-0">
            <Search className="w-4 h-4 text-[#636366] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="search"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder={t("home.search_placeholder")}
              className="w-full h-11 pl-9.5 pr-9 rounded-full lg-pill text-[16px] text-[#1D1D1F] placeholder:text-[#636366] focus:outline-none focus:ring-2 focus:ring-[#0071E3]/25 focus:border-[#0071E3]/45"
            />
            {searchText && (
              <button
                type="button"
                onClick={() => {
                  setSearchText("");
                  setDebouncedSearch("");
                }}
                aria-label={t("home.search_clear_aria")}
                className="absolute right-1.5 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-[#0F172A]/8 flex items-center justify-center text-[#515154] cursor-pointer touch-manipulation"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          <div
            role="tablist"
            aria-label={t("home.view_tablist_aria")}
            className="shrink-0 inline-flex p-1 rounded-full bg-[#0F172A]/6 backdrop-blur-md border border-white/60"
          >
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "projects"}
              onClick={() => onChangeViewMode("projects")}
              className={`inline-flex items-center gap-1 h-9 px-2.5 rounded-full text-[12.5px] font-medium transition-colors cursor-pointer touch-manipulation ${
                viewMode === "projects"
                  ? "bg-white text-[#1D1D1F] shadow-[0_2px_6px_rgba(15,23,42,0.08)]"
                  : "text-[#515154]"
              }`}
            >
              <Layers className="w-3.5 h-3.5" />
              {t("home.view_projects")}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === "recent"}
              onClick={() => onChangeViewMode("recent")}
              className={`inline-flex items-center gap-1 h-9 px-2.5 rounded-full text-[12.5px] font-medium transition-colors cursor-pointer touch-manipulation ${
                viewMode === "recent"
                  ? "bg-white text-[#1D1D1F] shadow-[0_2px_6px_rgba(15,23,42,0.08)]"
                  : "text-[#515154]"
              }`}
            >
              <Clock className="w-3.5 h-3.5" />
              {t("home.view_recent")}
            </button>
          </div>
        </div>
      </header>

      {/* Scrollable Main Area with Rubber-Band Pull-to-Refresh */}
      <main
        ref={listScrollRef}
        onTouchStart={handlePullStart}
        onTouchMove={handlePullMove}
        onTouchEnd={() => void handlePullEnd()}
        onTouchCancel={() => void handlePullEnd()}
        onScroll={(e) => {
          if (!isBackground) {
            onScrollPositionChange(e.currentTarget.scrollTop);
          }
          if (openSwipeKey) setOpenSwipeKey(null);
        }}
        className="flex-1 min-w-0 w-full overflow-y-auto overflow-x-hidden touch-pan-y px-3.5 py-2 safe-bottom relative"
      >
        {/* Pull-to-Refresh Liquid Glass Pill Indicator */}
        {(pullY > 6 || pullRefreshing) && (
          <div
            style={{
              height: `${Math.round(pullY)}px`,
              transition: pullActive ? "none" : "height 240ms cubic-bezier(0.22, 1, 0.36, 1)",
            }}
            className="flex items-center justify-center overflow-hidden"
          >
            <div className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-full lg-pill text-[12px] font-medium text-[#515154]">
              {pullRefreshing ? (
                <>
                  <RefreshCw className="w-3.5 h-3.5 text-[#0071E3] animate-spin" />
                  {t("pull.syncing")}
                </>
              ) : pullY >= 56 ? (
                <>
                  <ArrowDown className="w-3.5 h-3.5 text-[#0071E3] rotate-180 transition-transform" />
                  {t("pull.release")}
                </>
              ) : (
                <>
                  <ArrowDown className="w-3.5 h-3.5 text-[#636366] transition-transform" />
                  {t("pull.down")}
                </>
              )}
            </div>
          </div>
        )}

        <div className="space-y-2.5">
        {/* Priority Pinned & Starred Conversations Strip (1-tap jump to active focus threads) */}
        {priorityConversations.length > 0 && !debouncedSearch.trim() && (
          <section className="lg-card rounded-[20px] overflow-hidden">
            <div className="flex items-center justify-between px-3.5 py-2 bg-[#E8F2FD]/65 border-b border-[#0071E3]/10">
              <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-[#0058B3]">
                <Pin className="w-3.5 h-3.5 text-[#0071E3]" />
                {t("home.pinned_title", { count: priorityConversations.length })}
              </span>
              <span className="text-[11px] text-[#515154]">{t("home.swipe_hint")}</span>
            </div>
            <div className="divide-y divide-[#0F172A]/6">
              {priorityConversations.map((conv) => {
                const isRunning = conv.run_state === "RUN_STATE_RUNNING";
                const unreadKind = unreadMetaByConvId[conv.id]?.kind;
                const rKey = `prio-${conv.id}`;
                return (
                  <SwipeableRow
                    key={rKey}
                    rowKey={rKey}
                    pinned={Boolean(conv.pinned)}
                    isOpen={openSwipeKey === rKey}
                    onOpenChange={setOpenSwipeKey}
                    onTogglePin={() => void onUpdateConversation(conv.id, { pinned: !conv.pinned })}
                    onArchive={() => void onUpdateConversation(conv.id, { archived: true })}
                  >
                    <div className="flex items-center gap-1 pr-1 active:bg-[#0071E3]/5 transition-colors">
                      <button
                        type="button"
                        onPointerDown={(e) => handlePrefetchConversation(conv.id, e)}
                        onClick={() => openConversationPreservingScroll(conv)}
                        className="flex-1 min-w-0 min-h-[44px] flex items-center justify-between gap-2 text-left pl-3.5 pr-1 py-2 cursor-pointer touch-manipulation"
                      >
                        <div className="flex items-center gap-1.5 min-w-0 flex-1">
                          {isRunning ? (
                            <Loader2
                              className="w-3.5 h-3.5 text-[#0071E3] animate-spin shrink-0"
                              aria-label={t("home.state_running")}
                            />
                          ) : unreadKind ? (
                            <span
                              aria-label={
                                unreadKind === "task_error"
                                  ? t("home.state_error_unread")
                                  : t("home.state_done_unread")
                              }
                              className={`w-2.5 h-2.5 rounded-full shrink-0 ${
                                unreadKind === "task_error"
                                  ? "bg-[#E0312B] ring-2 ring-[#FDECEB]"
                                  : "bg-[#1F9D45] ring-2 ring-[#E6F7EC]"
                              }`}
                            />
                          ) : null}
                          {conv.pinned && (
                            <Pin className="w-3 h-3 text-[#0071E3] shrink-0" />
                          )}
                          {conv.starred && (
                            <Star className="w-3 h-3 text-[#D98200] fill-[#D98200] shrink-0" />
                          )}
                          <span className="text-[14px] font-medium text-[#1D1D1F] truncate">
                            {conv.title}
                          </span>
                        </div>
                        <span className="text-[11px] tabular-nums text-[#636366] shrink-0">
                          {formatRelativeTime(conv.updated_at, lang)}
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={(e) => openActionMenu(conv, e)}
                        aria-label={t("home.manage_conv_aria", { title: conv.title })}
                        className="w-9 h-9 rounded-full flex items-center justify-center text-[#636366] hover:bg-[#0F172A]/6 shrink-0 cursor-pointer touch-manipulation"
                      >
                        <MoreHorizontal className="w-4 h-4" />
                      </button>
                    </div>
                  </SwipeableRow>
                );
              })}
            </div>
          </section>
        )}

        {viewMode === "projects" ? (
          filteredGroups.length === 0 ? (
            !searchText && syncing ? (
              showSkeleton ? (
                <motion.div
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  transition={{ duration: 0.18 }}
                  className="space-y-3"
                  aria-label={t("home.loading_projects_aria")}
                >
                  {[0, 1, 2].map((i) => (
                    <div key={i} className="lg-card rounded-[22px] p-4 space-y-3">
                      <div className="flex items-center gap-2">
                        <div className="w-5 h-5 rounded-md agy-skeleton" />
                        <div className="h-4 w-36 rounded-full agy-skeleton" />
                      </div>
                      <div className="space-y-2.5 pt-1">
                        <div className="h-3.5 w-3/4 rounded-full agy-skeleton" />
                        <div className="h-3 w-1/2 rounded-full agy-skeleton" />
                      </div>
                    </div>
                  ))}
                </motion.div>
              ) : null
            ) : (
            <div className="mt-14 text-center px-6">
              <div className="w-13 h-13 mx-auto rounded-[18px] lg-pill flex items-center justify-center text-[#0071E3] mb-3">
                <FolderOpen className="w-5 h-5" />
              </div>
              <p className="text-[15px] font-semibold text-[#1D1D1F]">
                {debouncedSearch.trim() ? t("home.empty_projects_search") : t("home.empty_projects_syncing")}
              </p>
              <p className="text-[12.5px] text-[#636366] mt-1">
                {debouncedSearch.trim()
                  ? t("home.empty_projects_search_hint")
                  : t("home.empty_projects_new_hint")}
              </p>
              <button
                type="button"
                onClick={() => {
                  if (debouncedSearch.trim()) {
                    setSearchText("");
                    setDebouncedSearch("");
                  } else {
                    onOpenNewChat();
                  }
                }}
                className="mt-4 h-9 px-4 rounded-full bg-[#0071E3] text-white text-[13px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.22)] inline-flex items-center gap-1.5 active:scale-[0.97] transition-[transform,opacity,background-color] duration-150 cursor-pointer touch-manipulation"
              >
                {debouncedSearch.trim() ? (
                  <>
                    <X className="w-3.5 h-3.5" />
                    {t("home.clear_search")}
                  </>
                ) : (
                  <>
                    <Plus className="w-3.5 h-3.5" />
                    {t("home.new")}
                  </>
                )}
              </button>
            </div>
            )
          ) : (
            filteredGroups.map((group) => {
              const key = group.project_id || "__ungrouped__";
              const isCollapsed = Boolean(collapsedProjects[key]) && !debouncedSearch.trim();
              const expandedItems = expandedAllByProject[key];
              const displayItems = expandedItems
                ? sortConversationsForDisplay(expandedItems)
                : group.conversations;
              const isExpandedAll = Boolean(expandedItems);
              const isLoadingMore = loadingMoreKey === key;
              const groupHasRunning =
                group.running_count > 0 ||
                displayItems.some((c) => c.run_state === "RUN_STATE_RUNNING");
              let groupUnreadKind: "task_done" | "task_error" | undefined;
              for (const c of displayItems) {
                const k = unreadMetaByConvId[c.id]?.kind;
                if (k === "task_error") {
                  groupUnreadKind = "task_error";
                  break;
                }
                if (k === "task_done") groupUnreadKind = "task_done";
              }

              return (
                <section
                  key={key}
                  className="lg-card rounded-[20px] overflow-hidden"
                >
                  {/* Project Header */}
                  <div className="flex items-center justify-between gap-2 px-3.5 py-2 bg-white/55 border-b border-[#0F172A]/6">
                    <button
                      type="button"
                      onClick={() =>
                        setCollapsedProjects((prev) => ({ ...prev, [key]: !prev[key] }))
                      }
                      className="flex items-center gap-2 min-w-0 flex-1 text-left cursor-pointer"
                    >
                      <FolderOpen className="w-4 h-4 text-[#0071E3] shrink-0" />
                      <span className="text-[14px] font-semibold text-[#1D1D1F] truncate">
                        {localizeProjectName(group.project_name, group.project_id, lang)}
                      </span>
                      {groupHasRunning ? (
                        <Loader2
                          className="w-3.5 h-3.5 text-[#0071E3] animate-spin shrink-0"
                          aria-label={t("home.group_running")}
                        />
                      ) : groupUnreadKind ? (
                        <span
                          aria-label={
                            groupUnreadKind === "task_error"
                              ? t("home.group_error_unread")
                              : t("home.group_done_unread")
                          }
                          className={`w-2 h-2 rounded-full shrink-0 ${
                            groupUnreadKind === "task_error"
                              ? "bg-[#E0312B] ring-2 ring-[#FDECEB]"
                              : "bg-[#1F9D45] ring-2 ring-[#E6F7EC]"
                          }`}
                        />
                      ) : null}
                    </button>

                    <div className="flex items-center gap-0.5 shrink-0">
                      {group.project_id && (
                        <button
                          type="button"
                          onClick={() => onOpenNewChat(group.project_id)}
                          aria-label={t("home.new_in_project_aria", {
                            project: localizeProjectName(group.project_name, group.project_id, lang),
                          })}
                          className="w-8 h-8 rounded-full hover:bg-[#E8F2FD] active:scale-[0.94] flex items-center justify-center text-[#0071E3] cursor-pointer touch-manipulation"
                        >
                          <Plus className="w-4 h-4" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() =>
                          setCollapsedProjects((prev) => ({ ...prev, [key]: !prev[key] }))
                        }
                        aria-label={
                          isCollapsed ? t("home.expand_project_aria") : t("home.collapse_project_aria")
                        }
                        className="w-8 h-8 rounded-full hover:bg-[#0F172A]/6 flex items-center justify-center text-[#636366] cursor-pointer touch-manipulation"
                      >
                        <ChevronDown
                          className={`w-4 h-4 transition-transform duration-200 ${
                            isCollapsed ? "-rotate-90" : ""
                          }`}
                        />
                      </button>
                    </div>
                  </div>

                  {/* Compact Title-Only Conversations under this project (latest 3 by default) */}
                  <div className="collapse-grid" data-open={isCollapsed ? "false" : "true"}>
                    <div>
                      <div className="divide-y divide-[#0F172A]/6">
                        {displayItems.map((conv) => {
                          const isRunning = conv.run_state === "RUN_STATE_RUNNING";
                          const unreadKind = unreadMetaByConvId[conv.id]?.kind;
                          const rKey = `grp-${key}-${conv.id}`;
                          return (
                            <SwipeableRow
                              key={rKey}
                              rowKey={rKey}
                              pinned={Boolean(conv.pinned)}
                              isOpen={openSwipeKey === rKey}
                              onOpenChange={setOpenSwipeKey}
                              onTogglePin={() =>
                                void onUpdateConversation(conv.id, { pinned: !conv.pinned })
                              }
                              onArchive={() =>
                                void onUpdateConversation(conv.id, { archived: true })
                              }
                            >
                            <div
                              className="flex items-center gap-1 pr-1 active:bg-[#0071E3]/5 transition-colors"
                            >
                              <button
                                type="button"
                                onPointerDown={(e) => handlePrefetchConversation(conv.id, e)}
                                onClick={() => openConversationPreservingScroll(conv)}
                                className="flex-1 min-w-0 min-h-[44px] flex items-center justify-between gap-2 text-left pl-3.5 pr-1 py-2 cursor-pointer touch-manipulation"
                              >
                                <div className="flex items-center gap-1.5 min-w-0 flex-1">
                                  {isRunning ? (
                                    <Loader2
                                      className="w-3.5 h-3.5 text-[#0071E3] animate-spin shrink-0"
                                      aria-label={t("home.state_running")}
                                    />
                                  ) : unreadKind ? (
                                    <span
                                      aria-label={
                                        unreadKind === "task_error"
                                          ? t("home.state_error_unread")
                                          : t("home.state_done_unread")
                                      }
                                      className={`w-2.5 h-2.5 rounded-full shrink-0 ${
                                        unreadKind === "task_error"
                                          ? "bg-[#E0312B] ring-2 ring-[#FDECEB]"
                                          : "bg-[#1F9D45] ring-2 ring-[#E6F7EC]"
                                      }`}
                                    />
                                  ) : null}
                                  {conv.pinned && (
                                    <Pin className="w-3 h-3 text-[#0071E3] shrink-0" />
                                  )}
                                  {conv.starred && (
                                    <Star className="w-3 h-3 text-[#D98200] fill-[#D98200] shrink-0" />
                                  )}
                                  <span className="text-[14px] font-medium text-[#1D1D1F] truncate">
                                    {conv.title}
                                  </span>
                                </div>
                                <span className="text-[11px] tabular-nums text-[#636366] shrink-0">
                                  {formatRelativeTime(conv.updated_at, lang)}
                                </span>
                              </button>
                              <button
                                type="button"
                                onClick={(e) => openActionMenu(conv, e)}
                                aria-label={t("home.manage_conv_aria", { title: conv.title })}
                                className="w-9 h-9 rounded-full flex items-center justify-center text-[#636366] hover:bg-[#0F172A]/6 shrink-0 cursor-pointer touch-manipulation"
                              >
                                <MoreHorizontal className="w-4 h-4" />
                              </button>
                            </div>
                            </SwipeableRow>
                          );
                        })}
                      </div>

                      {/* Expand more / Collapse back to 3 */}
                      {(group.has_more || isExpandedAll) && !debouncedSearch.trim() && (
                        <button
                          type="button"
                          disabled={isLoadingMore}
                          onClick={() => handleToggleExpandMore(group)}
                          className="w-full py-2 text-center text-[12px] font-medium text-[#0058B3] bg-white/50 hover:bg-[#E8F2FD]/55 border-t border-[#0F172A]/6 cursor-pointer touch-manipulation"
                        >
                          {isLoadingMore
                            ? t("home.loading_all_convs")
                            : isExpandedAll
                            ? t("home.collapse_to_3")
                            : t("home.expand_more", {
                                count: Math.max(0, group.total_count - displayItems.length),
                              })}
                        </button>
                      )}
                    </div>
                  </div>
                </section>
              );
            })
          )
        ) : filteredFlat.length === 0 ? (
          !searchText && syncing ? (
            showSkeleton ? (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ duration: 0.18 }}
                className="space-y-3"
                aria-label={t("home.loading_convs_aria")}
              >
                {[0, 1, 2, 3].map((i) => (
                  <div key={i} className="lg-card rounded-[22px] p-4 space-y-2.5">
                    <div className="h-3.5 w-24 rounded-full agy-skeleton" />
                    <div className="h-4 w-4/5 rounded-full agy-skeleton" />
                    <div className="h-3 w-3/5 rounded-full agy-skeleton" />
                  </div>
                ))}
              </motion.div>
            ) : null
          ) : (
          <div className="mt-14 text-center px-6">
            <div className="w-13 h-13 mx-auto rounded-[18px] lg-pill flex items-center justify-center text-[#0071E3] mb-3">
              <FolderOpen className="w-5 h-5" />
            </div>
            <p className="text-[15px] font-semibold text-[#1D1D1F]">
              {debouncedSearch.trim() ? t("home.empty_convs_search") : t("home.empty_convs_syncing")}
            </p>
            <p className="text-[12.5px] text-[#636366] mt-1">
              {debouncedSearch.trim()
                ? t("home.empty_projects_search_hint")
                : t("home.empty_projects_new_hint")}
            </p>
            <button
              type="button"
              onClick={() => {
                if (debouncedSearch.trim()) {
                  setSearchText("");
                  setDebouncedSearch("");
                } else {
                  onOpenNewChat();
                }
              }}
              className="mt-4 h-9 px-4 rounded-full bg-[#0071E3] text-white text-[13px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.22)] inline-flex items-center gap-1.5 active:scale-[0.97] transition-[transform,opacity,background-color] duration-150 cursor-pointer touch-manipulation"
            >
              {debouncedSearch.trim() ? (
                <>
                  <X className="w-3.5 h-3.5" />
                  {t("home.clear_search")}
                </>
              ) : (
                <>
                  <Plus className="w-3.5 h-3.5" />
                  {t("home.new")}
                </>
              )}
            </button>
          </div>
          )
        ) : (
          filteredFlat.map((conv) => {
            const isRunning = conv.run_state === "RUN_STATE_RUNNING";
            const unreadKind = unreadMetaByConvId[conv.id]?.kind;
            const rKey = `flat-${conv.id}`;

            return (
              <SwipeableRow
                key={rKey}
                rowKey={rKey}
                pinned={Boolean(conv.pinned)}
                isOpen={openSwipeKey === rKey}
                onOpenChange={setOpenSwipeKey}
                onTogglePin={() => void onUpdateConversation(conv.id, { pinned: !conv.pinned })}
                onArchive={() => void onUpdateConversation(conv.id, { archived: true })}
                roundedClass="rounded-[18px] lg-card"
              >
              <div
                className="w-full flex items-center gap-1 pr-1"
              >
                <button
                  type="button"
                  onPointerDown={(e) => handlePrefetchConversation(conv.id, e)}
                  onClick={() => openConversationPreservingScroll(conv)}
                  className="flex-1 min-w-0 min-h-[48px] text-left pl-3.5 pr-1 py-2.5 active:opacity-80 cursor-pointer touch-manipulation"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0 flex-1">
                      {isRunning ? (
                        <Loader2
                          className="w-3.5 h-3.5 text-[#0071E3] animate-spin shrink-0"
                          aria-label={t("home.state_running")}
                        />
                      ) : unreadKind ? (
                        <span
                          aria-label={
                            unreadKind === "task_error"
                              ? t("home.state_error_unread")
                              : t("home.state_done_unread")
                          }
                          className={`w-2.5 h-2.5 rounded-full shrink-0 ${
                            unreadKind === "task_error"
                              ? "bg-[#E0312B] ring-2 ring-[#FDECEB]"
                              : "bg-[#1F9D45] ring-2 ring-[#E6F7EC]"
                          }`}
                        />
                      ) : null}
                      {conv.pinned && <Pin className="w-3 h-3 text-[#0071E3] shrink-0" />}
                      {conv.starred && (
                        <Star className="w-3 h-3 text-[#D98200] fill-[#D98200] shrink-0" />
                      )}
                      <span className="text-[14.5px] font-medium text-[#1D1D1F] truncate">
                        {conv.title}
                      </span>
                    </div>
                    <span className="text-[11px] tabular-nums text-[#636366] shrink-0">
                      {formatRelativeTime(conv.updated_at, lang)}
                    </span>
                  </div>
                  {conv.project_name && (
                    <div className="mt-0.5 text-[11.5px] text-[#636366] truncate">
                      {localizeProjectName(conv.project_name, conv.project_id, lang)}
                    </div>
                  )}
                </button>
                <button
                  type="button"
                  onClick={(e) => openActionMenu(conv, e)}
                  aria-label={t("home.manage_conv_aria", { title: conv.title })}
                  className="w-9 h-9 rounded-full flex items-center justify-center text-[#636366] hover:bg-[#0F172A]/6 shrink-0 cursor-pointer touch-manipulation"
                >
                  <MoreHorizontal className="w-4 h-4" />
                </button>
              </div>
              </SwipeableRow>
            );
          })
        )}
        </div>
      </main>

      {/* Conversation Quick Action Sheet (Pin / Star / Rename / Archive) */}
      <AnimatePresence>
        {actionConv && (
          <motion.div
            key="conv-action-bg"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            onClick={() => setActionConv(null)}
            className="fixed inset-0 z-40 bg-[#0F172A]/24 backdrop-blur-[4px] touch-manipulation"
          />
        )}
        {actionConv && (
          <motion.div
            key="conv-action-sheet"
            initial={{ y: "100%" }}
            animate={{ y: 0 }}
            exit={{ y: "100%" }}
            transition={{ type: "spring", stiffness: 340, damping: 30 }}
            drag="y"
            dragControls={actionDragControls}
            dragListener={false}
            dragConstraints={{ top: 0 }}
            dragElastic={{ top: 0, bottom: 0.35 }}
            onDragEnd={(_, info) => {
              if (info.offset.y > 90 || info.velocity.y > 450) setActionConv(null);
            }}
            className="fixed inset-x-0 bottom-0 z-50 rounded-t-[28px] lg-sheet px-4 pb-4 pt-2.5 safe-bottom space-y-2.5"
          >
            <div
              onPointerDown={(e) => actionDragControls.start(e)}
              className="touch-none select-none cursor-grab active:cursor-grabbing"
            >
              <div className="flex justify-center pb-2">
                <span className="w-10 h-1 rounded-full bg-[#0F172A]/18" aria-hidden="true" />
              </div>
              <div className="flex items-center justify-between gap-2 pb-1">
                <div className="min-w-0">
                  <div className="text-[11.5px] font-medium text-[#636366] truncate">
                    {localizeProjectName(actionConv.project_name, actionConv.project_id, lang)}
                  </div>
                  <div className="text-[15.5px] font-semibold tracking-tight text-[#1D1D1F] truncate">
                    {actionConv.title}
                  </div>
                </div>
                <button
                  type="button"
                  onPointerDown={(e) => e.stopPropagation()}
                  onClick={() => setActionConv(null)}
                  aria-label={t("action.close_aria")}
                  className="w-11 h-11 -mr-1 rounded-full bg-white/80 border border-white flex items-center justify-center text-[#515154] cursor-pointer touch-manipulation shrink-0"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            {renamingInSheet ? (
              <div className="bg-white/90 rounded-[22px] border border-white p-3.5 space-y-3">
                <input
                  type="text"
                  value={renameValue}
                  onChange={(e) => setRenameValue(e.target.value)}
                  placeholder={t("action.rename_placeholder")}
                  className="w-full h-11 px-3.5 rounded-2xl bg-[#F2F5FA] border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] focus:outline-none focus:border-[#0071E3]"
                />
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setRenamingInSheet(false)}
                    className="h-11 px-4 rounded-full bg-[#0F172A]/7 text-[13.5px] font-medium text-[#515154] cursor-pointer touch-manipulation"
                  >
                    {t("action.cancel")}
                  </button>
                  <button
                    type="button"
                    disabled={busyAction || !renameValue.trim()}
                    onClick={() => runAction({ title: renameValue.trim() })}
                    className="h-11 px-5 rounded-full bg-[#0071E3] disabled:opacity-45 text-white text-[13.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.28)] cursor-pointer touch-manipulation"
                  >
                    {t("action.save_title")}
                  </button>
                </div>
              </div>
            ) : (
              <div className="bg-white/88 rounded-[22px] border border-white divide-y divide-[#0F172A]/6 overflow-hidden">
                <button
                  type="button"
                  disabled={busyAction}
                  onClick={() => runAction({ pinned: !actionConv.pinned })}
                  className="w-full flex items-center gap-3 px-4 py-3.5 text-left text-[14.5px] font-medium text-[#1D1D1F] active:bg-[#0071E3]/6 cursor-pointer touch-manipulation"
                >
                  <Pin className="w-4 h-4 text-[#0071E3]" />
                  {actionConv.pinned ? t("action.unpin") : t("action.pin_top")}
                </button>
                <button
                  type="button"
                  disabled={busyAction}
                  onClick={() => runAction({ starred: !actionConv.starred })}
                  className="w-full flex items-center gap-3 px-4 py-3.5 text-left text-[14.5px] font-medium text-[#1D1D1F] active:bg-[#0071E3]/6 cursor-pointer touch-manipulation"
                >
                  <Star
                    className={`w-4 h-4 ${
                      actionConv.starred ? "text-[#D98200] fill-[#D98200]" : "text-[#D98200]"
                    }`}
                  />
                  {actionConv.starred ? t("action.unstar") : t("action.star")}
                </button>
                <button
                  type="button"
                  disabled={busyAction}
                  onClick={() => {
                    setRenameValue(actionConv.title);
                    setRenamingInSheet(true);
                  }}
                  className="w-full flex items-center gap-3 px-4 py-3.5 text-left text-[14.5px] font-medium text-[#1D1D1F] active:bg-[#0071E3]/6 cursor-pointer touch-manipulation"
                >
                  <Pencil className="w-4 h-4 text-[#515154]" />
                  {t("action.rename")}
                </button>
                <button
                  type="button"
                  disabled={busyAction}
                  onClick={() => {
                    if (!confirmArchive) {
                      setConfirmArchive(true);
                      return;
                    }
                    runAction({ archived: true });
                  }}
                  className="w-full flex items-center gap-3 px-4 py-3.5 text-left text-[14.5px] font-medium text-[#C42520] active:bg-[#FDECEB] cursor-pointer touch-manipulation"
                >
                  <Archive className="w-4 h-4" />
                  {confirmArchive ? t("action.archive_confirm") : t("action.archive")}
                </button>
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}, areHomePropsEqual);
