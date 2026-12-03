# Antigravity Mobile Bridge Plugin (`antigravity-mobile-bridge`)

Official-spec Antigravity Plugin for controlling Antigravity Desktop from iPhone (zero `always_on` rules).

## Included Components

1. **Sidecar (`sidecars/mobile-bridge`)**: Auto-launches the local FastAPI gateway (`0.0.0.0:8789`) and Cloudflare HTTP/2 tunnel (works out of the box with free `trycloudflare.com` quick tunnels, or seamlessly upgrades to a permanent Named Tunnel via `server/data/tunnel.env`), with automatic crash and Wi-Fi-switch self-healing.
2. **Hooks (`hooks.json`)**:
   - `Stop` (`./hooks/notify_stop.py`): Pushes unread completion alerts to the mobile top-bar bell and refreshes live desktop connection credentials;
   - `PreToolUse` (`./hooks/remote_approval.py`): Intercepts high-risk `run_command` operations (`rm -rf`, `sudo`, `git push`, etc.) for one-tap remote approval on iPhone when connected (falls back silently in `<2ms` to desktop confirmation when mobile is offline).
3. **Manual Skill (`skills/mobile-remote`)**: Invoke `/mobile-remote` anytime to check gateway/tunnel health, rotate 6-digit pairing PINs, or revoke all paired devices.
