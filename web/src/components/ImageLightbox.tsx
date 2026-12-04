import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { X } from "lucide-react";
import { useI18n } from "../lib/i18n";

interface ImageLightboxProps {
  url: string;
  onClose: () => void;
}

function getTouchDistance(t1: React.Touch, t2: React.Touch): number {
  const dx = t2.clientX - t1.clientX;
  const dy = t2.clientY - t1.clientY;
  return Math.hypot(dx, dy);
}

export function ImageLightbox({ url, onClose }: ImageLightboxProps) {
  const { t } = useI18n();
  const [scale, setScale] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [dragDismiss, setDragDismiss] = useState({ x: 0, y: 0 });
  const [interacting, setInteracting] = useState(false);

  const gestureRef = useRef<{
    mode: "none" | "pinch" | "pan" | "dismiss";
    startDist: number;
    startScale: number;
    startPanX: number;
    startPanY: number;
    startMidX: number;
    startMidY: number;
    startX: number;
    startY: number;
    startTs: number;
    lastTapTs: number;
  }>({
    mode: "none",
    startDist: 0,
    startScale: 1,
    startPanX: 0,
    startPanY: 0,
    startMidX: 0,
    startMidY: 0,
    startX: 0,
    startY: 0,
    startTs: 0,
    lastTapTs: 0,
  });

  useEffect(() => {
    if (!url) {
      setScale(1);
      setPan({ x: 0, y: 0 });
      setDragDismiss({ x: 0, y: 0 });
      setInteracting(false);
      return;
    }
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [url, onClose]);

  function clampPan(nx: number, ny: number, curScale: number) {
    if (curScale <= 1.02) return { x: 0, y: 0 };
    const maxX = ((curScale - 1) * window.innerWidth) * 0.55;
    const maxY = ((curScale - 1) * window.innerHeight) * 0.55;
    return {
      x: Math.max(-maxX, Math.min(maxX, nx)),
      y: Math.max(-maxY, Math.min(maxY, ny)),
    };
  }

  function handleTouchStart(e: React.TouchEvent<HTMLDivElement>) {
    const g = gestureRef.current;
    if (e.touches.length === 2) {
      const t1 = e.touches[0];
      const t2 = e.touches[1];
      g.mode = "pinch";
      g.startDist = Math.max(1, getTouchDistance(t1, t2));
      g.startScale = scale;
      g.startPanX = pan.x;
      g.startPanY = pan.y;
      g.startMidX = (t1.clientX + t2.clientX) / 2 - window.innerWidth / 2;
      g.startMidY = (t1.clientY + t2.clientY) / 2 - window.innerHeight / 2;
      setDragDismiss({ x: 0, y: 0 });
      setInteracting(true);
      return;
    }

    if (e.touches.length === 1) {
      const t = e.touches[0];
      const now = Date.now();
      // Double-tap toggles 1x <-> 2.2x centered on tap point
      if (now - g.lastTapTs < 280) {
        g.lastTapTs = 0;
        g.mode = "none";
        setInteracting(false);
        if (scale > 1.15) {
          setScale(1);
          setPan({ x: 0, y: 0 });
        } else {
          const nextScale = 2.2;
          const ox = t.clientX - window.innerWidth / 2;
          const oy = t.clientY - window.innerHeight / 2;
          setScale(nextScale);
          setPan(clampPan(-ox * (nextScale - 1) * 0.65, -oy * (nextScale - 1) * 0.65, nextScale));
        }
        return;
      }
      g.lastTapTs = now;
      g.startX = t.clientX;
      g.startY = t.clientY;
      g.startPanX = pan.x;
      g.startPanY = pan.y;
      g.startTs = now;
      g.mode = scale > 1.05 ? "pan" : "dismiss";
      setInteracting(true);
    }
  }

  function handleTouchMove(e: React.TouchEvent<HTMLDivElement>) {
    const g = gestureRef.current;
    if (g.mode === "pinch" && e.touches.length === 2) {
      const t1 = e.touches[0];
      const t2 = e.touches[1];
      const dist = getTouchDistance(t1, t2);
      const rawScale = g.startScale * (dist / g.startDist);
      // Rubber-band resistance below 1.0x and soft cap at 4.5x
      const nextScale =
        rawScale < 1
          ? Math.max(0.62, 1 - (1 - rawScale) * 0.45)
          : Math.min(4.5, rawScale);
      const curMidX = (t1.clientX + t2.clientX) / 2 - window.innerWidth / 2;
      const curMidY = (t1.clientY + t2.clientY) / 2 - window.innerHeight / 2;
      const ratio = nextScale / Math.max(0.1, g.startScale);
      const nx = curMidX - g.startMidX * ratio + g.startPanX * ratio;
      const ny = curMidY - g.startMidY * ratio + g.startPanY * ratio;
      setScale(nextScale);
      setPan(nextScale > 1 ? clampPan(nx, ny, nextScale) : { x: 0, y: 0 });
      return;
    }

    if (e.touches.length === 1) {
      const t = e.touches[0];
      const dx = t.clientX - g.startX;
      const dy = t.clientY - g.startY;
      if (g.mode === "pan") {
        setPan(clampPan(g.startPanX + dx, g.startPanY + dy, scale));
      } else if (g.mode === "dismiss") {
        // Only follow downward drags cleanly; upward drags get light rubber-band damping
        const adjY = dy >= 0 ? dy : dy * 0.25;
        setDragDismiss({ x: dx * 0.32, y: adjY });
      }
    }
  }

  function handleTouchEnd(e: React.TouchEvent<HTMLDivElement>) {
    const g = gestureRef.current;
    if (e.touches.length > 0) return;
    setInteracting(false);

    if (g.mode === "pinch") {
      g.mode = "none";
      if (scale < 1.02) {
        setScale(1);
        setPan({ x: 0, y: 0 });
      }
      return;
    }

    if (g.mode === "dismiss") {
      const dy = dragDismiss.y;
      const dt = Math.max(1, Date.now() - g.startTs);
      const velocity = dy / dt;
      g.mode = "none";
      if (dy > 110 || (dy > 52 && velocity > 0.52)) {
        setDragDismiss({ x: dragDismiss.x, y: window.innerHeight * 0.45 });
        window.setTimeout(() => onClose(), 130);
      } else {
        setDragDismiss({ x: 0, y: 0 });
      }
      return;
    }

    g.mode = "none";
  }

  const dismissProgress = Math.max(0, Math.min(1, dragDismiss.y / 320));
  const backdropAlpha = Math.max(0.14, 0.92 * (1 - dismissProgress * 0.85));
  const dismissScale = 1 - dismissProgress * 0.2;
  const effectiveScale = scale * dismissScale;
  const tx = pan.x + dragDismiss.x;
  const ty = pan.y + dragDismiss.y;

  return (
    <AnimatePresence>
      {url && (
        <motion.div
          key="agy-image-lightbox"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          onClick={() => {
            if (scale <= 1.05 && Math.abs(dragDismiss.y) < 6) onClose();
          }}
          onTouchStart={handleTouchStart}
          onTouchMove={handleTouchMove}
          onTouchEnd={handleTouchEnd}
          onTouchCancel={handleTouchEnd}
          style={{ backgroundColor: `rgba(8, 10, 14, ${backdropAlpha.toFixed(3)})` }}
          className="fixed inset-0 z-[70] flex items-center justify-center p-3 touch-none select-none overflow-hidden"
        >
          {/* Floating controls fade out while dragging to dismiss */}
          <div
            style={{ opacity: Math.max(0, 1 - dismissProgress * 2.4) }}
            className="fixed top-0 inset-x-0 z-10 flex items-center justify-between px-4 safe-top pointer-events-none"
          >
            <div className="h-9 px-3 rounded-full bg-white/14 backdrop-blur-md border border-white/18 text-white/90 text-[12px] font-medium tabular-nums flex items-center">
              {scale > 1.05 ? `${scale.toFixed(1)}×` : t("lightbox.hint")}
            </div>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onClose();
              }}
              aria-label={t("lightbox.close_aria")}
              className="pointer-events-auto w-11 h-11 rounded-full bg-white/16 backdrop-blur-md border border-white/25 text-white flex items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation"
            >
              <X className="w-5 h-5" />
            </button>
          </div>

          <motion.div
            initial={{ scale: 0.9, opacity: 0.6 }}
            animate={{ scale: 1, opacity: 1 }}
            exit={{ scale: 0.88, opacity: 0 }}
            transition={{ type: "spring", stiffness: 360, damping: 32 }}
            className="w-full h-full flex items-center justify-center pointer-events-none"
          >
            <img
              src={url}
              alt={t("lightbox.alt")}
              onClick={(e) => e.stopPropagation()}
              draggable={false}
              style={{
                transform: `translate3d(${tx}px, ${ty}px, 0) scale(${effectiveScale})`,
                transition: interacting
                  ? "none"
                  : "transform 240ms cubic-bezier(0.22, 1, 0.36, 1)",
              }}
              className="pointer-events-auto max-w-full max-h-full object-contain rounded-xl will-change-transform"
            />
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
