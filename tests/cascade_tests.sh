#!/bin/bash
#
# awg-manager cascade on a test bed: server, two clients, three exits (ob1, ob2 AmneziaWG, ob3 WireGuard),
# "internet" 172.23.0.20. Cascade and direct exit, balancer modes, exit loss and return, blocking without leaks,
# UDP moving and TCP reset on a dead exit, MTU, rule self-healing, client routes (direct, pinning, fallback,
# --check), reboot, upgrade, remove/purge, backup/restore, cascade off --to.
#   tests/cascade_tests.sh [image]     default debian:trixie
#   KEEP=1 tests/cascade_tests.sh      keep the bed afterwards
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

# shellcheck disable=SC2034  # PROTO is read by common.sh
PROTO=awg
BASE="${1:-debian:trixie}"
PKG=awg-manager
ROOT=/opt/$PKG
SRV_IP=172.22.0.10      # server address for clients
SRV_OUT=172.23.0.10     # server address seen by the "internet" (direct exit)
NET_IP=172.23.0.20
SILENT=198.51.100.9                             # nobody answers: the connection stays new
OB_IP=(- 172.23.0.41 172.23.0.42 172.23.0.43)
OB_IF=(- awg0 awg0 wg0) # server interface on each exit
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s [%s]\033[0m\n' "$1" "$(date +%H:%M:%S)"; }

srv()  { docker exec -i vpnt-server bash -c "$1"; }
M()    { docker exec -i vpnt-server "$PKG" "$@"; }
cli()  { local c=$1; shift; docker exec -i "vpnt-client$c" bash -c "$1"; }
obx()  { local n=$1; shift; docker exec -i "vpnt-ob$n" bash -c "$1"; }
# wait_for SECONDS COMMAND...: wait until the command succeeds
wait_for() { local t=$1; shift; for _ in $(seq 1 "$t"); do "$@" && return 0; sleep 1; done; "$@"; }

# where the client reached the internet from: ob1|ob2|ob3|direct|none (no reply)
exit_of() {
    local a; a=$(docker exec "vpnt-client$1" curl -s -m "${2:-4}" "http://$NET_IP:8000/ip")
    case "$a" in
        "${OB_IP[1]}") echo ob1 ;; "${OB_IP[2]}") echo ob2 ;; "${OB_IP[3]}") echo ob3 ;;
        "$SRV_OUT") echo direct ;; *) echo none ;;
    esac
}
# spread of N client requests: "ob1=… ob2=… ob3=… direct=… none=…"; the third argument is the request timeout
spread() {      # no associative arrays: /bin/bash on macOS is 3.2
    local out="" x
    for _ in $(seq 1 "$2"); do out+="$(exit_of "$1" "${3:-4}")"$'\n'; done
    for x in ob1 ob2 ob3 direct none; do printf '%s=%s ' "$x" "$(grep -cx "$x" <<< "$out")"; done
}
cnt() { grep -o "$2=[0-9]*" <<< "$1" | cut -d= -f2; }          # cnt "$spread" ob1
client_ok() { [[ $(exit_of "$1") == ob[123] ]]; }
direct_ok() { [[ $(exit_of "$1" 3) == direct ]]; }
connect() {
    docker exec vpnt-server cat "$ROOT/clients/$2.conf" | grep -v '^DNS' \
        | docker exec -i "vpnt-client$1" bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf'
    docker exec "vpnt-client$1" bash -c 'awg-quick down awg0 >/dev/null 2>&1; WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
}
# field of outbound obN from outbound list --json (None for null); field of cascade --json
ob_field() { M outbound list --json | python3 -c "import json,sys; print(next(o['$2'] for o in json.load(sys.stdin)['outbounds'] if o['iface']=='ob$1'))"; }
casc() { M cascade --json | python3 -c "import json,sys; print(json.load(sys.stdin)['cascade'].get('$1'))"; }
alive_is() { [[ $(ob_field "$1" alive) == "$2" ]]; }           # alive_is 2 True
alive_count() { [[ $(casc outbounds_alive) == "$1" ]]; }
selected_is() { [[ $(casc selected) == "$1" ]]; }
share_below() { local v; v=$(ob_field "$1" share_pct); [[ $v =~ ^[0-9]+$ ]] && (( v < $2 )); }
probe_via() { [[ $(srv "python3 -c \"import json; print(json.load(open('/run/$PKG/balancer.json'))['outbounds']['$1']['via'])\"") == "$2" ]]; }
# exit "lost": userspace AmneziaWG pauses the container, kernel WireGuard downs the interface (pause leaves the kernel)
ob_down() { if [[ ${OB_IF[$1]} == wg0 ]]; then obx "$1" "ip link set wg0 down"; else docker pause "vpnt-ob$1" >/dev/null; fi; }
ob_up()   { if [[ ${OB_IF[$1]} == wg0 ]]; then obx "$1" "ip link set wg0 up; ip route replace 10.201.$1.0/24 dev wg0"; else docker unpause "vpnt-ob$1" >/dev/null; fi; }
delay()   { obx "$1" "tc qdisc replace dev eth0 root netem delay ${2}ms" || bad "tc netem на ob$1 (нужен модуль ядра sch_netem)"; }
nodelay() { obx "$1" "tc qdisc del dev eth0 root 2>/dev/null; true"; }
leftovers() {   # cascade leftovers; a bare "END" means clean (and that the command really ran)
    srv "nft list tables | grep -q awgm-cascade && echo table; ip rule | grep -qE 'lookup 1[0-9][0-9] ' && echo rule
         ip -o link | grep -qE ' ob[0-9]+[:@]' && echo iface; ufw status | grep -qE ' ob[0-9]+ ' && echo ufw
         systemctl list-units --all --no-legend '$PKG-balancer*' '$PKG-cascade*' '$PKG-outbound@*' | grep -v not-found | grep -q . && echo units
         [ -e /run/$PKG ] && echo run; echo END" | tr '\n' ' '
}
# exit mark (1..3) of the client's established TCP connection to the "internet"; empty if none
tcp_ob() {
    local m; m=$(srv "conntrack -L -p tcp --dport 8000 -s 10.66.66.2 --state ESTABLISHED 2>/dev/null | grep -o 'mark=[0-9]*' | head -1" | cut -d= -f2)
    [[ $m =~ ^[0-9]+$ ]] && (( m > 0 )) && echo $(( m >> 24 ))
}
# long background download on client 1 (50 MB at rate $1): /tmp/dl holds "size rc=code"
download() {
    srv "conntrack -D -p tcp --dport 8000 -s 10.66.66.2 >/dev/null 2>&1; true"
    cli 1 "rm -f /tmp/dl; ( (curl -s --limit-rate $1 -o /dev/null -w '%{size_download}' http://$NET_IP:8000/bytes/52428800 > /tmp/dl 2>&1; echo \" rc=\$?\" >> /tmp/dl) & )"
}
# long upload from client 1 (50 MB at rate $1): the client sends data, so a dead exit's TCP reset shows
upload() {
    srv "conntrack -D -p tcp --dport 8000 -s 10.66.66.2 >/dev/null 2>&1; true"
    cli 1 "rm -f /tmp/dl; ( (head -c 52428800 /dev/zero | curl -s --limit-rate $1 --data-binary @- -o /dev/null -w '%{size_upload}' http://$NET_IP:8000/up > /tmp/dl 2>&1; echo \" rc=\$?\" >> /tmp/dl) & )"
}
dl_done_full() { [[ $(cli 1 "cat /tmp/dl") == "52428800 rc=0" ]]; }
dl_broken() { local r; r=$(cli 1 "cat /tmp/dl"); [[ $r == *rc=* && $r != *rc=0 ]]; }
# UDP stream from client 1 on a fixed port: a request every 0.2 s, the "internet" replies with the exit address; one line each in /tmp/udp
udp_start() {
    cli 1 "pkill -f udpflow.py; rm -f /tmp/udp; true"
    cli 1 "cat > /tmp/udpflow.py" <<'PY'
import socket, time
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(0.2); s.bind(("0.0.0.0", 0))
with open("/tmp/udp", "a", buffering=1) as f:
    while True:
        s.sendto(b"x", ("172.23.0.20", 9000))
        try:
            f.write(s.recvfrom(64)[0].decode() + "\n")
        except OSError:
            f.write("-\n")
        time.sleep(0.2)
PY
    docker exec -d vpnt-client1 python3 /tmp/udpflow.py
}
# two packets at once from one port (like DNS A and AAAA), 20 times from new ports: how often both got replies
udp_pairs() {
    cli 1 "python3 -c '
import socket
ok = 0
for _ in range(20):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(1); s.bind((\"0.0.0.0\", 0))
    s.sendto(b\"a\", (\"172.23.0.20\", 9000)); s.sendto(b\"b\", (\"172.23.0.20\", 9000))
    try:
        s.recv(64); s.recv(64); ok += 1
    except OSError:
        pass
    s.close()
print(ok)'"
}
# unanswered connection from client 1 (command $2, protocol $1): every exit it used within ~8 s
silent_exits() {
    srv "conntrack -D -d $SILENT >/dev/null 2>&1; true"
    docker exec -d vpnt-client1 bash -c "$2"
    srv "for _ in \$(seq 1 80); do conntrack -L -p $1 -d $SILENT 2>/dev/null | grep -o 'mark=[0-9]*'; sleep 0.1; done | sort -u | cut -d= -f2" \
        | while read -r m; do echo $(( m >> 24 )); done | xargs
}
one_exit() { [[ $(silent_exits "$1" "$2") =~ ^[123]$ ]]; }
mtus() { srv 'cat /sys/class/net/ob1/mtu /sys/class/net/ob2/mtu /sys/class/net/ob3/mtu' | xargs; }
mtus_default() { [[ $(mtus) == "1360 1360 1360" ]]; }
udp_last() { local a; a=$(cli 1 "grep -v '^-' /tmp/udp | tail -1"); for n in 1 2 3; do [[ $a == "${OB_IP[$n]}" ]] && echo "$n"; done; }
udp_moved_from() { local n; n=$(udp_last); [[ -n $n && $n != "$1" ]] && [[ $(cli 1 "tail -3 /tmp/udp" | grep -c "^${OB_IP[$n]}\$") == 3 ]]; }

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT
./env.sh outbounds || { echo "выходы стенда не поднялись"; exit 1; }
echo "Пакет: $(basename "$DEB"), сервер: $BASE"
# "internet": TCP 443 for watcher probes when ICMP is closed; UDP 9000 echoes the sender address
docker exec -d vpnt-internet python3 -m http.server 443 --directory /tmp >/dev/null
docker exec -d vpnt-internet python3 -c '
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(("0.0.0.0", 9000))
while True:
    d, a = s.recvfrom(64); s.sendto(a[0].encode(), a)'

# ======================================================================
section "Подготовка: сервер, клиенты, outbound'ы"
srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"
check "conntrack установлен зависимостью" srv "command -v conntrack >/dev/null"
srv "ufw --force enable >/dev/null"
M setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/dev/null 2>&1 \
    || { echo "setup не прошёл"; exit 1; }
for c in 1 2; do M add "c$c" >/dev/null 2>&1; connect "$c" "c$c"; done
check "клиенты без каскада выходят напрямую" wait_for 20 direct_ok 1
for n in 1 2 3; do
    out=$(M --lang ru outbound add "exit$n" --conf "/root/ob/ob$n.conf" 2>&1); rc=$?
    eq "$rc" 0 "outbound add exit$n"
done
check "три outbound'а подняты" wait_for 10 bash -c "[[ \$(docker exec vpnt-server $PKG outbound list --json | grep -oE '\"up\": ?true' | wc -l | tr -d ' ') == 3 ]]"
eq "$(M config set probe_targets $NET_IP >/dev/null 2>&1; echo $?)" 0 "probe_targets: адрес «интернета» стенда"
out=$(M --lang ru config set probe_targets $SRV_OUT 2>&1); rc=$?
check "probe_targets: адрес самого сервера отклонён с объяснением" bash -c "(( $rc == 2 )) && grep -q 'не адреса этого сервера' <<< \"\$1\"" _ "$out"
eq "$(M balancer --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["probe_targets"])')" "['$NET_IP']" "probe_targets не изменился"
eq "$(M config set probe_targets "$NET_IP, Example.com" >/dev/null 2>&1; echo $?)" 0 "probe_targets: имя хоста принимается, пробел после запятой не мешает"
eq "$(M balancer --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["probe_targets"])')" "['$NET_IP', 'example.com']" "имя хоста сохранено в нижнем регистре"
eq "$(M config set probe_targets "bad_host" >/dev/null 2>&1; echo $?)" 2 "probe_targets: неверное имя отклонено"
M config set probe_targets $NET_IP >/dev/null 2>&1
eq "$(exit_of 1)" direct "outbound'ы добавлены, каскад выключен: выход по-прежнему напрямую"

# ======================================================================
section "cascade on"
out=$(M --lang ru cascade on 2>&1); rc=$?
eq "$rc" 0 "cascade on"
check "служба наблюдателя работает" srv "systemctl is-active --quiet $PKG-balancer.service && systemctl is-active --quiet $PKG-cascade.service"
check "ufw: пересылка awg0 → ob1..ob3" srv "[[ \$(ufw status | grep -cE 'on ob[123] +ALLOW FWD +Anywhere on awg0') == 3 ]]"
check "первая проверка: все живы" wait_for 15 alive_count 3
# the watcher runs only with cascade on: a host name among probe targets must not break liveness
M config set probe_targets "$NET_IP, example.com" >/dev/null 2>&1
check "outbound'ы живы: имя хоста в пробах не мешает IPv4-адресу" wait_for 20 alive_is 1 True
M config set probe_targets $NET_IP >/dev/null 2>&1
M balancer random >/dev/null
s=$(spread 1 24)
echo "       random: $s"
eq "$(cnt "$s" direct)$(cnt "$s" none)" 00 "каскад: ни одного запроса напрямую и без ответа"
check "random: задействованы все три выхода" bash -c "(( $(cnt "$s" ob1) > 0 && $(cnt "$s" ob2) > 0 && $(cnt "$s" ob3) > 0 ))"
eq "$(udp_pairs)" 20 "random: два UDP-пакета разом с одного порта — оба с ответом (DNS A+AAAA)"
check "random: пинг без ответа не меняет выход" one_exit icmp "ping -c 25 -i 0.3 $SILENT"
s=$(spread 2 6)
check "второй клиент тоже через outbound'ы" bash -c "(( $(cnt "$s" direct) == 0 && $(cnt "$s" none) == 0 ))"
check "связь клиент-клиент внутри VPN" cli 1 "ping -c 2 -W 2 10.66.66.3 >/dev/null"
check "status показывает каскад" bash -c "docker exec vpnt-server $PKG --lang ru status | grep -q 'Каскад .*включён'"

section "roundrobin"
M balancer roundrobin >/dev/null
s=$(spread 1 30)
echo "       roundrobin: $s"
check "roundrobin: поровну (по 10 ± 2)" bash -c "for k in ob1 ob2 ob3; do v=\$(grep -o \"\$k=[0-9]*\" <<< '$s' | cut -d= -f2); (( v >= 8 && v <= 12 )) || exit 1; done"
eq "$(udp_pairs)" 20 "roundrobin: два UDP-пакета разом с одного порта — оба с ответом"
check "roundrobin: повторы SYN не меняют выход" one_exit tcp "curl -s -m 8 http://$SILENT/"
s=""; for _ in 1 2 3 4 5 6; do s+="$(exit_of 1) "; sleep 3; done      # slower than a watcher pass, so the round does not restart
echo "       roundrobin, редкие соединения: $s"
check "roundrobin: редкие соединения тоже по кругу" bash -c "for k in ob1 ob2 ob3; do (( \$(grep -o \$k <<< '$s' | wc -l) == 2 )) || exit 1; done"

section "ping: самый быстрый, переключение, без дёрганья, смерть выбранного"
delay 1 100; delay 2 30; delay 3 60
M balancer ping >/dev/null
check "выбран самый быстрый ob2" wait_for 90 selected_is exit2
s=$(spread 1 8)
eq "$(cnt "$s" ob2)" 8 "все новые соединения через ob2"
check "outbound list: «выбран»" bash -c "docker exec vpnt-server $PKG --lang ru outbound list | grep exit2 | grep -q выбран"
delay 2 200
check "ob2 замедлился: выбор перешёл на ob3" wait_for 60 selected_is exit3
delay 1 65
sleep 40
eq "$(casc selected)" exit3 "ob1 почти так же быстр (65 против 60 мс): выбор не дёргается"
ob_down 3
check "выбранный ob3 умер: сразу самый быстрый из живых — ob1" wait_for 30 selected_is exit1
ob_up 3
check "ob3 вернулся" wait_for 60 alive_is 3 True
M balancer random >/dev/null
check "смена режима: отметка «выбран» снята сразу" selected_is None
for n in 1 2 3; do nodelay "$n"; done

section "load: доли по трафику"
M balancer load >/dev/null
sleep 12
eq "$(ob_field 1 share_pct)/$(ob_field 2 share_pct)/$(ob_field 3 share_pct)" 33/33/33 "без трафика — поровну"
srv "setsid -f bash -c 'echo \$\$ > /root/load.pid; while :; do curl -s --interface ob1 --limit-rate 3M -o /dev/null http://$NET_IP:8000/bytes/104857600; done' >/dev/null 2>&1 < /dev/null"
check "ob1 под нагрузкой ~24 Мбит/с: его доля упала ниже 10 %" wait_for 40 share_below 1 10
s=$(spread 1 60)
echo "       load: $s"
check "новые соединения почти не идут в нагруженный ob1 (≤ 12 из 60), все с ответом" \
    bash -c "(( $(cnt "$s" ob1) <= 12 && $(cnt "$s" none) == 0 && $(cnt "$s" direct) == 0 ))"
srv "kill -- -\$(cat /root/load.pid) 2>/dev/null; rm -f /root/load.pid; true"

section "Долгое соединение не перескакивает"
M balancer roundrobin >/dev/null
download 4M
sleep 2
x=$(tcp_ob)
check "загрузка идёт через outbound (ob${x:-?})" test -n "$x"
s=$(spread 1 6)
echo "       новые соединения во время загрузки: $s"
others=$(( $(cnt "$s" ob1) + $(cnt "$s" ob2) + $(cnt "$s" ob3) ))
[[ -n $x ]] && others=$(( others - $(cnt "$s" "ob$x") ))
check "новые соединения уходят и в другие outbound'ы" test "$others" -gt 0
eq "$(tcp_ob)" "$x" "загрузка осталась на своём outbound'е"
check "50 МБ докачались целиком" wait_for 40 dl_done_full

# ======================================================================
section "MTU: большие загрузки и пакеты"
M balancer random >/dev/null
check "50 МБ к клиенту через каскад" bash -c "[[ \$(docker exec vpnt-client1 curl -s -m 60 -o /dev/null -w '%{size_download}' http://$NET_IP:8000/bytes/52428800) == 52428800 ]]"
check "20 МБ от клиента через каскад" bash -c "[[ \$(docker exec vpnt-client1 bash -c 'head -c 20971520 /dev/urandom | curl -s -m 60 --data-binary @- http://$NET_IP:8000/up') == 20971520 ]]"
cli 1 "nft add table ip noicmp; nft 'add chain ip noicmp in { type filter hook input priority 0; }'; nft add rule ip noicmp in icmp type destination-unreachable drop; ip route flush cache"
check "ICMP до клиента не доходит: 20 МБ от клиента всё равно проходят" bash -c "[[ \$(docker exec vpnt-client1 bash -c 'head -c 20971520 /dev/urandom | curl -s -m 60 --data-binary @- http://$NET_IP:8000/up') == 20971520 ]]"
cli 1 "nft delete table ip noicmp"
eq "$(mtus)" "1360 1360 1360" "MTU outbound'ов по умолчанию 1360"
check "пинг 1332 байт (MTU outbound'а) без фрагментации" cli 1 "ping -c 3 -W 2 -M do -s 1332 $NET_IP >/dev/null"
cli 1 "ping -c 2 -W 2 -M do -s 1392 $NET_IP >/dev/null 2>&1; true"     # read the value from the route cache: ping does not print a known MTU
check "крупнее — клиент узнаёт MTU пути от сервера (PMTUD)" cli 1 "ip route get $NET_IP | grep -q 'mtu 1360'"
srv "ip link set ob1 mtu 1420"
check "сбитый MTU наблюдатель возвращает" wait_for 15 mtus_default
srv "sed -i \$'/^\\\\[Interface\\\\]/a mtu=1300 # \\xe9' $ROOT/etc/outbounds/ob2.conf; systemctl restart $PKG-outbound@ob2"
check "MTU из конфига outbound'а важнее умолчания" wait_for 15 bash -c "[[ \$(docker exec vpnt-server cat /sys/class/net/ob2/mtu) == 1300 ]]"
srv "LC_ALL=C sed -i '/^mtu=1300/d' $ROOT/etc/outbounds/ob2.conf; systemctl restart $PKG-outbound@ob2"
check "без строки MTU — снова 1360" wait_for 15 bash -c "[[ \$(docker exec vpnt-server cat /sys/class/net/ob2/mtu) == 1360 ]]"
check "ob2 снова жив" wait_for 60 alive_is 2 True

# ======================================================================
section "Падение и возврат outbound'а: TCP рвётся, UDP переходит"
M balancer roundrobin >/dev/null
upload 1M                                       # ~50 s: still running when the exit dies
sleep 2
victim=$(tcp_ob)
if [[ -z $victim ]]; then
    bad "отправка не найдена в conntrack — выход для падения не выбран"; victim=1
fi
for _ in $(seq 1 16); do                         # UDP stream over the same exit: exits are random, 16 misses in a row with 3 exits is ~0.15 %
    udp_start; sleep 1
    [[ $(udp_last) == "$victim" ]] && break
done
eq "$(udp_last)" "$victim" "TCP-отправка и UDP-поток идут через ob$victim — его и роняем"
ob_down "$victim"
check "ob$victim признан мёртвым (≤ 30 с)" wait_for 30 alive_is "$victim" False
# the reset answers the client's next packet; unacknowledged data is retried with growing intervals
check "TCP-отправка через мёртвый выход оборвана сбросом, а не висит (≤ 25 с)" wait_for 25 dl_broken
check "UDP-поток перешёл на живой outbound" wait_for 10 udp_moved_from "$victim"
s=$(spread 1 9 3)
echo "       при мёртвом ob$victim: $s"
eq "$(cnt "$s" "ob$victim")$(cnt "$s" direct)$(cnt "$s" none)" 000 "новые соединения — только через живые"
cli 1 "pkill -f udpflow.py; true"
ob_up "$victim"
check "ob$victim вернулся" wait_for 60 alive_is "$victim" True
s=$(spread 1 9)
check "после возврата ob$victim снова получает соединения" bash -c "(( $(cnt "$s" "ob$victim") > 0 ))"

section "Пропал интерфейс outbound'а (упал amneziawg-go)"
srv "pkill -f '[a]mneziawg-go ob1'; true"
check "ob1 мёртв сразу" wait_for 15 alive_is 1 False
check "через минуту служба ob1 перезапущена, ob1 снова жив" wait_for 120 alive_is 1 True
out=$(srv "journalctl -u $PKG-balancer.service -o cat --no-pager")
check "перезапуск записан в журнал" has "$out" "ob1: давно мёртв\|ob1: dead for a while"

section "ICMP закрыт на выходе — жив по TCP"
obx 1 "nft add table ip blk; nft 'add chain ip blk out { type filter hook postrouting priority 0; }'; nft add rule ip blk out icmp type echo-request drop"
check "проба ob1 перешла на TCP" wait_for 20 probe_via 1 tcp
eq "$(ob_field 1 alive)" True "ob1 без ICMP остаётся живым"
obx 1 "nft delete table ip blk"
check "проба ob1 вернулась на ICMP" wait_for 20 probe_via 1 icmp

section "Все outbound'ы мертвы — блокировка без утечки"
for n in 1 2 3; do ob_down "$n"; done
check "все признаны мёртвыми" wait_for 30 alive_count 0
s=$(spread 1 3 2)
eq "$(cnt "$s" direct)" 0 "ни одного запроса напрямую"
check "блокировку видно по счётчику kill switch" srv "nft list table ip awgm-cascade | grep -E 'oifname != @obifs.*counter packets [1-9]' >/dev/null"
check "status: живых 0" bash -c "docker exec vpnt-server $PKG --lang ru status | grep -q 'живых 0'"
for n in 1 2 3; do ob_up "$n"; done
check "все вернулись" wait_for 60 alive_count 3
check "клиент снова в интернете через каскад" wait_for 20 client_ok 1

# ======================================================================
section "Самовосстановление правил"
check "таблица каскада удалена" srv "nft delete table ip awgm-cascade && ! nft list table ip awgm-cascade >/dev/null 2>&1"
check "удалённая таблица каскада восстановлена (≤ 15 с)" wait_for 15 srv "nft list table ip awgm-cascade >/dev/null 2>&1"
check "ip rule ob2 удалён" srv "ip rule del priority 1002 && ! ip rule | grep -q 'lookup 102'"
check "удалённый ip rule восстановлен" wait_for 15 srv "ip rule | grep -q 'lookup 102'"
check "маршрут ob3 удалён" srv "ip route flush table 103 && ! ip route show table 103 | grep -q ."
check "удалённый маршрут outbound'а восстановлен" wait_for 15 srv "ip route show table 103 | grep -q 'dev ob3'"
srv "systemctl restart nftables.service"
check "после перезапуска nftables каскад на месте" wait_for 15 srv "nft list table ip awgm-cascade >/dev/null 2>&1"
srv "systemctl restart ufw.service $PKG@awg0.service"      # nftables.conf flushes the whole ruleset, ufw and the VPN NAT
check "клиент работает после восстановления" wait_for 20 client_ok 1
# the server VPN restarted: client 2 re-handshakes only on its own traffic (WireGuard rekey timeout)
check "второй клиент работает после восстановления" wait_for 30 client_ok 2
out=$(srv "journalctl -u $PKG-balancer.service -o cat --no-pager")
check "наблюдатель записал восстановление в журнал" has "$out" "возвращены\|restored"

# ======================================================================
section "outbound remove и add при включённом каскаде"
M balancer roundrobin >/dev/null
spread 1 6 >/dev/null
check "у ob2 есть соединения" srv "conntrack -L --mark $((2 << 24))/$((127 << 24)) 2>/dev/null | grep -q ."
M outbound remove exit2 -y >/dev/null 2>&1
check "remove: правило ufw и ip rule ob2 сняты" srv "! ufw status | grep -qE ' ob2 ' && ! ip rule | grep -q 'lookup 102'"
check "remove: соединения ob2 сброшены" srv "! conntrack -L --mark $((2 << 24))/$((127 << 24)) 2>/dev/null | grep -q ."
s=$(spread 1 9)
eq "$(cnt "$s" ob2)$(cnt "$s" direct)$(cnt "$s" none)" 000 "удалённый ob2 не получает соединений, остальные работают"
M --lang ru outbound add exit2 --conf /root/ob/ob2.conf >/dev/null 2>&1
check "add: правило ufw и ip rule ob2 на месте" srv "ufw status | grep -qE 'on ob2 +ALLOW FWD' && ip rule | grep -q 'lookup 102'"
check "добавленный снова ob2 жив" wait_for 60 alive_is 2 True    # same config re-added: OK_N good probes
s=$(spread 1 9)
check "ob2 снова получает соединения" bash -c "(( $(cnt "$s" ob2) > 0 ))"

# ======================================================================
# Client routes: c1 (10.66.66.2) is switched, c2 (10.66.66.3) is the control. Outbound names: exit1..exit3.
jget() { python3 -c "import sys, json; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$1"; }
route_of() { M route "$1" --json | jget "d['route']$2"; }        # route_of c1 "['effective']['target']"
eff_is() { [[ $(route_of "$1" "['effective']['target']") == "$2" ]]; }
in_set() { grep -q -- "$2" <<< "$(srv "nft list set ip awgm-cascade $1")"; }
in_pin() { grep -qE -- "$1 : 0x0*${2}000000" <<< "$(srv "nft list map ip awgm-cascade pin")"; }   # in_pin 10.66.66.2 2
udp_tail() { cli 1 "grep -v '^-' /tmp/udp | tail -${1:-1}" | sort -u | xargs; }
# state --check must not change: data files, etc listing, cascade table
snap() { srv "md5sum $ROOT/clients/clients.csv $ROOT/etc/outbounds/outbounds.csv $ROOT/etc/config; ls $ROOT/etc $ROOT/clients; nft -s list table ip awgm-cascade | md5sum"; }

section "route: напрямую"
M balancer roundrobin >/dev/null
eq "$(M route c1 direct >/dev/null 2>&1; echo $?)" 0 "route c1 direct"
s=$(spread 1 8)
eq "$(cnt "$s" direct)" 8 "direct: клиент выходит с адреса сервера"
s=$(spread 2 6)
eq "$(cnt "$s" direct)$(cnt "$s" none)" 00 "клиент 2 по-прежнему только через outbound'ы"
check "адрес c1 в наборе direct" in_set direct 10.66.66.2
eq "$(route_of c1 "['effective']['target']")" direct "route --json: действует direct"
check "большая загрузка напрямую без clamp" bash -c "[[ \$(docker exec vpnt-client1 curl -s -m 60 -o /dev/null -w '%{size_download}' http://$NET_IP:8000/bytes/52428800) == 52428800 ]]"

section "route: закрепление за outbound'ом"
M route c1 exit2 >/dev/null 2>&1
eq "$(route_of c1 "['fallback']")" blocked "резерв по умолчанию — blocked"
s=$(spread 1 12)
eq "$(cnt "$s" ob2)" 12 "закреплённый: все новые соединения через exit2"
check "pin: 10.66.66.2 → метка exit2" in_pin 10.66.66.2 2
check "из набора direct ушёл" bash -c "! docker exec vpnt-server nft list set ip awgm-cascade direct | grep -q 10.66.66.2"
s=$(spread 2 9)
check "клиент 2 — через балансер (не один outbound)" bash -c "(( ($(cnt "$s" ob1) > 0) + ($(cnt "$s" ob2) > 0) + ($(cnt "$s" ob3) > 0) >= 2 ))"

section "Резерв: blocked / cascade / direct"
for fb in blocked cascade direct; do
    M route c1 exit2 --fallback "$fb" >/dev/null 2>&1
    ob_down 2
    check "[$fb] exit2 признан мёртвым" wait_for 30 alive_is 2 False
    s=$(spread 1 6 3)
    echo "       [$fb] при мёртвом exit2: $s"
    case $fb in
        blocked) eq "$(cnt "$s" none)" 6 "[blocked] без интернета, напрямую — ни одного"
                 eq "$(route_of c1 "['effective']['target']")/$(route_of c1 "['effective']['reason']")" blocked/outbound_dead "[blocked] route --json: blocked, outbound_dead"
                 check "[blocked] адрес в наборе blocked" in_set blocked 10.66.66.2 ;;
        cascade) eq "$(cnt "$s" ob2)$(cnt "$s" direct)$(cnt "$s" none)" 000 "[cascade] через живые outbound'ы"
                 eq "$(route_of c1 "['effective']['target']")" cascade "[cascade] route --json: cascade" ;;
        direct)  eq "$(cnt "$s" direct)" 6 "[direct] напрямую с адреса сервера" ;;
    esac
    s=$(spread 2 4)
    eq "$(cnt "$s" ob2)$(cnt "$s" direct)$(cnt "$s" none)" 000 "[$fb] клиент 2 не затронут"
    ob_up 2
    check "[$fb] exit2 вернулся" wait_for 60 alive_is 2 True
    s=$(spread 1 6)
    eq "$(cnt "$s" ob2)" 6 "[$fb] после возврата новые соединения снова через exit2"
done

section "Возврат outbound'а: открытое на резерве соединение остаётся, новые — через outbound"
M route c1 exit2 --fallback direct >/dev/null 2>&1
ob_down 2
check "exit2 мёртв" wait_for 30 alive_is 2 False
udp_start; sleep 3
eq "$(udp_tail)" "$SRV_OUT" "UDP-поток на резерве direct идёт напрямую"
check "соединение резерва помечено как прямое (метка 127)" srv "conntrack -L -p udp -s 10.66.66.2 --dport 9000 2>/dev/null | grep -q 'mark=$((127 << 24))'"
ob_up 2
check "exit2 вернулся" wait_for 60 alive_is 2 True
sleep 3
eq "$(udp_tail 5)" "$SRV_OUT" "после возврата exit2 старый UDP-поток по-прежнему напрямую (conntrack не сброшен)"
s=$(spread 1 6)
eq "$(cnt "$s" ob2)" 6 "а новые соединения — через exit2"
cli 1 "pkill -f udpflow.py; true"

section "Все outbound'ы мертвы: direct работает"
M route c1 direct >/dev/null 2>&1
for n in 1 2 3; do ob_down "$n"; done
check "все признаны мёртвыми" wait_for 30 alive_count 0
check "direct-клиент в интернете" direct_ok 1
eq "$(exit_of 2 3)" none "клиент 2 (cascade) заблокирован"
eq "$(route_of c2 "['effective']['target']")/$(route_of c2 "['effective']['reason']")" blocked/all_dead "route --json: blocked, all_dead"
M route c1 exit2 --fallback direct >/dev/null 2>&1
eq "$(exit_of 1 3)" direct "закреплённый с резервом direct — напрямую"
M route c1 exit2 --fallback cascade >/dev/null 2>&1
eq "$(exit_of 1 3)/$(route_of c1 "['effective']['target']")" none/blocked "резерв cascade при всех мёртвых — блокировка"
for n in 1 2 3; do ob_up "$n"; done
check "все вернулись" wait_for 60 alive_count 3

section "rename, remove: маршрут и адрес"
M route c1 exit3 >/dev/null 2>&1
eq "$(route_of c1 "['outbound']")/$(route_of c1 "['fallback']")" exit3/cascade "смена outbound'а без --fallback сохраняет прежний резерв"
eq "$(M route c1 c2 cascade --check >/dev/null 2>&1; echo $?)" 0 "закреплённый с резервом и обычный клиент вместе переводятся на cascade"
eq "$(M route c1 direct --check >/dev/null 2>&1; echo $?)" 0 "закреплённый с резервом переводится на direct без --fallback"
eq "$(M rename c1 c1x >/dev/null 2>&1; echo $?)" 0 "rename c1 → c1x"
eq "$(route_of c1x "['mode']")/$(route_of c1x "['outbound']")" outbound/exit3 "маршрут переехал вместе с клиентом"
s=$(spread 1 6)
eq "$(cnt "$s" ob3)" 6 "после rename — по-прежнему через exit3"
M rename c1x c1 >/dev/null 2>&1
# outbound rename: the numbered tunnel stays, pinned clients and the country follow the name
M outbound geo exit3 FI >/dev/null 2>&1
pid3=$(srv "systemctl show -p MainPID --value $PKG-outbound@ob3 2>/dev/null")
eq "$(M outbound rename exit3 fi-hel --check >/dev/null 2>&1; echo $?)" 0 "outbound rename --check"
eq "$(M outbound list --json | jget 'sorted(o["name"] for o in d["outbounds"])')" "['exit1', 'exit2', 'exit3']" "--check ничего не переименовал"
eq "$(M outbound rename exit3 fi-hel >/dev/null 2>&1; echo $?)" 0 "outbound rename exit3 → fi-hel"
eq "$(route_of c1 "['outbound']")/$(route_of c1 "['fallback']")" fi-hel/cascade "закреплённый клиент остался за переименованным, резерв прежний"
eq "$(ob_field 3 name)/$(ob_field 3 country)/$(ob_field 3 alive)" fi-hel/FI/True "тот же ob3: страна переехала, живость не сбросилась"
eq "$(srv "systemctl show -p MainPID --value $PKG-outbound@ob3 2>/dev/null")" "$pid3" "туннель ob3 не перезапускался"
s=$(spread 1 6)
eq "$(cnt "$s" ob3)" 6 "после outbound rename — по-прежнему через ob3"
out=$(M outbound rename fi-hel exit1 --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/ob_exists" "outbound rename в занятое имя — отказ"
eq "$(M outbound rename fi-hel direct >/dev/null 2>&1; echo $?)" 2 "outbound rename в слово маршрута — код 2"
eq "$(M outbound rename nosuch x1 >/dev/null 2>&1; echo $?)" 1 "outbound rename неизвестного — код 1"
eq "$(M outbound rename fi-hel 'bad name' >/dev/null 2>&1; echo $?)" 1 "outbound rename: неверное имя"
M outbound rename fi-hel exit3 >/dev/null 2>&1
M outbound geo exit3 auto >/dev/null 2>&1
eq "$(route_of c1 "['outbound']")" exit3 "обратное переименование"
M add c3 --route direct >/dev/null 2>&1
check "add --route direct: адрес c3 сразу в direct" in_set direct 10.66.66.4
M remove c3 -y >/dev/null 2>&1
check "remove: адрес сразу ушёл из direct (без ожидания наблюдателя)" bash -c "! docker exec vpnt-server nft list set ip awgm-cascade direct | grep -q 10.66.66.4"

section "outbound remove с закреплёнными клиентами"
M route c1 exit2 >/dev/null 2>&1
out=$(M outbound remove exit2 -y --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"], d["pinned_clients"], "message" in d' <<< "$out")" "1/('ob_pinned', ['c1'], True)" "отказ: JSON со списком клиентов"
check "outbound остался и работает" alive_is 2 True
out=$(M --lang ru outbound remove exit2 -y 2>&1); rc=$?
check "отказ по-русски, с именем клиента" bash -c "(( $rc == 1 )) && grep -q 'закреплены' <<< \"\$1\" && grep -q c1 <<< \"\$1\"" _ "$out"
out=$(M --lang en outbound remove exit2 -y 2>&1); rc=$?
check "отказ по-английски" bash -c "(( $rc == 1 )) && grep -q 'pinned to outbound exit2' <<< \"\$1\"" _ "$out"
eq "$(M outbound list --json | jget 'dict(sorted((o["name"], o["pinned_clients"]) for o in d["outbounds"]))')" "{'exit1': [], 'exit2': ['c1'], 'exit3': []}" "outbound list --json: pinned_clients"

section "Имена outbound'ов: ключевые слова маршрута заняты"
for nm in cascade direct blocked; do
    out=$(M outbound add "$nm" --conf /root/ob/ob1.conf --json 2>&1 >/dev/null); rc=$?
    eq "$rc/$(jget 'd["error"]' <<< "$out")" "2/ob_name_reserved" "outbound add $nm — отказ"
done
out=$(M outbound add exit1 --conf /root/ob/ob1.conf --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/ob_exists" "занятое имя — отказ"

section "add --route и проверка ввода"
out=$(M add c4 --route exit1 --fallback cascade --json)
eq "$(jget 'd["client"]["route"]["mode"], d["client"]["route"]["outbound"], d["client"]["route"]["fallback"]' <<< "$out")" "('outbound', 'exit1', 'cascade')" "add --route exit1 --fallback cascade"
M remove c4 -y >/dev/null 2>&1
eq "$(M add c5 --json | jget 'd["client"]["route"]["mode"]')" cascade "add без --route — cascade"
M remove c5 -y >/dev/null 2>&1
out=$(M add c6 --route nosuch --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/route_ob_not_found" "add --route с неизвестным outbound'ом"
out=$(M add c6 --fallback direct --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "2/route_fallback_needs_outbound" "add --fallback без outbound'а"
out=$(M route nosuch direct --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"], d["schema"]' <<< "$out")" "1/('client_not_found', 1)" "route: неизвестный клиент"
out=$(M route c2 nosuchob --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/route_ob_not_found" "route: неизвестный outbound"
eq "$(M route c2 direct --fallback bogus >/dev/null 2>&1; echo $?)" 2 "route: неверный --fallback — код 2"
eq "$(M route --fallback cascade >/dev/null 2>&1; echo $?)" 2 "route --fallback без клиента — код 2"
out=$(M route c2 direct --fallback cascade --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "2/route_fallback_needs_outbound" "route: резерв только у закреплённого"

section "Несколько клиентов: всё или ничего"
h=$(srv "md5sum < $ROOT/clients/clients.csv")
out=$(M route c1 c2 nosuch direct --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/client_not_found" "один неизвестный — отказ"
eq "$(srv "md5sum < $ROOT/clients/clients.csv")" "$h" "clients.csv не изменился"
check "c1 по-прежнему закреплён" in_pin 10.66.66.2 2
out=$(M route c1 c2 direct --json); rc=$?
eq "$rc/$(jget '[c["route"]["mode"] for c in d["clients"]]' <<< "$out")" "0/['direct', 'direct']" "route c1 c2 direct"
check "оба в наборе direct" bash -c "docker exec vpnt-server nft list set ip awgm-cascade direct | grep -q 10.66.66.2 && docker exec vpnt-server nft list set ip awgm-cascade direct | grep -q 10.66.66.3"
M route c2 cascade >/dev/null 2>&1

section "route: только резерв у нескольких клиентов"
M route c1 c2 exit1 --fallback blocked >/dev/null 2>&1
out=$(M route c1 c2 --fallback direct --json); rc=$?
eq "$rc/$(jget '[(c["route"]["outbound"], c["route"]["fallback"]) for c in d["clients"]]' <<< "$out")" "0/[('exit1', 'direct'), ('exit1', 'direct')]" "route c1 c2 --fallback direct: резерв сменился, outbound прежний"
M route c2 cascade >/dev/null 2>&1
out=$(M route c1 c2 --fallback direct --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "2/route_fallback_needs_outbound" "только резерв: незакреплённый клиент — отказ, ничего не изменено"
eq "$(route_of c1 "['fallback']")" direct "c1 не тронут после отказа"
M route c1 exit2 --fallback blocked >/dev/null 2>&1

section "--check: ничего не меняет, ошибки показывает"
srv "sed 's|^Address.*|Address = 10.201.9.9/32|' /root/ob/ob1.conf > /root/ob/chk.conf"
M route c1 exit2 >/dev/null 2>&1
a=$(snap)
for cmd in "route c1 direct" "route c1 c2 exit1 --fallback direct" "add chk --route direct" "remove c2" "rename c2 c2x" \
           "outbound add chk --conf /root/ob/chk.conf" "outbound remove exit3" "cascade on" "cascade off --to direct" \
           "balancer load" "config set qr yes"; do
    # shellcheck disable=SC2086
    out=$(M $cmd --check --json); rc=$?
    eq "$rc/$(jget 'd["ok"], d["check"], d["nft"]' <<< "$out")" "0/(True, True, 'ok')" "--check $cmd"
done
eq "$(snap)" "$a" "--check: файлы и правила не изменились"
check "--check: outbound chk не появился" bash -c "! docker exec vpnt-server $PKG outbound list | grep -q '^chk '"
out=$(M route c1 nosuch --check --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/route_ob_not_found" "--check: неизвестный outbound"
out=$(M outbound remove exit2 --check --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/ob_pinned" "--check: outbound с закреплёнными"
out=$(M cascade off --check --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "2/cascade_off_need_to" "--check: cascade off без --to"
out=$(M --lang ru route c1 direct --check 2>&1); rc=$?
check "--check по-русски: «ничего не изменено»" bash -c "(( $rc == 0 )) && grep -q 'ничего не изменено' <<< \"\$1\"" _ "$out"
eq "$(M list --check >/dev/null 2>&1; echo $?)" 2 "--check у команды без проверки — код 2"
eq "$(snap)" "$a" "после ошибок --check тоже ничего не изменилось"

section "Маршруты после nft flush"
M route c2 direct >/dev/null 2>&1
srv "nft delete table ip awgm-cascade"
check "таблица и группы восстановлены наблюдателем" wait_for 15 bash -c "docker exec vpnt-server nft list map ip awgm-cascade pin | grep -q 10.66.66.2 && docker exec vpnt-server nft list set ip awgm-cascade direct | grep -q 10.66.66.3"
M route c2 cascade >/dev/null 2>&1

section "JSON-формы и языки"
out=$(M list --json)
eq "$(jget 'all(set(c["route"]) == {"mode", "outbound", "fallback", "effective"} and set(c["route"]["effective"]) == {"target", "outbound", "reason"} for c in d["clients"])' <<< "$out")" True "list --json: объект route у каждого клиента"
eq "$(M show c1 --json | jget 'd["client"]["route"]["outbound"]')" exit2 "show --json: route"
eq "$(M route --json | jget 'd["cascade"], [r["name"] for r in d["routes"]]')" "(True, ['c1', 'c2'])" "route --json: все клиенты"
eq "$(M cascade --json | jget 'sorted(d["cascade"]["routes"]), d["cascade"]["routes"]["configured"]')" "(['configured', 'effective', 'fallback_active'], {'cascade': 1, 'direct': 0, 'outbound': 1})" "cascade --json: сводка маршрутов"
eq "$(M status --json | jget 'd["status"]["cascade"]["routes"]["effective"]["outbound"]')" 1 "status --json: сводка маршрутов"
check "route по-русски" bash -c "docker exec vpnt-server $PKG --lang ru route | grep -q 'КЛИЕНТ.*МАРШРУТ'"
check "route по-английски" bash -c "docker exec vpnt-server $PKG --lang en route | grep -q 'CLIENT.*ROUTE'"
check "status: закреплённые клиенты видны" bash -c "docker exec vpnt-server $PKG --lang ru status | grep -q 'через свой outbound 1'"
M route c1 exit2 --fallback cascade >/dev/null 2>&1     # for reboot and restore: c1 pinned, c2 on cascade

# ======================================================================
section "Перезагрузка сервера"
# Docker may swap networks (eth0 ↔ eth1) on container restart, while real servers keep interface names;
# restart until the "internet" is on eth0 again, otherwise the direct exit (NAT on eth0) after cascade off
# would fail because of the bed, not the package
order_ok=no
for _ in 1 2 3 4 5; do
    docker restart vpnt-server >/dev/null
    wait_for 60 srv "systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded'" >/dev/null
    srv "ip -o -4 addr show eth0 | grep -q ' $SRV_OUT/'" && { order_ok=yes; break; }
    echo "       стенд: Docker переставил интерфейсы сервера, перезапуск ещё раз"
done
eq "$order_ok" yes "стенд: интерфейсы сервера на своих местах после перезапуска"
check "сервер загрузился" wait_for 60 srv "systemctl is-system-running 2>/dev/null | grep -qE 'running|degraded'"
units="$PKG-cascade.service $PKG-balancer.service $PKG@awg0.service $PKG-outbound@ob1.service $PKG-outbound@ob2.service $PKG-outbound@ob3.service"
check "каскад, наблюдатель, VPN и outbound'ы поднялись (каждая служба)" wait_for 20 srv "for u in $units; do systemctl is-active --quiet \$u || exit 1; done"
check "клиент снова через каскад" wait_for 60 client_ok 1
s=$(spread 1 10)
eq "$(cnt "$s" direct)" 0 "после перезагрузки — ни одного запроса напрямую"
eq "$(mtus)" "1360 1360 1360" "после перезагрузки MTU outbound'ов на месте"
eq "$(route_of c1 "['outbound']")/$(route_of c1 "['fallback']")" exit2/cascade "после перезагрузки маршрут c1 на месте"
s=$(spread 1 6)
eq "$(cnt "$s" ob2)" 6 "после перезагрузки закреплённый — через exit2"

section "Обновление пакета без разрыва"
check "до обновления все живы" wait_for 30 alive_count 3
cli 1 "rm -f /tmp/ping; (ping -i 0.2 -c 100 $NET_IP > /tmp/ping 2>&1 &)"
download 4M
sleep 2
srv "for n in 1 2 3; do ip link set ob\$n mtu 1420; done"      # as left by an older version
t0=$(srv "date +%s")
eq "$(srv "dpkg -i $DEB_IN >/dev/null 2>&1; echo \$?")" 0 "dpkg -i поверх установленного"
check "наблюдатель работает после обновления, без перезапусков по кругу" wait_for 10 srv "systemctl is-active --quiet $PKG-balancer.service && [[ \$(systemctl show -p NRestarts --value $PKG-balancer.service) == 0 ]]"
check "после обновления MTU outbound'ов 1360" wait_for 15 mtus_default
check "новый наблюдатель пишет состояние" wait_for 15 srv "python3 -c \"import json,sys; sys.exit(not json.load(open('/run/$PKG/balancer.json'))['updated'] > $t0)\""
check "состояние пережило перезапуск: никто не стал мёртвым" srv "! journalctl -u $PKG-balancer.service --since @$t0 -o cat --no-pager | grep -q 'мёртв\|dead'"
check "загрузка 50 МБ не прервалась" wait_for 40 dl_done_full
sleep 15
loss=$(cli 1 "grep -o '[0-9.]*% packet loss' /tmp/ping" | cut -d% -f1)
lossok=no; [[ $loss =~ ^[0-9.]+$ ]] && (( ${loss%%.*} <= 1 )) && lossok=yes
eq "$lossok" yes "пинг во время обновления без потерь (потеря ${loss:-?} %, допуск 1 %)"

# ======================================================================
section "backup → purge → установка с нуля → restore"
M balancer load >/dev/null
M backup /root/b.tgz >/dev/null 2>&1
check "в архиве outbound'ы и включённый каскад" srv "tar tzf /root/b.tgz | grep -q etc/cascade && tar tzf /root/b.tgz | grep -q etc/outbounds/ob3.conf"
srv "DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq $PKG >/dev/null 2>&1"
eq "$(leftovers)" "END " "purge: следов каскада нет"
s=$(spread 1 3 2)
eq "$(cnt "$s" direct)" 0 "после purge клиент не выходит напрямую (VPN снят)"
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"
out=$(M restore /root/b.tgz -y 2>&1); rc=$?
eq "$rc" 0 "restore"
check "каскад восстановлен со всеми outbound'ами" wait_for 20 alive_count 3
eq "$(M balancer --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["balancer"])')" load "режим балансера восстановлен"
check "клиент через каскад после restore" wait_for 60 client_ok 1
eq "$(mtus)" "1360 1360 1360" "после restore MTU outbound'ов 1360"
eq "$(route_of c1 "['outbound']")/$(route_of c2 "['mode']")" exit2/cascade "после restore маршруты клиентов на месте"
s=$(spread 1 6)
eq "$(cnt "$s" ob2)" 6 "после restore закреплённый — через exit2"

section "apt remove и повторная установка"
srv "DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq $PKG >/dev/null 2>&1"
eq "$(leftovers)" "END " "remove: следов каскада нет"
check "remove: данные каскада сохранены" srv "test -e $ROOT/etc/cascade && test -s $ROOT/etc/outbounds/outbounds.csv"
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"
check "после установки каскад снова работает" wait_for 30 alive_count 3
check "клиент через каскад" wait_for 60 client_ok 1
check "второй клиент через каскад (после перезапуска VPN — новое рукопожатие)" wait_for 60 client_ok 2

# ======================================================================
section "cascade off: куда клиентов с маршрутом cascade"
out=$(M --lang en cascade off 2>&1); rc=$?
check "без --to вне терминала — ошибка с подсказкой" bash -c "(( $rc == 2 )) && grep -q -- '--to' <<< \"\$1\"" _ "$out"
out=$(M cascade off --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "2/cascade_off_need_to" "--json без --to — ошибка"
check "каскад остался включён" bash -c "[[ \$(docker exec vpnt-server $PKG cascade --json | grep -o '\"enabled\": [a-z]*') == '\"enabled\": true' ]]"
out=$(M --lang en cascade off --to exit3 2>&1); rc=$?
eq "$rc" 0 "cascade off --to exit3"
check "сообщение на английском" has "$out" "Cascade is off"
eq "$(route_of c2 "['mode']")/$(route_of c2 "['outbound']")/$(route_of c2 "['fallback']")" outbound/exit3/blocked "маршрут c2 переписан насовсем: exit3, резерв blocked"
eq "$(route_of c1 "['outbound']")" exit2 "закреплённый c1 не тронут"
s=$(spread 2 6); eq "$(cnt "$s" ob3)" 6 "c2 — через exit3"
s=$(spread 1 6); eq "$(cnt "$s" ob2)" 6 "c1 — по-прежнему через exit2"
check "таблица осталась, но без балансера" srv "nft list chain ip awgm-cascade route >/dev/null && ! nft list chain ip awgm-cascade route | grep -q 'jump pick'"
check "наблюдатель работает (закреплённым нужен резерв)" srv "systemctl is-active --quiet $PKG-balancer.service"
eq "$(M route c2 --json | jget 'd["route"]["effective"]["target"]')" outbound "route --json при выключенном каскаде"

section "cascade on: никого не переносит"
eq "$(M cascade on >/dev/null 2>&1; echo $?)" 0 "cascade on"
eq "$(route_of c1 "['outbound']")/$(route_of c2 "['outbound']")" exit2/exit3 "маршруты не изменились"
check "балансер снова в цепочке route" srv "nft list chain ip awgm-cascade route | grep -q 'jump pick'"
M route c1 c2 cascade >/dev/null 2>&1

section "cascade off --to direct"
out=$(M --lang en cascade off --to direct 2>&1); rc=$?
eq "$rc" 0 "cascade off --to direct"
check "сообщение на английском" has "$out" "Cascade is off"
eq "$(route_of c1 "['mode']")/$(route_of c2 "['mode']")" direct/direct "маршруты переписаны на direct"
if wait_for 10 direct_ok 1; then
    ok "клиенты снова выходят напрямую"
else
    bad "клиенты снова выходят напрямую" "выход: $(exit_of 1)"
    srv "ip rule; nft list tables; ip route; systemctl is-active $PKG@awg0.service; conntrack -L -s 10.66.66.2 2>/dev/null | head" | sed 's/^/       /'
fi
check "закреплённых нет: таблица и правила маршрутизации сняты" srv "! nft list tables | grep -q awgm-cascade && ! ip rule | grep -qE 'lookup 1[0-9][0-9] '"
if wait_for 10 srv "! systemctl is-active --quiet $PKG-balancer.service && ! test -e /run/$PKG"; then
    ok "наблюдатель остановлен, его состояние убрано"
else
    bad "наблюдатель остановлен, его состояние убрано" \
        "$(srv "systemctl is-active $PKG-balancer.service; systemctl is-enabled $PKG-balancer.service; ls -la /run/$PKG 2>&1; journalctl -u $PKG-balancer.service -n 15 --no-pager -o short-precise" | tr '\n' ' ')"
fi
check "ufw: правила пересылки в outbound'ы сняты" srv "ufw status >/dev/null && ! ufw status | grep -qE ' ob[0-9]+ '"
check "outbound'ы остаются поднятыми" srv "systemctl is-active --quiet $PKG-outbound@ob1.service"
check "флага закреплённых нет" srv "! test -e $ROOT/etc/cascade-pinned"

# ======================================================================
printf '\n\033[1mИтого каскад (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
