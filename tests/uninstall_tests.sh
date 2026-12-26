#!/bin/bash
#
# uninstall: removing the package with the manager command.
#   tests/uninstall_tests.sh awg|wg [image]
#
set -uo pipefail
cd "$(dirname "$0")" || exit 1

PROTO="${1:-awg}"
BASE="${2:-debian:trixie}"
PKG="$PROTO-manager"
ROOT="/opt/$PKG"
IFACE="${PROTO}0"
SRV_IP=172.22.0.10
# shellcheck source=common.sh
source ./common.sh

PASS=0; FAIL=0; FAILED=()
ok()   { PASS=$((PASS+1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); FAILED+=("$1"); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [[ -n "${2:-}" ]] && printf '       %s\n' "$2"; }
check(){ local name="$1"; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
eq()   { [[ "$1" == "$2" ]] && ok "$3" || bad "$3" "ожидалось: [$2], получено: [$1]"; }
section(){ printf '\n\033[1m== %s\033[0m\n' "$1"; }
srv()  { docker exec -i vpnt-server bash -c "$1"; }
installed() { grep -q "install ok installed" <<< "$(docker exec vpnt-server dpkg-query -W -f='${Status}' "$PKG" 2>/dev/null)"; }
export -f installed; export PKG     # installed is also called inside bash -c in checks
install_pkg() { srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $DEB_IN >/dev/null 2>&1"; }
PANEL=awg-manager-panel
PANEL_IN="/repo/dist/$(basename "$(ls ../dist/${PANEL}_*_all.deb | sort -V | tail -n1)")"

./env.sh down; ./env.sh up "$BASE" || { echo "стенд не поднялся"; exit 1; }
[[ -n "${KEEP:-}" ]] || trap './env.sh down' EXIT
srv "apt-get update -qq >/dev/null 2>&1"; install_pkg
srv "ufw --force enable >/dev/null; $PKG setup -y --lang ru --subnet 10.66.66.0/24 --port 51888 --iface eth0 --endpoint $SRV_IP --dns 1.1.1.1 --qr no >/dev/null 2>&1; $PKG add alice >/dev/null 2>&1"

section "Обновление пакета: VPN не перезапускается"
t0=$(srv "systemctl show -p ActiveEnterTimestampMonotonic --value $PKG@$IFACE.service")
out=$(srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -q --reinstall $DEB_IN 2>&1"); rc=$?
eq "$rc" 0 "установка поверх установленного пакета"
eq "$(srv "systemctl show -p ActiveEnterTimestampMonotonic --value $PKG@$IFACE.service")" "$t0" "служба не перезапускалась"
check "postinst сообщает о найденных данных" bash -c "grep -q 'Найдены данные в $ROOT' <<< \"\$1\"" _ "$out"

section "Отказ в подтверждении"
out=$(srv "printf 'y\nn\n' | $PKG uninstall" 2>&1)
check "ответ «n»: отменено, пакет на месте" bash -c "grep -q 'Отменено' <<< \"\$1\"" _ "$out"
check "пакет установлен" installed

section "Менеджер пакетов занят"
# apt locks with fcntl (not flock): hold it the same way from a separate process in the container
docker exec -d vpnt-server python3 -c "import fcntl, time; f = open('/var/lib/dpkg/lock-frontend', 'w'); fcntl.lockf(f, fcntl.LOCK_EX); time.sleep(40)"; sleep 2
out=$(srv "DEBIAN_FRONTEND=noninteractive $PKG uninstall -y" 2>&1); rc=$?
check "dpkg занят: код 1 и понятное сообщение" bash -c "(( $rc == 1 )) && grep -q 'занят' <<< \"\$1\"" _ "$out"
check "пакет на месте" installed
srv "pkill -f '[i]mport fcntl' || true"; sleep 1

section "Удаление с сохранением данных (вопросы)"
out=$(srv "printf 'y\ny\n' | $PKG uninstall" 2>&1); rc=$?
eq "$rc" 0 "uninstall: сохранить данные, подтвердить"
check "сообщение «Данные остались»" bash -c "grep -q 'Данные остались' <<< \"\$1\"" _ "$out"
check "пакет удалён" bash -c "! installed"
check "служба остановлена, правила ufw сняты" bash -c "! docker exec vpnt-server systemctl is-active --quiet $PKG@$IFACE.service && ! docker exec vpnt-server ufw status | grep -q 51888"
check "данные остались" srv "grep -q '^alice,' $ROOT/clients/clients.csv"
install_pkg
eq "$(srv "systemctl is-active $PKG@$IFACE.service")" active "повторная установка подхватила данные"

section "-y без --purge данные не удаляет"
srv "$PKG uninstall -y >/dev/null 2>&1"
check "пакет удалён, данные на месте" bash -c "! installed && docker exec vpnt-server test -s $ROOT/clients/clients.csv"
check "от программы ничего не осталось (кэш Python тоже)" bash -c "! docker exec vpnt-server test -e $ROOT/lib"
install_pkg

section "--purge"
srv "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $PANEL_IN >/dev/null 2>&1; $PKG web public --port 12345 -y >/dev/null 2>&1"
check "перед удалением: панель и помощник работают" srv "systemctl is-active --quiet $PANEL-web && systemctl is-active --quiet $PANEL-helper.socket"
out=$(srv "$PKG uninstall --purge -y" 2>&1); rc=$?
eq "$rc" 0 "uninstall --purge -y"
check "каталог $ROOT удалён" bash -c "! docker exec vpnt-server test -e $ROOT"
check "копия в /root с ключами" srv "tar -tzf \$(ls /root/$PKG-backup-*.tar.gz | tail -n1) | grep -q '$PKG/clients/clients.csv'"
check "пакет удалён полностью (без остатков конфигурации dpkg)" bash -c "! docker exec vpnt-server dpkg-query -W -f='\${Status}' $PKG 2>/dev/null | grep -qvE '^(unknown|deinstall|purge) ok not-installed\$'"
check "юнитов и отметок таймера сервиса не осталось" bash -c "! docker exec vpnt-server bash -c 'ls /etc/systemd/system /var/lib/systemd/timers | grep \"$PKG\" | grep -qv $PANEL'"
check "вне /opt нет файлов пакета (кроме копии в /root)" bash -c "! docker exec vpnt-server bash -c 'find /etc /usr /var/lib /run -name \"*$PKG*\" 2>/dev/null | grep -v /var/lib/dpkg | grep -v $PANEL | grep -q .'"
check "панель (отдельный пакет) работает и после удаления сервиса" srv "systemctl is-active --quiet $PANEL-web"

section "удаление пакета панели"
srv "apt-get purge -y -qq $PANEL >/dev/null 2>&1"
check "панель: каталог /opt/$PANEL удалён" bash -c "! docker exec vpnt-server test -e /opt/$PANEL"
check "панель: пользователь $PANEL-web удалён" bash -c "! docker exec vpnt-server id $PANEL-web >/dev/null 2>&1"
check "панель: сокет и каталог помощника в /run удалены" bash -c "! docker exec vpnt-server bash -c 'ls -d /run/$PANEL-helper* 2>/dev/null | grep -q .'"
check "панель: правило ufw для порта 12345 снято" bash -c "! docker exec vpnt-server ufw show added | grep -q 12345"
check "панель: вне /opt нет её файлов" bash -c "! docker exec vpnt-server bash -c 'find /etc /usr /var/lib /run /lib/systemd -name \"*$PANEL*\" 2>/dev/null | grep -v -e /var/lib/dpkg -e /run/systemd/ | grep -q .'"

printf '\n\033[1mИтого uninstall (%s, %s): %d прошло, %d не прошло\033[0m\n' "$PKG" "$BASE" "$PASS" "$FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do printf '  - %s\n' "$f"; done
(( FAIL == 0 ))
