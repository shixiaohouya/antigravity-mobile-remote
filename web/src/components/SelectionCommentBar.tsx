import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { MessageSquarePlus, Plus, Quote, X } from "lucide-react";
import { useI18n } from "../lib/i18n";

export interface DraftSelectionComment {
  id: string;
  quote: string;
  comment: string;
  sourceLabel?: string;
}

const MAX_QUOTE_LEN = 600;

function normalizeSelectedText(raw: string): string {
  const cleaned = raw
    .replace(/\r\n/g, "\n")
    .replace(/\u00a0/g, " ")
    .replace(/[ \t]+\n/g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  if (cleaned.length <= MAX_QUOTE_LEN) return cleaned;
  return `${cleaned.slice(0, MAX_QUOTE_LEN - 1).trimEnd()}…`;
}

function isInsideEditable(node: Node | null): boolean {
  let cur: Node | null = node;
  while (cur) {
    if (cur instanceof HTMLElement) {
      const tag = cur.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || cur.isContentEditable) {
        return true;
      }
    }
    cur = cur.parentNode;
  }
  return false;
}

/**
 * Tracks non-empty text selection strictly within `containerRef` (ignoring inputs/textareas).
 * Works smoothly across iOS Safari, Android Chrome & desktop without fighting native callout menus.
 */
export function useTextSelectionInContainer(
  containerRef: RefObject<HTMLElement | null>,
  enabled = true
): { selectedText: string; clearSelection: () => void } {
  const [selectedText, setSelectedText] = useState("");
  const debounceRef = useRef<number | null>(null);

  const clearSelection = useCallback(() => {
    setSelectedText("");
    try {
      window.getSelection()?.removeAllRanges();
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    if (!enabled) {
      setSelectedText("");
      return;
    }

    const readSelection = () => {
      const root = containerRef.current;
      if (!root) {
        setSelectedText("");
        return;
      }
      const sel = window.getSelection();
      if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
        setSelectedText("");
        return;
      }
      const range = sel.getRangeAt(0);
      const ancestor = range.commonAncestorContainer;
      if (!root.contains(ancestor) || isInsideEditable(ancestor)) {
        setSelectedText("");
        return;
      }
      const text = normalizeSelectedText(sel.toString());
      setSelectedText(text.length >= 2 ? text : "");
    };

    const scheduleRead = () => {
      if (debounceRef.current !== null) window.clearTimeout(debounceRef.current);
      debounceRef.current = window.setTimeout(() => {
        debounceRef.current = null;
        readSelection();
      }, 90);
    };

    const immediateRead = () => {
      if (debounceRef.current !== null) {
        window.clearTimeout(debounceRef.current);
        debounceRef.current = null;
      }
      window.setTimeout(readSelection, 20);
    };

    document.addEventListener("selectionchange", scheduleRead);
    document.addEventListener("touchend", immediateRead, { passive: true });
    document.addEventListener("mouseup", immediateRead);
    return () => {
      if (debounceRef.current !== null) window.clearTimeout(debounceRef.current);
      document.removeEventListener("selectionchange", scheduleRead);
      document.removeEventListener("touchend", immediateRead);
      document.removeEventListener("mouseup", immediateRead);
    };
  }, [containerRef, enabled]);

  return { selectedText, clearSelection };
}

/**
 * Compile pending inline selection comments + optional main composer draft into
 * clean structured Markdown that both Antigravity and Codex parse with pinpoint accuracy.
 */
export function compileMessageWithComments(
  draftText: string,
  comments: readonly DraftSelectionComment[],
  lang: "zh" | "en" = "zh"
): string {
  const cleanDraft = (draftText || "").trim();
  if (!comments || comments.length === 0) return cleanDraft;

  const blocks = comments.map((item, idx) => {
    const quoteLines = item.quote
      .split("\n")
      .map((line) => `> ${line}`)
      .join("\n");
    const header =
      lang === "en"
        ? item.sourceLabel
          ? `Comment ${idx + 1} (from \`${item.sourceLabel}\`):`
          : comments.length > 1
          ? `Comment ${idx + 1}:`
          : ""
        : item.sourceLabel
        ? `批注 ${idx + 1}（来自 \`${item.sourceLabel}\`）：`
        : comments.length > 1
        ? `批注 ${idx + 1}：`
        : "";
    const commentPrefix = lang === "en" ? "Note: " : "评论：";
    const body = `${quoteLines}\n${commentPrefix}${item.comment.trim()}`;
    return header ? `${header}\n${body}` : body;
  });

  const joined = blocks.join("\n\n");
  return cleanDraft ? `${joined}\n\n${cleanDraft}` : joined;
}

interface SelectionActionPillProps {
  selectedText: string;
  onComment: () => void;
  onQuote: () => void;
  onDismiss: () => void;
}

/**
 * Thumb-zone iOS Liquid Glass action strip anchored above the composer (or sheet footer),
 * completely avoiding iOS/Android's native Copy/Lookup callout positioned above the selection.
 */
export function SelectionActionPill({
  selectedText,
  onComment,
  onQuote,
  onDismiss,
}: SelectionActionPillProps) {
  const { t } = useI18n();
  const preview = selectedText.replace(/\s+/g, " ").trim();

  return (
    <AnimatePresence>
      {selectedText && (
        <motion.div
          key="selection-action-pill"
          initial={{ opacity: 0, y: 8, scale: 0.97 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: 6, scale: 0.97 }}
          transition={{ duration: 0.16, ease: "easeOut" }}
          className="mb-2 flex items-center gap-1.5 px-2.5 py-1.5 rounded-[18px] bg-[#E8F2FD]/95 border border-[#0071E3]/24 shadow-[0_6px_18px_rgba(0,113,227,0.12)]"
        >
          <span className="min-w-0 flex-1 text-[12px] text-[#0058B3] font-medium truncate pl-0.5">
            “{preview}”
          </span>
          <button
            type="button"
            onPointerDown={(e) => e.preventDefault()}
            onClick={onQuote}
            className="shrink-0 h-8 px-2.5 rounded-full bg-white/92 border border-[#0071E3]/18 text-[#0058B3] text-[12px] font-semibold inline-flex items-center gap-1 active:scale-[0.95] cursor-pointer touch-manipulation"
          >
            <Quote className="w-3 h-3" />
            {t("sel.quote_btn")}
          </button>
          <button
            type="button"
            onPointerDown={(e) => e.preventDefault()}
            onClick={onComment}
            className="shrink-0 h-8 px-3 rounded-full bg-[#0071E3] text-white text-[12px] font-semibold shadow-[0_3px_10px_rgba(0,113,227,0.28)] inline-flex items-center gap-1 active:scale-[0.95] cursor-pointer touch-manipulation"
          >
            <MessageSquarePlus className="w-3.5 h-3.5" />
            {t("sel.comment_btn")}
          </button>
          <button
            type="button"
            onPointerDown={(e) => e.preventDefault()}
            onClick={onDismiss}
            aria-label={t("sel.clear_aria")}
            className="shrink-0 w-7 h-7 rounded-full text-[#515154] hover:bg-white/70 flex items-center justify-center cursor-pointer touch-manipulation"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

interface PendingCommentsTrayProps {
  comments: DraftSelectionComment[];
  onEdit: (item: DraftSelectionComment) => void;
  onRemove: (id: string) => void;
}

export function PendingCommentsTray({
  comments,
  onEdit,
  onRemove,
}: PendingCommentsTrayProps) {
  const { t } = useI18n();
  if (comments.length === 0) return null;

  return (
    <div className="flex gap-2 overflow-x-auto pb-2 mb-1 no-scrollbar">
      {comments.map((item) => (
        <div
          key={item.id}
          className="relative shrink-0 max-w-[235px] flex items-start gap-2 bg-[#E8F2FD]/85 border border-[#0071E3]/22 rounded-2xl pl-2.5 pr-7 py-2"
        >
          <button
            type="button"
            onClick={() => onEdit(item)}
            className="min-w-0 flex-1 text-left cursor-pointer touch-manipulation"
          >
            <div className="flex items-center gap-1 text-[11px] font-semibold text-[#0058B3] truncate">
              <MessageSquarePlus className="w-3 h-3 shrink-0" />
              <span className="truncate">
                {item.sourceLabel
                  ? `${item.sourceLabel} · ${item.quote.replace(/\s+/g, " ")}`
                  : item.quote.replace(/\s+/g, " ")}
              </span>
            </div>
            <div className="mt-0.5 text-[12px] font-medium text-[#1D1D1F] truncate">
              {item.comment}
            </div>
          </button>
          <button
            type="button"
            onClick={() => onRemove(item.id)}
            aria-label={t("sel.remove_comment_aria")}
            className="absolute right-1.5 top-1.5 w-5 h-5 rounded-full bg-white/95 shadow-xs text-[#515154] flex items-center justify-center cursor-pointer touch-manipulation"
          >
            <X className="w-3 h-3" />
          </button>
        </div>
      ))}
    </div>
  );
}

interface CommentComposerModalProps {
  target: {
    id?: string;
    quote: string;
    initialComment?: string;
    sourceLabel?: string;
  } | null;
  onClose: () => void;
  onConfirm: (commentText: string) => void;
}

/**
 * Lightweight centered iOS Liquid Glass comment sheet positioned strictly within visualViewport
 * so the 16px textarea remains comfortably visible above the mobile software keyboard.
 */
export function CommentComposerModal({
  target,
  onClose,
  onConfirm,
}: CommentComposerModalProps) {
  const { t } = useI18n();
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!target) return;
    setText(target.initialComment || "");
    const timer = window.setTimeout(() => {
      const el = inputRef.current;
      if (el) {
        el.focus();
        const len = el.value.length;
        try {
          el.setSelectionRange(len, len);
        } catch {
          // ignore
        }
      }
    }, 60);
    return () => window.clearTimeout(timer);
  }, [target]);

  function handleSave() {
    const clean = text.trim();
    if (!clean) return;
    onConfirm(clean);
  }

  return (
    <AnimatePresence>
      {target && (
        <motion.div
          key="comment-modal-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          onClick={onClose}
          style={{ top: "var(--vv-top, 0px)", height: "var(--vvh, 100dvh)" }}
          className="fixed left-0 right-0 z-[78] bg-[#0F172A]/30 backdrop-blur-[4px]"
        />
      )}
      {target && (
        <motion.div
          key="comment-modal-card"
          initial={{ opacity: 0, scale: 0.94, y: 12 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.95, y: 10 }}
          transition={{ type: "spring", stiffness: 410, damping: 32 }}
          style={{ top: "var(--vv-top, 0px)", height: "var(--vvh, 100dvh)" }}
          className="fixed left-0 right-0 z-[79] flex items-center justify-center px-4 py-3 pointer-events-none"
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-label={t("sel.modal_title")}
            className="pointer-events-auto w-full max-w-[390px] rounded-[26px] lg-sheet border border-[#0071E3]/22 shadow-[0_20px_56px_rgba(15,23,42,0.24)] p-4 space-y-3"
          >
            <div className="flex items-center justify-between gap-2">
              <div className="min-w-0 flex items-center gap-1.5">
                <MessageSquarePlus className="w-4 h-4 text-[#0071E3] shrink-0" />
                <span className="text-[15px] font-semibold text-[#1D1D1F] truncate">
                  {target.id ? t("sel.modal_edit_title") : t("sel.modal_title")}
                </span>
                {target.sourceLabel && (
                  <span className="shrink-0 max-w-[120px] truncate text-[10.5px] font-medium px-2 py-0.5 rounded-full bg-[#F2F5FA] text-[#515154]">
                    {target.sourceLabel}
                  </span>
                )}
              </div>
              <button
                type="button"
                onClick={onClose}
                aria-label={t("sel.clear_aria")}
                className="w-9 h-9 -mr-1.5 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 cursor-pointer touch-manipulation"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="rounded-2xl bg-[#F2F5FA]/90 border-l-[3px] border-[#0071E3] px-3 py-2 text-[12.5px] text-[#3A3A3C] leading-relaxed max-h-[104px] overflow-y-auto whitespace-pre-wrap break-words">
              {target.quote}
            </div>

            <textarea
              ref={inputRef}
              rows={3}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
                  e.preventDefault();
                  handleSave();
                }
              }}
              placeholder={t("sel.modal_placeholder")}
              className="w-full p-3 rounded-2xl bg-white/95 border border-[#0F172A]/12 text-[16px] leading-snug text-[#1D1D1F] placeholder:text-[#8E8E93] focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/18 resize-none"
            />

            <div className="grid grid-cols-2 gap-2.5">
              <button
                type="button"
                onClick={onClose}
                className="h-11 rounded-full bg-[#F2F5FA] text-[#515154] text-[13.5px] font-semibold active:scale-[0.97] cursor-pointer touch-manipulation"
              >
                {t("sel.modal_cancel")}
              </button>
              <button
                type="button"
                disabled={!text.trim()}
                onClick={handleSave}
                className="h-11 rounded-full bg-[#0071E3] text-white text-[13.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.28)] inline-flex items-center justify-center gap-1 active:scale-[0.97] disabled:opacity-45 cursor-pointer touch-manipulation"
              >
                <Plus className="w-4 h-4" />
                {target.id ? t("sel.modal_update") : t("sel.modal_add")}
              </button>
            </div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
