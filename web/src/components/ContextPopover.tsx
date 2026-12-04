import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Minimize2, X } from "lucide-react";
import type { ContextMetrics } from "../types";
import {
  formatCompactTokens,
  formatExactInt,
  formatLimitK,
  prettifyModel,
} from "../lib/format";
import { useI18n } from "../lib/i18n";

interface ContextPopoverProps {
  open: boolean;
  onClose: () => void;
  context: ContextMetrics | null;
  onCompact: () => Promise<void>;
}

export function ContextPopover({
  open,
  onClose,
  context,
  onCompact,
}: ContextPopoverProps) {
  const { t } = useI18n();
  const [confirming, setConfirming] = useState(false);
  const [compacting, setCompacting] = useState(false);

  const usedPct = Math.min(100, Math.max(0, Number(context?.context_used_percent || 0)));
  const cachePct = Math.round(Number(context?.cache_hit_rate || 0));
  const usedDisplay = formatCompactTokens(context?.context_used_tokens || 0);
  const limitDisplay = formatLimitK(context?.context_limit_tokens || 512_000);
  const isHighUsage = usedPct >= 80;

  async function handleCompactClick() {
    if (!confirming) {
      setConfirming(true);
      return;
    }
    setCompacting(true);
    try {
      await onCompact();
      setConfirming(false);
      onClose();
    } finally {
      setCompacting(false);
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="ctx-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={() => {
            setConfirming(false);
            onClose();
          }}
          className="fixed inset-0 z-40 bg-[#0F172A]/20 backdrop-blur-[3px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="ctx-card"
          initial={{ opacity: 0, scale: 0.95, y: 10 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.95, y: 10 }}
          transition={{ type: "spring", stiffness: 340, damping: 28 }}
          className="fixed left-3.5 right-3.5 bottom-[114px] z-50 max-w-md mx-auto rounded-[26px] lg-sheet p-4"
          style={{ marginBottom: "env(safe-area-inset-bottom)" }}
        >
          {/* Header */}
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2 min-w-0">
              <span className="text-[15.5px] font-semibold tracking-tight text-[#1D1D1F]">
                Antigravity
              </span>
              <span className="text-[12px] font-medium px-2.5 py-0.5 rounded-full bg-[#0F172A]/6 text-[#515154] truncate">
                {prettifyModel(context?.model)}
              </span>
            </div>
            <button
              type="button"
              onClick={() => {
                setConfirming(false);
                onClose();
              }}
              aria-label={t("ctx.close_aria")}
              className="w-9 h-9 rounded-full flex items-center justify-center text-[#515154] bg-white/70 hover:bg-white cursor-pointer touch-manipulation"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Context usage surface */}
          <div className="rounded-[20px] bg-white/85 border border-white/95 shadow-[inset_0_1px_0_rgba(255,255,255,0.95)] p-3.5">
            <div className="flex items-center justify-between gap-2 mb-2.5">
              <div className="flex items-center gap-2">
                <span className="text-[13.5px] font-medium text-[#515154]">{t("ctx.title")}</span>
                <span className="text-[12px] font-semibold tabular-nums px-2.5 py-0.5 rounded-full bg-[#E8F2FD] text-[#0058B3]">
                  {t("ctx.cache_pct", { pct: cachePct })}
                </span>
              </div>
              <span className="text-[13px] font-medium tabular-nums text-[#515154]">
                {usedDisplay} / {limitDisplay}
              </span>
            </div>

            {/* Usage progress bar */}
            <div className="flex items-center gap-3 mb-3.5">
              <span className="text-[13px] text-[#515154] shrink-0">{t("ctx.used")}</span>
              <div className="flex-1 h-2 rounded-full bg-[#0F172A]/8 overflow-hidden">
                <div
                  className="h-full rounded-full transition-[width] duration-300"
                  style={{
                    width: `${Math.max(usedPct, 2)}%`,
                    backgroundColor: isHighUsage ? "#E0312B" : "#0071E3",
                  }}
                />
              </div>
              <span
                className={`text-[13.5px] font-semibold tabular-nums shrink-0 ${
                  isHighUsage ? "text-[#C42520]" : "text-[#1D1D1F]"
                }`}
              >
                {Math.round(usedPct)}%
              </span>
            </div>

            {/* 2x2 exact metrics */}
            <div className="grid grid-cols-2 gap-2">
              <div className="rounded-2xl bg-[#F2F5FA]/90 px-3 py-2.5">
                <div className="text-[12px] text-[#515154]">{t("ctx.cache_read")}</div>
                <div className="text-[16px] font-semibold tabular-nums text-[#1D1D1F] mt-0.5">
                  {formatExactInt(context?.cache_read_tokens)}
                </div>
              </div>
              <div className="rounded-2xl bg-[#F2F5FA]/90 px-3 py-2.5">
                <div className="text-[12px] text-[#515154]">{t("ctx.last_input")}</div>
                <div className="text-[16px] font-semibold tabular-nums text-[#1D1D1F] mt-0.5">
                  {formatExactInt(context?.last_input_tokens)}
                </div>
              </div>
              <div className="rounded-2xl bg-[#F2F5FA]/90 px-3 py-2.5">
                <div className="text-[12px] text-[#515154]">{t("ctx.last_output")}</div>
                <div className="text-[16px] font-semibold tabular-nums text-[#1D1D1F] mt-0.5">
                  {formatExactInt(context?.last_output_tokens)}
                </div>
              </div>
              <div className="rounded-2xl bg-[#F2F5FA]/90 px-3 py-2.5">
                <div className="text-[12px] text-[#515154]">{t("ctx.cumulative")}</div>
                <div className="text-[16px] font-semibold tabular-nums text-[#1D1D1F] mt-0.5">
                  {formatExactInt(context?.cumulative_total_tokens)}
                </div>
              </div>
            </div>
          </div>

          {/* Footer action: one-tap /compact */}
          <div className="mt-3 flex items-center justify-between gap-2">
            <span className="text-[12px] text-[#636366] tabular-nums">
              {t("ctx.summary", {
                turns: context?.user_turns || 0,
                calls: context?.model_calls || 0,
              })}
            </span>
            <button
              type="button"
              disabled={compacting}
              onClick={handleCompactClick}
              className={`inline-flex items-center gap-1.5 h-9 px-3.5 rounded-full text-[12.5px] font-medium transition-colors cursor-pointer touch-manipulation ${
                confirming
                  ? "bg-[#0071E3] text-white shadow-[0_4px_12px_rgba(0,113,227,0.28)]"
                  : "bg-white/85 text-[#1D1D1F] border border-[#0F172A]/8 hover:bg-white"
              }`}
            >
              <Minimize2 className="w-3.5 h-3.5" />
              {compacting
                ? t("ctx.compacting")
                : confirming
                ? t("ctx.compact_confirm")
                : t("ctx.compact")}
            </button>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
