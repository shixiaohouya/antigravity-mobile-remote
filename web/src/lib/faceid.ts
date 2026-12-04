/**
 * Native iPhone Face ID / Touch ID App Lock via WebAuthn Platform Authenticator.
 * Uses local credential_id + transports:["internal"] for 0ms network-free Face ID popup speed.
 */

import { api } from "./api";
import { translate } from "./i18n";

const FACEID_LOCK_PREF_KEY = "agy_faceid_lock_enabled_v1";
const FACEID_CRED_IDS_KEY = "agy_faceid_cred_ids_v1";

function b64urlToBuffer(b64url: string): ArrayBuffer {
  const pad = "=".repeat((4 - (b64url.length % 4)) % 4);
  const b64 = (b64url + pad).replace(/-/g, "+").replace(/_/g, "/");
  const bin = window.atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes.buffer;
}

function bufferToB64url(buf: ArrayBuffer | null): string {
  if (!buf) return "";
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.byteLength; i++) {
    bin += String.fromCharCode(bytes[i]);
  }
  return window.btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function getLocalFaceIdPref(): boolean {
  try {
    return localStorage.getItem(FACEID_LOCK_PREF_KEY) === "1";
  } catch {
    return false;
  }
}

export function setLocalFaceIdPref(enabled: boolean): void {
  try {
    if (enabled) localStorage.setItem(FACEID_LOCK_PREF_KEY, "1");
    else {
      localStorage.removeItem(FACEID_LOCK_PREF_KEY);
      localStorage.removeItem(FACEID_CRED_IDS_KEY);
    }
  } catch {
    // ignore
  }
}

export function getCachedFaceIdCredIds(): string[] {
  try {
    const raw = localStorage.getItem(FACEID_CRED_IDS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x) => typeof x === "string" && x) : [];
  } catch {
    return [];
  }
}

export function setCachedFaceIdCredIds(ids: string[]): void {
  try {
    if (ids.length > 0) localStorage.setItem(FACEID_CRED_IDS_KEY, JSON.stringify(ids));
    else localStorage.removeItem(FACEID_CRED_IDS_KEY);
  } catch {
    // ignore
  }
}

export async function getFaceIdSupport(): Promise<{ supported: boolean; reason?: string }> {
  if (!window.isSecureContext) {
    return {
      supported: false,
      reason: translate("faceid.need_https"),
    };
  }
  if (!window.PublicKeyCredential) {
    return { supported: false, reason: translate("faceid.no_webauthn") };
  }
  try {
    const avail = await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable();
    if (!avail) {
      return { supported: false, reason: translate("faceid.not_available") };
    }
    return { supported: true };
  } catch {
    return { supported: false, reason: translate("faceid.check_failed") };
  }
}

export async function registerFaceIdLock(): Promise<{ ok: boolean; message: string }> {
  const sup = await getFaceIdSupport();
  if (!sup.supported) {
    return { ok: false, message: sup.reason || translate("faceid.unsupported") };
  }

  const rawOptions = await api.beginFaceIdRegister();
  const publicKey: PublicKeyCredentialCreationOptions = {
    ...(rawOptions as unknown as PublicKeyCredentialCreationOptions),
    challenge: b64urlToBuffer(String(rawOptions.challenge)),
    user: {
      ...(rawOptions.user as Record<string, unknown>),
      id: b64urlToBuffer(String((rawOptions.user as Record<string, unknown>).id)),
    } as PublicKeyCredentialUserEntity,
    excludeCredentials: Array.isArray(rawOptions.excludeCredentials)
      ? (rawOptions.excludeCredentials as Array<Record<string, unknown>>).map((c) => ({
          type: "public-key" as const,
          id: b64urlToBuffer(String(c.id)),
          transports: ["internal"] as AuthenticatorTransport[],
        }))
      : [],
  };

  const cred = (await navigator.credentials.create({ publicKey })) as PublicKeyCredential | null;
  if (!cred) {
    return { ok: false, message: translate("faceid.bind_canceled") };
  }
  const resp = cred.response as AuthenticatorAttestationResponse & {
    getTransports?: () => string[];
  };

  const credIdB64 = bufferToB64url(cred.rawId) || cred.id;
  const serialized = {
    id: cred.id,
    rawId: credIdB64,
    type: cred.type,
    authenticatorAttachment: cred.authenticatorAttachment || "platform",
    response: {
      attestationObject: bufferToB64url(resp.attestationObject),
      clientDataJSON: bufferToB64url(resp.clientDataJSON),
      ...(typeof resp.getTransports === "function" ? { transports: resp.getTransports() } : {}),
    },
    clientExtensionResults: cred.getClientExtensionResults(),
  };

  await api.finishFaceIdRegister(serialized);
  setLocalFaceIdPref(true);
  setCachedFaceIdCredIds([credIdB64]);
  return { ok: true, message: translate("faceid.enabled_ok") };
}

/**
 * Instant 0ms-network-wait Face ID unlock using cached Secure Enclave credential_id +
 * transports:["internal"] + local UV (User Verified) bit check.
 * Falls back transparently to server challenge-response if local credential cache is empty.
 */
export async function authenticateFaceIdLock(): Promise<boolean> {
  const cachedIds = getCachedFaceIdCredIds();
  if (cachedIds.length > 0 && window.crypto?.getRandomValues) {
    const challenge = new Uint8Array(32);
    window.crypto.getRandomValues(challenge);
    const publicKey: PublicKeyCredentialRequestOptions = {
      challenge: challenge.buffer,
      rpId: window.location.hostname,
      timeout: 60000,
      userVerification: "required",
      allowCredentials: cachedIds.map((id) => ({
        type: "public-key" as const,
        id: b64urlToBuffer(id),
        transports: ["internal"] as AuthenticatorTransport[],
      })),
    };
    const cred = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential | null;
    if (!cred) return false;
    const resp = cred.response as AuthenticatorAssertionResponse;
    const authData = new Uint8Array(resp.authenticatorData);
    // WebAuthn spec: byte 32 flags -> bit 0x01 = User Present (UP), bit 0x04 = User Verified (UV)
    const flags = authData.length >= 33 ? authData[32] : 0;
    const userVerified = (flags & 0x04) !== 0 && (flags & 0x01) !== 0;
    const matchedId = bufferToB64url(cred.rawId) || cred.id;
    return userVerified && cachedIds.includes(matchedId);
  }

  // Fallback for first unlock before credential_id was cached locally
  const rawOptions = await api.beginFaceIdAuth();
  const serverIds: string[] = [];
  const publicKey: PublicKeyCredentialRequestOptions = {
    ...(rawOptions as unknown as PublicKeyCredentialRequestOptions),
    challenge: b64urlToBuffer(String(rawOptions.challenge)),
    allowCredentials: Array.isArray(rawOptions.allowCredentials)
      ? (rawOptions.allowCredentials as Array<Record<string, unknown>>).map((c) => {
          const cid = String(c.id);
          serverIds.push(cid);
          return {
            type: "public-key" as const,
            id: b64urlToBuffer(cid),
            transports: ["internal"] as AuthenticatorTransport[],
          };
        })
      : [],
  };
  if (serverIds.length > 0) setCachedFaceIdCredIds(serverIds);

  const cred = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential | null;
  if (!cred) return false;
  const resp = cred.response as AuthenticatorAssertionResponse;

  const serialized = {
    id: cred.id,
    rawId: bufferToB64url(cred.rawId),
    type: cred.type,
    authenticatorAttachment: cred.authenticatorAttachment || "platform",
    response: {
      authenticatorData: bufferToB64url(resp.authenticatorData),
      clientDataJSON: bufferToB64url(resp.clientDataJSON),
      signature: bufferToB64url(resp.signature),
      userHandle: resp.userHandle ? bufferToB64url(resp.userHandle) : null,
    },
    clientExtensionResults: cred.getClientExtensionResults(),
  };

  const res = await api.finishFaceIdAuth(serialized);
  return Boolean(res.ok);
}

export async function disableFaceIdLock(): Promise<void> {
  await api.disableFaceId().catch(() => {});
  setLocalFaceIdPref(false);
}
