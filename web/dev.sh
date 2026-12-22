#!/bin/bash
#
# Стенд для разработки веб-панели: сервер awg-manager с клиентами и тремя outbound'ами каскада в Docker,
# панель открывается на этом компьютере.
#   web/dev.sh up      поднять стенд, собрать и поставить пакет, включить панель (web public)
#   web/dev.sh reload  пересобрать и переставить пакет (стенд и данные остаются)
#   web/dev.sh down    убрать стенд
#
set -euo pipefail
cd "$(dirname "$0")"
PKG=awg-manager
PORT=${PORT:-8443}                    # порт панели и на этом компьютере (Host проверяется вместе с портом)
srv() { docker exec -i vpnm-server bash -c "$1"; }

PANEL=awg-manager-panel                # веб-панель — отдельный пакет

install_deb() {
    (cd .. && build/build.sh awg amd64 >/dev/null && build/build.sh panel >/dev/null)
    deb=$(ls ../dist/${PKG}_*_amd64.deb | sort -V | tail -n 1)
    pdeb=$(ls ../dist/${PANEL}_*_all.deb | sort -V | tail -n 1)
    # стенд со старой сборкой (панель внутри awg-manager): настройки, логин и сертификат — пакету панели
    srv "if [ -f /opt/$PKG/panel/web.conf ] && [ ! -e /opt/$PANEL/panel ]; then
            systemctl disable --now $PKG-web.service $PKG-helper.socket >/dev/null 2>&1 || true
            mkdir -p /opt/$PANEL && cp -a /opt/$PKG/panel /opt/$PANEL/panel && rm -rf /opt/$PKG/panel
            sed -i 's|/opt/$PKG/panel/|/opt/$PANEL/panel/|g' /opt/$PANEL/panel/web.conf
            userdel $PKG-web >/dev/null 2>&1 || true
            rm -rf /etc/systemd/system/$PKG-web.service.d /etc/letsencrypt/renewal-hooks/deploy/$PKG-web
        fi"
    srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --reinstall /repo/dist/$(basename "$deb") /repo/dist/$(basename "$pdeb") >/dev/null 2>&1"
}

case "${1:-}" in
  up)
    docker rm -f vpnm-webproxy >/dev/null 2>&1 || true
    (cd ../tests && ./env.sh down && ./env.sh up debian:trixie && ./env.sh outbounds)
    srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq qrencode >/dev/null 2>&1"
    install_deb
    srv "$PKG setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint 172.30.0.10 --dns 1.1.1.1 --qr no >/dev/null"
    for c in alice bob carol; do srv "$PKG add $c >/dev/null"; done
    for n in 1 2 3; do srv "$PKG outbound add exit$n --conf /root/ob/ob$n.conf >/dev/null 2>&1"; done
    srv "$PKG config set probe_targets 172.31.0.20 >/dev/null; $PKG cascade on >/dev/null"
    # клиент alice подключён и даёт немного трафика: в панели видны «на связи» и счётчики
    srv "cat /opt/$PKG/clients/alice.conf" | grep -v '^DNS' \
        | docker exec -i vpnm-client1 bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf
            WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
    docker exec vpnm-client1 sh -c 'for i in 1 2 3; do curl -s -o /dev/null http://172.31.0.20:8000/bytes/3000000; done' || true
    srv "$PKG collect --force >/dev/null 2>&1 || true"
    # панель из интернета: HTTPS (самоподписанный), секретный путь; 127.0.0.1 — имя, под которым её откроет браузер
    srv "$PKG web public --port $PORT --host 127.0.0.1"
    docker rm -f vpnm-webproxy >/dev/null 2>&1 || true
    docker run -d --name vpnm-webproxy --network vpnm-wan -p 127.0.0.1:$PORT:$PORT alpine/socat \
        tcp-listen:$PORT,fork,reuseaddr tcp:172.30.0.10:$PORT >/dev/null
    ;;
  reload)
    install_deb
    srv "$PANEL"
    ;;
  down)
    docker rm -f vpnm-webproxy >/dev/null 2>&1 || true
    (cd ../tests && ./env.sh down)
    ;;
  *) echo "usage: $0 up | reload | down"; exit 1 ;;
esac
