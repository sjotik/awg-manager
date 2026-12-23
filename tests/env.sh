#!/bin/bash
# Test bed: ./env.sh up [SERVER_IMAGE] | down
#   network wan:  clients and server (server eth1, 172.22.0.10)
#   network inet: server (eth0, default route, 172.23.0.10) and the "internet" (172.23.0.20)
# Clients reach the "internet" only through the VPN, as in real life.
set -euo pipefail
cd "$(dirname "$0")"
case "$(docker info --format '{{.Architecture}}' 2>/dev/null)" in aarch64|arm64) ARCH=arm64 ;; *) ARCH=amd64 ;; esac
P=vpnt                       # own prefix: the manual test bed (vpnm-stand, vpnm-ob*) stays untouched
OB_KINDS=(awg awg wg)      # cascade exit servers: ob1, ob2 AmneziaWG, ob3 WireGuard
case "${1:-}" in
  up)
    BASE="${2:-debian:trixie}"
    tag="vpnm-server:$(echo "$BASE" | tr ':/' '--')"
    docker build -q --build-arg BASE="$BASE" -t "$tag" -f Dockerfile.server . >/dev/null
    docker build -q -t vpnm-client -f Dockerfile.client . >/dev/null
    docker network create --subnet 172.22.0.0/24 $P-wan >/dev/null
    docker network create --subnet 172.23.0.0/24 $P-inet >/dev/null
    docker run -d --name $P-internet --network $P-inet --ip 172.23.0.20 \
        -v "$PWD/internet.py:/internet.py:ro" vpnm-client python3 /internet.py >/dev/null
    docker run -d --name $P-server --hostname server --network $P-inet --ip 172.23.0.10 \
        --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock \
        -v "$PWD/..:/repo:ro" "$tag" >/dev/null
    docker network connect --ip 172.22.0.10 $P-wan $P-server
    for c in 1 2; do
      docker run -d --name $P-client$c --network $P-wan --ip 172.22.0.3$c --privileged \
          -v "$PWD/../build/out:/bins:ro" vpnm-client sleep infinity >/dev/null
      docker exec $P-client$c bash -c 'install -m755 /bins/awg-'"$ARCH"'/amneziawg-go /bins/awg-'"$ARCH"'/awg /bins/awg-'"$ARCH"'/awg-quick /usr/local/bin/ && mkdir -p /etc/amnezia/amneziawg /etc/wireguard'
    done
    for _ in $(seq 1 60); do grep -qE "running|degraded" <<< "$(docker exec "$P-server" systemctl is-system-running 2>/dev/null)" && break; sleep 1; done
    ;;
  outbounds)
    # cascade exit servers on inet next to the "internet": obN of kind OB_KINDS, address 172.23.0.(40+N);
    # their client configs go to the server as /root/ob/obN.conf
    docker exec $P-server mkdir -p -m 700 /root/ob
    for n in "${!OB_KINDS[@]}"; do
      n=$((n + 1)); c=$P-ob$n; ip=172.23.0.$((40 + n))
      docker rm -f $c >/dev/null 2>&1 || true
      docker run -d --name $c --hostname ob$n --network $P-inet --ip $ip \
          --cap-add NET_ADMIN --device /dev/net/tun --sysctl net.ipv4.ip_forward=1 \
          -v "$PWD/../build/out:/bins:ro" -v "$PWD/cascade:/cascade:ro" vpnm-client sleep infinity >/dev/null
      docker exec $c install -m755 /bins/awg-$ARCH/amneziawg-go /bins/awg-$ARCH/awg /bins/awg-$ARCH/awg-quick /usr/local/bin/
      conf=$(docker exec $c /cascade/outbound_server.sh "${OB_KINDS[n - 1]}" $((51820 + n)) 10.201.$n $ip)
      [[ -n $conf ]] || { echo "выход ob$n не поднялся" >&2; exit 1; }
      docker exec -i $P-server sh -c "umask 077; cat > /root/ob/ob$n.conf.tmp && mv /root/ob/ob$n.conf.tmp /root/ob/ob$n.conf" <<< "$conf"
    done
    ;;
  down)
    docker rm -f $P-server $P-client1 $P-client2 $P-internet >/dev/null 2>&1 || true
    for n in "${!OB_KINDS[@]}"; do docker rm -f $P-ob$((n + 1)) >/dev/null 2>&1 || true; done
    docker network rm $P-wan $P-inet >/dev/null 2>&1 || true
    ;;
  *) echo "usage: $0 up [image] | outbounds | down"; exit 1 ;;
esac
