#!/bin/bash
#
# Облачный образ Debian для тестов в ВМ: tests/vm/cache/debian-NN-genericcloud-amd64.qcow2
# (скачивается один раз, проверяется по SHA512 с cloud.debian.org).
#   tests/vm/image.sh debian-12|debian-13|ubuntu-24.04
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in
    debian-12) code=bookworm ;;
    debian-13) code=trixie ;;
    ubuntu-24.04)
        # Ubuntu: свой адрес и SHA256
        mkdir -p cache && cd cache
        u=https://cloud-images.ubuntu.com/noble/current
        curl -sSfL -o SHA256SUMS-noble "$u/SHA256SUMS"
        sum=$(grep ' \*noble-server-cloudimg-amd64.img$' SHA256SUMS-noble | cut -d' ' -f1)
        name=ubuntu-24.04-genericcloud-amd64.qcow2
        if ! echo "$sum  $name" | shasum -a 256 -c - >/dev/null 2>&1; then
            curl -sSfL -o "$name" "$u/noble-server-cloudimg-amd64.img"
            echo "$sum  $name" | shasum -a 256 -c -
        fi
        echo "образ: tests/vm/cache/$name"; exit 0 ;;
    *) echo "usage: $0 debian-12|debian-13|ubuntu-24.04"; exit 2 ;;
esac
name="$1-genericcloud-amd64.qcow2"
url="https://cloud.debian.org/images/cloud/$code/latest"
mkdir -p cache && cd cache
curl -sSfL -o "SHA512SUMS-$code" "$url/SHA512SUMS"
if ! grep " $name\$" "SHA512SUMS-$code" | shasum -a 512 -c - >/dev/null 2>&1; then
    curl -sSfL -o "$name" "$url/$name"
    grep " $name\$" "SHA512SUMS-$code" | shasum -a 512 -c -
fi
echo "образ: tests/vm/cache/$name"
