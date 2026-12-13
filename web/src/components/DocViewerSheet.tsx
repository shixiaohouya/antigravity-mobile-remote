import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import { Check, Code2, Copy, FileText, X } from "lucide-react";
import type { DocumentContentPayload } from "../types";
import { api, ApiError } from "../lib/api";
import { copyTextReliable } from "../lib/clipboard";
import { formatBytes } from "../lib/format";
import { renderSafeMarkdown } from "../lib/markdown";
import { useI18n } from "../lib/i18n";
import {
  SelectionActionPill,
  useTextSelectionInContainer,
} from "./SelectionCommentBar";

interface DocViewerSheetProps {
  open: boolean;
  path: string;
  title?: string;
  conversationId?: string;
  projectId?: string;
  onClose: () => void;
  onCommentSelection?: (quote: string, sourceLabel: string) => void;
  onQuoteSelection?: (quote: string, sourceLabel: string) => void;
  onToast: (msg: string) => void;
}

export function DocViewerSheet({
  open,
  path,
  title,
  conversationId,
  projectId,
  onClose,
  onCommentSelection,
  onQuoteSelection,
  onToast,
}: DocViewerSheetProps) {
  const { lang, t } = useI18n();
  const [doc, setDoc] = useState<DocumentContentPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [rawMode, setRawMode] = useState(false);
  const [copied, setCopied] = useState(false);
  const [detent, setDetent] = useState<"half" | "full">("half");
  const contentRef = useRef<HTMLDivElement>(null);
  const dragControls = useDragControls();
  const { selectedText, clearSelection } = useTextSelectionInContainer(
    contentRef,
    open && Boolean(doc) && !loading && !error && Boolean(onCommentSelection || onQuoteSelection)
  );

  useEffect(() => {
    if (!open) setDetent("half");
  }, [open]);

  useEffect(() => {
    if (!open || !path) return;
    let active = true;
    setLoading(true);
    setError("");
    setDoc(null);
    setRawMode(false);
    api
      .getDocumentContent({ path, conversation_id: conversationId, project_id: projectId })
      .then((res) => {
        if (active) {
          setDoc(res);
          setRawMode(!res.is_markdown);
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setError(err instanceof ApiError ? err.message : t("doc.read_failed"));
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, path, conversationId, projectId]);

  const renderedHtml = useMemo(() => {
    if (!doc || rawMode || !doc.is_markdown) return "";
    return renderSafeMarkdown(doc.content, lang);
  }, [doc, rawMode, lang]);

  async function handleCopyAll() {
    if (!doc?.content) return;
    const ok = await copyTextReliable(doc.content);
    if (ok) {
      setCopied(true);
      onToast(t("chat.copy_doc_ok", { label: doc.name }));
      window.setTimeout(() => setCopied(false), 1800);
    } else {
      onToast(t("doc.copy_fail"));
    }
  }

  const displayName = doc?.name || title || path.split("/").pop() || t("doc.default_title");

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="docviewer-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          className="fixed inset-0 z-50 bg-[#0F172A]/28 backdrop-blur-[4px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="docviewer-sheet"
          initial={{ y: "100%", height: "72vh" }}
          animate={{ y: 0, height: detent === "full" ? "93vh" : "72vh" }}
          exit={{ y: "100%" }}
          transition={{ type: "spring", stiffness: 340, damping: 32 }}
          drag="y"
          dragControls={dragControls}
          dragListener={false}
          dragConstraints={{ top: 0, bottom: 0 }}
          dragElastic={{ top: 0.22, bottom: 0.35 }}
          onDragEnd={(_, info) => {
            if (info.offset.y < -55 || info.velocity.y < -350) {
              setDetent("full");
              return;
            }
            if (detent === "full") {
              if (info.offset.y > 220 || info.velocity.y > 620) onClose();
              else if (info.offset.y > 65 || info.velocity.y > 300) setDetent("half");
            } else if (info.offset.y > 90 || info.velocity.y > 420) {
              onClose();
            }
          }}
          className="fixed inset-x-0 bottom-0 z-50 flex flex-col rounded-t-[28px] lg-sheet safe-bottom"
        >
          <div
            onPointerDown={(e) => dragControls.start(e)}
            className="shrink-0 rounded-t-[28px] border-b border-[#0F172A]/8 touch-none select-none cursor-grab active:cursor-grabbing"
          >
            <button
              type="button"
              onClick={() => setDetent((d) => (d === "full" ? "half" : "full"))}
              aria-label={detent === "full" ? t("sheet.to_half_aria") : t("sheet.to_full_aria")}
              className="w-full flex justify-center pt-2.5 pb-1.5 cursor-pointer"
            >
              <span className="w-10 h-1 rounded-full bg-[#1D1D1F]/22" aria-hidden="true" />
            </button>
            <div className="flex items-center justify-between gap-2 px-4 pb-2.5">
              <div className="min-w-0 flex items-center gap-2">
                <FileText className="w-4 h-4 text-[#0071E3] shrink-0" />
                <div className="min-w-0">
                  <h2 className="text-[15.5px] font-semibold text-[#1D1D1F] truncate">
                    {displayName}
                  </h2>
                  {doc && (
                    <div className="text-[11px] text-[#636366] tabular-nums">
                      {formatBytes(doc.size_bytes)}
                      {doc.truncated ? t("doc.truncated") : ""}
                    </div>
                  )}
                </div>
              </div>

              <div
                className="flex items-center gap-1.5 shrink-0"
                onPointerDown={(e) => e.stopPropagation()}
              >
                {doc?.is_markdown && (
                  <button
                    type="button"
                    onClick={() => setRawMode((v) => !v)}
                    aria-label={rawMode ? t("doc.switch_formatted_aria") : t("doc.switch_raw_aria")}
                    className={`inline-flex items-center gap-1 h-9 px-2.5 rounded-full text-[12px] font-medium cursor-pointer touch-manipulation ${
                      rawMode
                        ? "bg-[#1D1D1F] text-white"
                        : "bg-white/85 border border-[#0F172A]/8 text-[#515154]"
                    }`}
                  >
                    <Code2 className="w-3.5 h-3.5" />
                    {rawMode ? t("doc.formatted") : t("doc.raw")}
                  </button>
                )}
                <button
                  type="button"
                  disabled={!doc?.content}
                  onClick={handleCopyAll}
                  className="inline-flex items-center gap-1.5 h-9 px-3.5 rounded-full bg-[#0071E3] disabled:opacity-45 text-white text-[12.5px] font-semibold shadow-[0_4px_12px_rgba(0,113,227,0.28)] active:scale-[0.96] cursor-pointer touch-manipulation"
                >
                  {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                  {copied ? t("chat.copied") : t("doc.copy_all")}
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  aria-label={t("doc.close_aria")}
                  className="w-10 h-10 -mr-1.5 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 cursor-pointer touch-manipulation"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>

          <div ref={contentRef} className="flex-1 overflow-y-auto px-4 py-3.5 select-text">
            {loading && (
              <div className="py-12 text-center text-[13.5px] text-[#636366]">
                {t("doc.loading")}
              </div>
            )}
            {error && (
              <div className="p-4 rounded-2xl bg-[#FDECEB] text-[#C42520] text-[13.5px] leading-relaxed">
                {error}
              </div>
            )}
            {doc && !loading && !error && (
              <div className="bg-white/92 rounded-[22px] border border-white/95 shadow-[0_4px_20px_rgba(15,23,42,0.05)] p-4">
                {rawMode || !doc.is_markdown ? (
                  <pre className="m-0 whitespace-pre-wrap break-words font-mono text-[12.5px] leading-relaxed text-[#1D1D1F]">
                    {doc.content}
                  </pre>
                ) : (
                  <div
                    className="agy-prose"
                    dangerouslySetInnerHTML={{ __html: renderedHtml }}
                  />
                )}
              </div>
            )}
          </div>

          {(onCommentSelection || onQuoteSelection) && selectedText && (
            <div className="shrink-0 px-3.5 pt-2 pb-1 border-t border-[#0F172A]/8 bg-white/75 backdrop-blur-md">
              <SelectionActionPill
                selectedText={selectedText}
                onComment={() => {
                  const picked = selectedText;
                  clearSelection();
                  onCommentSelection?.(picked, displayName);
                }}
                onQuote={() => {
                  const picked = selectedText;
                  clearSelection();
                  onQuoteSelection?.(picked, displayName);
                  onClose();
                }}
                onDismiss={clearSelection}
              />
            </div>
          )}
        </motion.div>
      )}
    </AnimatePresence>
  );
}
