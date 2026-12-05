import { getActiveLang, translate, type Lang } from "./i18n";

export function formatCompactTokens(n: number | undefined | null): string {
  const val = Number(n || 0);
  if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(val >= 10_000_000 ? 1 : 2)}M`;
  if (val >= 1_000) return `${(val / 1_000).toFixed(val >= 100_000 ? 1 : 1)}K`;
  return String(val);
}

export function formatExactInt(n: number | undefined | null): string {
  return Number(n || 0).toLocaleString("en-US");
}

export function formatLimitK(limit: number | undefined | null): string {
  const val = Number(limit || 512_000);
  if (val >= 1_000_000) return `${Math.round(val / 1_000_000)}M`;
  return `${Math.round(val / 1_000)}K`;
}

export function formatRelativeTime(
  iso: string | undefined | null,
  lang: Lang = getActiveLang()
): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 45) return translate("time.just_now", undefined, lang);
  if (diffSec < 3600) return translate("time.mins_ago", { n: Math.floor(diffSec / 60) }, lang);
  if (diffSec < 86400) return translate("time.hours_ago", { n: Math.floor(diffSec / 3600) }, lang);
  const days = Math.floor(diffSec / 86400);
  if (days < 7) return translate("time.days_ago", { n: days }, lang);
  const d = new Date(ts);
  return `${d.getMonth() + 1}-${String(d.getDate()).padStart(2, "0")}`;
}

export function prettifyModel(slug: string | null | undefined): string {
  if (!slug) return "Antigravity";
  const s = slug.toLowerCase();
  const effortMap: Record<string, string> = {
    xhigh: "XHigh",
    high: "High",
    medium: "Medium",
    low: "Low",
  };
  const suffix = effortMap[s.split("-").pop() || ""] || "";

  if (s.includes("gemini-4-neon")) {
    return `Gemini 4 Neon${suffix ? ` ${suffix}` : ""}`;
  }
  if (s.includes("gemini-4-carbon")) {
    return `Gemini 4 Carbon${suffix ? ` ${suffix}` : ""}`;
  }
  if (s.includes("gemini-4-hydrogen")) {
    return `Gemini 4 Hydrogen${suffix ? ` ${suffix}` : ""}`;
  }
  if (s.includes("gemini-pro-orchestrator-neon")) return "Orchestrator Neon";
  if (s.includes("gemini-pro-orchestrator-argon")) return "Orchestrator Argon";
  if (s.includes("gemini-pro-orchestrator")) return "Orchestrator Carbon";
  if (s.includes("claude-opus-5-5") || s.includes("claude-opus")) {
    return `Claude Opus 5.5${suffix ? ` ${suffix}` : ""}`;
  }
  if (s.includes("claude-sonnet-5-5") || s.includes("claude-sonnet")) {
    return `Claude Sonnet 5.5${suffix ? ` ${suffix}` : ""}`;
  }
  return slug;
}

export function formatElapsedCompact(totalSeconds: number): string {
  const sec = Math.max(0, Math.floor(totalSeconds));
  if (sec < 60) return `${sec}s`;
  const mins = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${mins}m${String(rem).padStart(2, "0")}s`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
