#!/bin/bash
#
# Каскад awg-manager на стенде: сервер, два клиента, три выхода (ob1, ob2 — AmneziaWG, ob3 — WireGuard),
# «интернет» 172.31.0.20. Каскад и прямой выход, режимы балансера, падение и возврат выхода, блокировка без
# утечки, перенос UDP и обрыв TCP мёртвого выхода, MTU, самовосстановление правил, перезагрузка, обновление,
# remove/purge, backup/restore.
#   tests/cascade_tests.sh [образ]     по умолчанию debian:trixie
#   KEEP=1 tests/cascade_tests.sh      оставить стенд после тестов
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

# shellcheck disable=SC2034  # PROTO читает common.sh
PROTO=awg
BASE="${1:-debian:trixie}"
PKG=awg-manager
ROOT=/opt/$PKG
SRV_IP=172.30.0.10      # адрес сервера для клиентов
SRV_OUT=172.31.0.10     # адрес сервера, который видит «интернет» (прямой выход)
NET_IP=172.31.0.20
SILENT=198.51.100.9                             # отвечать некому: соединение остаётся new
OB_IP=(- 172.31.0.41 172.31.0.42 172.31.0.43)
OB_IF=(- awg0 awg0 wg0) # интерфейс сервера на выходе
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s [%s]\033[0m\n' "$1" "$(date +%H:%M:%S)"; }

srv()  { docker exec -i vpnm-server bash -c "$1"; }
M()    { docker exec -i vpnm-server "$PKG" "$@"; }
cli()  { local c=$1; shift; docker exec -i "vpnm-client$c" bash -c "$1"; }
obx()  { local n=$1; shift; docker exec -i "vpnm-ob$n" bash -c "$1"; }
# wait_for СЕКУНД КОМАНДА...: ждать, пока команда не станет истинной
wait_for() { local t=$1; shift; for _ in $(seq 1 "$t"); do "$@" && return 0; sleep 1; done; "$@"; }

# откуда клиент вышел в интернет: ob1|ob2|ob3|direct|none (нет ответа)
exit_of() {
    local a; a=$(docker exec "vpnm-client$1" curl -s -m "${2:-4}" "http://$NET_IP:8000/ip")
    case "$a" in
        "${OB_IP[1]}") echo ob1 ;; "${OB_IP[2]}") echo ob2 ;; "${OB_IP[3]}") echo ob3 ;;
        "$SRV_OUT") echo direct ;; *) echo none ;;
    esac
}
# распределение N запросов клиента: «ob1=… ob2=… ob3=… direct=… none=…»; третий аргумент — таймаут запроса
spread() {      # без ассоциативных массивов: /bin/bash на macOS — 3.2
    local out="" x
    for _ in $(seq 1 "$2"); do out+="$(exit_of "$1" "${3:-4}")"$'\n'; done
    for x in ob1 ob2 ob3 direct none; do printf '%s=%s ' "$x" "$(grep -cx "$x" <<< "$out")"; done
}
cnt() { grep -o "$2=[0-9]*" <<< "$1" | cut -d= -f2; }          # cnt "$spread" ob1
client_ok() { [[ $(exit_of "$1") == ob[123] ]]; }
direct_ok() { [[ $(exit_of "$1" 3) == direct ]]; }
connect() {
    docker exec vpnm-server cat "$ROOT/clients/$2.conf" | grep -v '^DNS' \
        | docker exec -i "vpnm-client$1" bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf'
    docker exec "vpnm-client$1" bash -c 'awg-quick down awg0 >/dev/null 2>&1; WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
}
# поле outbound'а obN из outbound list --json (None — null); поле cascade --json
ob_field() { M outbound list --json | python3 -c "import json,sys; print(next(o['$2'] for o in json.load(sys.stdin)['outbounds'] if o['iface']=='ob$1'))"; }
casc() { M cascade --json | python3 -c "import json,sys; print(json.load(sys.stdin)['cascade'].get('$1'))"; }
alive_is() { [[ $(ob_field "$1" alive) == "$2" ]]; }           # alive_is 2 True
alive_count() { [[ $(casc outbounds_alive) == "$1" ]]; }
selected_is() { [[ $(casc selected) == "$1" ]]; }
share_below() { local v; v=$(ob_field "$1" share_pct); [[ $v =~ ^[0-9]+$ ]] && (( v < $2 )); }
probe_via() { [[ $(srv "python3 -c \"import json; print(json.load(open('/run/$PKG/balancer.json'))['outbounds']['$1']['via'])\"") == "$2" ]]; }
# выход «пропал»: userspace AmneziaWG — пауза контейнера, WireGuard в ядре — интерфейс вниз (пауза не трогает ядро)
ob_down() { if [[ ${OB_IF[$1]} == wg0 ]]; then obx "$1" "ip link set wg0 down"; else docker pause "vpnm-ob$1" >/dev/null; fi; }
ob_up()   { if [[ ${OB_IF[$1]} == wg0 ]]; then obx "$1" "ip link set wg0 up; ip route replace 10.201.$1.0/24 dev wg0"; else docker unpause "vpnm-ob$1" >/dev/null; fi; }
delay()   { obx "$1" "tc qdisc replace dev eth0 root netem delay ${2}ms" || bad "tc netem на ob$1 (нужен модуль ядра sch_netem)"; }
nodelay() { obx "$1" "tc qdisc del dev eth0 root 2>/dev/null; true"; }
leftovers() {   # следы каскада в системе; «END» без ничего перед ним — чисто (и команда действительно выполнилась)
    srv "nft list tables | grep -q awgm-cascade && echo table; ip rule | grep -qE 'lookup 1[0-9][0-9] ' && echo rule
         ip -o link | grep -qE ' ob[0-9]+[:@]' && echo iface; ufw status | grep -qE ' ob[0-9]+ ' && echo ufw
         systemctl list-units --all --no-legend '$PKG-balancer*' '$PKG-cascade*' '$PKG-outbound@*' | grep -v not-found | grep -q . && echo units
         [ -e /run/$PKG ] && echo run; echo END" | tr '\n' ' '
}
# метка выхода (1..3) у установленного TCP-соединения клиента к «интернету»; пусто — не нашлось
tcp_ob() {
    local m; m=$(srv "conntrack -L -p tcp --dport 8000 -s 10.66.66.2 --state ESTABLISHED 2>/dev/null | grep -o 'mark=[0-9]*' | head -1" | cut -d= -f2)
    [[ $m =~ ^[0-9]+$ ]] && (( m > 0 )) && echo $(( m >> 24 ))
}
# долгая загрузка клиента 1 (50 МБ со скоростью $1) в фоне: /tmp/dl — «размер rc=код»
download() {
    srv "conntrack -D -p tcp --dport 8000 -s 10.66.66.2 >/dev/null 2>&1; true"
    cli 1 "rm -f /tmp/dl; ( (curl -s --limit-rate $1 -o /dev/null -w '%{size_download}' http://$NET_IP:8000/bytes/52428800 > /tmp/dl 2>&1; echo \" rc=\$?\" >> /tmp/dl) & )"
}
# долгая отправка с клиента 1 (50 МБ со скоростью $1): клиент сам шлёт данные — сброс TCP мёртвого выхода
upload() {
    srv "conntrack -D -p tcp --dport 8000 -s 10.66.66.2 >/dev/null 2>&1; true"
    cli 1 "rm -f /tmp/dl; ( (head -c 52428800 /dev/zero | curl -s --limit-rate $1 --data-binary @- -o /dev/null -w '%{size_upload}' http://$NET_IP:8000/up > /tmp/dl 2>&1; echo \" rc=\$?\" >> /tmp/dl) & )"
}
dl_done_full() { [[ $(cli 1 "cat /tmp/dl") == "52428800 rc=0" ]]; }
dl_broken() { local r; r=$(cli 1 "cat /tmp/dl"); [[ $r == *rc=* && $r != *rc=0 ]]; }
# UDP-поток клиента 1 с постоянного порта: каждые 0,2 с запрос, ответ «интернета» — адрес выхода; /tmp/udp — по строке
udp_start() {
    cli 1 "pkill -f udpflow.py; rm -f /tmp/udp; true"
    cli 1 "cat > /tmp/udpflow.py" <<'PY'
import socket, time
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(0.2); s.bind(("0.0.0.0", 0))
with open("/tmp/udp", "a", buffering=1) as f:
    while True:
        s.sendto(b"x", ("172.31.0.20", 9000))
        try:
            f.write(s.recvfrom(64)[0].decode() + "\n")
        except OSError:
            f.write("-\n")
        time.sleep(0.2)
PY
    docker exec -d vpnm-client1 python3 /tmp/udpflow.py
}
# два пакета разом с одного порта (как запросы A и AAAA у DNS), 20 раз с новых портов: сколько раз ответ пришёл на оба
udp_pairs() {
    cli 1 "python3 -c '
import socket
ok = 0
for _ in range(20):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(1); s.bind((\"0.0.0.0\", 0))
    s.sendto(b\"a\", (\"172.31.0.20\", 9000)); s.sendto(b\"b\", (\"172.31.0.20\", 9000))
    try:
        s.recv(64); s.recv(64); ok += 1
    except OSError:
        pass
    s.close()
print(ok)'"
}
# соединение клиента 1 без ответа (команда $2, протокол $1): номера всех выходов, через которые оно шло за ~8 с
silent_exits() {
    srv "conntrack -D -d $SILENT >/dev/null 2>&1; true"
    docker exec -d vpnm-client1 bash -c "$2"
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
# «интернет»: TCP 443 — для пробы наблюдателя, когда ICMP закрыт; UDP 9000 — эхо с адресом отправителя
docker exec -d vpnm-internet python3 -m http.server 443 --directory /tmp >/dev/null
docker exec -d vpnm-internet python3 -c '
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
check "три outbound'а подняты" wait_for 10 bash -c "[[ \$(docker exec vpnm-server $PKG outbound list --json | grep -oE '\"up\": ?true' | wc -l | tr -d ' ') == 3 ]]"
eq "$(M config set probe_targets $NET_IP >/dev/null 2>&1; echo $?)" 0 "probe_targets: адрес «интернета» стенда"
out=$(M --lang ru config set probe_targets $SRV_OUT 2>&1); rc=$?
check "probe_targets: адрес самого сервера отклонён с объяснением" bash -c "(( $rc == 2 )) && grep -q 'не адреса этого сервера' <<< \"\$1\"" _ "$out"
eq "$(M balancer --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["probe_targets"])')" "['$NET_IP']" "probe_targets не изменился"
eq "$(exit_of 1)" direct "outbound'ы добавлены, каскад выключен: выход по-прежнему напрямую"

# ======================================================================
section "cascade on"
out=$(M --lang ru cascade on 2>&1); rc=$?
eq "$rc" 0 "cascade on"
check "служба наблюдателя работает" srv "systemctl is-active --quiet $PKG-balancer.service && systemctl is-active --quiet $PKG-cascade.service"
check "ufw: пересылка awg0 → ob1..ob3" srv "[[ \$(ufw status | grep -cE 'on ob[123] +ALLOW FWD +Anywhere on awg0') == 3 ]]"
check "первая проверка: все живы" wait_for 15 alive_count 3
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
check "status показывает каскад" bash -c "docker exec vpnm-server $PKG --lang ru status | grep -q 'Каскад .*включён'"

section "roundrobin"
M balancer roundrobin >/dev/null
s=$(spread 1 30)
echo "       roundrobin: $s"
check "roundrobin: поровну (по 10 ± 2)" bash -c "for k in ob1 ob2 ob3; do v=\$(grep -o \"\$k=[0-9]*\" <<< '$s' | cut -d= -f2); (( v >= 8 && v <= 12 )) || exit 1; done"
eq "$(udp_pairs)" 20 "roundrobin: два UDP-пакета разом с одного порта — оба с ответом"
check "roundrobin: повторы SYN не меняют выход" one_exit tcp "curl -s -m 8 http://$SILENT/"
s=""; for _ in 1 2 3 4 5 6; do s+="$(exit_of 1) "; sleep 3; done      # реже прохода наблюдателя: круг не начинается заново
echo "       roundrobin, редкие соединения: $s"
check "roundrobin: редкие соединения тоже по кругу" bash -c "for k in ob1 ob2 ob3; do (( \$(grep -o \$k <<< '$s' | wc -l) == 2 )) || exit 1; done"

section "ping: самый быстрый, переключение, без дёрганья, смерть выбранного"
delay 1 100; delay 2 30; delay 3 60
M balancer ping >/dev/null
check "выбран самый быстрый ob2" wait_for 90 selected_is exit2
s=$(spread 1 8)
eq "$(cnt "$s" ob2)" 8 "все новые соединения через ob2"
check "outbound list: «выбран»" bash -c "docker exec vpnm-server $PKG --lang ru outbound list | grep exit2 | grep -q выбран"
delay 2 200
check "ob2 замедлился: выбор перешёл на ob3" wait_for 60 selected_is exit3
delay 1 65
sleep 40
eq "$(casc selected)" exit3 "ob1 почти так же быстр (65 против 60 мс): выбор не дёргается"
ob_down 3
check "выбранный ob3 умер: сразу самый быстрый из живых — ob1" wait_for 30 selected_is exit1
ob_up 3
check "ob3 вернулся" wait_for 40 alive_is 3 True
M balancer random >/dev/null
check "смена режима: отметка «выбран» снята сразу" selected_is None
for n in 1 2 3; do nodelay "$n"; done

section "load: доли по трафику"
M balancer load >/dev/null
sleep 12
eq "$(ob_field 1 share_pct)/$(ob_field 2 share_pct)/$(ob_field 3 share_pct)" 33/33/33 "без трафика — поровну"
srv "setsid -f bash -c 'echo \$\$ > /root/load.pid; while :; do curl -s --interface ob1 --limit-rate 3M -o /dev/null http://$NET_IP:8000/bytes/104857600; done' >/dev/null 2>&1 < /dev/null"
check "ob1 под нагрузкой ~24 Мбит/с: его доля упала ниже 10 %" wait_for 40 share_below 1 10
s=$(spread 1 30)
echo "       load: $s"
check "новые соединения почти не идут в нагруженный ob1 (≤ 4 из 30), все с ответом" \
    bash -c "(( $(cnt "$s" ob1) <= 4 && $(cnt "$s" none) == 0 && $(cnt "$s" direct) == 0 ))"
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
check "50 МБ к клиенту через каскад" bash -c "[[ \$(docker exec vpnm-client1 curl -s -m 60 -o /dev/null -w '%{size_download}' http://$NET_IP:8000/bytes/52428800) == 52428800 ]]"
check "20 МБ от клиента через каскад" bash -c "[[ \$(docker exec vpnm-client1 bash -c 'head -c 20971520 /dev/urandom | curl -s -m 60 --data-binary @- http://$NET_IP:8000/up') == 20971520 ]]"
cli 1 "nft add table ip noicmp; nft 'add chain ip noicmp in { type filter hook input priority 0; }'; nft add rule ip noicmp in icmp type destination-unreachable drop; ip route flush cache"
check "ICMP до клиента не доходит: 20 МБ от клиента всё равно проходят" bash -c "[[ \$(docker exec vpnm-client1 bash -c 'head -c 20971520 /dev/urandom | curl -s -m 60 --data-binary @- http://$NET_IP:8000/up') == 20971520 ]]"
cli 1 "nft delete table ip noicmp"
eq "$(mtus)" "1360 1360 1360" "MTU outbound'ов по умолчанию 1360"
check "пинг 1332 байт (MTU outbound'а) без фрагментации" cli 1 "ping -c 3 -W 2 -M do -s 1332 $NET_IP >/dev/null"
cli 1 "ping -c 2 -W 2 -M do -s 1392 $NET_IP >/dev/null 2>&1; true"     # число смотрим в кэше маршрута: уже зная MTU, ping его не пишет
check "крупнее — клиент узнаёт MTU пути от сервера (PMTUD)" cli 1 "ip route get $NET_IP | grep -q 'mtu 1360'"
srv "ip link set ob1 mtu 1420"
check "сбитый MTU наблюдатель возвращает" wait_for 15 mtus_default
srv "sed -i \$'/^\\\\[Interface\\\\]/a mtu=1300 # \\xe9' $ROOT/etc/outbounds/ob2.conf; systemctl restart $PKG-outbound@ob2"
check "MTU из конфига outbound'а важнее умолчания" wait_for 15 bash -c "[[ \$(docker exec vpnm-server cat /sys/class/net/ob2/mtu) == 1300 ]]"
srv "LC_ALL=C sed -i '/^mtu=1300/d' $ROOT/etc/outbounds/ob2.conf; systemctl restart $PKG-outbound@ob2"
check "без строки MTU — снова 1360" wait_for 15 bash -c "[[ \$(docker exec vpnm-server cat /sys/class/net/ob2/mtu) == 1360 ]]"
check "ob2 снова жив" wait_for 30 alive_is 2 True

# ======================================================================
section "Падение и возврат outbound'а: TCP рвётся, UDP переходит"
M balancer roundrobin >/dev/null
upload 1M                                       # ~50 с: точно идёт, когда выход умрёт
sleep 2
victim=$(tcp_ob)
if [[ -z $victim ]]; then
    bad "отправка не найдена в conntrack — выход для падения не выбран"; victim=1
fi
for _ in $(seq 1 16); do                         # UDP-поток — через тот же выход: выход случаен, 16 промахов подряд при 3 выходах — ~0,15 %
    udp_start; sleep 1
    [[ $(udp_last) == "$victim" ]] && break
done
eq "$(udp_last)" "$victim" "TCP-отправка и UDP-поток идут через ob$victim — его и роняем"
ob_down "$victim"
check "ob$victim признан мёртвым (≤ 30 с)" wait_for 30 alive_is "$victim" False
# сброс уходит в ответ на очередной пакет клиента — повтор неподтверждённых данных идёт с растущим интервалом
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
check "status: живых 0" bash -c "docker exec vpnm-server $PKG --lang ru status | grep -q 'живых 0'"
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
srv "systemctl restart ufw.service $PKG@awg0.service"      # nftables.conf сбрасывает весь набор правил, ufw и NAT VPN
check "клиент работает после восстановления" wait_for 20 client_ok 1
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
check "добавленный снова ob2 жив" wait_for 20 alive_is 2 True
s=$(spread 1 9)
check "ob2 снова получает соединения" bash -c "(( $(cnt "$s" ob2) > 0 ))"

# ======================================================================
section "Перезагрузка сервера"
# Docker при перезапуске контейнера может переставить сети местами (eth0 ↔ eth1) — на настоящем сервере имена
# интерфейсов постоянны; перезапускаем, пока «интернет» снова не на eth0, иначе прямой выход (NAT на eth0)
# после cascade off не работал бы из-за стенда, а не из-за пакета
order_ok=no
for _ in 1 2 3 4 5; do
    docker restart vpnm-server >/dev/null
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

section "Обновление пакета без разрыва"
check "до обновления все живы" wait_for 30 alive_count 3
cli 1 "rm -f /tmp/ping; (ping -i 0.2 -c 100 $NET_IP > /tmp/ping 2>&1 &)"
download 4M
sleep 2
srv "for n in 1 2 3; do ip link set ob\$n mtu 1420; done"      # как после прежней версии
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

section "apt remove и повторная установка"
srv "DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq $PKG >/dev/null 2>&1"
eq "$(leftovers)" "END " "remove: следов каскада нет"
check "remove: данные каскада сохранены" srv "test -e $ROOT/etc/cascade && test -s $ROOT/etc/outbounds/outbounds.csv"
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"
check "после установки каскад снова работает" wait_for 30 alive_count 3
check "клиент через каскад" wait_for 60 client_ok 1

# ======================================================================
section "cascade off"
out=$(M --lang en cascade off 2>&1); rc=$?
eq "$rc" 0 "cascade off"
check "сообщение на английском" has "$out" "Cascade is off"
if wait_for 10 direct_ok 1; then
    ok "клиенты снова выходят напрямую"
else
    bad "клиенты снова выходят напрямую" "выход: $(exit_of 1)"
    srv "ip rule; nft list tables; ip route; systemctl is-active $PKG@awg0.service; conntrack -L -s 10.66.66.2 2>/dev/null | head" | sed 's/^/       /'
fi
check "таблица и правила маршрутизации сняты" srv "! nft list tables | grep -q awgm-cascade && ! ip rule | grep -qE 'lookup 1[0-9][0-9] '"
check "наблюдатель остановлен, его состояние убрано" srv "! systemctl is-active --quiet $PKG-balancer.service && ! test -e /run/$PKG"
check "ufw: правила пересылки в outbound'ы сняты" srv "ufw status >/dev/null && ! ufw status | grep -qE ' ob[0-9]+ '"
check "outbound'ы остаются поднятыми" srv "systemctl is-active --quiet $PKG-outbound@ob1.service"

# ======================================================================
printf '\n\033[1mИтого каскад (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
