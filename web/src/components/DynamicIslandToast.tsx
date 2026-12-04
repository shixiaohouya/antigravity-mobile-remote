import { AnimatePresence, motion } from "framer-motion";
import { AlertCircle, CheckCircle2, RefreshCw, Sparkles, Wifi } from "lucide-react";

interface DynamicIslandToastProps {
  message: string;
}

type Tone = "success" | "warning" | "error" | "info";

function detectTone(msg: string): Tone {
  if (
    /失败|错误|拒绝|无法|无效|过期|未获得|未送达|超过|failed|error|denied|unable|invalid|expired|not granted|not delivered|not supported|canceled|cancelled/i.test(
      msg
    )
  ) {
    return "error";
  }
  if (
    /重连|断连|断开|切换中|reconnecting|disconnected|switching|offline/i.test(msg) ||
    (/网络|network/i.test(msg) && !/恢复|restored|reconnected/i.test(msg))
  ) {
    return "warning";
  }
  if (
    /成功|已复制|已开启|已关闭|已保存|已同步|已放行|已允许|已送达|已置顶|已取消|已标为|已归档|已全部|恢复|已创建|已在电脑|已切换|已发出|已上传|已向桌面端|success|copied|enabled|disabled|saved|synced|allowed|delivered|pinned|unpinned|starred|removed star|archived|marked|restored|created|uploaded|sent|switched/i.test(
      msg
    )
  ) {
    return "success";
  }
  return "info";
}

export function DynamicIslandToast({ message }: DynamicIslandToastProps) {
  const tone = message ? detectTone(message) : "info";

  return (
    <AnimatePresence>
      {message && (
        <motion.div
          key="agy-dynamic-island"
          initial={{ opacity: 0, y: -22, scaleX: 0.72, scaleY: 0.84 }}
          animate={{ opacity: 1, y: 0, scaleX: 1, scaleY: 1 }}
          exit={{ opacity: 0, y: -16, scaleX: 0.78, scaleY: 0.86 }}
          transition={{ type: "spring", stiffness: 460, damping: 30, mass: 0.85 }}
          className="fixed top-2 inset-x-0 z-[75] flex justify-center pointer-events-none safe-top px-4"
        >
          <div className="max-w-[min(86vw,340px)] inline-flex items-center gap-2 pl-3 pr-4 py-2 rounded-full bg-[#111318]/92 backdrop-blur-2xl border border-white/14 text-white text-[13px] font-medium shadow-[0_14px_34px_rgba(15,23,42,0.28),inset_0_1px_0_rgba(255,255,255,0.16)]">
            {tone === "success" && (
              <CheckCircle2 className="w-4 h-4 text-[#34D399] shrink-0" />
            )}
            {tone === "error" && (
              <AlertCircle className="w-4 h-4 text-[#FB7185] shrink-0" />
            )}
            {tone === "warning" && (
              <Wifi className="w-4 h-4 text-[#FBBF24] shrink-0 animate-pulse" />
            )}
            {tone === "info" &&
              (/刷新|拉取|同步|更新|refreshing|fetching|syncing|updating|reloading|uploading/i.test(
                message
              ) ? (
                <RefreshCw className="w-3.5 h-3.5 text-[#38BDF8] shrink-0 animate-spin" />
              ) : (
                <Sparkles className="w-3.5 h-3.5 text-[#38BDF8] shrink-0" />
              ))}
            <span className="truncate leading-snug">{message}</span>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
