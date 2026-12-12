#!/bin/bash
# Тестовый стенд: ./env.sh up [ОБРАЗ_СЕРВЕРА] | down
#   сеть wan:  клиенты и сервер (eth1 сервера, 172.30.0.10)
#   сеть inet: сервер (eth0, маршрут по умолчанию, 172.31.0.10) и «интернет» (172.31.0.20)
# Клиенты видят «интернет» только через VPN — как в жизни.
set -euo pipefail
cd "$(dirname "$0")"
case "$(docker info --format '{{.Architecture}}' 2>/dev/null)" in aarch64|arm64) ARCH=arm64 ;; *) ARCH=amd64 ;; esac
P=vpnm
case "${1:-}" in
  up)
    BASE="${2:-debian:trixie}"
    tag="vpnm-server:$(echo "$BASE" | tr ':/' '--')"
    docker build -q --build-arg BASE="$BASE" -t "$tag" -f Dockerfile.server . >/dev/null
    docker build -q -t vpnm-client -f Dockerfile.client . >/dev/null
    docker network create --subnet 172.30.0.0/24 $P-wan >/dev/null
    docker network create --subnet 172.31.0.0/24 $P-inet >/dev/null
    docker run -d --name $P-internet --network $P-inet --ip 172.31.0.20 \
        -v "$PWD/internet.py:/internet.py:ro" vpnm-client python3 /internet.py >/dev/null
    docker run -d --name $P-server --hostname server --network $P-inet --ip 172.31.0.10 \
        --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock \
        -v "$PWD/..:/repo:ro" "$tag" >/dev/null
    docker network connect --ip 172.30.0.10 $P-wan $P-server
    for c in 1 2; do
      docker run -d --name $P-client$c --network $P-wan --ip 172.30.0.3$c --privileged \
          -v "$PWD/../build/out:/bins:ro" vpnm-client sleep infinity >/dev/null
      docker exec $P-client$c bash -c 'install -m755 /bins/awg-'"$ARCH"'/amneziawg-go /bins/awg-'"$ARCH"'/awg /bins/awg-'"$ARCH"'/awg-quick /usr/local/bin/ && mkdir -p /etc/amnezia/amneziawg /etc/wireguard'
    done
    for _ in $(seq 1 60); do docker exec $P-server systemctl is-system-running 2>/dev/null | grep -qE "running|degraded" && break; sleep 1; done
    ;;
  down)
    docker rm -f $P-server $P-client1 $P-client2 $P-internet >/dev/null 2>&1 || true
    docker network rm $P-wan $P-inet >/dev/null 2>&1 || true
    ;;
  *) echo "usage: $0 up [image] | down"; exit 1 ;;
esac
