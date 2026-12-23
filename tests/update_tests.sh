#!/bin/bash
#
# Updates from releases: check, signature, checksum, install from the panel.
# Everything installed from the project moves to one version: here a service and the panel package.
# Own throwaway bed (network vpnm-updt): server, fake "GitHub" (http) and a panel client.
# The "new" version is the package version with the last number bumped, built in a temporary copy.
#   tests/update_tests.sh [wg|awg] [image]     default wg (builds fast; update code is shared)
#   KEEP=1 tests/update_tests.sh               keep the bed
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

PROTO="${1:-wg}"
IMAGE="${2:-vpnm-server:debian-trixie}"
PKG="$PROTO-manager"
export ROOT="/opt/$PKG"
NET=vpnm-updt
SRV=vpnm-updt
SRV_IP=172.28.0.10
MOCK_IP=172.28.0.30
CLI_IP=172.28.0.20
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

PV=$(cd .. && python3 -c 'import sys; sys.path.insert(0,"src"); import vpnmanager; print(vpnmanager.__version__)')
NV=$(python3 -c "v='$PV'.split('.'); v[-1]=str(int(v[-1])+1); print('.'.join(v))")
ARCH_NEW=all; [[ $PROTO == awg ]] && ARCH_NEW=$ARCH
NEW_DEB="${PKG}_${NV}_${ARCH_NEW}.deb"
PANEL=awg-manager-panel
NEW_PANEL="${PANEL}_${NV}_all.deb"
PANEL_IN="/repo/dist/${PANEL}_${PV}_all.deb"
PROOT="/opt/$PANEL"
WORK=$(mktemp -d "${TMPDIR:-/tmp}/updt.XXXXXX")

down() { docker rm -f "$SRV" "$SRV-mock" "$SRV-cli" >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1; rm -rf "$WORK"; true; }
down; WORK=$(mktemp -d "${TMPDIR:-/tmp}/updt.XXXXXX")
[[ -n "${KEEP:-}" ]] || trap down EXIT

section "подготовка: пакет $NV, ключи, подставной релиз"
rsync -a --exclude dist --exclude .git --exclude node_modules --exclude 'build/out/kmod-src' ../ "$WORK/src/"
sed -i.bak -E "s/__version__ = \"$PV\"/__version__ = \"$NV\"/" "$WORK/src/src/vpnmanager/__init__.py"
if [[ $PROTO == awg ]]; then (cd "$WORK/src" && build/build.sh awg "$ARCH" >/dev/null 2>&1); else (cd "$WORK/src" && build/build.sh wg >/dev/null 2>&1); fi
(cd "$WORK/src" && build/build.sh panel >/dev/null 2>&1)
[[ -s "$WORK/src/dist/$NEW_DEB" && -s "$WORK/src/dist/$NEW_PANEL" ]] && ok "собраны $NEW_DEB, $NEW_PANEL" || { bad "сборка $NV"; exit 1; }
mkdir -p "$WORK/www/assets" && cp "$WORK/src/dist/$NEW_DEB" "$WORK/src/dist/$NEW_PANEL" "$WORK/www/assets/"
# two keys: the "author's" (public part on the server) and a stranger's
docker run --rm -v "$WORK:/w" debian:bookworm-slim bash -c '
    apt-get update -qq >/dev/null && apt-get install -y -qq gnupg >/dev/null 2>&1 || exit 1
    for k in good other; do mkdir -p /w/g-$k && chmod 700 /w/g-$k
        GNUPGHOME=/w/g-$k gpg -q --batch --passphrase "" --quick-generate-key "test $k" ed25519 sign never 2>/dev/null; done
    GNUPGHOME=/w/g-good gpg -q --export "test good" > /w/good.gpg
    cd /w/www/assets && sha256sum *.deb > SHA256SUMS
    GNUPGHOME=/w/g-good gpg -q --batch --armor --detach-sign -o SHA256SUMS.asc SHA256SUMS
    GNUPGHOME=/w/g-other gpg -q --batch --armor --detach-sign -o SHA256SUMS.other SHA256SUMS
    cp ../assets/'"$NEW_DEB"' /w/www/tampered.deb && printf x >> /w/www/tampered.deb
    chmod -R a+rX /w'
[[ -s "$WORK/good.gpg" && -s "$WORK/www/assets/SHA256SUMS.asc" ]] && ok "ключи и подпись" || { bad "ключи"; exit 1; }
# release: release VARIANT → /latest (good | unsigned | badsig | tampered | old)
release() {
    local tag="v$NV" asc="SHA256SUMS.asc" deb="assets/$NEW_DEB"
    case "$1" in old) tag="v$PV" ;; badsig) asc="SHA256SUMS.other" ;; tampered) deb="tampered.deb" ;; esac
    local u="http://$MOCK_IP:8000"
    {
        printf '{"tag_name":"%s","html_url":"https://example.com/releases/%s","assets":[' "$tag" "$tag"
        printf '{"name":"%s","browser_download_url":"%s/%s"},' "$NEW_DEB" "$u" "$deb"
        printf '{"name":"%s","browser_download_url":"%s/assets/%s"},' "$NEW_PANEL" "$u" "$NEW_PANEL"
        [[ $1 == unsigned ]] || printf '{"name":"SHA256SUMS.asc","browser_download_url":"%s/assets/%s"},' "$u" "$asc"
        printf '{"name":"SHA256SUMS","browser_download_url":"%s/assets/SHA256SUMS"}]}' "$u"
    } > "$WORK/www/latest"
}
release good

docker network create --subnet 172.28.0.0/24 "$NET" >/dev/null || exit 1
docker run -d --name "$SRV-mock" --network "$NET" --ip "$MOCK_IP" -v "$WORK/www:/srv:ro" -w /srv python:3.12-slim \
    python3 -m http.server 8000 >/dev/null
docker run -d --name "$SRV-cli" --network "$NET" --ip "$CLI_IP" -v "$PWD:/t:ro" python:3.12-slim sleep infinity >/dev/null
docker run -d --name "$SRV" --hostname updt --network "$NET" --ip "$SRV_IP" --privileged --cgroupns=host \
    -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock -v "$PWD/..:/repo:ro" -v "$WORK:/w:ro" "$IMAGE" >/dev/null || exit 1
for _ in $(seq 1 60); do grep -qE "running|degraded" <<< "$(srv "systemctl is-system-running" 2>/dev/null)" && break; sleep 1; done
srv "apt-get update -qq >/dev/null 2>&1; apt-get install -y -q $DEB_IN $PANEL_IN >/tmp/i.log 2>&1" || { srv "tail -5 /tmp/i.log"; exit 1; }
M setup -y --lang ru --subnet 10.77.0.0/24 --port 51999 --iface eth0 --endpoint 198.51.100.99 --dns 1.1.1.1 --qr no >/dev/null 2>&1
M web public --port 12345 --host "$SRV_IP" -y >/dev/null 2>&1
srv "mkdir -p /etc/awg-manager && cp /w/good.gpg /root/good.gpg && printf 'api=http://$MOCK_IP:8000\nkeyring=/root/good.gpg\n' > /etc/awg-manager/release-source"
J=$(M web login --json </dev/null)
WUSER=$(python3 -c "import json,sys; print(json.load(sys.stdin)['user'])" <<< "$J")
WPASS=$(python3 -c "import json,sys; print(json.load(sys.stdin)['password'])" <<< "$J")
WPATH=$(srv "grep ^path= $PROOT/panel/web.conf | cut -d= -f2")
api() { docker exec "$SRV-cli" python3 /t/web_client.py "https://$SRV_IP:12345/$WPATH/" "$WUSER" "$WPASS" "$1" "${2:-}"; }
installed() { srv "dpkg-query -W -f '\${Version}' ${1:-$PKG}"; }
eq "$(installed)" "$PV" "установлена $PV"

section "проверка"
out=$(M update); has "$out" "не проверялись" && ok "до проверки: «не проверялись», без сети" || bad "до проверки" "$out"
out=$(M update check); has "$out" "Доступна версия $NV" && ok "check: доступна $NV" || bad "check" "$out"
v=$(M update --json); has "$v" '"newer": true' && has "$v" '"signed": true' && ok "update --json: newer, signed" || bad "--json" "$v"
out=$(api update/check '{}'); has "$out" "\"latest\": \"$NV\"" && ok "панель: проверка" || bad "GET update" "$out"
release old; out=$(api update/check '{}'); has "$out" '"newer": false' && ok "панель: проверка — последняя версия" || bad "проверка old" "$out"
M update install >/dev/null 2>&1; eq "$?" "2" "install при последней версии — отказ"

section "отказы проверки подлинности"
release unsigned; out=$(M update install 2>&1); has "$out" "не подписан" && ok "релиз без подписи не ставится" || bad "unsigned" "$out"
release badsig; out=$(M update install 2>&1); has "$out" "подпись релиза" && ok "чужая подпись не ставится" || bad "badsig" "$out"
release tampered; out=$(M update install 2>&1); has "$out" "контрольная сумма" && ok "подменённый пакет не ставится" || bad "tampered" "$out"
release good; srv "mv /root/good.gpg /root/good.off"
out=$(M update install 2>&1); has "$out" "нет ключа" && ok "без ключа в пакете не ставится" || bad "no key" "$out"
srv "mv /root/good.off /root/good.gpg"
eq "$(installed)" "$PV" "после отказов версия прежняя"

section "установка из панели"
vpn_pid=$(srv "systemctl show -p MainPID --value $PKG@${PROTO}0; ip -o link show ${PROTO}0 | cut -d: -f1")
out=$(api update/install '{}'); has "$out" '"started": true' && ok "панель: установка запущена" || bad "install" "$out"
for _ in $(seq 1 90); do [[ "$(installed)" == "$NV" ]] && ! srv "systemctl is-active --quiet $PANEL-update" && break; sleep 2; done
eq "$(installed)" "$NV" "установлена $NV"
eq "$(installed $PANEL)" "$NV" "панель тоже $NV (одной версией)"
eq "$(srv "systemctl show -p MainPID --value $PKG@${PROTO}0; ip -o link show ${PROTO}0 | cut -d: -f1")" "$vpn_pid" "VPN не перезапускался (тот же интерфейс)"
for _ in $(seq 1 15); do srv "systemctl is-active --quiet $PANEL-web" && break; sleep 1; done
check "панель работает после обновления" srv "systemctl is-active --quiet $PANEL-web"
v=$(docker exec "$SRV" $PANEL update --json); has "$v" "\"current\": \"$NV\"" && has "$v" '"result": "ok"' && ok "итог установки: ok, текущая $NV" || bad "итог" "$v"
check "загруженные пакеты удалены" bash -c "! docker exec $SRV ls $PROOT/update/$NEW_DEB $PROOT/update/$NEW_PANEL >/dev/null 2>&1"
out=$(api update); has "$out" '"newer": false' && ok "панель после обновления: новее нет" || bad "после обновления" "$out"
check "update/ закрыт от всех, кроме root" srv "[ \$(stat -c %a $PROOT/update) = 700 ]"

printf '\nИтого: \033[32m%d PASS\033[0m, \033[31m%d FAIL\033[0m\n' "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
[[ $FAIL -eq 0 ]]
