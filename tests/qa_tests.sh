#!/bin/bash
#
# QA: unusual but possible scenarios for wg-manager / awg-manager.
#   tests/qa_tests.sh awg [image]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

PROTO="${1:-awg}"
BASE="${2:-debian:trixie}"
PKG="$PROTO-manager"
ROOT="/opt/$PKG"
IFACE="${PROTO}0"
CONF="$ROOT/etc/$IFACE.conf"
CLIENTS="$ROOT/clients/clients.csv"
SRV_IP=172.22.0.10
SRV_OUT=172.23.0.10
NET_IP=172.23.0.20
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }
srv()  { docker exec -i vpnt-server bash -c "$1"; }
M()    { docker exec -i vpnt-server "$PKG" "$@"; }

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT
docker update --memory 464m --memory-swap 464m vpnt-server >/dev/null   # like a small VPS
srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"

std_setup() { M setup -y --lang ru --subnet "${1:-10.66.66.0/24}" --port "${2:-51888}" --iface eth0 --endpoint "${3:-$SRV_IP}" --dns 1.1.1.1 --qr no "${@:4}" 2>&1; }
fresh() {   # clean state: drop the setup, keep the package
    srv "systemctl stop $PKG@$IFACE.service >/dev/null 2>&1; rm -rf $ROOT/etc $ROOT/clients $ROOT/data $ROOT/backup; command -v ufw >/dev/null && { ufw --force reset >/dev/null; ufw --force enable >/dev/null; }; true"
}
connect() {
    docker exec vpnt-server cat "$ROOT/clients/$1.conf" | grep -v '^DNS' \
        | if [[ $PROTO == awg ]]; then docker exec -i vpnt-client1 bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf'
          else docker exec -i vpnt-client1 bash -c 'cat > /etc/wireguard/wg0.conf; chmod 600 /etc/wireguard/wg0.conf'; fi
    if [[ $PROTO == awg ]]; then
        docker exec vpnt-client1 bash -c 'awg-quick down awg0 >/dev/null 2>&1; WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
    else
        docker exec vpnt-client1 bash -c 'wg-quick down wg0 >/dev/null 2>&1; wg-quick up wg0 >/dev/null 2>&1'
    fi
}
via_vpn_ip() { docker exec vpnt-client1 curl -s -m 8 "http://$NET_IP:8000/ip"; }

# ======================================================================
section "setup: вопросы с пробелами вокруг ответов, Enter — значения по умолчанию"
fresh
ans="2\n 10.66.66.0/24 \n 51888\n eth0 \n $SRV_IP \n 1.1.1.1\nn\n"; [[ $PROTO == awg ]] && ans+="\n"
out=$(docker exec -i vpnt-server bash -c "printf '$ans' | $PKG setup" 2>&1); rc=$?
eq "$rc" 0 "ответы с пробелами принимаются"

section "setup: занятый порт, нет интерфейса, домен вместо IP"
fresh
srv "python3 -c 'import socket,time; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.bind((\"0.0.0.0\",51888)); time.sleep(30)' >/dev/null 2>&1 &"; sleep 1
out=$(std_setup); rc=$?
check "порт занят другой программой: код 2 и сообщение" bash -c "(( $rc == 2 )) && grep -q 'занят' <<< \"\$1\"" _ "$out"
check "конфиг не создан" srv "[[ ! -e $CONF ]]"
srv "pkill -f SOCK_DGRAM || true"; sleep 1
out=$(M setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth9 --endpoint $SRV_IP --dns 1.1.1.1 --qr no 2>&1); rc=$?
check "нет интерфейса eth9: отказ" bash -c "(( $rc == 2 )) && grep -q 'eth9' <<< \"\$1\"" _ "$out"
for bad in 0 65536 abc; do
    M setup -y --lang ru --subnet 10.66.66.0/24 --port $bad --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/dev/null 2>&1
    eq "$?" 2 "порт $bad: отказ, код 2"
done
fresh
out=$(std_setup 10.66.66.0/24 443); rc=$?
check "порт 443 разрешён: слушает 443/udp" bash -c "(( $rc == 0 )) && docker exec vpnt-server ss -lun | grep -q ':443 '" _ "$out"
fresh
out=$(std_setup 10.66.66.0/24 51888 vpn.example.test); rc=$?
eq "$rc" 0 "домен в качестве адреса принят"
M add dom >/dev/null 2>&1
eq "$(srv "grep '^Endpoint' $ROOT/clients/dom.conf")" "Endpoint = vpn.example.test:51888" "в конфиге клиента домен:порт"
docker exec vpnt-client1 bash -c "grep -q vpn.example.test /etc/hosts || echo '$SRV_IP vpn.example.test' >> /etc/hosts"
connect dom
eq "$(via_vpn_ip)" "$SRV_OUT" "клиент подключается по домену"

section "ufw: выключен при установке, включён позже; не установлен вообще"
fresh
srv "ufw --force disable >/dev/null"
out=$(std_setup); rc=$?
check "установка при выключенном ufw: предупреждение" bash -c "(( $rc == 0 )) && grep -q 'выключен' <<< \"\$1\"" _ "$out"
M add u1 >/dev/null 2>&1; connect u1
eq "$(via_vpn_ip)" "$SRV_OUT" "ufw выключен: клиент работает"
srv "ufw --force enable >/dev/null"
eq "$(via_vpn_ip)" "$SRV_OUT" "ufw включили позже: правила действуют"
M setup --force -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/dev/null 2>&1
M setup --force -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/dev/null 2>&1
eq "$(srv "ufw status | grep -c '^51888/udp'")" 2 "две переустановки на тот же порт: одно правило (v4 + v6)"
eq "$(srv "ufw status | grep -c 'ALLOW FWD'")" 2 "одно правило пересылки"
fresh
srv "DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq ufw >/dev/null 2>&1"
out=$(std_setup); rc=$?
check "без ufw: установка прошла с сообщением" bash -c "(( $rc == 0 )) && grep -q 'ufw и firewalld не найдены' <<< \"\$1\"" _ "$out"
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ufw >/dev/null 2>&1"

# ======================================================================
section "Подсеть /28: ровно 13 клиентов, 14-й — отказ; адрес из середины выдаётся снова"
fresh; std_setup 10.88.0.0/28 >/dev/null
for i in $(seq 1 13); do M add "c$i" >/dev/null 2>&1 || bad "add c$i"; done
eq "$(srv "tail -n +2 $CLIENTS | wc -l")" 13 "13 клиентов"
before=$(srv "md5sum $CONF $CLIENTS")
out=$(M add c14 2>&1); rc=$?
check "14-й: отказ «нет свободных адресов»" bash -c "(( $rc == 1 )) && grep -q 'свободных' <<< \"\$1\"" _ "$out"
eq "$(srv "md5sum $CONF $CLIENTS")" "$before" "файлы не изменились"
M remove c7 -y >/dev/null 2>&1; M add c14 >/dev/null 2>&1
eq "$(srv "awk -F, '\$1==\"c14\"{print \$5}' $CLIENTS")" "10.88.0.8/32" "c14 получил адрес удалённого c7"

section "Имена на границах"
fresh; std_setup >/dev/null
for n in a "$(printf 'x%.0s' {1..32})" 123 a.b-c_d -x x- 0 b; do
    M add -- "$n" >/dev/null 2>&1 && ok "имя [$n] принято" || bad "имя [$n] должно приниматься"
done

section "Ручные правки файлов"
fresh; std_setup >/dev/null
for n in r1 r2 r3; do M add $n >/dev/null 2>&1; done
srv "sed -i 's/\$/\r/' $CLIENTS"
out=$(M list 2>&1)
check "CRLF в clients.csv: list работает, без \\r" bash -c "grep -q '^r1 ' <<< \"\$1\" && ! grep -q \$'\r' <<< \"\$1\"" _ "$out"
M add r4 >/dev/null 2>&1
check "CRLF: add дописал клиента" srv "grep -q '^r4,' $CLIENTS"
srv "tail -n +2 $CLIENTS > /tmp/nh && cat /tmp/nh > $CLIENTS"
out=$(M list 2>&1)
check "clients.csv без заголовка: первый клиент виден" bash -c "grep -q '^r1 ' <<< \"\$1\"" _ "$out"
M add r5 >/dev/null 2>&1
eq "$(srv "head -n1 $CLIENTS")" "name,privatekey,publickey,psk,ips,created,source,route,fallback" "заголовок восстановлен при записи"
eq "$(srv "grep -c '^r1,' $CLIENTS")" 1 "r1 не потерян и не задвоен"
srv "printf 'name,privatekey,publickey,psk,ips,created,source\n' > $CLIENTS"
out=$(M add r6 2>&1); rc=$?
eq "$rc" 0 "пустой clients.csv (только заголовок): add работает"
ip6=$(srv "awk -F, '\$1==\"r6\"{print \$5}' $CLIENTS")
eq "$(srv "grep -c 'AllowedIPs = $ip6\$' $CONF")" 1 "адрес r6 ($ip6) не занят пирами из конфига"
srv "printf '%s\n' \"\$(cat $CONF)\" | sed 's/\$/\r/' > /tmp/crlf && cat /tmp/crlf > $CONF"
out=$(M remove r6 -y 2>&1); rc=$?
eq "$rc" 0 "CRLF в конфиге сервера: remove работает"
check "конфиг после записи без \\r" bash -c "! docker exec vpnt-server grep -q \$'\r' $CONF"
M add r7 >/dev/null 2>&1
srv "rm -f $ROOT/clients/r7.conf"
out=$(M show r7 2>&1); rc=$?
check "удалённый вручную файл клиента: понятное сообщение" bash -c "(( $rc == 1 )) && grep -q 'конфиг клиента r7 не найден' <<< \"\$1\"" _ "$out"
eq "$(M remove r7 -y >/dev/null 2>&1; echo $?)" 0 "его можно удалить"

section "Служба остановлена: add и remove всё равно работают"
srv "systemctl stop $PKG@$IFACE.service"
out=$(M add s1 2>&1); rc=$?
check "add при остановленной службе: предупреждение, код 0" bash -c "(( $rc == 0 )) && grep -q 'не запущен' <<< \"\$1\"" _ "$out"
srv "systemctl start $PKG@$IFACE.service"
eq "$(srv "$( [[ $PROTO == awg ]] && echo "$ROOT/bin/awg" || echo wg ) show $IFACE peers | wc -l")" "$(srv "grep -c '^\[Peer\]' $CONF")" "после старта службы видны все пиры"

section "Одновременные запуски"
fresh; std_setup >/dev/null
for i in 1 2 3 4 5; do M add "p$i" >/dev/null 2>&1 & done; wait
eq "$(srv "grep -c '^p[1-5],' $CLIENTS")" 5 "5 параллельных add: все записаны"
eq "$(srv "awk -F, 'NR>1{print \$5}' $CLIENTS | sort | uniq -d | wc -l")" 0 "адреса не повторяются"
eq "$(srv "grep -c '^\[Peer\]' $CONF")" "$(srv "tail -n +2 $CLIENTS | wc -l")" "в конфиге столько же пиров, сколько в списке"
for i in 1 2 3 4; do srv "$PKG collect --force >/dev/null 2>&1" & done
M remove p1 -y >/dev/null 2>&1 & M add p6 >/dev/null 2>&1 & wait
check "после гонки сборщик работает" srv "$PKG collect --force >/dev/null"
eq "$(srv "grep -c '^\[Peer\]' $CONF")" "$(srv "tail -n +2 $CLIENTS | wc -l")" "конфиг и список согласованы"

section "Сборщик: база занята дольше таймаута"
srv "python3 -c 'import sqlite3,time; c=sqlite3.connect(\"$ROOT/data/traffic.db\",isolation_level=None); c.execute(\"BEGIN EXCLUSIVE\"); time.sleep(40)' & sleep 1; $PKG collect --force > /tmp/lock.out 2>&1; echo \$? > /tmp/lock.rc; wait"
out=$(srv "cat /tmp/lock.out"); rc=$(srv "cat /tmp/lock.rc")
check "код ошибки и понятное сообщение без трассировки Python" bash -c "(( $rc == 1 )) && grep -q 'замер пропущен' <<< \"\$1\" && ! grep -q Traceback <<< \"\$1\"" _ "$out"
check "после снятия блокировки работает" srv "$PKG collect --force >/dev/null"

section "Перезагрузка сервера"
docker restart vpnt-server >/dev/null
for _ in $(seq 1 60); do grep -qE "running|degraded" <<< "$(docker exec vpnt-server systemctl is-system-running 2>/dev/null)" && break; sleep 1; done
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "служба поднялась сама"
check "таблицы nftables на месте" srv "nft list tables | grep -q '${PROTO}m-nat'"
eq "$(srv 'sysctl -n net.ipv4.ip_forward')" 1 "пересылка включена"
check "таймер сбора активен" srv "systemctl is-active --quiet $PKG-collect.timer"

section "Неверное использование"
out=$(M add 2>&1 </dev/null); rc=$?
eq "$rc" 0 "add без имени при конце ввода: выход без ошибки"
out=$(M stats 2026-1 2>&1); rc=$?
eq "$rc" 2 "stats с кривым месяцем: код 2"
out=$(M remove nobody -y 2>&1); rc=$?
check "remove несуществующего: код 1 и сообщение" bash -c "(( $rc == 1 )) && grep -q 'не найден' <<< \"\$1\"" _ "$out"
out=$(docker exec -u nobody vpnt-server "$PKG" list 2>&1); rc=$?
check "не root: отказ" bash -c "(( $rc != 0 )) && grep -q 'root' <<< \"\$1\"" _ "$out"

# ======================================================================
printf '\n\033[1mИтого QA (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
