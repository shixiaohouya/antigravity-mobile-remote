---
name: AGY Mobile - Apple iOS 27 Liquid Glass (Scheme A)
colors:
  background: "#F2F5FA"
  surface: "rgba(255, 255, 255, 0.86)"
  glass: "rgba(255, 255, 255, 0.72)"
  on-background: "#1D1D1F"
  on-surface: "#1D1D1F"
  on-surface-variant: "#515154"
  muted: "#636366"
  primary: "#0071E3"
  on-primary: "#FFFFFF"
  user-bubble: "rgba(0, 113, 227, 0.11)"
  success: "#1F9D45"
  warning: "#C86D00"
  danger: "#E0312B"
  outline: "rgba(15, 23, 42, 0.08)"
---

# Design System: AGY 遥控 · Apple iOS 27 Liquid Glass（方案 A）

## 1. Visual Atmosphere
- **Mode:** `Operate` (daily high-frequency mobile remote workbench for Google Antigravity Desktop).
- **Theme:** Authentic Apple iOS 26/27 Default Daylight Liquid Glass — luminous cool-sky mist canvas (`#F2F5FA` with soft ambient top/bottom sky luminance) letting detached floating translucent glass pills and islands genuinely blur and refract scrolled content beneath them.
- **Craft Principles:** Contrast `>=4.5:1` on all body/secondary text (`#1D1D1F` / `#515154` / `#636366`), zero nested card clutter, zero purple/neon gradients, zero decorative one-sided bars, zero emojis standing in for icons.

## 2. Optical Liquid Glass Tokens
- **`.lg-pill` (Floating Header & Control Capsules):** `rgba(255,255,255,0.72)` + `backdrop-filter: blur(24px) saturate(190%)` + `1px solid rgba(255,255,255,0.88)` + specular top rim `inset 0 1px 0 rgba(255,255,255,0.96)` + soft offset ambient shadow `0 4px 16px rgba(15,23,42,0.07)`.
- **`.lg-dock` (Detached Floating Composer Island):** `rgba(255,255,255,0.78)` + `backdrop-filter: blur(28px) saturate(195%)` + `border-radius: 26px` + `1px solid rgba(255,255,255,0.9)` + `0 12px 34px rgba(15,23,42,0.10)`.
- **`.lg-card` (Clean Content Cards):** `rgba(255,255,255,0.88)` + `border-radius: 22px` + `1px solid rgba(255,255,255,0.92)` + soft shadow `0 4px 20px rgba(15,23,42,0.045)`.
- **`.lg-sheet` (Bottom Sheets & Popovers):** `rgba(248,250,254,0.86)` + `backdrop-filter: blur(32px) saturate(190%)` + drag handle pill + spring slide (`stiffness: 340, damping: 30`).

## 3. Color & Typography Discipline
- **Single Primary Accent:** Apple Electric Blue `#0071E3` (Send CTA, New Chat CTA, active tab/toggle, soft translucent blue user bubble `rgba(0,113,227,0.11)`, icy blue inline code chip `#E8F1FD` / `#0052A5`).
- **Semantic Status Only:** `#1F9D45` (online/running), `#C86D00` (reconnecting), `#E0312B` (unread badge / >80% context / high-risk approval), `#D98200` (star).
- **Typography:** `-apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC"`, `tabular-nums` for all token/time/percentage metrics, `16px` hard floor on all inputs/textareas/selects, `44px` minimum tap targets.
- **iOS 27 Keyboard & Viewport Ergonomics:** `#root` locks strictly to `window.visualViewport` (`--vvh` / `--vv-top`) so tapping the composer lifts it immediately above the keyboard with the header pinned; while typing, the `#0071E3` Send button moves into Row 1 beside the textarea and Row 2 fades into a `0px`-extra-height cradle for iOS 27's floating `^ v ✓` Liquid Glass bar (dropping redundant `safe-bottom` padding until keyboard dismissal).
