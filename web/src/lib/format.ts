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

export function formatRelativeTime(iso: string | undefined | null): string {
  if (!iso) return "";
  const ts = Date.parse(iso);
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 45) return "刚刚";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`;
  const days = Math.floor(diffSec / 86400);
  if (days < 7) return `${days} 天前`;
  const d = new Date(ts);
  return `${d.getMonth() + 1}-${String(d.getDate()).padStart(2, "0")}`;
}

export function prettifyModel(slug: string | null | undefined): string {
  if (!slug) return "Antigravity";
  const s = slug.toLowerCase();
  if (s.includes("gemini-4-neon")) {
    const eff = s.split("-").pop() || "";
    const map: Record<string, string> = {
      xhigh: "XHigh",
      high: "High",
      medium: "Medium",
      low: "Low",
    };
    return `Gemini 4 Neon${map[eff] ? ` · ${map[eff]}` : ""}`;
  }
  if (s.includes("gemini-4-carbon")) return "Gemini 4 Carbon";
  if (s.includes("gemini-4-hydrogen")) return "Gemini 4 Hydrogen";
  if (s.includes("claude-opus")) return "Claude Opus 5.5";
  if (s.includes("claude-sonnet")) return "Claude Sonnet 5.5";
  return slug;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
