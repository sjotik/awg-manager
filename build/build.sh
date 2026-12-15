#!/bin/bash
#
# Сборка пакетов .deb в dist/.
#   build/build.sh                 все пакеты: wg-manager (all), awg-manager (amd64, arm64)
#   build/build.sh awg amd64       один пакет
# Бинарники AmneziaWG берутся из build/out/awg-ARCH (если нет — собираются build/binaries.sh),
# исходники модуля ядра — из build/out/kmod-src (build/kmod-src.sh).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
VERSION="$(python3 -c 'import sys; sys.path.insert(0,"src"); import vpnmanager; print(vpnmanager.__version__)')"
MAINTAINER="${MAINTAINER:-vpn-managers maintainers <noreply@example.invalid>}"
HOMEPAGE="${HOMEPAGE:-https://github.com/sjotik/awg-manager}"
mkdir -p dist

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
    else
        title=WireGuard; iface=wg0; quick=/usr/bin/wg-quick
        depends="python3 (>= 3.10), wireguard-tools, iproute2, nftables, procps"
        env=""
    fi

    local stage
    stage="$(mktemp -d)"
    chmod 755 "$stage"      # иначе корень пакета получит 700 от mktemp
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

    unit() {   # шаблон юнита: строка @ENV@ заменяется строками окружения (у wg их нет)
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
    unit manager@ "$pkg@"
    subst packaging/systemd/collect.service.in > "$stage/lib/systemd/system/$pkg-collect.service"
    subst packaging/systemd/collect.timer.in > "$stage/lib/systemd/system/$pkg-collect.timer"

    if [[ "$proto" == awg ]]; then
        install -m 755 "build/out/awg-$arch/amneziawg-go" "build/out/awg-$arch/awg" "build/out/awg-$arch/awg-quick" \
            packaging/amneziawg-go-run "$opt/bin/"
        install -m 644 "build/out/awg-$arch/VERSIONS" "$opt/VERSIONS"
        # исходники модуля ядра: собираются на сервере через DKMS (awg-manager engine kernel)
        mkdir -p "$opt/kmod" && cp -R build/out/kmod-src/. "$opt/kmod/"
        find "$opt/kmod" -type d -exec chmod 755 {} + && find "$opt/kmod" -type f -exec chmod 644 {} +
        unit outbound@ "$pkg-outbound@"    # туннели каскада к выходным серверам (proto.cascade)
        unit cascade "$pkg-cascade"        # правила каскада при загрузке
        unit balancer "$pkg-balancer"      # наблюдатель каскада: пробы, выбор outbound'а
    fi

    subst packaging/debian/control.in > "$stage/DEBIAN/control"
    echo "Installed-Size: $(du -sk "$stage" | cut -f1)" >> "$stage/DEBIAN/control"
    for s in postinst prerm postrm; do
        subst "packaging/debian/$s" > "$stage/DEBIAN/$s"
        chmod 755 "$stage/DEBIAN/$s"
    done

    local deb="dist/${pkg}_${VERSION}_${arch}.deb"
    docker run --rm -v "$stage:/stage" -v "$ROOT/dist:/dist" debian:bookworm \
        dpkg-deb --root-owner-group -Zxz --build /stage "/$deb" >/dev/null
    rm -rf "$stage"
    (cd dist && shasum -a 256 "$(basename "$deb")" > "$(basename "$deb").sha256")
    echo "собран: $deb"
}

case "${1:-all}" in
    all) build_one wg all; build_one awg amd64; build_one awg arm64 ;;
    wg)  build_one wg all ;;
    awg) build_one awg "${2:-amd64}" ;;
    *)   echo "usage: $0 [all | wg | awg amd64|arm64]"; exit 2 ;;
esac
