import { useEffect, useState } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import { Check, Cpu, X } from "lucide-react";
import type { ModelItem } from "../types";
import { prettifyModel } from "../lib/format";
import { useI18n } from "../lib/i18n";

interface ModelPickerSheetProps {
  open: boolean;
  engine?: "antigravity" | "codex";
  models: ModelItem[];
  loading: boolean;
  activeModelId: string;
  pendingModelId: string;
  activeEffort?: string;
  activeApprovalPolicy?: string;
  onSelectEffort?: (effort: string) => void;
  onSelectApprovalPolicy?: (policy: string) => void;
  onClose: () => void;
  onSelect: (model: ModelItem) => void;
}

export function ModelPickerSheet({
  open,
  engine = "antigravity",
  models,
  loading,
  activeModelId,
  pendingModelId,
  activeEffort = "",
  activeApprovalPolicy = "",
  onSelectEffort,
  onSelectApprovalPolicy,
  onClose,
  onSelect,
}: ModelPickerSheetProps) {
  const { t } = useI18n();
  const dragControls = useDragControls();
  const [detent, setDetent] = useState<"half" | "full">("half");

  useEffect(() => {
    if (!open) setDetent("half");
  }, [open]);

  const effectiveSelected = pendingModelId || activeModelId;
  const isCodex = engine === "codex";
  const selectedModelObj = models.find((m) => m.id === effectiveSelected) || models[0];
  const effortOptions = selectedModelObj?.supported_efforts?.length
    ? selectedModelObj.supported_efforts
    : ["low", "medium", "high", "xhigh"];
  const approvalOptions: { value: string; label: string }[] = [
    { value: "", label: t("codex.approval_default") },
    { value: "on-request", label: t("codex.approval_on_request") },
    { value: "untrusted", label: t("codex.approval_untrusted") },
    { value: "never", label: t("codex.approval_never") },
  ];

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="modelpicker-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          className="fixed inset-0 z-50 bg-[#0F172A]/26 backdrop-blur-[4px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="modelpicker-sheet"
          initial={{ y: "100%", height: "62vh" }}
          animate={{ y: 0, height: detent === "full" ? "88vh" : "62vh" }}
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
                <Cpu className="w-4 h-4 text-[#0071E3] shrink-0" />
                <div className="min-w-0">
                  <h2 className="text-[15.5px] font-semibold text-[#1D1D1F] truncate">
                    {t("model_picker.title")}
                  </h2>
                  <div className="text-[11.5px] text-[#636366] truncate">
                    {t("model_picker.subtitle")}
                  </div>
                </div>
              </div>
              <button
                type="button"
                onPointerDown={(e) => e.stopPropagation()}
                onClick={onClose}
                aria-label={t("model_picker.close_aria")}
                className="w-10 h-10 -mr-1.5 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 active:scale-[0.95] cursor-pointer touch-manipulation"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
          </div>

          <div className="flex-1 overflow-y-auto px-4 py-3 space-y-3">
            {isCodex && (onSelectEffort || onSelectApprovalPolicy) && (
              <div className="bg-white/90 rounded-[22px] border border-white/95 shadow-[0_2px_12px_rgba(15,23,42,0.04)] p-3.5 space-y-3">
                {onSelectEffort && (
                  <div className="space-y-1.5">
                    <div className="text-[12px] font-semibold text-[#515154]">
                      {t("codex.effort_label")}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {effortOptions.map((eff) => {
                        const chosen = (activeEffort || selectedModelObj?.default_effort || "medium") === eff;
                        return (
                          <button
                            key={eff}
                            type="button"
                            onClick={() => onSelectEffort(eff)}
                            className={`h-8 px-3 rounded-full text-[12px] font-semibold transition-colors cursor-pointer touch-manipulation ${
                              chosen
                                ? "bg-[#0071E3] text-white shadow-[0_3px_10px_rgba(0,113,227,0.24)]"
                                : "bg-[#F2F5FA] text-[#515154] hover:bg-[#E8F2FD]"
                            }`}
                          >
                            {eff}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
                {onSelectApprovalPolicy && (
                  <div className="space-y-1.5 pt-2 border-t border-[#0F172A]/6">
                    <div className="text-[12px] font-semibold text-[#515154]">
                      {t("codex.approval_label")}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {approvalOptions.map((opt) => {
                        const chosen = (activeApprovalPolicy || "") === opt.value;
                        return (
                          <button
                            key={opt.value || "default"}
                            type="button"
                            onClick={() => onSelectApprovalPolicy(opt.value)}
                            className={`h-8 px-3 rounded-full text-[12px] font-semibold transition-colors cursor-pointer touch-manipulation ${
                              chosen
                                ? "bg-[#1D1D1F] text-white shadow-[0_3px_10px_rgba(15,23,42,0.18)]"
                                : "bg-[#F2F5FA] text-[#515154] hover:bg-[#E8F2FD]"
                            }`}
                          >
                            {opt.label}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
            {loading && models.length === 0 ? (
              <div className="py-10 text-center text-[13.5px] text-[#636366]">
                {t("model_picker.loading")}
              </div>
            ) : models.length === 0 ? (
              <div className="py-10 text-center text-[13.5px] text-[#636366]">
                {t("model_picker.empty")}
              </div>
            ) : (
              <div className="bg-white/90 rounded-[22px] border border-white/95 shadow-[0_2px_12px_rgba(15,23,42,0.04)] divide-y divide-[#0F172A]/6 overflow-hidden">
                {models.map((m) => {
                  const isSelected = effectiveSelected === m.id;
                  const isActiveNow = activeModelId === m.id;
                  const isPendingSwitch = pendingModelId === m.id && pendingModelId !== activeModelId;
                  return (
                    <button
                      key={m.id}
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      onClick={() => onSelect(m)}
                      className={`w-full min-h-[48px] px-4 py-2.5 flex items-center justify-between gap-3 text-left transition-[background-color,transform] active:scale-[0.99] cursor-pointer touch-manipulation ${
                        isSelected ? "bg-[#E8F2FD]/70" : "hover:bg-[#F2F5FA]/70"
                      }`}
                    >
                      <div className="min-w-0">
                        <div
                          className={`text-[14px] font-semibold truncate ${
                            isSelected ? "text-[#0058B3]" : "text-[#1D1D1F]"
                          }`}
                        >
                          {m.label || prettifyModel(m.id)}
                        </div>
                        <div className="text-[11px] font-mono text-[#636366] truncate">
                          {m.id}
                        </div>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        {isPendingSwitch && (
                          <span className="text-[10.5px] font-semibold px-2 py-0.5 rounded-full bg-[#0071E3] text-white">
                            {t("model_picker.next_badge")}
                          </span>
                        )}
                        {isActiveNow && !isPendingSwitch && (
                          <span className="text-[10.5px] font-semibold px-2 py-0.5 rounded-full bg-[#E8F2FD] text-[#0058B3]">
                            {t("model_picker.current_badge")}
                          </span>
                        )}
                        {isSelected && <Check className="w-4 h-4 text-[#0071E3]" />}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
