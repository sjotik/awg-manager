#!/bin/bash
#
# Web panel dev bed: an awg-manager server with clients and three cascade outbounds in Docker;
# the panel opens on this computer.
#   web/dev.sh up      start the bed, build and install packages, enable the panel (web public)
#   web/dev.sh reload  rebuild and reinstall (bed and data stay)
#   web/dev.sh down    remove the bed
#
set -euo pipefail
cd "$(dirname "$0")"
PKG=awg-manager
PORT=${PORT:-8443}                    # panel port, also on this computer (Host is checked with the port)
srv() { docker exec -i vpnt-server bash -c "$1"; }

PANEL=awg-manager-panel                # the web panel is a separate package

install_deb() {
    (cd .. && build/build.sh awg amd64 >/dev/null && build/build.sh panel >/dev/null)
    deb=$(ls ../dist/${PKG}_*_amd64.deb | sort -V | tail -n 1)
    pdeb=$(ls ../dist/${PANEL}_*_all.deb | sort -V | tail -n 1)
    # bed with an old build (panel inside awg-manager): settings, login and cert move to the panel package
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
    srv "$PKG setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint 172.22.0.10 --dns 1.1.1.1 --qr no >/dev/null"
    for c in alice bob carol; do srv "$PKG add $c >/dev/null"; done
    for n in 1 2 3; do srv "$PKG outbound add exit$n --conf /root/ob/ob$n.conf >/dev/null 2>&1"; done
    srv "$PKG config set probe_targets 172.23.0.20 >/dev/null; $PKG cascade on >/dev/null"
    # client alice is connected with some traffic: the panel shows online state and counters
    srv "cat /opt/$PKG/clients/alice.conf" | grep -v '^DNS' \
        | docker exec -i vpnt-client1 bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf
            WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
    docker exec vpnt-client1 sh -c 'for i in 1 2 3; do curl -s -o /dev/null http://172.23.0.20:8000/bytes/3000000; done' || true
    srv "$PKG collect --force >/dev/null 2>&1 || true"
    # public panel: HTTPS (self-signed), secret path; 127.0.0.1 is the name the browser uses
    srv "$PKG web public --port $PORT --host 127.0.0.1"
    docker rm -f vpnm-webproxy >/dev/null 2>&1 || true
    docker run -d --name vpnm-webproxy --network vpnt-wan -p "127.0.0.1:$PORT:$PORT" alpine/socat \
        "tcp-listen:$PORT,fork,reuseaddr" "tcp:172.22.0.10:$PORT" >/dev/null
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
