import { marked } from "marked";

marked.setOptions({
  breaks: true,
  gfm: true,
});

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Render Markdown to sanitized HTML (strips raw HTML tags / javascript: URIs).
 */
export function renderSafeMarkdown(md: string): string {
  if (!md) return "";
  const renderer = new marked.Renderer();
  renderer.html = ({ text }) => escapeHtml(text);
  renderer.link = ({ href, title, tokens }) => {
    const label = marked.Parser.parseInline(tokens);
    const safeHref =
      href && /^(https?:\/\/|mailto:|file:\/\/)/i.test(href.trim()) ? href.trim() : "#";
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
