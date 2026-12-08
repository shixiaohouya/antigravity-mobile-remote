import { useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion, useDragControls } from "framer-motion";
import {
  Check,
  Code2,
  Copy,
  Download,
  ExternalLink,
  Eye,
  FileText,
  Film,
  Globe,
  Music,
  Paperclip,
  Play,
  RefreshCw,
  X,
  Zap,
} from "lucide-react";
import type { DocumentContentPayload, FileInfoPayload, FilePreviewKind } from "../types";
import { api, ApiError } from "../lib/api";
import { copyTextReliable } from "../lib/clipboard";
import { classifyFileKind } from "../lib/fileKinds";
import { formatBytes } from "../lib/format";
import { useI18n } from "../lib/i18n";

interface MediaPreviewSheetProps {
  open: boolean;
  path: string;
  title?: string;
  initialKind?: FilePreviewKind;
  conversationId?: string;
  projectId?: string;
  onClose: () => void;
  onOpenLightbox?: (
    url: string,
    gallery?: { items: { url: string; label?: string }[]; index: number }
  ) => void;
  onToast: (msg: string) => void;
}

interface LazyPdfPageProps {
  page: number;
  total: number;
  src: string;
  zoomSrc: string;
  onOpenPage?: (page: number, zoomSrc: string) => void;
}

function LazyPdfPage({ page, total, src, zoomSrc, onOpenPage }: LazyPdfPageProps) {
  const { t } = useI18n();
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [shouldLoad, setShouldLoad] = useState(page <= 2);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState(false);
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    setLoaded(false);
    setFailed(false);
    setRetryCount(0);
    setShouldLoad(page <= 2);
  }, [src, page]);

  useEffect(() => {
    if (shouldLoad) return;
    const node = hostRef.current;
    if (!node || typeof IntersectionObserver === "undefined") {
      setShouldLoad(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setShouldLoad(true);
          observer.disconnect();
        }
      },
      { rootMargin: "700px 0px" }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [shouldLoad]);

  const effectiveSrc = retryCount > 0 ? `${src}&r=${retryCount}` : src;

  return (
    <div
      ref={hostRef}
      className="relative rounded-[18px] overflow-hidden bg-white border border-[#0F172A]/8 shadow-[0_6px_22px_rgba(15,23,42,0.06)]"
    >
      <div className="flex items-center justify-between px-3 py-1.5 bg-[#F6F8FC] border-b border-[#0F172A]/6 text-[11px] font-medium text-[#636366] tabular-nums">
        <span>{t("media.pdf_page_badge", { page, total })}</span>
        {loaded && onOpenPage && (
          <span className="text-[#0071E3]">{t("media.pdf_tap_zoom")}</span>
        )}
      </div>

      {!shouldLoad || (!loaded && !failed) ? (
        <div className="w-full aspect-[1/1.414] agy-skeleton flex items-center justify-center px-4 text-center">
          <span className="text-[12.5px] font-medium text-[#636366] bg-white/80 px-3 py-1 rounded-full border border-white">
            {t("media.pdf_page_loading", { page })}
          </span>
        </div>
      ) : null}

      {failed ? (
        <div className="w-full py-12 px-4 flex flex-col items-center justify-center gap-2.5 bg-[#FAFBFD]">
          <p className="text-[13px] text-[#636366]">{t("media.pdf_page_retry")}</p>
          <button
            type="button"
            onClick={() => {
              setFailed(false);
              setLoaded(false);
              setRetryCount((n) => n + 1);
            }}
            className="inline-flex items-center gap-1.5 h-9 px-3.5 rounded-full bg-[#E8F2FD] text-[#0058B3] text-[12.5px] font-semibold active:scale-[0.97] cursor-pointer touch-manipulation"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            {t("media.pdf_page_retry")}
          </button>
        </div>
      ) : null}

      {shouldLoad && !failed ? (
        <button
          type="button"
          onClick={() => onOpenPage?.(page, zoomSrc)}
          className={`block w-full p-0 border-0 bg-white cursor-zoom-in touch-manipulation ${
            loaded ? "block" : "sr-only"
          }`}
          aria-label={t("media.pdf_page_badge", { page, total })}
        >
          <img
            src={effectiveSrc}
            alt={t("media.pdf_page_badge", { page, total })}
            decoding="async"
            onLoad={() => setLoaded(true)}
            onError={() => setFailed(true)}
            className="block w-full h-auto select-none"
          />
        </button>
      ) : null}
    </div>
  );
}

function detectNativeHlsSupport(): boolean {
  if (typeof document === "undefined") return false;
  try {
    const el = document.createElement("video");
    return Boolean(
      el.canPlayType("application/vnd.apple.mpegurl") ||
        el.canPlayType("application/x-mpegURL")
    );
  } catch {
    return false;
  }
}

interface ManagedVideoPlayerProps {
  src: string;
  poster?: string;
  tryAutoPlay: boolean;
  preload: "auto" | "metadata";
  videoRef: React.MutableRefObject<HTMLVideoElement | null>;
  pendingSeekRef: React.MutableRefObject<number | null>;
  onError: () => void;
}

/**
 * Isolated video element whose unmount effect synchronously clears `src` and calls `load()`
 * so iOS AVFoundation immediately aborts background HLS `.ts` / HTTP 206 downloads instead of
 * leaving zombie streams saturating the Cloudflare tunnel.
 */
function ManagedVideoPlayer({
  src,
  poster,
  tryAutoPlay,
  preload,
  videoRef,
  pendingSeekRef,
  onError,
}: ManagedVideoPlayerProps) {
  const { t } = useI18n();
  const elRef = useRef<HTMLVideoElement | null>(null);
  const [buffering, setBuffering] = useState(true);
  const [tapToPlay, setTapToPlay] = useState(false);

  useEffect(() => {
    const vid = elRef.current;
    videoRef.current = vid;
    if (!vid) return;

    setBuffering(true);
    setTapToPlay(false);

    if (tryAutoPlay) {
      try {
        vid.load();
        const playPromise = vid.play();
        if (playPromise && typeof playPromise.catch === "function") {
          playPromise.catch(() => {
            // iOS Safari blocks unmuted programmatic autoplay after async fetch:
            // immediately expose a 1-tap play button instead of looking stuck.
            setBuffering(false);
            setTapToPlay(true);
          });
        }
      } catch {
        setBuffering(false);
        setTapToPlay(true);
      }
    } else {
      setBuffering(false);
    }

    return () => {
      if (videoRef.current === vid) {
        videoRef.current = null;
      }
      try {
        vid.pause();
        vid.removeAttribute("src");
        vid.load();
      } catch {
        // ignore
      }
    };
  }, [src, tryAutoPlay, videoRef]);

  function handleTapPlay() {
    const vid = elRef.current;
    if (!vid) return;
    setTapToPlay(false);
    setBuffering(true);
    const p = vid.play();
    if (p && typeof p.catch === "function") {
      p.catch(() => {
        setBuffering(false);
        setTapToPlay(true);
      });
    }
  }

  return (
    <div className="relative rounded-[22px] overflow-hidden bg-[#0D1017] shadow-[0_10px_30px_rgba(15,23,42,0.18)] border border-white/70">
      <video
        ref={elRef}
        src={src}
        poster={poster || undefined}
        controls
        playsInline
        preload={preload}
        onLoadedMetadata={(e) => {
          const seekTo = pendingSeekRef.current;
          if (seekTo !== null) {
            pendingSeekRef.current = null;
            try {
              e.currentTarget.currentTime = seekTo;
            } catch {
              // ignore if live EVENT duration hasn't reached seekTo yet
            }
          }
        }}
        onLoadedData={() => setBuffering(false)}
        onCanPlay={() => setBuffering(false)}
        onPlaying={() => {
          setBuffering(false);
          setTapToPlay(false);
        }}
        onWaiting={() => {
          if (!tapToPlay) setBuffering(true);
        }}
        onPause={() => setBuffering(false)}
        onError={() => {
          setBuffering(false);
          onError();
        }}
        className="w-full max-h-[64vh] min-h-[210px] bg-black block"
      />

      {buffering && !tapToPlay && (
        <div className="pointer-events-none absolute top-3 right-3 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-black/62 backdrop-blur-md text-white text-[12px] font-medium">
          <Zap className="w-3.5 h-3.5 text-[#5AC8FA] animate-pulse" />
          {t("media.video_buffering")}
        </div>
      )}

      {tapToPlay && (
        <button
          type="button"
          onClick={handleTapPlay}
          aria-label={t("media.video_tap_play")}
          className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black/26 cursor-pointer touch-manipulation"
        >
          <span className="w-14 h-14 rounded-full bg-black/62 backdrop-blur-md border border-white/35 text-white flex items-center justify-center shadow-[0_8px_24px_rgba(0,0,0,0.35)] active:scale-[0.94] transition-transform">
            <Play className="w-6 h-6 ml-0.5 fill-current" />
          </span>
          <span className="px-3 py-1 rounded-full bg-black/58 backdrop-blur-md text-white text-[12px] font-medium">
            {t("media.video_tap_play")}
          </span>
        </button>
      )}
    </div>
  );
}

export function MediaPreviewSheet({
  open,
  path,
  title,
  initialKind,
  conversationId,
  projectId,
  onClose,
  onOpenLightbox,
  onToast,
}: MediaPreviewSheetProps) {
  const { t } = useI18n();
  const dragControls = useDragControls();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const pendingSeekRef = useRef<number | null>(null);
  const nativeHlsSupported = useMemo(() => detectNativeHlsSupport(), []);

  const guessedKind: FilePreviewKind = useMemo(
    () => initialKind || classifyFileKind(path),
    [initialKind, path]
  );

  const [info, setInfo] = useState<FileInfoPayload | null>(null);
  const [loadedPath, setLoadedPath] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [htmlMode, setHtmlMode] = useState<"preview" | "source">("preview");
  const [htmlUrl, setHtmlUrl] = useState("");
  const [nativeUrl, setNativeUrl] = useState("");
  const [sourceDoc, setSourceDoc] = useState<DocumentContentPayload | null>(null);
  const [sourceLoading, setSourceLoading] = useState(false);
  const [copiedSource, setCopiedSource] = useState(false);
  const [videoError, setVideoError] = useState(false);
  const [videoRetryNonce, setVideoRetryNonce] = useState(0);
  const [videoQuality, setVideoQuality] = useState<"smooth" | "original">("original");
  const [hlsUrl, setHlsUrl] = useState("");
  const [hlsStatus, setHlsStatus] = useState<"idle" | "preparing" | "transcoding" | "ready" | "error">("idle");
  const [hlsError, setHlsError] = useState("");
  const [hlsRuntimeFailed, setHlsRuntimeFailed] = useState(false);

  const isCurrentPathLoaded = Boolean(open && path && !loading && loadedPath === path && info);
  const effectiveKind: FilePreviewKind = (isCurrentPathLoaded ? info?.kind : undefined) || guessedKind;
  const defaultDetent =
    effectiveKind === "pdf" || effectiveKind === "html" ? "full" : "half";
  const [detent, setDetent] = useState<"half" | "full">(defaultDetent);

  useEffect(() => {
    if (!open) {
      const vid = videoRef.current;
      if (vid) {
        try {
          vid.pause();
          vid.removeAttribute("src");
          vid.load();
        } catch {
          // ignore
        }
      }
      // Clear stale media state immediately on close so opening the next item never renders Frame-0
      // with the previous item's HLS URL or falls back to a raw 300MB MP4 stream.
      setInfo(null);
      setLoadedPath("");
      setLoading(false);
      setError("");
      setHtmlUrl("");
      setNativeUrl("");
      setSourceDoc(null);
      setHlsUrl("");
      setHlsStatus("idle");
      setHlsError("");
      setHlsRuntimeFailed(false);
      setVideoError(false);
      return;
    }
    setDetent(guessedKind === "pdf" || guessedKind === "html" ? "full" : "half");
  }, [open, guessedKind]);

  useEffect(() => {
    return () => {
      const vid = videoRef.current;
      if (vid) {
        try {
          vid.pause();
          vid.removeAttribute("src");
          vid.load();
        } catch {
          // ignore
        }
      }
    };
  }, []);

  useEffect(() => {
    if (!open || !path) return;
    let active = true;
    setLoading(true);
    setError("");
    setInfo(null);
    setLoadedPath("");
    setHtmlUrl("");
    setNativeUrl("");
    setSourceDoc(null);
    setHtmlMode("preview");
    setVideoError(false);
    setVideoRetryNonce(0);
    setHlsUrl("");
    setHlsStatus("idle");
    setHlsError("");
    setHlsRuntimeFailed(false);
    pendingSeekRef.current = null;

    if (guessedKind === "video") {
      // Single-RTT bundled open: gets info + native ticket + ready 2s-HLS stream in ONE request
      api
        .openVideoPreview({
          path,
          conversation_id: conversationId,
          project_id: projectId,
          prefer_hls: nativeHlsSupported,
        })
        .then((res) => {
          if (!active) return;
          setInfo(res.info);
          setLoadedPath(path);
          setNativeUrl(res.native_url || "");
          const wantSmooth = Boolean(res.info.video_recommend_smooth);
          setVideoQuality(wantSmooth ? "smooth" : "original");
          if (res.hls?.url) {
            setHlsUrl(res.hls.url);
            setHlsStatus(res.hls.state === "ready" ? "ready" : "transcoding");
          }
        })
        .catch((err: unknown) => {
          if (active) {
            setError(err instanceof ApiError ? err.message : t("media.load_failed"));
          }
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    } else {
      api
        .getFileInfo({ path, conversation_id: conversationId, project_id: projectId })
        .then((meta) => {
          if (!active) return;
          setInfo(meta);
          setLoadedPath(path);
          if (meta.kind === "pdf" || meta.kind === "html") {
            setDetent("full");
          }
          if (meta.kind === "video") {
            setVideoQuality(meta.video_recommend_smooth ? "smooth" : "original");
          }
          setLoading(false);

          // Issue ephemeral preview ticket asynchronously without blocking initial sheet render
          api
            .issuePreviewTicket({
              path,
              conversation_id: conversationId,
              project_id: projectId,
              mode: meta.kind === "html" ? "html" : "raw",
            })
            .then((ticket) => {
              if (!active) return;
              if (meta.kind === "html") {
                setHtmlUrl(ticket.url);
                setNativeUrl(ticket.url);
              } else {
                setNativeUrl(ticket.url);
              }
            })
            .catch(() => {
              // Non-fatal: in-app stream/pages still work with auth token
            });
        })
        .catch((err: unknown) => {
          if (active) {
            setError(err instanceof ApiError ? err.message : t("media.load_failed"));
            setLoading(false);
          }
        });
    }

    return () => {
      active = false;
    };
  }, [open, path, guessedKind, nativeHlsSupported, conversationId, projectId, t]);

  // Lazily fetch HTML source code only when user taps "Source"
  useEffect(() => {
    if (!open || !path || effectiveKind !== "html" || htmlMode !== "source" || sourceDoc) {
      return;
    }
    let active = true;
    setSourceLoading(true);
    api
      .getDocumentContent({ path, conversation_id: conversationId, project_id: projectId })
      .then((res) => {
        if (active) setSourceDoc(res);
      })
      .catch((err: unknown) => {
        if (active) {
          onToast(err instanceof ApiError ? err.message : t("doc.read_failed"));
        }
      })
      .finally(() => {
        if (active) setSourceLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, path, effectiveKind, htmlMode, sourceDoc, conversationId, projectId, onToast, t]);

  // Start Apple Silicon 2s-segment HLS live-transcoding when Safari plays in Smooth mode
  useEffect(() => {
    if (
      !open ||
      !path ||
      !isCurrentPathLoaded ||
      effectiveKind !== "video" ||
      videoQuality !== "smooth" ||
      !info?.video_hls_available ||
      !nativeHlsSupported ||
      hlsUrl
    ) {
      return;
    }
    let active = true;
    setHlsStatus("preparing");
    setHlsError("");
    setVideoError(false);
    api
      .startVideoHls({ path, conversation_id: conversationId, project_id: projectId })
      .then((res) => {
        if (!active) return;
        setHlsUrl(res.url);
        setHlsStatus(res.state === "ready" ? "ready" : "transcoding");
      })
      .catch((err: unknown) => {
        if (!active) return;
        setHlsStatus("error");
        setHlsError(err instanceof ApiError ? err.message : t("media.load_failed"));
      });
    return () => {
      active = false;
    };
  }, [
    open,
    path,
    isCurrentPathLoaded,
    effectiveKind,
    videoQuality,
    info?.video_hls_available,
    nativeHlsSupported,
    hlsUrl,
    conversationId,
    projectId,
    t,
  ]);

  const videoPosterUrl = useMemo(() => {
    if (!open || !path || effectiveKind !== "video") return "";
    return api.buildFileRawUrl({
      path,
      conversation_id: conversationId,
      project_id: projectId,
      thumb: true,
    });
  }, [open, path, effectiveKind, conversationId, projectId]);

  const rawStreamUrl = useMemo(() => {
    if (!open || !path) return "";
    return api.buildFileRawUrl({
      path,
      conversation_id: conversationId,
      project_id: projectId,
    });
  }, [open, path, conversationId, projectId]);

  const smoothMp4Url = useMemo(() => {
    if (!open || !path) return "";
    return api.buildSmoothVideoUrl({
      path,
      conversation_id: conversationId,
      project_id: projectId,
    });
  }, [open, path, conversationId, projectId]);

  function handleSwitchVideoQuality(next: "smooth" | "original") {
    if (next === videoQuality) return;
    const vid = videoRef.current;
    if (vid && Number.isFinite(vid.currentTime) && vid.currentTime > 0.5) {
      pendingSeekRef.current = vid.currentTime;
    }
    setVideoError(false);
    setHlsError("");
    setHlsRuntimeFailed(false);
    setVideoQuality(next);
  }

  const downloadUrl = useMemo(() => {
    if (nativeUrl && effectiveKind !== "html") {
      return `${nativeUrl}?download=1`;
    }
    if (!path) return "";
    return api.buildFileRawUrl({
      path,
      conversation_id: conversationId,
      project_id: projectId,
      download: true,
    });
  }, [nativeUrl, effectiveKind, path, conversationId, projectId]);

  const pdfPages = useMemo(() => {
    if (effectiveKind !== "pdf" || !info?.pdf_render_available || !info.pdf_page_count) {
      return [];
    }
    return Array.from({ length: info.pdf_page_count }, (_, idx) => {
      const page = idx + 1;
      return {
        page,
        src: api.buildPdfPageUrl({
          path,
          page,
          dpi: 144,
          conversation_id: conversationId,
          project_id: projectId,
        }),
        zoomSrc: api.buildPdfPageUrl({
          path,
          page,
          dpi: 196,
          conversation_id: conversationId,
          project_id: projectId,
        }),
      };
    });
  }, [effectiveKind, info, path, conversationId, projectId]);

  async function handleCopySource() {
    if (!sourceDoc?.content) return;
    const ok = await copyTextReliable(sourceDoc.content);
    if (ok) {
      setCopiedSource(true);
      onToast(t("chat.copy_doc_ok", { label: sourceDoc.name }));
      window.setTimeout(() => setCopiedSource(false), 1800);
    } else {
      onToast(t("doc.copy_fail"));
    }
  }

  const displayName =
    info?.name || title || path.split("/").pop() || t("doc.default_title");

  function renderHeaderIcon() {
    switch (effectiveKind) {
      case "video":
        return <Film className="w-4 h-4 text-[#0071E3] shrink-0" />;
      case "audio":
        return <Music className="w-4 h-4 text-[#0071E3] shrink-0" />;
      case "pdf":
        return <FileText className="w-4 h-4 text-[#C42520] shrink-0" />;
      case "html":
        return <Globe className="w-4 h-4 text-[#0071E3] shrink-0" />;
      default:
        return <Paperclip className="w-4 h-4 text-[#0071E3] shrink-0" />;
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="mediapreview-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.18 }}
          onClick={onClose}
          className="fixed inset-0 z-50 bg-[#0F172A]/28 backdrop-blur-[4px] touch-manipulation"
        />
      )}
      {open && (
        <motion.div
          key="mediapreview-sheet"
          initial={{ y: "100%", height: detent === "full" ? "93vh" : "72vh" }}
          animate={{ y: 0, height: detent === "full" ? "93vh" : "72vh" }}
          exit={{ y: "100%" }}
          transition={{ type: "spring", stiffness: 340, damping: 32 }}
          drag="y"
          dragControls={dragControls}
          dragListener={false}
          dragConstraints={{ top: 0, bottom: 0 }}
          dragElastic={{ top: 0.22, bottom: 0.35 }}
          onDragEnd={(_, infoDrag) => {
            if (infoDrag.offset.y < -55 || infoDrag.velocity.y < -350) {
              setDetent("full");
              return;
            }
            if (detent === "full") {
              if (infoDrag.offset.y > 220 || infoDrag.velocity.y > 620) onClose();
              else if (infoDrag.offset.y > 65 || infoDrag.velocity.y > 300) setDetent("half");
            } else if (infoDrag.offset.y > 90 || infoDrag.velocity.y > 420) {
              onClose();
            }
          }}
          className="fixed inset-x-0 bottom-0 z-50 flex flex-col rounded-t-[28px] lg-sheet safe-bottom"
        >
          {/* Draggable Liquid Glass Header */}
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
                {renderHeaderIcon()}
                <div className="min-w-0">
                  <h2 className="text-[15.5px] font-semibold text-[#1D1D1F] truncate">
                    {displayName}
                  </h2>
                  {info && (
                    <div className="text-[11px] text-[#636366] tabular-nums truncate">
                      {formatBytes(info.size_bytes)}
                      {effectiveKind === "pdf" && info.pdf_page_count
                        ? ` · ${t("media.pdf_pages_meta", { count: info.pdf_page_count })}`
                        : ""}
                    </div>
                  )}
                </div>
              </div>

              <div
                className="flex items-center gap-1.5 shrink-0"
                onPointerDown={(e) => e.stopPropagation()}
              >
                {/* Video Smooth (HLS/720p) / Original Segmented Toggle */}
                {effectiveKind === "video" && info?.video_hls_available && (
                  <div
                    role="tablist"
                    className="inline-flex items-center p-0.5 rounded-full bg-[#0F172A]/6 border border-[#0F172A]/8"
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={videoQuality === "smooth"}
                      onClick={() => handleSwitchVideoQuality("smooth")}
                      className={`inline-flex items-center gap-1 h-8 px-2.5 rounded-full text-[12px] font-semibold cursor-pointer touch-manipulation transition-[background-color,color] ${
                        videoQuality === "smooth"
                          ? "bg-white text-[#0071E3] shadow-xs"
                          : "text-[#515154]"
                      }`}
                    >
                      <Zap className="w-3.5 h-3.5" />
                      {t("media.video_smooth")}
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={videoQuality === "original"}
                      onClick={() => handleSwitchVideoQuality("original")}
                      className={`inline-flex items-center gap-1 h-8 px-2.5 rounded-full text-[12px] font-semibold cursor-pointer touch-manipulation transition-[background-color,color] ${
                        videoQuality === "original"
                          ? "bg-white text-[#1D1D1F] shadow-xs"
                          : "text-[#515154]"
                      }`}
                    >
                      {t("media.video_original")}
                    </button>
                  </div>
                )}

                {/* HTML Preview / Source Segmented Toggle */}
                {effectiveKind === "html" && (
                  <div
                    role="tablist"
                    className="inline-flex items-center p-0.5 rounded-full bg-[#0F172A]/6 border border-[#0F172A]/8"
                  >
                    <button
                      type="button"
                      role="tab"
                      aria-selected={htmlMode === "preview"}
                      onClick={() => setHtmlMode("preview")}
                      className={`inline-flex items-center gap-1 h-8 px-2.5 rounded-full text-[12px] font-semibold cursor-pointer touch-manipulation transition-[background-color,color] ${
                        htmlMode === "preview"
                          ? "bg-white text-[#0071E3] shadow-xs"
                          : "text-[#515154]"
                      }`}
                    >
                      <Eye className="w-3.5 h-3.5" />
                      {t("media.mode_preview")}
                    </button>
                    <button
                      type="button"
                      role="tab"
                      aria-selected={htmlMode === "source"}
                      onClick={() => setHtmlMode("source")}
                      className={`inline-flex items-center gap-1 h-8 px-2.5 rounded-full text-[12px] font-semibold cursor-pointer touch-manipulation transition-[background-color,color] ${
                        htmlMode === "source"
                          ? "bg-white text-[#1D1D1F] shadow-xs"
                          : "text-[#515154]"
                      }`}
                    >
                      <Code2 className="w-3.5 h-3.5" />
                      {t("media.mode_source")}
                    </button>
                  </div>
                )}

                {/* Copy Source button when HTML is in Source mode */}
                {effectiveKind === "html" && htmlMode === "source" && sourceDoc?.content && (
                  <button
                    type="button"
                    onClick={() => void handleCopySource()}
                    className="inline-flex items-center gap-1 h-9 px-3 rounded-full bg-[#0071E3] text-white text-[12px] font-semibold active:scale-[0.97] cursor-pointer touch-manipulation"
                  >
                    {copiedSource ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                    {copiedSource ? t("chat.copied") : t("doc.copy_all")}
                  </button>
                )}

                {/* Ephemeral Native / Safari Handoff Link (Zero Token Leakage, Zero Popup Block) */}
                {nativeUrl && (effectiveKind !== "html" || htmlMode === "preview") && (
                  <a
                    href={nativeUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-1 h-9 px-3 rounded-full bg-[#0071E3] text-white text-[12px] font-semibold shadow-[0_4px_12px_rgba(0,113,227,0.26)] active:scale-[0.97] touch-manipulation no-underline"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    {effectiveKind === "html" ? t("media.open_fullscreen") : t("media.open_native")}
                  </a>
                )}

                <button
                  type="button"
                  onClick={onClose}
                  aria-label={t("media.close_aria")}
                  className="w-10 h-10 -mr-1.5 rounded-full flex items-center justify-center text-[#515154] hover:bg-white/80 active:scale-[0.95] cursor-pointer touch-manipulation"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>
          </div>

          {/* Body Area */}
          {effectiveKind === "html" && htmlMode === "preview" ? (
            <div className="flex-1 min-h-0 flex flex-col">
              {(loading || (!error && !isCurrentPathLoaded)) && (
                <div className="py-12 text-center text-[13.5px] text-[#636366]">
                  {t("media.loading")}
                </div>
              )}
              {error && (
                <div className="m-4 p-4 rounded-2xl bg-[#FDECEB] text-[#C42520] text-[13.5px] leading-relaxed">
                  {error}
                </div>
              )}
              {isCurrentPathLoaded && !error && htmlUrl && (
                <>
                  <div className="flex-1 min-h-0 bg-white">
                    <iframe
                      title={displayName}
                      src={htmlUrl}
                      sandbox="allow-scripts allow-forms allow-modals"
                      referrerPolicy="no-referrer"
                      className="w-full h-full border-0 block bg-white"
                    />
                  </div>
                  <div className="shrink-0 px-4 py-1.5 bg-[#F2F5FA]/90 border-t border-[#0F172A]/6 text-[11px] text-[#636366] text-center truncate">
                    {t("media.html_sandbox_note")}
                  </div>
                </>
              )}
            </div>
          ) : (
            <div className="flex-1 overflow-y-auto px-4 py-3.5 space-y-3">
              {(loading || (!error && !isCurrentPathLoaded)) && effectiveKind === "video" && videoPosterUrl ? (
                <div className="relative rounded-[22px] overflow-hidden bg-[#0D1017] shadow-[0_10px_30px_rgba(15,23,42,0.18)] border border-white/70">
                  <img
                    src={videoPosterUrl}
                    alt={displayName}
                    onError={(e) => {
                      e.currentTarget.style.display = "none";
                    }}
                    className="w-full max-h-[58vh] min-h-[220px] object-cover opacity-75"
                  />
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-2.5 bg-black/30 backdrop-blur-[2px] px-4">
                    <div className="inline-flex items-center gap-2 px-4 py-2 rounded-full bg-black/60 backdrop-blur-md text-white text-[13px] font-medium">
                      <Zap className="w-4 h-4 text-[#5AC8FA] animate-pulse" />
                      {t("media.video_preparing_hls")}
                    </div>
                  </div>
                </div>
              ) : loading || (!error && !isCurrentPathLoaded) ? (
                <div className="py-12 text-center text-[13.5px] text-[#636366]">
                  {t("media.loading")}
                </div>
              ) : null}

              {error && (
                <div className="p-4 rounded-2xl bg-[#FDECEB] text-[#C42520] text-[13.5px] leading-relaxed">
                  {error}
                </div>
              )}

              {/* HTML Source View */}
              {isCurrentPathLoaded && !error && effectiveKind === "html" && htmlMode === "source" && (
                <div className="bg-white/92 rounded-[22px] border border-white/95 shadow-[0_4px_20px_rgba(15,23,42,0.05)] p-4 select-text">
                  {sourceLoading ? (
                    <div className="py-8 text-center text-[13px] text-[#636366]">
                      {t("doc.loading")}
                    </div>
                  ) : (
                    <pre className="m-0 whitespace-pre-wrap break-words font-mono text-[12.5px] leading-relaxed text-[#1D1D1F]">
                      {sourceDoc?.content || ""}
                    </pre>
                  )}
                </div>
              )}

              {/* PDF Scheme A: On-demand Mac-rendered crisp JPEG page stream */}
              {isCurrentPathLoaded && !error && effectiveKind === "pdf" && (
                <>
                  {pdfPages.length > 0 ? (
                    <div className="space-y-3.5 pb-4">
                      {pdfPages.map((p) => (
                        <LazyPdfPage
                          key={`${path}-p${p.page}`}
                          page={p.page}
                          total={pdfPages.length}
                          src={p.src}
                          zoomSrc={p.zoomSrc}
                          onOpenPage={
                            onOpenLightbox
                              ? (pg, zUrl) =>
                                  onOpenLightbox(zUrl, {
                                    items: pdfPages.map((item) => ({
                                      url: item.zoomSrc,
                                      label: t("media.pdf_page_badge", {
                                        page: item.page,
                                        total: pdfPages.length,
                                      }),
                                    })),
                                    index: pg - 1,
                                  })
                              : undefined
                          }
                        />
                      ))}
                    </div>
                  ) : (
                    <div className="bg-white/92 rounded-[24px] border border-white/95 p-6 text-center space-y-3 shadow-[0_6px_24px_rgba(15,23,42,0.05)]">
                      <div className="w-12 h-12 mx-auto rounded-2xl bg-[#FDECEB] text-[#C42520] flex items-center justify-center">
                        <FileText className="w-6 h-6" />
                      </div>
                      <h3 className="text-[15.5px] font-semibold text-[#1D1D1F]">
                        {t("media.pdf_fallback_title")}
                      </h3>
                      <p className="text-[13px] text-[#636366] leading-relaxed">
                        {t("media.pdf_fallback_desc")}
                      </p>
                      {(nativeUrl || rawStreamUrl) && (
                        <a
                          href={nativeUrl || rawStreamUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center justify-center gap-1.5 h-11 px-5 rounded-full bg-[#0071E3] text-white text-[14px] font-semibold shadow-[0_6px_18px_rgba(0,113,227,0.28)] active:scale-[0.97] no-underline touch-manipulation"
                        >
                          <ExternalLink className="w-4 h-4" />
                          {t("media.pdf_open_native_btn")}
                        </a>
                      )}
                    </div>
                  )}
                </>
              )}

              {/* Native Streaming Video Player (iOS Native HLS Live-Slicing + Desktop Smooth Fallback + 2MB Range) */}
              {isCurrentPathLoaded && !error && effectiveKind === "video" && (() => {
                const usingSmoothHls =
                  videoQuality === "smooth" &&
                  Boolean(info?.video_hls_available) &&
                  nativeHlsSupported &&
                  !hlsRuntimeFailed;
                const usingSmoothMp4 =
                  videoQuality === "smooth" &&
                  Boolean(info?.video_hls_available) &&
                  (!nativeHlsSupported || hlsRuntimeFailed);
                const activeVideoSrc = usingSmoothHls
                  ? hlsUrl
                  : usingSmoothMp4
                    ? smoothMp4Url
                    : rawStreamUrl;
                const preparingHls = usingSmoothHls && (hlsStatus === "preparing" || (!hlsUrl && hlsStatus !== "error"));

                return (
                <div className="space-y-3">
                  {preparingHls ? (
                    <div className="relative rounded-[22px] overflow-hidden bg-[#0D1017] text-white/90 min-h-[220px] flex flex-col items-center justify-center shadow-[0_10px_30px_rgba(15,23,42,0.18)] border border-white/70">
                      {videoPosterUrl && (
                        <img
                          src={videoPosterUrl}
                          alt={displayName}
                          onError={(e) => {
                            e.currentTarget.style.display = "none";
                          }}
                          className="w-full max-h-[58vh] min-h-[220px] object-cover opacity-65"
                        />
                      )}
                      <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 px-5 bg-black/35 backdrop-blur-[2px]">
                        <div className="inline-flex items-center gap-2 px-4 py-2 rounded-full bg-black/62 backdrop-blur-md text-white text-[13px] font-medium">
                          <Zap className="w-4 h-4 text-[#5AC8FA] animate-pulse" />
                          {t("media.video_preparing_hls")}
                        </div>
                        <button
                          type="button"
                          onClick={() => handleSwitchVideoQuality("original")}
                          className="h-9 px-4 rounded-full bg-white/18 backdrop-blur-md text-white text-[12.5px] font-medium active:scale-[0.97] cursor-pointer touch-manipulation"
                        >
                          {t("media.video_switch_original")}
                        </button>
                      </div>
                    </div>
                  ) : hlsStatus === "error" && usingSmoothHls ? (
                    <div className="bg-white/92 rounded-[24px] border border-white/95 p-6 text-center space-y-3">
                      <p className="text-[13.5px] text-[#C42520] leading-relaxed">{hlsError}</p>
                      <button
                        type="button"
                        onClick={() => handleSwitchVideoQuality("original")}
                        className="inline-flex items-center gap-1.5 h-10 px-4 rounded-full bg-[#0071E3] text-white text-[13px] font-semibold active:scale-[0.97] cursor-pointer touch-manipulation"
                      >
                        {t("media.video_switch_original")}
                      </button>
                    </div>
                  ) : !videoError && activeVideoSrc ? (
                    <ManagedVideoPlayer
                      key={`${activeVideoSrc}#${videoRetryNonce}`}
                      src={activeVideoSrc}
                      poster={videoPosterUrl || undefined}
                      tryAutoPlay={usingSmoothHls}
                      preload={usingSmoothHls ? "auto" : "metadata"}
                      videoRef={videoRef}
                      pendingSeekRef={pendingSeekRef}
                      onError={() => {
                        // Android Chrome can report canPlayType("application/vnd.apple.mpegurl") === "maybe"
                        // yet fail live EVENT HLS playback; silently fall back to 540p smooth MP4 first.
                        if (usingSmoothHls && smoothMp4Url) {
                          setHlsRuntimeFailed(true);
                          setVideoError(false);
                          return;
                        }
                        setVideoError(true);
                      }}
                    />
                  ) : (
                    <div className="bg-white/92 rounded-[24px] border border-white/95 p-6 text-center space-y-3">
                      <div className="w-12 h-12 mx-auto rounded-2xl bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center">
                        <Film className="w-6 h-6" />
                      </div>
                      <h3 className="text-[15px] font-semibold text-[#1D1D1F]">
                        {t("media.video_unsupported_title")}
                      </h3>
                      <p className="text-[13px] text-[#636366]">
                        {t("media.video_unsupported_desc")}
                      </p>
                      <div className="flex items-center justify-center gap-2 flex-wrap">
                        <button
                          type="button"
                          onClick={() => {
                            setVideoError(false);
                            setVideoRetryNonce((n) => n + 1);
                          }}
                          className="inline-flex items-center gap-1.5 h-10 px-4 rounded-full bg-[#E8F2FD] text-[#0058B3] text-[13px] font-semibold active:scale-[0.97] cursor-pointer touch-manipulation"
                        >
                          <RefreshCw className="w-4 h-4" />
                          {t("media.video_retry")}
                        </button>
                        {info?.video_hls_available && videoQuality === "original" && (
                          <button
                            type="button"
                            onClick={() => handleSwitchVideoQuality("smooth")}
                            className="inline-flex items-center gap-1.5 h-10 px-4 rounded-full bg-[#0071E3] text-white text-[13px] font-semibold active:scale-[0.97] cursor-pointer touch-manipulation"
                          >
                            <Zap className="w-4 h-4" />
                            {t("media.video_switch_smooth")}
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                  {/* Subtle Stream Mode Hint */}
                  {!videoError && (
                    <p className="text-[11.5px] text-[#636366] text-center leading-relaxed px-2">
                      {usingSmoothHls
                        ? hlsStatus === "ready"
                          ? t("media.video_hls_ready_note")
                          : t("media.video_hls_live_note")
                        : usingSmoothMp4
                          ? t("media.video_preparing_mp4")
                          : t("media.video_original_note")}
                    </p>
                  )}

                  <div className="flex items-center justify-center gap-2.5 pt-0.5">
                    {downloadUrl && (
                      <a
                        href={downloadUrl}
                        download={displayName}
                        className="inline-flex items-center gap-1.5 h-10 px-4 rounded-full bg-white/90 border border-[#0F172A]/10 text-[#1D1D1F] text-[13px] font-semibold active:scale-[0.97] no-underline touch-manipulation"
                      >
                        <Download className="w-4 h-4 text-[#0071E3]" />
                        {t("media.download")}
                      </a>
                    )}
                  </div>
                </div>
                );
              })()}

              {/* Native Audio Player */}
              {isCurrentPathLoaded && !error && effectiveKind === "audio" && (
                <div className="bg-white/92 rounded-[24px] border border-white/95 p-5 space-y-4 shadow-[0_6px_22px_rgba(15,23,42,0.05)]">
                  <div className="flex items-center gap-3">
                    <div className="w-11 h-11 rounded-2xl bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center shrink-0">
                      <Music className="w-5 h-5" />
                    </div>
                    <div className="min-w-0">
                      <div className="text-[14.5px] font-semibold text-[#1D1D1F] truncate">
                        {displayName}
                      </div>
                      {info && (
                        <div className="text-[12px] text-[#636366] tabular-nums">
                          {formatBytes(info.size_bytes)}
                        </div>
                      )}
                    </div>
                  </div>
                  <audio
                    src={rawStreamUrl}
                    controls
                    preload="metadata"
                    className="w-full"
                  />
                </div>
              )}

              {/* Generic Fallback for Unsupported Binary Formats */}
              {isCurrentPathLoaded && !error && effectiveKind === "other" && (
                <div className="bg-white/92 rounded-[24px] border border-white/95 p-6 text-center space-y-3 shadow-[0_6px_22px_rgba(15,23,42,0.05)]">
                  <div className="w-12 h-12 mx-auto rounded-2xl bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center">
                    <Paperclip className="w-6 h-6" />
                  </div>
                  <h3 className="text-[15px] font-semibold text-[#1D1D1F]">
                    {t("media.other_title")}
                  </h3>
                  <p className="text-[13px] text-[#636366] leading-relaxed">
                    {t("media.other_desc")}
                  </p>
                  <div className="flex items-center justify-center gap-2.5 pt-1">
                    {downloadUrl && (
                      <a
                        href={downloadUrl}
                        download={displayName}
                        className="inline-flex items-center gap-1.5 h-11 px-5 rounded-full bg-[#0071E3] text-white text-[13.5px] font-semibold active:scale-[0.97] no-underline touch-manipulation"
                      >
                        <Download className="w-4 h-4" />
                        {t("media.download")}
                      </a>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}
        </motion.div>
      )}
    </AnimatePresence>
  );
}
