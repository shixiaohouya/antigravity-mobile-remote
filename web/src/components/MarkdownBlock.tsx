import { useMemo } from "react";
import { renderSafeMarkdown } from "../lib/markdown";

interface MarkdownBlockProps {
  content: string;
}

export function MarkdownBlock({ content }: MarkdownBlockProps) {
  const html = useMemo(() => renderSafeMarkdown(content), [content]);
  return <div className="agy-prose" dangerouslySetInnerHTML={{ __html: html }} />;
}
