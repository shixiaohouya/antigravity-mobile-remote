import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { useI18n } from "../lib/i18n";

export interface LightboxImageItem {
  url: string;
  label?: string;
}

interface ImageLightboxProps {
  items: LightboxImageItem[];
  initialIndex: number;
  open: boolean;
  onClose: () => void;
}

const SLIDE_GAP = 20;

function getTouchDistance(t1: React.Touch, t2: React.Touch): number {
  const dx = t2.clientX - t1.clientX;
  const dy = t2.clientY - t1.clientY;
  return Math.hypot(dx, dy);
}

export function ImageLightbox({ items, initialIndex, open, onClose }: ImageLightboxProps) {
  const { t } = useI18n();
  const [currentIndex, setCurrentIndex] = useState(0);
  const [scale, setScale] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [dragDismiss, setDragDismiss] = useState({ x: 0, y: 0 });
  const [swipeX, setSwipeX] = useState(0);
  const [swipeAnimating, setSwipeAnimating] = useState(false);
  const [interacting, setInteracting] = useState(false);
  const [viewportWidth, setViewportWidth] = useState(() =>
    typeof window !== "undefined" ? window.innerWidth : 390
  );

  const swipeTimerRef = useRef<number | null>(null);
  const suppressBackdropClickRef = useRef(false);

  const gestureRef = useRef<{
    mode: "none" | "pending" | "pinch" | "pan" | "swipe" | "dismiss";
    startDist: number;
    startScale: number;
    startPanX: number;
    startPanY: number;
    startMidX: number;
    startMidY: number;
    startX: number;
    startY: number;
    lastX: number;
    lastTs: number;
    velocityX: number;
    startTs: number;
    lastTapTs: number;
    moved: boolean;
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
    lastX: 0,
    lastTs: 0,
    velocityX: 0,
    startTs: 0,
    lastTapTs: 0,
    moved: false,
  });

  const clearSwipeTimer = useCallback(() => {
    if (swipeTimerRef.current !== null) {
      window.clearTimeout(swipeTimerRef.current);
      swipeTimerRef.current = null;
    }
  }, []);

  // Sync active index & reset transforms whenever lightbox opens or target changes
  useEffect(() => {
    clearSwipeTimer();
    if (!open || items.length === 0) {
      setScale(1);
      setPan({ x: 0, y: 0 });
      setDragDismiss({ x: 0, y: 0 });
      setSwipeX(0);
      setSwipeAnimating(false);
      setInteracting(false);
      return;
    }
    const safeIdx = Math.max(0, Math.min(items.length - 1, initialIndex));
    setCurrentIndex(safeIdx);
    setScale(1);
    setPan({ x: 0, y: 0 });
    setDragDismiss({ x: 0, y: 0 });
    setSwipeX(0);
    setSwipeAnimating(false);
    setInteracting(false);
  }, [open, initialIndex, items, clearSwipeTimer]);

  // Track viewport width for exact 1-page slide stride
  useEffect(() => {
    if (!open) return;
    const onResize = () => setViewportWidth(window.innerWidth);
    onResize();
    window.addEventListener("resize", onResize);
    window.addEventListener("orientationchange", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      window.removeEventListener("orientationchange", onResize);
    };
  }, [open]);

  // Preload adjacent images for 0ms swipe transitions
  useEffect(() => {
    if (!open || items.length <= 1) return;
    const neighbors = [items[currentIndex - 1], items[currentIndex + 1]].filter(Boolean);
    const preloads: HTMLImageElement[] = [];
    for (const item of neighbors) {
      const img = new Image();
      img.src = item.url;
      preloads.push(img);
    }
    return () => {
      for (const img of preloads) {
        img.src = "";
      }
    };
  }, [open, items, currentIndex]);

  useEffect(() => () => clearSwipeTimer(), [clearSwipeTimer]);

  const stride = Math.max(240, viewportWidth) + SLIDE_GAP;

  const commitSlideStep = useCallback(
    (delta: -1 | 1) => {
      const nextIdx = currentIndex + delta;
      if (nextIdx < 0 || nextIdx >= items.length || swipeAnimating) return;
      clearSwipeTimer();
      setSwipeAnimating(true);
      setInteracting(false);
      setSwipeX(delta > 0 ? -stride : stride);
      swipeTimerRef.current = window.setTimeout(() => {
        swipeTimerRef.current = null;
        setCurrentIndex(nextIdx);
        setScale(1);
        setPan({ x: 0, y: 0 });
        setDragDismiss({ x: 0, y: 0 });
        setSwipeX(0);
        setSwipeAnimating(false);
      }, 220);
    },
    [currentIndex, items.length, swipeAnimating, stride, clearSwipeTimer]
  );

  // Keyboard navigation (Escape / ArrowLeft / ArrowRight)
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onClose();
      } else if (e.key === "ArrowLeft" && scale <= 1.05) {
        e.preventDefault();
        commitSlideStep(-1);
      } else if (e.key === "ArrowRight" && scale <= 1.05) {
        e.preventDefault();
        commitSlideStep(1);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, scale, onClose, commitSlideStep]);

  function clampPan(nx: number, ny: number, curScale: number) {
    if (curScale <= 1.02) return { x: 0, y: 0 };
    const maxX = (curScale - 1) * window.innerWidth * 0.55;
    const maxY = (curScale - 1) * window.innerHeight * 0.55;
    return {
      x: Math.max(-maxX, Math.min(maxX, nx)),
      y: Math.max(-maxY, Math.min(maxY, ny)),
    };
  }

  function handleTouchStart(e: React.TouchEvent<HTMLDivElement>) {
    if (swipeAnimating) return;
    const g = gestureRef.current;
    g.moved = false;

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
      setSwipeX(0);
      setInteracting(true);
      suppressBackdropClickRef.current = true;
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
        setSwipeX(0);
        suppressBackdropClickRef.current = true;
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
      g.lastX = t.clientX;
      g.lastTs = now;
      g.velocityX = 0;
      g.startPanX = pan.x;
      g.startPanY = pan.y;
      g.startTs = now;
      g.mode = scale > 1.05 ? "pan" : "pending";
      setInteracting(true);
    }
  }

  function handleTouchMove(e: React.TouchEvent<HTMLDivElement>) {
    if (swipeAnimating) return;
    const g = gestureRef.current;

    if (g.mode === "pinch" && e.touches.length === 2) {
      g.moved = true;
      const t1 = e.touches[0];
      const t2 = e.touches[1];
      const dist = getTouchDistance(t1, t2);
      const rawScale = g.startScale * (dist / g.startDist);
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
      const now = Date.now();

      if (g.mode === "pending") {
        if (Math.hypot(dx, dy) < 8) return;
        g.moved = true;
        suppressBackdropClickRef.current = true;
        // Direction lock: horizontal swipe switches photos when gallery has >=2 images
        if (items.length > 1 && Math.abs(dx) > Math.abs(dy) * 1.08) {
          g.mode = "swipe";
        } else {
          g.mode = "dismiss";
        }
      }

      if (g.mode === "pan") {
        g.moved = true;
        suppressBackdropClickRef.current = true;
        setPan(clampPan(g.startPanX + dx, g.startPanY + dy, scale));
      } else if (g.mode === "swipe") {
        g.moved = true;
        const dt = Math.max(1, now - g.lastTs);
        const instVelX = (t.clientX - g.lastX) / dt;
        g.velocityX = g.velocityX * 0.35 + instVelX * 0.65;
        g.lastX = t.clientX;
        g.lastTs = now;

        const atFirst = currentIndex === 0 && dx > 0;
        const atLast = currentIndex === items.length - 1 && dx < 0;
        const adjX = atFirst || atLast ? dx * 0.28 : dx;
        setSwipeX(adjX);
      } else if (g.mode === "dismiss") {
        g.moved = true;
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

    if (g.mode === "swipe") {
      g.mode = "none";
      const threshold = Math.min(88, viewportWidth * 0.22);
      const goNext =
        currentIndex < items.length - 1 &&
        (swipeX < -threshold || (swipeX < -28 && g.velocityX < -0.32));
      const goPrev =
        currentIndex > 0 && (swipeX > threshold || (swipeX > 28 && g.velocityX > 0.32));
      if (goNext) {
        commitSlideStep(1);
      } else if (goPrev) {
        commitSlideStep(-1);
      } else {
        setSwipeX(0);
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

  const hasItems = open && items.length > 0;
  const safeIndex = hasItems ? Math.max(0, Math.min(items.length - 1, currentIndex)) : 0;
  const activeItem = hasItems ? items[safeIndex] : null;
  const prevItem = hasItems && safeIndex > 0 ? items[safeIndex - 1] : null;
  const nextItem = hasItems && safeIndex < items.length - 1 ? items[safeIndex + 1] : null;
  const multi = items.length > 1;

  const dismissProgress = Math.max(0, Math.min(1, dragDismiss.y / 320));
  const backdropAlpha = Math.max(0.14, 0.92 * (1 - dismissProgress * 0.85));
  const dismissScale = 1 - dismissProgress * 0.2;
  const effectiveScale = scale * dismissScale;
  const tx = pan.x + dragDismiss.x + swipeX;
  const ty = pan.y + dragDismiss.y;
  const chromeOpacity = Math.max(0, 1 - dismissProgress * 2.4);
  const slideTransition = interacting
    ? "none"
    : "transform 220ms cubic-bezier(0.22, 1, 0.36, 1)";

  return (
    <AnimatePresence>
      {hasItems && activeItem && (
        <motion.div
          key="agy-image-lightbox"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          onClick={() => {
            if (suppressBackdropClickRef.current) {
              suppressBackdropClickRef.current = false;
              return;
            }
            if (scale <= 1.05 && Math.abs(dragDismiss.y) < 6 && Math.abs(swipeX) < 6) {
              onClose();
            }
          }}
          onTouchStart={handleTouchStart}
          onTouchMove={handleTouchMove}
          onTouchEnd={handleTouchEnd}
          onTouchCancel={handleTouchEnd}
          style={{ backgroundColor: `rgba(8, 10, 14, ${backdropAlpha.toFixed(3)})` }}
          className="fixed inset-0 z-[70] flex items-center justify-center p-3 touch-none select-none overflow-hidden"
        >
          {/* Top floating controls */}
          <div
            style={{ opacity: chromeOpacity }}
            className="fixed top-0 inset-x-0 z-20 flex items-center justify-between gap-2 px-4 safe-top pointer-events-none"
          >
            <div className="h-9 max-w-[75%] px-3 rounded-full bg-white/14 backdrop-blur-md border border-white/18 text-white/92 text-[12px] font-medium tabular-nums flex items-center gap-1.5 min-w-0">
              {scale > 1.05 ? (
                <span>{scale.toFixed(1)}×</span>
              ) : multi ? (
                <>
                  <span className="font-semibold shrink-0">
                    {safeIndex + 1} / {items.length}
                  </span>
                  {activeItem.label && (
                    <span className="text-white/70 truncate">· {activeItem.label}</span>
                  )}
                </>
              ) : (
                <span className="truncate">{activeItem.label || t("lightbox.hint")}</span>
              )}
            </div>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onClose();
              }}
              aria-label={t("lightbox.close_aria")}
              className="pointer-events-auto w-11 h-11 rounded-full bg-white/16 backdrop-blur-md border border-white/25 text-white flex items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation shrink-0"
            >
              <X className="w-5 h-5" />
            </button>
          </div>

          {/* 3-slot horizontal carousel viewport (prev / active / next) */}
          <motion.div
            initial={{ scale: 0.92, opacity: 0.6 }}
            animate={{ scale: 1, opacity: 1 }}
            exit={{ scale: 0.88, opacity: 0 }}
            transition={{ type: "spring", stiffness: 360, damping: 32 }}
            className="relative w-full h-full flex items-center justify-center pointer-events-none"
          >
            {prevItem && scale <= 1.05 && (
              <div
                style={{
                  transform: `translate3d(${swipeX - stride}px, 0, 0)`,
                  transition: slideTransition,
                }}
                className="absolute inset-0 flex items-center justify-center will-change-transform"
              >
                <img
                  src={prevItem.url}
                  alt={prevItem.label || t("lightbox.alt")}
                  draggable={false}
                  className="max-w-full max-h-full object-contain rounded-xl"
                />
              </div>
            )}

            <img
              key={activeItem.url}
              src={activeItem.url}
              alt={activeItem.label || t("lightbox.alt")}
              onClick={(e) => e.stopPropagation()}
              draggable={false}
              style={{
                transform: `translate3d(${tx}px, ${ty}px, 0) scale(${effectiveScale})`,
                transition: slideTransition,
              }}
              className="pointer-events-auto max-w-full max-h-full object-contain rounded-xl will-change-transform"
            />

            {nextItem && scale <= 1.05 && (
              <div
                style={{
                  transform: `translate3d(${swipeX + stride}px, 0, 0)`,
                  transition: slideTransition,
                }}
                className="absolute inset-0 flex items-center justify-center will-change-transform"
              >
                <img
                  src={nextItem.url}
                  alt={nextItem.label || t("lightbox.alt")}
                  draggable={false}
                  className="max-w-full max-h-full object-contain rounded-xl"
                />
              </div>
            )}
          </motion.div>

          {/* Left / Right tap arrows for quick switching (visible when unzoomed on multi-image galleries) */}
          {multi && scale <= 1.05 && (
            <>
              {prevItem && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    commitSlideStep(-1);
                  }}
                  aria-label={t("lightbox.prev_aria")}
                  style={{ opacity: chromeOpacity }}
                  className="hidden sm:flex fixed left-4 top-1/2 -translate-y-1/2 z-20 w-11 h-11 rounded-full bg-white/14 backdrop-blur-md border border-white/22 text-white items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation"
                >
                  <ChevronLeft className="w-5 h-5" />
                </button>
              )}
              {nextItem && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    commitSlideStep(1);
                  }}
                  aria-label={t("lightbox.next_aria")}
                  style={{ opacity: chromeOpacity }}
                  className="hidden sm:flex fixed right-4 top-1/2 -translate-y-1/2 z-20 w-11 h-11 rounded-full bg-white/14 backdrop-blur-md border border-white/22 text-white items-center justify-center active:scale-[0.94] cursor-pointer touch-manipulation"
                >
                  <ChevronRight className="w-5 h-5" />
                </button>
              )}
            </>
          )}

          {/* Bottom pagination dots or swipe hint */}
          {multi && scale <= 1.05 && (
            <div
              style={{ opacity: chromeOpacity }}
              className="fixed bottom-0 inset-x-0 z-20 flex flex-col items-center gap-2 pb-5 safe-bottom pointer-events-none"
            >
              {items.length <= 9 ? (
                <div className="pointer-events-auto inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-white/12 backdrop-blur-md border border-white/16">
                  {items.map((it, idx) => {
                    const active = idx === safeIndex;
                    return (
                      <button
                        key={`${it.url}-${idx}`}
                        type="button"
                        aria-label={`${idx + 1} / ${items.length}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          if (idx === safeIndex || swipeAnimating) return;
                          setCurrentIndex(idx);
                          setScale(1);
                          setPan({ x: 0, y: 0 });
                          setSwipeX(0);
                        }}
                        className={`h-1.5 rounded-full transition-all duration-200 cursor-pointer ${
                          active ? "w-4 bg-white" : "w-1.5 bg-white/42"
                        }`}
                      />
                    );
                  })}
                </div>
              ) : (
                <div className="h-7 px-3 rounded-full bg-white/12 backdrop-blur-md border border-white/16 text-white/85 text-[11.5px] font-medium flex items-center">
                  {t("lightbox.swipe_hint")}
                </div>
              )}
            </div>
          )}
        </motion.div>
      )}
    </AnimatePresence>
  );
}
