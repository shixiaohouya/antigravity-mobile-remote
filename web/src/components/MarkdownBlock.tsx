import { memo, useMemo } from "react";
import type { FilePreviewKind } from "../types";
import { api } from "../lib/api";
import { copyTextReliable } from "../lib/clipboard";
import { extractReplyMedia, renderSafeMarkdown } from "../lib/markdown";
import { useI18n } from "../lib/i18n";

interface MarkdownBlockProps {
  content: string;
  conversationId?: string;
  projectId?: string;
  onOpenDoc?: (path: string, label: string) => void;
  onOpenMedia?: (path: string, label: string, kind: FilePreviewKind) => void;
  onCopyDoc?: (path: string, label: string) => Promise<boolean>;
  onToast?: (msg: string) => void;
}

export const MarkdownBlock = memo(function MarkdownBlock({
  content,
  conversationId,
  projectId,
  onOpenDoc,
  onOpenMedia,
  onCopyDoc,
  onToast,
}: MarkdownBlockProps) {
  const { lang, t } = useI18n();
  const html = useMemo(() => renderSafeMarkdown(content, lang), [content, lang]);
  const galleryItems = useMemo(() => extractReplyMedia(content), [content]);

  async function handleClick(e: React.MouseEvent<HTMLDivElement>) {
    const target = e.target as HTMLElement | null;
    if (!target) return;

    // 1. One-tap copy code / Markdown fenced block
    const copyCodeBtn = target.closest<HTMLButtonElement>("button[data-copy-code]");
    if (copyCodeBtn) {
      e.preventDefault();
      e.stopPropagation();
      const rawAttr = copyCodeBtn.dataset.copyCode || "";
      let decoded = "";
      if (rawAttr && rawAttr !== "1") {
        try {
          decoded = decodeURIComponent(rawAttr);
        } catch {
          decoded =
            copyCodeBtn.closest(".agy-code-wrap")?.querySelector("code")?.textContent || "";
        }
      } else {
        decoded =
          copyCodeBtn.closest(".agy-code-wrap")?.querySelector("code")?.textContent || "";
      }
      const ok = await copyTextReliable(decoded);
      if (ok) {
        const prev = copyCodeBtn.textContent || t("md.copy");
        copyCodeBtn.textContent = t("md.copied_badge");
        copyCodeBtn.dataset.copied = "true";
        onToast?.(t("md.code_copied"));
        window.setTimeout(() => {
          copyCodeBtn.textContent = prev;
          delete copyCodeBtn.dataset.copied;
        }, 1600);
      } else {
        onToast?.(t("md.code_copy_fail"));
      }
      return;
    }

    // 2. Open local rich media (Image / Video / PDF / HTML / Audio)
    const openMediaBtn = target.closest<HTMLButtonElement>("button[data-media-preview]");
    if (openMediaBtn && onOpenMedia) {
      e.preventDefault();
      e.stopPropagation();
      const mediaPath = openMediaBtn.dataset.mediaPreview || "";
      const mediaLabel = openMediaBtn.dataset.mediaLabel || t("md.doc_default");
      const mediaKind = (openMediaBtn.dataset.mediaKind || "other") as FilePreviewKind;
      if (mediaPath) onOpenMedia(mediaPath, mediaLabel, mediaKind);
      return;
    }

    // 3. Open local Markdown/text document in Liquid Glass preview sheet
    const openDocBtn = target.closest<HTMLButtonElement>("button[data-doc-preview]");
    if (openDocBtn && onOpenDoc) {
      e.preventDefault();
      e.stopPropagation();
      const docPath = openDocBtn.dataset.docPreview || "";
      const docLabel = openDocBtn.dataset.docLabel || t("md.doc_default");
      if (docPath) onOpenDoc(docPath, docLabel);
      return;
    }

    // 4. One-tap copy local Markdown/text document full contents
    const copyDocBtn = target.closest<HTMLButtonElement>("button[data-doc-copy]");
    if (copyDocBtn && onCopyDoc) {
      e.preventDefault();
      e.stopPropagation();
      const docPath = copyDocBtn.dataset.docCopy || "";
      const docLabel = copyDocBtn.dataset.docLabel || t("md.doc_default");
      if (!docPath) return;
      const orig = copyDocBtn.textContent || t("md.copy");
      copyDocBtn.textContent = "…";
      try {
        const ok = await onCopyDoc(docPath, docLabel);
        if (ok) {
          copyDocBtn.textContent = "✓";
          copyDocBtn.dataset.copied = "true";
          window.setTimeout(() => {
            copyDocBtn.textContent = orig;
            delete copyDocBtn.dataset.copied;
          }, 1800);
        } else {
          copyDocBtn.textContent = orig;
        }
      } catch {
        copyDocBtn.textContent = orig;
      }
    }
  }

  return (
    <div className="min-w-0">
      <div
        className="agy-prose"
        onClick={handleClick}
        dangerouslySetInnerHTML={{ __html: html }}
      />

      {/* Scheme A: Clean 2-column deduplicated media thumbnail gallery below prose */}
      {galleryItems.length > 0 && onOpenMedia && (
        <div
          className={
            galleryItems.length === 1
              ? "mt-3 max-w-[236px]"
              : "mt-3 grid grid-cols-2 gap-2"
          }
        >
          {galleryItems.map((item) => {
            const thumbUrl = api.buildFileRawUrl({
              path: item.path,
              conversation_id: conversationId,
              project_id: projectId,
              thumb: true,
            });
            const badgeText =
              item.kind === "video" ? t("md.badge_video") : t("md.badge_image");
            return (
              <button
                key={item.path}
                type="button"
                onClick={() => onOpenMedia(item.path, item.label, item.kind)}
                aria-label={t("md.media_preview_aria", { label: item.label })}
                className={`agy-gallery-card agy-gallery-card--${item.kind}`}
              >
                <img
                  src={thumbUrl}
                  alt={item.label}
                  loading="lazy"
                  decoding="async"
                  onError={(e) => {
                    const card = e.currentTarget.closest<HTMLElement>(".agy-gallery-card");
                    if (card) card.dataset.thumbError = "true";
                  }}
                  className="agy-gallery-img"
                />
                {item.kind === "video" && (
                  <span className="agy-thumb-play" aria-hidden="true">
                    <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor">
                      <path d="M8 5.14v13.72c0 .93 1.02 1.5 1.82 1.02l11.1-6.86a1.19 1.19 0 0 0 0-2.04L9.82 4.12A1.19 1.19 0 0 0 8 5.14Z" />
                    </svg>
                  </span>
                )}
                <span className="agy-gallery-caption">
                  <span className={`agy-media-thumb-tag agy-media-thumb-tag--${item.kind}`}>
                    {badgeText}
                  </span>
                  <span className="agy-gallery-name">{item.label}</span>
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
});
