#!/bin/bash
#
# Чистый стенд для ручной проверки установки с нуля: сервер без пакетов и подставной «GitHub» с релизом
# текущей версии из dist/, подписанным одноразовым тестовым ключом (настоящий ключ автора не нужен).
# На сервере подставной источник релизов и тестовый ключ уже прописаны (/etc/awg-manager/release-source),
# пакеты лежат в /srv/debs — как скачанные со страницы релиза. Порт панели 12345 — на 127.0.0.1 этой машины.
#   tests/stand.sh up [образ]    поднять (по умолчанию vpnm-server:debian-trixie), заново — с чистого листа
#   tests/stand.sh down          убрать
#   tests/stand.sh shell         зайти на сервер
#
set -euo pipefail
cd "$(dirname "$0")/.."

NET=vpnm-stand
SRV=vpnm-stand
SUBNET=172.24.0.0/24
SRV_IP=172.24.0.10
MOCK_IP=172.24.0.30
WORK="${TMPDIR:-/tmp}/vpnm-stand"

down() {
    docker rm -f "$SRV" "$SRV-mock" >/dev/null 2>&1 || true
    docker network rm "$NET" >/dev/null 2>&1 || true
    rm -rf "$WORK"
}

case "${1:-}" in
    down) down; echo "стенд убран"; exit 0 ;;
    shell) exec docker exec -it -e DEBIAN_FRONTEND=teletype "$SRV" bash ;;     # как на обычном сервере: apt задаёт вопросы
    up) ;;
    *) echo "usage: $0 up [образ] | down | shell"; exit 2 ;;
esac

IMAGE="${2:-vpnm-server:debian-trixie}"
PV=$(python3 -c 'import sys; sys.path.insert(0,"src"); import vpnmanager; print(vpnmanager.__version__)')
case "$(docker info --format '{{.Architecture}}')" in aarch64|arm64) ARCH=arm64 ;; *) ARCH=amd64 ;; esac
DEBS=("awg-manager-panel_${PV}_all.deb" "wg-manager_${PV}_all.deb" "awg-manager_${PV}_${ARCH}.deb")
for d in "${DEBS[@]}"; do
    [[ -s dist/$d ]] || { echo "нет dist/$d — соберите: build/build.sh wg; build/build.sh awg $ARCH; build/build.sh panel"; exit 1; }
done

down
mkdir -p "$WORK/www/assets" "$WORK/www/tags"
for d in "${DEBS[@]}"; do cp "dist/$d" "$WORK/www/assets/"; done
echo "подпись релиза v$PV одноразовым тестовым ключом…"
docker run --rm -v "$WORK:/w" debian:bookworm-slim bash -c '
    apt-get update -qq >/dev/null && apt-get install -y -qq gnupg >/dev/null 2>&1 || exit 1
    mkdir -p /w/g && chmod 700 /w/g
    GNUPGHOME=/w/g gpg -q --batch --passphrase "" --quick-generate-key "stand test key" ed25519 sign never 2>/dev/null
    GNUPGHOME=/w/g gpg -q --export "stand test key" > /w/test.gpg
    cd /w/www/assets && sha256sum *.deb > SHA256SUMS
    GNUPGHOME=/w/g gpg -q --batch --armor --detach-sign -o SHA256SUMS.asc SHA256SUMS
    rm -rf /w/g; chmod -R a+rX /w'
{
    printf '{"tag_name":"v%s","html_url":"https://example.com/releases/v%s","assets":[' "$PV" "$PV"
    for f in "${DEBS[@]}" SHA256SUMS SHA256SUMS.asc; do
        printf '{"name":"%s","browser_download_url":"http://%s:8000/assets/%s"},' "$f" "$MOCK_IP" "$f"
    done | sed 's/,$//'
    printf ']}'
} > "$WORK/www/latest"
cp "$WORK/www/latest" "$WORK/www/tags/v$PV"

docker network create --subnet "$SUBNET" "$NET" >/dev/null
docker run -d --name "$SRV-mock" --network "$NET" --ip "$MOCK_IP" -v "$WORK/www:/srv:ro" -w /srv python:3.12-slim \
    python3 -m http.server 8000 >/dev/null
docker run -d --name "$SRV" --hostname stand --network "$NET" --ip "$SRV_IP" --privileged --cgroupns=host \
    -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock -p 127.0.0.1:12345:12345 "$IMAGE" >/dev/null
# сеть тестовых выходов каскада (если поднята): стенд видит их, маршрут по умолчанию остаётся своим
EXITS_NET=${EXITS_NET:-vpnm-inet}; EXITS_IP=${EXITS_IP:-172.31.0.50}
if docker network inspect "$EXITS_NET" >/dev/null 2>&1; then
    docker network connect --ip "$EXITS_IP" --gw-priority -1 "$EXITS_NET" "$SRV"
fi
for _ in $(seq 1 60); do docker exec "$SRV" systemctl is-system-running 2>/dev/null | grep -qE "running|degraded" && break; sleep 1; done
docker exec "$SRV" mkdir -p /srv/debs /etc/awg-manager
for f in "${DEBS[@]}" SHA256SUMS SHA256SUMS.asc; do docker cp "$WORK/www/assets/$f" "$SRV:/srv/debs/$f"; done
docker cp "$WORK/test.gpg" "$SRV:/etc/awg-manager/stand-test-key.gpg"
docker exec "$SRV" bash -c "printf 'api=http://$MOCK_IP:8000\nkeyring=/etc/awg-manager/stand-test-key.gpg\n' > /etc/awg-manager/release-source
    apt-get update -qq >/dev/null 2>&1 || true"

cat <<EOF

Стенд готов: сервер $SRV ($SRV_IP), релиз v$PV на подставном сервере ($MOCK_IP).
Пакеты на сервере: /srv/debs ($(IFS=' '; echo "${DEBS[*]}"))

  tests/stand.sh shell                    зайти на сервер (root)
  cd /srv/debs && sha256sum -c SHA256SUMS

Путь «сначала сервис»:   apt install ./${DEBS[2]} && awg-manager setup
Путь «сначала панель»:   apt install ./${DEBS[0]}   (установка спросит режим и порт и покажет адрес)

Панель из браузера этой машины: https://127.0.0.1:12345/<секретный путь>/ (адрес покажет команда).
Заново с чистого листа: tests/stand.sh up       убрать: tests/stand.sh down
EOF
