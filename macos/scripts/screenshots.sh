#!/bin/bash
# Takes a picture of every page in light and dark mode. Needs a debug build and permission to record the screen.
# The pages show the made-up Mac from Tests/fixtures/make.py, except check-this-mac, which shows the real one.
set -euo pipefail
cd "$(dirname "$0")/.."

app=".build/debug-app/FinnOS Installer.app/Contents/MacOS/FinnOSInstaller"
out=${1:-artifacts/screenshots}
mkdir -p "$out"
fixtures=$(mktemp -d)
swiftc -O scripts/window-id.swift -o "$fixtures/window-id"

shoot() { # name, page, phase, mac
    local name=$1 page=$2 phase=${3:-} pid window
    python3 -B Tests/fixtures/make.py "$fixtures/mac" "$phase" "${4:-arm}"
    if [ "$page" = real ]; then
        FINNOS_APPEARANCE=$style "$app" & pid=$!
    else
        if [ "$page" = missing ]; then cp Tests/fixtures/releases-v0.0.3.json "$fixtures/mac/releases.json"; page=check; fi
        FINNOS_FIXTURE="$fixtures/mac" FINNOS_PAGE="$page" FINNOS_APPEARANCE=$style "$app" & pid=$!
    fi
    window=$("$fixtures/window-id" "$pid")
    sleep 5
    screencapture -x -l "$window" "$out/$name-$style.png"
    kill "$pid"
    wait "$pid" 2>/dev/null || true
}

for style in light dark; do
    shoot 0-check-this-mac real
    shoot 1-check-not-published missing
    shoot 2-check-ready check
    shoot 3-space space
    shoot 4-review review
    shoot 5-progress-download download
    shoot 6-progress-disk copy
    shoot 7-restart status staged
    shoot 8-check-whether-it-works status unconfirmed
    shoot 9-installed status installed
    shoot 10-failed status failed
    shoot 11-interrupted status installing
    shoot intel-1-check check "" intel
    shoot intel-2-check-t2-not-published missing "" t2
    shoot intel-3-check-t2-recovery check "" t2-image
    shoot intel-4-space space "" intel
    shoot intel-5-review review "" intel
    shoot intel-6-progress copy "" intel
    shoot intel-7-restart status staged intel
    shoot intel-8-ready-to-finish status success intel
    shoot intel-9-failed status failed intel
    shoot intel-10-installed status installed intel
    shoot intel-11-check-chip-unknown check "" chip-unknown
    shoot intel-12-removed removed "" intel
done
rm -rf "$fixtures"
