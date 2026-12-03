import { useEffect, useState } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import { FileCode2, GitBranch, X } from "lucide-react";
import type { FilesDiffPayload, ModifiedFile } from "../types";
import { api } from "../lib/api";

interface FilesSheetProps {
  open: boolean;
  onClose: () => void;
  conversationId: string;
  initialFiles: ModifiedFile[];
}

export function FilesSheet({
  open,
  onClose,
  conversationId,
  initialFiles,
}: FilesSheetProps) {
  const [data, setData] = useState<FilesDiffPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const dragControls = useDragControls();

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
          initial={{ y: "100%" }}
          animate={{ y: 0 }}
          exit={{ y: "100%" }}
          transition={{ type: "spring", stiffness: 340, damping: 30 }}
          drag="y"
          dragControls={dragControls}
          dragListener={false}
          dragConstraints={{ top: 0 }}
          dragElastic={{ top: 0, bottom: 0.35 }}
          onDragEnd={(_, info) => {
            if (info.offset.y > 90 || info.velocity.y > 450) onClose();
          }}
          className="fixed inset-x-0 bottom-0 z-50 max-h-[82vh] flex flex-col rounded-t-[28px] lg-sheet safe-bottom"
        >
          <div
            onPointerDown={(e) => dragControls.start(e)}
            className="rounded-t-[28px] border-b border-[#0F172A]/6 touch-none select-none cursor-grab active:cursor-grabbing"
          >
            <div className="flex justify-center pt-2.5 pb-1">
              <span className="w-10 h-1 rounded-full bg-[#1D1D1F]/20" aria-hidden="true" />
            </div>
            <div className="flex items-center justify-between px-4 pb-2.5">
              <div className="flex items-center gap-2">
                <FileCode2 className="w-4 h-4 text-[#0071E3]" />
                <h2 className="text-[16px] font-semibold text-[#1D1D1F]">
                  文件改动（{files.length}）
                </h2>
              </div>
              <button
                type="button"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={onClose}
                aria-label="关闭文件改动"
                className="w-11 h-11 -mr-2 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 cursor-pointer touch-manipulation"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          <div className="overflow-y-auto px-4 py-3 space-y-3">
            {files.length === 0 ? (
              <div className="text-center py-8 text-[13.5px] text-[#636366]">
                本会话暂未记录文件写入或编辑操作
              </div>
            ) : (
              <div className="bg-white/88 rounded-2xl border border-white/95 shadow-[0_2px_12px_rgba(15,23,42,0.04)] divide-y divide-[#0F172A]/6">
                {files.map((f) => (
                  <div key={f.path} className="px-3.5 py-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[14px] font-medium text-[#1D1D1F] truncate">
                        {f.name}
                      </span>
                      <span className="text-[11.5px] font-medium tabular-nums px-2.5 py-0.5 rounded-full bg-[#E8F2FD] text-[#0058B3] shrink-0">
                        {f.edit_count} 次修改
                      </span>
                    </div>
                    <div className="text-[11.5px] text-[#636366] font-mono truncate mt-0.5">
                      {f.path}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {loading && (
              <p className="text-[12.5px] text-[#636366] text-center py-2">正在检查 Git 差异…</p>
            )}

            {data?.git?.is_git && data.git.diff && (
              <div className="bg-white/88 rounded-2xl border border-white/95 overflow-hidden shadow-[0_2px_12px_rgba(15,23,42,0.04)]">
                <div className="px-3.5 py-2 bg-[#F2F5FA]/80 border-b border-[#0F172A]/6 flex items-center gap-1.5 text-[12.5px] font-medium text-[#515154]">
                  <GitBranch className="w-3.5 h-3.5 text-[#0071E3]" />
                  Git 工作区差异
                  {data.git.diff_truncated && "（已截断前 32KB）"}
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
