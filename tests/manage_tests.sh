#!/bin/bash
#
# Maintenance commands: config, rename, reissue, status, backup, restore.
#   tests/manage_tests.sh awg [image]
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
jget() { python3 -c "import sys, json; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$1"; }

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT
srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1; ufw --force enable >/dev/null"
M setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/dev/null 2>&1 || { echo "setup не прошёл"; exit 1; }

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
MiB=1048576
docker exec vpnt-client1 bash -c "echo '$SRV_IP vpn.example.test' >> /etc/hosts"   # for the config set endpoint test

# ======================================================================
section "config"
out=$(M config list 2>&1)
check "config list: таблица с ключами и описаниями" bash -c "grep -qE '^collect_interval +12h ' <<< \"\$1\" && grep -q 'период снимка' <<< \"\$1\"" _ "$out"
eq "$(M config get keepalive)" 25 "config get keepalive"
eq "$(M config list --json | jget 'd["config"]["endpoint"], d["config"]["qr"]')" "('$SRV_IP', 'no')" "config list --json"
M config set keepalive 15 >/dev/null 2>&1
M config set default_dns '9.9.9.9 8.8.8.8' >/dev/null 2>&1
M config set qr yes >/dev/null 2>&1
M config set endpoint vpn.example.test >/dev/null 2>&1
M add c1 >/dev/null 2>&1
check "новые настройки попали в конфиг нового клиента" srv "grep -qx 'PersistentKeepalive = 15' $ROOT/clients/c1.conf && grep -qx 'DNS = 9.9.9.9, 8.8.8.8' $ROOT/clients/c1.conf && grep -qx 'Endpoint = vpn.example.test:51888' $ROOT/clients/c1.conf"
for kv in "keepalive x" "qr maybe" "lang de" "default_dns 1.2.3" "collect_interval 1m" "collect_interval abc" "history_days -1" "endpoint bad_host!"; do
    read -r k v <<< "$kv"; set -- "$k" "$v"
    M config set "$1" "$2" >/dev/null 2>&1; rc=$?
    eq "$rc" 2 "config set $kv: отказ, код 2"
done
M config set nosuch 1 >/dev/null 2>&1; eq "$?" 2 "неизвестный ключ: код 2"
M config set collect_interval 1h >/dev/null 2>&1
eq "$(M config get collect_interval)" 1h "collect_interval = 1h"
M config set lang en >/dev/null 2>&1
check "смена языка: сообщения на английском" bash -c "docker exec vpnt-server $PKG add c2 2>&1 | grep -q 'Client c2 added'"
M config set lang ru >/dev/null 2>&1
M config set endpoint $SRV_IP >/dev/null 2>&1

section "общие ключи и непредвиденные ошибки"
eq "$(M --json config get keepalive | jget 'd["keepalive"]')" 15 "--json перед командой действует"
out=$(M add -h 2>&1); rc=$?
check "add -h: справка, код 0" bash -c "(( $rc == 0 )) && grep -q 'Использование' <<< \"\$1\"" _ "$out"
M add kx --keepalive 70000 >/dev/null 2>&1; eq "$?" 2 "--keepalive вне 0..65535: код 2"
out=$(M --json backup /root 2>&1 >/dev/null); rc=$?
check "сбой записи файла: код 1, JSON-ошибка в stderr, без трассировки" bash -c "(( $rc == 1 )) && grep -q '\"error\": \"os_error\"' <<< \"\$1\" && ! grep -q Traceback <<< \"\$1\"" _ "$out"

section "rename"
M rename c1 phone >/dev/null 2>&1
check "rename: список, комментарий в конфиге и файл клиента" srv "grep -q '^phone,' $CLIENTS && ! grep -q '^c1,' $CLIENTS && grep -qx '# phone' $CONF && [[ -f $ROOT/clients/phone.conf && ! -f $ROOT/clients/c1.conf ]]"
out=$(M rename phone c2 2>&1); rc=$?
check "rename в занятое имя: отказ" bash -c "(( $rc == 1 )) && grep -q 'занято' <<< \"\$1\"" _ "$out"
M rename phone 'bad name' >/dev/null 2>&1; eq "$?" 2 "rename в недопустимое имя: код 2"
M rename nobody x >/dev/null 2>&1; eq "$?" 1 "rename несуществующего: код 1"

section "reissue: новые ключи, тот же адрес, история трафика остаётся за клиентом"
connect phone
eq "$(via_vpn_ip)" "$SRV_OUT" "phone подключён"
docker exec vpnt-client1 curl -s -o /dev/null "http://$NET_IP:8000/bytes/$((3*MiB))"
M collect --force >/dev/null 2>&1
old_key=$(srv "awk -F, '\$1==\"phone\"{print \$3}' $CLIENTS"); old_ip=$(srv "awk -F, '\$1==\"phone\"{print \$5}' $CLIENTS")
out=$(M reissue phone -y 2>&1); rc=$?
eq "$rc" 0 "reissue"
new_key=$(srv "awk -F, '\$1==\"phone\"{print \$3}' $CLIENTS")
check "ключ сменился, адрес тот же" bash -c "[[ '$new_key' != '$old_key' && \$(docker exec vpnt-server awk -F, '\$1==\"phone\"{print \$5}' $CLIENTS) == '$old_ip' ]]"
check "в конфиге сервера новый ключ, старого нет" srv "grep -qF 'PublicKey = $new_key' $CONF && ! grep -qF '$old_key' $CONF"
check "старый ключ записан в историю" srv "grep -qF '$old_key' $ROOT/clients/key_history.csv"
check "старый конфиг клиента больше не работает" bash -c "[[ \"\$(docker exec vpnt-client1 curl -s -m 6 http://$NET_IP:8000/ip)\" != '$SRV_OUT' ]]"
connect phone
eq "$(via_vpn_ip)" "$SRV_OUT" "новый конфиг работает"
docker exec vpnt-client1 curl -s -o /dev/null "http://$NET_IP:8000/bytes/$((2*MiB))"
M collect --force >/dev/null 2>&1
out=$(M stats --json)
eq "$(jget '[c["name"] for c in d["clients"] if c["name"] == "phone"].__len__()' <<< "$out")" 1 "в отчёте phone одной строкой (старый и новый ключ вместе)"
check "в отчёте phone больше 5 MiB скачано" bash -c "[[ \$(python3 -c \"import sys,json; d=json.load(sys.stdin); print([c['downloaded_bytes'] for c in d['clients'] if c['name']=='phone'][0] >= 5*$MiB)\" <<< \"\$1\") == True ]]" _ "$out"

M add dnsy --dns 8.8.4.4 --keepalive 7 >/dev/null 2>&1; M reissue dnsy -y >/dev/null 2>&1
check "reissue сохраняет DNS и keepalive, заданные при add" srv "grep -qx 'DNS = 8.8.4.4' $ROOT/clients/dnsy.conf && grep -qx 'PersistentKeepalive = 7' $ROOT/clients/dnsy.conf"
M remove dnsy -y >/dev/null 2>&1

section "журнал: изменяющие команды — только действие"
log=$(srv "journalctl -t $PKG -o cat --no-pager")
check "журнал: add, reissue, remove записаны" bash -c "grep -q 'action=add result=ok source=cli' <<< \"\$1\" && grep -q 'action=reissue result=ok' <<< \"\$1\" && grep -q 'action=remove result=ok' <<< \"\$1\"" _ "$log"
check "журнал: отказ записан с кодом ошибки" bash -c "grep -q 'action=rename result=' <<< \"\$1\" && grep 'action=rename' <<< \"\$1\" | grep -qv 'result=ok'" _ "$log"
check "журнал: без имён клиентов, адресов и значений" bash -c "! grep -qE 'dnsy|phone|8\.8\.4\.4|PublicKey|PrivateKey' <<< \"\$1\"" _ "$log"
eq "$(srv "journalctl -t $PKG -o cat --no-pager | grep -c 'action=list\|action=show\|action=stats'")" 0 "журнал: чтение не пишется"

section "status"
out=$(M status 2>&1)
check "status: служба, сервер, клиенты, ufw, сбор" bash -c "grep -q '^Служба .*active' <<< \"\$1\" && grep -q '51888/udp' <<< \"\$1\" && grep -q 'правило порта ✓' <<< \"\$1\" && grep -q 'каждые 1h' <<< \"\$1\"" _ "$out"
out=$(M status --json)
eq "$(jget 'd["status"]["service"], d["status"]["ip_forward"], d["status"]["ufw"]["forward_rule"], d["status"]["clients"]' <<< "$out")" "('active', True, True, 2)" "status --json"
srv "echo 'net.ipv4.ip_forward = 0' > /etc/sysctl.d/90-test.conf"
check "status предупреждает о файле, выключающем пересылку" bash -c "docker exec vpnt-server $PKG status | grep -q '90-test.conf'"
srv "rm /etc/sysctl.d/90-test.conf"
srv "ufw --force delete allow 51888/udp >/dev/null"
check "status: пропавшее правило ufw отмечено ✗" bash -c "docker exec vpnt-server $PKG status | grep -q 'правило порта ✗'"
srv "ufw allow 51888/udp comment $PKG >/dev/null"

section "backup и restore"
out=$(M backup 2>&1); rc=$?
B=$(grep -oE '/opt/[^ ]+\.tar\.gz' <<< "$out")
check "backup создан, права 600" bash -c "(( $rc == 0 )) && [[ \$(docker exec vpnt-server stat -c %a '$B') == 600 ]]"
check "в копии etc, clients, data" bash -c "docker exec vpnt-server tar -tzf '$B' | grep -q '^etc/server' && docker exec vpnt-server tar -tzf '$B' | grep -q '^clients/clients.csv' && docker exec vpnt-server tar -tzf '$B' | grep -q '^data/traffic.db'"
srv "cp '$B' /root/keep.tar.gz"
M add tmp1 >/dev/null 2>&1; M remove c2 -y >/dev/null 2>&1
M setup --force -y --lang ru --subnet 10.99.0.0/24 --port 51999 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/dev/null 2>&1
out=$(M restore /root/keep.tar.gz 2>&1); rc=$?
eq "$rc" 0 "restore"
check "восстановлены клиенты на момент копии" srv "grep -q '^phone,' $CLIENTS && grep -q '^c2,' $CLIENTS && ! grep -q '^tmp1,' $CLIENTS"
check "порт и правила ufw вернулись к 51888" srv "grep -qx 'port=51888' $ROOT/etc/server && ufw status | grep -qE '^51888/udp +ALLOW' && ! ufw status | grep -q 51999"
for _ in $(seq 1 15); do [[ "$(via_vpn_ip)" == "$SRV_OUT" ]] && break; sleep 2; done
eq "$(via_vpn_ip)" "$SRV_OUT" "phone снова работает после восстановления"
check "перед восстановлением сохранена копия текущего состояния" srv "ls $ROOT/backup/restore-*.tar.gz >/dev/null"
srv "head -c 1000 /dev/urandom > /root/junk.tar.gz; mkdir -p /tmp/evil/etc && echo x > /tmp/evil/etc/x && tar -czf /root/evil.tar.gz -C /tmp/evil etc ../../etc/passwd 2>/dev/null; true"
M restore /root/junk.tar.gz >/dev/null 2>&1; eq "$?" 1 "мусорный архив: отказ"
M restore /root/evil.tar.gz >/dev/null 2>&1; eq "$?" 1 "архив без нужных файлов: отказ"
M restore /root/nope.tar.gz >/dev/null 2>&1; eq "$?" 2 "нет файла: код 2"
srv "python3 - <<'PY'
import io, tarfile
with tarfile.open('/root/trav.tar.gz', 'w:gz') as tf:
    ti = tarfile.TarInfo('../../tmp/pwned'); ti.size = 1; tf.addfile(ti, io.BytesIO(b'x'))
with tarfile.open('/root/dev.tar.gz', 'w:gz') as tf:
    ti = tarfile.TarInfo('etc/null'); ti.type = tarfile.CHRTYPE; ti.devmajor, ti.devminor = 1, 3; tf.addfile(ti)
PY
mkdir -p /tmp/nokey/etc && printf 'port=1\n' > /tmp/nokey/etc/server && printf '[Interface]\n' > /tmp/nokey/etc/$IFACE.conf && tar -czf /root/nokey.tar.gz -C /tmp/nokey etc"
M restore /root/trav.tar.gz >/dev/null 2>&1; rc=$?
check "архив с ../ в пути: отказ, ничего не распаковано" bash -c "(( $rc == 1 )) && ! docker exec vpnt-server test -e /tmp/pwned"
M restore /root/dev.tar.gz >/dev/null 2>&1; eq "$?" 1 "архив с файлом устройства: отказ"
M restore /root/nokey.tar.gz >/dev/null 2>&1; rc=$?
check "архив с неполным server: отказ до изменений, клиенты на месте" bash -c "(( $rc == 1 )) && docker exec vpnt-server grep -q '^phone,' $CLIENTS"
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "после отказов служба работает"

# ======================================================================
if [[ $PROTO == awg ]]; then
section "своя сборка amneziawg-go в engine/: служба берёт её, обновление пакета не затирает"
# instead of a long build on the server, copy the packaged binary: checks the choice and that it is kept
engine_pid() { srv "pgrep -f '^$ROOT/$1/amneziawg-go $IFACE'" >/dev/null; }
check "по умолчанию работает amneziawg-go из пакета" engine_pid bin
eq "$(M status --json | jget 'd["status"]["engine"]')" userspace "status: userspace"
srv "mkdir -p $ROOT/engine && cp $ROOT/bin/amneziawg-go $ROOT/engine/ && echo 'amneziawg-go master (test), built 2026-01-01' > $ROOT/engine/VERSION && systemctl restart $PKG@$IFACE.service"
check "после перезапуска работает сборка из engine/" engine_pid engine
out=$(M status 2>&1)
check "status: движок build, версия своей сборки" bash -c "grep -qE '^Движок +userspace \(своя сборка amneziawg-go\); amneziawg-go master \(test\)' <<< \"\$1\" && ! grep -qF \"\$2\" <<< \"\$1\"" _ "$out" "$(srv "sed -n 's/^amneziawg-go //p' $ROOT/VERSIONS")"
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --reinstall $DEB_IN >/dev/null 2>&1"
check "после переустановки пакета сборка на месте" srv "test -x $ROOT/engine/amneziawg-go && grep -q test $ROOT/engine/VERSION"
srv "systemctl restart $PKG@$IFACE.service"
check "и служба по-прежнему берёт её" engine_pid engine
M backup /root/eng.tar.gz >/dev/null 2>&1
check "в резервную копию сборка не попадает" bash -c "! docker exec vpnt-server tar -tzf /root/eng.tar.gz | grep -q engine"
srv "rm -rf $ROOT/engine && systemctl restart $PKG@$IFACE.service"
check "без engine/ служба вернулась к amneziawg-go из пакета" engine_pid bin
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "служба работает"
fi

# ======================================================================
printf '\n\033[1mИтого обслуживание (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
