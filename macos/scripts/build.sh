#!/bin/bash
# Builds "FinnOS Installer.app". Usage: scripts/build.sh [release|debug] [output folder]
# Set CODESIGN_IDENTITY to sign with a certificate. The default signature works on this Mac only.
set -euo pipefail
cd "$(dirname "$0")/.."

configuration=${1:-release}
out=${2:-artifacts}
app="$out/FinnOS Installer.app"
architectures=(--arch arm64 --arch x86_64)

scripts/fetch-engine.sh

# macOS has no zstd, and the engine needs it to unpack FinnOS.
zstd_version=1.5.7
zstd_sha256=eb33e51f49a15e023950cd7825ca74a4a2b43db8354825ac24fc1b7ee09e6fa3
zstd=.build/zstd-$zstd_version
if [ ! -x "$zstd/programs/zstd" ]; then
    archive=.build/zstd.tar.gz
    curl -fsSL --retry 3 "https://github.com/facebook/zstd/releases/download/v$zstd_version/zstd-$zstd_version.tar.gz" -o "$archive"
    echo "$zstd_sha256  $archive" | shasum -a 256 -c - >/dev/null
    rm -rf "$zstd"
    tar -xf "$archive" -C .build
    make -C "$zstd/programs" zstd-release HAVE_LZMA=0 HAVE_LZ4=0 HAVE_ZLIB=0 \
        CFLAGS="-O3 -arch arm64 -arch x86_64 -mmacosx-version-min=13.5" \
        LDFLAGS="-arch arm64 -arch x86_64 -mmacosx-version-min=13.5" ZSTD_NO_ASM=1 >/dev/null
fi

swift build -c "$configuration" "${architectures[@]}" --product FinnOSInstaller
binary="$(swift build -c "$configuration" "${architectures[@]}" --show-bin-path)/FinnOSInstaller"

rm -rf "$app"
mkdir -p "$app/Contents/"{MacOS,Helpers,Resources/Engine,Resources/Licenses}
cp "$binary" "$app/Contents/MacOS/"
cp "$zstd/programs/zstd" "$app/Contents/Helpers/"
cp Resources/Info.plist "$app/Contents/"
cp Resources/AppIcon.icns "$app/Contents/Resources/"
cp Engine/*.py ../shared/finnos-setup.sh "$app/Contents/Resources/Engine/"
cp -R .build/FinnOS "$app/Contents/Resources/Engine/"
cp "$zstd/LICENSE" "$app/Contents/Resources/Licenses/zstd.txt"
cp .build/FinnOS/LICENSE "$app/Contents/Resources/Licenses/FinnOS.txt"

identity=${CODESIGN_IDENTITY:--}
codesign --force --options runtime --sign "$identity" "$app/Contents/Helpers/zstd"
codesign --force --options runtime --sign "$identity" "$app"
codesign --verify --deep --strict "$app"
echo "$app"
