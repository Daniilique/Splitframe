#!/bin/sh
# Builds the Mac helper into host/mac/out/. Needs macOS 13 or newer and Apple's command line tools
# (xcode-select --install).
#   build.sh              for this Mac's chip
#   build.sh --universal  for Apple chips and Intel
set -eu
cd "$(dirname "$0")"
mkdir -p out

build() {  # build <arch> <file>
    # Weakly linked, so that a macOS version without the virtual monitor's classes gives a message, not a crash.
    swiftc -O -swift-version 5 -target "$1-apple-macos13.0" \
        -import-objc-header CGVirtualDisplay.h \
        -Xlinker -weak_framework -Xlinker CoreGraphics \
        main.swift App.swift Clipboard.swift Input.swift Monitor.swift Sound.swift Stream.swift Test.swift -o "$2"
}

if [ "${1:-}" = "--universal" ]; then
    build arm64 out/arm64
    build x86_64 out/x86_64
    lipo -create out/arm64 out/x86_64 -output out/splitframe-mac
    rm out/arm64 out/x86_64
else
    build "$(uname -m)" out/splitframe-mac
fi
echo "Built $(pwd)/out/splitframe-mac"
