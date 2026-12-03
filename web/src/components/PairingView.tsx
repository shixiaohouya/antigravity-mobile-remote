import { useEffect, useState } from "react";
import { Lock, Smartphone, ArrowRight } from "lucide-react";
import { api, ApiError, detectConnectionKind } from "../lib/api";

interface PairingViewProps {
  initialQrSecret?: string;
  onPaired: () => void;
}

export function PairingView({ initialQrSecret, onPaired }: PairingViewProps) {
  const [pin, setPin] = useState("");
  const [deviceName, setDeviceName] = useState("我的 iPhone");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const conn = detectConnectionKind();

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
          setError(err instanceof ApiError ? err.message : "二维码已失效，请输入 6 位 PIN 码");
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
      setError("请输入 Mac 终端显示的 6 位数字配对码");
      return;
    }
    setBusy(true);
    setError("");
    try {
      await api.pair({ pin: cleanPin, device_name: deviceName.trim() || "iPhone" });
      onPaired();
    } catch (err: unknown) {
      setError(err instanceof ApiError ? err.message : "配对失败，请检查配对码是否过期");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="min-h-full flex flex-col justify-center px-5 py-8 safe-top safe-bottom lg-canvas">
      <div className="w-full max-w-sm mx-auto lg-dock rounded-[28px] p-6">
        <div className="flex items-center justify-between mb-6">
          <div className="flex items-center gap-3">
            <div className="w-11 h-11 rounded-2xl bg-[#E8F2FD] text-[#0071E3] flex items-center justify-center shadow-[inset_0_1px_0_rgba(255,255,255,0.9)]">
              <Lock className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-[18px] font-semibold tracking-tight text-[#1D1D1F] leading-tight">
                Antigravity 手机遥控
              </h1>
              <p className="text-[12.5px] text-[#515154] mt-0.5">私人设备加密绑定</p>
            </div>
          </div>
          <span className="inline-flex items-center gap-1.5 text-[12px] font-medium px-3 py-1 rounded-full bg-[#E6F7EC] text-[#177A35]">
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
              6 位配对 PIN 码（查看 Mac 终端输出）
            </label>
            <input
              id="pair-pin"
              type="tel"
              inputMode="numeric"
              maxLength={6}
              autoComplete="one-time-code"
              placeholder="例如 931906"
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
              设备备注名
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
            {busy ? "正在安全绑定…" : "绑定并进入控制台"}
            {!busy && <ArrowRight className="w-4 h-4" />}
          </button>
        </form>

        <p className="mt-5 text-[12px] text-[#636366] leading-relaxed text-center">
          仅直连您本人的 Mac 桌面端 Antigravity，绑定后可点击 Safari 底部「分享 → 添加到主屏幕」获得原生体验。
        </p>
      </div>
    </main>
  );
}
