import { useEffect, useRef, useState } from "react";
import { Fingerprint, KeyRound, ScanFace, ShieldCheck } from "lucide-react";
import { api, ApiError } from "../lib/api";
import { authenticateFaceIdLock } from "../lib/faceid";
import { useI18n } from "../lib/i18n";
import { isAndroidDevice } from "../lib/platform";

interface FaceIdLockScreenProps {
  onUnlocked: () => void;
}

export function FaceIdLockScreen({ onUnlocked }: FaceIdLockScreenProps) {
  const { lang, toggleLang, t } = useI18n();
  const isAndroid = isAndroidDevice();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [pinMode, setPinMode] = useState(false);
  const [pin, setPin] = useState("");
  const autoTriedRef = useRef(false);

  async function triggerFaceId() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const ok = await authenticateFaceIdLock();
      if (ok) {
        onUnlocked();
      } else {
        setError(t("faceid.canceled"));
      }
    } catch (err: unknown) {
      const msg =
        err instanceof ApiError
          ? err.message
          : err instanceof Error && err.name === "NotAllowedError"
          ? t("faceid.tap_to_prompt")
          : t("faceid.failed");
      setError(msg);
    } finally {
      setBusy(false);
    }
  }

  async function handlePinSubmit(e: React.FormEvent) {
    e.preventDefault();
    const clean = pin.replace(/\D/g, "").slice(0, 6);
    if (clean.length !== 6) {
      setError(t("faceid.pin_invalid"));
      return;
    }
    setBusy(true);
    setError("");
    try {
      const res = await api.unlockFaceIdWithPin(clean);
      if (res.ok) {
        setPin("");
        onUnlocked();
      }
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.message : t("faceid.pin_failed"));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (autoTriedRef.current) return;
    autoTriedRef.current = true;
    // Fire immediately with 0ms delay so native iOS Face ID pops up instantaneously
    void triggerFaceId();
  }, []);

  return (
    <div className="fixed inset-0 z-[90] flex flex-col items-center justify-center px-6 safe-top safe-bottom bg-[#EBF1FA]/88 backdrop-blur-3xl">
      <button
        type="button"
        onClick={() => toggleLang()}
        aria-label={t("lang.switch_aria")}
        className="fixed top-3 right-4 z-10 safe-top w-11 h-11 rounded-full lg-pill flex items-center justify-center text-[12.5px] font-semibold text-[#1D1D1F] active:scale-[0.94] transition-transform cursor-pointer touch-manipulation"
      >
        {lang === "zh" ? "EN" : "中"}
      </button>

      <div className="w-full max-w-sm lg-dock rounded-[30px] p-6 text-center">
        <div className="w-16 h-16 mx-auto mb-4 rounded-[22px] bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center shadow-[inset_0_1px_0_rgba(255,255,255,0.95),0_10px_24px_rgba(0,113,227,0.16)]">
          {isAndroid ? <Fingerprint className="w-8 h-8" /> : <ScanFace className="w-8 h-8" />}
        </div>
        <h1 className="text-[19px] font-semibold tracking-tight text-[#1D1D1F]">
          {t("faceid.locked_title")}
        </h1>
        <p className="mt-1.5 text-[13px] text-[#515154] leading-relaxed">
          {isAndroid ? t("faceid.locked_sub_android") : t("faceid.locked_sub")}
        </p>

        {error && (
          <div className="mt-4 text-[12.5px] text-[#C42520] bg-[#FDECEB] rounded-2xl px-3.5 py-2.5 leading-snug">
            {error}
          </div>
        )}

        {!pinMode ? (
          <div className="mt-5 space-y-2.5">
            <button
              type="button"
              disabled={busy}
              onClick={() => void triggerFaceId()}
              className="w-full h-12 rounded-full bg-[#0071E3] hover:bg-[#0058B3] disabled:opacity-50 text-white font-semibold text-[15px] shadow-[0_8px_20px_rgba(0,113,227,0.28)] flex items-center justify-center gap-2 active:scale-[0.98] transition-transform cursor-pointer touch-manipulation"
            >
              <ShieldCheck className="w-4.5 h-4.5" />
              {busy
                ? isAndroid
                  ? t("faceid.unlock_busy_android")
                  : t("faceid.unlock_busy")
                : isAndroid
                ? t("faceid.unlock_btn_android")
                : t("faceid.unlock_btn")}
            </button>
            <button
              type="button"
              onClick={() => {
                setError("");
                setPinMode(true);
              }}
              className="w-full h-11 rounded-full bg-white/80 border border-[#0F172A]/8 text-[#515154] font-medium text-[13.5px] flex items-center justify-center gap-1.5 active:scale-[0.98] cursor-pointer touch-manipulation"
            >
              <KeyRound className="w-4 h-4" />
              {t("faceid.pin_fallback_btn")}
            </button>
          </div>
        ) : (
          <form onSubmit={handlePinSubmit} className="mt-5 space-y-3">
            <input
              type="tel"
              inputMode="numeric"
              maxLength={6}
              autoComplete="one-time-code"
              value={pin}
              onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 6))}
              placeholder={t("faceid.pin_placeholder")}
              className="w-full h-12 px-4 rounded-2xl bg-white/90 border border-[#0F172A]/10 text-[18px] tracking-[0.24em] text-center font-semibold tabular-nums text-[#1D1D1F] placeholder:text-[#636366] placeholder:tracking-normal placeholder:text-[14px] focus:outline-none focus:border-[#0071E3]"
            />
            <button
              type="submit"
              disabled={busy || pin.length !== 6}
              className="w-full h-12 rounded-full bg-[#0071E3] disabled:opacity-45 text-white font-semibold text-[15px] shadow-[0_8px_20px_rgba(0,113,227,0.28)] active:scale-[0.98] cursor-pointer touch-manipulation"
            >
              {busy ? t("settings.status_verifying") : t("faceid.pin_submit")}
            </button>
            <button
              type="button"
              onClick={() => {
                setError("");
                setPinMode(false);
              }}
              className="w-full h-10 text-[13px] font-medium text-[#0071E3] cursor-pointer touch-manipulation"
            >
              {isAndroid ? t("faceid.back_to_faceid_android") : t("faceid.back_to_faceid")}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
