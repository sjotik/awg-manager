#!/bin/bash
#
# Тесты пакета wg-manager / awg-manager на стенде с systemd.
#   tests/run_tests.sh awg [образ]     по умолчанию debian:trixie
#   KEEP=1 tests/run_tests.sh awg      оставить стенд после тестов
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
REMOVED="$ROOT/clients/removed.csv"
SRV_IP=172.30.0.10      # адрес сервера для клиентов
SRV_OUT=172.31.0.10     # адрес сервера, который видит «интернет»
NET_IP=172.31.0.20
MiB=1048576
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }                 # has "$out" "строка"
hasnt(){ ! grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }

srv()  { docker exec -i vpnm-server bash -c "$1"; }
M()    { docker exec -i vpnm-server "$PKG" "$@"; }        # вызов менеджера
Min()  { local input="$1"; shift; docker exec -i vpnm-server bash -c "printf '$input' | $PKG $*"; }   # с ответами

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT
echo "Пакет: $(basename "$DEB"), сервер: $BASE"

# Подключить клиента (контейнер client1|client2) по имени
connect() {
    local c="$1" name="$2"
    docker exec vpnm-server cat "$ROOT/clients/$name.conf" | grep -v '^DNS' \
        | if [[ $PROTO == awg ]]; then docker exec -i "vpnm-$c" bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf'
          else docker exec -i "vpnm-$c" bash -c 'cat > /etc/wireguard/wg0.conf; chmod 600 /etc/wireguard/wg0.conf'; fi
    if [[ $PROTO == awg ]]; then
        docker exec "vpnm-$c" bash -c 'awg-quick down awg0 >/dev/null 2>&1; WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
    else
        docker exec "vpnm-$c" bash -c 'wg-quick down wg0 >/dev/null 2>&1; wg-quick up wg0 >/dev/null 2>&1'
    fi
}
disconnect() { docker exec "vpnm-$1" bash -c "$PROTO-quick down $IFACE >/dev/null 2>&1" || true; }
via_vpn_ip() { docker exec "vpnm-$1" curl -s -m 8 "http://$NET_IP:8000/ip"; }

conf_is_tidy() {   # одна пустая строка между секциями, нигде больше пустых строк нет
    srv "cat $CONF" | awk '
        /^[[:space:]]*$/ { if (prev_blank) bad=1; prev_blank=1; next }
        /^\[/ { if (sections && !prev_blank) bad=1; sections++ }
        !/^\[/ && prev_blank { bad=1 }
        { prev_blank=0 }
        END { if (prev_blank) bad=1; exit bad }'
}
csv_field() { srv "awk -F, -v n='$1' '\$1==n {print \$$2}' $CLIENTS"; }   # csv_field ИМЯ НОМЕР_ПОЛЯ
engine_answer() { [[ $PROTO == awg ]] && printf '2\\n'; }

# ======================================================================
section "Установка пакета"
out=$(srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN 2>&1"); rc=$?
eq "$rc" 0 "apt install пакета"
check "команда $PKG доступна из любого места" srv "command -v $PKG >/dev/null && [[ \$(readlink /usr/bin/$PKG) == $ROOT/bin/$PKG ]]"
check "до настройки пакет подсказывает setup" has "$out" "$PKG setup"
check "юниты на месте" srv "systemctl cat $PKG@$IFACE.service $PKG-collect.timer >/dev/null"
out=$(M list 2>&1); rc=$?
eq "$rc" 3 "команда до setup: код 3 «сервер не настроен»"
if [[ $PROTO == awg ]]; then
    for b in awg amneziawg-go; do
        check "бинарник $b запускается на $BASE" srv "$ROOT/bin/$b --version >/dev/null 2>&1 || $ROOT/bin/$b --help >/dev/null 2>&1 || $ROOT/bin/$b genkey >/dev/null"
    done
fi

section "setup с ответами на вопросы"
srv "ufw --force enable >/dev/null"
out=$(Min "2\n10.66.66.0/24\n51888\neth0\n$SRV_IP\n1.1.1.1\ny\n$(engine_answer)" setup 2>&1); rc=$?
eq "$rc" 0 "setup завершился без ошибок"
check "сообщения на русском" has "$out" "запущен: $SRV_IP:51888/udp"
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "служба $PKG запущена"
eq "$(srv "systemctl is-enabled $PKG@$IFACE.service")" enabled "служба в автозапуске"
eq "$(srv "systemctl is-enabled $PKG-collect.timer")" enabled "таймер сбора трафика включён"
check "слушает 51888/udp" srv "ss -Hulpn 'sport = :51888' | grep -q ."
check "ufw: открыт 51888/udp с меткой пакета" srv "ufw status | grep -qE '^51888/udp +ALLOW .*# $PKG'"
check "ufw: пересылка $IFACE -> eth0" srv "ufw status | grep -qE 'on eth0 +ALLOW FWD +Anywhere on $IFACE'"
check "nftables: свои таблицы" srv "nft list tables | grep -q '${PROTO}m-nat' && nft list tables | grep -q '${PROTO}m-filter'"
eq "$(srv 'sysctl -n net.ipv4.ip_forward')" 1 "пересылка включена службой"
check "файла в /etc/sysctl.d нет" srv "! ls /etc/sysctl.d/ | grep -qi '$PROTO'"
eq "$(srv "stat -c %a $ROOT/etc $ROOT/clients $ROOT/etc/server $ROOT/etc/config $CONF $CLIENTS | tr '\n' ' '")" "700 700 600 600 600 600 " "права: каталоги 700, файлы 600"
check "язык сохранён: lang=ru" srv "grep -qx 'lang=ru' $ROOT/etc/config"
check "версия формата записана" srv "[[ \$(cat $ROOT/etc/format_version) == 1 ]]"
check "qrencode установлен (выбран QR)" srv "command -v qrencode >/dev/null"
SRV_PUB=$(srv "grep '^public_key=' $ROOT/etc/server | cut -d= -f2")

section "Повторный setup"
out=$(M setup 2>&1); rc=$?
check "без --force: отказ с подсказкой" bash -c "(( $rc == 1 )) && grep -q 'setup --force' <<< \"\$1\"" _ "$out"
Min 'n\n' setup --force >/dev/null 2>&1
eq "$(srv "grep '^public_key=' $ROOT/etc/server | cut -d= -f2")" "$SRV_PUB" "--force, ответ «n»: ключ сервера не изменился"
Min 'нет\n' setup --force >/dev/null 2>&1
eq "$(srv "grep '^public_key=' $ROOT/etc/server | cut -d= -f2")" "$SRV_PUB" "--force, ответ «нет» в локали C: ключ не изменился"

# ======================================================================
section "Добавление клиентов"
for n in alice bob carol; do M add "$n" >/dev/null 2>&1 || bad "add $n"; done
eq "$(srv "tail -n +2 $CLIENTS | cut -d, -f1,5,7 | tr '\n' ' '")" "alice,10.66.66.2/32,created bob,10.66.66.3/32,created carol,10.66.66.4/32,created " "clients.csv: имена, адреса, источник"
eq "$(srv "grep -c '^\[Peer\]' $CONF")" 3 "в конфиге 3 пира"
TOOL=wg; [[ $PROTO == awg ]] && TOOL="$ROOT/bin/awg"
eq "$(srv "$TOOL show $IFACE peers | wc -l")" 3 "интерфейс видит 3 пира без перезапуска"
eq "$(srv "stat -c %a $ROOT/clients/alice.conf")" 600 "конфиг клиента: права 600"
if [[ $PROTO == awg ]]; then
    eq "$(srv "grep -E '^(Jc|Jmin|Jmax|S1|S2|H[1-4]) =' $ROOT/clients/alice.conf")" "$(srv "grep -E '^(Jc|Jmin|Jmax|S1|S2|H[1-4]) =' $CONF")" "обфускация клиента совпадает с сервером"
fi
check "конфиг сервера аккуратный" conf_is_tidy

section "Подключение и NAT при включённом ufw"
check "без VPN клиент не видит «интернет»" bash -c "! docker exec vpnm-client1 curl -s -m 4 http://$NET_IP:8000/ip"
connect client1 alice
check "клиент видит сервер 10.66.66.1" docker exec vpnm-client1 ping -c 2 -W 2 10.66.66.1
eq "$(via_vpn_ip client1)" "$SRV_OUT" "трафик идёт через VPN и NAT"

section "Добавление и удаление без разрыва подключений"
docker exec vpnm-client1 bash -c "ping -i 0.2 -c 40 -W 1 10.66.66.1 > /tmp/p1 2>&1" &
sleep 2; M add dave >/dev/null 2>&1; wait
eq "$(docker exec vpnm-client1 grep -oE '[0-9.]+% packet loss' /tmp/p1)" "0% packet loss" "во время add: 0 потерь"
connect client2 bob
eq "$(via_vpn_ip client2)" "$SRV_OUT" "bob подключён"
docker exec vpnm-client1 bash -c "ping -i 0.2 -c 40 -W 1 10.66.66.1 > /tmp/p2 2>&1" &
sleep 2; M remove carol -y >/dev/null 2>&1; wait
eq "$(docker exec vpnm-client1 grep -oE '[0-9.]+% packet loss' /tmp/p2)" "0% packet loss" "во время remove: у alice 0 потерь"
check "carol удалена из конфига, списка и папки" srv "! grep -q carol $CONF && ! grep -q '^carol,' $CLIENTS && [[ ! -f $ROOT/clients/carol.conf ]]"
eq "$(srv "tail -n +2 $REMOVED | cut -d, -f1,3")" "carol,10.66.66.4/32" "carol помечена в removed.csv"
check "в removed.csv нет приватных ключей" srv "! grep -qF \"\$(awk -F, '\$1==\"alice\"{print \$2}' $CLIENTS)\" $REMOVED && awk -F, 'NR>1 && NF!=5{exit 1}' $REMOVED"
check "конфиг аккуратный после удаления" conf_is_tidy
M add erin >/dev/null 2>&1
eq "$(csv_field erin 5)" "10.66.66.4/32" "erin получила освободившийся адрес carol"
M remove bob -y >/dev/null 2>&1
check "удалённый bob больше не выходит через VPN" bash -c "[[ \"\$(docker exec vpnm-client2 curl -s -m 6 http://$NET_IP:8000/ip)\" != \"$SRV_OUT\" ]]"
eq "$(via_vpn_ip client1)" "$SRV_OUT" "alice продолжает работать"
disconnect client2

section "Удаление из «неаккуратного» конфига"
srv "awk 'NF' $CONF | sed '/^\[Interface\]/a # комментарий' > /tmp/c && sed -i '1i # комментарий в начале' /tmp/c && cat /tmp/c > $CONF"
out=$(M remove dave -y 2>&1); rc=$?
eq "$rc" 0 "remove из конфига без пустых строк и с комментариями"
eq "$(srv "grep -c '^\[Peer\]' $CONF")" 2 "остались alice и erin"
check "конфиг снова аккуратный" conf_is_tidy
eq "$(via_vpn_ip client1)" "$SRV_OUT" "alice работает"

section "Проверка имён и аргументов"
before=$(srv "md5sum $CONF")
for bn in "bad name" "../etc" ".hidden" "a,b" "$(printf 'x%.0s' {1..33})"; do
    M add "$bn" >/dev/null 2>&1 && bad "имя [$bn] должно отклоняться" || ok "имя [$bn] отклонено"
done
M add alice >/dev/null 2>&1 && bad "повтор alice" || ok "повторное имя alice отклонено"
out=$(M add zed --ip 10.66.66.2 2>&1); rc=$?
check "--ip занятого адреса: отказ (код $rc)" bash -c "(( $rc == 2 )) && grep -q 'не подходит' <<< \"\$1\"" _ "$out"
M add zed --ip 10.99.0.5 >/dev/null 2>&1 && bad "--ip вне подсети" || ok "--ip вне подсети отклонён"
M add zed --dns 1.2.3 >/dev/null 2>&1 && bad "--dns кривой" || ok "--dns с неверным адресом отклонён"
eq "$(srv "md5sum $CONF")" "$before" "конфиг не изменился после отказов"
out=$(M add fixed --ip 10.66.66.50 --dns '9.9.9.9, 8.8.8.8' --keepalive 15 2>&1)
eq "$(csv_field fixed 5)" "10.66.66.50/32" "--ip: клиент получил заданный адрес"
check "--dns и --keepalive в конфиге клиента" srv "grep -qx 'DNS = 9.9.9.9, 8.8.8.8' $ROOT/clients/fixed.conf && grep -qx 'PersistentKeepalive = 15' $ROOT/clients/fixed.conf"
M remove fixed -y >/dev/null 2>&1

section "list и show"
out=$(M list 2>&1)
check "list: шапка и черта" bash -c "grep -A1 '^ИМЯ ' <<< \"\$1\" | tail -n 1 | grep -qE '^-{20,}\$'" _ "$out"
check "list: alice и erin, erin «никогда»" bash -c "grep -qE '^alice ' <<< \"\$1\" && grep -qE '^erin .* никогда ' <<< \"\$1\"" _ "$out"
check "list: колонка «источник», у своих — «создан»" bash -c "grep -qE '^ИМЯ .* ИСТОЧНИК\$' <<< \"\$1\" && grep -qE '^alice .* создан\$' <<< \"\$1\"" _ "$out"
out=$(M show alice 2>&1)
check "show: конфиг и QR" bash -c "grep -q PrivateKey <<< \"\$1\" && grep -q '█' <<< \"\$1\"" _ "$out"
out=$(M show alice --conf 2>&1)
check "show --conf: без QR" bash -c "grep -q PrivateKey <<< \"\$1\" && ! grep -q '█' <<< \"\$1\"" _ "$out"
out=$(M show ../etc/server 2>&1)
check "show с путём вместо имени: отказ, ключ сервера не показан" bash -c "! grep -q private_key <<< \"\$1\" && grep -q 'не найден' <<< \"\$1\"" _ "$out"

section "Меню"
menu() { docker exec -i vpnm-server bash -c "printf '$1' | $PKG" 2>&1; }
titles() { grep -c "^Выберите действие:" <<< "$1"; }
out=$(menu '0\n'); rc=$?
check "0 — выход, пункт «0. Выход» есть" bash -c "(( $rc == 0 )) && grep -q '^0. Выход' <<< \"\$1\"" _ "$out"
out=$(menu ''); eq "$?" 0 "конец ввода — выход"
out=$(menu '9\n0\n')
check "неверный пункт — меню снова" bash -c "grep -q 'Неверный выбор' <<< \"\$1\" && [[ \$(grep -c '^Выберите действие:' <<< \"\$1\") == 2 ]]" _ "$out"
out=$(menu '2\nmenu1\n\n4\n\n0\n')
check "добавить через меню" bash -c "grep -q 'Клиент menu1 добавлен' <<< \"\$1\"" _ "$out"
eq "$(titles "$out")" 3 "после каждого действия меню снова"
eq "$(titles "$(menu '2\n\n0\n')")" 2 "Enter вместо имени — назад без паузы"
eq "$(titles "$(menu '2\n0\n')")" 1 "0 вместо имени — выход"
out=$(menu '2\nbad name\n\n0\n')
check "ошибка не закрывает меню" bash -c "grep -q 'Недопустимое имя' <<< \"\$1\" && [[ \$(grep -c '^Выберите действие:' <<< \"\$1\") == 2 ]]" _ "$out"
n=$(srv "tail -n +2 $CLIENTS | awk -F, '\$1==\"menu1\"{print NR}'")
out=$(menu "3\n$n\nn\nb\n0\n")
check "удаление: отказ — клиент на месте, «b. Назад» в подменю" bash -c "grep -q 'Отменено' <<< \"\$1\" && grep -q '^b. Назад' <<< \"\$1\" && docker exec vpnm-server grep -q '^menu1,' $CLIENTS" _ "$out"
out=$(menu "5\n$n\n\nb\n0\n")
eq "$(grep -c '^b. Назад' <<< "$out")" 2 "показ: после Enter снова список"
eq "$(titles "$(menu "5\n$n\n0\n")")" 1 "0 на паузе после показа — выход"
out=$(menu "3\n$n\ny\nb\n0\n")
check "удаление через меню с подтверждением" bash -c "grep -q 'Клиент menu1 удалён' <<< \"\$1\" && ! docker exec vpnm-server grep -q '^menu1,' $CLIENTS" _ "$out"
eq "$(titles "$(menu "1\n0\n")")" 1 "установка из меню: 0 на вопросе — выход"
eq "$(srv "grep '^public_key=' $ROOT/etc/server | cut -d= -f2")" "$SRV_PUB" "ключ сервера не изменился"

# ======================================================================
section "Сборщик: точный подсчёт на заданных счётчиках"
F=/tmp/fake
srv "rm -rf $F; mkdir -p $F/etc $F/clients; cp $CONF $F/etc/$IFACE.conf; cp $ROOT/etc/server $F/etc/server; printf 'collect_interval=12h\n' > $F/etc/config"
coll() { srv "VPNM_ROOT=$F VPNM_DUMP_FILE=$F/dump $PKG collect --lang ru $*" 2>&1; }
dump() { { printf 'PRIVKEY_MUST_NOT_LEAK\tPUB\t51888\toff\n'; cat; } | docker exec -i vpnm-server bash -c "cat > $F/dump"; }
peer() { printf '%s\t(none)\t1.2.3.4:5\t10.66.66.9/32\t0\t%s\t%s\toff\n' "$1" "$2" "$3"; }
tot() { srv "sqlite3 -separator / $F/data/traffic.db \"SELECT rx_total, tx_total FROM traffic WHERE peer_public_key='$1' ORDER BY id DESC LIMIT 1\""; }
{ peer KA 1000 2000; peer KB 0 0; } | dump; coll --force >/dev/null
eq "$(tot KA)" "1000/2000" "снимок 1: A"
{ peer KA 1500 5000; peer KB 300 700; } | dump; coll --force >/dev/null
eq "$(tot KA)/$(tot KB)" "1500/5000/300/700" "снимок 2: приросты A и B"
{ peer KA 200 100; peer KB 300 700; } | dump; coll --force >/dev/null
eq "$(tot KA)" "1700/5100" "снимок 3: сброс счётчика — прирост = новый счётчик"
{ peer KA 1200 100; peer KC 42 43; } | dump; coll --force >/dev/null
eq "$(tot KA)/$(tot KC)" "2700/5100/42/43" "снимок 4: прирост A, новый пир C"
check "строка интерфейса с приватным ключом не попала в базу" bash -c "! docker exec vpnm-server sqlite3 $F/data/traffic.db .dump | grep -q PRIVKEY"
eq "$(srv "stat -c %a $F/data/traffic.db")" 600 "база доступна только root"
out=$(coll); rc=$?
check "без --force раньше периода: пропуск (код 0)" bash -c "(( $rc == 0 )) && grep -q 'Рано' <<< \"\$1\"" _ "$out"
eq "$(srv "sqlite3 $F/data/traffic.db 'SELECT COUNT(*) FROM traffic'")" 8 "пропуск ничего не записал (8 снимков от 4 сборов)"
srv "printf 'collect_interval=12h\nhistory_days=30\n' > $F/etc/config; sqlite3 $F/data/traffic.db \"UPDATE traffic SET timestamp=datetime('now','-40 days') WHERE id<=4; UPDATE traffic SET timestamp=datetime('now','-35 days') WHERE id IN (5,6)\""
{ peer KA 1300 100; peer KB 300 700; peer KC 42 43; } | dump; coll --force >/dev/null
eq "$(srv "sqlite3 $F/data/traffic.db \"SELECT GROUP_CONCAT(id) FROM (SELECT id FROM traffic WHERE timestamp < datetime('now','-30 days') ORDER BY id)\"")" "5,6" "history_days: старые удалены, по каждому пиру остался последний снимок до границы"
eq "$(tot KA)" "2800/5100" "после чистки итог продолжает расти"

section "Отчёт: точные значения, единицы, черты, удалённые"
R=/tmp/rep
KA=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=; KB=BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=
KC=CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC=; KD=DDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDD=; KN=NNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNNN=
srv "rm -rf $R; mkdir -p $R/clients $R/data; printf 'name,privatekey,publickey,psk,ips,created,source\nalice,x,$KA,,10.66.66.2/32,2026-09-01,created\nbob,x,$KB,,10.66.66.3/32,2026-10-15,created\nalice2,x,$KN,,10.66.66.6/32,2026-10-20,created\n' > $R/clients/clients.csv; printf 'name,publickey,ips,created,removed\ndave,$KD,10.66.66.5/32,2026-09-01,2026-10-02\n' > $R/clients/removed.csv"
srv "sqlite3 $R/data/traffic.db \"CREATE TABLE traffic (id INTEGER PRIMARY KEY AUTOINCREMENT, peer_public_key TEXT NOT NULL, timestamp DATETIME DEFAULT CURRENT_TIMESTAMP, rx_raw INTEGER NOT NULL, tx_raw INTEGER NOT NULL, rx_total INTEGER NOT NULL, tx_total INTEGER NOT NULL);
INSERT INTO traffic (peer_public_key,timestamp,rx_raw,tx_raw,rx_total,tx_total) VALUES
 ('$KA','2026-09-30 23:00:00',0,0,1000,2000), ('$KD','2026-09-30 23:30:00',0,0,777,888),
 ('$KA','2026-10-01 00:30:00',0,0,2536,1050576), ('$KC','2026-10-10 10:00:00',0,0,3145728,0),
 ('$KB','2026-10-15 10:00:00',0,0,0,500), ('$KB','2026-10-16 10:00:00',0,0,1023,500),
 ('$KD','2026-10-02 10:00:00',0,0,1777,1888), ('$KN','2026-10-21 10:00:00',0,0,0,2097152),
 ('$KA','2026-10-31 23:59:00',0,0,2536,5369759696), ('$KA','2026-11-01 00:01:00',0,0,9999999,9999999999);\""
rep() { srv "TZ=${2:-UTC} VPNM_ROOT=$R $PKG stats $1 --lang ${3:-ru} ${4:-}" 2>&1; }
line() { grep -E "^$1" <<< "$2" | tr -s ' ' | sed 's/ $//'; }
out=$(rep 2026-10)
eq "$(line 'alice ' "$out")" "alice 5.00 GiB 1.50 KiB 5.00 GiB" "alice: скачал 5368709120+1048576 Б, отдал 1536 Б"
eq "$(line 'bob ' "$out")" "bob 500 B 1023 B 1.49 KiB" "bob, новый в октябре: 500 Б / 1023 Б"
eq "$(line 'alice2 ' "$out")" "alice2 2.00 MiB 0 B 2.00 MiB" "alice2: 2 MiB"
eq "$(line 'dave' "$out")" "dave (удалён) 1000 B 1000 B 1.95 KiB" "удалённый dave: «dave (удалён)», прирост от сентября"
eq "$(line CCCC "$out")" "${KC:0:16}...${KC: -4} 0 B 3.00 MiB 3.00 MiB" "неизвестный ключ — сокращённо"
eq "$(line ИТОГО "$out")" "ИТОГО 5.00 GiB 3.00 MiB 5.01 GiB" "итог: 5371856348 + 3149287 Б"
check "черта под шапкой и над ИТОГО" bash -c "grep -A1 '^КЛИЕНТ' <<< \"\$1\" | tail -n1 | grep -qE '^-{20,}\$' && grep -B1 '^ИТОГО' <<< \"\$1\" | head -n1 | grep -qE '^-{20,}\$'" _ "$out"
eq "$(grep -E '^(alice|CCCC|alice2|bob|dave)' <<< "$out" | awk '{print $1}' | tr '\n' ' ')" "alice CCCCCCCCCCCCCCCC...CCC= alice2 dave bob " "сортировка по общему трафику"
eq "$(line 'alice ' "$(rep 2026-09)")" "alice 1.95 KiB 1000 B 2.93 KiB" "сентябрь: alice"
check "месяц без данных: «Нет данных»" has "$(rep 2026-03)" "Нет данных"
out=$(rep "2026-13"); rc=$?
check "кривой месяц: код 2" bash -c "(( $rc == 2 ))"
eq "$(line 'bob ' "$(rep 2026-10 UTC ru '--name bob')")" "bob 500 B 1023 B 1.49 KiB" "--name: только один клиент"
check "--name: других клиентов нет" hasnt "$(rep 2026-10 UTC ru '--name bob')" "^alice "
srv "sqlite3 $R/data/traffic.db \"INSERT INTO traffic (peer_public_key,timestamp,rx_raw,tx_raw,rx_total,tx_total) VALUES ('$KB','2026-12-01 00:00:00',0,0,1023,1099511628276)\""
eq "$(line 'bob ' "$(rep 2026-12)")" "bob 1.00 TiB 0 B 1.00 TiB" "1 TiB показывается в TiB"
out=$(rep 2026-10 Europe/Moscow)
eq "$(line 'alice ' "$out")" "alice 1.00 MiB 2.48 KiB 1.00 MiB" "Москва: 30.09 23:00 UTC — уже октябрь, 31.10 23:59 UTC — уже ноябрь"
srv "mkdir -p /tmp/empty/clients; : > /tmp/empty/zero.db"
check "пустая база: «База пустая»" has "$(srv "VPNM_ROOT=/tmp/empty VPNM_DB=/tmp/empty/zero.db $PKG stats --lang ru" 2>&1)" "База пустая"
out=$(rep 2026-10 UTC en)
check "отчёт на английском" bash -c "grep -q 'traffic report for 2026-10' <<< \"\$1\" && grep -qE '^TOTAL ' <<< \"\$1\" && grep -q 'dave (removed)' <<< \"\$1\" && ! LC_ALL=C.UTF-8 grep -q '[А-Яа-я]' <<< \"\$1\"" _ "$out"

section "JSON"
jget() { python3 -c "import sys, json; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$1"; }
out=$(M list --json); rc=$?
eq "$rc" 0 "list --json"
eq "$(jget 'd["schema"], len(d["clients"]), d["server"]["port"]' <<< "$out")" "(1, 2, 51888)" "list --json: схема, клиенты, порт"
check "list --json без ключей" bash -c "! grep -qiE 'private|PrivateKey|privatekey' <<< \"\$1\"" _ "$out"
if [[ $PROTO == wg ]]; then      # маршрут клиента — только у awg-manager
    eq "$(jget 'any("route" in c for c in d["clients"])' <<< "$out")" False "wg: в list --json нет маршрута"
    eq "$(M route >/dev/null 2>&1; echo $?)" 2 "wg: команды route нет (код 2)"
    eq "$(M add rr --route direct >/dev/null 2>&1; echo $?)" 2 "wg: add --route не принимается (код 2)"
else
    eq "$(jget 'sorted({c["route"]["mode"] for c in d["clients"]})' <<< "$out")" "['cascade']" "awg: маршрут в list --json, по умолчанию cascade"
fi
out=$(M show alice --json)
eq "$(jget 'd["client"]["name"], d["private_key"][:0] == "" and len(d["private_key"]) == 44' <<< "$out")" "('alice', True)" "show --json: явное поле private_key"
out=$(rep 2026-10 UTC ru --json)
eq "$(jget 'd["total"]["downloaded_bytes"], [c["name"] for c in d["clients"]][:2], d["clients"][3]["removed"]' <<< "$out")" "(5371856348, ['alice', None], True)" "stats --json: байты, имена, пометка удалённых"
out=$(M show nobody --json 2>&1 >/dev/null); rc=$?
eq "$rc/$(jget 'd["error"]' <<< "$out")" "1/client_not_found" "ошибка в JSON: stderr, код ошибки"
out=$(M --json 2>&1); rc=$?
eq "$rc" 2 "меню с --json: код 2"
out=$(M add jj --json)
eq "$(jget 'd["ok"], d["client"]["ips"]' <<< "$out")" "(True, ['10.66.66.3/32'])" "add --json"
M remove jj -y >/dev/null 2>&1

# ======================================================================
section "Реальный трафик через VPN: 50 MiB вниз, 20 MiB вверх"
DB=$ROOT/data/traffic.db
KAR=$(csv_field alice 3)
rt() { srv "sqlite3 -separator ' ' $DB \"SELECT rx_raw, tx_raw, rx_total, tx_total FROM traffic WHERE peer_public_key='$KAR' ORDER BY id DESC LIMIT 1\""; }
M collect --force >/dev/null 2>&1
read -r rx1 tx1 rt1 tt1 <<< "$(rt)"
eq "$(docker exec vpnm-client1 curl -s -o /dev/null -w '%{size_download}' http://$NET_IP:8000/bytes/$((50*MiB)))" "$((50*MiB))" "скачано ровно 50 MiB"
eq "$(docker exec vpnm-client1 bash -c "head -c $((20*MiB)) /dev/urandom | curl -s -X POST --data-binary @- -H 'Content-Type: application/octet-stream' http://$NET_IP:8000/up")" "$((20*MiB))" "отправлено ровно 20 MiB"
M collect --force >/dev/null 2>&1
read -r rx2 tx2 rt2 tt2 <<< "$(rt)"
dt=$((tt2-tt1)); dr=$((rt2-rt1))
eq "$dt/$dr" "$((tx2-tx1))/$((rx2-rx1))" "прирост итога = прирост счётчика"
check "к клиенту $dt Б: от 50 до 55 MiB" bash -c "(( $dt >= 50*$MiB && $dt <= 55*$MiB ))"
check "от клиента $dr Б: от 20 до 24 MiB" bash -c "(( $dr >= 20*$MiB && $dr <= 24*$MiB ))"
fmt() { python3 -c "
b=int('$1')
for u,s in (('TiB',1<<40),('GiB',1<<30),('MiB',1<<20),('KiB',1<<10)):
    if b>=s: print(f'{b/s:.2f} {u}'); break
else: print(f'{b} B')"; }
out=$(M stats 2>&1)
eq "$(line 'alice ' "$out")" "alice $(fmt "$tt2") $(fmt "$rt2") $(fmt $((tt2+rt2)))" "отчёт совпадает с базой"
printf '%s\n' "$out" | sed 's/^/       /'

section "Перезапуск службы: счётчики сбрасываются, итог растёт дальше"
M restart >/dev/null 2>&1; sleep 2
for _ in $(seq 1 15); do [[ "$(via_vpn_ip client1)" == "$SRV_OUT" ]] && break; sleep 2; done
eq "$(docker exec vpnm-client1 curl -s -o /dev/null -w '%{size_download}' http://$NET_IP:8000/bytes/$((10*MiB)))" "$((10*MiB))" "после перезапуска скачано 10 MiB"
M collect --force >/dev/null 2>&1
read -r _ tx3 _ tt3 <<< "$(rt)"
eq "$((tt3-tt2))" "$tx3" "прирост после сброса = новый счётчик"
d=$((tt3 - tt2))
if (( d >= 10*MiB && d <= 11*MiB )); then ok "итог вырос на 10-11 MiB"
else bad "итог вырос на 10-11 MiB" "прирост $d Б ($(( d / 1024 )) KiB): счётчик $tx3 Б"; fi

# ======================================================================
section "setup --force без вопросов, английский"
out=$(M setup --force -y --lang en --subnet 10.77.0.0/24 --port 51999 --iface eth0 --endpoint $SRV_IP --dns 9.9.9.9 --qr no 2>&1); rc=$?
eq "$rc" 0 "переустановка ключами"
check "сообщения на английском" bash -c "grep -q 'is running: $SRV_IP:51999/udp' <<< \"\$1\" && ! LC_ALL=C.UTF-8 grep -q '[А-Яа-я]' <<< \"\$1\"" _ "$out"
check "ключ сервера сменился" bash -c "[[ \"\$(docker exec vpnm-server grep '^public_key=' $ROOT/etc/server)\" != \"public_key=$SRV_PUB\" ]]"
check "резервная копия в $ROOT/backup" srv "ls $ROOT/backup/setup-force-*.tar.gz >/dev/null"
eq "$(srv "ufw status | grep -c 51888")" 0 "правила старого порта сняты"
check "правила нового порта" srv "ufw status | grep -qE '^51999/udp +ALLOW'"
eq "$(srv "tail -n +2 $CLIENTS | wc -l")" 0 "клиентов нет"
out=$(M add zed 2>&1)
check "add на английском, без QR" bash -c "grep -q 'Client zed added: 10.77.0.2' <<< \"\$1\" && ! grep -q '█' <<< \"\$1\"" _ "$out"
connect client1 zed
eq "$(via_vpn_ip client1)" "$SRV_OUT" "клиент новой установки работает"
out=$(M list 2>&1)
check "list: английская шапка" has "$out" "^NAME  "
out=$(M nosuch 2>&1); rc=$?
check "неизвестная команда: код 2" bash -c "(( $rc == 2 ))"

# ======================================================================
section "Пакет: remove, повторная установка с данными, purge"
srv "DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq $PKG >/dev/null 2>&1"
check "после remove: служба остановлена" bash -c "! docker exec vpnm-server systemctl is-active --quiet $PKG@$IFACE.service"
check "после remove: правила ufw сняты" bash -c "! docker exec vpnm-server ufw status | grep -q 51999"
check "после remove: таблицы nftables сняты" bash -c "! docker exec vpnm-server nft list tables | grep -q '${PROTO}m-'"
check "после remove: данные остались" srv "[[ -s $CONF && -s $CLIENTS && -s $ROOT/etc/server ]]"
check "после remove: команды нет" bash -c "! docker exec vpnm-server command -v $PKG"
out=$(srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN 2>&1"); rc=$?
eq "$rc" 0 "повторная установка"
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "данные найдены: служба поднята автоматически"
check "правила ufw вернулись" srv "ufw status | grep -qE '^51999/udp +ALLOW'"
for _ in $(seq 1 15); do [[ "$(via_vpn_ip client1)" == "$SRV_OUT" ]] && break; sleep 2; done
eq "$(via_vpn_ip client1)" "$SRV_OUT" "клиент zed снова работает без перенастройки"
srv "DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq $PKG >/dev/null 2>&1"
check "после purge: /opt/$PKG удалён" bash -c "! docker exec vpnm-server test -e $ROOT"
check "после purge: резервная копия в /root" srv "ls /root/$PKG-backup-*.tar.gz >/dev/null && tar -tzf \$(ls /root/$PKG-backup-*.tar.gz | tail -n1) | grep -q '$PKG/etc/server'"

# ======================================================================
printf '\n\033[1mИтого (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
