# Antigravity Mobile Bridge Plugin (`antigravity-mobile-bridge`)

Official-spec Antigravity Plugin for controlling Antigravity Desktop from iPhone (zero `always_on` rules).

## Included Components

1. **Sidecar (`sidecars/mobile-bridge`)**: Auto-launches the local FastAPI gateway (`0.0.0.0:8789`) and Cloudflare HTTP/2 tunnel (works out of the box with free `trycloudflare.com` quick tunnels, or seamlessly upgrades to a permanent Named Tunnel via `server/data/tunnel.env`), with automatic crash and Wi-Fi-switch self-healing.
2. **Hooks (`hooks.json`)**:
   - `PreInvocation` (`./hooks/notify_activity.py`): Syncs live desktop activity, clears unread badges on desktop replies, and bypasses Python startup when `.bridge_alive` is absent;
   - `Stop` (`./hooks/notify_stop.py`): Pushes unread completion alerts to the mobile top-bar bell and refreshes live desktop connection credentials (guarded by `.bridge_alive`, raw loopback HTTP/1.1 socket);
   - `PreToolUse` (`./hooks/remote_approval.py`): Split matcher with sub-millisecond sentinel fast paths — mutating tools (`write_file|edit_file|invoke_subagent|run_workflow|call_mcp_tool`) short-circuit unless `.stop_active` is armed for dual-brake Stop, while `run_command` pre-filters high-risk patterns (including `\uXXXX` escapes) before invoking Python for one-tap remote approval on iPhone.
3. **Manual Skill (`skills/mobile-remote`)**: Invoke `/mobile-remote` anytime to check gateway/tunnel health, rotate 6-digit pairing PINs, or revoke all paired devices.
