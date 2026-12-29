#!/bin/sh
# Opens an installed Splitframe.app like a user would, and checks that it runs, answers and quits.
#   mac_app.sh /Applications/Splitframe.app [screenshot.png]
# For GitHub's Macs: it skips the app's welcome and quits a Splitframe that's running.
set -eu
app=$1 picture=${2:-}
log="$HOME/Library/Application Support/Splitframe/Splitframe.log"
fail() { echo "FAILED: $1"; cat "$log" 2> /dev/null; exit 1; }
within() {  # within <seconds> <command...>
    seconds=$1; shift
    while ! "$@" > /dev/null 2>&1; do
        [ "$seconds" -gt 0 ] || return 1
        seconds=$((seconds - 1)); sleep 1
    done
}
pages() { [ "$(grep -c 'Opening the status page' "$log")" -ge "$1" ]; }
gone() { ! pgrep -f "$app/Contents/"; }

defaults write dev.splitframe.mac welcomed -bool true
rm -f "$log"
open "$app"
within 60 grep -q 'Listening on port 8790' "$log" || fail "it didn't start"
curl -fsS http://127.0.0.1:8790/ | grep -q 'Download the app' || fail "it doesn't hand out the app"
[ "$(pgrep -f "$app/Contents/MacOS/Splitframe" | wc -l)" -eq 1 ] || fail "it doesn't run exactly once"
sleep 3
[ -z "$picture" ] || screencapture -x "$picture" || true
open "$app" || fail "opening it while it runs failed"
within 10 pages 1 || fail "opening it again didn't open the status page"
osascript -e 'quit app "Splitframe"' || fail "it can't be quit"
within 10 gone || fail "something still runs: $(pgrep -fl "$app/Contents/")"
grep -q 'Quitting' "$log" || fail "the host didn't quit by itself"

# (Right after it quit, macOS can still be busy with that and refuse with error -600.)
within 10 open "$app" || fail "it can't be opened after quitting"
within 60 grep -q 'Listening on port 8790' "$log" || fail "it didn't start again"
pkill -KILL -f "$app/Contents/MacOS/Splitframe"
within 10 gone || fail "the host outlived the app"
cat "$log"
echo OK
