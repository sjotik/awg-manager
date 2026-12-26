#!/bin/bash
#
# firewalld in a VM (it hangs on D-Bus in containers): the manager opens the port and allows forwarding,
# the client reaches the internet, everything survives a firewalld restart, apt remove drops the rules.
#   tests/vm/firewall_vm_tests.sh awg|wg [image.qcow2]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1
PROTO="${1:-awg}"
IMG="${2:-$PWD/cache/debian-13-genericcloud-amd64.qcow2}"
PKG=$PROTO-manager
ROOT=/opt/$PKG
IFACE=${PROTO}0
ARCH_SUFFIX=all; [[ $PROTO == awg ]] && ARCH_SUFFIX=amd64
DEB=$(ls ../../dist/"${PKG}"_*_"$ARCH_SUFFIX".deb 2>/dev/null | sort -V | tail -n 1)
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
# shellcheck disable=SC2094  # reads the local file, writes a remote one
vm "cat > /root/$(basename "$DEB")" < "$DEB"
extra="wireguard-tools"     # wg: the engine; awg: cascade exit server in a netns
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
no_far() {      # the client cannot reach it, yet the command did run in the VM (else the negation would pass falsely)
    local r; r=$(vm "ip netns exec cli curl -s -m 8 -o /dev/null -w '%{http_code}' http://198.18.0.1/; echo \" rc=\$?\"")
    [[ $r == *rc=* && $r != 200* ]]
}
wait_far() { for _ in $(seq 1 10); do far && return 0; sleep 3; done; return 1; }
internet() { grep -qE '^[23]' <<< "$(vm "ip netns exec cli curl -s -m 15 -o /dev/null -w '%{http_code}' http://deb.debian.org/debian/")"; }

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

if [[ $PROTO == awg ]]; then
# cascade exit: WireGuard in netns exit (10.210.0.2) with the "internet" 198.18.0.1 behind it; the server
# cannot reach 198.18.0.1 itself (no route, it would go to WAN), the client only through the outbound
section "Каскад через firewalld"
# shellcheck disable=SC2016  # expands on the VM
vm 'set -e; ip netns add exit; ip link add vex0 type veth peer name vex1; ip link set vex1 netns exit
    ip addr add 10.210.0.1/24 dev vex0; ip link set vex0 up
    ip -n exit addr add 10.210.0.2/24 dev vex1; ip -n exit link set vex1 up; ip -n exit link set lo up
    ip -n exit addr add 198.18.0.1/32 dev lo
    umask 077; wg genkey > /root/xs; wg genkey > /root/xc
    ip -n exit link add wgx type wireguard
    ip netns exec exit wg set wgx private-key /root/xs listen-port 51820 peer "$(wg pubkey < /root/xc)" allowed-ips 10.211.0.2/32
    ip -n exit addr add 10.211.0.1/24 dev wgx; ip -n exit link set wgx up
    printf "[Interface]\nPrivateKey = %s\nAddress = 10.211.0.2/32\n\n[Peer]\nPublicKey = %s\nEndpoint = 10.210.0.2:51820\nAllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25\n" \
        "$(cat /root/xc)" "$(wg pubkey < /root/xs)" > /root/exit.conf
    setsid -f ip netns exec exit python3 -m http.server 80 --bind 198.18.0.1 --directory /tmp >/dev/null 2>&1 < /dev/null'
far() { [[ "$(vm "ip netns exec cli curl -s -m 8 -o /dev/null -w '%{http_code}' http://198.18.0.1/")" == 200 ]]; }
out=$(vm "$PKG outbound add exit1 --conf /root/exit.conf 2>&1"); rc=$?
eq "$rc" 0 "outbound add"
vm "$PKG config set probe_targets 198.18.0.1 >/dev/null"
check "без каскада клиент до «интернета» за выходом не достаёт" no_far
out=$(vm "$PKG cascade on 2>&1"); rc=$?
eq "$rc" 0 "cascade on при firewalld"
check "клиент выходит через outbound" wait_far
check "наблюдатель: outbound жив" vm "for _ in \$(seq 1 20); do $PKG cascade --json | grep -q '\"outbounds_alive\": 1' && exit 0; sleep 1; done; exit 1"
vm "firewall-cmd --reload >/dev/null; systemctl restart firewalld"
check "после перезапуска firewalld каскад работает" wait_far
check "таблица каскада на месте" vm "nft list table ip awgm-cascade >/dev/null"
out=$(vm "$PKG cascade off --to direct 2>&1"); rc=$?      # clients on the cascade route go direct
eq "$rc" 0 "cascade off"
check "после cascade off клиент за выход не ходит" no_far
check "клиент снова выходит в интернет напрямую" internet
fi

section "Удаление пакета убирает правила"
vm "DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq $PKG >/dev/null 2>&1"
check "порта и интерфейса в firewalld нет" vm "! firewall-cmd --permanent --list-ports | grep -qw 51888/udp && ! firewall-cmd --permanent --zone trusted --list-interfaces | grep -qw $IFACE"

printf '\n\033[1mИтого firewalld в ВМ (%s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
