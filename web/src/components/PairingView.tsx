import { useEffect, useState } from "react";
import { Lock, Smartphone, ArrowRight } from "lucide-react";
import { api, ApiError, detectConnectionKind } from "../lib/api";
import { useI18n } from "../lib/i18n";
import { getDefaultDeviceName, isAndroidDevice, isDefaultDeviceName } from "../lib/platform";

interface PairingViewProps {
  initialQrSecret?: string;
  onPaired: () => void;
}

export function PairingView({ initialQrSecret, onPaired }: PairingViewProps) {
  const { lang, toggleLang, t } = useI18n();
  const isAndroid = isAndroidDevice();
  const [pin, setPin] = useState("");
  const [deviceName, setDeviceName] = useState(() => getDefaultDeviceName(lang));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const conn = detectConnectionKind(lang);

  useEffect(() => {
    setDeviceName((prev) => {
      if (isDefaultDeviceName(prev)) {
        return getDefaultDeviceName(lang);
      }
      return prev;
    });
  }, [lang]);

  useEffect(() => {
    if (!initialQrSecret) return;
    let cancelled = false;
    setBusy(true);
    setError("");
    api
      .pair({ qr_secret: initialQrSecret, device_name: deviceName })
      .then(() => {
        if (!cancelled) {
          window.history.replaceState({}, "", "/");
          onPaired();
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : t("pair.qr_expired"));
          setBusy(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [initialQrSecret]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    const cleanPin = pin.replace(/\D/g, "").slice(0, 6);
    if (cleanPin.length !== 6) {
      setError(t("pair.pin_invalid"));
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api.pair({
        pin: cleanPin,
        device_name: deviceName.trim() || getDefaultDeviceName(lang),
      });
      onPaired();
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.message : t("pair.failed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="min-h-full flex flex-col justify-center px-5 py-8 safe-top safe-bottom lg-canvas relative">
      <button
        type="button"
        onClick={() => toggleLang()}
        aria-label={t("lang.switch_aria")}
        className="fixed top-3 right-4 z-20 safe-top w-11 h-11 rounded-full lg-pill flex items-center justify-center text-[12.5px] font-semibold text-[#1D1D1F] active:scale-[0.94] transition-transform cursor-pointer touch-manipulation"
      >
        {lang === "zh" ? "EN" : "中"}
      </button>

      <div className="w-full max-w-sm mx-auto lg-dock rounded-[28px] p-6">
        <div className="flex items-center justify-between gap-2 mb-6">
          <div className="flex items-center gap-3 min-w-0">
            <div className="w-11 h-11 rounded-2xl bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center shadow-[inset_0_1px_0_rgba(255,255,255,0.9)] shrink-0">
              <Lock className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <h1 className="text-[18px] font-semibold tracking-tight text-[#1D1D1F] leading-tight truncate">
                {t("app.brand_pair")}
              </h1>
              <p className="text-[12.5px] text-[#515154] mt-0.5 truncate">
                {t("app.brand_pair_sub")}
              </p>
            </div>
          </div>
          <span className="inline-flex items-center gap-1.5 text-[12px] font-medium px-3 py-1 rounded-full bg-[#E6F7EC] text-[#177A35] shrink-0">
            <span className="w-1.5 h-1.5 rounded-full bg-[#1F9D45]" />
            {conn.label}
          </span>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="pair-pin"
              className="block text-[13px] font-medium text-[#515154] mb-1.5"
            >
              {t("pair.pin_label")}
            </label>
            <input
              id="pair-pin"
              type="tel"
              inputMode="numeric"
              maxLength={6}
              autoComplete="one-time-code"
              placeholder={t("pair.pin_placeholder")}
              value={pin}
              onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 6))}
              className="w-full h-12 px-4 rounded-2xl bg-white/85 border border-[#0F172A]/10 text-[20px] tracking-[0.28em] text-center font-semibold tabular-nums text-[#1D1D1F] placeholder:text-[#636366] placeholder:opacity-100 focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/15 transition-all"
            />
          </div>

          <div>
            <label
              htmlFor="device-name"
              className="block text-[13px] font-medium text-[#515154] mb-1.5"
            >
              {t("pair.device_label")}
            </label>
            <div className="relative">
              <Smartphone className="w-4 h-4 text-[#636366] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                id="device-name"
                type="text"
                maxLength={40}
                value={deviceName}
                onChange={(e) => setDeviceName(e.target.value)}
                className="w-full h-11 pl-10 pr-3.5 rounded-2xl bg-white/85 border border-[#0F172A]/10 text-[16px] text-[#1D1D1F] focus:outline-none focus:border-[#0071E3] focus:ring-2 focus:ring-[#0071E3]/15 transition-all"
              />
            </div>
          </div>

          {error && (
            <div className="text-[13px] text-[#C42520] bg-[#FDECEB] rounded-2xl px-3.5 py-2.5 leading-snug">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={busy || pin.length !== 6}
            className="w-full h-12 rounded-full bg-[#0071E3] hover:bg-[#0058B3] active:scale-[0.98] disabled:opacity-45 text-white font-semibold text-[15px] shadow-[0_6px_18px_rgba(0,113,227,0.28)] flex items-center justify-center gap-2 transition-[transform,opacity,background-color] duration-200 cursor-pointer touch-manipulation"
          >
            {busy ? t("pair.submitting") : t("pair.submit")}
            {!busy && <ArrowRight className="w-4 h-4" />}
          </button>
        </form>

        <p className="mt-5 text-[12px] text-[#636366] leading-relaxed text-center">
          {isAndroid ? t("pair.footer_android") : t("pair.footer")}
        </p>
      </div>
    </main>
  );
}
