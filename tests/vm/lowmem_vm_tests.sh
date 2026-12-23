#!/bin/bash
#
# Kernel module build on a low-memory server (512 MB, no swap): setup adds temporary swap for the build,
# the module builds, the swap is removed afterwards, no OOM.
#   tests/vm/lowmem_vm_tests.sh [image.qcow2]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1
IMG="${1:-$PWD/cache/debian-13-genericcloud-amd64.qcow2}"
PKG=awg-manager
DMS=awg-manager-amneziawg
DEB=$(ls ../../dist/${PKG}_*_amd64.deb 2>/dev/null | sort -V | tail -n 1)
[[ -n "$DEB" ]] || { echo "нет пакета в dist/: build/build.sh awg amd64"; exit 1; }
export VM_MEM=512

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s [%s]\033[0m\n' "$1" "$(date +%H:%M:%S)"; }
vm()   { ./vm.sh ssh "$1"; }

./vm.sh down; ./vm.sh up "$IMG" || { echo "ВМ не поднялась"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './vm.sh down' EXIT
# shellcheck disable=SC2094  # reads the local file, writes a remote one
vm "cat > /root/$(basename "$DEB")" < "$DEB"
vm "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq /root/$(basename "$DEB") >/dev/null 2>&1"
WAN=$(vm "ip route show default | awk '{print \$5; exit}'")

# ======================================================================
section "Машина: 512 МБ памяти, swap нет"
mem=$(vm "awk '/MemTotal/ {print int(\$2/1024)}' /proc/meminfo")
check "памяти меньше 1 ГБ (${mem} МБ)" test "$mem" -lt 1000
eq "$(vm 'swapon --show --noheadings')" "" "swap выключен"
vm "dmesg -C"

section "setup --engine kernel собирает модуль с временным swap"
out=$(vm "$PKG setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface $WAN --endpoint 10.200.0.1 --dns 1.1.1.1 --qr no --engine kernel 2>&1"); rc=$?
eq "$rc" 0 "setup --engine kernel"
check "сообщение о временном swap" has "$out" "временно включаю swap"
check "без предупреждения «не удалось включить swap»" bash -c "! grep -q 'не удалось включить swap' <<< \"\$1\"" _ "$out"
check "модуль собран и установлен через DKMS" vm "dkms status -m $DMS -k \$(uname -r) | grep -q installed"
check "awg0 работает на модуле ядра" vm "ip -d link show awg0 | grep -qw amneziawg"
eq "$(vm 'systemctl is-active awg-manager@awg0.service')" active "служба запущена"

section "После сборки"
eq "$(vm 'swapon --show --noheadings')" "" "временный swap выключен"
check "файла swap не осталось" vm "! test -e /swapfile-awg-build"
oom=$(vm "dmesg | grep -iE 'out of memory|oom-kill' | head -3")
check "OOM не было" test -z "$oom"
[[ -n "$oom" ]] && printf '       %s\n' "$oom"

printf '\n\033[1mИтого сборка при малой памяти (%s): %d прошло, %d не прошло\033[0m\n' "$(basename "$IMG")" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
