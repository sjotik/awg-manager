#!/bin/bash
#
# Exit server for the cascade bed, run inside an exit container.
#   outbound_server.sh awg|wg PORT SUBNET ADDRESS
#     SUBNET: first three octets of the tunnel /24 (10.201.1); ADDRESS: the exit's external Endpoint address
# Starts a wg/awg server with NAT out of eth0 and prints the client config for the cascade.
# AmneziaWG runs on amneziawg-go (no kernel module in containers), WireGuard only as a kernel module.
set -euo pipefail
umask 077
KIND="${1:-}" PORT="${2:-}" NET="${3:-}" EP="${4:-}"
[[ $KIND =~ ^(awg|wg)$ && $PORT =~ ^[0-9]{1,5}$ && $NET =~ ^[0-9]{1,3}(\.[0-9]{1,3}){2}$ && $EP =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] \
    || { echo "outbound_server.sh awg|wg ПОРТ ПОДСЕТЬ(10.201.1) АДРЕС" >&2; exit 2; }
if [[ $KIND == awg ]]; then
    Q=awg-quick; T=awg; IF=awg0; DIR=/etc/amnezia/amneziawg
    export WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go
    OBF=$'Jc = 4\nJmin = 40\nJmax = 70\nS1 = 52\nS2 = 117\nH1 = 1311871202\nH2 = 2071425467\nH3 = 893458851\nH4 = 1749239306'
else
    Q=wg-quick; T=wg; IF=wg0; DIR=/etc/wireguard; OBF=""
fi
mkdir -p "$DIR"
srv_key=$($T genkey); srv_pub=$($T pubkey <<< "$srv_key")
cli_key=$($T genkey); cli_pub=$($T pubkey <<< "$cli_key")
cat > "$DIR/$IF.conf" <<EOF
[Interface]
PrivateKey = $srv_key
Address = $NET.1/24
ListenPort = $PORT
$OBF
PostUp = nft add table ip obnat; nft add chain ip obnat post '{ type nat hook postrouting priority srcnat; }'; nft add rule ip obnat post oifname eth0 masquerade
PostDown = nft delete table ip obnat

[Peer]
PublicKey = $cli_pub
AllowedIPs = $NET.2/32
EOF
$Q up "$IF" >/dev/null
cat <<EOF
[Interface]
PrivateKey = $cli_key
Address = $NET.2/32
$OBF

[Peer]
PublicKey = $srv_pub
Endpoint = $EP:$PORT
AllowedIPs = 0.0.0.0/0
PersistentKeepalive = 25
EOF
