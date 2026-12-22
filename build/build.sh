#!/bin/bash
#
# Builds .deb packages into dist/.
#   build/build.sh                 all: wg-manager (all), awg-manager (amd64, arm64), awg-manager-panel (all)
#   build/build.sh awg amd64       one package (wg | awg ARCH | panel)
# The web panel is a separate package, awg-manager-panel: one per server, manages both services.
# AmneziaWG binaries come from build/out/awg-ARCH (built by build/binaries.sh if missing),
# kernel module sources from build/out/kmod-src (build/kmod-src.sh).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
VERSION="$(python3 -c 'import sys; sys.path.insert(0,"src"); import vpnmanager; print(vpnmanager.__version__)')"
MAINTAINER="${MAINTAINER:-vpn-managers maintainers <noreply@example.invalid>}"
HOMEPAGE="${HOMEPAGE:-https://github.com/sjotik/awg-manager}"
NODE_IMAGE="${NODE_IMAGE:-node:22-bookworm-slim}"     # UI build
DEB_IMAGE="${DEB_IMAGE:-debian:bookworm}"             # dpkg-deb
RELEASE_KEY_FILE="${RELEASE_KEY_FILE:-packaging/release-key.gpg}"
mkdir -p dist

# Web panel UI (Vue) is built in a node container, so the build host needs no node.
# Output: web/ui/dist, installed as /opt/awg-manager-panel/web.
build_ui() {
    [[ -n "${UI_BUILT:-}" ]] && return
    docker run --rm -v "$ROOT/web/ui:/ui" -v "$ROOT/docs:/docs:ro" -e DOCS_DIR=/docs -w /ui "$NODE_IMAGE" \
        sh -c 'npm ci --no-audit --no-fund --loglevel=error >/dev/null && npx vite build >/dev/null' \
        || { echo "не собран интерфейс панели" >&2; exit 1; }
    UI_BUILT=1
}

build_one() {
    local proto="$1" arch="$2"
    local pkg="${proto}-manager" title iface quick depends env
    if [[ "$proto" == awg ]]; then
        title=AmneziaWG; iface=awg0; quick="/opt/$pkg/bin/awg-quick"
        depends="python3 (>= 3.10), iproute2, nftables, procps, conntrack"
        env="Environment=PATH=/opt/$pkg/bin:/usr/sbin:/usr/bin:/sbin:/bin
Environment=WG_QUICK_USERSPACE_IMPLEMENTATION=/opt/$pkg/bin/amneziawg-go-run
Environment=WG_SUDO=1"
        [[ -x build/out/awg-$arch/awg ]] || build/binaries.sh "$arch"
        [[ -f build/out/kmod-src/dkms.conf ]] || build/kmod-src.sh
    elif [[ "$proto" == panel ]]; then
        pkg=awg-manager-panel; title=VPN; iface=""; quick=""
        depends="python3 (>= 3.10), iproute2, qrencode"         # client QR codes in the panel
        env=""
        [[ -s build/out/flags/de.png ]] || build/flags.sh
    else
        title=WireGuard; iface=wg0; quick=/usr/bin/wg-quick
        depends="python3 (>= 3.10), wireguard-tools, iproute2, nftables, procps"
        env=""
    fi

    local stage
    stage="$(mktemp -d)"
    chmod 755 "$stage"      # otherwise the package root gets 700 from mktemp
    local opt="$stage/opt/$pkg"
    mkdir -p "$opt/bin" "$opt/lib" "$stage/usr/bin" "$stage/lib/systemd/system" "$stage/DEBIAN"

    cp -r src/vpnmanager "$opt/lib/"
    find "$opt/lib" -name '__pycache__' -prune -exec rm -rf {} +

    subst() {
        sed -e "s|@PKG@|$pkg|g" -e "s|@ROOT@|/opt/$pkg|g" -e "s|@TITLE@|$title|g" -e "s|@IFACE@|$iface|g" \
            -e "s|@QUICK@|$quick|g" -e "s|@PROTO@|$proto|g" -e "s|@VERSION@|$VERSION|g" -e "s|@ARCH@|$arch|g" \
            -e "s|@MAINTAINER@|$MAINTAINER|g" -e "s|@HOMEPAGE@|$HOMEPAGE|g" -e "s|@DEPENDS@|$depends|g" "$1"
    }
    subst packaging/entry.py.in > "$opt/bin/$pkg"
    chmod 755 "$opt/bin/$pkg"
    ln -s "/opt/$pkg/bin/$pkg" "$stage/usr/bin/$pkg"

    unit() {   # unit template: the @ENV@ line becomes environment lines (none for wg)
        subst "packaging/systemd/$1.service.in" | ENV_LINES="$env" python3 -c '
import os, sys
env = os.environ["ENV_LINES"]
for line in sys.stdin:
    if line.strip() == "@ENV@":
        if env:
            print(env)
        continue
    sys.stdout.write(line)' > "$stage/lib/systemd/system/$2.service"
    }
    if [[ "$proto" == panel ]]; then
        # web panel: UI, outbound country flags (PNG 48×36, flag-icons, MIT), unprivileged unit
        # and the root helper behind a socket
        build_ui
        mkdir -p "$opt/web" && cp -R web/ui/dist/. "$opt/web/"
        mkdir -p "$opt/web/flags" && install -m 644 build/out/flags/*.png build/out/flags/LICENSE "$opt/web/flags/"
        find "$opt/web" -type d -exec chmod 755 {} + && find "$opt/web" -type f -exec chmod 644 {} +
        subst packaging/systemd/web.service.in > "$stage/lib/systemd/system/$pkg-web.service"
        subst packaging/systemd/helper.socket.in > "$stage/lib/systemd/system/$pkg-helper.socket"
        subst packaging/systemd/helper@.service.in > "$stage/lib/systemd/system/$pkg-helper@.service"
    else
        unit manager@ "$pkg@"
        subst packaging/systemd/collect.service.in > "$stage/lib/systemd/system/$pkg-collect.service"
        subst packaging/systemd/collect.timer.in > "$stage/lib/systemd/system/$pkg-collect.timer"
    fi

    # release signing public key: update install verifies SHA256SUMS.asc with it (build/release-key.sh)
    if [[ -s "$RELEASE_KEY_FILE" ]]; then
        mkdir -p "$opt/share" && install -m 644 "$RELEASE_KEY_FILE" "$opt/share/release-key.gpg"
    fi

    if [[ "$proto" == awg ]]; then
        install -m 755 "build/out/awg-$arch/amneziawg-go" "build/out/awg-$arch/awg" "build/out/awg-$arch/awg-quick" \
            packaging/amneziawg-go-run "$opt/bin/"
        install -m 644 "build/out/awg-$arch/VERSIONS" "$opt/VERSIONS"
        # kernel module sources, built on the server by DKMS (awg-manager engine kernel)
        mkdir -p "$opt/kmod" && cp -R build/out/kmod-src/. "$opt/kmod/"
        find "$opt/kmod" -type d -exec chmod 755 {} + && find "$opt/kmod" -type f -exec chmod 644 {} +
        unit outbound@ "$pkg-outbound@"    # cascade tunnels to exit servers (proto.cascade)
        unit cascade "$pkg-cascade"        # cascade rules at boot
        unit balancer "$pkg-balancer"      # cascade watcher: probes, outbound pick
    fi

    local deb_dir=packaging/debian
    [[ "$proto" == panel ]] && deb_dir=packaging/debian-panel
    subst "$deb_dir/control.in" > "$stage/DEBIAN/control"
    echo "Installed-Size: $(du -sk "$stage" | cut -f1)" >> "$stage/DEBIAN/control"
    for s in postinst prerm postrm; do
        subst "$deb_dir/$s" > "$stage/DEBIAN/$s"
        chmod 755 "$stage/DEBIAN/$s"
    done

    local deb="dist/${pkg}_${VERSION}_${arch}.deb"
    docker run --rm -v "$stage:/stage" -v "$ROOT/dist:/dist" "$DEB_IMAGE" \
        dpkg-deb --root-owner-group -Zxz --build /stage "/$deb" >/dev/null
    rm -rf "$stage"
    (cd dist && shasum -a 256 "$(basename "$deb")" > "$(basename "$deb").sha256")
    echo "собран: $deb"
}

case "${1:-all}" in
    all)   build_one wg all; build_one awg amd64; build_one awg arm64; build_one panel all ;;
    wg)    build_one wg all ;;
    awg)   build_one awg "${2:-amd64}" ;;
    panel) build_one panel all ;;
    *)     echo "usage: $0 [all | wg | awg amd64|arm64 | panel]"; exit 2 ;;
esac
