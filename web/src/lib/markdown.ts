import { marked } from "marked";
import { getActiveLang, translate, type Lang } from "./i18n";

marked.setOptions({
  breaks: true,
  gfm: true,
});

const COPYABLE_DOC_EXT_RE =
  /\.(md|markdown|mdx|txt|rst|json|jsonl|yaml|yml|toml|py|js|jsx|ts|tsx|html|css|sh|zsh|sql|csv|xml|swift|go|rs|java|c|cpp|h|tex|bib|log|example)(?:$|[#?])/i;

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Render Markdown to sanitized HTML with:
 * - Per-code-block language header & one-tap Copy button
 * - Interactive local `file://` Markdown/text document chips with Preview & One-Tap Copy
 */
export function renderSafeMarkdown(md: string, lang: Lang = getActiveLang()): string {
  if (!md) return "";
  const copyLabel = escapeHtml(translate("md.copy", undefined, lang));
  const defaultDocLabel = translate("md.doc_default", undefined, lang);
  const renderer = new marked.Renderer();
  renderer.html = ({ text }) => escapeHtml(text);

  renderer.code = ({ text, lang: codeLang }) => {
    const cleanLang = (codeLang || "").trim().split(/\s+/)[0] || "text";
    const escapedCode = escapeHtml(text || "");
    const encodedRaw = encodeURIComponent(text || "");
    return (
      `<div class="agy-code-wrap">` +
      `<div class="agy-code-head">` +
      `<span class="agy-code-lang">${escapeHtml(cleanLang)}</span>` +
      `<button type="button" class="agy-code-copy-btn" data-copy-code="${encodedRaw}">${copyLabel}</button>` +
      `</div>` +
      `<pre><code>${escapedCode}</code></pre>` +
      `</div>`
    );
  };

  renderer.link = ({ href, title, tokens }) => {
    const label = marked.Parser.parseInline(tokens);
    const trimmed = (href || "").trim();
    if (/^file:\/\//i.test(trimmed) && COPYABLE_DOC_EXT_RE.test(trimmed)) {
      const safeHref = escapeHtml(trimmed);
      const rawPlain = label.replace(/<[^>]+>/g, "").trim() || defaultDocLabel;
      const plainLabel = escapeHtml(rawPlain);
      const ariaCopy = escapeHtml(translate("md.doc_copy_aria", { label: rawPlain }, lang));
      return (
        `<span class="agy-doc-chip">` +
        `<button type="button" class="agy-doc-open" data-doc-preview="${safeHref}" data-doc-label="${plainLabel}">${label}</button>` +
        `<button type="button" class="agy-doc-copy" data-doc-copy="${safeHref}" data-doc-label="${plainLabel}" aria-label="${ariaCopy}">${copyLabel}</button>` +
        `</span>`
      );
    }
    const safeHref = /^(https?:\/\/|mailto:|file:\/\/)/i.test(trimmed) ? trimmed : "#";
    const tAttr = title ? ` title="${escapeHtml(title)}"` : "";
    return `<a href="${escapeHtml(safeHref)}" target="_blank" rel="noopener noreferrer"${tAttr}>${label}</a>`;
  };

  const out = marked.parse(md, { renderer });
  if (typeof out !== "string") return "";
  // Wrap every table in a dedicated horizontal scroll container so it never widens the page
  return out
    .replace(/<table>/g, '<div class="agy-table-wrap"><table>')
    .replace(/<\/table>/g, "</table></div>");
}
