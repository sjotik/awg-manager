#!/bin/bash
#
# Тесты модуля ядра awg-manager в контейнере: отказ в контейнере и вся работа с DKMS
# (сборка, обновление пакета, удаление). Загрузить модуль в контейнере нельзя — это проверяют
# тесты в виртуальной машине (tests/vm/kmod_vm_tests.sh).
#   tests/kmod_tests.sh [образ]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

export PROTO=awg   # для common.sh
BASE="${1:-debian:trixie}"
PKG="awg-manager"
ROOT="/opt/$PKG"
IFACE=awg0
SRV_IP=172.30.0.10
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
has()  { grep -q -- "$2" <<< "$1"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }
srv()  { docker exec -i vpnm-server bash -c "$1"; }
jget() { python3 -c "import sys, json; d=json.load(sys.stdin); print(eval(sys.argv[1]))" "$1"; }

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT
srv "apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"
# версии — из самого пакета, не из теста: пакета и исходников модуля; «новее» — от них же
PV=$(srv "dpkg-query -W -f='\${Version}' $PKG")
KMV=$(srv "sed -n 's/^PACKAGE_VERSION=\"\\?\\([^\"]*\\)\"\\?\$/\\1/p' $ROOT/kmod/dkms.conf")
KMV1=$KMV.1; KMV2=$KMV.2
check "версии пакета ($PV) и исходников модуля (${KMV:-?}) прочитаны из пакета" bash -c "[[ -n '$PV' && '$KMV' =~ ^[0-9]+(\.[0-9]+)+\$ ]]"
SETUP="--lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no"

# ======================================================================
section "В контейнере модуль ядра недоступен"
out=$(printf '1\n' | docker exec -i vpnm-server bash -c "$PKG setup $SETUP 2>&1"); rc=$?
check "пункт 1 помечен недоступным с причиной" has "$out" "модуль ядра.*недоступно"
check "причина — контейнер" has "$out" "сервер — контейнер (docker)"
check "выбор недоступного пункта отклонён" bash -c "(( $rc != 0 )) && grep -q 'Выберите 1, 2 или 3' <<< \"\$1\"" _ "$out"
out=$(printf '\n' | docker exec -i vpnm-server bash -c "$PKG setup $SETUP 2>&1"); rc=$?
eq "$rc" 0 "Enter — по умолчанию userspace, раз модуль недоступен"
eq "$(srv "grep ^engine= $ROOT/etc/server")" "engine=userspace" "выбран userspace"
out=$(srv "$PKG engine kernel -y 2>&1"); rc=$?
eq "$rc" 1 "engine kernel: отказ, код 1"
check "engine kernel: причина в сообщении" has "$out" "контейнер"
out=$(srv "$PKG setup -y --force $SETUP --engine kernel 2>&1"); rc=$?
eq "$rc" 0 "setup --engine kernel в контейнере не падает"
check "setup --engine kernel: предупреждение и userspace" bash -c "grep -q 'модуль ядра не используется' <<< \"\$1\" && docker exec vpnm-server grep -qx engine=userspace $ROOT/etc/server" _ "$out"
eq "$(srv "$PKG status --json" | jget 'd["status"]["engine"], d["status"]["kmod"]["bundled"]')" "('userspace', '$KMV')" "status --json: userspace, версия исходников в пакете"
check "в пакете исходники и dkms.conf со своим именем" srv "grep -qx 'PACKAGE_NAME=\"awg-manager-amneziawg\"' $ROOT/kmod/dkms.conf && test -f $ROOT/kmod/main.c && test -f $ROOT/kmod/COPYING"

# ======================================================================
section "Сборка через DKMS (без загрузки: ядро контейнера чужое)"
case "$ARCH:$BASE" in
    *:ubuntu*) HDR=linux-headers-generic ;;
    arm64:*)   HDR=linux-headers-arm64 ;;
    *)         HDR=linux-headers-amd64 ;;
esac
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends $HDR >/dev/null 2>&1"
KV=$(srv "ls /lib/modules | sort -V | tail -n 1")
check "заголовки ядра для сборки: $KV" test -n "$KV"
HOOK="VPNM_KMOD_ALLOW_CONTAINER=1 VPNM_KMOD_NO_LOAD=1 VPNM_KMOD_KERNEL=$KV"
out=$(srv "env $HOOK $PKG engine kernel -y 2>&1"); rc=$?
eq "$rc" 0 "engine kernel: сборка прошла"
check "сообщает, какие пакеты ставит" has "$out" "Будут установлены пакеты для сборки.*dkms"
check "dkms: модуль собран и установлен для $KV" srv "dkms status -m awg-manager-amneziawg -k $KV | grep -q installed"
check "файл модуля amneziawg.ko на месте" srv "find /lib/modules/$KV -name 'amneziawg.ko*' | grep -q ."
check "исходники скопированы в /usr/src" srv "test -f /usr/src/awg-manager-amneziawg-$KMV/dkms.conf"
eq "$(srv "grep ^engine= $ROOT/etc/server")" "engine=kernel" "выбор записан: kernel"
out=$(srv "env VPNM_KMOD_KERNEL=$KV $PKG status 2>&1")
check "status: выбран модуль, но работает userspace — предупреждение" has "$out" "выбран модуль ядра, но модуль не загружен"
eq "$(srv "env VPNM_KMOD_KERNEL=$KV $PKG engine --json" | jget 'd["engine"]["engine_configured"], d["engine"]["kmod"]["version"], d["engine"]["kmod"]["built_for_kernel"]')" \
   "('kernel', '$KMV', True)" "engine --json: состояние модуля"
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "служба работает (на amneziawg-go)"

# ======================================================================
section "Пакет: переустановка, обновление с новой версией модуля"
out=$(srv "env $HOOK DEBIAN_FRONTEND=noninteractive apt-get install -y -q --reinstall $DEB_IN 2>&1")
check "переустановка той же версии: модуль не пересобирается" bash -c "! grep -q 'Сборка модуля' <<< \"\$1\" && docker exec vpnm-server dkms status -m awg-manager-amneziawg -k $KV | grep -q installed" _ "$out"
# пакет заведомо новее текущего, с исходниками модуля новой версии
srv "rm -rf /tmp/up && dpkg-deb -R $DEB_IN /tmp/up && sed -i 's/^Version: .*/Version: $PV+up1/' /tmp/up/DEBIAN/control \
     && sed -i 's/^PACKAGE_VERSION=.*/PACKAGE_VERSION=\"$KMV1\"/' /tmp/up/opt/$PKG/kmod/dkms.conf \
     && dpkg-deb -b /tmp/up /tmp/awg-up.deb >/dev/null"
t0=$(srv "systemctl show -p ActiveEnterTimestampMonotonic --value $PKG@$IFACE.service")
out=$(srv "env $HOOK DEBIAN_FRONTEND=noninteractive apt-get install -y -q /tmp/awg-up.deb 2>&1"); rc=$?
eq "$rc" 0 "обновление пакета"
check "обновление: собрана новая версия модуля, подсказка про restart" has "$out" "Собрана новая версия модуля ядра ($KMV1)"
eq "$(srv "dkms status -m awg-manager-amneziawg | sed 's/,.*//'")" "awg-manager-amneziawg/$KMV1" "в DKMS только новая версия"
check "исходники старой версии убраны" srv "! test -e /usr/src/awg-manager-amneziawg-$KMV && test -d /usr/src/awg-manager-amneziawg-$KMV1"
eq "$(srv "systemctl show -p ActiveEnterTimestampMonotonic --value $PKG@$IFACE.service")" "$t0" "VPN при обновлении не перезапускался"

# ======================================================================
section "Обновление, при котором новая версия не собирается: старый модуль остаётся"
srv "rm -rf /tmp/up2 && dpkg-deb -R /tmp/awg-up.deb /tmp/up2 && sed -i 's/^Version: .*/Version: $PV+up2/' /tmp/up2/DEBIAN/control \
     && sed -i 's/^PACKAGE_VERSION=.*/PACKAGE_VERSION=\"$KMV2\"/' /tmp/up2/opt/$PKG/kmod/dkms.conf \
     && echo '#error broken' >> /tmp/up2/opt/$PKG/kmod/main.c && dpkg-deb -b /tmp/up2 /tmp/awg-up2.deb >/dev/null"
out=$(srv "env $HOOK DEBIAN_FRONTEND=noninteractive apt-get install -y -q /tmp/awg-up2.deb 2>&1"); rc=$?
eq "$rc" 0 "обновление пакета не падает из-за модуля"
check "сообщение: новая версия не собралась, работает прежняя" has "$out" "новая версия модуля ядра ($KMV2) не собралась, работает прежняя ($KMV1)"
eq "$(srv "dkms status -m awg-manager-amneziawg -k $KV | sed 's/,.*//'")" "awg-manager-amneziawg/$KMV1" "рабочая версия модуля осталась"
check "журнал сборки сохранён в /root" srv "test -s /root/awg-manager-amneziawg-make.log"
srv "env $HOOK DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --allow-downgrades /tmp/awg-up.deb >/dev/null 2>&1"

# ======================================================================
section "Удаление пакета и возврат с данными"
out=$(srv "DEBIAN_FRONTEND=noninteractive apt-get remove -y -q $PKG 2>&1")
check "apt remove: модуль убран из DKMS" srv "! dkms status -m awg-manager-amneziawg | grep -q ."
check "apt remove: исходники в /usr/src убраны" srv "! ls /usr/src | grep -q awg-manager-amneziawg"
check "apt remove: dkms и заголовки остались" srv "dpkg-query -W -f='\${Status}' dkms | grep -q 'install ok installed'"
out=$(srv "env $HOOK DEBIAN_FRONTEND=noninteractive apt-get install -y -q /tmp/awg-up.deb 2>&1")
check "установка с данными: модуль собран заново без apt" bash -c "docker exec vpnm-server dkms status -m awg-manager-amneziawg -k $KV | grep -q installed" _
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "служба поднята"
out=$(srv "DEBIAN_FRONTEND=noninteractive apt-get remove -y -q $PKG 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -q /tmp/awg-up.deb 2>&1")
check "без хуков (как в контейнере на самом деле): подсказка вернуть модуль" has "$out" "Вернуть модуль: awg-manager engine kernel"
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "служба поднята на amneziawg-go"

# ======================================================================
section "Переключение на userspace убирает модуль"
srv "env $HOOK $PKG engine kernel -y >/dev/null 2>&1"
out=$(srv "env VPNM_KMOD_KERNEL=$KV $PKG engine userspace -y 2>&1"); rc=$?
eq "$rc" 0 "engine userspace"
check "модуль удалён, подсказка про оставленные пакеты" bash -c "grep -q 'Модуль ядра удалён' <<< \"\$1\" && grep -q 'apt purge dkms' <<< \"\$1\" && ! docker exec vpnm-server dkms status -m awg-manager-amneziawg | grep -q ." _ "$out"
eq "$(srv "grep ^engine= $ROOT/etc/server")" "engine=userspace" "выбор записан: userspace"
out=$(srv "$PKG engine nosuch -y 2>&1"); eq "$?" 2 "неизвестный движок: код 2"
out=$(printf 'n\n' | docker exec -i vpnm-server bash -c "env $HOOK $PKG engine kernel 2>&1"); rc=$?
check "без -y спрашивает и при «n» ничего не меняет" bash -c "(( $rc == 0 )) && grep -q 'Отменено\|Отмена' <<< \"\$1\" && docker exec vpnm-server grep -qx engine=userspace $ROOT/etc/server" _ "$out"

# ======================================================================
section "purge с собранным модулем"
srv "env $HOOK $PKG engine kernel -y >/dev/null 2>&1"
srv "DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq $PKG >/dev/null 2>&1"
check "purge: модуля в DKMS нет, /opt удалён" srv "! dkms status -m awg-manager-amneziawg | grep -q . && ! test -e $ROOT"
check "в резервную копию исходники модуля не попали" srv "! tar -tzf \$(ls /root/$PKG-backup-*.tar.gz | tail -n 1) | grep -q '$PKG/kmod/main.c'"

# ======================================================================
printf '\n\033[1mИтого модуль ядра (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
