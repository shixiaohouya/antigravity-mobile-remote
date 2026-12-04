import { useEffect, useRef, useState, type ReactNode } from "react";
import { motion } from "framer-motion";
import { Archive, Pin } from "lucide-react";
import { useI18n } from "../lib/i18n";

interface SwipeableRowProps {
  rowKey: string;
  pinned: boolean;
  isOpen: boolean;
  onOpenChange: (rowKey: string | null) => void;
  onTogglePin: () => void;
  onArchive: () => void;
  roundedClass?: string;
  children: ReactNode;
}

const ACTION_WIDTH = 144; // 72px Pin + 72px Archive
const FULL_ARCHIVE_THRESHOLD = 186;

export function SwipeableRow({
  rowKey,
  pinned,
  isOpen,
  onOpenChange,
  onTogglePin,
  onArchive,
  roundedClass = "",
  children,
}: SwipeableRowProps) {
  const { t } = useI18n();
  const [offsetX, setOffsetX] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [fullArmed, setFullArmed] = useState(false);

  const trackRef = useRef<{
    active: boolean;
    locked: boolean;
    startX: number;
    startY: number;
    baseOffset: number;
    lastOffset: number;
    hapticFired: boolean;
  }>({
    active: false,
    locked: false,
    startX: 0,
    startY: 0,
    baseOffset: 0,
    lastOffset: 0,
    hapticFired: false,
  });

  useEffect(() => {
    if (!dragging) {
      setOffsetX(isOpen ? -ACTION_WIDTH : 0);
      setFullArmed(false);
    }
  }, [isOpen, dragging]);

  function handleTouchStart(e: React.TouchEvent<HTMLDivElement>) {
    if (e.touches.length !== 1) return;
    const t = e.touches[0];
    // Avoid colliding with iOS system left-edge swipe
    if (t.clientX < 18) {
      trackRef.current.active = false;
      return;
    }
    trackRef.current = {
      active: true,
      locked: false,
      startX: t.clientX,
      startY: t.clientY,
      baseOffset: isOpen ? -ACTION_WIDTH : 0,
      lastOffset: isOpen ? -ACTION_WIDTH : 0,
      hapticFired: false,
    };
  }

  function handleTouchMove(e: React.TouchEvent<HTMLDivElement>) {
    const st = trackRef.current;
    if (!st.active || e.touches.length !== 1) return;
    const t = e.touches[0];
    const dx = t.clientX - st.startX;
    const dy = t.clientY - st.startY;

    if (!st.locked) {
      if (Math.abs(dy) > 12 && Math.abs(dy) > Math.abs(dx)) {
        st.active = false;
        return;
      }
      if (Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(dy) * 1.3) {
        st.locked = true;
        setDragging(true);
      } else {
        return;
      }
    }

    const raw = st.baseOffset + dx;
    // Clamp right movement to 0; add gentle resistance past ACTION_WIDTH up to full-archive swipe
    let next = raw;
    if (raw > 0) {
      next = 0;
    } else if (raw < -ACTION_WIDTH) {
      const extra = -raw - ACTION_WIDTH;
      next = -(ACTION_WIDTH + Math.min(110, extra * 0.78));
    }

    st.lastOffset = next;
    setOffsetX(next);

    const armed = -next >= FULL_ARCHIVE_THRESHOLD;
    if (armed && !st.hapticFired) {
      st.hapticFired = true;
      try {
        navigator.vibrate?.(12);
      } catch {
        // ignore unsupported browsers
      }
    } else if (!armed) {
      st.hapticFired = false;
    }
    setFullArmed(armed);
  }

  function handleTouchEnd() {
    const st = trackRef.current;
    if (!st.active || !st.locked) {
      trackRef.current.active = false;
      return;
    }
    const finalX = st.lastOffset;
    trackRef.current.active = false;
    trackRef.current.locked = false;
    setDragging(false);

    if (-finalX >= FULL_ARCHIVE_THRESHOLD) {
      setOffsetX(0);
      setFullArmed(false);
      onOpenChange(null);
      onArchive();
      return;
    }

    if (-finalX >= 56) {
      setOffsetX(-ACTION_WIDTH);
      setFullArmed(false);
      onOpenChange(rowKey);
    } else {
      setOffsetX(0);
      setFullArmed(false);
      if (isOpen) onOpenChange(null);
    }
  }

  const revealActions = offsetX < -4 || isOpen;

  return (
    <motion.div
      layout="position"
      transition={{ type: "spring", stiffness: 420, damping: 34 }}
      className={`relative overflow-hidden ${roundedClass}`}
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={handleTouchEnd}
      onTouchCancel={handleTouchEnd}
    >
      {/* Revealed Right-Side Action Tray */}
      {revealActions && (
        <div
          className={`absolute inset-y-0 right-0 flex items-stretch justify-end select-none ${
            fullArmed ? "left-0 bg-[#E0312B]" : ""
          }`}
        >
          {fullArmed ? (
            <div className="flex-1 flex items-center justify-end pr-6 text-white text-[13px] font-semibold gap-1.5">
              <Archive className="w-4 h-4" />
              {t("swipe.release_archive")}
            </div>
          ) : (
            <>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenChange(null);
                  onTogglePin();
                }}
                className="w-[72px] bg-[#0071E3] text-white flex flex-col items-center justify-center gap-1 text-[11.5px] font-semibold active:brightness-90 cursor-pointer touch-manipulation"
              >
                <Pin className="w-4 h-4" />
                {pinned ? t("swipe.unpin") : t("swipe.pin")}
              </button>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onOpenChange(null);
                  onArchive();
                }}
                className="w-[72px] bg-[#E0312B] text-white flex flex-col items-center justify-center gap-1 text-[11.5px] font-semibold active:brightness-90 cursor-pointer touch-manipulation"
              >
                <Archive className="w-4 h-4" />
                {t("swipe.archive")}
              </button>
            </>
          )}
        </div>
      )}

      {/* Sliding Foreground Row */}
      <div
        onClickCapture={(e) => {
          if (isOpen && Math.abs(offsetX) > 20) {
            e.preventDefault();
            e.stopPropagation();
            onOpenChange(null);
          }
        }}
        style={{
          transform: offsetX !== 0 ? `translate3d(${offsetX}px, 0, 0)` : undefined,
          transition: dragging ? "none" : "transform 220ms cubic-bezier(0.22, 1, 0.36, 1)",
        }}
        className="relative z-10 bg-white/94 will-change-transform"
      >
        {children}
      </div>
    </motion.div>
  );
}
