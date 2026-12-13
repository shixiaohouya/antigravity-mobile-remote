import { AnimatePresence, motion } from "framer-motion";
import { Bell, Trash2, X } from "lucide-react";
import type { AgentNotification } from "../types";
import { translate, useI18n, type Lang } from "../lib/i18n";

interface NotificationBellButtonProps {
  notifications: AgentNotification[];
  open: boolean;
  onToggle: () => void;
}

/**
 * Header-docked Apple Liquid Glass Unread Notification Bell (strictly task notifications only;
 * permission approvals are shown independently via centered ApprovalModal).
 */
export function NotificationBellButton({
  notifications,
  open,
  onToggle,
}: NotificationBellButtonProps) {
  const { t } = useI18n();
  const unreadCount = notifications.filter((n) => !n.read).length;

  if (!open && unreadCount === 0) {
    return null;
  }

  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={t("notif.bell_aria")}
      aria-expanded={open}
      className={`relative shrink-0 h-11 w-11 rounded-full flex items-center justify-center active:scale-[0.94] transition-transform cursor-pointer touch-manipulation select-none ${
        open
          ? "bg-[#1D1D1F] text-white shadow-[0_6px_16px_rgba(29,29,31,0.22)]"
          : "lg-pill text-[#1D1D1F]"
      }`}
    >
      {open ? <X className="w-4 h-4" /> : <Bell className="w-[18px] h-[18px] text-[#1D1D1F]" />}
      {!open && unreadCount > 0 && (
        <span className="absolute -top-0.5 -right-0.5 min-w-[19px] h-[19px] px-1 rounded-full bg-[#E0312B] text-white text-[10.5px] font-bold tabular-nums flex items-center justify-center shadow-[0_2px_6px_rgba(0,0,0,0.18)]">
          {unreadCount > 99 ? "99+" : unreadCount}
        </span>
      )}
    </button>
  );
}

interface FloatingBubbleProps {
  open: boolean;
  onClose: () => void;
  notifications: AgentNotification[];
  onOpenConversation: (conversationId: string, notificationId?: string) => void;
  onClearNotifications: () => Promise<void>;
}

function formatAgo(unixSec: number, lang: Lang): string {
  const diff = Math.max(0, Math.floor(Date.now() / 1000) - unixSec);
  if (diff < 45) return translate("time.just_now", undefined, lang);
  if (diff < 3600) return translate("time.mins_ago", { n: Math.floor(diff / 60) }, lang);
  if (diff < 86400) return translate("time.hours_ago", { n: Math.floor(diff / 3600) }, lang);
  return translate("time.days_ago", { n: Math.floor(diff / 86400) }, lang);
}

export function FloatingBubble({
  open,
  onClose,
  notifications,
  onOpenConversation,
  onClearNotifications,
}: FloatingBubbleProps) {
  const { lang, t } = useI18n();
  const unreadNotifications = notifications.filter((n) => !n.read);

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
          {/* Unread Task Notification Cards ONLY */}
          <div className="rounded-[24px] lg-sheet p-3 space-y-2">
            <div className="flex items-center justify-between gap-2 px-1">
              <span className="text-[13.5px] font-semibold text-[#1D1D1F]">
                {t("notif.title", { count: unreadNotifications.length })}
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
                    {t("notif.clear_all")}
                  </button>
                )}
                <button
                  type="button"
                  onClick={onClose}
                  aria-label={t("notif.close_aria")}
                  className="w-8 h-8 rounded-full bg-white/80 border border-[#0F172A]/8 text-[#515154] flex items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            {unreadNotifications.length === 0 ? (
              <div className="py-5 text-center text-[12.5px] text-[#636366]">
                {t("notif.empty")}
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
                        <span
                          className={`w-2 h-2 rounded-full shrink-0 ${
                            item.kind === "task_error" ? "bg-[#E0312B]" : "bg-[#1F9D45]"
                          }`}
                        />
                        {item.engine === "codex" && (
                          <span className="shrink-0 text-[10px] font-semibold px-1.5 py-[1px] rounded-full bg-[#1D1D1F] text-white leading-tight">
                            Codex
                          </span>
                        )}
                        <span className="text-[13.5px] font-semibold text-[#1D1D1F] truncate">
                          {item.project_name || (item.engine === "codex" ? "Codex" : "Antigravity")} · {item.title}
                        </span>
                      </div>
                      <span className="text-[11.5px] tabular-nums text-[#636366] shrink-0">
                        {formatAgo(item.created_at, lang)}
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
