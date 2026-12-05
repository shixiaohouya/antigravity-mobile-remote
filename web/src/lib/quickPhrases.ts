import type { Lang } from "./i18n";

const QUICK_PHRASES_KEY = "agy_mobile_quick_phrases_v1";
export const MAX_QUICK_PHRASES = 8;

const DEFAULT_PHRASES_ZH = [
  "继续执行",
  "先给方案，确认后再改代码",
  "核查一下有没有报错和遗漏",
  "总结一下目前进度",
];

const DEFAULT_PHRASES_EN = [
  "Continue",
  "Propose a plan before editing code",
  "Check for errors or regressions",
  "Summarize current progress",
];

export function getDefaultQuickPhrases(lang: Lang): string[] {
  return lang === "zh" ? [...DEFAULT_PHRASES_ZH] : [...DEFAULT_PHRASES_EN];
}

export function loadQuickPhrases(lang: Lang): string[] {
  try {
    const raw = localStorage.getItem(QUICK_PHRASES_KEY);
    if (!raw) return getDefaultQuickPhrases(lang);
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      const cleaned = parsed
        .map((item) => (typeof item === "string" ? item.trim() : ""))
        .filter(Boolean)
        .slice(0, MAX_QUICK_PHRASES);
      if (cleaned.length > 0) return cleaned;
    }
  } catch {
    // ignore corrupted storage
  }
  return getDefaultQuickPhrases(lang);
}

export function saveQuickPhrases(phrases: string[]): string[] {
  const deduped: string[] = [];
  const seen = new Set<string>();
  for (const item of phrases) {
    const clean = item.trim();
    if (!clean || seen.has(clean)) continue;
    seen.add(clean);
    deduped.push(clean);
    if (deduped.length >= MAX_QUICK_PHRASES) break;
  }
  try {
    localStorage.setItem(QUICK_PHRASES_KEY, JSON.stringify(deduped));
  } catch {
    // ignore quota errors
  }
  return deduped;
}

export function resetQuickPhrases(lang: Lang): string[] {
  try {
    localStorage.removeItem(QUICK_PHRASES_KEY);
  } catch {
    // ignore
  }
  return getDefaultQuickPhrases(lang);
}
