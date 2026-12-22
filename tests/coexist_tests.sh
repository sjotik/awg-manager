#!/bin/bash
#
# awg-manager и wg-manager на одном сервере: оба VPN работают одновременно, панели не мешают друг другу,
# удаление одного пакета не задевает другой. Свой одноразовый стенд (сети vpnm-co-wan, vpnm-co-inet).
#   tests/coexist_tests.sh [образ]     по умолчанию vpnm-server:debian-trixie
#   KEEP=1 tests/coexist_tests.sh      оставить стенд
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

IMAGE="${1:-vpnm-server:debian-trixie}"
SRV=vpnm-co
WAN=vpnm-co-wan; INET=vpnm-co-inet
SRV_IP=172.27.0.10; SRV_OUT=172.26.0.10; NET_IP=172.26.0.20
PROTO=awg
# shellcheck source=common.sh
source ./common.sh
AWG_DEB=$DEB_IN
WG_DEB="/repo/dist/$(basename "$(ls ../dist/wg-manager_*_all.deb | sort -V | tail -n1)")"
PANEL_DEB="/repo/dist/$(basename "$(ls ../dist/awg-manager-panel_*_all.deb | sort -V | tail -n1)")"

PASS=0; FAIL=0; FAILED=()
has()  { grep -q -- "$2" <<< "$1"; }
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }
srv()  { docker exec -i "$SRV" bash -c "$1"; }
# клиент снова на связи после перезапуска своего сервера: новое рукопожатие WireGuard — до ~20 с
reconnects() { local i; for i in $(seq 1 40); do docker exec "$1" ping -c1 -W1 "$2" >/dev/null 2>&1 && return 0; done; return 1; }

down() { docker rm -f "$SRV" "$SRV-ca" "$SRV-cw" "$SRV-net" >/dev/null 2>&1; docker network rm "$WAN" "$INET" >/dev/null 2>&1; true; }
down
[[ -n "${KEEP:-}" ]] || trap down EXIT
docker network create --subnet 172.27.0.0/24 "$WAN" >/dev/null && docker network create --subnet 172.26.0.0/24 "$INET" >/dev/null || exit 1
docker run -d --name "$SRV" --hostname co --network "$WAN" --ip "$SRV_IP" --privileged --cgroupns=host \
    -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock -v "$PWD/..:/repo:ro" "$IMAGE" >/dev/null || exit 1
docker network connect --ip "$SRV_OUT" "$INET" "$SRV"
# «интернет»: отвечает адресом, с которого пришёл запрос
docker run -d --name "$SRV-net" --network "$INET" --ip "$NET_IP" python:3.12-slim python3 -c '
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        b = self.client_address[0].encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
http.server.HTTPServer(("0.0.0.0", 8000), H).serve_forever()' >/dev/null
for c in ca cw; do
    docker run -d --name "$SRV-$c" --network "$WAN" --privileged \
        -v "$PWD/../build/out:/bins:ro" vpnm-client sleep infinity >/dev/null || exit 1
done
docker exec "$SRV-ca" bash -c "install -m755 /bins/awg-$ARCH/amneziawg-go /bins/awg-$ARCH/awg /bins/awg-$ARCH/awg-quick /usr/local/bin/ && mkdir -p /etc/amnezia/amneziawg"
for _ in $(seq 1 60); do srv "systemctl is-system-running" 2>/dev/null | grep -qE "running|degraded" && break; sleep 1; done
echo "Пакеты: $(basename "$AWG_DEB"), $(basename "$WG_DEB"); образ: $IMAGE"

section "установка обоих пакетов"
srv "apt-get update -qq >/dev/null 2>&1; apt-get install -y -q $AWG_DEB $WG_DEB >/tmp/i.log 2>&1" && ok "оба пакета установились" || { bad "установка" "$(srv 'tail -3 /tmp/i.log')"; exit 1; }
srv "awg-manager setup -y --lang ru --subnet 10.66.66.0/24 --port 51820 --iface eth1 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/tmp/sa.log 2>&1" \
    && ok "awg-manager: setup" || bad "awg setup" "$(srv 'tail -3 /tmp/sa.log')"
srv "wg-manager setup -y --lang ru --subnet 10.77.77.0/24 --port 51821 --iface eth1 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/tmp/sw.log 2>&1" \
    && ok "wg-manager: setup" || bad "wg setup" "$(srv 'tail -3 /tmp/sw.log')"
check "awg-manager: служба работает" srv "systemctl is-active --quiet awg-manager@awg0"
check "wg-manager: служба работает" srv "systemctl is-active --quiet wg-manager@wg0"
srv "awg-manager add anna -y >/dev/null 2>&1; wg-manager add boris -y >/dev/null 2>&1"

section "оба VPN одновременно"
srv "cat /opt/awg-manager/clients/anna.conf" | grep -v '^DNS' | docker exec -i "$SRV-ca" bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf'
srv "cat /opt/wg-manager/clients/boris.conf" | grep -v '^DNS' | docker exec -i "$SRV-cw" bash -c 'cat > /etc/wireguard/wg0.conf; chmod 600 /etc/wireguard/wg0.conf'
docker exec "$SRV-ca" bash -c 'WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
docker exec "$SRV-cw" bash -c 'wg-quick up wg0 >/dev/null 2>&1'
check "клиент AmneziaWG видит свой сервер 10.66.66.1" docker exec "$SRV-ca" ping -c 2 -W 2 10.66.66.1
check "клиент WireGuard видит свой сервер 10.77.77.1" docker exec "$SRV-cw" ping -c 2 -W 2 10.77.77.1
eq "$(docker exec "$SRV-ca" curl -s -m 8 http://$NET_IP:8000/)" "$SRV_OUT" "AmneziaWG: интернет через сервер (NAT)"
eq "$(docker exec "$SRV-cw" curl -s -m 8 http://$NET_IP:8000/)" "$SRV_OUT" "WireGuard: интернет через сервер (NAT)"
srv "awg-manager collect --force >/dev/null 2>&1; wg-manager collect --force >/dev/null 2>&1"
check "awg-manager status --json без ошибок" srv "awg-manager status --json >/dev/null"
check "wg-manager status --json без ошибок" srv "wg-manager status --json >/dev/null"

section "одна панель на оба сервиса"
srv "apt-get install -y -q $PANEL_DEB >/tmp/i.log 2>&1" && ok "пакет панели установился" || bad "панель" "$(srv 'tail -3 /tmp/i.log')"
srv "awg-manager web public -y >/dev/null 2>&1"
pa=$(srv "grep ^port= /opt/awg-manager-panel/panel/web.conf | cut -d= -f2")
check "панель работает" srv "systemctl is-active --quiet awg-manager-panel-web"
check "панель отвечает" srv "curl -sk -m5 -o /dev/null https://127.0.0.1:$pa/"
out=$(srv "wg-manager web --json"); has "$out" "\"port\": $pa" && ok "wg-manager web — та же панель" || bad "wg web" "$out"
out=$(srv "awg-manager-panel services --json"); [[ $(grep -o '"configured": true' <<< "$out" | wc -l) -eq 2 ]] && ok "панель видит оба сервиса настроенными" || bad "services" "$out"

section "смена и перезапуск одного не задевает другой"
srv "wg-manager restart >/dev/null 2>&1"
check "перезапуск wg-manager: AmneziaWG не прервался ни на секунду" docker exec "$SRV-ca" ping -c 3 -W 1 10.66.66.1
check "перезапуск wg-manager: клиент WireGuard переподключился" reconnects "$SRV-cw" 10.77.77.1
srv "awg-manager restart >/dev/null 2>&1"
check "перезапуск awg-manager: WireGuard не прервался ни на секунду" docker exec "$SRV-cw" ping -c 3 -W 1 10.77.77.1
eq "$(docker exec "$SRV-cw" curl -s -m 8 http://$NET_IP:8000/)" "$SRV_OUT" "перезапуск awg-manager: NAT WireGuard на месте"
check "перезапуск awg-manager: клиент AmneziaWG переподключился" reconnects "$SRV-ca" 10.66.66.1

section "удаление одного пакета"
srv "apt-get purge -y -q wg-manager >/tmp/p.log 2>&1" && ok "wg-manager удалён (purge)" || bad "purge wg" "$(srv 'tail -3 /tmp/p.log')"
check "awg-manager: служба работает" srv "systemctl is-active --quiet awg-manager@awg0"
check "AmneziaWG: клиент не прервался" docker exec "$SRV-ca" ping -c 3 -W 1 10.66.66.1
eq "$(docker exec "$SRV-ca" curl -s -m 8 http://$NET_IP:8000/)" "$SRV_OUT" "AmneziaWG: NAT на месте"
check "панель работает" srv "systemctl is-active --quiet awg-manager-panel-web"
out=$(srv "awg-manager-panel services --json"); has "$out" '"installed": false' && ok "панель: wg-manager больше не установлен" || bad "services после purge" "$out"
check "от wg-manager ничего не осталось" bash -c "! docker exec $SRV bash -c 'ls /opt/wg-manager 2>/dev/null; ip link show wg0 2>/dev/null; nft list tables | grep -E \" wgm\"' | grep -q ."

printf '\nИтого: \033[32m%d PASS\033[0m, \033[31m%d FAIL\033[0m\n' "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
[[ $FAIL -eq 0 ]]
