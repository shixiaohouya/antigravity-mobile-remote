import { memo, useCallback, useEffect, useMemo, useState } from "react";
import {
  Bot,
  Brain,
  Check,
  ChevronDown,
  Copy,
  FileText,
  Film,
  Globe,
  ListChecks,
  Music,
  Paperclip,
  Pencil,
  Quote,
  Square,
  Wrench,
} from "lucide-react";
import type {
  ActiveSubagentItem,
  FilePreviewKind,
  LiveActivity,
  StepAttachment,
} from "../types";
import { api, withAuthToken } from "../lib/api";
import { classifyFileKind } from "../lib/fileKinds";
import { formatElapsedCompact, prettifyModel } from "../lib/format";
import { localizeLiveLabel, useI18n } from "../lib/i18n";
import {
  formatProgressPreview,
  formatToolDetail,
  groupToolCalls,
} from "../lib/stepTrace";
import { MarkdownBlock } from "./MarkdownBlock";

const PREVIEW_TOOL_LIMIT = 4;
const PREVIEW_NOTE_LIMIT = 2;
const PREVIEW_THINKING_LIMIT = 3;

export interface MergedTurn {
  id: string;
  kind: "user" | "assistant" | "system";
  origin?: "mobile" | "desktop";
  content: string;
  media: string[];
  attachments: StepAttachment[];
  thinkingParts: string[];
  thinkingStepIndices?: number[];
  toolCalls: { name: string; summary: string }[];
  progressNotes: string[];
  hiddenNoiseCount: number;
  model?: string | null;
  createdAt: string;
}

/** Extract a concise, clean Markdown blockquote excerpt from an assistant reply for 1-tap follow-up. */
export function buildQuoteExcerpt(rawMarkdown: string): string {
  const cleaned = rawMarkdown
    .replace(/```[\s\S]*?```/g, (block) => {
      const firstLine = block
        .replace(/^```[^\n]*\n?/, "")
        .replace(/```$/, "")
        .trim()
        .split("\n")[0];
      return firstLine ? `\`${firstLine.slice(0, 60)}\`` : "";
    })
    .replace(/\[([^\]]+)\]\((?:file:\/\/|https?:\/\/)[^)]+\)/g, "$1")
    .replace(/^\s*#{1,6}\s+/gm, "")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\r\n/g, "\n");

  const lines = cleaned
    .split("\n")
    .map((l) => l.replace(/^\s*[-*>\d.]+\s+/, "").trim())
    .filter(Boolean);

  if (lines.length === 0) return "";
  const joined = lines.slice(0, 2).join(" ");
  const clipped = joined.length > 140 ? `${joined.slice(0, 139).trimEnd()}…` : joined;
  return `> ${clipped}`;
}

interface LiveProgressCardProps {
  isRunning: boolean;
  isCancelling?: boolean;
  stopping?: boolean;
  onStop?: () => void;
  runResetKey: number;
  liveActivity: LiveActivity | null;
  activeSubagents: ActiveSubagentItem[];
}

/**
 * Isolated 1-second stopwatch & nested subagents card so per-second timer ticks
 * NEVER trigger re-renders across the ChatView message stream or composer.
 */
export const LiveProgressCard = memo(function LiveProgressCard({
  isRunning,
  isCancelling = false,
  stopping = false,
  onStop,
  runResetKey,
  liveActivity,
  activeSubagents,
}: LiveProgressCardProps) {
  const { lang, t } = useI18n();
  const [runningSec, setRunningSec] = useState(0);
  const [nowTick, setNowTick] = useState<number>(() => Date.now());
  const hasRunningSubagents = activeSubagents.length > 0;

  useEffect(() => {
    if (!isRunning) {
      setRunningSec(0);
    }
  }, [isRunning, runResetKey]);

  useEffect(() => {
    if (!isRunning && !hasRunningSubagents) return;
    setNowTick(Date.now());
    const timer = window.setInterval(() => {
      setNowTick(Date.now());
      if (isRunning) {
        setRunningSec((s) => s + 1);
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [isRunning, hasRunningSubagents, runResetKey]);

  return (
    <div className="lg-card rounded-[22px] px-4 py-3 space-y-2.5">
      <div className="space-y-1">
        <div className="flex items-center justify-between gap-2">
          <div className="inline-flex items-center gap-2 min-w-0">
            <span
              className={`w-2 h-2 rounded-full animate-pulse shrink-0 ${
                isCancelling || stopping ? "bg-[#E0312B]" : "bg-[#1F9D45]"
              }`}
            />
            <span className="text-[13px] font-semibold text-[#1D1D1F] truncate">
              {isCancelling || stopping
                ? t("chat.stopping")
                : isRunning
                ? localizeLiveLabel(liveActivity?.label, lang)
                : t("chat.waiting_subagents")}
            </span>
          </div>
          <div className="inline-flex items-center gap-2 shrink-0">
            <span className="text-[11.5px] font-semibold tabular-nums text-[#0071E3]">
              {isRunning && liveActivity && liveActivity.step_count > 0
                ? t("chat.step_n", { count: liveActivity.step_count })
                : t("chat.running")}
              {isRunning && runningSec > 0 ? ` · ${formatElapsedCompact(runningSec)}` : ""}
            </span>
            {onStop && (
              <button
                type="button"
                disabled={stopping || isCancelling}
                onClick={onStop}
                aria-label={t("chat.stop_aria")}
                className="inline-flex items-center gap-1 h-7 px-2.5 rounded-full bg-[#FDECEB] text-[#C42520] disabled:opacity-60 text-[11.5px] font-semibold active:scale-[0.95] transition-transform cursor-pointer touch-manipulation"
              >
                <Square className="w-2.5 h-2.5 fill-current" />
                {stopping || isCancelling ? t("chat.stopping") : t("chat.stop_btn")}
              </button>
            )}
          </div>
        </div>
        {isRunning && liveActivity?.focus && liveActivity.focus !== liveActivity.label && (
          <div className="text-[11.5px] text-[#636366] pl-4 truncate">
            {liveActivity.focus}
          </div>
        )}
      </div>

      {activeSubagents.length > 0 && (
        <div className="space-y-1.5">
          {activeSubagents.map((sub) => {
            const parsedStart = Date.parse(sub.started_at || "");
            const elapsedSec = Number.isNaN(parsedStart)
              ? 0
              : Math.max(0, Math.floor((nowTick - parsedStart) / 1000));
            const subStatus =
              sub.status_label && sub.status_label !== "后台运行中…"
                ? localizeLiveLabel(sub.status_label, lang)
                : t("chat.subagent_background");
            return (
              <div
                key={sub.id}
                className="rounded-[15px] bg-[#F7F9FC]/92 border border-[#0F172A]/7 px-3 py-2 space-y-1"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="inline-flex items-center gap-1.5 min-w-0">
                    <Bot className="w-3.5 h-3.5 text-[#1F9D45] shrink-0" />
                    <span className="text-[12.5px] font-semibold text-[#1D1D1F] truncate">
                      {sub.title}
                    </span>
                  </div>
                  <div className="inline-flex items-center gap-1.5 shrink-0">
                    {sub.model && (
                      <span className="text-[10.5px] font-medium px-2 py-0.5 rounded-full bg-[#E9EEF5] text-[#515154] max-w-[120px] truncate">
                        {prettifyModel(sub.model)}
                      </span>
                    )}
                    <span className="text-[11px] font-medium tabular-nums text-[#636366]">
                      {formatElapsedCompact(elapsedSec)}
                    </span>
                  </div>
                </div>
                <div className="text-[11.5px] text-[#636366] pl-5 truncate">
                  {subStatus}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
});

interface ChatTurnItemProps {
  turn: MergedTurn;
  conversationId: string;
  projectId?: string;
  traceOpen: boolean;
  thinkingLoading?: boolean;
  thinkingError?: boolean;
  isCopied: boolean;
  virtualized: boolean;
  searchState: "none" | "match" | "active";
  canStopAndReedit?: boolean;
  registerTurnNode: (id: string, node: HTMLDivElement | null) => void;
  onToggleTrace: (id: string) => void;
  onLoadThinking?: (turn: MergedTurn) => void;
  onOpenPreview: (rawPath: string, label?: string, hintedKind?: FilePreviewKind, mimeType?: string) => void;
  onOpenLightbox: (url: string) => void;
  onCopyDoc: (docPath: string, label: string) => Promise<boolean>;
  onCopyReply: (id: string, text: string) => void;
  onQuoteReply: (text: string) => void;
  onReeditUserTurn?: (turn: MergedTurn, stopFirst: boolean) => void;
  onMediaLoad: () => void;
  onToast: (msg: string) => void;
}

export const ChatTurnItem = memo(function ChatTurnItem({
  turn,
  conversationId,
  projectId,
  traceOpen,
  thinkingLoading = false,
  thinkingError = false,
  isCopied,
  virtualized,
  searchState,
  canStopAndReedit = false,
  registerTurnNode,
  onToggleTrace,
  onLoadThinking,
  onOpenPreview,
  onOpenLightbox,
  onCopyDoc,
  onCopyReply,
  onQuoteReply,
  onReeditUserTurn,
  onMediaLoad,
  onToast,
}: ChatTurnItemProps) {
  const { lang, t } = useI18n();
  const [hasExpandedOnce, setHasExpandedOnce] = useState(traceOpen);
  const [showAllTools, setShowAllTools] = useState(false);
  const [showAllNotes, setShowAllNotes] = useState(false);
  const [thinkingOpen, setThinkingOpen] = useState(false);
  const [showAllThinking, setShowAllThinking] = useState(false);

  const hasPendingThinking = Boolean(
    turn.thinkingStepIndices && turn.thinkingStepIndices.length > 0
  );
  const hasAnyThinking = turn.thinkingParts.length > 0 || hasPendingThinking;
  const isPureThinking =
    turn.toolCalls.length === 0 && turn.progressNotes.length === 0 && hasAnyThinking;
  const groupedTools = useMemo(
    () => (hasExpandedOnce || traceOpen ? groupToolCalls(turn.toolCalls) : []),
    [hasExpandedOnce, traceOpen, turn.toolCalls]
  );

  useEffect(() => {
    if (traceOpen && !hasExpandedOnce) {
      setHasExpandedOnce(true);
    }
  }, [traceOpen, hasExpandedOnce]);

  useEffect(() => {
    if (traceOpen && searchState === "active") {
      if (turn.toolCalls.length > PREVIEW_TOOL_LIMIT) setShowAllTools(true);
      if (turn.progressNotes.length > 0) setShowAllNotes(true);
    }
  }, [traceOpen, searchState, turn.toolCalls.length, turn.progressNotes.length]);

  useEffect(() => {
    const wantsThinking = traceOpen && (isPureThinking || thinkingOpen);
    if (wantsThinking && hasPendingThinking && !thinkingLoading && !thinkingError) {
      onLoadThinking?.(turn);
    }
  }, [
    traceOpen,
    isPureThinking,
    thinkingOpen,
    hasPendingThinking,
    thinkingLoading,
    thinkingError,
    onLoadThinking,
    turn,
  ]);

  const refCb = useCallback(
    (node: HTMLDivElement | null) => {
      registerTurnNode(turn.id, node);
    },
    [registerTurnNode, turn.id]
  );

  const handleOpenDoc = useCallback(
    (p: string, label: string) => onOpenPreview(p, label, "text"),
    [onOpenPreview]
  );

  const handleOpenMedia = useCallback(
    (p: string, label: string, kind: FilePreviewKind) => onOpenPreview(p, label, kind),
    [onOpenPreview]
  );

  const virtualClass = virtualized ? "agy-turn-virtual" : "";
  const searchRingClass =
    searchState === "active"
      ? "ring-2 ring-[#0071E3] shadow-[0_8px_24px_rgba(0,113,227,0.18)]"
      : searchState === "match"
      ? "ring-1 ring-[#0071E3]/40"
      : "";

  if (turn.kind === "user") {
    const imgAtts = turn.attachments.filter((a) => a.is_image);
    const videoAtts = turn.attachments.filter(
      (a) => !a.is_image && classifyFileKind(a.filename || a.path, a.mime_type) === "video"
    );
    const fileAtts = turn.attachments.filter(
      (a) => !a.is_image && classifyFileKind(a.filename || a.path, a.mime_type) !== "video"
    );
    const hasText = Boolean(turn.content.trim());

    return (
      <div
        ref={refCb}
        className={`flex flex-col items-end gap-1.5 min-w-0 max-w-full ${virtualClass}`}
      >
        {/* Pure rounded photo bubble */}
        {imgAtts.length > 0 && (
          <div
            className={
              imgAtts.length === 1
                ? "max-w-[220px]"
                : "grid grid-cols-2 gap-1.5 max-w-[260px]"
            }
          >
            {imgAtts.map((img, idx) => {
              const thumbSrc = withAuthToken(
                `/api/media/file?path=${encodeURIComponent(img.path)}&thumb=1`
              );
              const fullSrc = withAuthToken(
                `/api/media/file?path=${encodeURIComponent(img.path)}&thumb=0`
              );
              return (
                <button
                  key={idx}
                  type="button"
                  onClick={() => onOpenLightbox(fullSrc)}
                  className="block rounded-[22px] overflow-hidden border-2 border-white bg-white shadow-[0_6px_20px_rgba(15,23,42,0.10)] active:scale-[0.98] transition-transform cursor-pointer"
                >
                  <img
                    src={thumbSrc}
                    alt={img.filename}
                    loading="lazy"
                    onLoad={onMediaLoad}
                    className={
                      imgAtts.length === 1
                        ? "block max-h-[260px] w-auto object-cover"
                        : "block w-full aspect-square object-cover"
                    }
                  />
                </button>
              );
            })}
          </div>
        )}

        {/* Rounded video thumbnail cards (lazy poster frame + frosted play badge) */}
        {videoAtts.length > 0 && (
          <div
            className={
              videoAtts.length === 1
                ? "w-[220px] max-w-full"
                : "grid grid-cols-2 gap-1.5 w-[272px] max-w-full"
            }
          >
            {videoAtts.map((v, idx) => {
              const posterUrl = api.buildFileRawUrl({
                path: v.path,
                conversation_id: conversationId,
                project_id: projectId,
                thumb: true,
              });
              return (
                <button
                  key={idx}
                  type="button"
                  onClick={() => onOpenPreview(v.path, v.filename, "video", v.mime_type)}
                  className="agy-media-thumb-card agy-media-thumb-card--video"
                  aria-label={t("md.media_preview_aria", { label: v.filename })}
                >
                  <img
                    src={posterUrl}
                    alt={v.filename}
                    loading="lazy"
                    decoding="async"
                    onError={(e) => {
                      const card = e.currentTarget.closest<HTMLElement>(".agy-media-thumb-card");
                      if (card) card.dataset.thumbError = "true";
                    }}
                    onLoad={onMediaLoad}
                    className="agy-media-thumb-img"
                  />
                  <span className="agy-thumb-play" aria-hidden="true">
                    <svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor">
                      <path d="M8 5.14v13.72c0 .93 1.02 1.5 1.82 1.02l11.1-6.86a1.19 1.19 0 0 0 0-2.04L9.82 4.12A1.19 1.19 0 0 0 8 5.14Z" />
                    </svg>
                  </span>
                  <span className="agy-media-thumb-caption">
                    <span className="agy-media-thumb-tag agy-media-thumb-tag--video">
                      {t("chat.video_badge")}
                    </span>
                    <span className="agy-media-thumb-name">{v.filename}</span>
                  </span>
                </button>
              );
            })}
          </div>
        )}

        {/* Interactive non-image file pills (PDF / HTML / Audio / Text) */}
        {fileAtts.length > 0 && (
          <div className="flex flex-wrap justify-end gap-1.5 max-w-[88%]">
            {fileAtts.map((f, idx) => {
              const kind = classifyFileKind(f.filename || f.path, f.mime_type);
              const icon =
                kind === "video" ? (
                  <Film className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
                ) : kind === "pdf" ? (
                  <FileText className="w-3.5 h-3.5 text-[#C42520] shrink-0" />
                ) : kind === "html" ? (
                  <Globe className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
                ) : kind === "audio" ? (
                  <Music className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
                ) : (
                  <Paperclip className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
                );
              return (
                <button
                  key={idx}
                  type="button"
                  onClick={() => onOpenPreview(f.path, f.filename, kind, f.mime_type)}
                  className="inline-flex items-center gap-1.5 min-h-[36px] text-[12.5px] font-medium px-3 py-1.5 rounded-full lg-pill text-[#1D1D1F] max-w-full truncate active:scale-[0.97] transition-transform cursor-pointer touch-manipulation"
                >
                  {icon}
                  <span className="truncate">{f.filename}</span>
                </button>
              );
            })}
          </div>
        )}

        {/* Frosted Apple sky-blue user bubble */}
        {hasText && (
          <div
            className={`max-w-[86%] min-w-0 overflow-hidden rounded-[22px] rounded-tr-[6px] lg-user-bubble px-4 py-2.5 text-[15px] leading-relaxed text-[#1D1D1F] whitespace-pre-wrap [overflow-wrap:anywhere] break-words ${searchRingClass}`}
          >
            {turn.content}
          </div>
        )}

        {/* Whisper-light re-edit pill (preserves original text + all attachments on tap) */}
        {onReeditUserTurn && (hasText || turn.attachments.length > 0) && (
          <div className="flex items-center justify-end pr-0.5">
            <button
              type="button"
              onClick={() => onReeditUserTurn(turn, canStopAndReedit)}
              className={`inline-flex items-center gap-1 h-7 px-2.5 rounded-full text-[11.5px] font-medium active:scale-[0.96] transition-[transform,background-color,color] cursor-pointer touch-manipulation ${
                canStopAndReedit
                  ? "bg-[#FDECEB]/90 text-[#C42520] border border-[#E0312B]/15"
                  : "bg-white/60 hover:bg-white/90 text-[#636366] hover:text-[#1D1D1F] border border-[#0F172A]/6"
              }`}
            >
              {canStopAndReedit ? (
                <Square className="w-2.5 h-2.5 fill-current" />
              ) : (
                <Pencil className="w-3 h-3" />
              )}
              {canStopAndReedit ? t("chat.stop_and_reedit") : t("chat.reedit_btn")}
            </button>
          </div>
        )}
      </div>
    );
  }

  if (turn.kind === "system") {
    return (
      <div
        ref={refCb}
        className={`rounded-[20px] bg-[#FDECEB]/90 backdrop-blur-md border border-[#E0312B]/20 px-4 py-2.5 text-[13px] text-[#C42520] ${virtualClass} ${searchRingClass}`}
      >
        {turn.content}
      </div>
    );
  }

  const toolCount = turn.toolCalls.length;
  const noteCount = turn.progressNotes.length;
  const totalThinkingCount =
    turn.thinkingParts.length + (turn.thinkingStepIndices?.length || 0);
  const hasTrace = toolCount > 0 || noteCount > 0 || hasAnyThinking;
  const shouldMountTrace = traceOpen || hasExpandedOnce;

  const traceLabel =
    toolCount > 0 && noteCount > 0
      ? t("chat.steps_and_notes", { notes: noteCount, steps: toolCount })
      : toolCount > 0
      ? toolCount === 1
        ? t("chat.steps_ran_one")
        : t("chat.steps_ran", { count: toolCount })
      : noteCount > 0
      ? noteCount === 1
        ? t("chat.notes_only_one")
        : t("chat.notes_only", { notes: noteCount })
      : t("chat.view_thinking");

  const visibleTools =
    showAllTools || toolCount <= PREVIEW_TOOL_LIMIT
      ? turn.toolCalls
      : turn.toolCalls.slice(-PREVIEW_TOOL_LIMIT);
  const visibleNotes =
    showAllNotes || noteCount <= PREVIEW_NOTE_LIMIT
      ? turn.progressNotes
      : turn.progressNotes.slice(-PREVIEW_NOTE_LIMIT);
  const hasLongCollapsedNote =
    !showAllNotes && visibleNotes.some((note) => note.trim().length > 110);
  const visibleThinking =
    showAllThinking || turn.thinkingParts.length <= PREVIEW_THINKING_LIMIT
      ? turn.thinkingParts
      : turn.thinkingParts.slice(-PREVIEW_THINKING_LIMIT);
  const hiddenThinkingCount = Math.max(0, turn.thinkingParts.length - visibleThinking.length);

  return (
    <div
      ref={refCb}
      className={`min-w-0 max-w-full overflow-x-hidden lg-card rounded-[24px] px-4 py-3.5 ${virtualClass} ${searchRingClass}`}
    >
      {/* Collapsible process summary, folded progress notes & lazy reasoning (deferred DOM mount) */}
      {hasTrace && (
        <div className={turn.content ? "mb-2.5" : ""}>
          <button
            type="button"
            aria-expanded={traceOpen}
            onClick={() => {
              const willOpen = !traceOpen;
              onToggleTrace(turn.id);
              if (willOpen && isPureThinking && hasPendingThinking && !thinkingLoading) {
                onLoadThinking?.(turn);
              }
            }}
            className="inline-flex items-center gap-1.5 max-w-full text-[12px] font-medium px-3 py-1.5 rounded-full bg-[#F2F5FA] text-[#515154] hover:bg-[#E8F2FD] hover:text-[#0058B3] transition-colors cursor-pointer touch-manipulation"
          >
            {toolCount > 0 ? (
              <Wrench className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
            ) : noteCount > 0 ? (
              <ListChecks className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
            ) : (
              <Brain className="w-3.5 h-3.5 text-[#0071E3] shrink-0" />
            )}
            <span className="truncate">{traceLabel}</span>
            <ChevronDown
              className={`w-3.5 h-3.5 shrink-0 transition-transform duration-200 ${
                traceOpen ? "rotate-180" : ""
              }`}
            />
          </button>

          <div className="collapse-grid" data-open={traceOpen ? "true" : "false"}>
            <div>
              {shouldMountTrace && (
                <div className="mt-2 p-3 rounded-[16px] bg-[#F2F5FA]/88 border border-[#0F172A]/6 space-y-2.5 text-[12px] text-[#515154]">
                  {/* 1. Folded intermediate assistant progress updates */}
                  {noteCount > 0 && (
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between gap-2 text-[11px] font-semibold text-[#636366]">
                        <span>{t("chat.notes_heading", { count: noteCount })}</span>
                        {(noteCount > PREVIEW_NOTE_LIMIT || hasLongCollapsedNote) && (
                          <button
                            type="button"
                            onClick={() => setShowAllNotes((v) => !v)}
                            className="text-[#0058B3] font-medium hover:underline cursor-pointer touch-manipulation"
                          >
                            {showAllNotes
                              ? noteCount > PREVIEW_NOTE_LIMIT
                                ? t("chat.hide_all_notes")
                                : t("chat.collapse_note")
                              : noteCount > PREVIEW_NOTE_LIMIT
                              ? t("chat.show_all_notes", { count: noteCount })
                              : t("chat.expand_note")}
                          </button>
                        )}
                      </div>
                      <div className="space-y-1.5">
                        {visibleNotes.map((note, idx) =>
                          showAllNotes ? (
                            <div
                              key={idx}
                              className="rounded-[12px] bg-white/72 border border-[#0F172A]/6 px-2.5 py-2 text-[12px] leading-relaxed text-[#3A3A3C]"
                            >
                              <MarkdownBlock
                                content={note}
                                conversationId={conversationId}
                                projectId={projectId}
                                onOpenDoc={handleOpenDoc}
                                onOpenMedia={handleOpenMedia}
                                onCopyDoc={onCopyDoc}
                                onToast={onToast}
                              />
                            </div>
                          ) : (
                            <div
                              key={idx}
                              className="rounded-[11px] bg-white/62 border border-[#0F172A]/5 px-2.5 py-1.5 text-[11.5px] leading-snug text-[#515154] line-clamp-2"
                            >
                              {formatProgressPreview(note)}
                            </div>
                          )
                        )}
                      </div>
                    </div>
                  )}

                  {/* 2. Merged tool summary chips + capped recent details */}
                  {toolCount > 0 && (
                    <div
                      className={
                        noteCount > 0
                          ? "pt-2 border-t border-[#0F172A]/6 space-y-2"
                          : "space-y-2"
                      }
                    >
                      <div className="flex flex-wrap gap-1.5">
                        {groupedTools.map((grp) => (
                          <span
                            key={grp.key}
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-white/80 border border-[#0F172A]/7 text-[11px] font-medium text-[#3A3A3C]"
                          >
                            <span>{lang === "zh" ? grp.labelZh : grp.labelEn}</span>
                            <span className="tabular-nums text-[#0058B3] font-semibold">
                              ×{grp.count}
                            </span>
                          </span>
                        ))}
                      </div>
                      <div className="space-y-1">
                        {visibleTools.map((tc, i) => (
                          <div
                            key={i}
                            className="font-mono text-[11px] text-[#0058B3] truncate"
                          >
                            • {formatToolDetail(tc, lang)}
                          </div>
                        ))}
                      </div>
                      {(toolCount > PREVIEW_TOOL_LIMIT || turn.hiddenNoiseCount > 0) && (
                        <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[11px]">
                          {toolCount > PREVIEW_TOOL_LIMIT ? (
                            <button
                              type="button"
                              onClick={() => setShowAllTools((v) => !v)}
                              className="font-medium text-[#0058B3] hover:underline cursor-pointer touch-manipulation"
                            >
                              {showAllTools
                                ? t("chat.hide_all_steps")
                                : t("chat.show_all_steps", { count: toolCount })}
                            </button>
                          ) : (
                            <span />
                          )}
                          {turn.hiddenNoiseCount > 0 && (
                            <span className="text-[#86868B] tabular-nums">
                              {t("chat.noise_folded", { count: turn.hiddenNoiseCount })}
                            </span>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {/* 3. Lazy-loaded thinking / reasoning section */}
                  {hasAnyThinking &&
                    (isPureThinking ? (
                      <div className="space-y-1.5">
                        {hiddenThinkingCount > 0 && (
                          <button
                            type="button"
                            onClick={() => setShowAllThinking(true)}
                            className="text-[11px] font-medium text-[#0058B3] hover:underline cursor-pointer touch-manipulation"
                          >
                            {t("chat.show_earlier_thinking", { count: hiddenThinkingCount })}
                          </button>
                        )}
                        {visibleThinking.length > 0 && (
                          <div className="text-[12px] leading-relaxed text-[#515154] whitespace-pre-wrap">
                            {visibleThinking.join("\n\n")}
                          </div>
                        )}
                        {showAllThinking && turn.thinkingParts.length > PREVIEW_THINKING_LIMIT && (
                          <button
                            type="button"
                            onClick={() => setShowAllThinking(false)}
                            className="text-[11px] font-medium text-[#0058B3] hover:underline cursor-pointer touch-manipulation"
                          >
                            {t("chat.hide_earlier_thinking")}
                          </button>
                        )}
                        {hasPendingThinking &&
                          (thinkingError ? (
                            <div className="flex items-center gap-2 text-[12px] text-[#C42520]">
                              <span>
                                {lang === "zh" ? "思考过程加载失败" : "Failed to load reasoning"}
                              </span>
                              <button
                                type="button"
                                onClick={() => onLoadThinking?.(turn)}
                                className="font-semibold text-[#0058B3] underline cursor-pointer touch-manipulation"
                              >
                                {t("chat.retry")}
                              </button>
                            </div>
                          ) : (
                            <div
                              className={`text-[12px] leading-relaxed text-[#636366] tracking-widest ${
                                thinkingLoading ? "animate-pulse" : ""
                              }`}
                              aria-busy="true"
                            >
                              …
                            </div>
                          ))}
                      </div>
                    ) : (
                      <div className="pt-2 border-t border-[#0F172A]/6 space-y-1.5">
                        <button
                          type="button"
                          aria-expanded={thinkingOpen}
                          onClick={() => {
                            const willOpen = !thinkingOpen;
                            setThinkingOpen(willOpen);
                            if (willOpen && hasPendingThinking && !thinkingLoading) {
                              onLoadThinking?.(turn);
                            }
                          }}
                          className="inline-flex items-center gap-1.5 text-[11.5px] font-medium text-[#515154] hover:text-[#0058B3] cursor-pointer touch-manipulation"
                        >
                          <Brain className="w-3.5 h-3.5 text-[#0071E3]" />
                          <span>{t("chat.view_thinking")}</span>
                          {totalThinkingCount > 1 && (
                            <span className="text-[#86868B] tabular-nums">
                              · {t("chat.thinking_parts_count", { count: totalThinkingCount })}
                            </span>
                          )}
                          <ChevronDown
                            className={`w-3 h-3 transition-transform duration-200 ${
                              thinkingOpen ? "rotate-180" : ""
                            }`}
                          />
                        </button>
                        {thinkingOpen && (
                          <div className="space-y-1.5 pt-1">
                            {hiddenThinkingCount > 0 && (
                              <button
                                type="button"
                                onClick={() => setShowAllThinking(true)}
                                className="text-[11px] font-medium text-[#0058B3] hover:underline cursor-pointer touch-manipulation"
                              >
                                {t("chat.show_earlier_thinking", { count: hiddenThinkingCount })}
                              </button>
                            )}
                            {visibleThinking.length > 0 && (
                              <div className="text-[11.5px] leading-relaxed text-[#515154] whitespace-pre-wrap">
                                {visibleThinking.join("\n\n")}
                              </div>
                            )}
                            {showAllThinking &&
                              turn.thinkingParts.length > PREVIEW_THINKING_LIMIT && (
                                <button
                                  type="button"
                                  onClick={() => setShowAllThinking(false)}
                                  className="text-[11px] font-medium text-[#0058B3] hover:underline cursor-pointer touch-manipulation"
                                >
                                  {t("chat.hide_earlier_thinking")}
                                </button>
                              )}
                            {hasPendingThinking &&
                              (thinkingError ? (
                                <div className="flex items-center gap-2 text-[12px] text-[#C42520]">
                                  <span>
                                    {lang === "zh"
                                      ? "思考过程加载失败"
                                      : "Failed to load reasoning"}
                                  </span>
                                  <button
                                    type="button"
                                    onClick={() => onLoadThinking?.(turn)}
                                    className="font-semibold text-[#0058B3] underline cursor-pointer touch-manipulation"
                                  >
                                    {t("chat.retry")}
                                  </button>
                                </div>
                              ) : (
                                <div
                                  className={`text-[12px] leading-relaxed text-[#636366] tracking-widest ${
                                    thinkingLoading ? "animate-pulse" : ""
                                  }`}
                                  aria-busy="true"
                                >
                                  …
                                </div>
                              ))}
                          </div>
                        )}
                      </div>
                    ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Assistant Markdown Body */}
      {turn.content && (
        <MarkdownBlock
          content={turn.content}
          conversationId={conversationId}
          projectId={projectId}
          onOpenDoc={handleOpenDoc}
          onOpenMedia={handleOpenMedia}
          onCopyDoc={onCopyDoc}
          onToast={onToast}
        />
      )}

      {/* Footer bar with Quote & Copy pills */}
      {turn.content && (
        <div className="mt-3 pt-2.5 border-t border-[#0F172A]/6 flex items-center justify-between gap-2">
          <span className="text-[11.5px] font-medium text-[#636366] truncate">
            {prettifyModel(turn.model)}
          </span>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => onQuoteReply(turn.content)}
              className="inline-flex items-center gap-1 h-8 px-2.5 rounded-full bg-[#F2F5FA] hover:bg-[#E8F2FD] text-[12px] font-medium text-[#515154] active:scale-[0.96] transition-transform cursor-pointer touch-manipulation"
            >
              <Quote className="w-3.5 h-3.5 text-[#0071E3]" />
              {t("chat.quote_reply")}
            </button>
            <button
              type="button"
              onClick={() => onCopyReply(turn.id, turn.content)}
              className="inline-flex items-center gap-1.5 h-8 px-3 rounded-full bg-[#F2F5FA] hover:bg-[#E8F2FD] text-[12px] font-medium text-[#515154] active:scale-[0.96] transition-transform cursor-pointer touch-manipulation"
            >
              {isCopied ? (
                <>
                  <Check className="w-3.5 h-3.5 text-[#1F9D45]" />
                  {t("chat.copied")}
                </>
              ) : (
                <>
                  <Copy className="w-3.5 h-3.5" />
                  {t("chat.copy_reply")}
                </>
              )}
            </button>
          </div>
        </div>
      )}
    </div>
  );
});
