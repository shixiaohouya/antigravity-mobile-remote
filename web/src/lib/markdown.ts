import { marked } from "marked";
import type { FilePreviewKind } from "../types";
import { classifyFileKind, cleanPathForExt } from "./fileKinds";
import { getActiveLang, translate, type Lang } from "./i18n";

marked.setOptions({
  breaks: true,
  gfm: true,
});

export interface ExtractedReplyMedia {
  path: string;
  label: string;
  kind: "image" | "video";
}

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function getKindBadge(kind: FilePreviewKind, lang: Lang): string {
  switch (kind) {
    case "image":
      return translate("md.badge_image", undefined, lang);
    case "video":
      return translate("md.badge_video", undefined, lang);
    case "pdf":
      return translate("md.badge_pdf", undefined, lang);
    case "html":
      return translate("md.badge_html", undefined, lang);
    case "audio":
      return translate("md.badge_audio", undefined, lang);
    default:
      return "";
  }
}

function renderMediaChip(
  rawPath: string,
  labelHtml: string,
  plainText: string,
  kind: FilePreviewKind,
  lang: Lang,
  includeCopy: boolean
): string {
  const safeHref = escapeHtml(rawPath);
  const plainLabel = escapeHtml(plainText);
  const badge = escapeHtml(getKindBadge(kind, lang));
  const ariaPreview = escapeHtml(
    translate("md.media_preview_aria", { label: plainText }, lang)
  );
  const badgeHtml = badge
    ? `<span class="agy-media-badge agy-media-badge--${kind}">${badge}</span>`
    : "";

  if (includeCopy) {
    const copyLabel = escapeHtml(translate("md.copy", undefined, lang));
    const ariaCopy = escapeHtml(translate("md.doc_copy_aria", { label: plainText }, lang));
    return (
      `<span class="agy-doc-chip agy-doc-chip--${kind}">` +
      `<button type="button" class="agy-doc-open" data-media-preview="${safeHref}" data-media-label="${plainLabel}" data-media-kind="${kind}" aria-label="${ariaPreview}">${badgeHtml}<span class="agy-doc-name">${labelHtml}</span></button>` +
      `<button type="button" class="agy-doc-copy" data-doc-copy="${safeHref}" data-doc-label="${plainLabel}" aria-label="${ariaCopy}">${copyLabel}</button>` +
      `</span>`
    );
  }

  return (
    `<span class="agy-doc-chip agy-media-chip agy-media-chip--${kind}">` +
    `<button type="button" class="agy-doc-open agy-media-open" data-media-preview="${safeHref}" data-media-label="${plainLabel}" data-media-kind="${kind}" aria-label="${ariaPreview}">${badgeHtml}<span class="agy-doc-name">${labelHtml}</span></button>` +
    `</span>`
  );
}

/**
 * Extract deduplicated local image & video references from Markdown so the chat card
 * can render a clean 2-column thumbnail gallery at the bottom without breaking inline prose.
 */
export function extractReplyMedia(md: string): ExtractedReplyMedia[] {
  if (!md) return [];
  const items: ExtractedReplyMedia[] = [];
  const seen = new Set<string>();

  const pushIfMedia = (rawHref: string, rawLabel: string) => {
    const trimmed = (rawHref || "").trim();
    if (!trimmed) return;
    if (!/^file:\/\//i.test(trimmed) && !trimmed.startsWith("/")) return;
    const normalized = /^file:\/\//i.test(trimmed) ? trimmed : `file://${trimmed}`;
    const kind = classifyFileKind(normalized);
    if (kind !== "image" && kind !== "video") return;
    const dedupeKey = cleanPathForExt(normalized);
    if (!dedupeKey || seen.has(dedupeKey)) return;
    seen.add(dedupeKey);
    const fallbackName = dedupeKey.split("/").pop() || dedupeKey;
    const label = (rawLabel || "").replace(/[`*_~]/g, "").trim() || fallbackName;
    items.push({ path: normalized, label, kind });
  };

  // Match Markdown image embeds `![alt](href)` and standard links `[label](file://...)`
  const mdLinkRe = /(!)?\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)/g;
  let match: RegExpExecArray | null;
  while ((match = mdLinkRe.exec(md)) !== null) {
    const isImg = Boolean(match[1]);
    const label = match[2] || "";
    const href = match[3] || "";
    if (isImg || /^file:\/\//i.test(href)) {
      pushIfMedia(href, label);
    }
  }
  return items;
}

const rendererCache = new Map<Lang, InstanceType<typeof marked.Renderer>>();

function getRenderer(lang: Lang): InstanceType<typeof marked.Renderer> {
  const cached = rendererCache.get(lang);
  if (cached) return cached;

  const copyLabel = escapeHtml(translate("md.copy", undefined, lang));
  const defaultDocLabel = translate("md.doc_default", undefined, lang);
  const renderer = new marked.Renderer();
  renderer.html = ({ text }) => escapeHtml(text);

  renderer.code = ({ text, lang: codeLang }) => {
    const cleanLang = (codeLang || "").trim().split(/\s+/)[0] || "text";
    const escapedCode = escapeHtml(text || "");
    return (
      `<div class="agy-code-wrap">` +
      `<div class="agy-code-head">` +
      `<span class="agy-code-lang">${escapeHtml(cleanLang)}</span>` +
      `<button type="button" class="agy-code-copy-btn" data-copy-code="1">${copyLabel}</button>` +
      `</div>` +
      `<pre><code>${escapedCode}</code></pre>` +
      `</div>`
    );
  };

  renderer.image = ({ href, text, title }) => {
    const trimmed = (href || "").trim();
    const alt = (text || title || "").trim() || trimmed.split("/").pop() || defaultDocLabel;
    if (/^file:\/\//i.test(trimmed) || trimmed.startsWith("/")) {
      const normalized = /^file:\/\//i.test(trimmed) ? trimmed : `file://${trimmed}`;
      return renderMediaChip(normalized, escapeHtml(alt), alt, "image", lang, false);
    }
    if (/^https?:\/\//i.test(trimmed)) {
      const safeUrl = escapeHtml(trimmed);
      const safeAlt = escapeHtml(alt);
      return `<img src="${safeUrl}" alt="${safeAlt}" loading="lazy" class="agy-inline-img" />`;
    }
    return escapeHtml(alt);
  };

  renderer.link = ({ href, title, tokens }) => {
    const label = marked.Parser.parseInline(tokens);
    const trimmed = (href || "").trim();
    if (/^file:\/\//i.test(trimmed)) {
      const kind = classifyFileKind(trimmed);
      const rawPlain = label.replace(/<[^>]+>/g, "").trim() || defaultDocLabel;

      if (kind === "text") {
        const safeHref = escapeHtml(trimmed);
        const plainLabel = escapeHtml(rawPlain);
        const ariaCopy = escapeHtml(translate("md.doc_copy_aria", { label: rawPlain }, lang));
        return (
          `<span class="agy-doc-chip">` +
          `<button type="button" class="agy-doc-open" data-doc-preview="${safeHref}" data-doc-label="${plainLabel}">${label}</button>` +
          `<button type="button" class="agy-doc-copy" data-doc-copy="${safeHref}" data-doc-label="${plainLabel}" aria-label="${ariaCopy}">${copyLabel}</button>` +
          `</span>`
        );
      }

      if (kind === "html") {
        return renderMediaChip(trimmed, label, rawPlain, "html", lang, true);
      }

      if (kind === "image" || kind === "video" || kind === "pdf" || kind === "audio" || kind === "other") {
        return renderMediaChip(trimmed, label, rawPlain, kind, lang, false);
      }
    }

    const safeHref = /^(https?:\/\/|mailto:|file:\/\/)/i.test(trimmed) ? trimmed : "#";
    const tAttr = title ? ` title="${escapeHtml(title)}"` : "";
    return `<a href="${escapeHtml(safeHref)}" target="_blank" rel="noopener noreferrer"${tAttr}>${label}</a>`;
  };

  rendererCache.set(lang, renderer);
  return renderer;
}

/**
 * Render Markdown to sanitized HTML with:
 * - Per-code-block language header & one-tap Copy button
 * - Compact inline local `file://` chips (Text / HTML / Image / Video / PDF / Audio)
 *   so prose paragraphs never break around tall media blocks
 */
export function renderSafeMarkdown(md: string, lang: Lang = getActiveLang()): string {
  if (!md) return "";
  const out = marked.parse(md, { renderer: getRenderer(lang) });
  if (typeof out !== "string") return "";
  // Wrap every table in a dedicated horizontal scroll container so it never widens the page
  return out
    .replace(/<table>/g, '<div class="agy-table-wrap"><table>')
    .replace(/<\/table>/g, "</table></div>");
}
