#!/bin/bash
#
# Traffic accounting: per-client accuracy and survival across service restarts (interface counters reset).
# Server and two clients on their own network; traffic is a download from the server through the tunnel.
#   tests/collect_tests.sh [awg|wg]     default awg
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1
PROTO=${1:-awg}
# shellcheck source=common.sh
source common.sh
PKG="$PROTO-manager"; IFACE=${PROTO}0; [[ $PROTO == wg ]] && QUICK=wg-quick || QUICK=awg-quick
NET=vpnm-coll-$PROTO; SRV=vpnm-coll-$PROTO; SUB=$([[ $PROTO == wg ]] && echo 27 || echo 26); SRV_IP=172.$SUB.0.10; IMAGE=${IMAGE:-vpnm-server:debian-trixie}
MB=1000000

PASS=0; FAIL=0; FAILED=()
ok()  { PASS=$((PASS + 1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad() { FAIL=$((FAIL + 1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n ${2:-} ]] && printf '       %s\n' "$2"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }
srv() { docker exec -i "$SRV" bash -c "$1"; }
cli() { docker exec -i "$SRV-c$1" bash -c "$2"; }
cleanup() { docker rm -f "$SRV" "$SRV-c1" "$SRV-c2" >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1; }
trap cleanup EXIT
cleanup

# client total in stats (stats --json, total_bytes); client $1 downloads N bytes from the server
total() { srv "$PKG stats --json" | python3 -c "import json,sys; print(next(c['total_bytes'] for c in json.load(sys.stdin)['clients'] if c['name']=='$1'))"; }
fetch() { cli "$1" "curl -s -m120 -o /dev/null -w '%{size_download}' http://10.88.0.1:8000/bytes/$2"; }
# growth within tunnel and TCP overhead: from the size up to +15 %
near() { python3 -c "import sys; d=$1; n=$2; sys.exit(0 if n <= d <= n * 1.15 else 1)"; }

section "стенд"
docker network create --subnet "172.$SUB.0.0/24" "$NET" >/dev/null
docker run -d --name "$SRV" --network "$NET" --ip "$SRV_IP" --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw \
    --tmpfs /run --tmpfs /run/lock -v "$PWD/..:/repo:ro" "$IMAGE" >/dev/null
for i in 1 2; do
    docker run -d --name "$SRV-c$i" --network "$NET" --ip "172.$SUB.0.2$i" --privileged -v "$PWD/../build/out:/bins:ro" \
        vpnm-client sleep infinity >/dev/null
    [[ $PROTO == awg ]] && cli $i "install -m755 /bins/awg-$ARCH/amneziawg-go /bins/awg-$ARCH/awg /bins/awg-$ARCH/awg-quick /usr/local/bin/ && mkdir -p /etc/amnezia/amneziawg"
done
for _ in $(seq 1 60); do grep -qE "running|degraded" <<< "$(srv "systemctl is-system-running 2>/dev/null")" && break; sleep 1; done
srv "apt-get update -qq >/dev/null 2>&1; apt-get install -y -q $DEB_IN >/tmp/i.log 2>&1" || { srv "tail -5 /tmp/i.log"; exit 1; }
srv "$PKG setup -y --subnet 10.88.0.0/24 --port 51830 --endpoint $SRV_IP --iface eth0 --qr no >/dev/null 2>&1"
# the server itself is the "internet": exact-size files on the tunnel address
docker cp internet.py "$SRV:/internet.py"
srv "systemd-run --quiet --unit=coll-http python3 /internet.py"
for i in 1 2; do
    srv "$PKG add t$i >/dev/null 2>&1"
    [[ $PROTO == awg ]] && d=/etc/amnezia/amneziawg || d=/etc/wireguard
    srv "$PKG show t$i --conf" | sed '/^DNS/d; s/^AllowedIPs = .*/AllowedIPs = 10.88.0.0\/24/' | cli $i "umask 077; cat > $d/$PROTO.conf"
    cli $i "$QUICK up $PROTO >/dev/null 2>&1"
done
[[ $(fetch 1 1000) == 1000 && $(fetch 2 1000) == 1000 ]] && ok "клиенты на связи" || { bad "клиенты на связи"; exit 1; }

section "точность по клиентам"
srv "$PKG collect --force >/dev/null 2>&1"
a1=$(total t1); a2=$(total t2)
fetch 1 $((20 * MB)) >/dev/null; fetch 2 $((5 * MB)) >/dev/null
srv "$PKG collect --force >/dev/null 2>&1"
b1=$(total t1); b2=$(total t2)
near $((b1 - a1)) $((20 * MB)) && ok "t1: 20 МБ учтены ($((b1 - a1)) байт)" || bad "t1: 20 МБ" "прирост $((b1 - a1))"
near $((b2 - a2)) $((5 * MB)) && ok "t2: 5 МБ учтены ($((b2 - a2)) байт)" || bad "t2: 5 МБ" "прирост $((b2 - a2))"

section "перезапуск без сбора: трафик с прошлого снимка не теряется"
fetch 1 $((8 * MB)) >/dev/null
srv "systemctl restart $PKG@$IFACE"
c1=$(total t1)
near $((c1 - b1)) $((8 * MB)) && ok "restart: 8 МБ до перезапуска сохранены ($((c1 - b1)) байт)" || bad "restart" "прирост $((c1 - b1))"
for i in 1 2; do cli $i "$QUICK down $PROTO >/dev/null 2>&1; $QUICK up $PROTO >/dev/null 2>&1"; done
fetch 1 $((3 * MB)) >/dev/null
srv "$PKG collect --force >/dev/null 2>&1"
d1=$(total t1)
near $((d1 - c1)) $((3 * MB)) && ok "после перезапуска: новые 3 МБ, без двойного счёта ($((d1 - c1)) байт)" || bad "после перезапуска" "прирост $((d1 - c1))"
fetch 2 $((4 * MB)) >/dev/null
srv "systemctl stop $PKG@$IFACE; systemctl start $PKG@$IFACE"
e2=$(total t2)
near $((e2 - b2)) $((4 * MB)) && ok "stop/start: 4 МБ сохранены" || bad "stop/start" "прирост $((e2 - b2))"

section "живые цифры: снимок + прирост счётчиков"
srv "$PKG collect --force >/dev/null 2>&1"
f1=$(total t1)
fetch 1 $((6 * MB)) >/dev/null
g1=$(total t1)
near $((g1 - f1)) $((6 * MB)) && ok "stats без сбора: 6 МБ видны сразу ($((g1 - f1)) байт)" || bad "живые: без сбора" "прирост $((g1 - f1))"
out=$(srv "$PKG stats --json"); grep -q '"live": true' <<< "$out" && ok "stats: текущий месяц помечен живым" || bad "live" "${out:0:200}"
srv "$PKG collect --force >/dev/null 2>&1"
h1=$(total t1)
(( h1 - g1 < 20000 )) && ok "сбор после живого показа: без двойного счёта (разница $((h1 - g1)) байт)" || bad "двойной счёт после сбора" "$g1 → $h1"
fetch 1 $((2 * MB)) >/dev/null
srv "systemctl restart $PKG@$IFACE"
i1=$(total t1)
near $((i1 - h1)) $((2 * MB)) && ok "restart: снимок при остановке + живой ноль — без двойного счёта" || bad "restart живые" "прирост $((i1 - h1))"
for i in 1 2; do cli $i "$QUICK down $PROTO >/dev/null 2>&1; $QUICK up $PROTO >/dev/null 2>&1"; done
fetch 1 $((3 * MB)) >/dev/null
j1=$(total t1)
near $((j1 - i1)) $((3 * MB)) && ok "после перезапуска живой прирост с нуля: 3 МБ" || bad "живые после перезапуска" "прирост $((j1 - i1))"
srv "$PKG add t3 >/dev/null 2>&1"
out=$(srv "$PKG stats --json"); ! grep -q '"name": "t3"' <<< "$out" && ok "клиент без трафика в отчёт не попадает" || bad "t3 без трафика" "${out:0:200}"
last=$(date -d "$(date +%Y-%m-01) -1 day" +%Y-%m 2>/dev/null || date -v-1m +%Y-%m)
out=$(srv "$PKG stats $last --json"); grep -q '"live": false' <<< "$out" && ok "прошлый месяц — без живого прироста" || bad "прошлый месяц" "${out:0:200}"

printf '\nИтого: \033[32m%d PASS\033[0m, \033[31m%d FAIL\033[0m\n' "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
[[ $FAIL -eq 0 ]]
