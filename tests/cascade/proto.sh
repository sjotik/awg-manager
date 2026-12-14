#!/bin/bash
#
# Прототип каскада (этап 2): схема вручную, до кода пакета. Запускается на каскадном сервере от root,
# поверх работающего awg-manager (интерфейс клиентов awg0).
#
# Схема:
#   клиент → awg0 → [prerouting] новое соединение не в подсеть клиентов: цепочка pick ставит метку соединения
#                   (conntrack, биты MASK) = номер outbound'а; каждый пакет: метка пакета = метка соединения
#           → [ip rule] fwmark N/MASK → таблица 100+N: default dev obN
#           → [forward] из awg0 — только в outbound'ы и обратно в awg0, иначе drop (нет живых = блокировка);
#                       соединения, помеченные мёртвым outbound'ом, обрываются (TCP — сбросом)
#           → [postrouting] masquerade в obN; MSS по MTU маршрута
#   Ответы: obN → conntrack возвращает адрес клиента → основная таблица → awg0.
set -euo pipefail
shopt -s nullglob
umask 077

T=awgm-cascade
CL=awg0
DIR=/opt/awg-manager/etc/outbounds        # свой каталог: /etc/amnezia/amneziawg сканирует import
MASK=0xff0000                              # свои биты метки: не мешать другим пользователям fwmark
export WG_QUICK_USERSPACE_IMPLEMENTATION=/opt/awg-manager/bin/amneziawg-go-run
export PATH=/opt/awg-manager/bin:$PATH

usage() {
    cat <<'EOF'
proto.sh up [КАТАЛОГ]       поднять outbound'ы из КАТАЛОГ/obN.conf (по умолчанию /root/ob) и правила
proto.sh pick РЕЖИМ ...      выбор outbound'а для новых соединений; перечисленные — живые, остальные мёртвые:
                               fixed N [ЖИВЫЕ...] | random N... | rr N... | weights N:ВЕС... | none
proto.sh probe IP...         пинг каждого IP через каждый outbound: задержка в мс или «-»
proto.sh down                выключить каскад (клиенты снова выходят напрямую) и снять outbound'ы
EOF
}
die() { echo "$*" >&2; exit 1; }
mark() { printf '0x%x' $(($1 << 16)); }
valid_id() { [[ $1 =~ ^[1-9][0-9]?$ ]]; }    # 1..99: имя obN не длиннее 15 символов, метка в пределах MASK

# Номера outbound'ов: из конфигов каталога ($1) или поднятых интерфейсов
ids_in() { local f n; for f in "$1"/ob*.conf; do n=$(basename "$f" .conf); valid_id "${n#ob}" && echo "${n#ob}"; done; true; }
ids_up() { ip -o link show | sed -n 's/^[0-9]*: ob\([0-9]*\)[:@].*/\1/p' | while read -r i; do valid_id "$i" && echo "$i"; done; true; }

# Конфиг outbound'а только из разрешённых ключей: хуки (Pre/PostUp…), DNS, Table, FwMark, SaveConfig отбрасываются —
# awg-quick исполнил бы их от root. Table = off — маршруты ставим сами.
clean_conf() {
    tr -d '\r' < "$1" | awk '
        /^[[:space:]]*\[[Ii][Nn][Tt][Ee][Rr][Ff][Aa][Cc][Ee]\][[:space:]]*$/ { print "[Interface]\nTable = off"; sec = "i"; next }
        /^[[:space:]]*\[[Pp][Ee][Ee][Rr]\][[:space:]]*$/                     { print "\n[Peer]"; sec = "p"; next }
        {
            k = tolower($0); sub(/[[:space:]]*=.*/, "", k); gsub(/^[[:space:]]+/, "", k)
            if (sec == "i" && k ~ /^(privatekey|address|mtu|listenport|jc|jmin|jmax|s[1-4]|h[1-4]|i[1-5])$/) print
            if (sec == "p" && k ~ /^(publickey|presharedkey|endpoint|allowedips|persistentkeepalive)$/) print
        }'
}

# Удалить outbound: правило, таблицу, интерфейс, конфиг
drop_ob() {
    local id=$1
    ip rule del fwmark "$(mark "$id")/$MASK" lookup $((100 + id)) 2>/dev/null || true
    ip route flush table $((100 + id)) 2>/dev/null || true
    if [[ -f $DIR/ob$id.conf ]]; then awg-quick down "$DIR/ob$id.conf" 2>/dev/null || ip link del "ob$id" 2>/dev/null || true
    else ip link del "ob$id" 2>/dev/null || true; fi
    rm -f "$DIR/ob$id.conf"
}

case "${1:-}" in
  up)
    src="${2:-/root/ob}"
    mapfile -t ids < <(ids_in "$src")
    (( ${#ids[@]} )) || die "нет конфигов $src/obN.conf (N = 1..99)"
    net=$(ip -4 -o route show dev "$CL" scope link | awk 'NR == 1 { print $1 }')
    [[ $net =~ ^[0-9.]+/[0-9]+$ ]] || die "не найдена подсеть клиентов на $CL"
    mkdir -p "$DIR"
    ifs=""
    for id in "${ids[@]}"; do
        n=ob$id
        clean_conf "$src/$n.conf" > "$DIR/$n.conf"
        if ip link show "$n" >/dev/null 2>&1; then awg-quick down "$DIR/$n.conf"; fi
        awg-quick up "$DIR/$n.conf"
        ip route replace default dev "$n" table $((100 + id))
        ip rule del fwmark "$(mark "$id")/$MASK" lookup $((100 + id)) 2>/dev/null || true
        ip rule add fwmark "$(mark "$id")/$MASK" lookup $((100 + id)) priority $((1000 + id))
        # ответы приходят с внешних адресов: строгая проверка источника их отбросила бы (действует max(all, iface))
        sysctl -qw "net.ipv4.conf.$n.rp_filter=2"
        ifs+="${ifs:+, }\"$n\""
    done
    # Таблица заменяется одной транзакцией: нет момента, когда клиенты выходят мимо каскада.
    # Новые соединения не помечаются, пока не задан выбор (pick): до этого — блокировка.
    nft -f - <<EOF
add table ip $T
delete table ip $T
table ip $T {
    set obifs { type ifname; elements = { $ifs } }
    set dead { type mark; }
    chain pick { }
    chain prerouting {
        type filter hook prerouting priority mangle; policy accept;
        iifname "$CL" ip daddr != $net ct state new jump pick
        iifname "$CL" ct mark and $MASK != 0 meta mark set ct mark and $MASK
    }
    chain forward {
        type filter hook forward priority filter - 1; policy accept;
        iifname "$CL" ct mark and $MASK @dead meta l4proto tcp reject with tcp reset
        iifname "$CL" ct mark and $MASK @dead drop
        iifname "$CL" oifname @obifs tcp flags syn / syn,rst tcp option maxseg size set rt mtu
        iifname "$CL" oifname != @obifs oifname != "$CL" counter drop
    }
    chain postrouting {
        type nat hook postrouting priority srcnat; policy accept;
        oifname @obifs masquerade
    }
}
EOF
    # outbound'ы прошлого запуска, которых больше нет, — после замены таблицы (их трафик она уже не пропускает)
    for id in $(ids_up); do [[ " ${ids[*]} " == *" $id "* ]] || drop_ob "$id"; done
    echo "outbound'ы: ${ids[*]}; подсеть клиентов $net"
    ;;
  pick)
    mode="${2:-}"; shift; shift || true
    mapfile -t all < <(ids_up)
    alive=() rule="" map="" i=0 acc=0
    case "$mode" in
      fixed)   # N — куда новые соединения; остальные перечисленные живы (их открытые соединения не трогаются)
               for id in "$@"; do valid_id "$id" || die "неверный номер: $id"; done
               (( $# )) || die "fixed N [ЖИВЫЕ...]"
               alive=("$@"); rule="ct mark set $(mark "$1")" ;;
      random|rr)
               for id in "$@"; do
                   valid_id "$id" || die "неверный номер: $id"
                   alive+=("$id"); map+="${map:+, }$i : $(mark "$id")"; i=$((i + 1))
               done
               (( i )) || die "$mode N..."
               gen=random; [[ $mode == rr ]] && gen=inc
               rule="ct mark set numgen $gen mod $i map { $map }" ;;
      weights) for p in "$@"; do
                   [[ $p =~ ^([1-9][0-9]?):([1-9][0-9]{0,2})$ ]] || die "неверно: $p (N:ВЕС)"
                   id=${BASH_REMATCH[1]} w=${BASH_REMATCH[2]}
                   alive+=("$id"); map+="${map:+, }$acc-$((acc + w - 1)) : $(mark "$id")"; acc=$((acc + w))
               done
               (( acc )) || die "weights N:ВЕС..."
               rule="ct mark set numgen random mod $acc map { $map }" ;;
      none)    ;;
      *)       usage; exit 2 ;;
    esac
    dead=""
    for id in "${all[@]}"; do [[ " ${alive[*]} " == *" $id "* ]] || dead+="${dead:+, }$(mark "$id")"; done
    [[ -n $rule ]] && rule="add rule ip $T pick $rule"
    [[ -n $dead ]] && dead="add element ip $T dead { $dead }"
    # одна транзакция: выбор и список мёртвых меняются вместе
    nft -f - <<EOF
flush chain ip $T pick
flush set ip $T dead
$rule
$dead
EOF
    ;;
  probe)
    shift
    for t in "$@"; do [[ $t =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "не IPv4: $t"; done
    for id in $(ids_up); do
        line="ob$id"
        for t in "$@"; do
            ms=$(ping -n -c1 -W1 -m $((id << 16)) "$t" 2>/dev/null | sed -n 's/.*time=\([0-9.]*\).*/\1/p' || true)
            line+=" $t=${ms:--}"
        done
        echo "$line"
    done
    ;;
  down)
    nft delete table ip $T 2>/dev/null || true
    for id in $(ids_up) $(ids_in "$DIR"); do drop_ob "$id"; done
    ;;
  *) usage; exit 2 ;;
esac
