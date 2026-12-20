# Security Policy

## Supported Versions

**One Module Script** is currently preparing the `v1.0.0-beta.1` release line. Only the latest `1.0.0-beta.x` line (and `main`) receives active security fixes:

| Version | Supported |
| :--- | :--- |
| `1.0.0-beta.x` / `main` | :white_check_mark: Yes |
| `< 1.0.0-beta.1` (`0.2.x` – `0.4.0`) | :x: No (upgrade to `v1.0.0-beta.1` or `main`) |

## Reporting a Vulnerability Privately

**Please do NOT report security vulnerabilities through public GitHub Issues or Pull Requests.**

1. **Preferred channel (GitHub Private Vulnerability Reporting):**
   Open a private advisory at:
   **https://github.com/Elias136189/One-Module-Script/security/advisories/new**
2. **Direct email fallback:**
   If private advisory reporting is unavailable for your account, contact the maintainer at `tu-correo-privado@ejemplo.com` *(maintainer note: replace with your dedicated security alias if you prefer direct email in addition to GitHub Security Advisories)*.

### What to Include
- Affected component (`bridge.py`, `pc_agent_mcp.py`, `mod_loader.py`, `skill_loader.py`, `window_tools.py`, `engines/`, or `zeroscript-extension/`).
- Exact commit hash or tag (e.g. `v1.0.0-beta.1`) and Windows / browser version.
- Minimal step-by-step proof of concept (PoC) and expected security impact.

### Response Timeline (Target)
- **Initial acknowledgment:** within 72 hours.
- **Triage & reproduction:** within 7 days.
- **Coordinated fix & advisory:** patched on `main` and tagged in a new release before public disclosure.

## Security Model & Scope

### In-Scope Vulnerabilities
- **Cross-Origin / DNS-Rebinding bypasses** against local listeners (`127.0.0.1:17613` WebSocket bridge, `127.0.0.1:17624` SculptGL HTTP hub, `127.0.0.1:8765` local mailbox UI).
- **Workspace confinement escapes** in `pc_agent_mcp.py` (`pc_read`, `pc_write`, `pc_edit`, `pc_glob`, `pc_grep`, `pc_shell`) when `allow_outside_workspace` is `false` without triggering the native Windows approval dialog.
- **Arbitrary URL/URI protocol launching** via `pc_shell` or other MCP tools.
- **Approval or SHA-256 fingerprint bypasses** in `mod_loader.py` (`mods/`) or `skill_loader.py` (`skills/`), including symlink escapes or Zip Slip during GitHub downloads.
- **Bypassing per-capture Windows consent** or `window_blocked_processes` (password managers and cryptocurrency wallets) in `pc_screenshot`, `pc_window_capture`, or `pc_window_text`.
- **Manifest V3 privilege escalation** or unintended cross-site exposure in `zeroscript-extension/`.

### Out of Scope
- Actions explicitly approved by the local user in a browser or native Windows confirmation dialog.
- Environments where the user manually weakens security flags (e.g. setting `ZS_BRIDGE_ALLOW_ANY_ORIGIN=1`, `ZS_MOD_APPROVAL_MODE=allow`, or exposing `127.0.0.1` ports to external networks via port forwarding).
