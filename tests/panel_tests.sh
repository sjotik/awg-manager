#!/bin/bash
#
# awg-manager-panel package: both install orders and managing two services from one panel.
# Own throwaway bed (network vpnm-pnlt): server, fake "GitHub" (http) serving the current release signed
# with a throwaway test key, and a panel client.
#   A. panel first: panel → enable → install and set up wg and awg from the panel, use both
#   B. service first: wg-manager → setup --web public → the panel package installs itself from the release
#   tests/panel_tests.sh [image]       KEEP=1 keeps the bed
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

IMAGE="${1:-vpnm-server:debian-trixie}"
NET=vpnm-pnlt
SRV=vpnm-pnlt
SRV_IP=172.25.0.10
MOCK_IP=172.25.0.30
CLI_IP=172.25.0.20
PANEL=awg-manager-panel
export PROTO=awg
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
P()    { docker exec -i "$SRV" "$PANEL" "$@"; }

PV=$(cd .. && python3 -c 'import sys; sys.path.insert(0,"src"); import vpnmanager; print(vpnmanager.__version__)')
DEBS=("$PANEL"_"$PV"_all.deb wg-manager_"$PV"_all.deb awg-manager_"$PV"_"$ARCH".deb)
for d in "${DEBS[@]}"; do [[ -s ../dist/$d ]] || { echo "нет ../dist/$d — соберите: build/build.sh wg; build/build.sh awg $ARCH; build/build.sh panel"; exit 1; }; done
WORK=""

down() { docker rm -f "$SRV" "$SRV-mock" "$SRV-cli" >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1; [[ -n "$WORK" ]] && rm -rf "$WORK"; true; }
down; WORK=$(mktemp -d "${TMPDIR:-/tmp}/pnlt.XXXXXX")
[[ -n "${KEEP:-}" ]] || trap down EXIT

section "подготовка: релиз v$PV на подставном сервере, тестовый ключ"
mkdir -p "$WORK/www/good/assets" "$WORK/www/good/tags" "$WORK/www/bad/tags"
for d in "${DEBS[@]}"; do cp "../dist/$d" "$WORK/www/good/assets/"; done
docker run --rm -v "$WORK:/w" debian:bookworm-slim bash -c '
    apt-get update -qq >/dev/null && apt-get install -y -qq gnupg >/dev/null 2>&1 || exit 1
    mkdir -p /w/g && chmod 700 /w/g
    GNUPGHOME=/w/g gpg -q --batch --passphrase "" --quick-generate-key "test release" ed25519 sign never 2>/dev/null
    GNUPGHOME=/w/g gpg -q --export "test release" > /w/test.gpg
    cd /w/www/good/assets && sha256sum *.deb > SHA256SUMS
    GNUPGHOME=/w/g gpg -q --batch --armor --detach-sign -o SHA256SUMS.asc SHA256SUMS
    mkdir -p /w/www/bad/assets && cp SHA256SUMS SHA256SUMS.asc /w/www/bad/assets/
    for f in *.deb; do cp "$f" /w/www/bad/assets/ && printf x >> "/w/www/bad/assets/$f"; done
    chmod -R a+rX /w'
[[ -s "$WORK/test.gpg" ]] && ok "тестовый ключ и подпись" || { bad "ключ"; exit 1; }
for base in good bad; do      # releases API: /<base>/latest and /<base>/tags/v<version>
    {
        printf '{"tag_name":"v%s","html_url":"https://example.com/releases/v%s","assets":[' "$PV" "$PV"
        for f in "${DEBS[@]}" SHA256SUMS SHA256SUMS.asc; do
            printf '{"name":"%s","browser_download_url":"http://%s:8000/%s/assets/%s"},' "$f" "$MOCK_IP" "$base" "$f"
        done | sed 's/,$//'
        printf ']}'
    } > "$WORK/www/$base/latest"
    cp "$WORK/www/$base/latest" "$WORK/www/$base/tags/v$PV"
done

docker network create --subnet 172.25.0.0/24 "$NET" >/dev/null || exit 1
docker run -d --name "$SRV-mock" --network "$NET" --ip "$MOCK_IP" -v "$WORK/www:/srv:ro" -w /srv python:3.12-slim \
    python3 -m http.server 8000 >/dev/null
docker run -d --name "$SRV-cli" --network "$NET" --ip "$CLI_IP" -v "$PWD:/t:ro" python:3.12-slim sleep infinity >/dev/null

boot() {      # clean server: image only, fake release source, test key
    docker rm -f "$SRV" >/dev/null 2>&1
    docker run -d --name "$SRV" --hostname pnlt --network "$NET" --ip "$SRV_IP" --privileged --cgroupns=host \
        -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock -v "$PWD/..:/repo:ro" -v "$WORK:/w:ro" "$IMAGE" >/dev/null || exit 1
    for _ in $(seq 1 60); do grep -qE "running|degraded" <<< "$(srv "systemctl is-system-running" 2>/dev/null)" && break; sleep 1; done
    srv "apt-get update -qq >/dev/null 2>&1; mkdir -p /etc/awg-manager && cp /w/test.gpg /etc/awg-manager/test.gpg
         printf 'api=http://$MOCK_IP:8000/good\nkeyring=/etc/awg-manager/test.gpg\n' > /etc/awg-manager/release-source"
}
source_base() { srv "sed -i 's|^api=.*|api=http://$MOCK_IP:8000/$1|' /etc/awg-manager/release-source"; }
login() {
    local j; j=$(P login --json </dev/null)
    WUSER=$(python3 -c "import json,sys; print(json.load(sys.stdin)['user'])" <<< "$j")
    WPASS=$(python3 -c "import json,sys; print(json.load(sys.stdin)['password'])" <<< "$j")
    WPATH=$(srv "grep ^path= /opt/$PANEL/panel/web.conf | cut -d= -f2")
}
api() { docker exec -e SVC="${SVC:-}" "$SRV-cli" python3 /t/web_client.py "https://$SRV_IP:12345/$WPATH/" "$WUSER" "$WPASS" "$1" "${2:-}"; }
installed() { grep -q '^ii' <<< "$(srv "dpkg-query -W -f '\${db:Status-Abbrev}' $1 2>/dev/null")"; }
wait_installed() {   # package $1 is installed and the install unit has finished
    for _ in $(seq 1 120); do installed "$1" && ! srv "systemctl is-active --quiet $PANEL-update" && return 0; sleep 2; done
    return 1
}

# ---------------------------------------------------------------- A
section "A. сначала панель"
boot
srv "apt-get install -y -q /repo/dist/${DEBS[0]} >/tmp/i.log 2>&1" || { srv "tail -5 /tmp/i.log"; exit 1; }
check "пакет панели установлен" installed "$PANEL"
check "сразу после установки панель включена (без терминала — из интернета)" srv "systemctl is-active --quiet $PANEL-web && grep -q '^mode=public' /opt/$PANEL/panel/web.conf"
check "вывод установки содержит адрес панели" srv "grep -q 'https://.*:12345/' /tmp/i.log"
check "сервисы не установлены" bash -c "! docker exec $SRV dpkg -s wg-manager >/dev/null 2>&1 && ! docker exec $SRV dpkg -s awg-manager >/dev/null 2>&1"
check "в пакете панели нет VPN, в его юнитах — только панель" srv "! ls /lib/systemd/system/$PANEL@* 2>/dev/null && ls /lib/systemd/system/$PANEL-web.service"
out=$(P services --json); has "$out" '"installed": false' && ok "services: оба не установлены" || bad "services" "$out"
out=$(P public --port 12345 --host "$SRV_IP" -y 2>&1); check "панель включается без сервисов" srv "systemctl is-active --quiet $PANEL-web"
WPATH=$(srv "grep ^path= /opt/$PANEL/panel/web.conf | cut -d= -f2")
anon() { docker exec "$SRV-cli" python3 /t/web_client.py "https://$SRV_IP:12345/$WPATH/" - - "$1" "${2:-}"; }
out=$(P --json); has "$out" '"setup_needed": true' && ok "пароль не сгенерирован: задаётся при первом входе" || bad "setup_needed" "$out"
out=$(anon session); has "$out" '"setup": true' && ok "страница входа: форма создания" || bad "session setup" "$out"
out=$(anon setup '{"user":"ad","password":"123456"}'); has "$out" bad_user && ok "первый вход: короткий логин — отказ" || bad "setup user" "$out"
out=$(anon setup '{"user":"owner","password":"12345"}'); has "$out" weak_password && ok "первый вход: пароль короче 6 — отказ" || bad "setup weak" "$out"
out=$(anon setup '{"user":"owner","password":"123456"}'); has "$out" "^200" && ok "первый вход: логин и пароль созданы" || bad "setup ok" "$out"
out=$(anon setup '{"user":"intruder","password":"abcdef"}'); has "$out" "^409" && ok "повторное создание — отказ" || bad "setup again" "$out"
out=$(docker exec "$SRV-cli" python3 /t/web_client.py "https://$SRV_IP:12345/$WPATH/" owner 123456 session); has "$out" '"authenticated": true' && ok "вход с созданными логином и паролем" || bad "login owner" "$out"
P login --reset >/dev/null; out=$(anon session); has "$out" '"setup": true' && ok "login --reset: снова форма создания" || bad "reset" "$out"
login
out=$(api session); has "$out" '"services": \[' && has "$out" '"id": "wg"' && ok "сессия: список сервисов" || bad "session" "$out"
out=$(SVC=wg api clients); has "$out" "^404" && has "$out" no_service && ok "операция неустановленного сервиса — отказ" || bad "no_service" "$out"
out=$(api clients); has "$out" "^400" && ok "без сервиса — отказ" || bad "без svc" "$out"
out=$(SVC=xx api clients); has "$out" "^400" && ok "неизвестный сервис — отказ" || bad "svc xx" "$out"

source_base bad
out=$(api services/wg/install '{}'); has "$out" "^400" && ! installed wg-manager && ok "подменённый пакет из панели не ставится" || bad "tampered" "$out"
source_base good
srv "mount -t tmpfs -o size=10m tmpfs /var/cache/apt/archives"
out=$(api services/wg/install '{}'); has "$out" no_space && ! installed wg-manager && ok "мало места: установка не начинается" || bad "no_space" "$out"
srv "umount /var/cache/apt/archives"
check "проверка места ничего не поставила" bash -c "! docker exec $SRV dpkg -s wg-manager >/dev/null 2>&1"
# two installs at once: exactly one starts, the other is refused as busy
out=$(srv "$PANEL install wg --json & $PANEL install wg --json & wait" 2>&1)
[[ $(grep -c '"started": true' <<< "$out") -eq 1 && $(grep -c update_busy <<< "$out") -eq 1 ]] && ok "панель: установка wg-manager запущена, параллельная — отказ" || bad "install wg" "$out"
check "wg-manager установлен" wait_installed wg-manager
out=$(api services); has "$out" '"configured": false' && ok "wg: установлен, не настроен" || bad "services" "$out"
out=$(api services/wg/install '{}'); has "$out" svc_installed && ok "повторная установка — отказ" || bad "reinstall" "$out"
sug=$(api services/wg/suggest); has "$sug" '"subnet": "10.66.66.0/24"' && has "$sug" '"port": "51820"' && ok "suggest wg: 10.66.66.0/24, 51820" || bad "suggest" "$sug"
out=$(api services/wg/setup '{"subnet":"10.66.66.0/24","port":"51820","iface":"eth0","endpoint":"198.51.100.10","dns":"1.1.1.1"}')
has "$out" "^200" && ok "панель: wg настроен" || bad "setup wg" "$out"
check "wg0 работает" srv "systemctl is-active --quiet wg-manager@wg0"
out=$(api services/wg/setup '{"subnet":"10.66.66.0/24"}'); has "$out" svc_configured && ok "повторная настройка — отказ" || bad "re-setup" "$out"
out=$(SVC=wg api clients '{"name":"phone"}'); has "$out" "^200" && ok "wg: клиент добавлен из панели" || bad "add" "$out"

out=$(api services/awg/install '{}'); has "$out" '"started": true' && ok "панель: установка awg-manager запущена" || bad "install awg" "$out"
check "awg-manager установлен" wait_installed awg-manager
sug=$(api services/awg/suggest); has "$sug" '"subnet": "10.77.77.0/24"' && has "$sug" '"endpoint": "198.51.100.10"' \
    && ok "suggest awg: другая подсеть, адрес — от wg" || bad "suggest awg" "$sug"
out=$(api services/awg/setup '{"subnet":"10.77.77.0/24","port":"51821","iface":"eth0","endpoint":"198.51.100.10"}')
has "$out" "^200" && ok "панель: awg настроен (userspace)" || bad "setup awg" "$out"
check "awg0 работает" srv "systemctl is-active --quiet awg-manager@awg0"
out=$(SVC=awg api clients '{"name":"laptop"}'); has "$out" "^200" && ok "awg: клиент добавлен" || bad "add awg" "$out"
a=$(SVC=awg api clients); w=$(SVC=wg api clients)
has "$a" laptop && ! has "$a" phone && has "$w" phone && ! has "$w" laptop && ok "списки клиентов раздельны" || bad "списки" "$a | $w"
out=$(SVC=awg api overview); has "$out" "^200" && has "$out" laptop && ok "overview awg" || bad "overview awg" "$out"
out=$(api session); [[ $(grep -o '"configured": true' <<< "$out" | wc -l) -eq 2 ]] && ok "сессия: оба настроены" || bad "session" "$out"
out=$(srv "awg-manager web --json"); has "$out" '"mode": "public"' && ok "awg-manager web — та же панель" || bad "web forward" "$out"
out=$(P update --json); has "$out" "\"$PANEL\": \"$PV\"" && has "$out" "\"wg-manager\": \"$PV\"" && ok "update видит все пакеты" || bad "update pkgs" "$out"

section "A. удаление сервиса из панели (purge)"
out=$(SVC=awg api backup); has "$out" "^200" && ok "резервная копия awg скачивается (до удаления)" || bad "backup awg" "${out:0:120}"
out=$(api services/awg/remove '{}'); has "$out" "^403" && has "$out" bad_password && installed awg-manager && ok "удаление без пароля — отказ" || bad "remove no password" "$out"
out=$(api services/awg/remove '{"password": "wrong-password"}'); has "$out" "^403" && installed awg-manager && ok "удаление с неверным паролем — отказ" || bad "remove bad password" "$out"
out=$(api services/awg/remove "{\"password\": \"$WPASS\"}"); has "$out" "^202\|^200" && ok "панель: удаление awg с паролем запущено" || bad "remove awg" "$out"
gone() { for _ in $(seq 1 90); do ! installed awg-manager && ! srv "systemctl is-active --quiet $PANEL-update" && return 0; sleep 2; done; return 1; }
check "awg-manager удалён" gone
check "purge: каталог и данные awg удалены" srv "[ ! -d /opt/awg-manager ] && ! dpkg -s awg-manager >/dev/null 2>&1"
check "wg и панель работают" srv "systemctl is-active --quiet wg-manager@wg0 && systemctl is-active --quiet $PANEL-web"
out=$(P update --json); has "$out" '"kind": "remove"' && has "$out" '"result": "ok"' && ok "итог удаления записан" || bad "remove state" "$out"
out=$(api session); has "$out" '"id": "awg"' && [[ $(grep -o '"configured": true' <<< "$out" | wc -l) -eq 1 ]] && ok "сессия: awg не установлен, wg настроен" || bad "session after remove" "$out"
out=$(srv "$PANEL remove awg -y 2>&1") && bad "remove again" "$out" || ok "remove неустановленного — отказ"
out=$(srv "$PANEL update purge $PANEL 2>&1") && bad "purge panel" "$out" || ok "update purge самой панели — отказ"

section "A. удаление панели не трогает VPN"
srv "apt-get purge -y -q $PANEL >/dev/null 2>&1"
check "панель удалена, каталог тоже" srv "! dpkg -s $PANEL >/dev/null 2>&1 && [ ! -d /opt/$PANEL ]"
check "пользователь панели удалён" srv "! id $PANEL-web >/dev/null 2>&1"
check "VPN работает (wg)" srv "systemctl is-active --quiet wg-manager@wg0"
out=$(srv "wg-manager web 2>&1"); grep -qE "не установлена|not installed" <<< "$out" && ok "wg-manager web: панель не установлена" || bad "web без панели" "$out"

# ---------------------------------------------------------------- B
section "B. сначала сервис"
boot
srv "apt-get install -y -q /repo/dist/${DEBS[1]} >/tmp/i.log 2>&1" || { srv "tail -5 /tmp/i.log"; exit 1; }
check "в пакете сервиса нет панели" srv "! ls /lib/systemd/system/wg-manager-web.service 2>/dev/null && [ ! -d /opt/wg-manager/web ]"
out=$(srv "wg-manager setup -y --lang ru --subnet 10.66.66.0/24 --port 51820 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no --web public --web-port 12345 2>&1")
check "setup --web public: пакет панели поставлен из релиза" installed "$PANEL"
check "setup выбрал режим сам: при установке из setup панель не включалась своими вопросами" srv "grep -q '^port=12345' /opt/$PANEL/panel/web.conf"
check "панель работает" srv "systemctl is-active --quiet $PANEL-web"
login
out=$(SVC=wg api clients '{"name":"tablet"}'); has "$out" "^200" && ok "панель управляет wg" || bad "B add" "$out"
out=$(srv "wg-manager web public --port 12345 -y 2>&1")
check "wg-manager web public: та же панель работает" srv "systemctl is-active --quiet $PANEL-web"

printf '\nИтого: \033[32m%d PASS\033[0m, \033[31m%d FAIL\033[0m\n' "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
[[ $FAIL -eq 0 ]]
