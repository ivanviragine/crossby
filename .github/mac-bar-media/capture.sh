#!/usr/bin/env bash
# Temporary: render the menu bar app with sample quotas for the README.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BAR="$HERE/../../macos/CrossbyUsageBar"
OUT="$1"; mkdir -p "$OUT/native" "$OUT/real" ~/.crossby ~/.local/bin
APP="$BAR/dist/Crossby Usage.app"

"$BAR/build-app.sh" || exit 1

# 1. The app's own preview mode, one set per session percentage.
for pct in 62 68 74 79 83 88 91 93 96; do
  python3 "$HERE/sample.py" cache "$pct" > ~/.crossby/usage-cache.json
  "$APP/Contents/MacOS/CrossbyUsageBar" --render-preview "$OUT/native/$pct"
done

# 2. The real app in the real menu bar, fed by a stand-in `crossby`.
echo 74 > ~/.crossby/sample-percent
cat > ~/.local/bin/crossby <<STUB
#!/bin/sh
sleep 1
exec /usr/bin/env python3 "$HERE/sample.py" usage "\$(cat ~/.crossby/sample-percent)"
STUB
chmod +x ~/.local/bin/crossby
rm -f ~/.crossby/usage-cache.json
osascript -e 'tell application "System Events" to tell appearance preferences to set dark mode to true' || true
sw_vers; system_profiler SPDisplaysDataType | grep -iE 'resolution|looks' || true
open "$APP"; sleep 8
screencapture -x "$OUT/real/closed.png"

cat > /tmp/press.scpt <<'AS'
tell application "System Events"
  set bar to first process whose bundle identifier is "io.crossby.usagebar"
  tell bar
    repeat with m in menu bars
      repeat with i in menu bar items of m
        log (description of i as text) & " " & (position of i as text) & " " & (size of i as text)
      end repeat
    end repeat
    perform action "AXPress" of menu bar item 1 of menu bar (count of menu bars)
  end tell
end tell
AS
screencapture -v -V 16 "$OUT/real/open.mov" & rec=$!
sleep 3
osascript /tmp/press.scpt > "$OUT/real/press.log" 2>&1; cat "$OUT/real/press.log"
sleep 3
screencapture -x "$OUT/real/open-74.png"
echo 93 > ~/.crossby/sample-percent
osascript -e 'tell application "System Events" to tell (first process whose bundle identifier is "io.crossby.usagebar") to click (first button of window 1)' \
  > "$OUT/real/refresh.log" 2>&1
osascript -e 'tell application "System Events" to tell (first process whose bundle identifier is "io.crossby.usagebar") to get entire contents of window 1' \
  >> "$OUT/real/refresh.log" 2>&1; cut -c1-1500 "$OUT/real/refresh.log"
sleep 4
screencapture -x "$OUT/real/open-93.png"
wait "$rec"
pkill -x CrossbyUsageBar || true
find "$OUT" -type f -exec ls -la {} +
