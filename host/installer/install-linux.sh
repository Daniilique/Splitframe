#!/bin/sh
# Adds Splitframe to the application menu and starts it at sign-in, for this user, from this folder.
#   install-linux.sh                 menu icon and autostart
#   install-linux.sh --no-autostart  menu icon only
#   install-linux.sh --uninstall     removes both (keeps the paired tablets in ~/.local/share/splitframe)
set -eu

repo=$(cd "$(dirname "$0")/../.." && pwd)
data=${XDG_DATA_HOME:-$HOME/.local/share}
menu=$data/applications/splitframe.desktop
icon=$data/icons/hicolor/scalable/apps/splitframe.svg
autostart=${XDG_CONFIG_HOME:-$HOME/.config}/autostart/splitframe.desktop

entry() {  # entry <extra options>
    cat <<END
[Desktop Entry]
Type=Application
Name=Splitframe
Comment=Use an Android tablet as a second monitor
Exec=/usr/bin/python3 "$repo/host/splitframe_host.py" --tray$1
Icon=splitframe
Terminal=false
Categories=Utility;
END
}

case "${1:-}" in
    --uninstall)
        rm -f "$menu" "$icon" "$autostart"
        echo "Removed Splitframe's menu icon and autostart."
        exit ;;
    ""|--no-autostart) ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
esac

mkdir -p "$(dirname "$menu")" "$(dirname "$icon")" "$(dirname "$autostart")"
cp "$repo/docs/images/logo.svg" "$icon"
entry " --show" > "$menu"
if [ "${1:-}" = "--no-autostart" ]; then
    rm -f "$autostart"
else
    entry "" > "$autostart"
fi
echo "Splitframe is in the application menu${1:+ (no autostart)}."
