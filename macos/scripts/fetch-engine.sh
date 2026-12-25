#!/bin/bash
# Copies the FinnOS engine this app uses from a fixed commit and checks every file.
set -euo pipefail
cd "$(dirname "$0")/.."

commit=$(sed -n 's/^# FinnOS //p' Engine/engine.sha256)
out=${1:-.build/FinnOS}
if [ -d "$out" ] && (cd "$out" && shasum -a 256 --quiet -c "$OLDPWD/Engine/engine.sha256" 2>/dev/null); then exit 0; fi

rm -rf "$out"
sed '/^#/d' Engine/engine.sha256 | while read -r _ file; do
    mkdir -p "$out/$(dirname "$file")"
    curl -fsSL --retry 3 "https://raw.githubusercontent.com/Finn-Technologies/FinnOS/$commit/$file" -o "$out/$file"
done
(cd "$out" && shasum -a 256 --quiet -c "$OLDPWD/Engine/engine.sha256")
chmod +x "$out"/tools/* "$out"/base/apple-silicon/*.sh
