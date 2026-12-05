import { useEffect, useState } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import { Check, Copy, Eye, FileCode2, FileText, Film, GitBranch, Globe, Image as ImageIcon, Music, X } from "lucide-react";
import type { FilePreviewKind, FilesDiffPayload, ModifiedFile } from "../types";
import { api } from "../lib/api";
import { copyTextReliable } from "../lib/clipboard";
import { classifyFileKind, isTextCopyableKind } from "../lib/fileKinds";
import { useI18n } from "../lib/i18n";

interface FilesSheetProps {
  open: boolean;
  onClose: () => void;
  conversationId: string;
  initialFiles: ModifiedFile[];
  onPreviewFile?: (path: string, name: string, kind: FilePreviewKind) => void;
  onCopyFile?: (path: string, name: string) => Promise<boolean>;
  onToast?: (msg: string) => void;
}

export function FilesSheet({
  open,
  onClose,
  conversationId,
  initialFiles,
  onPreviewFile,
  onCopyFile,
  onToast,
}: FilesSheetProps) {
  const { t } = useI18n();
  const [data, setData] = useState<FilesDiffPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [copiedPath, setCopiedPath] = useState("");
  const [copiedDiff, setCopiedDiff] = useState(false);
  const [detent, setDetent] = useState<"half" | "full">("half");
  const dragControls = useDragControls();

  useEffect(() => {
    if (!open) setDetent("half");
  }, [open]);

  useEffect(() => {
    if (!open || !conversationId) return;
    let active = true;
    setLoading(true);
    api
      .getFilesDiff(conversationId)
      .then((res) => {
        if (active) setData(res);
      })
      .catch(() => {})
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, conversationId]);

  const files = data?.modified_files?.length ? data.modified_files : initialFiles;

  async function handleCopySingleFile(path: string, name: string) {
    if (!onCopyFile) return;
    const ok = await onCopyFile(path, name);
    if (ok) {
      setCopiedPath(path);
      window.setTimeout(() => setCopiedPath(""), 1800);
    }
  }

  async function handleCopyDiff() {
    if (!data?.git?.diff) return;
    const ok = await copyTextReliable(data.git.diff);
    if (ok) {
      setCopiedDiff(true);
      onToast?.(t("files.copied_diff"));
      window.setTimeout(() => setCopiedDiff(false), 1800);
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="files-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          className="fixed inset-0 z-40 bg-[#0F172A]/24 backdrop-blur-[3px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="files-sheet"
          initial={{ y: "100%", height: "64vh" }}
          animate={{ y: 0, height: detent === "full" ? "92vh" : "64vh" }}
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
            className="rounded-t-[28px] border-b border-[#0F172A]/6 touch-none select-none cursor-grab active:cursor-grabbing"
          >
            <button
              type="button"
              onClick={() => setDetent((d) => (d === "full" ? "half" : "full"))}
              aria-label={detent === "full" ? t("sheet.to_half_aria") : t("sheet.to_full_aria")}
              className="w-full flex justify-center pt-2.5 pb-1.5 cursor-pointer"
            >
              <span className="w-10 h-1 rounded-full bg-[#1D1D1F]/22" aria-hidden="true" />
            </button>
            <div className="flex items-center justify-between px-4 pb-2.5">
              <div className="flex items-center gap-2">
                <FileCode2 className="w-4 h-4 text-[#0071E3]" />
                <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
                  {t("files.title", { count: files.length })}
                </h2>
              </div>
              <button
                type="button"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={onClose}
                aria-label={t("files.close_aria")}
                className="w-11 h-11 -mr-2 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 cursor-pointer touch-manipulation"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          <div className="overflow-y-auto px-4 py-3 space-y-3">
            {files.length === 0 ? (
              <div className="text-center py-8 text-[13.5px] text-[#636366]">
                {t("files.empty")}
              </div>
            ) : (
              <div className="bg-white/88 rounded-2xl border border-white/95 shadow-[0_2px_12px_rgba(15,23,42,0.04)] divide-y divide-[#0F172A]/6">
                {files.map((f) => {
                  const kind = classifyFileKind(f.name || f.path);
                  const canCopy = isTextCopyableKind(kind);
                  const previewLabel =
                    kind === "image"
                      ? t("files.preview_image")
                      : kind === "video"
                        ? t("files.preview_video")
                        : kind === "pdf"
                          ? t("files.preview_pdf")
                          : kind === "html"
                            ? t("files.preview_html")
                            : kind === "audio"
                              ? t("files.preview_audio")
                              : t("files.preview");
                  const previewIcon =
                    kind === "image" ? (
                      <ImageIcon className="w-3.5 h-3.5 text-[#0071E3]" />
                    ) : kind === "video" ? (
                      <Film className="w-3.5 h-3.5 text-[#0071E3]" />
                    ) : kind === "pdf" ? (
                      <FileText className="w-3.5 h-3.5 text-[#C42520]" />
                    ) : kind === "html" ? (
                      <Globe className="w-3.5 h-3.5 text-[#0071E3]" />
                    ) : kind === "audio" ? (
                      <Music className="w-3.5 h-3.5 text-[#0071E3]" />
                    ) : (
                      <Eye className="w-3.5 h-3.5 text-[#0071E3]" />
                    );
                  return (
                  <div key={f.path} className="px-3.5 py-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[14px] font-medium text-[#1D1D1F] truncate">
                        {f.name}
                      </span>
                      <span className="text-[11px] font-medium tabular-nums px-2 py-0.5 rounded-full bg-[#E8F2FD] text-[#0058B3] shrink-0">
                        {f.edit_count === 1
                          ? t("files.edit_count_one")
                          : t("files.edit_count", { count: f.edit_count })}
                      </span>
                    </div>
                    <div className="text-[11.5px] text-[#636366] font-mono truncate mt-0.5">
                      {f.path}
                    </div>
                    {(onPreviewFile || (onCopyFile && canCopy)) && (
                      <div className="mt-2 flex items-center gap-2">
                        {onPreviewFile && (
                          <button
                            type="button"
                            onClick={() => onPreviewFile(f.path, f.name, kind)}
                            className="inline-flex items-center gap-1 h-8 px-3 rounded-full bg-[#F2F5FA] hover:bg-[#E8F2FD] text-[12px] font-medium text-[#1D1D1F] active:scale-[0.96] cursor-pointer touch-manipulation"
                          >
                            {previewIcon}
                            {previewLabel}
                          </button>
                        )}
                        {onCopyFile && canCopy && (
                          <button
                            type="button"
                            onClick={() => void handleCopySingleFile(f.path, f.name)}
                            className="inline-flex items-center gap-1 h-8 px-3 rounded-full bg-[#E8F2FD] text-[12px] font-semibold text-[#0058B3] active:scale-[0.96] cursor-pointer touch-manipulation"
                          >
                            {copiedPath === f.path ? (
                              <>
                                <Check className="w-3.5 h-3.5 text-[#1F9D45]" />
                                {t("chat.copied")}
                              </>
                            ) : (
                              <>
                                <Copy className="w-3.5 h-3.5" />
                                {t("doc.copy_all")}
                              </>
                            )}
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                  );
                })}
              </div>
            )}

            {loading && (
              <p className="text-[12.5px] text-[#636366] text-center py-2">
                {t("files.checking_git")}
              </p>
            )}

            {data?.git?.is_git && data.git.diff && (
              <div className="bg-white/88 rounded-2xl border border-white/95 overflow-hidden shadow-[0_2px_12px_rgba(15,23,42,0.04)]">
                <div className="px-3.5 py-2 bg-[#F2F5FA]/80 border-b border-[#0F172A]/6 flex items-center justify-between gap-2 text-[12.5px] font-medium text-[#515154]">
                  <span className="inline-flex items-center gap-1.5">
                    <GitBranch className="w-3.5 h-3.5 text-[#0071E3]" />
                    {t("files.git_diff")}
                    {data.git.diff_truncated && t("files.git_truncated")}
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleCopyDiff()}
                    className="inline-flex items-center gap-1 h-7 px-2.5 rounded-full bg-white text-[11.5px] font-semibold text-[#0058B3] cursor-pointer touch-manipulation"
                  >
                    {copiedDiff ? <Check className="w-3 h-3 text-[#1F9D45]" /> : <Copy className="w-3 h-3" />}
                    {copiedDiff ? t("chat.copied") : t("files.copy")}
                  </button>
                </div>
                <pre className="p-3 text-[11.5px] leading-relaxed font-mono overflow-x-auto bg-[#161920] text-[#EDF1F7] m-0">
                  {data.git.diff}
                </pre>
              </div>
            )}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
