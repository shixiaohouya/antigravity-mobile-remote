import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { Bell, Check, ShieldAlert, Trash2, X } from "lucide-react";
import type { AgentNotification, PendingApprovalItem } from "../types";

interface NotificationBellButtonProps {
  notifications: AgentNotification[];
  approvals: PendingApprovalItem[];
  open: boolean;
  onToggle: () => void;
}

/**
 * Header-docked Apple Liquid Glass Notification & Remote Approval Trigger.
 */
export function NotificationBellButton({
  notifications,
  approvals,
  open,
  onToggle,
}: NotificationBellButtonProps) {
  const unreadCount = notifications.filter((n) => !n.read).length;
  const totalBadge = approvals.length + unreadCount;
  const hasApproval = approvals.length > 0;

  if (!open && unreadCount === 0 && approvals.length === 0) {
    return null;
  }

  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label="展开桌面通知与远程审批"
      aria-expanded={open}
      className={`relative shrink-0 h-11 ${
        hasApproval ? "px-3 gap-1.5" : "w-11"
      } rounded-full flex items-center justify-center active:scale-[0.94] transition-transform cursor-pointer touch-manipulation select-none ${
        open
          ? "bg-[#1D1D1F] text-white shadow-[0_6px_16px_rgba(29,29,31,0.22)]"
          : hasApproval
          ? "bg-[#E0312B] text-white shadow-[0_6px_18px_rgba(224,49,43,0.32)]"
          : "lg-pill text-[#1D1D1F]"
      }`}
    >
      {open ? (
        <X className="w-4 h-4" />
      ) : hasApproval ? (
        <>
          <ShieldAlert className="w-4 h-4 animate-pulse" />
          <span className="text-[12.5px] font-semibold">审批</span>
        </>
      ) : (
        <Bell className="w-[18px] h-[18px] text-[#1D1D1F]" />
      )}
      {!open && totalBadge > 0 && (
        <span
          className={`absolute -top-0.5 -right-0.5 min-w-[19px] h-[19px] px-1 rounded-full text-[10.5px] font-bold tabular-nums flex items-center justify-center shadow-[0_2px_6px_rgba(0,0,0,0.18)] ${
            hasApproval ? "bg-[#1D1D1F] text-white" : "bg-[#E0312B] text-white"
          }`}
        >
          {totalBadge > 99 ? "99+" : totalBadge}
        </span>
      )}
    </button>
  );
}

interface FloatingBubbleProps {
  open: boolean;
  onClose: () => void;
  notifications: AgentNotification[];
  approvals: PendingApprovalItem[];
  onOpenConversation: (conversationId: string, notificationId?: string) => void;
  onDecideApproval: (approvalId: string, decision: "allow" | "deny") => Promise<void>;
  onClearNotifications: () => Promise<void>;
}

function formatAgo(unixSec: number): string {
  const diff = Math.max(0, Math.floor(Date.now() / 1000) - unixSec);
  if (diff < 45) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

export function FloatingBubble({
  open,
  onClose,
  notifications,
  approvals,
  onOpenConversation,
  onDecideApproval,
  onClearNotifications,
}: FloatingBubbleProps) {
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [decidingId, setDecidingId] = useState("");

  useEffect(() => {
    if (approvals.length === 0) return;
    const t = window.setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [approvals.length]);

  const unreadNotifications = notifications.filter((n) => !n.read);

  async function handleDecide(id: string, decision: "allow" | "deny") {
    setDecidingId(id);
    try {
      await onDecideApproval(id, decision);
    } finally {
      setDecidingId("");
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="bubble-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.16 }}
          onClick={onClose}
          className="fixed inset-0 z-40 bg-[#0F172A]/20 backdrop-blur-[3px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="bubble-stack"
          initial={{ opacity: 0, y: -10, scale: 0.97 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -8, scale: 0.97 }}
          transition={{ type: "spring", stiffness: 360, damping: 28 }}
          className="fixed right-3 left-3 max-w-sm ml-auto z-50 space-y-2.5 max-h-[70vh] overflow-y-auto no-scrollbar rounded-[26px]"
          style={{
            top: "calc(env(safe-area-inset-top, 0px) + 66px)",
          }}
        >
          {/* Priority 1: Pending Remote Approval Cards */}
          {approvals.map((ap) => {
            const remain = Math.max(0, ap.expires_at - nowSec);
            const busy = decidingId === ap.id;
            return (
              <div
                key={ap.id}
                className="rounded-[24px] lg-sheet border border-[#E0312B]/25 p-3.5"
              >
                <div className="flex items-center justify-between gap-2 mb-1.5">
                  <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-[#C42520]">
                    <ShieldAlert className="w-4 h-4" />
                    高危操作等待手机审批
                  </span>
                  <span className="text-[12px] font-semibold tabular-nums px-2.5 py-0.5 rounded-full bg-[#FDECEB] text-[#C42520]">
                    {remain}s
                  </span>
                </div>
                <div className="text-[12px] text-[#515154] truncate mb-1.5">
                  {ap.project_name ? `${ap.project_name} · ` : ""}
                  {ap.conversation_title}
                </div>
                <div className="rounded-2xl bg-[#161920] text-[#EDF1F7] font-mono text-[12px] p-2.5 leading-relaxed break-all max-h-28 overflow-y-auto">
                  {ap.command_preview || ap.tool_name}
                </div>
                <div className="mt-1.5 text-[11.5px] text-[#636366]">{ap.risk_reason}</div>
                <div className="mt-3 grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleDecide(ap.id, "deny")}
                    className="h-11 rounded-full bg-[#FDECEB] text-[#C42520] text-[13.5px] font-semibold active:scale-[0.98] cursor-pointer touch-manipulation"
                  >
                    拒绝执行
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleDecide(ap.id, "allow")}
                    className="h-11 rounded-full bg-[#0071E3] text-white text-[13.5px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.28)] inline-flex items-center justify-center gap-1 active:scale-[0.98] cursor-pointer touch-manipulation"
                  >
                    <Check className="w-4 h-4" />
                    确认放行
                  </button>
                </div>
              </div>
            );
          })}

          {/* Priority 2: Unread Task Notification Cards ONLY */}
          <div className="rounded-[24px] lg-sheet p-3 space-y-2">
            <div className="flex items-center justify-between gap-2 px-1">
              <span className="text-[13.5px] font-semibold text-[#1D1D1F]">
                未读通知（{unreadNotifications.length}）
              </span>
              <div className="flex items-center gap-1.5">
                {unreadNotifications.length > 0 && (
                  <button
                    type="button"
                    onClick={async () => {
                      await onClearNotifications();
                      onClose();
                    }}
                    className="inline-flex items-center gap-1 h-8 px-2.5 rounded-full bg-white/80 border border-[#0F172A]/8 text-[12px] font-medium text-[#515154] active:scale-[0.96] cursor-pointer touch-manipulation"
                  >
                    <Trash2 className="w-3 h-3" />
                    全部已读
                  </button>
                )}
                <button
                  type="button"
                  onClick={onClose}
                  aria-label="关闭通知面板"
                  className="w-8 h-8 rounded-full bg-white/80 border border-[#0F172A]/8 text-[#515154] flex items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            {unreadNotifications.length === 0 ? (
              <div className="py-5 text-center text-[12.5px] text-[#636366]">
                暂无未读桌面通知
              </div>
            ) : (
              <div className="space-y-2">
                {unreadNotifications.slice(0, 8).map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => {
                      onClose();
                      if (item.conversation_id) {
                        onOpenConversation(item.conversation_id, item.id);
                      }
                    }}
                    className="w-full text-left rounded-2xl bg-white/88 border border-white/95 shadow-[0_2px_10px_rgba(15,23,42,0.04)] px-3.5 py-2.5 active:scale-[0.98] transition-transform cursor-pointer touch-manipulation"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span className="w-2 h-2 rounded-full bg-[#0071E3] shrink-0" />
                        <span className="text-[13.5px] font-semibold text-[#1D1D1F] truncate">
                          {item.project_name || "Antigravity"} · {item.title}
                        </span>
                      </div>
                      <span className="text-[11.5px] tabular-nums text-[#636366] shrink-0">
                        {formatAgo(item.created_at)}
                      </span>
                    </div>
                    <p className="mt-1 text-[12.5px] text-[#515154] line-clamp-2 leading-relaxed">
                      {item.snippet}
                    </p>
                  </button>
                ))}
              </div>
            )}
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
