#!/bin/bash
#
# Фаерволы, отличные от ufw: ручной nftables с политикой drop, iptables с запретом пересылки
# (как ставит Docker). ufw проверяют основные тесты, firewalld — tests/vm/firewall_vm_tests.sh.
#   tests/firewall_tests.sh awg|wg [образ]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

PROTO="${1:-awg}"
BASE="${2:-debian:trixie}"
PKG="$PROTO-manager"
ROOT="/opt/$PKG"
IFACE="${PROTO}0"
SRV_IP=172.30.0.10
SRV_OUT=172.31.0.10
NET_IP=172.31.0.20
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }
srv()  { docker exec -i vpnm-server bash -c "$1"; }
M()    { docker exec -i vpnm-server "$PKG" "$@"; }
jget() { python3 -c "import sys, json; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$1"; }

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT
srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1
     DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq ufw >/dev/null 2>&1
"
# nft flush ruleset не годится: стёр бы правила Docker внутри контейнера, через которые работает DNS

std_setup() { M setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no 2>&1; }
fresh() { srv "systemctl stop $PKG@$IFACE.service >/dev/null 2>&1; rm -rf $ROOT/etc $ROOT/clients $ROOT/data $ROOT/backup; true"; }
connect() {
    docker exec vpnm-server cat "$ROOT/clients/$1.conf" | grep -v '^DNS' \
        | if [[ $PROTO == awg ]]; then docker exec -i vpnm-client1 bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf'
          else docker exec -i vpnm-client1 bash -c 'cat > /etc/wireguard/wg0.conf; chmod 600 /etc/wireguard/wg0.conf'; fi
    if [[ $PROTO == awg ]]; then
        docker exec vpnm-client1 bash -c 'awg-quick down awg0 >/dev/null 2>&1; WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
    else
        docker exec vpnm-client1 bash -c 'wg-quick down wg0 >/dev/null 2>&1; wg-quick up wg0 >/dev/null 2>&1'
    fi
}
via_vpn_ip() { docker exec vpnm-client1 curl -s -m 8 "http://$NET_IP:8000/ip"; }
TOOL=wg; [[ $PROTO == awg ]] && TOOL=$ROOT/bin/awg
handshake() { docker exec vpnm-client1 ping -c 2 -W 2 -q 10.66.66.1 >/dev/null 2>&1; srv "$TOOL show $IFACE latest-handshakes | awk '{s+=\$2} END {exit !(s > 0)}'"; }
no_handshake() { ! handshake; }
# выполнить строки «nft insert rule …» / «iptables -I …» из подсказки
apply_hints() { grep -E '^ +(nft insert rule|iptables -I) ' <<< "$1" | sed 's/^ *//' | while read -r cmd; do srv "$cmd" </dev/null; done; }

# ======================================================================
section "Ручной nftables: политика drop на входе и пересылке"
srv "cat > /etc/nftables.conf <<'EOF'
add table inet filter
delete table inet filter
table inet filter {
    chain input {
        type filter hook input priority 0; policy drop;
        iif \"lo\" accept
        ct state established,related accept
        tcp dport 22 accept
    }
    chain forward { type filter hook forward priority 0; policy drop; }
}
EOF
nft -f /etc/nftables.conf"
fresh
out=$(std_setup); rc=$?
eq "$rc" 0 "setup проходит"
check "setup: ufw и firewalld нет — правил не добавлял" has "$out" "ufw и firewalld не найдены"
check "setup: предупреждение про вход с готовой строкой для файла" bash -c "grep -q 'отбрасывает входящие пакеты VPN' <<< \"\$1\" && grep -qE '^ +udp dport 51888 accept\$' <<< \"\$1\"" _ "$out"
check "setup: предупреждение про пересылку со строками для файла" bash -c "grep -q 'запрещает пересылку' <<< \"\$1\" && grep -qE '^ +iifname \"$IFACE\" accept\$' <<< \"\$1\" && grep -qE '^ +oifname \"$IFACE\" ct state established,related accept\$' <<< \"\$1\"" _ "$out"
check "setup: команды, чтобы применить сразу" has "$out" "nft insert rule inet filter input udp dport 51888 accept"
check "в чужую таблицу ничего не добавлено" bash -c "! docker exec vpnm-server nft list table inet filter | grep -q 51888"
M add alice >/dev/null 2>&1
connect alice
check "клиент не подключается: рукопожатия нет (порт закрыт)" no_handshake
out=$(M status 2>&1)
check "status: строка «Фаервол» и пометка, что правила мешают" bash -c "grep -qE '^Фаервол +ufw и firewalld нет; ⚠ ручные правила не пропускают VPN' <<< \"\$1\"" _ "$out"
eq "$(M status --json | jget '[(b["kind"], b["chain"], b["what"]) for b in d["status"]["firewall"]["blockers"]]')" \
   "[('nftables', 'input', 'input'), ('nftables', 'forward', 'forward')]" "status --json: обе мешающие цепочки"
apply_hints "$out"
out=$(M status 2>&1)
check "после подсказанных команд status чистый" bash -c "! grep -q '⚠' <<< \"\$1\"" _ "$out"
connect alice
check "рукопожатие есть" handshake
eq "$(via_vpn_ip)" "$SRV_OUT" "трафик идёт через VPN и NAT"
srv "nft delete table inet filter"
check "порт из набора (set) и интерфейс из набора тоже засчитываются" srv "nft -f - <<'EOF'
table inet t {
    chain input { type filter hook input priority 0; policy drop; udp dport { 53, 51888 } accept; }
    chain forward { type filter hook forward priority 0; policy drop; iifname { \"x0\", \"$IFACE\" } accept; }
}
EOF
$PKG status --json | python3 -c 'import sys,json; sys.exit(len(json.load(sys.stdin)[\"status\"][\"firewall\"][\"blockers\"]))'"
srv "nft delete table inet t"

# ======================================================================
section "iptables: запрет пересылки, как ставит Docker"
srv "iptables -P FORWARD DROP; iptables -N DOCKER-USER 2>/dev/null; iptables -I FORWARD -j DOCKER-USER"
out=$(M status 2>&1)
check "status: пересылка запрещена, подсказка — цепочка DOCKER-USER" bash -c "grep -q 'запрещает пересылку' <<< \"\$1\" && grep -q 'iptables -I DOCKER-USER -i $IFACE -j ACCEPT' <<< \"\$1\" && grep -q 'netfilter-persistent' <<< \"\$1\"" _ "$out"
eq "$(via_vpn_ip)" "" "клиент не выходит в интернет"
apply_hints "$out"
check "после подсказанных команд status чистый" bash -c "! docker exec vpnm-server $PKG status | grep -q '⚠'"
eq "$(via_vpn_ip)" "$SRV_OUT" "трафик снова идёт"
srv "iptables -F; iptables -X; iptables -P FORWARD ACCEPT; systemctl restart $PKG@$IFACE.service"

# firewalld проверяется в виртуальной машине (tests/vm/firewall_vm_tests.sh): в контейнере он зависает на D-Bus

# ======================================================================
printf '\n\033[1mИтого фаервол (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
