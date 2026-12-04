/**
 * Native iOS 16.4+ Home Screen PWA Web Push (APNs via VAPID) helpers.
 */

import { api } from "./api";
import { translate } from "./i18n";

function urlBase64ToUint8Array(base64String: string): Uint8Array<ArrayBuffer> {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const rawData = window.atob(base64);
  const buffer = new ArrayBuffer(rawData.length);
  const outputArray = new Uint8Array(buffer);
  for (let i = 0; i < rawData.length; ++i) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}

export function isStandalonePwa(): boolean {
  const nav = window.navigator as Navigator & { standalone?: boolean };
  return Boolean(nav.standalone) || window.matchMedia("(display-mode: standalone)").matches;
}

export function getPushEnvironmentSupport(): {
  supported: boolean;
  reason?: string;
} {
  if (!window.isSecureContext) {
    return {
      supported: false,
      reason: translate("push.need_https"),
    };
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    const isIos = /iPhone|iPad|iPod/i.test(navigator.userAgent);
    if (isIos && !isStandalonePwa()) {
      return {
        supported: false,
        reason: translate("push.need_homescreen"),
      };
    }
    return {
      supported: false,
      reason: translate("push.unsupported_browser"),
    };
  }
  return { supported: true };
}

export async function getCurrentPushSubscription(): Promise<PushSubscription | null> {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return null;
  try {
    const reg = await navigator.serviceWorker.ready;
    return await reg.pushManager.getSubscription();
  } catch {
    return null;
  }
}

export async function enableSystemPush(): Promise<{ ok: boolean; message: string }> {
  const env = getPushEnvironmentSupport();
  if (!env.supported) {
    return { ok: false, message: env.reason || translate("push.unsupported") };
  }

  const perm = await Notification.requestPermission();
  if (perm !== "granted") {
    return {
      ok: false,
      message: translate("push.perm_denied"),
    };
  }

  const cfg = await api.getPushConfig();
  if (!cfg.vapid_public_key) {
    return { ok: false, message: translate("push.no_vapid") };
  }

  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) {
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(cfg.vapid_public_key),
    });
  }

  const json = sub.toJSON();
  if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) {
    return { ok: false, message: translate("push.incomplete_sub") };
  }

  await api.subscribePush({
    endpoint: json.endpoint,
    keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
  });
  return { ok: true, message: translate("push.enabled_ok") };
}

export async function disableSystemPush(): Promise<{ ok: boolean; message: string }> {
  try {
    const sub = await getCurrentPushSubscription();
    const endpoint = sub?.endpoint;
    if (sub) {
      await sub.unsubscribe().catch(() => {});
    }
    await api.unsubscribePush(endpoint);
    return { ok: true, message: translate("push.disabled_ok") };
  } catch {
    return { ok: false, message: translate("push.disable_failed") };
  }
}
