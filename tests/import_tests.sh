#!/bin/bash
#
# import and import --rollback: taking over an existing installation.
#   tests/import_tests.sh awg|wg [image]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

PROTO="${1:-awg}"
BASE="${2:-debian:trixie}"
PKG="$PROTO-manager"
ROOT="/opt/$PKG"
CLIENTS="$ROOT/clients/clients.csv"
SRV_IP=172.22.0.10
SRV_OUT=172.23.0.10
NET_IP=172.23.0.20
if [[ $PROTO == awg ]]; then LDIR=/etc/amnezia/amneziawg; LIFACE=awg9; TOOL=awg; else LDIR=/etc/wireguard; LIFACE=wg9; TOOL=wg; fi
LCONF="$LDIR/$LIFACE.conf"
LUNIT="$PROTO-quick@$LIFACE"
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }
srv()  { docker exec -i vpnt-server bash -c "$1"; }
M()    { docker exec -i vpnt-server "$PKG" "$@"; }
via_vpn_ip() { docker exec vpnt-client1 curl -s -m 8 "http://$NET_IP:8000/ip"; }
wait_vpn() {   # after switching units the client needs time for a new handshake
    for _ in $(seq 1 15); do [[ "$(via_vpn_ip)" == "$SRV_OUT" ]] && break; sleep 2; done
    via_vpn_ip
}

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT

# ---------- foreign installation ----------
section "Подготовка: существующая установка $LUNIT"
srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq nftables iproute2 python3 >/dev/null 2>&1"
if [[ $PROTO == awg ]]; then
    srv "install -m755 /repo/build/out/awg-$ARCH/awg /repo/build/out/awg-$ARCH/awg-quick /usr/bin/ && install -m755 /repo/build/out/awg-$ARCH/amneziawg-go /usr/local/bin/ && mkdir -p $LDIR
cat > /etc/systemd/system/awg-quick@.service <<'EOF'
[Unit]
Description=AmneziaWG via awg-quick for %I
After=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
Environment=WG_QUICK_USERSPACE_IMPLEMENTATION=/usr/local/bin/amneziawg-go
Environment=WG_SUDO=1
ExecStart=/usr/bin/awg-quick up %i
ExecStop=/usr/bin/awg-quick down %i
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload"
else
    srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq wireguard-tools >/dev/null 2>&1"
fi
key()  { srv "$TOOL genkey"; }
pub()  { docker exec -i vpnt-server bash -c "$TOOL pubkey" <<< "$1"; }
SK=$(key); SP=$(pub "$SK")
AK=$(key); AP=$(pub "$AK")                # client A: no name, with PSK
BK=$(key); BP=$(pub "$BK")                # client B: name in a comment, IPv4 + IPv6
RK=$(key); RP=$(pub "$RK")                # router with a subnet behind it
PSK=$(srv "$TOOL genpsk")
OBF=""; [[ $PROTO == awg ]] && OBF=$'Jc = 3\nJmin = 50\nJmax = 1000\nS1 = 33\nS2 = 77\nH1 = 1111111\nH2 = 2222222\nH3 = 3333333\nH4 = 4444444\nS3 = 21\nS4 = 13'
srv "cat > $LCONF" <<EOF
[Interface]
Address = 10.20.0.1/24, fd20::1/64
ListenPort = 51777
PrivateKey = $SK
SaveConfig = true
$OBF
PostUp = nft add table ip legacy-nat; nft add chain ip legacy-nat post { type nat hook postrouting priority 100 \; }; nft add rule ip legacy-nat post ip saddr 10.20.0.0/24 oifname "eth0" masquerade
PostDown = nft delete table ip legacy-nat

[Peer]
PublicKey = $AP
PresharedKey = $PSK
AllowedIPs = 10.20.0.2/32
### Client bob
[Peer]
# bob
PublicKey = $BP
AllowedIPs = 10.20.0.3/32, fd20::3/128

[Peer]
# office-router
PublicKey = $RP
AllowedIPs = 10.20.0.4/32, 192.168.50.0/24
EOF
srv "chmod 600 $LCONF; ufw --force enable >/dev/null; ufw allow 51777/udp comment legacy >/dev/null; ufw route allow in on $LIFACE out on eth0 >/dev/null; sysctl -qw net.ipv4.ip_forward=1; systemctl enable --now $LUNIT >/dev/null 2>&1"
eq "$(srv "systemctl is-active $LUNIT")" active "штатная служба работает"
cat_client() {  # client A config for the foreign installation
    printf '[Interface]\nPrivateKey = %s\nAddress = 10.20.0.2/32\n%s\n\n[Peer]\nPublicKey = %s\nPresharedKey = %s\nEndpoint = %s:51777\nAllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25\n' "$AK" "$OBF" "$SP" "$PSK" "$SRV_IP"
}
if [[ $PROTO == awg ]]; then
    cat_client | docker exec -i vpnt-client1 bash -c 'cat > /etc/amnezia/amneziawg/awg0.conf; chmod 600 /etc/amnezia/amneziawg/awg0.conf; WG_QUICK_USERSPACE_IMPLEMENTATION=amneziawg-go WG_SUDO=1 awg-quick up awg0 >/dev/null 2>&1'
else
    cat_client | docker exec -i vpnt-client1 bash -c 'cat > /etc/wireguard/wg0.conf; chmod 600 /etc/wireguard/wg0.conf; wg-quick up wg0 >/dev/null 2>&1'
fi
eq "$(via_vpn_ip)" "$SRV_OUT" "клиент A работает через чужую установку"
LMD5=$(srv "md5sum $LCONF")

# ---------- setup conflict ----------
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"
section "setup при работающей штатной службе — отказ с подсказкой import"
# A stock unit of another interface does not matter; test the conflict on the manager's interface
out=$(srv "ip link add ${PROTO}0 type dummy 2>/dev/null || true; $PKG setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no 2>&1; ip link del ${PROTO}0 2>/dev/null || true"); rc=$?
check "интерфейс ${PROTO}0 занят: отказ и подсказка import" bash -c "grep -q 'import' <<< \"\$1\" && ! docker exec vpnt-server test -s $ROOT/etc/${PROTO}0.conf" _ "$out"

section "Отказ при другой панели"
srv "nohup bash -c 'exec -a /opt/WGDashboard/src/dashboard.py sleep 60' >/dev/null 2>&1 &"; sleep 1
out=$(M import -y 2>&1); rc=$?
check "WGDashboard запущен: отказ" bash -c "(( $rc == 1 )) && grep -q 'WGDashboard' <<< \"\$1\"" _ "$out"
srv "pkill -f 'WGDashboard/src/dashboard.py' || true"

section "import"
srv "printf '%s\n' '# ключ,имя' '$AP,phone-a' > /root/names.csv"
out=$(M import --lang ru --names /root/names.csv 2>&1); rc=$?
eq "$rc" 0 "import прошёл"
printf '%s\n' "$out" | sed 's/^/       /'
check "предупреждение про SaveConfig" bash -c "grep -q 'SaveConfig' <<< \"\$1\"" _ "$out"
eq "$(srv "systemctl is-active $PKG@$LIFACE.service")/$(srv "systemctl is-active $LUNIT")/$(srv "systemctl is-enabled $LUNIT")" "active/inactive/disabled" "служба менеджера работает, штатная остановлена и отключена"
eq "$(srv "md5sum $LCONF")" "$LMD5" "исходный конфиг в $LDIR не тронут"
eq "$(wait_vpn)" "$SRV_OUT" "клиент A работает после переключения, без перенастройки"
eq "$(srv "tail -n +2 $CLIENTS | cut -d, -f1 | sort | tr '\n' ' '")" "bob office-router phone-a " "имена: из файла, из комментариев"
eq "$(srv "awk -F, '\$1==\"phone-a\"{print \$4}' $CLIENTS")" "$PSK" "PresharedKey перенесён"
eq "$(srv "awk -F, '\$1==\"bob\"{print \$5}' $CLIENTS")" "10.20.0.3/32 fd20::3/128" "IPv4 + IPv6 перенесены"
eq "$(srv "awk -F, '\$1==\"office-router\"{print \$5}' $CLIENTS")" "10.20.0.4/32 192.168.50.0/24" "подсеть роутера перенесена"
check "имя интерфейса сохранено: служба $PKG@$LIFACE, интерфейс $LIFACE поднят" srv "systemctl is-active --quiet $PKG@$LIFACE.service && ip link show $LIFACE >/dev/null"
check "SaveConfig в конфиге менеджера нет, PostUp сохранён" srv "! grep -qi SaveConfig $ROOT/etc/$LIFACE.conf && grep -q legacy-nat $ROOT/etc/$LIFACE.conf"
check "источник imported, приватных ключей нет" srv "awk -F, 'NR>1 && (\$7!=\"imported\" || \$2!=\"\"){exit 1}' $CLIENTS"
check "ufw: чужие правила на месте, своих не добавлено" srv "ufw status | grep -q '51777/udp.*legacy' && ! ufw status | grep -q '# $PKG'"
check "резервная копия исходного каталога" srv "ls $ROOT/backup/import-*.tar.gz >/dev/null"
[[ $PROTO == awg ]] && eq "$(srv "grep -E '^(jc|h4)=' $ROOT/etc/server | tr '\n' ' '")" "jc=3 h4=4444444 " "параметры обфускации взяты из конфига"

section "Работа с подхваченными клиентами"
out=$(M show phone-a 2>&1); rc=$?
check "show подхваченного: нет ключа, подсказка reissue" bash -c "(( $rc == 1 )) && grep -q 'reissue' <<< \"\$1\"" _ "$out"
out=$(M list 2>&1)
check "list показывает подхваченных с источником «подхвачен»" bash -c "grep -qE '^phone-a .* подхвачен( |\$)' <<< \"\$1\" && grep -qE '^office-router .* подхвачен( |\$)' <<< \"\$1\"" _ "$out"
M add newbie >/dev/null 2>&1
eq "$(srv "awk -F, '\$1==\"newbie\"{print \$5}' $CLIENTS")" "10.20.0.5/32" "новый клиент получил свободный адрес подсети"
check "конфиг нового клиента: Endpoint и обфускация сервера" srv "grep -q ':51777\$' $ROOT/clients/newbie.conf"
[[ $PROTO == awg ]] && check "конфиг нового клиента: S3/S4 (AmneziaWG 2.0) взяты с сервера" srv "grep -qx 'S3 = 21' $ROOT/clients/newbie.conf && grep -qx 'S4 = 13' $ROOT/clients/newbie.conf && grep -qx 'H4 = 4444444' $ROOT/clients/newbie.conf"
M rename bob bobby >/dev/null 2>&1
check "rename подхваченного" srv "grep -q '^bobby,' $CLIENTS"
M reissue office-router -y >/dev/null 2>&1
check "reissue подхваченного: появился приватный ключ и конфиг" srv "[[ -n \$(awk -F, '\$1==\"office-router\"{print \$2}' $CLIENTS) && -f $ROOT/clients/office-router.conf ]]"
eq "$(wait_vpn)" "$SRV_OUT" "клиент A по-прежнему работает"

section "Повторный import — отказ"
M import -y >/dev/null 2>&1; eq "$?" 1 "уже под управлением: код 1"

section "import --rollback"
out=$(M import --rollback --lang ru 2>&1); rc=$?
eq "$rc" 0 "откат"
eq "$(srv "systemctl is-active $LUNIT")/$(srv "systemctl is-enabled $LUNIT")/$(srv "systemctl is-active $PKG@$LIFACE.service")" "active/enabled/inactive" "штатная служба вернулась, менеджер остановлен"
for _ in $(seq 1 10); do [[ "$(via_vpn_ip)" == "$SRV_OUT" ]] && break; sleep 2; done
eq "$(via_vpn_ip)" "$SRV_OUT" "клиент A работает через штатную службу"
out=$(M list 2>&1); rc=$?
eq "$rc" 3 "менеджер снова «не настроен»"
check "состояние менеджера сохранено в backup" srv "ls -d $ROOT/backup/after-rollback-*/clients >/dev/null"
M import --rollback >/dev/null 2>&1; eq "$?" 1 "повторный откат: нечего откатывать"

section "Несколько конфигов"
srv "cp $LCONF $LDIR/${PROTO}8.conf"
out=$(M import -y 2>&1); rc=$?
check "без --conf при нескольких: код 2 и подсказка" bash -c "(( $rc == 2 )) && grep -q -- '--conf' <<< \"\$1\"" _ "$out"
srv "rm $LDIR/${PROTO}8.conf"

# ======================================================================
printf '\n\033[1mИтого import (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
