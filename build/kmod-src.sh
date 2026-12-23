#!/bin/bash
#
# AmneziaWG kernel module sources for awg-manager: build/out/kmod-src/ (one set for all architectures).
# The module is built on the server by DKMS; the package ships sources only.
# Pinned version: bump together with the VM test run.
# kmod-patches/ holds fixes not yet in the tag (each names its origin).
set -euo pipefail
cd "$(dirname "$0")"
AWG_KMOD_REF="${AWG_KMOD_REF:-63ed35de3d3f135b17e8eae0b84949e7700303be}"          # tag v3.1.20261113-02
AWG_KMOD_TAG="${AWG_KMOD_TAG:-v3.1.20261113-02}"
OUT="$PWD/out/kmod-src"
rm -rf "$OUT" && mkdir -p "$OUT"

docker run --rm -v "$OUT:/out" -v "$PWD/kmod-patches:/patches:ro" -e REF="$AWG_KMOD_REF" -e TAG="$AWG_KMOD_TAG" debian:trixie bash -euo pipefail -c '
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >/dev/null && apt-get install -y -qq git ca-certificates make >/dev/null
    git clone -q https://github.com/amnezia-vpn/amneziawg-linux-kernel-module /src && cd /src && git checkout -q "$REF"
    [ "$(git rev-parse "$TAG^{commit}")" = "$(git rev-parse HEAD)" ] || { echo "$TAG не совпадает с $REF"; exit 1; }
    patches=$(ls /patches/*.patch 2>/dev/null || true)
    for p in $patches; do git apply "$p"; done
    # the same file set the official amneziawg-dkms package puts in /usr/src (make dkms-install)
    make -s -C src DESTDIR=/out DKMSDIR=/ dkms-install >/dev/null
    cp COPYING /out/
    # own DKMS name, no clash with the amneziawg-dkms package; the module is the same amneziawg.ko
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
