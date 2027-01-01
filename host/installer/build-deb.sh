#!/bin/sh
# Builds out/Splitframe-<version>.deb: Splitframe for Ubuntu and Kubuntu, with the Android app inside. What it needs
# (Python, FFmpeg, GStreamer...) comes from the system's own packages. Needs dpkg-deb.
#   build-deb.sh <apk> <version> [versionCode] [releaseUrl]
# versionCode and releaseUrl are as in build.ps1. With "play" for <apk>, the app isn't inside: tablets get it from Google Play.
set -eu

if [ $# -lt 2 ]; then echo "Usage: build-deb.sh <apk> <version> [versionCode] [releaseUrl]" >&2; exit 2; fi
apk=$1 version=$2 code=${3:-0} url=${4:-}
case "$version" in *[!0-9A-Za-z.-]*) echo "Not a version: $version" >&2; exit 2 ;; esac
case "$url" in ""|https://github.com/*) ;; *) echo "The release URL must be a https://github.com/ link" >&2; exit 2 ;; esac
case "$version" in
    [0-9]*) name=$version package_version=$(echo "$version" | tr - '~') ;;  # 1.2.0~beta1 is older than 1.2.0
    *) name="" package_version="0~$(echo "$version" | tr - .)" ;;  # a build that isn't a release
esac

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
umask 022
chmod 755 "$stage"
app=$stage/usr/lib/splitframe

for file in splitframe_host.py splitframe_security.py splitframe_power.py splitframe_capture.py splitframe_linux.py \
        splitframe_linux_pen.py splitframe_linux_tray.py; do
    install -D -m 644 "$repo/host/$file" "$app/$file"
done
install -D -m 644 -t "$app/fonts" "$repo/host/fonts/PublicSans.ttf" "$repo/host/fonts/OFL.txt"
printf %s "$version" > "$app/version.txt"
# The host reads the app's version from this, and checks the app's hash before pointing tablets at the link.
if [ "$apk" != play ] && [ -n "$url" ]; then
    link=$(printf ', "releaseUrl": "%s", "sha256": "%s"' "$url" "$(sha256sum "$apk" | cut -d' ' -f1)")
else
    link=""
fi
if [ "$apk" = play ]; then
    echo '{"playUrl": "https://play.google.com/store/apps/details?id=dev.splitframe"}' > "$app/app.json"
else
    install -m 644 "$apk" "$app/Splitframe.apk"
    printf '{"versionCode": %d, "versionName": "%s"%s}\n' "$code" "$name" "$link" > "$app/app.json"
fi

mkdir -p "$stage/usr/bin"
cat > "$stage/usr/bin/splitframe" <<'END'
#!/bin/sh
exec /usr/bin/python3 /usr/lib/splitframe/splitframe_host.py "$@"
END
chmod 755 "$stage/usr/bin/splitframe"

entry() {  # entry <extra options>
    cat <<END
[Desktop Entry]
Type=Application
Name=Splitframe
Comment=Use an Android tablet as a second monitor
Exec=/usr/bin/splitframe --tray$1
TryExec=/usr/bin/splitframe
Icon=splitframe
Terminal=false
Categories=Utility;
END
}
mkdir -p "$stage/usr/share/applications" "$stage/etc/xdg/autostart"
entry " --show" > "$stage/usr/share/applications/splitframe.desktop"
entry "" > "$stage/etc/xdg/autostart/splitframe.desktop"
install -D -m 644 "$repo/docs/images/logo.svg" "$stage/usr/share/icons/hicolor/scalable/apps/splitframe.svg"
install -D -m 644 "$repo/LICENSE" "$stage/usr/share/doc/splitframe/copyright"

install -D -m 644 "$here/70-splitframe.rules" "$stage/usr/lib/udev/rules.d/70-splitframe.rules"

# For whoever turned Ubuntu's firewall on: sudo ufw allow Splitframe
mkdir -p "$stage/etc/ufw/applications.d"
cat > "$stage/etc/ufw/applications.d/splitframe" <<'END'
[Splitframe]
title=Splitframe
description=Lets tablets find this PC and connect to it
ports=8790/tcp|8791/udp
END

mkdir "$stage/DEBIAN"
cat > "$stage/DEBIAN/control" <<END
Package: splitframe
Version: $package_version
Architecture: all
Maintainer: Daniilique <72324465+Daniilique@users.noreply.github.com>
Installed-Size: $(du -sk --exclude=DEBIAN "$stage" | cut -f1)
Depends: python3 (>= 3.8), python3-gi, gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gstreamer1.0-plugins-base, gstreamer1.0-pipewire, ffmpeg, pulseaudio-utils, libnotify-bin, xdg-utils
Recommends: gstreamer1.0-plugins-extra | gstreamer1.0-plugins-bad, adb, android-sdk-platform-tools-common
Suggests: intel-media-va-driver-non-free
Section: utils
Priority: optional
Homepage: https://github.com/Daniilique/Splitframe
Description: Use an Android tablet as a second monitor
 Adds a virtual monitor to the desktop and shows it on an Android tablet or
 phone, over Wi-Fi or USB, with touch, pen, keyboard, sound and shared clipboard.
 The tablet gets the app from this PC. Tested on KDE Plasma.
END
printf '%s\n' /etc/ufw/applications.d/splitframe /etc/xdg/autostart/splitframe.desktop > "$stage/DEBIAN/conffiles"
cat > "$stage/DEBIAN/prerm" <<'END'
#!/bin/sh
set -e
if [ "$1" = remove ]; then  # (an update leaves the running copy alone, so it doesn't cut off a tablet)
    pkill -f '^/usr/bin/python3 /usr/lib/splitframe/splitframe_host\.py' || true
fi
rm -rf /usr/lib/splitframe/__pycache__
END
cat > "$stage/DEBIAN/postinst" <<'END'
#!/bin/sh
set -e
if [ "$1" = configure ] && [ -d /run/udev ]; then  # so the pen has pressure without a restart
    udevadm control --reload || true
    udevadm trigger --sysname-match=uinput || true
fi
END
chmod 755 "$stage/DEBIAN/prerm" "$stage/DEBIAN/postinst"

mkdir -p "$repo/out"
dpkg-deb --root-owner-group -Zxz --build "$stage" "$repo/out/Splitframe-$version.deb" > /dev/null
echo "Built out/Splitframe-$version.deb"
