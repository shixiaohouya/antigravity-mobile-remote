import type { FilePreviewKind } from "../types";

const IMAGE_EXT_RE = /\.(png|jpe?g|webp|gif|bmp|svg|heic|heif|avif|ico)$/i;
const VIDEO_EXT_RE = /\.(mp4|mov|m4v|webm|mkv|3gp)$/i;
const AUDIO_EXT_RE = /\.(mp3|wav|m4a|aac|ogg|flac)$/i;
const PDF_EXT_RE = /\.pdf$/i;
const HTML_EXT_RE = /\.html?$/i;
const TEXT_EXT_RE =
  /\.(md|markdown|mdx|txt|rst|org|json|jsonl|yaml|yml|toml|ini|cfg|conf|py|js|jsx|ts|tsx|mjs|cjs|css|scss|xml|sh|bash|zsh|fish|sql|csv|tsv|log|swift|go|rs|java|kt|c|cc|cpp|h|hpp|tex|bib|r|rmd|example)$/i;

/** Strip `file://`, query string, and `#L10-L20` line range suffix for extension inspection. */
export function cleanPathForExt(rawPath: string): string {
  let s = (rawPath || "").trim();
  if (!s) return "";
  if (/^file:\/\//i.test(s)) {
    s = s.replace(/^file:\/\//i, "");
  }
  const hashIdx = s.indexOf("#");
  if (hashIdx !== -1) s = s.slice(0, hashIdx);
  const qIdx = s.indexOf("?");
  if (qIdx !== -1) s = s.slice(0, qIdx);
  try {
    s = decodeURIComponent(s);
  } catch {
    // keep original if malformed percent encoding
  }
  return s;
}

export function classifyFileKind(pathOrName: string, mimeType = ""): FilePreviewKind {
  const clean = cleanPathForExt(pathOrName);
  const mime = (mimeType || "").toLowerCase();

  if (IMAGE_EXT_RE.test(clean) || mime.startsWith("image/")) return "image";
  if (VIDEO_EXT_RE.test(clean) || mime.startsWith("video/")) return "video";
  if (AUDIO_EXT_RE.test(clean) || mime.startsWith("audio/")) return "audio";
  if (PDF_EXT_RE.test(clean) || mime === "application/pdf") return "pdf";
  if (HTML_EXT_RE.test(clean) || mime === "text/html") return "html";
  if (TEXT_EXT_RE.test(clean) || mime.startsWith("text/")) return "text";
  return "other";
}

export function isTextCopyableKind(kind: FilePreviewKind): boolean {
  return kind === "text" || kind === "html";
}
