#!/bin/bash
#
# Web panel access: allow list, trial mode and port change, confirm and rollback.
# Own throwaway bed (container and network vpnm-webt); other test beds stay untouched.
#   tests/web_tests.sh [awg|wg] [image]     default image vpnm-server:debian-trixie (built by tests/env.sh)
#   KEEP=1 tests/web_tests.sh               keep the bed afterwards
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

PROTO="${1:-awg}"
IMAGE="${2:-vpnm-server:debian-trixie}"
PKG="$PROTO-manager"
PANEL=awg-manager-panel                 # the panel is a separate package; "$PKG web …" forwards to it
ROOT="/opt/$PANEL"
NET=vpnm-webt
SRV=vpnm-webt
SRV_IP=172.29.0.10
CLI_IP=172.29.0.20
ENDPOINT=198.51.100.99
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }

srv()  { docker exec -i "$SRV" bash -c "$1"; }
M()    { docker exec -i "$SRV" "$PKG" "$@"; }
conf() { srv "grep -E '^$1=' $ROOT/panel/web.conf | cut -d= -f2-"; }
listening() { [[ -n "$(srv "ss -Hltn 'sport = :$1'")" ]]; }
wait_listen() { for _ in $(seq 1 "${2:-20}"); do listening "$1" && return 0; sleep 1; done; return 1; }

down() { docker rm -f "$SRV" "$SRV-cli" >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1; true; }
down
[[ -n "${KEEP:-}" ]] || trap down EXIT
docker network create --subnet 172.29.0.0/24 "$NET" >/dev/null || exit 1
docker run -d --name "$SRV" --hostname webt --network "$NET" --ip "$SRV_IP" --privileged --cgroupns=host \
    -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock -v "$PWD/..:/repo:ro" "$IMAGE" >/dev/null || exit 1
for _ in $(seq 1 60); do grep -qE "running|degraded" <<< "$(srv "systemctl is-system-running" 2>/dev/null)" && break; sleep 1; done
# panel client: another address on the same network, requests via tests/web_client.py
docker run -d --name "$SRV-cli" --network "$NET" --ip "$CLI_IP" -v "$PWD:/t:ro" python:3.12-slim sleep infinity >/dev/null || exit 1
echo "Пакет: $(basename "$DEB"), образ: $IMAGE"

PV=$(cd .. && python3 -c 'import sys; sys.path.insert(0,"src"); import vpnmanager; print(vpnmanager.__version__)')
srv "apt-get update -qq >/dev/null 2>&1; apt-get install -y -q $DEB_IN /repo/dist/${PANEL}_${PV}_all.deb >/tmp/i.log 2>&1" || { srv "tail -5 /tmp/i.log"; exit 1; }
M setup -y --lang ru --subnet 10.77.0.0/24 --port 51999 --iface eth0 --endpoint "$ENDPOINT" --dns 1.1.1.1 --qr no >/dev/null 2>&1
M web public --port 12345 --host "$SRV_IP" -y >/dev/null 2>&1
check "панель включена из интернета на 12345" wait_listen 12345

# panel requests from the client address: CALL [path [json]] → "code json"
creds() { M web login --json </dev/null; }
J=$(creds)
WUSER=$(python3 -c "import json,sys; print(json.load(sys.stdin)['user'])" <<< "$J")
WPASS=$(python3 -c "import json,sys; print(json.load(sys.stdin)['password'])" <<< "$J")
api() {   # api PORT PATH [JSON]: log in and send one request, print "code body"
    docker exec "$SRV-cli" python3 /t/web_client.py "https://$SRV_IP:$1/$(conf path)/" "$WUSER" "$WPASS" "$2" "${3:-}"
}
reach() { docker exec "$SRV-cli" python3 /t/web_client.py "https://$SRV_IP:$1/$(conf path)/" - - session; }

section "список IP: команда"
out=$(M web allow); has "$out" "любых" && ok "пустой список — с любых адресов" || bad "пустой список" "$out"
M web allow add 192.0.2.10 198.51.100.0/24 >/dev/null
eq "$(conf allow)" "192.0.2.10/32,198.51.100.0/24" "allow add: адреса нормализованы и записаны"
M web allow add 192.0.2.10 >/dev/null
eq "$(conf allow)" "192.0.2.10/32,198.51.100.0/24" "allow add: повтор не дублирует"
M web allow add bogus >/dev/null 2>&1; eq "$?" "2" "allow add bogus: отказ с кодом 2"
M web allow remove 192.0.2.10 >/dev/null
eq "$(conf allow)" "198.51.100.0/24" "allow remove"
eq "$(M web allow --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["allow"])')" "['198.51.100.0/24']" "allow --json"
M web allow clear >/dev/null; eq "$(conf allow)" "" "allow clear"

section "список IP: панель"
pid=$(srv "systemctl show -p MainPID --value $PANEL-web")
eq "$(reach 12345 | cut -d' ' -f1)" "200" "без списка: открывается"
M web allow set 192.0.2.10 >/dev/null
eq "$(reach 12345 | cut -d' ' -f1)" "000" "адреса нет в списке: соединение сброшено до TLS"
M web allow set 172.29.0.0/24 >/dev/null
eq "$(reach 12345 | cut -d' ' -f1)" "200" "подсеть клиента в списке: открывается"
M web allow set 192.0.2.10 >/dev/null
code=$(srv "curl -sk -m5 -o /dev/null -w '%{http_code}' https://127.0.0.1:12345/$(conf path)/api/session -H 'Host: $SRV_IP:12345'")
eq "$code" "200" "127.0.0.1 разрешён всегда (SSH-туннель)"
eq "$(srv "systemctl show -p MainPID --value $PANEL-web")" "$pid" "список применяется без перезапуска панели"
M web allow clear >/dev/null

out=$(api 12345 access/allow '{"allow":["192.0.2.10"]}')
has "$out" "allow_locks_you_out" && ok "панель: список без своего адреса не сохраняется" || bad "самоблокировка" "$out"
out=$(api 12345 access/allow '{"allow":["nope"]}'); has "$out" "^400" && ok "панель: неверный адрес — 400" || bad "неверный адрес" "$out"
out=$(api 12345 access/allow "{\"allow\":[\"192.0.2.10\",\"$CLI_IP\"]}")
has "$out" "^200" && eq "$(conf allow)" "192.0.2.10/32,$CLI_IP/32" "панель: список со своим адресом сохранён" || bad "сохранение списка" "$out"
out=$(api 12345 access); has "$out" "\"client_ip\": \"$CLI_IP\"" && ok "панель: access показывает адрес клиента" || bad "access" "$out"
M web allow clear >/dev/null

section "пробная смена: подтверждение"
out=$(api 12345 access/mode '{"mode":"public","port":22}'); has "$out" "^400" && ok "порт ниже 1024 — отказ" || bad "порт 22" "$out"
out=$(api 12345 access/mode '{"mode":"public","port":23456}')
has "$out" "^200" && has "$out" "trial_until" && ok "панель: пробная смена принята" || bad "пробная смена" "$out"
check "панель перезапустилась на новом порту" wait_listen 23456 10
check "старый порт закрыт" bash -c "! docker exec $SRV ss -Hltn 'sport = :12345' | grep -q ."
check "таймер отката запущен" srv "systemctl list-timers --all --no-pager | grep -q $PANEL-web-rollback"
out=$(api 23456 access); has "$out" '"trial_until": [0-9]' && ok "новый адрес: проба видна панели" || bad "проба на новом адресе" "$out"
out=$(srv "curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:23456/$(conf path)/api/session"); eq "$out" "200" "public: имя 127.0.0.1 разрешено всегда (SSH-туннель)"
out=$(srv "curl -sk -o /dev/null -w '%{http_code}' --resolve evil.example.com:23456:127.0.0.1 https://evil.example.com:23456/$(conf path)/api/session"); eq "$out" "421" "public: чужое имя — отказ (421)"
out=$(srv "curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:23456/$(conf path)/api/session -H 'Host: 127.0.0.1:8080'"); eq "$out" "200" "туннель на другой локальный порт: 127.0.0.1 — любой порт"
out=$(srv "curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:23456/$(conf path)/api/session -H 'Host: localhost:8080'"); eq "$out" "200" "туннель на другой локальный порт: localhost — любой порт"
out=$(srv "curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:23456/$(conf path)/api/session -H 'Host: $SRV_IP:8080'"); eq "$out" "421" "внешнее имя с чужим портом — отказ (421)"
out=$(api 23456 access/confirm '{}'); has "$out" '"confirmed": true' && ok "подтверждение с нового адреса" || bad "подтверждение" "$out"
check "после подтверждения: таймера нет" bash -c "! docker exec $SRV systemctl list-timers --all --no-pager | grep -q $PANEL-web-rollback"
check "после подтверждения: прежних настроек нет" bash -c "! docker exec $SRV test -e $ROOT/panel/web.conf.prev"
eq "$(conf trial_until)" "" "после подтверждения: проба снята"
eq "$(conf port)" "23456" "новый порт остался"

section "файлы по ссылке (браузер открывает без заголовков)"
SVC_ID=$([[ "$PKG" == awg-manager ]] && echo awg || echo wg)
M add webqr >/dev/null 2>&1 || M add webqr -y >/dev/null 2>&1
out=$(api 23456 "clients/webqr/qr.svg?svc=$SVC_ID"); has "$out" "^200" && has "$out" "<svg" && ok "QR по ссылке с ?svc= отдаётся" || bad "qr.svg по ссылке" "${out:0:200}"
out=$(api 23456 "clients/webqr/conf?svc=$SVC_ID"); has "$out" "^200" && has "$out" "\[Interface\]" && ok "конфиг по ссылке с ?svc= отдаётся" || bad "conf по ссылке" "${out:0:120}"

section "пробная смена: откат по таймеру"
M web public --port 23457 --trial 30 >/dev/null
check "проба: панель на 23457" wait_listen 23457 10
srv "systemctl daemon-reload"            # the timer must not shift on daemon-reload
sleep 33
check "не подтвердили: панель вернулась на 23456" wait_listen 23456 10
eq "$(conf port)" "23456" "не подтвердили: прежний порт в настройках"
check "откат: прежних настроек не осталось" bash -c "! docker exec $SRV test -e $ROOT/panel/web.conf.prev"
M web public --port 23457 --trial 60 >/dev/null; M web rollback >/dev/null
eq "$(conf port)" "23457" "web rollback до срока ничего не делает"
M web confirm >/dev/null

section "пробная смена: запасной откат панелью (таймер потерян)"
M web public --port 23458 --trial 30 >/dev/null
check "проба: панель на 23458" wait_listen 23458 10
srv "systemctl stop $PANEL-web-rollback.timer"       # as after a reboot during a trial
sleep 40
check "панель сама откатила на 23457" wait_listen 23457 15
eq "$(conf port)" "23457" "запасной откат: прежний порт"

section "пробная смена: ограничения"
M web public --port 23459 --trial 5 >/dev/null 2>&1; eq "$?" "2" "--trial меньше 30 с — отказ"
M web confirm >/dev/null; out=$(M web confirm); has "$out" "Нечего" && ok "confirm без пробы" || bad "confirm без пробы" "$out"
M web allow set "$CLI_IP" >/dev/null
M web public --port 23460 --trial 30 >/dev/null; wait_listen 23460 10; M web confirm >/dev/null
eq "$(conf allow)" "$CLI_IP/32" "смена режима сохраняет список IP"
eq "$(conf hosts | tr ',' '\n' | grep -c "^$SRV_IP$")" "1" "смена из панели сохраняет имена --host"

section "удаление пакета"
srv "apt-get purge -y -q $PANEL >/dev/null 2>&1"
check "после удаления: таймера отката нет" bash -c "! docker exec $SRV systemctl list-timers --all --no-pager | grep -q $PANEL-web-rollback"

printf '\nИтого: \033[32m%d PASS\033[0m, \033[31m%d FAIL\033[0m\n' "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
[[ $FAIL -eq 0 ]]
