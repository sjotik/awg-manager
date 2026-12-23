#!/bin/bash
#
# AmneziaWG kernel module in a real VM (own kernel, the module loads): DKMS build, VPN on the module,
# reboot, kernel upgrade with rebuild, fallback to amneziawg-go, engine switch, package removal.
#   tests/vm/kmod_vm_tests.sh [image.qcow2]          in a VM (QEMU in Docker)
#   KMOD_TARGET=host tests/vm/kmod_vm_tests.sh       on this machine via sudo (a GitHub runner is itself
#                                                    a VM); no reboots
# The client lives in a network namespace of the same machine (veth), so no second VM is needed.
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1
IMG="${1:-$PWD/cache/debian-13-genericcloud-amd64.qcow2}"
PKG=awg-manager
ROOT=/opt/$PKG
DMS=awg-manager-amneziawg
TARGET="${KMOD_TARGET:-vm}"
ARCH=amd64; [[ $TARGET == host ]] && ARCH=$(dpkg --print-architecture)
DEB=$(ls ../../dist/${PKG}_*_"$ARCH".deb 2>/dev/null | sort -V | tail -n 1)
[[ -n "$DEB" ]] || { echo "нет пакета в dist/: build/build.sh awg $ARCH"; exit 1; }

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s [%s]\033[0m\n' "$1" "$(date +%H:%M:%S)"; }
if [[ $TARGET == host ]]; then
    vm() { sudo bash -c "$1"; }
    IMG="$(. /etc/os-release; echo "$ID-$VERSION_ID") $(uname -r)"
else
    vm() { ./vm.sh ssh "$1"; }
fi
kind() { vm "ip -d link show awg0 2>/dev/null | grep -qw amneziawg && echo kernel || { ip link show awg0 >/dev/null 2>&1 && echo userspace || echo none; }"; }

if [[ $TARGET == vm ]]; then
    ./vm.sh down; ./vm.sh up "$IMG" || { echo "ВМ не поднялась"; exit 1; }
    [[ -n "${KEEP:-}" ]] || trap './vm.sh down' EXIT
    # shellcheck disable=SC2094  # reads the local file, writes a remote one
    vm "cat > /root/$(basename "$DEB")" < "$DEB"
else
    sudo cp "$DEB" /root/
fi
vm "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq /root/$(basename "$DEB") python3 curl >/dev/null 2>&1"
KMV=$(vm "sed -n 's/^PACKAGE_VERSION=\"\\?\\([^\"]*\\)\"\\?\$/\\1/p' $ROOT/kmod/dkms.conf")      # module source version from the package

# client in namespace cli: veth 10.200.0.2 → server 10.200.0.1
vm 'cat > /root/netns.sh <<EOF
ip netns add cli 2>/dev/null
ip link add veth0 type veth peer name veth1 2>/dev/null && ip link set veth1 netns cli
ip addr add 10.200.0.1/24 dev veth0 2>/dev/null; ip link set veth0 up
ip netns exec cli ip addr add 10.200.0.2/24 dev veth1 2>/dev/null
ip netns exec cli ip link set veth1 up; ip netns exec cli ip link set lo up
EOF
sh /root/netns.sh'
WAN=$(vm "ip route show default | awk '{print \$5; exit}'")
client_up() {   # $1: client name
    vm "ip netns exec cli $ROOT/bin/awg-quick down /root/c.conf >/dev/null 2>&1; grep -v '^DNS' $ROOT/clients/$1.conf > /root/c.conf; chmod 600 /root/c.conf
        ip netns exec cli env PATH=$ROOT/bin:\$PATH WG_QUICK_USERSPACE_IMPLEMENTATION=$ROOT/bin/amneziawg-go WG_SUDO=1 $ROOT/bin/awg-quick up /root/c.conf >/dev/null 2>&1"
}
tunnel_ok() { vm "ip netns exec cli ping -c 3 -W 3 -q 10.66.66.1 >/dev/null 2>&1"; }

# ======================================================================
section "setup с модулем ядра: проверка, пакеты, сборка, загрузка"
KV0=$(vm "uname -r")
out=$(vm "$PKG setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface $WAN --endpoint 10.200.0.1 --dns 1.1.1.1 --qr no --engine kernel 2>&1"); rc=$?
eq "$rc" 0 "setup --engine kernel"
check "поставлены dkms и заголовки ядра $KV0" vm "dpkg -l dkms linux-headers-$KV0 | grep -c ^ii | grep -qx 2"
check "поставлен метапакет заголовков (для новых ядер)" vm "dpkg -l 'linux-headers-*' | awk '/^ii/ {print \$2}' | grep -vqE '^linux-headers-[0-9]|-common\$' "
check "поставлен компилятор той же версии, что собирала ядро" vm "v=\$(grep -o 'gcc-[0-9]*' /proc/version | head -1); dpkg -l \$v | grep -q ^ii"
check "модуль собран и установлен через DKMS" vm "dkms status -m $DMS -k $KV0 | grep -q installed"
check "модуль загружен" vm "test -d /sys/module/amneziawg"
eq "$(kind)" kernel "awg0 работает на модуле ядра"
out=$(vm "$PKG status")
check "status: «модуль ядра», версия, ядро" has "$out" "Движок .*модуль ядра: amneziawg $KMV (DKMS), ядро $KV0"

section "VPN через модуль ядра"
vm "$PKG add alice >/dev/null 2>&1"
client_up alice
check "клиент видит сервер 10.66.66.1 через туннель" tunnel_ok
# </dev/null and setsid: otherwise ssh waits for the background process
vm "mkdir -p /root/www && head -c 20971520 /dev/urandom > /root/www/blob; cd /root/www; (setsid nohup python3 -m http.server 8080 --bind 10.66.66.1 </dev/null >/dev/null 2>&1 &)"
sleep 2
got=$(vm "ip netns exec cli curl -s -m 120 -o /dev/null -w '%{size_download} %{speed_download}' http://10.66.66.1:8080/blob")
eq "${got%% *}" 20971520 "скачано 20 MiB через туннель (скорость ${got#* } Б/с)"
check "у пира есть рукопожатие и трафик" vm "$ROOT/bin/awg show awg0 transfer | awk '{s+=\$2+\$3} END {exit !(s > 20000000)}'"

sh_netns() { vm "sh /root/netns.sh"; }
reboot_into() {   # $1: kernel (optional); the menu entry name comes from grub.cfg (Debian and Ubuntu differ)
    [[ -n "${1:-}" ]] && vm "sub=\$(grep -m1 '^submenu ' /boot/grub/grub.cfg | cut -d\"'\" -f2)
        ent=\$(grep -F \"with Linux $1'\" /boot/grub/grub.cfg | grep -m1 'menuentry ' | cut -d\"'\" -f2)
        grub-reboot \"\$sub>\$ent\""
    ./vm.sh reboot || bad "ВМ после перезагрузки не ответила"
    sh_netns
}

# ======================================================================
if [[ $TARGET == vm ]]; then
section "Перезагрузка: служба поднимается на модуле"
reboot_into
eq "$(vm "systemctl is-active $PKG@awg0.service")" active "служба активна после перезагрузки"
eq "$(kind)" kernel "после перезагрузки — модуль ядра"
client_up alice
check "клиент снова подключается" tunnel_ok
fi

# ======================================================================
section "Новое ядро: DKMS сам собирает модуль для него"
# another kernel flavour (generic instead of cloud, HWE on Ubuntu), like a kernel upgrade
if vm "grep -q '^ID=ubuntu' /etc/os-release"; then
    UVER=$(vm ". /etc/os-release; echo \$VERSION_ID")
    NEWK="linux-image-generic-hwe-$UVER linux-headers-generic-hwe-$UVER"
else NEWK="linux-image-$ARCH linux-headers-$ARCH"; fi
before=$(vm "ls /lib/modules")
out=$(vm "DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends $NEWK 2>&1"); rc=$?
eq "$rc" 0 "установка нового ядра ($NEWK)"
KV1=$(vm "ls /lib/modules" | grep -vxF -f <(echo "$before") | sort -V | tail -n 1)
check "новое ядро: ${KV1:-нет}" test -n "$KV1"
check "модуль собран для нового ядра без участия awg-manager" vm "[ -n '$KV1' ] && dkms status -m $DMS -k $KV1 | grep -q installed"
if [[ $TARGET == vm ]]; then
    # Ubuntu's grub.d overrides /etc/default/grub, so our file goes last
    vm "echo GRUB_DEFAULT=saved > /etc/default/grub.d/99-vpnm-test.cfg 2>/dev/null || sed -i 's/^GRUB_DEFAULT=.*/GRUB_DEFAULT=saved/' /etc/default/grub; update-grub >/dev/null 2>&1"
    reboot_into "$KV1"
    eq "$(vm "uname -r")" "$KV1" "загрузилось новое ядро"
    eq "$(vm "systemctl is-active $PKG@awg0.service")" active "служба активна"
    eq "$(kind)" kernel "на новом ядре — модуль ядра"
    client_up alice
    check "VPN работает на новом ядре" tunnel_ok
fi

# ======================================================================
section "Модуля для работающего ядра нет: VPN сам переходит на amneziawg-go"
KV=$(vm "uname -r")
vm "systemctl stop $PKG@awg0.service; modprobe -r amneziawg; dkms uninstall -m $DMS -v $KMV -k $KV >/dev/null 2>&1
    dkms unbuild -m $DMS -v $KMV -k $KV >/dev/null 2>&1; depmod -a; systemctl start $PKG@awg0.service"
eq "$(vm "systemctl is-active $PKG@awg0.service")" active "служба активна без модуля"
eq "$(kind)" userspace "работает amneziawg-go"
client_up alice
check "VPN работает на amneziawg-go" tunnel_ok
out=$(vm "$PKG status")
check "status предупреждает: модуль не собран для ядра" has "$out" "выбран модуль ядра, но для ядра $KV модуль не собран"
out=$(vm "$PKG engine kernel -y 2>&1"); rc=$?
eq "$rc" 0 "engine kernel: пересборка"
eq "$(kind)" kernel "снова модуль ядра"
client_up alice
check "VPN работает" tunnel_ok

# ======================================================================
section "Переключение движка"
out=$(vm "$PKG engine userspace -y 2>&1"); rc=$?
eq "$rc" 0 "engine userspace"
eq "$(kind)" userspace "работает amneziawg-go"
check "модуль выгружен и убран из DKMS" vm "! test -d /sys/module/amneziawg && ! dkms status -m $DMS | grep -q ."
check "подсказка про оставленные пакеты" has "$out" "apt purge dkms"
client_up alice
check "VPN работает на userspace" tunnel_ok
out=$(vm "$PKG engine kernel -y 2>&1"); rc=$?
eq "$rc" 0 "engine kernel: снова на модуль"
eq "$(kind)" kernel "модуль ядра"
check "сборка без установки пакетов (уже стоят)" bash -c "! grep -q 'Установка пакетов' <<< \"\$1\"" _ "$out"

# ======================================================================
section "Пакет: remove и повторная установка с данными"
vm "DEBIAN_FRONTEND=noninteractive apt-get remove -y -qq $PKG >/dev/null 2>&1"
check "remove: модуль выгружен и убран из DKMS" vm "! test -d /sys/module/amneziawg && ! dkms status -m $DMS | grep -q ."
check "remove: интерфейса нет" vm "! ip link show awg0 >/dev/null 2>&1"
out=$(vm "DEBIAN_FRONTEND=noninteractive apt-get install -y -q /root/$(basename "$DEB") 2>&1")
check "повторная установка: модуль собран заново" vm "dkms status -m $DMS -k \$(uname -r) | grep -q installed"
eq "$(kind)" kernel "служба поднята на модуле ядра"
client_up alice
check "клиент работает без перенастройки" tunnel_ok
vm "DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq $PKG >/dev/null 2>&1"
check "purge: модуля и /opt нет" vm "! dkms status -m $DMS | grep -q . && ! test -e $ROOT && ! test -d /sys/module/amneziawg"

# ======================================================================
printf '\n\033[1mИтого модуль ядра (%s): %d прошло, %d не прошло\033[0m\n' "$(basename "$IMG")" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
