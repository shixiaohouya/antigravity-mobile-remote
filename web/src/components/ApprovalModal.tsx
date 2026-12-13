import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Check, ShieldAlert, X } from "lucide-react";
import type { PendingApprovalItem } from "../types";
import { localizeRiskReason, translate, useI18n, type Lang } from "../lib/i18n";

interface ApprovalModalProps {
  approvals: PendingApprovalItem[];
  onDecide: (approvalId: string, decision: "allow" | "deny") => Promise<void>;
}

function mapToolPermissionLabel(toolName: string, lang: Lang): string {
  const key = (toolName || "").trim().toLowerCase();
  if (key === "run_command" || key === "bash" || key === "shell" || key.includes("命令执行")) {
    return translate("approval.type_shell", undefined, lang);
  }
  if (key === "write_file" || key === "edit_file" || key.includes("文件修改")) {
    return translate("approval.type_write", undefined, lang);
  }
  if (key === "delete_file") {
    return translate("approval.type_delete", undefined, lang);
  }
  if (key.startsWith("browser")) {
    return translate("approval.type_browser", undefined, lang);
  }
  return translate("approval.type_sensitive", undefined, lang);
}

/**
 * Standalone centered iOS Liquid Glass permission approval modal.
 * Completely decoupled from the notification bell drawer: pops directly in the center
 * of the visible viewport (even above the iOS keyboard while typing) and vanishes
 * automatically as soon as the user taps Allow or Deny.
 */
export function ApprovalModal({ approvals, onDecide }: ApprovalModalProps) {
  const { lang, t } = useI18n();
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [decidingId, setDecidingId] = useState("");

  const current = approvals[0] || null;

  useEffect(() => {
    if (!current) return;
    setNowSec(Math.floor(Date.now() / 1000));
    const tmr = window.setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(tmr);
  }, [current?.id]);

  async function handleChoice(decision: "allow" | "deny") {
    if (!current || decidingId) return;
    setDecidingId(current.id);
    try {
      await onDecide(current.id, decision);
    } finally {
      setDecidingId("");
    }
  }

  const remain = current ? Math.max(0, current.expires_at - nowSec) : 0;
  const projectLabel = current?.project_name?.trim() || t("approval.default_project");
  const permissionType = mapToolPermissionLabel(current?.tool_name || "", lang);
  const permissionDetail =
    localizeRiskReason(current?.risk_reason, lang) || permissionType;
  const busy = Boolean(current && decidingId === current.id);

  return (
    <AnimatePresence>
      {current && (
        <motion.div
          key="approval-modal-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          onPointerDown={(e) => e.preventDefault()}
          style={{ top: "var(--vv-top, 0px)", height: "var(--vvh, 100dvh)" }}
          className="fixed left-0 right-0 z-[84] bg-[#0F172A]/34 backdrop-blur-[5px]"
        />
      )}
      {current && (
        <motion.div
          key={`approval-modal-card-${current.id}`}
          initial={{ opacity: 0, scale: 0.92, y: 12 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.94, y: 8 }}
          transition={{ type: "spring", stiffness: 420, damping: 32 }}
          style={{ top: "var(--vv-top, 0px)", height: "var(--vvh, 100dvh)" }}
          className="fixed left-0 right-0 z-[85] flex items-center justify-center px-5 pointer-events-none"
        >
          <div
            role="alertdialog"
            aria-modal="true"
            aria-label={t("approval.title")}
            onPointerDown={(e) => e.preventDefault()}
            className="pointer-events-auto w-full max-w-[348px] rounded-[28px] lg-sheet border border-[#E0312B]/24 p-4.5 shadow-[0_24px_64px_rgba(15,23,42,0.28)] space-y-3"
          >
            {/* Header Row */}
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[#C42520]">
                <ShieldAlert className="w-4 h-4 shrink-0" />
                {t("approval.title")}
                {current.engine === "codex" && (
                  <span className="text-[10.5px] font-semibold px-1.5 py-0.5 rounded-full bg-[#1D1D1F] text-white">
                    Codex
                  </span>
                )}
              </span>
              <div className="flex items-center gap-1.5 shrink-0">
                {approvals.length > 1 && (
                  <span className="text-[11px] font-semibold tabular-nums px-2 py-0.5 rounded-full bg-[#F2F5FA] text-[#515154]">
                    1 / {approvals.length}
                  </span>
                )}
                <span className="text-[12px] font-semibold tabular-nums px-2.5 py-0.5 rounded-full bg-[#FDECEB] text-[#C42520]">
                  {t("approval.seconds", { sec: remain })}
                </span>
              </div>
            </div>

            {/* Clear Bilingual Project + Permission Summary */}
            <div className="rounded-[20px] bg-white/88 border border-[#0F172A]/8 px-3.5 py-3 space-y-1.5">
              <div className="text-[15px] font-semibold text-[#1D1D1F] leading-snug">
                {t("approval.request_headline", {
                  project: projectLabel,
                  type: permissionType,
                })}
              </div>
              <div className="text-[13px] font-medium text-[#C42520] leading-snug">
                {t("approval.detail_prefix")}{permissionDetail}
              </div>
              {current.conversation_title && current.conversation_title !== projectLabel && (
                <div className="text-[11.5px] text-[#636366] truncate">
                  {t("approval.conv_prefix")}{current.conversation_title}
                </div>
              )}
            </div>

            {/* Exact Command Detail */}
            {current.command_preview && (
              <div className="rounded-2xl bg-[#161920] text-[#EDF1F7] font-mono text-[12px] px-3 py-2.5 leading-relaxed break-all max-h-24 overflow-y-auto">
                {current.command_preview}
              </div>
            )}

            {/* Instant Allow / Deny Actions */}
            <div className="grid grid-cols-2 gap-2.5 pt-0.5">
              <button
                type="button"
                disabled={busy}
                onPointerDown={(e) => e.preventDefault()}
                onClick={() => handleChoice("deny")}
                className="h-11 rounded-full bg-[#FDECEB] text-[#C42520] text-[14px] font-semibold inline-flex items-center justify-center gap-1 active:scale-[0.97] disabled:opacity-50 cursor-pointer touch-manipulation"
              >
                <X className="w-4 h-4" />
                {t("approval.deny")}
              </button>
              <button
                type="button"
                disabled={busy}
                onPointerDown={(e) => e.preventDefault()}
                onClick={() => handleChoice("allow")}
                className="h-11 rounded-full bg-[#0071E3] text-white text-[14px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.30)] inline-flex items-center justify-center gap-1 active:scale-[0.97] disabled:opacity-50 cursor-pointer touch-manipulation"
              >
                <Check className="w-4 h-4" />
                {busy ? t("approval.busy") : t("approval.allow")}
              </button>
            </div>
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
