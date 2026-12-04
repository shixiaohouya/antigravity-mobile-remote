# Permanent Custom Domain Setup (Optional · Cloudflare Named Tunnel)

Out of the box, `./start_mobile_bridge.sh` automatically spins up a free Cloudflare Quick Tunnel (`https://xxxx.trycloudflare.com`) so you can test 5G remote control at zero cost. Because quick-tunnel URLs change on reboot, you can optionally upgrade to a **permanent custom domain** (e.g., `https://agy.yourdomain.com`) with one fixed iPhone Home Screen icon that seamlessly transitions between Wi-Fi and 5G without any phone proxy.

---

## 4-Step Upgrade

1. **Add your domain to Cloudflare Free Plan**
   - Register any domain (Cloudflare Registrar, Spaceship, Namecheap, etc.) and point its nameservers to Cloudflare Free DNS until status becomes **Active**.
2. **Create a Cloudflared Named Tunnel**
   - Open [Cloudflare Zero Trust](https://one.dash.cloudflare.com/) → `Networks` → `Tunnels` → `Create a tunnel` → **Cloudflared**.
   - Copy the token string after `--token` (`CLOUDFLARE_TUNNEL_TOKEN`).
   - Under **Public Hostname**, route `agy.<yourdomain.com>` → `HTTP` → `127.0.0.1:8789`.
3. **Save credentials locally (strictly gitignored)**
   ```bash
   cp server/data/tunnel.env.example server/data/tunnel.env
   chmod 600 server/data/tunnel.env
   ```
   Fill in your values:
   ```env
   CLOUDFLARE_TUNNEL_TOKEN="your_cloudflare_tunnel_token"
   PERMANENT_DOMAIN="agy.yourdomain.com"
   ```
4. **Restart the bridge**
   - Restart Antigravity Desktop (Sidecar auto-restarts) or run `./start_mobile_bridge.sh`.
   - Open `https://agy.yourdomain.com` in iPhone Safari, pair once, and tap **Share → Add to Home Screen**.

---

## Operations Cheat Sheet

- **Rotate 6-digit pairing PIN**:
  ```bash
  curl -sS --noproxy '*' "http://127.0.0.1:8789/api/auth/pair-info?refresh=true"
  ```
- **Health check (local + public tunnel)**:
  ```bash
  curl -sS --noproxy '*' "http://127.0.0.1:8789/api/health"
  REMOTE_URL="$(cat server/data/tunnel_url.txt 2>/dev/null || true)"
  [ -n "$REMOTE_URL" ] && curl -sS "${REMOTE_URL}/api/health"
  ```
- **Revoke all paired devices immediately**:
  ```bash
  curl -sS --noproxy '*' -X POST "http://127.0.0.1:8789/api/auth/revoke-all"
  ```

---

## Troubleshooting: Cloudflare `Error 1033` When Using VPN / Clash TUN Mode

If your Mac runs a proxy client (such as **Clash Verge / Mihomo / Surge**) with **TUN + Fake-IP mode** enabled, switching VPN profiles or restarting the proxy client can invalidate the `198.18.0.x` Fake-IPs cached in `cloudflared`'s memory (or route port `7844` through a node that resets it), resulting in **`Error 1033 Cloudflare Tunnel error`**.

**Permanent Fix (add a global bypass so `cloudflared` stays online across any VPN/node switch):**

1. Add Cloudflare Tunnel domains to `dns.fake-ip-filter`:
   ```yaml
   - "+.argotunnel.com"
   - "+.cftunnel.com"
   - "+.cfargotunnel.com"
   - "+.cloudflareaccess.com"
   ```
2. Prepend `DIRECT` rules at the top of `rules`:
   ```yaml
   - PROCESS-NAME,cloudflared,DIRECT
   - DOMAIN-SUFFIX,argotunnel.com,DIRECT
   - DOMAIN-SUFFIX,cftunnel.com,DIRECT
   - DOMAIN-SUFFIX,cfargotunnel.com,DIRECT
   - IP-CIDR,198.41.192.0/24,DIRECT,no-resolve
   - IP-CIDR,198.41.200.0/24,DIRECT,no-resolve
   ```
3. Reload your proxy config and restart `cloudflared` (`pkill -f "cloudflared tunnel"` — the built-in watchdog automatically respawns it within ~18s with 4 real HA edge connections).
