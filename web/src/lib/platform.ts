/** Lightweight, zero-dependency platform detection for iOS + Android PWA parity. */

export interface BeforeInstallPromptEvent extends Event {
  readonly platforms: string[];
  prompt: () => Promise<void>;
  readonly userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

function getUA(): string {
  if (typeof navigator === "undefined") return "";
  return navigator.userAgent || "";
}

export function isAndroidDevice(): boolean {
  return /Android/i.test(getUA());
}

export function isIpadDevice(): boolean {
  if (typeof navigator === "undefined") return false;
  const ua = getUA();
  if (/iPad/i.test(ua)) return true;
  return navigator.platform === "MacIntel" && (navigator.maxTouchPoints || 0) > 1;
}

export function isIosDevice(): boolean {
  return /iPhone|iPod/i.test(getUA()) || isIpadDevice();
}

/** Detect budget Android hardware so heavy multi-layer backdrop blur can step down gracefully. */
export function isLowEndAndroid(): boolean {
  if (!isAndroidDevice() || typeof navigator === "undefined") return false;
  const nav = navigator as Navigator & { deviceMemory?: number };
  const mem = typeof nav.deviceMemory === "number" ? nav.deviceMemory : 8;
  const cores = typeof navigator.hardwareConcurrency === "number" ? navigator.hardwareConcurrency : 8;
  return mem <= 4 || cores <= 4;
}

const KNOWN_DEFAULT_NAMES = new Set([
  "我的 iPhone",
  "My iPhone",
  "我的 iPad",
  "My iPad",
  "我的 Android",
  "My Android",
  "我的设备",
  "My Device",
  "iPhone",
  "Android",
]);

export function getDefaultDeviceName(lang: "zh" | "en"): string {
  if (isAndroidDevice()) return lang === "zh" ? "我的 Android" : "My Android";
  if (isIpadDevice()) return lang === "zh" ? "我的 iPad" : "My iPad";
  if (isIosDevice()) return lang === "zh" ? "我的 iPhone" : "My iPhone";
  return lang === "zh" ? "我的设备" : "My Device";
}

export function isDefaultDeviceName(name: string): boolean {
  return KNOWN_DEFAULT_NAMES.has((name || "").trim());
}
