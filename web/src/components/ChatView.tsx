import { Suspense, useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronLeft,
  ChevronUp,
  FileCode2,
  Film,
  ImagePlus,
  Paperclip,
  Pencil,
  Pin,
  Plus,
  RefreshCw,
  RotateCw,
  Search,
  Sparkles,
  Square,
  Star,
  X,
} from "lucide-react";
import type {
  ActiveSubagentItem,
  ContextMetrics,
  ConversationItem,
  FilePreviewKind,
  LiveActivity,
  ModelItem,
  ModifiedFile,
  SkillItem,
  StepAttachment,
  StepsPayload,
  TranscriptStep,
  UploadedAttachment,
} from "../types";
import { api, ApiError, detectConnectionKind, withAuthToken, type ConnectionState } from "../lib/api";
import { mirrorCache } from "../lib/cache";
import { copyAsyncTextReliable, copyTextReliable } from "../lib/clipboard";
import { classifyFileKind } from "../lib/fileKinds";
import { formatBytes, prettifyModel } from "../lib/format";
import { extractReplyMedia } from "../lib/markdown";
import {
  localizeProjectName,
  localizeSkillScopeBadge,
  useI18n,
} from "../lib/i18n";
import {
  loadQuickPhrases,
  MAX_QUICK_PHRASES,
  resetQuickPhrases,
  saveQuickPhrases,
} from "../lib/quickPhrases";
import {
  buildQuoteExcerpt,
  ChatTurnItem,
  LiveProgressCard,
  type MergedTurn,
} from "./ChatTurnItem";
import { isNoiseTool } from "../lib/stepTrace";
import { useBackHandler } from "../lib/backStack";
import { isAndroidDevice } from "../lib/platform";
import type { LightboxImageItem } from "./ImageLightbox";
import { ContextPopover } from "./ContextPopover";
import {
  CommentComposerModal,
  compileMessageWithComments,
  PendingCommentsTray,
  SelectionActionPill,
  useTextSelectionInContainer,
  type DraftSelectionComment,
} from "./SelectionCommentBar";
import { lazyWithChunkRetry, SheetErrorBoundary } from "../lib/lazyRetry";
import { useDelayedVisible } from "../lib/useDelayedVisible";

const LazyFilesSheet = lazyWithChunkRetry(() =>
  import("./FilesSheet").then((m) => ({ default: m.FilesSheet }))
);
const LazyDocViewerSheet = lazyWithChunkRetry(() =>
  import("./DocViewerSheet").then((m) => ({ default: m.DocViewerSheet }))
);
const LazyMediaPreviewSheet = lazyWithChunkRetry(() =>
  import("./MediaPreviewSheet").then((m) => ({ default: m.MediaPreviewSheet }))
);
const LazySkillPickerSheet = lazyWithChunkRetry(() =>
  import("./SkillPickerSheet").then((m) => ({ default: m.SkillPickerSheet }))
);
const LazyModelPickerSheet = lazyWithChunkRetry(() =>
  import("./ModelPickerSheet").then((m) => ({ default: m.ModelPickerSheet }))
);
const LazyImageLightbox = lazyWithChunkRetry(() =>
  import("./ImageLightbox").then((m) => ({ default: m.ImageLightbox }))
);

interface ChatViewProps {
  conversation: ConversationItem;
  connectionState: ConnectionState;
  onBack: () => void;
  onHardReload: () => Promise<void>;
  updateAvailable: boolean;
  notificationBell?: ReactNode;
  onUpdateConversation: (
    conversationId: string,
    patch: { title?: string; pinned?: boolean; starred?: boolean; archived?: boolean }
  ) => Promise<void>;
  onToast: (msg: string) => void;
  onAuthExpired: () => void;
  onMetaUpdated: (
    conversationId: string,
    patch: { run_state?: string; context?: ContextMetrics; modified_files?: ModifiedFile[] }
  ) => void;
}

interface OptimisticMessage {
  clientId: string;
  content: string;
  attachments: UploadedAttachment[];
  model?: string;
  status: "sending" | "delivered" | "failed";
  errorText?: string;
  baselineStepIndex: number;
}

function summarizeToolCall(name: string, args: Record<string, unknown>): string {
  const path = (args.Path || args.path) as string | undefined;
  const cmd = (args.CommandLine || args.command) as string | undefined;
  const summary = args.toolSummary as string | undefined;
  const focus = args.focus as string | undefined;
  if (summary) return `${name} · ${summary}`;
  if (focus) return `${name} · ${focus}`;
  if (path) {
    const base = path.split("/").pop() || path;
    return `${name} · ${base}`;
  }
  if (cmd) return `${name} · ${cmd.slice(0, 48)}`;
  return name;
}

const SLIM_STEPS_OPTS = { slim: true, includeThinking: false } as const;
const OLDER_HISTORY_PAGE_SIZE = 80;
const EMPTY_STRS: string[] = [];
const EMPTY_NUMS: number[] = [];
const EMPTY_ATTS: StepAttachment[] = [];
const EMPTY_TOOLS: { name: string; summary: string }[] = [];

function isDoneStepStatus(status: string | undefined): boolean {
  const normalized = (status || "").trim().toUpperCase();
  return normalized === "DONE" || normalized === "STEP_STATUS_DONE";
}

function sameStringArray(a: string[], b: string[]): boolean {
  if (a === b) return true;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i] !== b[i]) return false;
  }
  return true;
}

function sameNumberArray(a: number[] | undefined, b: number[] | undefined): boolean {
  const aa = a && a.length > 0 ? a : EMPTY_NUMS;
  const bb = b && b.length > 0 ? b : EMPTY_NUMS;
  if (aa === bb) return true;
  if (aa.length !== bb.length) return false;
  for (let i = 0; i < aa.length; i += 1) {
    if (aa[i] !== bb[i]) return false;
  }
  return true;
}

function sameToolCalls(
  a: { name: string; summary: string }[],
  b: { name: string; summary: string }[]
): boolean {
  if (a === b) return true;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (a[i].name !== b[i].name || a[i].summary !== b[i].summary) return false;
  }
  return true;
}

function sameAttachments(a: StepAttachment[], b: StepAttachment[]): boolean {
  if (a === b) return true;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i += 1) {
    if (
      a[i].path !== b[i].path ||
      a[i].filename !== b[i].filename ||
      a[i].mime_type !== b[i].mime_type ||
      a[i].is_image !== b[i].is_image
    ) {
      return false;
    }
  }
  return true;
}

function isSameMergedTurn(a: MergedTurn, b: MergedTurn): boolean {
  return (
    a.id === b.id &&
    a.kind === b.kind &&
    a.origin === b.origin &&
    a.content === b.content &&
    a.model === b.model &&
    a.createdAt === b.createdAt &&
    sameStringArray(a.media, b.media) &&
    sameAttachments(a.attachments, b.attachments) &&
    sameStringArray(a.thinkingParts, b.thinkingParts) &&
    sameNumberArray(a.thinkingStepIndices, b.thinkingStepIndices) &&
    sameToolCalls(a.toolCalls, b.toolCalls) &&
    sameStringArray(a.progressNotes, b.progressNotes) &&
    a.hiddenNoiseCount === b.hiddenNoiseCount
  );
}

function isSameStepShallow(a: TranscriptStep, b: TranscriptStep): boolean {
  if (a === b) return true;
  if (
    a.step_index !== b.step_index ||
    a.kind !== b.kind ||
    a.origin !== b.origin ||
    a.subtype !== b.subtype ||
    a.status !== b.status ||
    a.created_at !== b.created_at ||
    a.content !== b.content ||
    a.model !== b.model ||
    a.thinking !== b.thinking ||
    Boolean(a.has_thinking) !== Boolean(b.has_thinking)
  ) {
    return false;
  }
  const aTcs = a.tool_calls || [];
  const bTcs = b.tool_calls || [];
  if (aTcs.length !== bTcs.length) return false;
  for (let i = 0; i < aTcs.length; i += 1) {
    if (aTcs[i].name !== bTcs[i].name || aTcs[i].summary !== bTcs[i].summary) {
      return false;
    }
    if (
      aTcs[i].summary === undefined &&
      bTcs[i].summary === undefined &&
      aTcs[i].args !== bTcs[i].args
    ) {
      return false;
    }
  }
  const aAtts = a.attachments || EMPTY_ATTS;
  const bAtts = b.attachments || EMPTY_ATTS;
  if (!sameAttachments(aAtts, bAtts)) return false;
  const aMedia = a.media || EMPTY_STRS;
  const bMedia = b.media || EMPTY_STRS;
  return sameStringArray(aMedia, bMedia);
}

/** Merge raw transcript steps into one clean Assistant card per user turn (folding intermediate progress & filtering noise tools). */
function buildDisplayTurns(steps: TranscriptStep[], prevTurns: MergedTurn[] = []): MergedTurn[] {
  const prevById = prevTurns.length > 0 ? new Map<string, MergedTurn>() : null;
  if (prevById) {
    for (const pt of prevTurns) {
      prevById.set(pt.id, pt);
    }
  }

  const turns: MergedTurn[] = [];
  let pendingThinking: string[] = [];
  let pendingThinkingIndices: number[] = [];
  let pendingTools: { name: string; summary: string }[] = [];
  let pendingProgressNotes: string[] = [];
  let pendingHiddenNoise = 0;
  let pendingContent = "";
  let pendingContentStepIndex = -1;
  let pendingModel: string | null = null;
  let pendingCreatedAt = "";
  let pendingFirstStepIndex = -1;

  function pushShared(candidate: MergedTurn) {
    const prev = prevById?.get(candidate.id);
    turns.push(prev && isSameMergedTurn(prev, candidate) ? prev : candidate);
  }

  function flushAssistantRound() {
    if (
      !pendingContent &&
      pendingThinking.length === 0 &&
      pendingThinkingIndices.length === 0 &&
      pendingTools.length === 0 &&
      pendingProgressNotes.length === 0
    ) {
      pendingHiddenNoise = 0;
      pendingModel = null;
      pendingCreatedAt = "";
      pendingFirstStepIndex = -1;
      pendingContentStepIndex = -1;
      return;
    }
    const id = pendingContent
      ? `a-${pendingContentStepIndex >= 0 ? pendingContentStepIndex : turns.length}`
      : `trace-${pendingFirstStepIndex >= 0 ? pendingFirstStepIndex : turns.length}`;
    pushShared({
      id,
      kind: "assistant",
      content: pendingContent,
      media: EMPTY_STRS,
      attachments: EMPTY_ATTS,
      thinkingParts: pendingThinking.length > 0 ? pendingThinking : EMPTY_STRS,
      thinkingStepIndices:
        pendingThinkingIndices.length > 0 ? pendingThinkingIndices : EMPTY_NUMS,
      toolCalls: pendingTools.length > 0 ? pendingTools : EMPTY_TOOLS,
      progressNotes: pendingProgressNotes.length > 0 ? pendingProgressNotes : EMPTY_STRS,
      hiddenNoiseCount: pendingHiddenNoise,
      model: pendingModel,
      createdAt: pendingCreatedAt,
    });
    pendingThinking = [];
    pendingThinkingIndices = [];
    pendingTools = [];
    pendingProgressNotes = [];
    pendingHiddenNoise = 0;
    pendingContent = "";
    pendingContentStepIndex = -1;
    pendingModel = null;
    pendingCreatedAt = "";
    pendingFirstStepIndex = -1;
  }

  for (const s of steps) {
    if (s.kind === "user") {
      flushAssistantRound();
      const rawMedia = s.media && s.media.length > 0 ? s.media : EMPTY_STRS;
      const resolvedAtts: StepAttachment[] =
        s.attachments && s.attachments.length > 0
          ? s.attachments
          : rawMedia.length > 0
          ? rawMedia.map((mp) => ({
              filename: mp.split("/").pop() || "file",
              mime_type: /\.(png|jpe?g|webp|gif|bmp|heic)$/i.test(mp)
                ? "image/png"
                : "application/octet-stream",
              path: mp,
              is_image: /\.(png|jpe?g|webp|gif|bmp|heic)$/i.test(mp),
            }))
          : EMPTY_ATTS;
      pushShared({
        id: `u-${s.step_index}`,
        kind: "user",
        origin: s.origin,
        content: s.content,
        media: rawMedia,
        attachments: resolvedAtts,
        thinkingParts: EMPTY_STRS,
        thinkingStepIndices: EMPTY_NUMS,
        toolCalls: EMPTY_TOOLS,
        progressNotes: EMPTY_STRS,
        hiddenNoiseCount: 0,
        createdAt: s.created_at,
      });
      continue;
    }

    if (s.kind === "assistant") {
      if (s.model) pendingModel = s.model;
      if (!pendingCreatedAt) pendingCreatedAt = s.created_at;
      if (pendingFirstStepIndex < 0) pendingFirstStepIndex = s.step_index;
      const trimmedThinking = s.thinking?.trim();
      if (trimmedThinking) {
        pendingThinking.push(trimmedThinking);
      } else if (s.has_thinking && s.thinking === undefined) {
        pendingThinkingIndices.push(s.step_index);
      }
      if (s.tool_calls?.length) {
        for (const tc of s.tool_calls) {
          if (isNoiseTool(tc.name)) {
            pendingHiddenNoise += 1;
            continue;
          }
          const summary =
            typeof tc.summary === "string" && tc.summary.length > 0
              ? tc.summary
              : summarizeToolCall(tc.name, tc.args || {});
          pendingTools.push({
            name: tc.name,
            summary,
          });
        }
      }
      const trimmedContent = s.content?.trim();
      if (trimmedContent) {
        if (pendingContent) {
          pendingProgressNotes.push(pendingContent);
        }
        pendingContent = trimmedContent;
        pendingContentStepIndex = s.step_index;
        if (s.created_at) pendingCreatedAt = s.created_at;
      }
      continue;
    }

    if (s.kind === "system" && s.subtype === "error_message" && s.content?.trim()) {
      flushAssistantRound();
      pushShared({
        id: `sys-${s.step_index}`,
        kind: "system",
        content: s.content.trim(),
        media: EMPTY_STRS,
        attachments: EMPTY_ATTS,
        thinkingParts: EMPTY_STRS,
        thinkingStepIndices: EMPTY_NUMS,
        toolCalls: EMPTY_TOOLS,
        progressNotes: EMPTY_STRS,
        hiddenNoiseCount: 0,
        createdAt: s.created_at,
      });
    }
  }

  flushAssistantRound();

  if (turns.length === prevTurns.length) {
    let allIdentical = true;
    for (let i = 0; i < turns.length; i += 1) {
      if (turns[i] !== prevTurns[i]) {
        allIdentical = false;
        break;
      }
    }
    if (allIdentical) return prevTurns;
  }
  return turns;
}

export function ChatView({
  conversation,
  connectionState,
  onBack,
  onHardReload,
  updateAvailable,
  notificationBell,
  onUpdateConversation,
  onToast,
  onAuthExpired,
  onMetaUpdated,
}: ChatViewProps) {
  const [steps, setSteps] = useState<TranscriptStep[]>([]);
  const [latestStepIndex, setLatestStepIndex] = useState<number>(-1);
  const [runState, setRunState] = useState<string>(conversation.run_state);
  const [streamState, setStreamState] = useState<ConnectionState>("connected");
  const [liveActivity, setLiveActivity] = useState<LiveActivity | null>(null);
  const [runResetKey, setRunResetKey] = useState<number>(0);
  const [pendingMessages, setPendingMessages] = useState<OptimisticMessage[]>([]);
  const [context, setContext] = useState<ContextMetrics | null>(
    (conversation.context as ContextMetrics) || null
  );
  const [modifiedFiles, setModifiedFiles] = useState<ModifiedFile[]>(
    conversation.modified_files || []
  );
  const [draft, setDraft] = useState("");
  const [attachments, setAttachments] = useState<UploadedAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const [stopping, setStopping] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [contextOpen, setContextOpen] = useState(false);
  const [filesOpen, setFilesOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [renameDraft, setRenameDraft] = useState(conversation.title);
  const [lightboxState, setLightboxState] = useState<{
    items: LightboxImageItem[];
    index: number;
  } | null>(null);
  const conversationImagesRef = useRef<LightboxImageItem[]>([]);
  const [expandedTraces, setExpandedTraces] = useState<Record<string, boolean>>({});
  const [loadingThinkingTurns, setLoadingThinkingTurns] = useState<Record<string, boolean>>({});
  const [thinkingErrorTurns, setThinkingErrorTurns] = useState<Record<string, boolean>>({});
  const [copiedId, setCopiedId] = useState<string>("");
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const [composerFocused, setComposerFocused] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillPickerOpen, setSkillPickerOpen] = useState(false);
  const [plusMenuOpen, setPlusMenuOpen] = useState(false);
  const [models, setModels] = useState<ModelItem[]>([]);
  const [modelsLoading, setModelsLoading] = useState(false);
  const [modelPickerOpen, setModelPickerOpen] = useState(false);
  const [selectedModelId, setSelectedModelId] = useState<string>("");
  const [selectedEffort, setSelectedEffort] = useState<string>(
    () => conversation.reasoning_effort || ""
  );
  const [selectedApprovalPolicy, setSelectedApprovalPolicy] = useState<string>(
    () => conversation.approval_mode || ""
  );
  const modelsLoadedRef = useRef(false);
  const convEngine = conversation.engine === "codex" ? "codex" : "antigravity";
  const [activeSubagents, setActiveSubagents] = useState<ActiveSubagentItem[]>([]);
  const [hasMoreBefore, setHasMoreBefore] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const skillsLoadedRef = useRef(false);
  const [docPreview, setDocPreview] = useState<{ path: string; title: string } | null>(null);
  const [mediaPreview, setMediaPreview] = useState<{
    path: string;
    title: string;
    kind: FilePreviewKind;
  } | null>(null);
  // Sticky lazy-mount flags so secondary sheets stay unloaded on cold boot yet preserve Framer exit springs
  const [filesEverOpened, setFilesEverOpened] = useState(false);
  const [docEverOpened, setDocEverOpened] = useState(false);
  const [mediaSheetEverOpened, setMediaSheetEverOpened] = useState(false);
  const [skillsEverOpened, setSkillsEverOpened] = useState(false);
  const [modelsEverOpened, setModelsEverOpened] = useState(false);
  const [lightboxEverOpened, setLightboxEverOpened] = useState(false);
  // Lightweight in-chat search (pure in-memory, zero backend round-trips)
  const [chatSearchQuery, setChatSearchQuery] = useState("");
  const [chatSearchIdx, setChatSearchIdx] = useState(0);
  const lastAutoJumpedQueryRef = useRef("");
  const turnNodesRef = useRef<Map<string, HTMLDivElement>>(new Map());
  // Quick phrases stored inside `+` popover (localStorage persisted, zero main-screen clutter)
  const [editingPhrases, setEditingPhrases] = useState(false);
  const [newPhraseDraft, setNewPhraseDraft] = useState("");
  // Inline text selection -> comment queue (Antigravity / Codex desktop parity)
  const [pendingComments, setPendingComments] = useState<DraftSelectionComment[]>([]);
  const [commentDraftTarget, setCommentDraftTarget] = useState<{
    id?: string;
    quote: string;
    initialComment?: string;
    sourceLabel?: string;
  } | null>(null);

  const openLightboxForUrl = useCallback(
    (
      targetUrl: string,
      label?: string,
      customGallery?: { items: LightboxImageItem[]; index: number }
    ) => {
      if (customGallery && customGallery.items.length > 0) {
        setLightboxEverOpened(true);
        setLightboxState({
          items: customGallery.items,
          index: Math.max(0, Math.min(customGallery.items.length - 1, customGallery.index)),
        });
        return;
      }
      if (!targetUrl) return;
      setLightboxEverOpened(true);
      const all = conversationImagesRef.current;
      const idx = all.findIndex((item) => item.url === targetUrl);
      if (idx >= 0) {
        setLightboxState({ items: all, index: idx });
      } else {
        setLightboxState({ items: [{ url: targetUrl, label }], index: 0 });
      }
    },
    []
  );

  const openLocalPreview = useCallback(
    (rawPath: string, label?: string, hintedKind?: FilePreviewKind, mimeType = "") => {
      if (!rawPath) return;
      const kind = hintedKind || classifyFileKind(rawPath, mimeType);
      const displayTitle = label || rawPath.split("/").pop() || "";
      if (kind === "image") {
        const rawUrl = api.buildFileRawUrl({
          path: rawPath,
          conversation_id: conversation.id,
          project_id: conversation.project_id || undefined,
          thumb: false,
        });
        openLightboxForUrl(rawUrl, displayTitle);
        return;
      }
      if (kind === "text") {
        setDocPreview({ path: rawPath, title: displayTitle });
        return;
      }
      setMediaSheetEverOpened(true);
      setMediaPreview({ path: rawPath, title: displayTitle, kind });
    },
    [conversation.id, conversation.project_id, openLightboxForUrl]
  );

  const chatRootRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const { selectedText: chatSelectedText, clearSelection: clearChatSelection } =
    useTextSelectionInContainer(
      scrollRef,
      !docPreview && !mediaPreview && !commentDraftTarget
    );
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const photoInputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const blurTimerRef = useRef<number | null>(null);
  const swipeTrackRef = useRef<{
    active: boolean;
    locked: boolean;
    startX: number;
    startY: number;
    startTs: number;
    lastX: number;
    lastTs: number;
    currentX: number;
    velocity: number;
    closing: boolean;
  }>({
    active: false,
    locked: false,
    startX: 0,
    startY: 0,
    startTs: 0,
    lastX: 0,
    lastTs: 0,
    currentX: 0,
    velocity: 0,
    closing: false,
  });
  const { lang, t } = useI18n();
  const [quickPhrases, setQuickPhrases] = useState<string[]>(() => loadQuickPhrases(lang));
  const latestStepRef = useRef<number>(-1);
  const stepsRef = useRef<TranscriptStep[]>([]);
  const draftRef = useRef<string>("");
  const draftHydratedRef = useRef<boolean>(false);
  const runStateRef = useRef<string>(conversation.run_state);
  const contextRef = useRef<ContextMetrics | null>(
    (conversation.context as ContextMetrics) || null
  );
  const modifiedFilesRef = useRef<ModifiedFile[]>(conversation.modified_files || []);
  const streamStateRef = useRef<ConnectionState>("connected");
  const activeCidRef = useRef<string>(conversation.id);
  const loadingThinkingStepsRef = useRef<Set<number>>(new Set());
  const hydratedThinkingRef = useRef<Map<number, string>>(new Map());
  const prevTurnsRef = useRef<MergedTurn[]>([]);
  const prevTurnsCidRef = useRef<string>(conversation.id);
  const postSendTimerRef = useRef<number | null>(null);
  const nearBottomRef = useRef<boolean>(true);
  const openingSnapRef = useRef<boolean>(true);
  const conn = detectConnectionKind(lang);

  useEffect(() => {
    latestStepRef.current = latestStepIndex;
  }, [latestStepIndex]);

  useEffect(() => {
    stepsRef.current = steps;
  }, [steps]);

  useEffect(() => {
    draftRef.current = draft;
  }, [draft]);

  useEffect(() => {
    runStateRef.current = runState;
  }, [runState]);

  useEffect(() => {
    contextRef.current = context;
  }, [context]);

  useEffect(() => {
    modifiedFilesRef.current = modifiedFiles;
  }, [modifiedFiles]);

  useEffect(() => {
    streamStateRef.current = streamState;
  }, [streamState]);

  useEffect(() => {
    setRenameDraft(conversation.title);
  }, [conversation.title]);

  useEffect(() => {
    setQuickPhrases(loadQuickPhrases(lang));
  }, [lang]);

  useEffect(() => {
    if (filesOpen) setFilesEverOpened(true);
  }, [filesOpen]);
  useEffect(() => {
    if (docPreview) setDocEverOpened(true);
  }, [docPreview]);
  useEffect(() => {
    if (skillPickerOpen) setSkillsEverOpened(true);
  }, [skillPickerOpen]);
  useEffect(() => {
    if (modelPickerOpen) setModelsEverOpened(true);
  }, [modelPickerOpen]);
  useEffect(() => {
    if (lightboxState) setLightboxEverOpened(true);
  }, [lightboxState]);
  useEffect(() => {
    if (!plusMenuOpen) {
      setEditingPhrases(false);
      setNewPhraseDraft("");
    }
  }, [plusMenuOpen]);

  useEffect(() => {
    setPendingMessages([]);
    setLiveActivity(null);
    setActiveSubagents([]);
    setSelectedModelId("");
    setPlusMenuOpen(false);
    setModelPickerOpen(false);
    setRenaming(false);
    setMenuOpen(false);
    setDocPreview(null);
    setMediaPreview(null);
    setStopping(false);
    setChatSearchQuery("");
    setChatSearchIdx(0);
    setHasMoreBefore(false);
    setExpandedTraces({});
    setLoadingThinkingTurns({});
    setThinkingErrorTurns({});
    loadingThinkingStepsRef.current.clear();
    hydratedThinkingRef.current.clear();
    lastAutoJumpedQueryRef.current = "";
    modelsLoadedRef.current = false;
    skillsLoadedRef.current = false;
    setSelectedModelId("");
    setSelectedEffort(conversation.reasoning_effort || "");
    setSelectedApprovalPolicy(conversation.approval_mode || "");
    setPendingComments([]);
    setCommentDraftTarget(null);
  }, [conversation.id, conversation.reasoning_effort, conversation.approval_mode]);

  const loadModels = useCallback(async (force = false) => {
    if (!force && modelsLoadedRef.current) return;
    setModelsLoading(true);
    try {
      const res = await api.listModels(convEngine);
      setModels(res.models || []);
      modelsLoadedRef.current = true;
    } catch {
      // non-blocking
    } finally {
      setModelsLoading(false);
    }
  }, [convEngine]);

  useEffect(() => {
    if (modelPickerOpen) {
      void loadModels(false);
    }
  }, [modelPickerOpen, loadModels]);

  const loadSkills = useCallback(
    async (refresh = false) => {
      if (!refresh && skillsLoadedRef.current) return;
      setSkillsLoading(true);
      try {
        const res = await api.listSkills({
          engine: convEngine,
          project_id: conversation.project_id || undefined,
          conversation_id: conversation.id,
          refresh,
        });
        setSkills(res.skills || []);
        skillsLoadedRef.current = true;
      } catch {
        // non-blocking
      } finally {
        setSkillsLoading(false);
      }
    },
    [convEngine, conversation.id, conversation.project_id]
  );

  const scrollToBottom = useCallback((smooth = false) => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({
      top: el.scrollHeight,
      behavior: smooth ? "smooth" : "auto",
    });
  }, []);

  const mergeStepsPreservingThinking = useCallback(
    (
      baseSteps: TranscriptStep[],
      incomingSteps: TranscriptStep[],
      fromStream = false
    ) => {
      if (incomingSteps.length === 0) {
        return { nextSteps: baseSteps, changed: false };
      }
      const byIndex = new Map<number, TranscriptStep>();
      for (const s of baseSteps) {
        byIndex.set(s.step_index, s);
      }
      let changed = false;
      for (const raw of incomingSteps) {
        const prev = byIndex.get(raw.step_index);
        let candidate = raw;
        // Protect completed & full-hydrated steps against stale or truncated concurrent SSE frames
        if (fromStream && prev && prev.kind === candidate.kind) {
          const prevDone = isDoneStepStatus(prev.status);
          const candDone = isDoneStepStatus(candidate.status);
          if (prevDone && !candDone) {
            continue;
          }
          const keepPrevContent =
            (prev.content?.length || 0) > (candidate.content?.length || 0);
          const keepPrevAttachments =
            (prev.attachments?.length || 0) > (candidate.attachments?.length || 0);
          if (keepPrevContent || keepPrevAttachments) {
            candidate = {
              ...candidate,
              content: keepPrevContent ? prev.content : candidate.content,
              attachments: keepPrevAttachments ? prev.attachments : candidate.attachments,
            };
          }
        }
        if (raw.kind === "assistant" && raw.thinking === undefined) {
          const cachedThinking = hydratedThinkingRef.current.get(raw.step_index);
          if (cachedThinking !== undefined) {
            candidate = {
              ...candidate,
              thinking: cachedThinking,
              has_thinking: Boolean(cachedThinking.trim()),
            };
          } else if (prev && prev.thinking !== undefined) {
            candidate = {
              ...candidate,
              thinking: prev.thinking,
              has_thinking: Boolean(prev.thinking.trim()),
            };
          }
        } else if (raw.kind === "assistant" && raw.thinking !== undefined) {
          hydratedThinkingRef.current.set(raw.step_index, raw.thinking);
        }
        if (prev && isSameStepShallow(prev, candidate)) {
          continue;
        }
        byIndex.set(raw.step_index, candidate);
        changed = true;
      }
      if (!changed) {
        return { nextSteps: baseSteps, changed: false };
      }
      const nextSteps = Array.from(byIndex.values()).sort(
        (a, b) => a.step_index - b.step_index
      );
      return { nextSteps, changed: true };
    },
    []
  );

  const mergeIncoming = useCallback(
    (
      incoming: Omit<StepsPayload, "conversation_id"> & { conversation_id?: string },
      fromStream = false
    ) => {
      const { nextSteps, changed: stepsChanged } = mergeStepsPreservingThinking(
        stepsRef.current,
        incoming.steps,
        fromStream
      );
      if (stepsChanged) {
        stepsRef.current = nextSteps;
        setSteps(nextSteps);
      }

      if (incoming.steps.length > 0) {
        // Retire any optimistic bubbles once the real user step lands in transcript.jsonl
        const maxIncomingUserIdx = incoming.steps
          .filter((s) => s.kind === "user")
          .reduce((mx, s) => Math.max(mx, s.step_index), -1);
        if (maxIncomingUserIdx >= 0) {
          setPendingMessages((prev) => {
            const filtered = prev.filter(
              (pm) => pm.status === "failed" || pm.baselineStepIndex >= maxIncomingUserIdx
            );
            return filtered.length === prev.length ? prev : filtered;
          });
        }
      }

      const prevLatest = latestStepRef.current;
      const nextLatest = Math.max(prevLatest, incoming.latest_step_index);
      if (nextLatest !== prevLatest) {
        latestStepRef.current = nextLatest;
        setLatestStepIndex(nextLatest);
      }

      const prevRunState = runStateRef.current;
      if (incoming.run_state !== prevRunState) {
        runStateRef.current = incoming.run_state;
        setRunState(incoming.run_state);
      }

      if (
        incoming.run_state === "RUN_STATE_RUNNING" ||
        incoming.run_state === "RUN_STATE_CANCELLING"
      ) {
        if (incoming.live_activity !== undefined) {
          setLiveActivity(incoming.live_activity || null);
        }
      } else {
        setLiveActivity(null);
        setStopping(false);
      }
      if (incoming.active_subagents !== undefined) {
        setActiveSubagents(incoming.active_subagents || []);
      }

      const prevContext = contextRef.current;
      const nextContext = incoming.context ?? prevContext;
      if (incoming.context) {
        contextRef.current = incoming.context;
        setContext(incoming.context);
        if (incoming.context.model) {
          setSelectedModelId((cur) => (cur && cur === incoming.context.model ? "" : cur));
        }
      }

      // Slim SSE deltas omit modified_files (or may send null) when unchanged: strictly preserve existing list!
      const hasIncomingModFiles = Array.isArray(incoming.modified_files);
      const nextModifiedFiles = hasIncomingModFiles
        ? incoming.modified_files!
        : modifiedFilesRef.current;
      if (hasIncomingModFiles) {
        modifiedFilesRef.current = nextModifiedFiles;
        setModifiedFiles(nextModifiedFiles);
      }

      onMetaUpdated(conversation.id, {
        run_state: incoming.run_state,
        context: incoming.context,
        modified_files: hasIncomingModFiles ? nextModifiedFiles : undefined,
      });

      if (
        stepsChanged ||
        nextLatest !== prevLatest ||
        incoming.run_state !== prevRunState ||
        hasIncomingModFiles ||
        nextContext !== prevContext
      ) {
        mirrorCache.saveThread({
          conversationId: conversation.id,
          steps: nextSteps,
          latestStepIndex: nextLatest,
          runState: incoming.run_state,
          context: nextContext,
          modifiedFiles: nextModifiedFiles,
          updatedAt: Date.now(),
        });
      }

      if (stepsChanged && nearBottomRef.current) {
        requestAnimationFrame(() => scrollToBottom(true));
      }
    },
    [conversation.id, mergeStepsPreservingThinking, onMetaUpdated, scrollToBottom]
  );

  const syncIncremental = useCallback(
    async (
      forceFull = false,
      customLimit?: number,
      prefetchedPromise?: Promise<StepsPayload> | null
    ) => {
      const cid = conversation.id;
      setSyncing(true);
      try {
        const cursor = forceFull ? -1 : latestStepRef.current;
        const limit = customLimit ?? (cursor < 0 ? 60 : 200);
        const prefetched =
          prefetchedPromise !== undefined
            ? prefetchedPromise
            : !forceFull
            ? api.consumePrefetchedSteps(cid, cursor, true, limit, SLIM_STEPS_OPTS)
            : null;
        let payload: StepsPayload;
        if (prefetched) {
          try {
            payload = await prefetched;
          } catch (err: unknown) {
            if (err instanceof ApiError && err.status === 401) throw err;
            payload = await api.getSteps(cid, cursor, true, limit, {
              ...SLIM_STEPS_OPTS,
              markRead: true,
            });
          }
        } else {
          payload = await api.getSteps(cid, cursor, true, limit, {
            ...SLIM_STEPS_OPTS,
            markRead: true,
          });
        }
        if (activeCidRef.current !== cid) return;
        if (cursor < 0) {
          setHasMoreBefore(Boolean(payload.has_more_before));
        }
        if (forceFull) {
          stepsRef.current = [];
          latestStepRef.current = -1;
        }
        mergeIncoming(payload);
      } catch (err: unknown) {
        if (err instanceof ApiError && err.status === 401) {
          onAuthExpired();
        }
      } finally {
        if (activeCidRef.current === cid) {
          setSyncing(false);
        }
      }
    },
    [conversation.id, mergeIncoming, onAuthExpired]
  );

  async function handleLoadOlderHistory() {
    if (loadingOlder) return;
    const minStepIndex = stepsRef.current[0]?.step_index;
    if (minStepIndex === undefined || minStepIndex <= 0) {
      setHasMoreBefore(false);
      return;
    }
    const cid = conversation.id;
    setLoadingOlder(true);
    openingSnapRef.current = false;
    nearBottomRef.current = false;
    try {
      const payload = await api.getSteps(cid, -1, true, OLDER_HISTORY_PAGE_SIZE, {
        beforeStep: minStepIndex,
        slim: true,
        includeThinking: false,
        markRead: false,
      });
      if (activeCidRef.current !== cid) return;
      const olderSteps = payload.steps || [];
      setHasMoreBefore(Boolean(payload.has_more_before) && olderSteps.length > 0);
      // Prepend strictly without jumping latestStepRef forward past unseen live tail steps
      const { nextSteps, changed } = mergeStepsPreservingThinking(
        stepsRef.current,
        olderSteps
      );
      if (changed) {
        // Sample scroll metrics right before committing prepended nodes to avoid mid-flight drift
        const el = scrollRef.current;
        const prevScrollHeight = el ? el.scrollHeight : 0;
        const prevScrollTop = el ? el.scrollTop : 0;
        stepsRef.current = nextSteps;
        setSteps(nextSteps);
        mirrorCache.saveThread({
          conversationId: cid,
          steps: nextSteps,
          latestStepIndex: latestStepRef.current,
          runState: runStateRef.current,
          context: contextRef.current,
          modifiedFiles: modifiedFilesRef.current,
          updatedAt: Date.now(),
        });
        requestAnimationFrame(() => {
          if (scrollRef.current) {
            const delta = scrollRef.current.scrollHeight - prevScrollHeight;
            scrollRef.current.scrollTop = Math.max(0, prevScrollTop + delta);
          }
        });
      }
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 401) {
        onAuthExpired();
      } else {
        onToast(t("chat.load_older_failed"));
      }
    } finally {
      if (activeCidRef.current === cid) {
        setLoadingOlder(false);
      }
    }
  }

  const snapToBottom = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    requestAnimationFrame(() => {
      if (scrollRef.current) {
        scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      }
    });
  }, []);

  // Step 1: Hydrate INSTANTLY from IndexedDB (<50ms), jump straight to latest message, then sync + open SSE
  useEffect(() => {
    const cid = conversation.id;
    let cancelled = false;
    let closeSse: (() => void) | null = null;
    let lastWakeAt = Date.now();
    activeCidRef.current = cid;
    draftHydratedRef.current = false;
    openingSnapRef.current = true;
    nearBottomRef.current = true;
    setShowScrollBottom(false);
    setStreamState("connected");
    streamStateRef.current = "connected";

    function attachSse() {
      if (cancelled || document.visibilityState !== "visible") return;
      if (closeSse) closeSse();
      closeSse = api.openStepsStream(
        cid,
        () => latestStepRef.current,
        (payload) => {
          if (!cancelled && activeCidRef.current === cid) {
            mergeIncoming(payload, true);
          }
        },
        {
          slim: true,
          includeThinking: false,
          onStateChange: (st) => {
            if (!cancelled) {
              streamStateRef.current = st;
              setStreamState(st);
            }
          },
          onReconnected: () => {
            if (!cancelled) void syncIncremental(false);
          },
        }
      );
    }

    async function boot() {
      const cached = await mirrorCache.getThread(cid);
      if (cancelled) return;

      // Migrate legacy CachedThread.draft to localStorage & strip it from IndexedDB (prevents 0-step draft resurrection)
      const storedDraft = mirrorCache.getDraft(cid);
      const hasLegacyDraft = Boolean(cached && cached.draft);
      const legacyDraft = !storedDraft && cached?.draft ? cached.draft : "";
      const initialDraft = storedDraft || legacyDraft;
      if (legacyDraft) {
        mirrorCache.setDraft(cid, legacyDraft);
      }
      if (hasLegacyDraft && cached) {
        const { draft: _droppedDraft, ...cleanedCached } = cached;
        void _droppedDraft;
        mirrorCache.saveThread(cleanedCached);
      }
      draftRef.current = initialDraft;
      if (initialDraft) {
        setDraft(initialDraft);
      }
      draftHydratedRef.current = true;

      if (cached && cached.steps.length > 0) {
        stepsRef.current = cached.steps;
        latestStepRef.current = cached.latestStepIndex;
        runStateRef.current = cached.runState;
        if (cached.context) {
          contextRef.current = cached.context;
          setContext(cached.context);
        }
        const cachedModFiles = cached.modifiedFiles || [];
        modifiedFilesRef.current = cachedModFiles;
        setSteps(cached.steps);
        setLatestStepIndex(cached.latestStepIndex);
        setRunState(cached.runState);
        setModifiedFiles(cachedModFiles);
        setHasMoreBefore(cached.steps[0].step_index > 0);
        // Always jump directly to the newest conversation record upon opening
        snapToBottom();
        window.setTimeout(() => {
          if (!cancelled && openingSnapRef.current) snapToBottom();
        }, 120);
      }

      const cursor = latestStepRef.current;
      const limit = cursor < 0 ? 60 : 200;
      const prefetched = api.consumePrefetchedSteps(cid, cursor, true, limit, SLIM_STEPS_OPTS);

      if (prefetched) {
        // Consume single-flight touch-start prefetch first, then subscribe SSE from latest cursor (0 dup steps)
        await syncIncremental(false, limit, prefetched);
        if (cancelled) return;
        attachSse();
      } else if (cursor >= 0) {
        // Warm cache hit without prefetch: run delta GET (with mark_read) & SSE concurrently (1 RTT, not 2!)
        attachSse();
        await syncIncremental(false, limit, null);
        if (cancelled) return;
      } else {
        // Cold empty cache without prefetch: 1 RTT initial page (with mark_read + has_more_before), then SSE
        await syncIncremental(false, limit, null);
        if (cancelled) return;
        attachSse();
      }

      if (openingSnapRef.current) {
        snapToBottom();
        window.setTimeout(() => {
          if (!cancelled && openingSnapRef.current) snapToBottom();
        }, 160);
      }
    }

    void boot();

    // Zero-power-drain background guard: close SSE immediately on hide; instant delta-sync + reconnect on return
    function handleVisibility() {
      if (document.visibilityState === "hidden") {
        if (closeSse) {
          closeSse();
          closeSse = null;
        }
        if (scrollRef.current) {
          mirrorCache.setScrollTop(cid, scrollRef.current.scrollTop);
        }
        return;
      }
      if (document.visibilityState === "visible") {
        lastWakeAt = Date.now();
        void syncIncremental(false);
        attachSse();
      }
    }

    function handlePageShow(ev: PageTransitionEvent) {
      if (!ev.persisted || document.visibilityState !== "visible") return;
      if (Date.now() - lastWakeAt < 800 && closeSse) return;
      lastWakeAt = Date.now();
      void syncIncremental(false);
      attachSse();
    }

    document.addEventListener("visibilitychange", handleVisibility);
    window.addEventListener("pageshow", handlePageShow);

    return () => {
      cancelled = true;
      if (activeCidRef.current === cid) {
        activeCidRef.current = "";
      }
      if (postSendTimerRef.current !== null) {
        window.clearTimeout(postSendTimerRef.current);
        postSendTimerRef.current = null;
      }
      if (closeSse) closeSse();
      document.removeEventListener("visibilitychange", handleVisibility);
      window.removeEventListener("pageshow", handlePageShow);
      // Persist draft & scrollTop in lightweight localStorage (never blocks IndexedDB)
      if (draftHydratedRef.current) {
        if (draftRef.current) {
          mirrorCache.setDraft(cid, draftRef.current);
        } else {
          mirrorCache.clearDraft(cid);
        }
      }
      if (scrollRef.current) {
        mirrorCache.setScrollTop(cid, scrollRef.current.scrollTop);
      }
      // Persist latest thread snapshot using fresh refs (fixes stale closure overwrite)
      if (stepsRef.current.length > 0) {
        mirrorCache.saveThread({
          conversationId: cid,
          steps: stepsRef.current,
          latestStepIndex: latestStepRef.current,
          runState: runStateRef.current,
          context: contextRef.current,
          modifiedFiles: modifiedFilesRef.current,
          updatedAt: Date.now(),
        });
      }
    };
  }, [conversation.id]);

  // Persist draft edits solely to lightweight localStorage (zero IndexedDB full-thread rewrites!)
  useEffect(() => {
    if (!draftHydratedRef.current) return;
    const cid = conversation.id;
    const timer = window.setTimeout(() => {
      if (draft) {
        mirrorCache.setDraft(cid, draft);
      } else {
        mirrorCache.clearDraft(cid);
      }
    }, 180);
    return () => window.clearTimeout(timer);
  }, [draft, conversation.id]);

  // Auto-grow textarea cleanly up to 132px
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 132)}px`;
  }, [draft, composerFocused]);

  useEffect(() => {
    return () => {
      if (blurTimerRef.current) window.clearTimeout(blurTimerRef.current);
    };
  }, []);

  // Keep latest message visible right above the raised composer when iOS keyboard opens
  useEffect(() => {
    if (!composerFocused || !nearBottomRef.current) return;
    const t1 = window.setTimeout(() => snapToBottom(), 90);
    const t2 = window.setTimeout(() => snapToBottom(), 280);
    return () => {
      window.clearTimeout(t1);
      window.clearTimeout(t2);
    };
  }, [composerFocused, snapToBottom]);

  const turns = useMemo(() => {
    if (prevTurnsCidRef.current !== conversation.id) {
      prevTurnsCidRef.current = conversation.id;
      prevTurnsRef.current = [];
    }
    const next = buildDisplayTurns(steps, prevTurnsRef.current);
    prevTurnsRef.current = next;
    return next;
  }, [steps, conversation.id]);
  const showColdSkeleton = useDelayedVisible(
    turns.length === 0 && pendingMessages.length === 0 && syncing,
    300
  );
  const lastUserTurnId = useMemo(() => {
    for (let i = turns.length - 1; i >= 0; i -= 1) {
      if (turns[i].kind === "user") return turns[i].id;
    }
    return "";
  }, [turns]);

  // Chronological gallery of all images across user turns, AI reply galleries, and pending uploads
  const conversationImages = useMemo<LightboxImageItem[]>(() => {
    const seen = new Set<string>();
    const list: LightboxImageItem[] = [];
    const pushItem = (url: string, label?: string) => {
      if (!url || seen.has(url)) return;
      seen.add(url);
      list.push({ url, label });
    };

    for (const turn of turns) {
      if (turn.kind === "user") {
        for (const att of turn.attachments) {
          if (!att.is_image || !att.path) continue;
          const url = withAuthToken(
            `/api/media/file?path=${encodeURIComponent(att.path)}&thumb=0`
          );
          pushItem(url, att.filename);
        }
      } else if (turn.kind === "assistant" && turn.content) {
        const replyMedia = extractReplyMedia(turn.content);
        for (const m of replyMedia) {
          if (m.kind !== "image" || !m.path) continue;
          const url = api.buildFileRawUrl({
            path: m.path,
            conversation_id: conversation.id,
            project_id: conversation.project_id || undefined,
            thumb: false,
          });
          pushItem(url, m.label);
        }
      }
    }

    for (const pm of pendingMessages) {
      for (const att of pm.attachments) {
        if (!att.has_thumb || att.mime_type.startsWith("video/") || !att.stored_path) continue;
        const url = api.buildFileRawUrl({
          path: att.stored_path,
          conversation_id: conversation.id,
          project_id: conversation.project_id || undefined,
          thumb: false,
        });
        pushItem(url, att.filename);
      }
    }
    return list;
  }, [turns, pendingMessages, conversation.id, conversation.project_id]);

  conversationImagesRef.current = conversationImages;

  function handleScroll() {
    const el = scrollRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (distFromBottom > 120) {
      openingSnapRef.current = false;
    }
    nearBottomRef.current = distFromBottom < 90;
    setShowScrollBottom(distFromBottom > 220);
  }

  async function handleFileSelect(files: FileList | File[] | null) {
    if (!files || files.length === 0) return;
    setUploading(true);
    try {
      const uploaded = await api.uploadFiles(Array.from(files), {
        project_id: conversation.project_id || undefined,
        conversation_id: conversation.id,
      });
      setAttachments((prev) => [...prev, ...uploaded]);
      onToast(t("chat.uploaded_count", { count: uploaded.length }));
    } catch (err: unknown) {
      onToast(err instanceof ApiError ? err.message : t("chat.upload_failed"));
    } finally {
      setUploading(false);
      if (photoInputRef.current) photoInputRef.current.value = "";
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  function handleTextareaPaste(e: React.ClipboardEvent<HTMLTextAreaElement>) {
    const items = e.clipboardData?.items;
    if (!items) return;
    const files: File[] = [];
    for (const item of Array.from(items)) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
    if (files.length > 0) {
      e.preventDefault();
      onToast(t("chat.pasted_image"));
      handleFileSelect(files);
    }
  }

  async function dispatchOptimisticMessage(pm: OptimisticMessage) {
    sendingRef.current = true;
    setSending(true);
    try {
      await api.sendMessage(conversation.id, {
        content: pm.content,
        attachment_ids: pm.attachments.map((a) => a.id),
        model: pm.model || undefined,
        reasoning_effort: convEngine === "codex" && selectedEffort ? selectedEffort : undefined,
        approval_policy:
          convEngine === "codex" && selectedApprovalPolicy ? selectedApprovalPolicy : undefined,
        client_id: pm.clientId,
      });
      setPendingMessages((prev) =>
        prev.map((item) =>
          item.clientId === pm.clientId
            ? { ...item, status: "delivered", errorText: undefined }
            : item
        )
      );
      setRunState("RUN_STATE_RUNNING");
      runStateRef.current = "RUN_STATE_RUNNING";
      setRunResetKey((k) => k + 1);
      nearBottomRef.current = true;
      const cid = conversation.id;
      if (postSendTimerRef.current !== null) {
        window.clearTimeout(postSendTimerRef.current);
      }
      // Rely on kqueue-pushed SSE when connected; keep one safety fallback only when SSE is reconnecting
      postSendTimerRef.current = window.setTimeout(() => {
        postSendTimerRef.current = null;
        if (activeCidRef.current === cid && streamStateRef.current === "reconnecting") {
          void syncIncremental(false);
        }
      }, 1500);
    } catch (err: unknown) {
      const msg = err instanceof ApiError ? err.message : t("chat.send_failed_detail");
      setPendingMessages((prev) =>
        prev.map((item) =>
          item.clientId === pm.clientId ? { ...item, status: "failed", errorText: msg } : item
        )
      );
      onToast(msg);
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  }

  async function handleSend() {
    if (sending || sendingRef.current) return;
    const rawDraft = draft.trim();
    const compiledText = compileMessageWithComments(rawDraft, pendingComments, lang);
    if (!compiledText && attachments.length === 0) return;
    const activeModelNow = context?.model || conversation.model || "";
    const chosenModel =
      selectedModelId && selectedModelId !== activeModelNow ? selectedModelId : undefined;
    const optimistic: OptimisticMessage = {
      clientId: `opt-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      content: compiledText,
      attachments: [...attachments],
      model: chosenModel,
      status: "sending",
      baselineStepIndex: latestStepRef.current,
    };
    // Instant WeChat-grade optimistic bubble (<16ms visual response)
    setPendingMessages((prev) => [...prev, optimistic]);
    draftRef.current = "";
    setDraft("");
    mirrorCache.clearDraft(conversation.id);
    setPendingComments([]);
    setAttachments([]);
    setPlusMenuOpen(false);
    setComposerFocused(false);
    textareaRef.current?.blur();
    nearBottomRef.current = true;
    requestAnimationFrame(() => snapToBottom());
    await dispatchOptimisticMessage(optimistic);
  }

  async function handleRetryOptimistic(clientId: string) {
    if (sending || sendingRef.current) return;
    const target = pendingMessages.find((m) => m.clientId === clientId);
    if (!target) return;
    const retried: OptimisticMessage = {
      ...target,
      status: "sending",
      errorText: undefined,
      baselineStepIndex: latestStepRef.current,
    };
    setPendingMessages((prev) => prev.map((m) => (m.clientId === clientId ? retried : m)));
    await dispatchOptimisticMessage(retried);
  }

  const focusComposerAtEnd = useCallback(() => {
    window.setTimeout(() => {
      const el = textareaRef.current;
      if (el) {
        el.focus();
        const len = el.value.length;
        try {
          el.setSelectionRange(len, len);
        } catch {
          // ignore
        }
      }
    }, 45);
  }, []);

  const handleStopGeneration = useCallback(async () => {
    if (stopping) return;
    setStopping(true);
    setRunState("RUN_STATE_CANCELLING");
    try {
      await api.stopConversation(conversation.id);
      onToast(t("chat.stop_sent"));
      window.setTimeout(() => syncIncremental(false), 600);
      window.setTimeout(() => syncIncremental(false), 1800);
    } catch (err: unknown) {
      setStopping(false);
      onToast(err instanceof ApiError ? err.message : t("chat.stop_failed"));
    }
  }, [conversation.id, onToast, stopping, syncIncremental, t]);

  const handleRecallPending = useCallback(
    (clientId: string) => {
      const target = pendingMessages.find((m) => m.clientId === clientId);
      if (!target) return;
      setPendingMessages((prev) => prev.filter((m) => m.clientId !== clientId));
      if (
        target.status !== "failed" &&
        (runState === "RUN_STATE_RUNNING" ||
          runState === "RUN_STATE_CANCELLING" ||
          activeSubagents.length > 0)
      ) {
        void handleStopGeneration();
      }
      setPlusMenuOpen(false);
      setDraft(target.content || "");
      if (target.attachments.length > 0) {
        setAttachments((prev) => {
          const seen = new Set(prev.map((x) => x.stored_path || x.id));
          const merged = [...prev];
          for (const att of target.attachments) {
            const key = att.stored_path || att.id;
            if (!seen.has(key)) {
              seen.add(key);
              merged.push(att);
            }
          }
          return merged;
        });
        onToast(t("chat.reedit_loaded_att", { count: target.attachments.length }));
      } else {
        onToast(t("chat.reedit_loaded"));
      }
      focusComposerAtEnd();
    },
    [
      activeSubagents.length,
      focusComposerAtEnd,
      handleStopGeneration,
      onToast,
      pendingMessages,
      runState,
      t,
    ]
  );

  const handleReeditUserTurn = useCallback(
    async (turn: MergedTurn, stopFirst: boolean) => {
      if (stopFirst) {
        void handleStopGeneration();
      }
      setPlusMenuOpen(false);
      setDraft(turn.content || "");
      focusComposerAtEnd();

      const rawPaths = Array.from(
        new Set(turn.attachments.map((a) => a.path).filter((p): p is string => Boolean(p)))
      );
      if (rawPaths.length === 0) {
        onToast(t("chat.reedit_loaded"));
        return;
      }

      onToast(t("chat.reedit_restoring"));
      try {
        const res = await api.reattachFiles({
          paths: rawPaths,
          conversation_id: conversation.id,
          project_id: conversation.project_id || undefined,
        });
        const items = res.attachments || [];
        if (items.length > 0) {
          const deduped: UploadedAttachment[] = [];
          const seen = new Set<string>();
          for (const item of items) {
            const key = item.stored_path || item.id;
            if (!seen.has(key)) {
              seen.add(key);
              deduped.push(item);
            }
          }
          setAttachments(deduped);
          if (deduped.length >= rawPaths.length) {
            onToast(t("chat.reedit_loaded_att", { count: deduped.length }));
          } else {
            onToast(
              t("chat.reedit_partial_att", { loaded: deduped.length, total: rawPaths.length })
            );
          }
        } else {
          onToast(t("chat.reedit_loaded"));
        }
      } catch {
        onToast(t("chat.reedit_loaded"));
      }
    },
    [conversation.id, conversation.project_id, focusComposerAtEnd, handleStopGeneration, onToast, t]
  );

  async function handleSaveRename() {
    const nextTitle = renameDraft.trim();
    if (!nextTitle || nextTitle === conversation.title) {
      setRenaming(false);
      return;
    }
    await onUpdateConversation(conversation.id, { title: nextTitle });
    setRenaming(false);
  }

  async function handleCompact() {
    try {
      await api.compactConversation(conversation.id);
      setRunState("RUN_STATE_RUNNING");
      onToast(t("chat.compact_sent"));
    } catch (err: unknown) {
      onToast(err instanceof ApiError ? err.message : t("chat.compact_failed"));
    }
  }

  const handleCopyReply = useCallback(
    async (id: string, text: string) => {
      const ok = await copyTextReliable(text);
      if (ok) {
        setCopiedId(id);
        onToast(t("chat.copy_reply_ok"));
        window.setTimeout(() => {
          setCopiedId((cur) => (cur === id ? "" : cur));
        }, 1600);
      } else {
        onToast(t("chat.copy_reply_fail"));
      }
    },
    [onToast, t]
  );

  const handleQuoteReply = useCallback(
    (text: string) => {
      const excerpt = buildQuoteExcerpt(text);
      if (!excerpt) return;
      setPlusMenuOpen(false);
      setDraft((prev) => {
        const trimmed = prev.trim();
        return trimmed ? `${excerpt}\n\n${trimmed}` : `${excerpt}\n\n`;
      });
      onToast(t("chat.quote_reply_ok"));
      window.setTimeout(() => {
        const el = textareaRef.current;
        if (el) {
          el.focus();
          const len = el.value.length;
          try {
            el.setSelectionRange(len, len);
          } catch {
            // ignore
          }
        }
      }, 45);
    },
    [onToast, t]
  );

  const handleToggleTrace = useCallback((turnId: string) => {
    setExpandedTraces((prev) => ({ ...prev, [turnId]: !prev[turnId] }));
  }, []);

  const handleLoadThinking = useCallback(
    async (turn: MergedTurn) => {
      const pendingAll = turn.thinkingStepIndices || EMPTY_NUMS;
      if (pendingAll.length === 0) return;
      const cid = conversation.id;
      const turnId = turn.id;
      const toFetch = pendingAll.filter(
        (idx) =>
          !hydratedThinkingRef.current.has(idx) && !loadingThinkingStepsRef.current.has(idx)
      );
      if (toFetch.length === 0) {
        const allHydrated = pendingAll.every((idx) => hydratedThinkingRef.current.has(idx));
        if (allHydrated) {
          setThinkingErrorTurns((prev) => {
            if (!prev[turnId]) return prev;
            const next = { ...prev };
            delete next[turnId];
            return next;
          });
        }
        return;
      }

      for (const idx of toFetch) {
        loadingThinkingStepsRef.current.add(idx);
      }
      setLoadingThinkingTurns((prev) => (prev[turnId] ? prev : { ...prev, [turnId]: true }));
      setThinkingErrorTurns((prev) => {
        if (!prev[turnId]) return prev;
        const next = { ...prev };
        delete next[turnId];
        return next;
      });

      // Cap concurrent /thinking fetches to 4 so long merged turns don't burst mobile HTTP/2 sockets
      const results: PromiseSettledResult<{ step_index: number; thinking: string }>[] = new Array(
        toFetch.length
      );
      let fetchCursor = 0;
      const runWorker = async () => {
        while (fetchCursor < toFetch.length) {
          if (activeCidRef.current !== cid) return;
          const slot = fetchCursor;
          fetchCursor += 1;
          try {
            const val = await api.getStepThinking(cid, toFetch[slot]);
            results[slot] = { status: "fulfilled", value: val };
          } catch (reason) {
            results[slot] = { status: "rejected", reason };
          }
        }
      };
      const workerCount = Math.min(4, toFetch.length);
      await Promise.all(Array.from({ length: workerCount }, () => runWorker()));

      if (activeCidRef.current !== cid) {
        return;
      }
      for (const idx of toFetch) {
        loadingThinkingStepsRef.current.delete(idx);
      }

      const fetched = new Map<number, string>();
      let hadFailure = false;
      let had401 = false;
      for (const res of results) {
        if (!res) continue;
        if (res.status === "fulfilled") {
          const text = res.value.thinking || "";
          fetched.set(res.value.step_index, text);
          hydratedThinkingRef.current.set(res.value.step_index, text);
        } else {
          hadFailure = true;
          if (res.reason instanceof ApiError && res.reason.status === 401) {
            had401 = true;
          }
        }
      }

      if (fetched.size > 0) {
        let updated = false;
        const nextSteps = stepsRef.current.map((s) => {
          const text = fetched.get(s.step_index);
          if (text === undefined) return s;
          updated = true;
          return {
            ...s,
            thinking: text,
            has_thinking: Boolean(text.trim()),
          };
        });
        if (updated) {
          stepsRef.current = nextSteps;
          setSteps(nextSteps);
          mirrorCache.saveThread({
            conversationId: cid,
            steps: nextSteps,
            latestStepIndex: latestStepRef.current,
            runState: runStateRef.current,
            context: contextRef.current,
            modifiedFiles: modifiedFilesRef.current,
            updatedAt: Date.now(),
          });
        }
      }

      const stillLoadingThisTurn = pendingAll.some((idx) =>
        loadingThinkingStepsRef.current.has(idx)
      );
      if (!stillLoadingThisTurn) {
        setLoadingThinkingTurns((prev) => {
          if (!prev[turnId]) return prev;
          const next = { ...prev };
          delete next[turnId];
          return next;
        });
      }

      if (had401) {
        onAuthExpired();
      } else if (hadFailure) {
        setThinkingErrorTurns((prev) => ({ ...prev, [turnId]: true }));
        onToast(
          lang === "zh"
            ? "思考过程加载失败，可点击重试"
            : "Failed to load reasoning — tap Retry"
        );
      }
    },
    [conversation.id, lang, onAuthExpired, onToast]
  );

  const handleOpenLightboxUrl = useCallback(
    (url: string) => {
      openLightboxForUrl(url);
    },
    [openLightboxForUrl]
  );

  const handleMediaThumbLoad = useCallback(() => {
    if (openingSnapRef.current || nearBottomRef.current) {
      snapToBottom();
    }
  }, [snapToBottom]);

  const registerTurnNode = useCallback((id: string, node: HTMLDivElement | null) => {
    if (node) {
      turnNodesRef.current.set(id, node);
    } else {
      turnNodesRef.current.delete(id);
    }
  }, []);

  function insertQuickPhrase(phrase: string) {
    const clean = phrase.trim();
    if (!clean) return;
    setPlusMenuOpen(false);
    setDraft((prev) => {
      if (!prev.trim()) return clean;
      return prev.endsWith("\n") ? `${prev}${clean}` : `${prev}\n${clean}`;
    });
    window.setTimeout(() => {
      const el = textareaRef.current;
      if (el) {
        el.focus();
        const len = el.value.length;
        try {
          el.setSelectionRange(len, len);
        } catch {
          // ignore
        }
      }
    }, 45);
  }

  function handleAddQuickPhrase() {
    const clean = newPhraseDraft.trim();
    if (!clean) return;
    if (quickPhrases.length >= MAX_QUICK_PHRASES && !quickPhrases.includes(clean)) {
      onToast(t("chat.quick_phrases_limit", { max: MAX_QUICK_PHRASES }));
      return;
    }
    const next = saveQuickPhrases([...quickPhrases, clean]);
    setQuickPhrases(next);
    setNewPhraseDraft("");
  }

  function handleRemoveQuickPhrase(phrase: string) {
    const next = saveQuickPhrases(quickPhrases.filter((p) => p !== phrase));
    setQuickPhrases(next);
  }

  function handleResetQuickPhrases() {
    setQuickPhrases(resetQuickPhrases(lang));
  }

  const handleCopyLocalDoc = useCallback(
    async (docPath: string, label: string): Promise<boolean> => {
      try {
        const ok = await copyAsyncTextReliable(async () => {
          const res = await api.getDocumentContent({
            path: docPath,
            conversation_id: conversation.id,
            project_id: conversation.project_id || undefined,
          });
          return res.content;
        });
        if (ok) {
          onToast(t("chat.copy_doc_ok", { label }));
          return true;
        }
        onToast(t("chat.copy_doc_fail"));
        return false;
      } catch (err: unknown) {
        onToast(err instanceof ApiError ? err.message : t("chat.read_doc_fail"));
        return false;
      }
    },
    [conversation.id, conversation.project_id, onToast, t]
  );

  // Detect trailing `/query` or `$query` token for inline desktop skill autocomplete
  const slashQuery = useMemo(() => {
    const m = draft.match(/(?:^|\s)[/$]([a-zA-Z0-9_-]*)$/);
    return m ? m[1].toLowerCase() : null;
  }, [draft]);

  // Lazy-load desktop skills only when the user actually opens the picker or types `/`
  useEffect(() => {
    if ((skillPickerOpen || slashQuery !== null) && !skillsLoadedRef.current) {
      void loadSkills(false);
    }
  }, [skillPickerOpen, slashQuery, loadSkills]);

  const slashSuggestions = useMemo(() => {
    if (slashQuery === null || skills.length === 0) return [];
    const matched = skills.filter(
      (s) =>
        !slashQuery ||
        s.name.toLowerCase().includes(slashQuery) ||
        s.description.toLowerCase().includes(slashQuery)
    );
    return matched.slice(0, 60);
  }, [slashQuery, skills]);

  function insertSkillCommand(skill: SkillItem) {
    const cmd = `${skill.slash_command} `;
    setDraft((prev) => {
      if (/(?:^|\s)[/$][a-zA-Z0-9_-]*$/.test(prev)) {
        return prev.replace(/(^|\s)[/$][a-zA-Z0-9_-]*$/, `$1${cmd}`);
      }
      if (!prev.trim()) return cmd;
      return prev.endsWith(" ") || prev.endsWith("\n") ? `${prev}${cmd}` : `${prev} ${cmd}`;
    });
    window.setTimeout(() => textareaRef.current?.focus(), 40);
  }

  // Native 120fps iOS right-swipe back:
  // - Pre-promoted GPU layer (no first-frame raster hitch)
  // - Non-passive native touchmove listener stops iOS vertical scroll contention once locked
  // - Wide 0–72px start zone avoids iOS Safari's 0–15px system gesture delay
  const overlayBlockingRef = useRef(false);
  overlayBlockingRef.current =
    contextOpen ||
    filesOpen ||
    skillPickerOpen ||
    modelPickerOpen ||
    Boolean(docPreview) ||
    Boolean(mediaPreview) ||
    Boolean(commentDraftTarget) ||
    Boolean(lightboxState);
  const onBackRef = useRef(onBack);
  onBackRef.current = onBack;

  // Register Android/browser Back-button dismiss handlers for every sheet/lightbox layer
  useBackHandler(contextOpen, () => setContextOpen(false));
  useBackHandler(filesOpen, () => setFilesOpen(false));
  useBackHandler(skillPickerOpen, () => setSkillPickerOpen(false));
  useBackHandler(modelPickerOpen, () => setModelPickerOpen(false));
  useBackHandler(Boolean(docPreview), () => setDocPreview(null));
  useBackHandler(Boolean(mediaPreview), () => setMediaPreview(null));
  useBackHandler(Boolean(commentDraftTarget), () => setCommentDraftTarget(null));
  useBackHandler(Boolean(lightboxState), () => setLightboxState(null));

  useEffect(() => {
    const el = chatRootRef.current;
    if (!el) return;

    let animRafId = 0;

    const cancelGlide = () => {
      if (animRafId) {
        window.cancelAnimationFrame(animRafId);
        animRafId = 0;
      }
    };

    const onTouchStart = (e: TouchEvent) => {
      if (swipeTrackRef.current.closing || e.touches.length !== 1 || overlayBlockingRef.current) {
        swipeTrackRef.current.active = false;
        return;
      }
      const target = e.target as HTMLElement | null;
      if (target && target.closest("pre, table, input, textarea")) {
        swipeTrackRef.current.active = false;
        return;
      }
      const t = e.touches[0];
      // On Android full-screen gesture nav, leave 0–23px clear for native system edge-back
      // (handled via backStack popstate) while keeping 24–96px for rAF inertia swipe-back.
      // On iOS, preserve the exact 0–72px zone untouched.
      const android = isAndroidDevice();
      const inSwipeZone = android ? t.clientX >= 24 && t.clientX <= 96 : t.clientX <= 72;
      if (inSwipeZone) {
        cancelGlide();
        const now = performance.now();
        swipeTrackRef.current = {
          active: true,
          locked: false,
          startX: t.clientX,
          startY: t.clientY,
          startTs: now,
          lastX: t.clientX,
          lastTs: now,
          currentX: 0,
          velocity: 0,
          closing: false,
        };
      } else {
        swipeTrackRef.current.active = false;
      }
    };

    const onTouchMove = (e: TouchEvent) => {
      const st = swipeTrackRef.current;
      if (!st.active || st.closing || e.touches.length !== 1) return;
      const t = e.touches[0];
      const dx = t.clientX - st.startX;
      const dy = t.clientY - st.startY;

      if (!st.locked) {
        if (Math.abs(dy) > 12 && Math.abs(dy) > dx) {
          st.active = false;
          return;
        }
        if (dx > 6 && dx > Math.abs(dy) * 1.2) {
          st.locked = true;
          el.style.transition = "none";
          el.style.boxShadow = "-10px 0 26px rgba(15, 23, 42, 0.14)";
        } else {
          return;
        }
      }

      // Stop iOS Safari vertical scroll / rubber-band contention once horizontal swipe locks
      if (e.cancelable) e.preventDefault();

      const now = performance.now();
      const dt = Math.max(1, now - st.lastTs);
      const instVel = (t.clientX - st.lastX) / dt;
      st.velocity = st.velocity * 0.3 + instVel * 0.7;
      st.lastX = t.clientX;
      st.lastTs = now;

      const width = Math.max(1, window.innerWidth);
      const x = Math.max(0, Math.min(dx, width));
      st.currentX = x;
      // Direct synchronous transform on touchmove (iOS already aligns touchmove to vsync -> 0-frame lag)
      el.style.transform = `translate3d(${x}px, 0, 0)`;
    };

    const onTouchEnd = () => {
      const st = swipeTrackRef.current;
      if (!st.active || st.closing) return;
      if (!st.locked) {
        st.active = false;
        return;
      }
      const width = Math.max(1, window.innerWidth);
      const startX = st.currentX;
      const totalDt = Math.max(1, performance.now() - st.startTs);
      const effectiveVel = Math.max(st.velocity, startX / totalDt);
      st.active = false;
      st.locked = false;

      if (startX >= 70 || (startX >= 28 && effectiveVel >= 0.32)) {
        // Pure rAF velocity-matched inertia glide (ZERO CSS transition switch -> zero release stutter!)
        st.closing = true;
        let curX = startX;
        let vel = Math.max(effectiveVel, width / 185); // smooth minimum exit speed (~2.1 px/ms)
        let prevTs = performance.now();

        const stepExit = (now: number) => {
          const dt = Math.min(32, Math.max(1, now - prevTs));
          prevTs = now;
          // Gentle boost so exit feels brisk & crisp like native iOS pop
          vel = Math.max(vel, (width - curX) / 95 + 1.15);
          curX += vel * dt;
          if (curX >= width) {
            el.style.transform = `translate3d(${width}px, 0, 0)`;
            el.style.visibility = "hidden";
            animRafId = window.requestAnimationFrame(() => {
              animRafId = 0;
              onBackRef.current();
            });
            return;
          }
          el.style.transform = `translate3d(${curX.toFixed(1)}px, 0, 0)`;
          animRafId = window.requestAnimationFrame(stepExit);
        };
        animRafId = window.requestAnimationFrame(stepExit);
      } else {
        // Pure rAF spring-like settle back to 0px (no CSS transition hiccup either)
        let curX = startX;
        let prevTs = performance.now();

        const stepCancel = (now: number) => {
          const dt = Math.min(32, Math.max(1, now - prevTs));
          prevTs = now;
          curX *= Math.pow(0.0012, dt / 160);
          if (curX < 0.6) {
            el.style.transform = "translate3d(0px, 0, 0)";
            el.style.boxShadow = "";
            animRafId = 0;
            return;
          }
          el.style.transform = `translate3d(${curX.toFixed(1)}px, 0, 0)`;
          animRafId = window.requestAnimationFrame(stepCancel);
        };
        animRafId = window.requestAnimationFrame(stepCancel);
      }
    };

    el.addEventListener("touchstart", onTouchStart, { passive: true });
    el.addEventListener("touchmove", onTouchMove, { passive: false });
    el.addEventListener("touchend", onTouchEnd, { passive: true });
    el.addEventListener("touchcancel", onTouchEnd, { passive: true });
    return () => {
      cancelGlide();
      el.removeEventListener("touchstart", onTouchStart);
      el.removeEventListener("touchmove", onTouchMove);
      el.removeEventListener("touchend", onTouchEnd);
      el.removeEventListener("touchcancel", onTouchEnd);
    };
  }, []);

  const usedPct = Math.round(
    Number(context?.context_used_percent ?? conversation.context_used_percent ?? 0)
  );
  const clampedPct = Math.max(0, Math.min(100, usedPct));
  const ringCircumference = 2 * Math.PI * 5.5;
  const ringDashOffset = ringCircumference * (1 - clampedPct / 100);
  const isCancelling = runState === "RUN_STATE_CANCELLING";
  const isRunning = runState === "RUN_STATE_RUNNING" || isCancelling;
  const isBusyTurn = isRunning || activeSubagents.length > 0;
  const hasComposerContent =
    Boolean(draft.trim()) || attachments.length > 0 || pendingComments.length > 0;
  const showStopCta = isBusyTurn && !hasComposerContent;
  const isReconnecting = connectionState === "reconnecting" || streamState === "reconnecting";

  // In-chat search match indexing (pure in-memory across loaded turns)
  const normalizedChatSearch = chatSearchQuery.trim().toLowerCase();
  const matchedTurnIds = useMemo(() => {
    if (!normalizedChatSearch) return [] as string[];
    const ids: string[] = [];
    for (const turn of turns) {
      const hay = [
        turn.content,
        ...turn.progressNotes,
        ...turn.toolCalls.map((tc) => tc.summary),
        ...turn.attachments.map((a) => a.filename),
      ]
        .join("\n")
        .toLowerCase();
      if (hay.includes(normalizedChatSearch)) {
        ids.push(turn.id);
      }
    }
    return ids;
  }, [turns, normalizedChatSearch]);

  const matchedTurnIdSet = useMemo(() => new Set(matchedTurnIds), [matchedTurnIds]);
  const safeMatchIdx =
    matchedTurnIds.length > 0
      ? ((chatSearchIdx % matchedTurnIds.length) + matchedTurnIds.length) % matchedTurnIds.length
      : 0;
  const activeSearchTurnId = matchedTurnIds.length > 0 ? matchedTurnIds[safeMatchIdx] : "";

  const jumpToSearchMatch = useCallback(
    (nextIndex: number) => {
      if (matchedTurnIds.length === 0) return;
      const wrapped =
        ((nextIndex % matchedTurnIds.length) + matchedTurnIds.length) % matchedTurnIds.length;
      setChatSearchIdx(wrapped);
      openingSnapRef.current = false;
      nearBottomRef.current = false;
      const targetId = matchedTurnIds[wrapped];
      const targetTurn = turns.find((item) => item.id === targetId);
      if (
        targetTurn &&
        normalizedChatSearch &&
        !targetTurn.content.toLowerCase().includes(normalizedChatSearch) &&
        (targetTurn.progressNotes.length > 0 || targetTurn.toolCalls.length > 0)
      ) {
        setExpandedTraces((prev) => (prev[targetId] ? prev : { ...prev, [targetId]: true }));
      }
      requestAnimationFrame(() => {
        const node = turnNodesRef.current.get(targetId);
        node?.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    },
    [matchedTurnIds, turns, normalizedChatSearch]
  );

  useEffect(() => {
    if (!normalizedChatSearch) {
      lastAutoJumpedQueryRef.current = "";
      return;
    }
    if (matchedTurnIds.length === 0 || lastAutoJumpedQueryRef.current === normalizedChatSearch) {
      return;
    }
    lastAutoJumpedQueryRef.current = normalizedChatSearch;
    setChatSearchIdx(matchedTurnIds.length - 1);
    openingSnapRef.current = false;
    nearBottomRef.current = false;
    const targetId = matchedTurnIds[matchedTurnIds.length - 1];
    const targetTurn = turns.find((item) => item.id === targetId);
    if (
      targetTurn &&
      !targetTurn.content.toLowerCase().includes(normalizedChatSearch) &&
      (targetTurn.progressNotes.length > 0 || targetTurn.toolCalls.length > 0)
    ) {
      setExpandedTraces((prev) => (prev[targetId] ? prev : { ...prev, [targetId]: true }));
    }
    requestAnimationFrame(() => {
      const node = turnNodesRef.current.get(targetId);
      node?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  }, [normalizedChatSearch, matchedTurnIds, turns]);
  const activeModelId = context?.model || conversation.model || "";
  const effectiveModelId = selectedModelId || activeModelId;
  const matchedModelLabel = models.find((m) => m.id === effectiveModelId)?.label;
  const displayModelLabel = effectiveModelId
    ? matchedModelLabel || prettifyModel(effectiveModelId)
    : t("chat.model_default");
  const isModelPendingSwitch = Boolean(selectedModelId && selectedModelId !== activeModelId);

  return (
    <div
      ref={chatRootRef}
      style={{
        transform: "translate3d(0px, 0, 0)",
        contain: "layout style paint",
      }}
      className="h-full flex flex-col lg-canvas relative will-change-transform"
    >
      {/* Translucent Floating Liquid Glass Top Header */}
      <header className="shrink-0 bg-gradient-to-b from-[#F2F5FA]/94 via-[#F2F5FA]/78 to-transparent backdrop-blur-md safe-top px-3 pb-2.5 z-30">
        <div className="flex items-center justify-between gap-1.5">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-0.5 h-11 pl-1.5 pr-2.5 rounded-full lg-pill text-[13.5px] font-medium text-[#1D1D1F] active:scale-[0.95] transition-transform shrink-0 cursor-pointer touch-manipulation"
          >
            <ChevronLeft className="w-4 h-4 text-[#0071E3]" />
            {t("chat.back")}
          </button>

          <div className="min-w-0 flex-1 px-0.5">
            <div className="flex items-center gap-1 text-[11.5px] font-medium text-[#636366] min-w-0">
              {convEngine === "codex" && (
                <span className="shrink-0 text-[10px] font-semibold px-1.5 py-[1px] rounded-full bg-[#1D1D1F] text-white leading-tight">
                  Codex
                </span>
              )}
              <span className="truncate">
                {localizeProjectName(conversation.project_name, conversation.project_id, lang)}
              </span>
              {activeSubagents.length > 0 && (
                <span className="shrink-0 text-[#0071E3] font-semibold whitespace-nowrap tabular-nums">
                  ·{" "}
                  {activeSubagents.length === 1
                    ? t("chat.subagents_running", { count: activeSubagents.length })
                    : t("chat.subagents_running_many", { count: activeSubagents.length })}
                </span>
              )}
            </div>
            <div className="text-[14.5px] font-semibold tracking-tight text-[#1D1D1F] truncate leading-tight">
              {conversation.title}
            </div>
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            {notificationBell}
            <button
              type="button"
              onClick={() => setMenuOpen((v) => !v)}
              className={`inline-flex items-center gap-1 h-11 px-2.5 rounded-full lg-pill text-[12px] font-medium whitespace-nowrap active:scale-[0.96] transition-transform cursor-pointer touch-manipulation ${
                isReconnecting ? "text-[#A85800]" : "text-[#167936]"
              }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                  isReconnecting ? "bg-[#D9822B] animate-pulse" : "bg-[#1F9D45]"
                }`}
              />
              {isReconnecting ? t("conn.reconnecting") : conn.shortLabel}
            </button>
            <button
              type="button"
              onClick={async () => {
                if ("serviceWorker" in navigator) {
                  navigator.serviceWorker
                    .getRegistration()
                    .then((r) => r?.update())
                    .catch(() => {});
                }
                await syncIncremental(false);
                onToast(t("chat.synced_toast"));
              }}
              aria-label={t("chat.refresh_aria")}
              className="w-11 h-11 rounded-full lg-pill flex items-center justify-center text-[#515154] active:scale-[0.94] transition-transform cursor-pointer touch-manipulation"
            >
              <RefreshCw className={`w-4 h-4 ${syncing ? "animate-spin text-[#0071E3]" : ""}`} />
            </button>
          </div>
        </div>

        {/* Collapsible quick action strip right inside ChatView */}
        <div className="collapse-grid" data-open={menuOpen ? "true" : "false"}>
          <div>
            <div className="mt-2.5 p-3 rounded-[22px] lg-dock space-y-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12px] text-[#515154] truncate">
                  {isReconnecting ? t("chat.reconnecting_desc") : t("chat.connected_desc")}
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onHardReload();
                  }}
                  className="shrink-0 inline-flex items-center gap-1.5 h-9 px-3.5 rounded-full bg-[#0071E3] text-white text-[12px] font-semibold shadow-[0_4px_12px_rgba(0,113,227,0.26)] active:scale-[0.97] cursor-pointer touch-manipulation"
                >
                  <RotateCw className="w-3.5 h-3.5" />
                  {t("chat.update_reload_app")}
                </button>
              </div>

              {/* 1-tap Pin / Star / Rename right inside the chat */}
              <div className="pt-2.5 border-t border-[#0F172A]/8 flex items-center gap-1.5 flex-wrap">
                <button
                  type="button"
                  onClick={() =>
                    onUpdateConversation(conversation.id, { pinned: !conversation.pinned })
                  }
                  className={`inline-flex items-center gap-1 h-9 px-3 rounded-full text-[12px] font-medium cursor-pointer touch-manipulation ${
                    conversation.pinned
                      ? "bg-[#E8F2FD] text-[#0058B3]"
                      : "bg-[#F2F5FA] text-[#515154]"
                  }`}
                >
                  <Pin className="w-3.5 h-3.5" />
                  {conversation.pinned ? t("chat.pinned") : t("chat.pin")}
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onUpdateConversation(conversation.id, { starred: !conversation.starred })
                  }
                  className={`inline-flex items-center gap-1 h-9 px-3 rounded-full text-[12px] font-medium cursor-pointer touch-manipulation ${
                    conversation.starred
                      ? "bg-[#FFF5DC] text-[#9A5B00]"
                      : "bg-[#F2F5FA] text-[#515154]"
                  }`}
                >
                  <Star className="w-3.5 h-3.5" />
                  {conversation.starred ? t("chat.starred") : t("chat.star")}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setRenameDraft(conversation.title);
                    setRenaming((v) => !v);
                  }}
                  className="inline-flex items-center gap-1 h-9 px-3 rounded-full bg-[#F2F5FA] text-[12px] font-medium text-[#515154] cursor-pointer touch-manipulation"
                >
                  <Pencil className="w-3.5 h-3.5" />
                  {t("chat.rename")}
                </button>
              </div>

              {renaming && (
                <div className="flex items-center gap-1.5 pt-1">
                  <input
                    type="text"
                    value={renameDraft}
                    onChange={(e) => setRenameDraft(e.target.value)}
                    placeholder={t("action.rename_placeholder")}
                    className="flex-1 min-w-0 h-11 px-3.5 rounded-2xl bg-[#F2F5FA] border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] focus:outline-none focus:border-[#0071E3]"
                  />
                  <button
                    type="button"
                    onClick={handleSaveRename}
                    className="shrink-0 h-11 px-4 rounded-full bg-[#0071E3] text-white text-[13px] font-semibold shadow-[0_4px_12px_rgba(0,113,227,0.26)] cursor-pointer touch-manipulation"
                  >
                    {t("chat.save")}
                  </button>
                </div>
              )}

              {/* Lightweight In-Chat Search Strip (pure in-memory, zero extra header buttons) */}
              <div className="pt-2.5 border-t border-[#0F172A]/8 flex items-center gap-1.5">
                <div className="relative flex-1 min-w-0">
                  <Search className="w-3.5 h-3.5 text-[#636366] pointer-events-none absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="search"
                    value={chatSearchQuery}
                    onChange={(e) => setChatSearchQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && matchedTurnIds.length > 0) {
                        e.preventDefault();
                        jumpToSearchMatch(safeMatchIdx + (e.shiftKey ? -1 : 1));
                      }
                    }}
                    placeholder={t("chat.search_placeholder")}
                    className="w-full h-10 pl-8 pr-8 rounded-full bg-[#F2F5FA] border border-[#0F172A]/8 text-[16px] text-[#1D1D1F] placeholder:text-[#636366] focus:outline-none focus:border-[#0071E3]"
                  />
                  {chatSearchQuery && (
                    <button
                      type="button"
                      onClick={() => {
                        setChatSearchQuery("");
                        setChatSearchIdx(0);
                      }}
                      aria-label={t("chat.search_clear_aria")}
                      className="w-7 h-7 rounded-full flex items-center justify-center text-[#636366] hover:bg-white/80 absolute right-1.5 top-1/2 -translate-y-1/2 cursor-pointer touch-manipulation"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
                {normalizedChatSearch && (
                  <div className="inline-flex items-center gap-1 shrink-0">
                    <span className="text-[11.5px] font-semibold tabular-nums text-[#515154] px-1">
                      {matchedTurnIds.length > 0
                        ? `${safeMatchIdx + 1}/${matchedTurnIds.length}`
                        : t("chat.search_no_match")}
                    </span>
                    <button
                      type="button"
                      disabled={matchedTurnIds.length <= 1}
                      onClick={() => jumpToSearchMatch(safeMatchIdx - 1)}
                      aria-label={t("chat.search_prev_aria")}
                      className="w-8 h-8 rounded-full bg-[#F2F5FA] text-[#1D1D1F] disabled:opacity-40 flex items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation"
                    >
                      <ChevronUp className="w-4 h-4" />
                    </button>
                    <button
                      type="button"
                      disabled={matchedTurnIds.length <= 1}
                      onClick={() => jumpToSearchMatch(safeMatchIdx + 1)}
                      aria-label={t("chat.search_next_aria")}
                      className="w-8 h-8 rounded-full bg-[#F2F5FA] text-[#1D1D1F] disabled:opacity-40 flex items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation"
                    >
                      <ChevronDown className="w-4 h-4" />
                    </button>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>

        {/* Compact Floating Search Match Navigator when menu strip is collapsed */}
        {normalizedChatSearch && !menuOpen && (
          <div className="mt-2 flex items-center justify-between gap-2 px-3 py-1.5 rounded-full lg-pill">
            <button
              type="button"
              onClick={() => setMenuOpen(true)}
              className="inline-flex items-center gap-1.5 min-w-0 text-[12px] font-medium text-[#1D1D1F] truncate cursor-pointer touch-manipulation"
            >
              <Search className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
              <span className="truncate">{chatSearchQuery.trim()}</span>
            </button>
            <div className="inline-flex items-center gap-1 shrink-0">
              <span className="text-[11.5px] font-semibold tabular-nums text-[#515154] px-1">
                {matchedTurnIds.length > 0
                  ? `${safeMatchIdx + 1}/${matchedTurnIds.length}`
                  : t("chat.search_no_match")}
              </span>
              <button
                type="button"
                disabled={matchedTurnIds.length <= 1}
                onClick={() => jumpToSearchMatch(safeMatchIdx - 1)}
                aria-label={t("chat.search_prev_aria")}
                className="w-7 h-7 rounded-full bg-[#F2F5FA] text-[#1D1D1F] disabled:opacity-40 flex items-center justify-center cursor-pointer touch-manipulation"
              >
                <ChevronUp className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                disabled={matchedTurnIds.length <= 1}
                onClick={() => jumpToSearchMatch(safeMatchIdx + 1)}
                aria-label={t("chat.search_next_aria")}
                className="w-7 h-7 rounded-full bg-[#F2F5FA] text-[#1D1D1F] disabled:opacity-40 flex items-center justify-center cursor-pointer touch-manipulation"
              >
                <ChevronDown className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                onClick={() => {
                  setChatSearchQuery("");
                  setChatSearchIdx(0);
                }}
                aria-label={t("chat.search_clear_aria")}
                className="w-7 h-7 rounded-full bg-[#F2F5FA] text-[#515154] flex items-center justify-center cursor-pointer touch-manipulation"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}

        {updateAvailable && (
          <button
            type="button"
            onClick={() => onHardReload()}
            className="mt-2 w-full h-10 px-3.5 rounded-full bg-[#0071E3] text-white text-[12.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.26)] flex items-center justify-center gap-1.5 active:scale-[0.98] cursor-pointer touch-manipulation"
          >
            <RotateCw className="w-3.5 h-3.5" />
            {t("chat.update_banner")}
          </button>
        )}
      </header>

      {/* Main Message Stream */}
      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="flex-1 min-w-0 w-full overflow-y-auto overflow-x-hidden touch-pan-y px-3.5 pt-2.5 pb-5 space-y-3.5"
      >
        {turns.length > 0 && steps.length > 0 && hasMoreBefore && (
          <div className="flex justify-center pt-0.5">
            <button
              type="button"
              disabled={loadingOlder}
              onClick={() => void handleLoadOlderHistory()}
              className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-full lg-pill text-[12px] font-medium text-[#0058B3] active:scale-[0.96] disabled:opacity-55 cursor-pointer touch-manipulation"
            >
              {loadingOlder ? (
                <>
                  <RefreshCw className="w-3 h-3 animate-spin" />
                  {t("chat.loading_older")}
                </>
              ) : (
                <>
                  {t("chat.load_older")}
                  {steps[0].step_index > 0
                    ? t("chat.load_older_count", { count: steps[0].step_index })
                    : ""}
                </>
              )}
            </button>
          </div>
        )}
        {turns.length === 0 ? (
          pendingMessages.length > 0 ? null : syncing ? (
            showColdSkeleton ? (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ duration: 0.18 }}
                className="space-y-3.5 pt-2"
                aria-label={t("chat.loading_content_aria")}
              >
                <div className="flex justify-end">
                  <div className="w-3/5 max-w-[240px] rounded-[22px] rounded-tr-[6px] bg-[#E8F2FD]/70 p-3.5 space-y-2">
                    <div className="h-3.5 w-full rounded-full agy-skeleton" />
                    <div className="h-3.5 w-2/3 rounded-full agy-skeleton" />
                  </div>
                </div>
                <div className="lg-card rounded-[24px] p-4 space-y-2.5">
                  <div className="h-5 w-28 rounded-full agy-skeleton" />
                  <div className="h-3.5 w-full rounded-full agy-skeleton" />
                  <div className="h-3.5 w-11/12 rounded-full agy-skeleton" />
                  <div className="h-3.5 w-3/4 rounded-full agy-skeleton" />
                </div>
                <div className="flex justify-end">
                  <div className="w-2/5 max-w-[180px] rounded-[22px] rounded-tr-[6px] bg-[#E8F2FD]/70 p-3.5">
                    <div className="h-3.5 w-4/5 rounded-full agy-skeleton" />
                  </div>
                </div>
              </motion.div>
            ) : null
          ) : (
            <div className="mt-16 text-center px-6">
              <div className="w-12 h-12 mx-auto rounded-[16px] lg-pill flex items-center justify-center text-[#0071E3] mb-3">
                <Sparkles className="w-5 h-5" />
              </div>
              <p className="text-[13.5px] text-[#636366]">
                {t("chat.empty")}
              </p>
              <button
                type="button"
                onClick={focusComposerAtEnd}
                className="mt-4 h-9 px-4 rounded-full bg-[#0071E3] text-white text-[13px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.22)] inline-flex items-center gap-1.5 active:scale-[0.97] transition-[transform,opacity,background-color] duration-150 cursor-pointer touch-manipulation"
              >
                <Plus className="w-3.5 h-3.5" />
                {t("chat.empty_cta")}
              </button>
            </div>
          )
        ) : (
          turns.map((turn, idx) => {
            const searchState =
              activeSearchTurnId === turn.id
                ? "active"
                : matchedTurnIdSet.has(turn.id)
                ? "match"
                : "none";
            return (
              <ChatTurnItem
                key={turn.id}
                turn={turn}
                conversationId={conversation.id}
                projectId={conversation.project_id || undefined}
                traceOpen={Boolean(expandedTraces[turn.id])}
                thinkingLoading={Boolean(loadingThinkingTurns[turn.id])}
                thinkingError={Boolean(thinkingErrorTurns[turn.id])}
                isCopied={copiedId === turn.id}
                virtualized={!normalizedChatSearch && idx < turns.length - 8}
                searchState={searchState}
                canStopAndReedit={isBusyTurn && turn.id === lastUserTurnId}
                registerTurnNode={registerTurnNode}
                onToggleTrace={handleToggleTrace}
                onLoadThinking={handleLoadThinking}
                onOpenPreview={openLocalPreview}
                onOpenLightbox={handleOpenLightboxUrl}
                onCopyDoc={handleCopyLocalDoc}
                onCopyReply={handleCopyReply}
                onQuoteReply={handleQuoteReply}
                onReeditUserTurn={handleReeditUserTurn}
                onMediaLoad={handleMediaThumbLoad}
                onToast={onToast}
              />
            );
          })
        )}

        {/* Optimistic instant user bubbles (<16ms feedback before transcript sync) */}
        {pendingMessages.map((pm) => {
          const imgAtts = pm.attachments.filter((a) => a.has_thumb);
          const fileAtts = pm.attachments.filter((a) => !a.has_thumb);
          return (
            <div
              key={pm.clientId}
              className="flex flex-col items-end gap-1.5 min-w-0 max-w-full"
            >
              {imgAtts.length > 0 && (
                <div
                  className={
                    imgAtts.length === 1
                      ? "max-w-[220px]"
                      : "grid grid-cols-2 gap-1.5 max-w-[260px]"
                  }
                >
                  {imgAtts.map((img) => {
                    const attKind = classifyFileKind(img.filename || img.stored_path, img.mime_type);
                    return (
                      <button
                        key={img.id}
                        type="button"
                        onClick={() =>
                          openLocalPreview(img.stored_path, img.filename, attKind, img.mime_type)
                        }
                        className="relative block rounded-[22px] overflow-hidden border-2 border-white bg-white shadow-[0_6px_20px_rgba(15,23,42,0.10)] opacity-95 active:scale-[0.98] transition-transform cursor-pointer touch-manipulation"
                      >
                        <img
                          src={withAuthToken(img.thumb_url)}
                          alt={img.filename}
                          className={
                            imgAtts.length === 1
                              ? "block max-h-[240px] w-auto object-cover"
                              : "block w-full aspect-square object-cover"
                          }
                        />
                        {img.mime_type.startsWith("video/") && (
                          <span className="absolute bottom-2 left-2 inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-black/62 backdrop-blur-md text-white text-[11px] font-medium">
                            <Film className="w-3 h-3" />
                            {t("chat.video_badge")}
                          </span>
                        )}
                      </button>
                    );
                  })}
                </div>
              )}

              {fileAtts.length > 0 && (
                <div className="flex flex-wrap justify-end gap-1.5 max-w-[88%]">
                  {fileAtts.map((f) => {
                    const kind = classifyFileKind(f.filename || f.stored_path, f.mime_type);
                    return (
                      <button
                        key={f.id}
                        type="button"
                        onClick={() =>
                          openLocalPreview(f.stored_path, f.filename, kind, f.mime_type)
                        }
                        className="inline-flex items-center gap-1.5 min-h-[36px] text-[12.5px] font-medium px-3 py-1.5 rounded-full lg-pill text-[#1D1D1F] max-w-full truncate active:scale-[0.97] transition-transform cursor-pointer touch-manipulation"
                      >
                        <Paperclip className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
                        <span className="truncate">{f.filename}</span>
                      </button>
                    );
                  })}
                </div>
              )}

              {pm.content && (
                <div
                  className={`max-w-[86%] min-w-0 overflow-hidden rounded-[22px] rounded-tr-[6px] px-4 py-2.5 text-[15px] leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere] break-words ${
                    pm.status === "failed"
                      ? "bg-[#FDECEB]/95 border border-[#E0312B]/25 text-[#1D1D1F]"
                      : "lg-user-bubble text-[#1D1D1F]"
                  }`}
                >
                  {pm.content}
                </div>
              )}

              <div className="flex items-center gap-2 text-[11.5px] px-1">
                {pm.status === "sending" && (
                  <span className="text-[#636366]">{t("chat.sending_to_mac")}</span>
                )}
                {pm.status === "delivered" && (
                  <span className="text-[#167936] font-medium">{t("chat.delivered_to_mac")}</span>
                )}
                {pm.status === "failed" && (
                  <>
                    <span className="inline-flex items-center gap-1 text-[#C42520]">
                      <AlertCircle className="w-3.5 h-3.5" />
                      {t("chat.send_failed")}
                    </span>
                    <button
                      type="button"
                      onClick={() => handleRetryOptimistic(pm.clientId)}
                      className="font-semibold text-[#0058B3] underline cursor-pointer touch-manipulation"
                    >
                      {t("chat.retry")}
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setPendingMessages((prev) =>
                          prev.filter((item) => item.clientId !== pm.clientId)
                        )
                      }
                      className="text-[#636366] cursor-pointer touch-manipulation"
                    >
                      {t("chat.remove")}
                    </button>
                  </>
                )}
                <button
                  type="button"
                  onClick={() => handleRecallPending(pm.clientId)}
                  className="inline-flex items-center gap-1 text-[#0058B3] font-medium cursor-pointer touch-manipulation"
                >
                  <Pencil className="w-3 h-3" />
                  {t("chat.recall_reedit")}
                </button>
              </div>
            </div>
          );
        })}

        {/* Floating Liquid Glass Live Running Indicator + Nested Active Subagents Card (isolated 1s timer) */}
        {isBusyTurn && (
          <LiveProgressCard
            isRunning={isRunning}
            isCancelling={isCancelling}
            stopping={stopping}
            onStop={handleStopGeneration}
            runResetKey={runResetKey}
            liveActivity={liveActivity}
            activeSubagents={activeSubagents}
          />
        )}

        {/* Floating Modified Files Pill */}
        {modifiedFiles.length > 0 && (
          <div className="pt-1">
            <button
              type="button"
              onClick={() => setFilesOpen(true)}
              className="inline-flex items-center gap-1.5 h-10 px-4 rounded-full lg-pill text-[13px] font-medium text-[#1D1D1F] active:scale-[0.97] transition-transform cursor-pointer touch-manipulation"
            >
              <FileCode2 className="w-4 h-4 text-[#0071E3]" />
              {modifiedFiles.length === 1
                ? t("chat.modified_files_one")
                : t("chat.modified_files", { count: modifiedFiles.length })}
            </button>
          </div>
        )}
      </div>

      {/* Centered Liquid Glass Scroll-to-bottom Pill */}
      {showScrollBottom && (
        <button
          type="button"
          onClick={() => scrollToBottom(true)}
          aria-label={t("chat.scroll_bottom_aria")}
          className="fixed left-1/2 -translate-x-1/2 bottom-[136px] z-20 h-9 px-4 rounded-full lg-pill inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#1D1D1F] active:scale-[0.96] transition-transform cursor-pointer touch-manipulation"
          style={{ marginBottom: "env(safe-area-inset-bottom)" }}
        >
          <ArrowDown className="w-3.5 h-3.5 text-[#0071E3]" />
          {t("chat.latest_messages")}
        </button>
      )}

      {/* Detached Floating Apple Liquid Glass Bottom Composer Island */}
      <footer
        className={`shrink-0 px-3 pt-1.5 z-20 ${
          composerFocused ? "pb-2" : "pb-1 safe-bottom"
        }`}
      >
        <div className="lg-dock rounded-[26px] p-2.5">
          {/* Staged attachments strip */}
          {attachments.length > 0 && (
            <div className="flex gap-2 overflow-x-auto pb-2 mb-1.5 border-b border-[#0F172A]/8 no-scrollbar">
              {attachments.map((att) => (
                <div
                  key={att.id}
                  className="relative shrink-0 flex items-center gap-2 bg-[#F2F5FA] border border-[#0F172A]/6 rounded-2xl p-1.5 pr-7"
                >
                  {att.has_thumb ? (
                    <div className="relative w-10 h-10 shrink-0">
                      <img
                        src={withAuthToken(att.thumb_url)}
                        alt={att.filename}
                        className="w-10 h-10 rounded-xl object-cover"
                      />
                      {att.mime_type.startsWith("video/") && (
                        <span className="absolute inset-0 rounded-xl bg-black/28 flex items-center justify-center text-white">
                          <Film className="w-3.5 h-3.5" />
                        </span>
                      )}
                    </div>
                  ) : (
                    <div className="w-10 h-10 rounded-xl bg-white flex items-center justify-center text-[#0071E3]">
                      {att.mime_type.startsWith("video/") ? (
                        <Film className="w-4 h-4" />
                      ) : (
                        <Paperclip className="w-4 h-4" />
                      )}
                    </div>
                  )}
                  <div className="max-w-[110px]">
                    <div className="text-[11.5px] font-medium text-[#1D1D1F] truncate">
                      {att.filename}
                    </div>
                    <div className="text-[10.5px] tabular-nums text-[#636366]">
                      {formatBytes(att.size_bytes)}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      setAttachments((prev) => prev.filter((x) => x.id !== att.id))
                    }
                    aria-label={t("chat.remove_att_aria")}
                    className="absolute right-1.5 top-1.5 w-5 h-5 rounded-full bg-white shadow-xs text-[#515154] flex items-center justify-center cursor-pointer"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {/* Inline Selection Action Pill (Thumb-Zone above composer, never overlaps native Copy menu) */}
          <SelectionActionPill
            selectedText={chatSelectedText}
            onComment={() => {
              const picked = chatSelectedText;
              clearChatSelection();
              setCommentDraftTarget({ quote: picked });
            }}
            onQuote={() => {
              const picked = chatSelectedText;
              clearChatSelection();
              handleQuoteReply(picked);
            }}
            onDismiss={clearChatSelection}
          />

          {/* Queued Inline Selection Comments Tray */}
          <PendingCommentsTray
            comments={pendingComments}
            onEdit={(item) =>
              setCommentDraftTarget({
                id: item.id,
                quote: item.quote,
                initialComment: item.comment,
                sourceLabel: item.sourceLabel,
              })
            }
            onRemove={(id) =>
              setPendingComments((prev) => prev.filter((c) => c.id !== id))
            }
          />

          {/* Inline `/` Desktop Skill Autocomplete Strip (scrollable on iPhone touch) */}
          {slashQuery !== null && (slashSuggestions.length > 0 || skillsLoading) && (
            <div className="mb-2 rounded-[18px] bg-white/96 border border-[#0F172A]/8 shadow-[0_8px_24px_rgba(15,23,42,0.10)] overflow-hidden">
              <div className="flex items-center justify-between px-3 py-1.5 bg-[#F2F5FA]/80 border-b border-[#0F172A]/6 text-[11px] font-medium text-[#636366]">
                <span>
                  {skillsLoading
                    ? t("chat.skills_loading")
                    : t("chat.skills_count_hint", { count: slashSuggestions.length })}
                </span>
                <button
                  type="button"
                  onClick={() => setSkillPickerOpen(true)}
                  className="text-[#0058B3] font-semibold cursor-pointer touch-manipulation"
                >
                  {t("chat.skills_browse")}
                </button>
              </div>
              {slashSuggestions.length > 0 && (
                <div className="max-h-[210px] overflow-y-auto overscroll-contain touch-pan-y divide-y divide-[#0F172A]/6">
                  {slashSuggestions.map((sk) => (
                    <button
                      key={`${sk.scope}-${sk.name}`}
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => insertSkillCommand(sk)}
                      className="w-full text-left px-3 py-2.5 hover:bg-[#E8F2FD]/65 active:bg-[#E8F2FD] flex items-center justify-between gap-2 cursor-pointer touch-manipulation"
                    >
                      <div className="min-w-0">
                        <div className="font-mono text-[12.5px] font-semibold text-[#0058B3] truncate">
                          {sk.slash_command}
                        </div>
                        {sk.description && (
                          <div className="text-[11px] text-[#636366] truncate">
                            {sk.description}
                          </div>
                        )}
                      </div>
                      <span className="shrink-0 text-[10px] font-medium px-2 py-0.5 rounded-full bg-[#F2F5FA] text-[#515154]">
                        {localizeSkillScopeBadge(sk.scope, sk.scope_label, lang)}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Input Row: when iOS 27 keyboard opens, Send button lifts into Row 1 above the floating ^ v ✓ bar with 0px extra height */}
          <div className="flex items-end gap-2">
            <textarea
              ref={textareaRef}
              rows={1}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onPaste={handleTextareaPaste}
              onFocus={() => {
                if (blurTimerRef.current) window.clearTimeout(blurTimerRef.current);
                setPlusMenuOpen(false);
                setComposerFocused(true);
              }}
              onBlur={() => {
                if (blurTimerRef.current) window.clearTimeout(blurTimerRef.current);
                blurTimerRef.current = window.setTimeout(() => setComposerFocused(false), 180);
              }}
              placeholder={
                isBusyTurn
                  ? t("chat.composer_queued_placeholder")
                  : t("chat.composer_placeholder")
              }
              className="flex-1 min-w-0 px-2 py-1 text-[16px] leading-snug text-[#1D1D1F] placeholder:text-[#636366] bg-transparent focus:outline-none resize-none max-h-[132px]"
            />
            {composerFocused &&
              (showStopCta ? (
                <button
                  type="button"
                  disabled={stopping || isCancelling}
                  onPointerDown={(e) => e.preventDefault()}
                  onClick={() => void handleStopGeneration()}
                  aria-label={t("chat.stop_aria")}
                  className="shrink-0 w-11 h-11 rounded-full bg-[#E0312B] disabled:opacity-60 shadow-[0_6px_16px_rgba(224,49,43,0.28)] text-white flex items-center justify-center active:scale-[0.93] transition-[transform,background-color,opacity] duration-150 cursor-pointer touch-manipulation"
                >
                  <Square className="w-3.5 h-3.5 fill-current" />
                </button>
              ) : (
                <button
                  type="button"
                  disabled={sending || uploading || !hasComposerContent}
                  onPointerDown={(e) => e.preventDefault()}
                  onClick={handleSend}
                  aria-label={t("chat.send_aria")}
                  className="shrink-0 w-11 h-11 rounded-full bg-[#0071E3] disabled:bg-[#D1D5DB] disabled:shadow-none shadow-[0_6px_16px_rgba(0,113,227,0.32)] text-white flex items-center justify-center active:scale-[0.93] transition-[transform,background-color] duration-150 cursor-pointer touch-manipulation"
                >
                  <ArrowUp className="w-4 h-4" />
                </button>
              ))}
          </div>

          {/* Persistent hidden file pickers (never unmounted when + menu closes on iOS Safari) */}
          <input
            ref={photoInputRef}
            type="file"
            multiple
            accept="image/*,video/*"
            className="hidden"
            onChange={(e) => handleFileSelect(e.target.files)}
          />
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.md,.csv,.json,.yaml,.yml,.xml,.html,.py,.js,.ts,.tsx,.zip,.tar,.gz,.mp3,.wav,.m4a,.mp4,.mov,.m4v,.webm,.mkv"
            className="hidden"
            onChange={(e) => handleFileSelect(e.target.files)}
          />

          {/* Bottom Controls Row: [+] + [Model Selector] + [Context Ring %] + [Send] */}
          <div
            aria-hidden={composerFocused}
            className={`relative mt-1.5 flex items-center justify-between gap-1.5 transition-opacity duration-150 ${
              composerFocused ? "opacity-0 pointer-events-none select-none" : "opacity-100"
            }`}
          >
            {/* Compact Floating Liquid Glass `+` Action Popover (Photos / Files / Skills) */}
            <AnimatePresence>
              {plusMenuOpen && !composerFocused && (
                <motion.div
                  key="plus-menu-backdrop"
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  transition={{ duration: 0.14 }}
                  onClick={() => setPlusMenuOpen(false)}
                  className="fixed inset-0 z-30"
                />
              )}
              {plusMenuOpen && !composerFocused && (
                <motion.div
                  key="plus-menu-popover"
                  initial={{ opacity: 0, y: 10, scale: 0.94 }}
                  animate={{ opacity: 1, y: 0, scale: 1 }}
                  exit={{ opacity: 0, y: 8, scale: 0.94 }}
                  transition={{ type: "spring", stiffness: 420, damping: 30 }}
                  className="absolute left-0 bottom-[52px] z-40 w-[264px] max-w-[calc(100vw-36px)] max-h-[calc(var(--vvh,100dvh)-140px)] overflow-y-auto overscroll-contain rounded-[22px] lg-sheet p-1.5 space-y-0.5 origin-bottom-left"
                >
                  {!editingPhrases && (
                    <>
                      <button
                        type="button"
                        disabled={uploading}
                        onClick={() => {
                          setPlusMenuOpen(false);
                          photoInputRef.current?.click();
                        }}
                        className="w-full min-h-[44px] px-3 py-2 rounded-[16px] hover:bg-[#E8F2FD]/70 active:bg-[#E8F2FD] flex items-center gap-2.5 text-left transition-[background-color,transform] active:scale-[0.98] cursor-pointer touch-manipulation"
                      >
                        <span className="w-8 h-8 rounded-full bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center shrink-0">
                          <ImagePlus className="w-4 h-4" />
                        </span>
                        <div className="min-w-0">
                          <div className="text-[13.5px] font-semibold text-[#1D1D1F] leading-tight">
                            {uploading ? t("chat.uploading") : t("chat.photo")}
                          </div>
                          <div className="text-[11px] text-[#636366] truncate">
                            {t("chat.photo_menu_sub")}
                          </div>
                        </div>
                      </button>
                      <button
                        type="button"
                        disabled={uploading}
                        onClick={() => {
                          setPlusMenuOpen(false);
                          fileInputRef.current?.click();
                        }}
                        className="w-full min-h-[44px] px-3 py-2 rounded-[16px] hover:bg-[#E8F2FD]/70 active:bg-[#E8F2FD] flex items-center gap-2.5 text-left transition-[background-color,transform] active:scale-[0.98] cursor-pointer touch-manipulation"
                      >
                        <span className="w-8 h-8 rounded-full bg-[#F2F5FA] text-[#515154] flex items-center justify-center shrink-0">
                          <Paperclip className="w-4 h-4" />
                        </span>
                        <div className="min-w-0">
                          <div className="text-[13.5px] font-semibold text-[#1D1D1F] leading-tight">
                            {t("chat.file")}
                          </div>
                          <div className="text-[11px] text-[#636366] truncate">
                            {t("chat.file_menu_sub")}
                          </div>
                        </div>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setPlusMenuOpen(false);
                          setSkillPickerOpen(true);
                        }}
                        className="w-full min-h-[44px] px-3 py-2 rounded-[16px] hover:bg-[#E8F2FD]/70 active:bg-[#E8F2FD] flex items-center gap-2.5 text-left transition-[background-color,transform] active:scale-[0.98] cursor-pointer touch-manipulation"
                      >
                        <span className="w-8 h-8 rounded-full bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center shrink-0">
                          <Sparkles className="w-4 h-4" />
                        </span>
                        <div className="min-w-0">
                          <div className="text-[13.5px] font-semibold text-[#1D1D1F] leading-tight">
                            {t("chat.skill")}
                          </div>
                          <div className="text-[11px] text-[#636366] truncate">
                            {t("chat.skill_menu_sub")}
                          </div>
                        </div>
                      </button>
                    </>
                  )}

                  {/* Compact Quick Phrases inside `+` popover (zero main-screen clutter) */}
                  <div
                    className={`px-2 pb-1.5 space-y-2 ${
                      editingPhrases ? "pt-1.5" : "pt-1.5 mt-1 border-t border-[#0F172A]/8"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] font-semibold text-[#636366]">
                        {t("chat.quick_phrases_title")}
                      </span>
                      <div className="inline-flex items-center gap-2">
                        {editingPhrases && (
                          <button
                            type="button"
                            onClick={handleResetQuickPhrases}
                            className="text-[11px] font-medium text-[#636366] hover:text-[#1D1D1F] cursor-pointer touch-manipulation"
                          >
                            {t("chat.quick_phrases_reset")}
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => setEditingPhrases((v) => !v)}
                          className="text-[11px] font-semibold text-[#0058B3] cursor-pointer touch-manipulation"
                        >
                          {editingPhrases
                            ? t("chat.quick_phrases_done")
                            : t("chat.quick_phrases_manage")}
                        </button>
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-1.5 max-h-[180px] overflow-y-auto overscroll-contain no-scrollbar">
                      {quickPhrases.map((phrase) =>
                        editingPhrases ? (
                          <span
                            key={phrase}
                            className="inline-flex items-center gap-1 max-w-full pl-2.5 pr-1 py-1 rounded-full bg-[#F2F5FA] border border-[#0F172A]/8 text-[12px] text-[#1D1D1F]"
                          >
                            <span className="truncate">{phrase}</span>
                            <button
                              type="button"
                              onClick={() => handleRemoveQuickPhrase(phrase)}
                              aria-label={t("chat.quick_phrases_remove_aria", { text: phrase })}
                              className="w-5 h-5 rounded-full bg-white text-[#636366] flex items-center justify-center shrink-0 cursor-pointer touch-manipulation"
                            >
                              <X className="w-3 h-3" />
                            </button>
                          </span>
                        ) : (
                          <button
                            key={phrase}
                            type="button"
                            onClick={() => insertQuickPhrase(phrase)}
                            className="max-w-full px-2.5 py-1.5 rounded-full bg-[#F2F5FA] hover:bg-[#E8F2FD] active:bg-[#E8F2FD] text-[12px] font-medium text-[#1D1D1F] truncate active:scale-[0.97] transition-[background-color,transform] cursor-pointer touch-manipulation"
                          >
                            {phrase}
                          </button>
                        )
                      )}
                    </div>

                    {editingPhrases && (
                      <div className="flex items-center gap-1.5 pt-0.5">
                        <input
                          type="text"
                          value={newPhraseDraft}
                          onChange={(e) => setNewPhraseDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              handleAddQuickPhrase();
                            }
                          }}
                          placeholder={t("chat.quick_phrases_add_placeholder")}
                          className="flex-1 min-w-0 h-9 px-3 rounded-full bg-[#F2F5FA] border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] placeholder:text-[#636366] focus:outline-none focus:border-[#0071E3]"
                        />
                        <button
                          type="button"
                          disabled={!newPhraseDraft.trim()}
                          onClick={handleAddQuickPhrase}
                          className="shrink-0 h-9 px-3 rounded-full bg-[#0071E3] disabled:bg-[#D1D5DB] text-white text-[12px] font-semibold cursor-pointer touch-manipulation"
                        >
                          {t("chat.quick_phrases_add_btn")}
                        </button>
                      </div>
                    )}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>

            {/* Left Cluster: Circular `+` Button + In-Chat Model Picker Pill */}
            <div className="flex items-center gap-1.5 min-w-0 flex-1">
              <button
                type="button"
                tabIndex={composerFocused ? -1 : 0}
                onClick={() => setPlusMenuOpen((v) => !v)}
                aria-expanded={plusMenuOpen}
                aria-label={t("chat.more_actions_aria")}
                className={`w-11 h-11 rounded-full flex items-center justify-center shrink-0 active:scale-[0.94] transition-[transform,background-color,color] duration-150 cursor-pointer touch-manipulation ${
                  plusMenuOpen
                    ? "bg-[#1D1D1F] text-white"
                    : "bg-[#F2F5FA] hover:bg-[#E8F2FD] text-[#1D1D1F]"
                }`}
              >
                <Plus
                  className={`w-[18px] h-[18px] transition-transform duration-150 ${
                    plusMenuOpen ? "rotate-45" : ""
                  }`}
                />
              </button>

              <button
                type="button"
                tabIndex={composerFocused ? -1 : 0}
                onClick={() => {
                  setPlusMenuOpen(false);
                  setModelPickerOpen(true);
                }}
                aria-label={t("chat.model_picker_aria")}
                className={`inline-flex items-center gap-1 h-11 px-3 rounded-full text-[12.5px] font-semibold min-w-0 max-w-full active:scale-[0.97] transition-[transform,background-color,border-color,color] cursor-pointer touch-manipulation ${
                  isModelPendingSwitch
                    ? "bg-[#E8F2FD] border border-[#0071E3]/35 text-[#0058B3]"
                    : "bg-transparent hover:bg-[#F2F5FA] text-[#1D1D1F]"
                }`}
              >
                <span className="truncate">{displayModelLabel}</span>
                <ChevronDown className="w-3.5 h-3.5 text-[#636366] shrink-0" />
              </button>
            </div>

            {/* Right Cluster: Context Progress Ring + Electric Blue Send CTA */}
            <div className="flex items-center gap-1.5 shrink-0">
              <button
                type="button"
                tabIndex={composerFocused ? -1 : 0}
                onClick={() => {
                  setPlusMenuOpen(false);
                  setContextOpen((v) => !v);
                }}
                aria-label={`${t("chat.context_short")} ${usedPct}%`}
                className={`inline-flex items-center gap-1.5 h-11 px-2.5 rounded-full text-[12.5px] font-semibold tabular-nums transition-[background-color,color] cursor-pointer touch-manipulation ${
                  contextOpen
                    ? "bg-[#1D1D1F] text-white"
                    : usedPct >= 80
                    ? "bg-[#FDECEB] text-[#C42520]"
                    : "bg-[#F2F5FA] text-[#1D1D1F]"
                }`}
              >
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 16 16"
                  aria-hidden="true"
                  className="-rotate-90 shrink-0"
                >
                  <circle
                    cx="8"
                    cy="8"
                    r="5.5"
                    fill="none"
                    stroke="currentColor"
                    strokeOpacity={contextOpen ? "0.28" : "0.15"}
                    strokeWidth="2.1"
                  />
                  <circle
                    cx="8"
                    cy="8"
                    r="5.5"
                    fill="none"
                    stroke={
                      contextOpen
                        ? "#FFFFFF"
                        : usedPct >= 80
                        ? "#E0312B"
                        : "#0071E3"
                    }
                    strokeWidth="2.1"
                    strokeLinecap="round"
                    strokeDasharray={ringCircumference}
                    strokeDashoffset={ringDashOffset}
                  />
                </svg>
                {usedPct}%
              </button>

              {/* Apple Electric Blue Circular Send CTA (switches to Red Stop while running & empty) */}
              {showStopCta ? (
                <button
                  type="button"
                  tabIndex={composerFocused ? -1 : 0}
                  disabled={stopping || isCancelling}
                  onClick={() => void handleStopGeneration()}
                  aria-label={t("chat.stop_aria")}
                  className="w-11 h-11 rounded-full bg-[#E0312B] disabled:opacity-60 shadow-[0_6px_16px_rgba(224,49,43,0.28)] text-white flex items-center justify-center active:scale-[0.93] transition-[transform,background-color,opacity] duration-150 cursor-pointer touch-manipulation"
                >
                  <Square className="w-3.5 h-3.5 fill-current" />
                </button>
              ) : (
                <button
                  type="button"
                  tabIndex={composerFocused ? -1 : 0}
                  disabled={sending || uploading || !hasComposerContent}
                  onClick={handleSend}
                  aria-label={t("chat.send_aria")}
                  className="w-11 h-11 rounded-full bg-[#0071E3] disabled:bg-[#D1D5DB] disabled:shadow-none shadow-[0_6px_16px_rgba(0,113,227,0.32)] text-white flex items-center justify-center active:scale-[0.93] transition-[transform,background-color] duration-150 cursor-pointer touch-manipulation"
                >
                  <ArrowUp className="w-4 h-4" />
                </button>
              )}
            </div>
          </div>
        </div>
      </footer>

      {/* Context Popover */}
      <ContextPopover
        open={contextOpen}
        onClose={() => setContextOpen(false)}
        context={context}
        onCompact={handleCompact}
      />

      {/* Lazy-Loaded Modified Files & Git Diff Sheet */}
      {filesEverOpened && (
        <SheetErrorBoundary
          onError={() => {
            setFilesOpen(false);
            onToast(t("app.view_error_title"));
          }}
        >
          <Suspense fallback={null}>
            <LazyFilesSheet
              open={filesOpen}
              onClose={() => setFilesOpen(false)}
              conversationId={conversation.id}
              initialFiles={modifiedFiles}
              onPreviewFile={(p, name, kind) => {
                setFilesOpen(false);
                openLocalPreview(p, name, kind);
              }}
              onCopyFile={handleCopyLocalDoc}
              onToast={onToast}
            />
          </Suspense>
        </SheetErrorBoundary>
      )}

      {/* Lazy-Loaded Local Markdown / Text Document Liquid Glass Reader & One-Tap Copy */}
      {docEverOpened && (
        <SheetErrorBoundary
          onError={() => {
            setDocPreview(null);
            onToast(t("app.view_error_title"));
          }}
        >
          <Suspense fallback={null}>
            <LazyDocViewerSheet
              open={Boolean(docPreview)}
              path={docPreview?.path || ""}
              title={docPreview?.title}
              conversationId={conversation.id}
              projectId={conversation.project_id || undefined}
              onClose={() => setDocPreview(null)}
              onCommentSelection={(quote, sourceLabel) => {
                setCommentDraftTarget({ quote, sourceLabel });
              }}
              onQuoteSelection={(quote, sourceLabel) => {
                const prefixed = sourceLabel ? `[${sourceLabel}]\n${quote}` : quote;
                handleQuoteReply(prefixed);
              }}
              onToast={onToast}
            />
          </Suspense>
        </SheetErrorBoundary>
      )}

      {/* Lazy-Loaded Rich Media Preview Sheet (PDF Scheme A / Video / Audio / Sandboxed HTML) */}
      {mediaSheetEverOpened && (
        <SheetErrorBoundary
          onError={() => {
            setMediaPreview(null);
            onToast(t("media.load_failed"));
          }}
        >
          <Suspense fallback={null}>
            <LazyMediaPreviewSheet
              open={Boolean(mediaPreview)}
              path={mediaPreview?.path || ""}
              title={mediaPreview?.title}
              initialKind={mediaPreview?.kind}
              conversationId={conversation.id}
              projectId={conversation.project_id || undefined}
              onClose={() => setMediaPreview(null)}
              onOpenLightbox={(url, gallery) => openLightboxForUrl(url, undefined, gallery)}
              onToast={onToast}
            />
          </Suspense>
        </SheetErrorBoundary>
      )}

      {/* Lazy-Loaded Desktop Antigravity Skill Picker */}
      {skillsEverOpened && (
        <SheetErrorBoundary
          onError={() => {
            setSkillPickerOpen(false);
            onToast(t("app.view_error_title"));
          }}
        >
          <Suspense fallback={null}>
            <LazySkillPickerSheet
              open={skillPickerOpen}
              skills={skills}
              loading={skillsLoading}
              onClose={() => setSkillPickerOpen(false)}
              onRefresh={() => void loadSkills(true)}
              onSelect={insertSkillCommand}
            />
          </Suspense>
        </SheetErrorBoundary>
      )}

      {/* Lazy-Loaded In-Chat Model Picker Sheet */}
      {modelsEverOpened && (
        <SheetErrorBoundary
          onError={() => {
            setModelPickerOpen(false);
            onToast(t("app.view_error_title"));
          }}
        >
          <Suspense fallback={null}>
            <LazyModelPickerSheet
              open={modelPickerOpen}
              engine={convEngine}
              models={models}
              loading={modelsLoading}
              activeModelId={activeModelId}
              pendingModelId={selectedModelId}
              activeEffort={selectedEffort}
              activeApprovalPolicy={selectedApprovalPolicy}
              onSelectEffort={(eff) => {
                setSelectedEffort(eff);
                if (convEngine === "codex") {
                  void api.updateConversation(conversation.id, { reasoning_effort: eff }).catch(() => {});
                  onToast(t("codex.policy_updated_toast"));
                }
              }}
              onSelectApprovalPolicy={(pol) => {
                setSelectedApprovalPolicy(pol);
                if (convEngine === "codex") {
                  void api
                    .updateConversation(conversation.id, { approval_mode: pol || "default" })
                    .catch(() => {});
                  onToast(t("codex.policy_updated_toast"));
                }
              }}
              onClose={() => setModelPickerOpen(false)}
              onSelect={(m) => {
                setSelectedModelId(m.id === activeModelId ? "" : m.id);
                setModelPickerOpen(false);
                if (m.id !== activeModelId) {
                  onToast(t("chat.model_switched_toast", { model: m.label || prettifyModel(m.id) }));
                }
              }}
            />
          </Suspense>
        </SheetErrorBoundary>
      )}

      {/* Inline Selection Comment Composer Modal */}
      <CommentComposerModal
        target={commentDraftTarget}
        onClose={() => setCommentDraftTarget(null)}
        onConfirm={(commentText) => {
          if (!commentDraftTarget) return;
          if (commentDraftTarget.id) {
            const editId = commentDraftTarget.id;
            setPendingComments((prev) =>
              prev.map((item) =>
                item.id === editId ? { ...item, comment: commentText } : item
              )
            );
            onToast(t("sel.updated_toast"));
          } else {
            const newItem: DraftSelectionComment = {
              id: `cmt-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
              quote: commentDraftTarget.quote,
              comment: commentText,
              sourceLabel: commentDraftTarget.sourceLabel,
            };
            setPendingComments((prev) => [...prev, newItem]);
            onToast(t("sel.added_toast"));
          }
          setCommentDraftTarget(null);
        }}
      />

      {/* Lazy-Loaded Fullscreen Multi-Image Lightbox (Swipe Left/Right + Pinch-to-Zoom + Drag-to-Dismiss) */}
      {lightboxEverOpened && (
        <SheetErrorBoundary
          onError={() => {
            setLightboxState(null);
            onToast(t("app.view_error_title"));
          }}
        >
          <Suspense fallback={null}>
            <LazyImageLightbox
              open={Boolean(lightboxState)}
              items={lightboxState?.items || []}
              initialIndex={lightboxState?.index || 0}
              onClose={() => setLightboxState(null)}
            />
          </Suspense>
        </SheetErrorBoundary>
      )}
    </div>
  );
}
