#!/bin/bash
#
# Исходники модуля ядра AmneziaWG для awg-manager: build/out/kmod-src/ (одни на все архитектуры).
# Модуль собирается на сервере через DKMS; в пакет кладутся только исходники.
# Версия закреплена: обновлять вместе с прогоном тестов в виртуальных машинах.
# Заплатки из kmod-patches/ — исправления, ещё не вошедшие в тег (в каждой указано, откуда она).
set -euo pipefail
cd "$(dirname "$0")"
AWG_KMOD_REF="${AWG_KMOD_REF:-4569c4c67f3a57414969260cafbbd04694fbaae0}"          # тег v3.1.20260906
AWG_KMOD_TAG="${AWG_KMOD_TAG:-v3.1.20260906}"
OUT="$PWD/out/kmod-src"
rm -rf "$OUT" && mkdir -p "$OUT"

docker run --rm -v "$OUT:/out" -v "$PWD/kmod-patches:/patches:ro" -e REF="$AWG_KMOD_REF" -e TAG="$AWG_KMOD_TAG" debian:trixie bash -euo pipefail -c '
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >/dev/null && apt-get install -y -qq git ca-certificates make >/dev/null
    git clone -q https://github.com/amnezia-vpn/amneziawg-linux-kernel-module /src && cd /src && git checkout -q "$REF"
    [ "$(git rev-parse "$TAG^{commit}")" = "$(git rev-parse HEAD)" ] || { echo "$TAG не совпадает с $REF"; exit 1; }
    patches=$(ls /patches/*.patch 2>/dev/null || true)
    for p in $patches; do git apply "$p"; done
    # тот же набор файлов, что кладёт в /usr/src официальный пакет amneziawg-dkms (make dkms-install)
    make -s -C src DESTDIR=/out DKMSDIR=/ dkms-install >/dev/null
    cp COPYING /out/
    # своё имя в DKMS: не пересекаемся с пакетом amneziawg-dkms; модуль тот же — amneziawg.ko
    cat > /out/dkms.conf <<CONF
PACKAGE_NAME="awg-manager-amneziawg"
PACKAGE_VERSION="${TAG#v}"
AUTOINSTALL=yes
BUILT_MODULE_NAME[0]="amneziawg"
DEST_MODULE_LOCATION[0]="/updates/dkms"
CONF
    echo "amneziawg-linux-kernel-module $TAG ($(git rev-parse --short HEAD))${patches:+ + $(basename -a $patches | paste -sd " " -)}" > /out/VERSION
    chown -R "$(stat -c %u:%g /out)" /out
'
cat "$OUT/VERSION"
