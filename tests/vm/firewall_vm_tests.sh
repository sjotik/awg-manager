#!/bin/bash
#
# firewalld в виртуальной машине (в контейнере он зависает на D-Bus): менеджер сам открывает порт
# и разрешает пересылку, клиент выходит в интернет, после перезапуска firewalld всё на месте,
# apt remove убирает правила.
#   tests/vm/firewall_vm_tests.sh awg|wg [образ.qcow2]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1
PROTO="${1:-awg}"
IMG="${2:-$PWD/cache/debian-13-genericcloud-amd64.qcow2}"
PKG=$PROTO-manager
ROOT=/opt/$PKG
IFACE=${PROTO}0
ARCH_SUFFIX=all; [[ $PROTO == awg ]] && ARCH_SUFFIX=amd64
DEB=$(ls ../../dist/${PKG}_*_"$ARCH_SUFFIX".deb 2>/dev/null | sort -V | tail -n 1)
[[ -n "$DEB" ]] || { echo "нет пакета $PKG в dist/"; exit 1; }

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
vm "cat > /root/$(basename "$DEB")" < "$DEB"
extra=""; [[ $PROTO == wg ]] && extra="wireguard-tools"
vm "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq /root/$(basename "$DEB") firewalld curl $extra >/dev/null 2>&1; systemctl enable --now firewalld >/dev/null 2>&1"
vm 'cat > /root/netns.sh <<EOF
ip netns add cli 2>/dev/null
ip link add veth0 type veth peer name veth1 2>/dev/null && ip link set veth1 netns cli
ip addr add 10.200.0.1/24 dev veth0 2>/dev/null; ip link set veth0 up
ip netns exec cli ip addr add 10.200.0.2/24 dev veth1 2>/dev/null
ip netns exec cli ip link set veth1 up; ip netns exec cli ip link set lo up
EOF
sh /root/netns.sh'
WAN=$(vm "ip route show default | awk '{print \$5; exit}'")
if [[ $PROTO == awg ]]; then
    QUICK="env PATH=$ROOT/bin:\$PATH WG_QUICK_USERSPACE_IMPLEMENTATION=$ROOT/bin/amneziawg-go WG_SUDO=1 $ROOT/bin/awg-quick"
    TOOL=$ROOT/bin/awg; ENGINE="--engine userspace"
else
    QUICK=wg-quick; TOOL=wg; ENGINE=""
fi
client_up() {
    vm "ip netns exec cli $QUICK down /root/c.conf >/dev/null 2>&1; grep -v '^DNS' $ROOT/clients/$1.conf > /root/c.conf; chmod 600 /root/c.conf
        ip netns exec cli $QUICK up /root/c.conf >/dev/null 2>&1"
}
handshake() { vm "ip netns exec cli ping -c 2 -W 3 -q 10.66.66.1 >/dev/null 2>&1; $TOOL show $IFACE latest-handshakes | awk '{s+=\$2} END {exit !(s > 0)}'"; }
internet() { vm "ip netns exec cli curl -s -m 15 -o /dev/null -w '%{http_code}' http://deb.debian.org/debian/" | grep -qE '^[23]'; }

# ======================================================================
section "firewalld: setup сам открывает порт и пересылку"
check "firewalld работает" vm "firewall-cmd --state"
out=$(vm "$PKG setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface $WAN --endpoint 10.200.0.1 --dns 1.1.1.1 --qr no $ENGINE 2>&1"); rc=$?
eq "$rc" 0 "setup"
check "сообщение про firewalld" has "$out" "firewalld: открыт 51888/udp, интерфейс $IFACE в зоне trusted"
check "без предупреждений о фаерволе" bash -c "! grep -q 'отбрасывает\|запрещает пересылку' <<< \"\$1\"" _ "$out"
check "порт открыт и в постоянных правилах" vm "firewall-cmd --list-ports | grep -qw 51888/udp && firewall-cmd --permanent --list-ports | grep -qw 51888/udp"
check "интерфейс в зоне trusted" vm "firewall-cmd --zone trusted --list-interfaces | grep -qw $IFACE"
out=$(vm "$PKG status")
check "status: firewalld, правила ✓" bash -c "grep -qE '^Фаервол +firewalld: правило порта ✓, правило пересылки ✓\$' <<< \"\$1\" && ! grep -q '⚠' <<< \"\$1\"" _ "$out"

section "Клиент через firewalld"
vm "$PKG add alice >/dev/null 2>&1"
client_up alice
check "рукопожатие есть" handshake
check "клиент выходит в интернет через VPN" internet
vm "firewall-cmd --reload >/dev/null; systemctl restart firewalld"
client_up alice
check "после перезапуска firewalld всё работает" internet

section "Удаление пакета убирает правила"
vm "DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq $PKG >/dev/null 2>&1"
check "порта и интерфейса в firewalld нет" vm "! firewall-cmd --permanent --list-ports | grep -qw 51888/udp && ! firewall-cmd --permanent --zone trusted --list-interfaces | grep -qw $IFACE"

printf '\n\033[1mИтого firewalld в ВМ (%s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
