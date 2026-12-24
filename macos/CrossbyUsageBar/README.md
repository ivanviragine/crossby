# Crossby Usage (macOS Menu Bar App)

Native SwiftUI / AppKit menu bar app displaying live account quotas from `crossby usage --json`.

## Requirements
- macOS 14+
- Swift Command Line Tools (`swift build`)
- `crossby` CLI installed on `PATH` (including `~/.local/bin` or `/opt/homebrew/bin`)

## Build & Install

```bash
chmod +x build-app.sh
./build-app.sh
cp -R "dist/Crossby Usage.app" /Applications/
open "/Applications/Crossby Usage.app"
```

## Notes
- Reads and writes `~/.crossby/usage-cache.json` atomically (`0600`) for instant startup and offline fallback.
- Auto-refreshes every 5 minutes (configurable from the popover footer) and shortly after macOS wakes from sleep.
- Left-click the menu bar strip to open the popover; right-click (or Control-click) for quick actions.
- Launch at Login uses macOS `SMAppService.mainApp` and works once installed in `/Applications/`.
