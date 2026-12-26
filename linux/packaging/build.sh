#!/bin/bash
# Builds the package for the distribution this runs on, into linux/artifacts.
# build.sh deb|rpm|arch
set -euo pipefail
LINUX="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(sed -n 's/^Version: *//p' "$LINUX/packaging/fedora/finnos-installer.spec")"
NAME="finnos-installer-$VERSION"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$LINUX/artifacts" "$WORK/$NAME"

# Only what the packages need, so the source does not depend on the other apps.
tar -C "$LINUX/.." --exclude=linux/artifacts --exclude=__pycache__ -c LICENSE docs linux shared | tar -C "$WORK/$NAME" -x
SOURCE="$WORK/$NAME.tar.gz"
tar -C "$WORK" -czf "$SOURCE" "$NAME"

case "${1:-}" in
    deb)
        cp -r "$LINUX/packaging/debian" "$WORK/$NAME/debian"
        (cd "$WORK/$NAME" && dpkg-buildpackage --build=binary --no-sign)
        cp "$WORK"/*.deb "$LINUX/artifacts/"
        ;;
    rpm)
        rpmbuild -bb --define "_topdir $WORK/rpm" --define "_sourcedir $WORK" "$LINUX/packaging/fedora/finnos-installer.spec"
        find "$WORK/rpm/RPMS" -name '*.rpm' -exec cp {} "$LINUX/artifacts/" \;
        ;;
    arch)
        cp "$LINUX/packaging/arch/PKGBUILD" "$WORK/"
        (cd "$WORK" && PKGDEST="$LINUX/artifacts" makepkg --nodeps --clean)
        ;;
    *)
        echo "Usage: build.sh deb|rpm|arch" >&2
        exit 2
        ;;
esac
ls "$LINUX/artifacts"
