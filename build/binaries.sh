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
AWG_GO_REF="${AWG_GO_REF:-1015ffbe5c7c17b1911521bdd9c8f63b8bfc5c11}"   # tag v3.1.20261221
# Go from the official image (Debian's golang-go lags behind security releases); GOTOOLCHAIN=local keeps it
GO_IMAGE="${GO_IMAGE:-golang:1.27-trixie}"
# dependency bumps over upstream go.mod: fixed vulnerabilities (govulncheck)
GO_DEPS="${GO_DEPS:-golang.org/x/net@v0.65.0 golang.org/x/crypto@v0.62.0 github.com/quic-go/quic-go@v0.67.0}"
AWG_TOOLS_REF="${AWG_TOOLS_REF:-v3.1.20260812}"
OUT="$PWD/out/awg-$ARCH"
mkdir -p "$OUT"

docker run --rm -v "$OUT:/out" -e GOARCH="$ARCH" -e AWG_GO_REF="$AWG_GO_REF" -e GO_DEPS="$GO_DEPS" \
    -e GOTOOLCHAIN=local "$GO_IMAGE" bash -euo pipefail -c '
    git clone -q https://github.com/amnezia-vpn/amneziawg-go /src && cd /src && git checkout -q "$AWG_GO_REF"
    # shellcheck disable=SC2086  # GO_DEPS is a word list
    go get $GO_DEPS >/dev/null 2>&1 && go mod tidy >/dev/null 2>&1
    CGO_ENABLED=0 GOOS=linux go build -trimpath -ldflags "-s -w" -o /out/amneziawg-go .
    echo "amneziawg-go $(git describe --tags --always) ($(git rev-parse --short HEAD)), $(go version | cut -d" " -f3)" > /out/VERSIONS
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
