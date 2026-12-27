#!/bin/sh
# Builds the Mac helper into host/mac/out/. Needs macOS 13 or newer and Apple's command line tools
# (xcode-select --install).
set -eu
cd "$(dirname "$0")"
mkdir -p out
# Weakly linked, so that a macOS version without the virtual monitor's classes gives a message, not a crash.
swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos13.0" \
    -import-objc-header CGVirtualDisplay.h \
    -Xlinker -weak_framework -Xlinker CoreGraphics \
    main.swift Clipboard.swift Input.swift Monitor.swift Sound.swift Stream.swift Test.swift -o out/splitframe-mac
echo "Built $(pwd)/out/splitframe-mac"
