# Crossby Usage (macOS Menu Bar App)

Native SwiftUI / AppKit menu bar app displaying live account quotas from `crossby usage --json`.

## Requirements
- macOS 14+
- Swift Command Line Tools (`xcode-select --install`)
- `crossby` CLI installed on `PATH` (including `~/.local/bin` or `/opt/homebrew/bin`)

## Quick Install (and Update)

Via Crossby CLI:

```bash
crossby bar install
```

Or without cloning the repository:

```bash
curl -fsSL https://raw.githubusercontent.com/ivanviragine/crossby/main/macos/CrossbyUsageBar/install.sh | bash
```

Both fetch only `macos/CrossbyUsageBar/`, build locally (so there is no Gatekeeper quarantine prompt), ad-hoc sign `Crossby Usage.app`, install it into `/Applications/`, and launch it. Pass `--no-open` or `--dest <dir>` to customize, or `--source macos/CrossbyUsageBar` to build from a local checkout.

## Manual Build

```bash
./build-app.sh
cp -R "dist/Crossby Usage.app" /Applications/
open "/Applications/Crossby Usage.app"
```

## Notes
- Reads and writes `~/.crossby/usage-cache.json` atomically (`0600`) for instant startup and offline fallback.
- Auto-refreshes every 5 minutes (configurable from the popover footer) and shortly after macOS wakes from sleep.
- Shows inline `session/overall%` values per tool pool in the menu bar strip, reset-horizon colors, external links to each provider's usage dashboard, and tool reordering (`⇅` button).
- Left-click the menu bar strip to open the popover; right-click (or Control-click) for quick actions.
- Launch at Login uses macOS `SMAppService.mainApp` and works once installed in `/Applications/`.
- Click the phone icon in the popover footer (or `Mobile Devices…` in the right-click menu) to connect a self-hosted [`relay/`](../../relay/README.md) Cloudflare Worker, push snapshots outbound, pair iOS/Android devices via one-time QR code, and revoke devices. The admin token is stored in macOS Keychain (`kSecAttrAccessibleWhenUnlockedThisDeviceOnly`); startup reads Keychain off the main thread so a prompt after an ad-hoc rebuild never freezes local refreshes. Click **Always Allow** (or disconnect and re-enter the token) after updating if Keychain prompts for the new binary signature.
