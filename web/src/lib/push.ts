/**
 * Native iOS 16.4+ Home Screen PWA Web Push (APNs via VAPID) helpers.
 */

import { api } from "./api";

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
      reason: "系统推送需在 HTTPS 域名下使用（局域网 HTTP 暂不支持）",
    };
  }
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
    const isIos = /iPhone|iPad|iPod/i.test(navigator.userAgent);
    if (isIos && !isStandalonePwa()) {
      return {
        supported: false,
        reason: "请先在 Safari 点「分享 → 添加到主屏幕」后，从主屏幕图标打开再开启推送",
      };
    }
    return {
      supported: false,
      reason: "当前浏览器暂不支持 Web Push 推送（需 iOS 16.4+ 主屏幕 App）",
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
    return { ok: false, message: env.reason || "当前环境不支持系统推送" };
  }

  const perm = await Notification.requestPermission();
  if (perm !== "granted") {
    return {
      ok: false,
      message: "未获得系统通知权限，请在 iPhone「设置 → 通知」中允许本 App 通知",
    };
  }

  const cfg = await api.getPushConfig();
  if (!cfg.vapid_public_key) {
    return { ok: false, message: "Mac 端未返回推送公钥" };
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
    return { ok: false, message: "浏览器推送订阅信息不完整，请重试" };
  }

  await api.subscribePush({
    endpoint: json.endpoint,
    keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
  });
  return { ok: true, message: "已开启系统推送，锁屏也能收到任务完成通知" };
}

export async function disableSystemPush(): Promise<{ ok: boolean; message: string }> {
  try {
    const sub = await getCurrentPushSubscription();
    const endpoint = sub?.endpoint;
    if (sub) {
      await sub.unsubscribe().catch(() => {});
    }
    await api.unsubscribePush(endpoint);
    return { ok: true, message: "已关闭系统推送通知" };
  } catch {
    return { ok: false, message: "关闭推送失败，请稍后重试" };
  }
}
