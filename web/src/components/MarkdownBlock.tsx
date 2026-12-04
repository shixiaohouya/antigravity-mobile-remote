import { useMemo } from "react";
import { copyTextReliable } from "../lib/clipboard";
import { renderSafeMarkdown } from "../lib/markdown";
import { useI18n } from "../lib/i18n";

interface MarkdownBlockProps {
  content: string;
  onOpenDoc?: (path: string, label: string) => void;
  onCopyDoc?: (path: string, label: string) => Promise<boolean>;
  onToast?: (msg: string) => void;
}

export function MarkdownBlock({
  content,
  onOpenDoc,
  onCopyDoc,
  onToast,
}: MarkdownBlockProps) {
  const { lang, t } = useI18n();
  const html = useMemo(() => renderSafeMarkdown(content, lang), [content, lang]);

  async function handleClick(e: React.MouseEvent<HTMLDivElement>) {
    const target = e.target as HTMLElement | null;
    if (!target) return;

    // 1. One-tap copy code / Markdown fenced block
    const copyCodeBtn = target.closest<HTMLButtonElement>("button[data-copy-code]");
    if (copyCodeBtn) {
      e.preventDefault();
      e.stopPropagation();
      let decoded = "";
      try {
        decoded = decodeURIComponent(copyCodeBtn.dataset.copyCode || "");
      } catch {
        decoded = copyCodeBtn.closest(".agy-code-wrap")?.querySelector("code")?.textContent || "";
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

    // 2. Open local Markdown/text document in Liquid Glass preview sheet
    const openDocBtn = target.closest<HTMLButtonElement>("button[data-doc-preview]");
    if (openDocBtn && onOpenDoc) {
      e.preventDefault();
      e.stopPropagation();
      const docPath = openDocBtn.dataset.docPreview || "";
      const docLabel = openDocBtn.dataset.docLabel || t("md.doc_default");
      if (docPath) onOpenDoc(docPath, docLabel);
      return;
    }

    // 3. One-tap copy local Markdown/text document full contents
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
    <div
      className="agy-prose"
      onClick={handleClick}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
