#!/bin/sh
# Builds out/Splitframe-<version>.dmg: Splitframe.app for Macs with Apple chips and Intel, with everything inside:
# Python, FFmpeg, adb and the Android app. Runs on a Mac with Apple's command line tools.
#   build-mac.sh <apk> <version> [versionCode] [releaseUrl]
# versionCode and releaseUrl are as in build.ps1. With "play" for <apk>, the app isn't inside: tablets get it from Google Play.
#
# The app has no Apple developer signature (only an "ad hoc" one), so macOS asks the user to confirm it once.
set -eu

if [ $# -lt 2 ]; then echo "Usage: build-mac.sh <apk> <version> [versionCode] [releaseUrl]" >&2; exit 2; fi
apk=$1 version=$2 code=${3:-0} url=${4:-}
case "$version" in *[!0-9A-Za-z.-]*) echo "Not a version: $version" >&2; exit 2 ;; esac
case "$url" in ""|https://github.com/*) ;; *) echo "The release URL must be a https://github.com/ link" >&2; exit 2 ;; esac
case "$version" in
    [0-9]*) name=$version plist_version=${version%%-*} ;;
    *) name="" plist_version=0.0.0 ;;  # a build that isn't a release
esac

# Update a dependency: change its URL and hash (shasum -a 256) together.
PYTHON=https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.14.11%2B20261215
PYTHON_ARM_SHA=31560ea435133f1f81691492e56a84471e618ce242a835eb87e24c79c57c993c
PYTHON_INTEL_SHA=9e108fdb39f20ebcd1e618c3ece8d34e9b98731429e5f81729c867e94604b191
FFMPEG=https://ffmpeg.org/releases/ffmpeg-8.1.4.tar.xz  # (its signature by FFmpeg's release key was checked)
FFMPEG_SHA=8155bdaf6640bfcec206d543a152832d1737a225eb64edf7d9e4f912f0f04bac
ADB=https://dl.google.com/android/repository/platform-tools_r37.0.4-darwin.zip
ADB_SHA=afc79bd65189cd57bbd55ee86cecbf5ceac7df986eb44c089fe20b2797112045

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
[ "$apk" = play ] || apk=$(cd "$(dirname "$apk")" && pwd)/$(basename "$apk")
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
umask 022

download() {  # download <url> <sha256> <file>
    curl -fsSL --retry 3 -o "$work/$3" "$1"
    echo "$2  $work/$3" | shasum -a 256 -c - > /dev/null || { echo "$1 doesn't match its pinned hash" >&2; exit 1; }
}
download "$PYTHON-aarch64-apple-darwin-install_only_stripped.tar.gz" $PYTHON_ARM_SHA python-arm64.tar.gz
download "$PYTHON-x86_64-apple-darwin-install_only_stripped.tar.gz" $PYTHON_INTEL_SHA python-x86_64.tar.gz
download $FFMPEG $FFMPEG_SHA ffmpeg.tar.xz
download $ADB $ADB_SHA adb.zip

app=$work/dmg/Splitframe.app
contents=$app/Contents host=$app/Contents/Resources/host licenses=$app/Contents/Resources/licenses
mkdir -p "$contents/MacOS" "$contents/Helpers" "$host/bin" "$licenses"

echo "Building the app"
sh "$repo/host/mac/build.sh" --universal
cp "$repo/host/mac/out/splitframe-mac" "$contents/MacOS/Splitframe"
# The same program, on its own: as a part of the app, macOS would take it for a second Splitframe.
cp "$repo/host/mac/out/splitframe-mac" "$contents/Helpers/splitframe-mac"
swift "$repo/host/mac/icon.swift" "$repo/docs/images/logo.svg" "$work/Splitframe.iconset"
iconutil -c icns "$work/Splitframe.iconset" -o "$contents/Resources/Splitframe.icns"
cat > "$contents/Info.plist" <<END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleIdentifier</key><string>dev.splitframe.mac</string>
    <key>CFBundleName</key><string>Splitframe</string>
    <key>CFBundleExecutable</key><string>Splitframe</string>
    <key>CFBundleIconFile</key><string>Splitframe</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$plist_version</string>
    <key>CFBundleVersion</key><string>$plist_version</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>LSUIElement</key><true/>
    <key>NSLocalNetworkUsageDescription</key><string>Your tablet finds and connects to this Mac over your network.</string>
</dict>
</plist>
END
plutil -lint "$contents/Info.plist" > /dev/null

# FFmpeg with only what Splitframe uses: raw pictures in, H.264 from the Mac's own encoder out.
echo "Building FFmpeg"
mkdir "$work/ffmpeg"
tar -xf "$work/ffmpeg.tar.xz" -C "$work/ffmpeg" --strip-components 1
for arch in arm64 x86_64; do
    mkdir "$work/ffmpeg-$arch"
    (
        cd "$work/ffmpeg-$arch"
        { ../ffmpeg/configure --arch=$arch --target-os=darwin --enable-cross-compile --cc="clang -arch $arch" \
            --extra-cflags=-mmacosx-version-min=13.0 --extra-ldflags=-mmacosx-version-min=13.0 \
            --disable-x86asm --disable-autodetect --disable-everything --disable-doc --disable-debug --disable-network \
            --disable-ffplay --disable-ffprobe --enable-videotoolbox --enable-encoder=h264_videotoolbox \
            --enable-decoder=rawvideo,wrapped_avframe --enable-demuxer=rawvideo --enable-muxer=flv \
            --enable-indev=lavfi --enable-filter=testsrc2,scale,format,null --enable-protocol=pipe,file \
            && make -j"$(sysctl -n hw.ncpu)" ffmpeg; } > log 2>&1 || { tail -40 log >&2; exit 1; }
    )
done
lipo -create "$work/ffmpeg-arm64/ffmpeg" "$work/ffmpeg-x86_64/ffmpeg" -output "$host/bin/ffmpeg"
strip "$host/bin/ffmpeg"
cp "$work/ffmpeg/COPYING.LGPLv2.1" "$licenses/ffmpeg.txt"

unzip -q "$work/adb.zip" platform-tools/adb platform-tools/NOTICE.txt -d "$work"
cp "$work/platform-tools/adb" "$host/bin/adb"
cp "$work/platform-tools/NOTICE.txt" "$licenses/adb.txt"

echo "Adding Python"
python=$contents/Resources/python
for arch in arm64 x86_64; do
    mkdir "$work/python-$arch"
    tar -xzf "$work/python-$arch.tar.gz" -C "$work/python-$arch" --strip-components 1
done
lib=lib/python3.14
mkdir -p "$python/bin" "$python/lib"
cp -R "$work/python-arm64/$lib" "$python/$lib"
cp "$python/$lib/LICENSE.txt" "$licenses/python.txt"
for unused in site-packages idlelib turtledemo tkinter ensurepip test venv pydoc_data config-3.14-darwin \
              lib-dynload/_tkinter.cpython-314-darwin.so; do
    rm -rf "${python:?}/$lib/$unused"
done
find "$python" -name __pycache__ -prune -exec rm -rf {} +
lipo -create "$work/python-arm64/bin/python3.14" "$work/python-x86_64/bin/python3.14" -output "$python/bin/python3"
for module in "$python/$lib"/lib-dynload/*.so; do
    file=$lib/lib-dynload/$(basename "$module")
    lipo -create "$work/python-arm64/$file" "$work/python-x86_64/$file" -output "$module"
done

for file in splitframe_host.py splitframe_security.py splitframe_power.py splitframe_capture.py splitframe_mac.py splitframe_mac_tray.py; do
    cp "$repo/host/$file" "$host/$file"
done
cp -R "$repo/host/fonts" "$host/fonts"
printf %s "$version" > "$host/version.txt"
# The host reads the app's version from this, and checks the app's hash before pointing tablets at the link.
if [ "$apk" != play ] && [ -n "$url" ]; then
    link=$(printf ', "releaseUrl": "%s", "sha256": "%s"' "$url" "$(shasum -a 256 "$apk" | cut -d' ' -f1)")
else
    link=""
fi
if [ "$apk" = play ]; then
    echo '{"playUrl": "https://play.google.com/store/apps/details?id=dev.splitframe"}' > "$host/app.json"
else
    cp "$apk" "$host/Splitframe.apk"
    printf '{"versionCode": %d, "versionName": "%s"%s}\n' "$code" "$name" "$link" > "$host/app.json"
fi
cp "$repo/LICENSE" "$licenses/splitframe.txt"

echo "Signing"
for file in "$host/bin/ffmpeg" "$python/bin/python3" "$python/$lib"/lib-dynload/*.so "$contents/Helpers/splitframe-mac"; do
    codesign --force --sign - "$file" 2> /dev/null
done
# Compiled beforehand: Python may not write inside the app.
"$python/bin/python3" -E -s -m compileall -q --invalidation-mode unchecked-hash "$python/$lib" "$host"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"

ln -s /Applications "$work/dmg/Applications"
mkdir -p "$repo/out"
dmg=$repo/out/Splitframe-$version.dmg
rm -f "$dmg"
for try in 1 2 3; do  # ("Resource busy" now and then)
    hdiutil create -quiet -volname Splitframe -srcfolder "$work/dmg" -format UDZO "$dmg" && break
    [ $try -lt 3 ] || exit 1
    sleep 3
done
echo "Built out/Splitframe-$version.dmg ($(du -h "$dmg" | cut -f1 | tr -d ' '))"
