#!/bin/bash
#
# AmneziaWG binaries for awg-manager per architecture: build/out/awg-ARCH/
#   amneziawg-go — Go, CGO_ENABLED=0, cross-compiled (static)
#   awg          — C, static on musl in Alpine: independent of the glibc version
#                  (a Debian 13 build does not run on Debian 12 or Ubuntu 22.04)
#   awg-quick    — bash script from amneziawg-tools
#
# Usage: build/binaries.sh amd64|arm64
set -euo pipefail
cd "$(dirname "$0")"
ARCH="${1:?amd64|arm64}"
# pinned versions: releases build from tested code; bump together with a test run
AWG_GO_REF="${AWG_GO_REF:-b5928efb6ca19f0153958460c3d141f04abc5c2e}"   # tag v3.1.20260828
AWG_TOOLS_REF="${AWG_TOOLS_REF:-v3.1.20260812}"
OUT="$PWD/out/awg-$ARCH"
mkdir -p "$OUT"

docker run --rm -v "$OUT:/out" -e GOARCH="$ARCH" -e AWG_GO_REF="$AWG_GO_REF" debian:trixie bash -euo pipefail -c '
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq >/dev/null && apt-get install -y -qq git golang-go ca-certificates >/dev/null
    git clone -q https://github.com/amnezia-vpn/amneziawg-go /src && cd /src && git checkout -q "$AWG_GO_REF"
    CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags "-s -w" -o /out/amneziawg-go .
    echo "amneziawg-go $(git describe --tags --always) ($(git rev-parse --short HEAD))" > /out/VERSIONS
'

docker run --rm --platform "linux/$ARCH" -v "$OUT:/out" -e AWG_TOOLS_REF="$AWG_TOOLS_REF" alpine:3.20 sh -euc '
    apk add -q build-base git linux-headers >/dev/null
    git clone -q --depth 1 --branch "$AWG_TOOLS_REF" https://github.com/amnezia-vpn/amneziawg-tools /src
    make -s -C /src/src LDFLAGS="-static" >/dev/null
    strip /src/src/wg
    install -m 755 /src/src/wg /out/awg
    install -m 755 /src/src/wg-quick/linux.bash /out/awg-quick
    echo "amneziawg-tools $AWG_TOOLS_REF" >> /out/VERSIONS
'
file "$OUT"/amneziawg-go "$OUT"/awg | sed "s|$OUT/||"
cat "$OUT/VERSIONS"
