"""Каскад: трафик клиентов уходит в интернет только через outbound'ы (только awg-manager).

Схема (проверена прототипом tests/cascade/proto.sh):
  клиент → awg0 → [prerouting] новое соединение не в подсеть клиентов: цепочка pick ставит метку соединения
                  (conntrack, биты MASK) = номер outbound'а; каждый пакет получает метку соединения
          → [ip rule] fwmark N/MASK → таблица 100+N: default dev obN (маршрут ставится при подъёме outbound'а)
          → [forward] из awg0 — только в outbound'ы и обратно в awg0, иначе drop: нет выбора, outbound не поднят
                      или маршрута нет — клиенты заблокированы, напрямую не выходят; соединения мёртвого
                      outbound'а (набор dead) обрываются
          → [postrouting] masquerade в obN
  MTU outbound'а — из его конфига, иначе outbound.DEFAULT_MTU: путь до выхода бывает уже 1500, крупные пакеты
  пропали бы молча. MSS ограничивается в обе стороны (цепочка clamp): у клиента MTU больше, и без этого его
  отправка зависела бы от того, дошло ли до него ICMP «нужна фрагментация».
  Выход для соединения — хеш его адресов и портов: пакеты одного соединения, пришедшие раньше, чем conntrack
  его запомнил (DNS шлёт запросы A и AAAA разом с одного порта), получают один выход; numgen дал бы им разные,
  и conntrack отбросил бы один из них. По кругу (numgen inc) — только TCP: оно начинается с одного SYN.
  Соединение остаётся new до первого ответа, поэтому выбор — только пока метки нет: иначе повторы SYN, пинг
  с большой задержкой и односторонний UDP прыгали бы между выходами, а NAT уже привязан к первому — потери.
  Из outbound'а (выходной сервер не доверенный) внутрь новые соединения не открываются; клиентам не пересылается
  и то, что conntrack не узнал (invalid). Сам сервер invalid принимает: ответы его проб через туннель бывают
  такими (замечено на стенде), лишнее отбросит его же стек.
Включённость — файл etc/cascade. Таблица ставится службой каскада в начале загрузки, до сети, и перед каждым
запуском VPN (ExecStartPre основной службы): не встала — VPN не запускается, клиенты напрямую не выходят.

Маршрут клиента (route.py): новое соединение проходит цепочку route — direct (метка DIRECT, основная таблица,
NAT — прежняя таблица NAT сервера), blocked (без метки, forward режет), pin (метка своего outbound'а), остальные —
в балансер (pick). Метка DIRECT нужна, чтобы соединения, открытые на резерве direct, доживали своё после возврата
outbound'а (новые идут через него), а прочие непомеченные по-прежнему резались.
Каскад выключен (балансер не работает), но есть клиенты, закреплённые за outbound'ами, — таблица остаётся:
без pick, запрет прямого выхода только для закреплённых (набор guard), остальные клиенты выходят как без каскада.
Закреплённых нет — таблица снимается целиком. Для служб это отмечает файл etc/cascade-pinned.
"""

import ipaddress
import json
import os
import re
import subprocess

from . import obstate, outbound, route, system, ui
from .i18n import t
from .util import Back, Fail, atomic_write, run, run_ok

SHIFT = 24
MASK = 0x7F << SHIFT            # свои биты метки (0xff0000 занят Tailscale)
RULE_PRIO = 1000                # приоритет ip rule outbound'а N: RULE_PRIO + N
FLOW = "ip saddr . ip daddr . meta l4proto . th sport . th dport"     # соединение для хеша выбора
TABLE_BASE = 100                # таблица маршрутов outbound'а N: TABLE_BASE + N
DIRECT = MASK                   # метка соединения «напрямую»: номер 127 — вне номеров outbound'ов, ip rule для неё нет


def mark(n: int) -> int:
    return n << SHIFT


def table(n: int) -> int:
    return TABLE_BASE + n


def _flag(ctx):
    return os.path.join(ctx.etc, "cascade")


def _pinned_flag(ctx):
    return os.path.join(ctx.etc, "cascade-pinned")


def enabled(ctx) -> bool:
    return ctx.proto.cascade and os.path.isfile(_flag(ctx))


def active(ctx, clients=None) -> bool:
    """Таблица каскада нужна: каскад включён или есть клиенты, закреплённые за outbound'ами."""
    if not ctx.proto.cascade:
        return False
    return enabled(ctx) or bool(route.pinned(ctx.clients() if clients is None else clients))


def nft_table(ctx) -> str:
    return f"{ctx.proto.nft_prefix}-cascade"


def unit(ctx) -> str:
    return f"{ctx.proto.package}-cascade.service"


def _ids(ctx) -> list:
    return sorted(int(r["id"]) for r in outbound.rows(ctx))


# ---------- nftables ----------
def _elem(n) -> str:
    return str(n.network_address) if n.prefixlen == 32 else str(n)


def selection(ctx, pick: dict, dead=(), gen="random", clients=None, rows=None, on=None) -> str:
    """Выбор для новых соединений, мёртвые outbound'ы и группы маршрутов клиентов — одной транзакцией nft
    (её применяет и наблюдатель).
    pick — {номер: вес} куда новые соединения (живые, но не выбранные сюда не входят и свои соединения сохраняют);
    доли — по хешу соединения (у каждого нового соединения свой порт — распределение случайное); gen inc —
    новые TCP-соединения по кругу, остальное по хешу; пусто — цепочка пуста, новые соединения блокируются.
    Каскад выключен — pick пуст (балансера нет, цепочка route в него не переходит).
    Здесь же MSS по MTU outbound'ов (ядро MSS только уменьшает): MTU в конфиге мог смениться.
    Группы (direct, blocked, guard, pin) — по маршрутам клиентов (clients.csv читается на каждом проходе).
    Элементы отсортированы, затравка хеша — случайная, от ядра: текст при тех же данных одинаков,
    наблюдатель сравнивает его с прежним."""
    T = nft_table(ctx)
    rows = outbound.rows(ctx) if rows is None else rows
    on = enabled(ctx) if on is None else on
    lines = [f"flush chain ip {T} pick", f"flush set ip {T} dead", f"flush chain ip {T} clamp"]
    lines += [f"flush set ip {T} {s}" for s in ("direct", "blocked", "guard")] + [f"flush map ip {T} pin"]
    for n in sorted(int(r["id"]) for r in rows):
        for way in (f'oifname "ob{n}"', f'iifname "ob{n}"'):
            lines.append(f"add rule ip {T} clamp {way} tcp option maxseg size set {outbound.mtu(ctx, n) - 40}")
    pick = {int(n): int(w) for n, w in pick.items() if int(w) > 0} if on else {}
    if len(pick) == 1:
        lines.append(f"add rule ip {T} pick ct mark set {mark(next(iter(pick))):#x}")
    elif pick:
        parts, acc = [], 0
        for n, w in pick.items():
            parts.append(f"{acc}-{acc + w - 1} : {mark(n):#x}" if w > 1 else f"{acc} : {mark(n):#x}")
            acc += w
        by_hash = f"jhash {FLOW} mod {acc} map {{ {', '.join(parts)} }}"
        if gen == "inc" and len(set(pick.values())) == 1:
            m = ", ".join(f"{i} : {mark(n):#x}" for i, n in enumerate(pick))
            lines.append(f"add rule ip {T} pick meta l4proto tcp ct mark set numgen inc mod {len(pick)} map {{ {m} }}")
            lines.append(f"add rule ip {T} pick meta l4proto != tcp ct mark set {by_hash}")
        else:
            lines.append(f"add rule ip {T} pick ct mark set {by_hash}")
    if dead:
        lines.append(f"add element ip {T} dead {{ {', '.join(f'{mark(n):#x}' for n in dead)} }}")
    try:
        p = route.plan(ctx.clients() if clients is None else clients, rows, dead, on, bool(pick))
    except (OSError, ValueError, KeyError, TypeError) as e:
        # ошибка в маршрутах не должна валить каскад (а при загрузке — VPN): все клиенты в общем потоке
        ui.warn("route_plan_failed", str(e))
        p = {"direct": [], "blocked": [], "guard": [], "pin": []}
    for s in ("direct", "blocked", "guard"):
        if p[s]:
            lines.append(f"add element ip {T} {s} {{ {', '.join(_elem(n) for n in p[s])} }}")
    if p["pin"]:
        lines.append(f"add element ip {T} pin {{ {', '.join(f'{_elem(n)} : {mark(i):#x}' for n, i in p['pin'])} }}")
    return "\n".join(lines) + "\n"


def _ruleset(ctx, ids, on=True) -> str:
    """Таблица каскада целиком. В текст попадают только сгенерированные значения: номера, подсеть из ipaddress,
    проверенное имя интерфейса клиентов. on False — каскад выключен, таблица только ради закреплённых клиентов:
    балансера нет, запрет прямого выхода — только для набора guard."""
    T, cl = nft_table(ctx), ctx.iface
    net = ipaddress.IPv4Network(ctx.server()["subnet"], strict=False)
    names = ", ".join(f'"ob{n}"' for n in ids)
    ifs = f"elements = {{ {names} }}" if ids else ""
    if on:
        tail = f"""        ct mark and {MASK:#x} != 0 return
        jump pick
"""
        kill = f'iifname "{cl}" oifname != @obifs oifname != "{cl}" ip saddr != @direct ct mark and {MASK:#x} != {DIRECT:#x} counter drop'
    else:
        tail = ""
        kill = f'iifname "{cl}" oifname != @obifs oifname != "{cl}" ip saddr @guard ct mark and {MASK:#x} != {DIRECT:#x} counter drop'
    return f"""add table ip {T}
delete table ip {T}
table ip {T} {{
    set obifs {{ type ifname; {ifs} }}
    set dead {{ type mark; }}
    set direct {{ type ipv4_addr; flags interval; }}
    set blocked {{ type ipv4_addr; flags interval; }}
    set guard {{ type ipv4_addr; flags interval; }}
    map pin {{ type ipv4_addr : mark; flags interval; }}
    chain pick {{ }}
    chain clamp {{ }}             # не «mss»: в nft 1.0.2 это зарезервированное слово
    chain route {{
        ip saddr @blocked return
        ip saddr @direct ct mark set {DIRECT:#x} return
        ct mark set ip saddr map @pin
{tail}    }}
    chain prerouting {{
        type filter hook prerouting priority mangle; policy accept;
        iifname "{cl}" ip daddr != {net} ct state new ct mark and {MASK:#x} == 0 jump route
        iifname "{cl}" ct mark and {MASK:#x} != 0 ct mark and {MASK:#x} != {DIRECT:#x} meta mark set ct mark and {MASK:#x}
    }}
    chain input {{
        type filter hook input priority filter - 1; policy accept;
        iifname @obifs ct state new drop
    }}
    chain forward {{
        type filter hook forward priority filter - 1; policy accept;
        iifname @obifs ct state invalid,new drop
        iifname "{cl}" ct mark and {MASK:#x} @dead meta l4proto tcp reject with tcp reset
        iifname "{cl}" ct mark and {MASK:#x} @dead drop
        iifname "{cl}" oifname != "{cl}" ip saddr @blocked meta l4proto tcp reject with tcp reset
        iifname "{cl}" oifname != "{cl}" ip saddr @blocked drop
        iifname "{cl}" oifname @obifs tcp flags syn / syn,rst jump clamp
        iifname @obifs oifname "{cl}" tcp flags syn / syn,rst jump clamp
        {kill}
    }}
    chain postrouting {{
        type nat hook postrouting priority srcnat; policy accept;
        oifname @obifs masquerade
    }}
}}
"""


def build(ctx, clients=None, rows=None, on=None, mode=None):
    """Полный текст nft (таблица и выбор по состоянию наблюдателя) по данным — текущим или будущим (команда
    сначала ставит правила, потом пишет файлы); None — таблица не нужна."""
    clients = ctx.clients() if clients is None else clients
    rows = outbound.rows(ctx) if rows is None else rows
    on = enabled(ctx) if on is None else on
    if not (on or route.pinned(clients)):
        return None
    ids = sorted(int(r["id"]) for r in rows)
    pick, dead, gen = obstate.choice(ctx, ids, mode)
    return _ruleset(ctx, ids, on) + selection(ctx, pick, dead, gen, clients, rows, on)


def nft_apply(text):
    try:
        run(["nft", "-f", "-"], input=text)
    except (OSError, subprocess.CalledProcessError) as e:
        raise Fail("cascade_nft_failed", (getattr(e, "stderr", "") or str(e)).strip()) from None


def nft_check(text):
    """nft -c: ядро проверяет транзакцию целиком и ничего не меняет."""
    try:
        run(["nft", "-c", "-f", "-"], input=text)
    except (OSError, subprocess.CalledProcessError) as e:
        raise Fail("check_nft_failed", (getattr(e, "stderr", "") or str(e)).strip()) from None


def stage(ctx, check=False, clients=None, rows=None, on=None, mode=None) -> str:
    """Правила по будущим данным — до записи файлов: при ошибке nft ничего не записано, прежние правила на месте
    (транзакция атомарна). check — только проверить (nft -c). Таблица уже стоит и меняются только маршруты или
    режим балансера — применяется одна транзакция выбора и групп (без пересоздания таблицы).
    Возвращает ok — правила проверены/поставлены; none — таблица не нужна (снимет sync после записи файлов);
    skipped — каскада нет (wg-manager или сервер не настроен)."""
    if not ctx.proto.cascade or not ctx.configured():
        return "skipped"
    text = build(ctx, clients, rows, on, mode)
    if text is None:
        return "none"
    if check:
        nft_check(text)
    elif rows is None and (on is None or on == enabled(ctx)) and _table_present(ctx):
        r = outbound.rows(ctx)
        ids = sorted(int(x["id"]) for x in r)
        pick, dead, gen = obstate.choice(ctx, ids, mode)
        nft_apply(selection(ctx, pick, dead, gen, clients, r, on))
    else:
        nft_apply(text)
    return "ok"


# ---------- ip rule и маршруты ----------
def _rule_spec(n) -> list:
    return ["fwmark", f"{mark(n):#x}/{MASK:#x}", "lookup", str(table(n)), "priority", str(RULE_PRIO + n)]


def _our_rules() -> tuple:
    """(номера outbound'ов с правильными правилами, полные описания наших устаревших или искажённых правил)."""
    try:
        rules = json.loads(run(["ip", "-j", "-4", "rule", "show"], check=False) or "[]")
    except ValueError:
        return set(), []
    good, bad = set(), []
    for r in rules:
        prio, mask = r.get("priority", 0), str(r.get("fwmask", "")).lower()
        if not (RULE_PRIO < prio <= RULE_PRIO + outbound.MAX_ID and mask == f"{MASK:#x}"):
            continue
        n = prio - RULE_PRIO
        if str(r.get("fwmark", "")).lower() == f"{mark(n):#x}" and str(r.get("table", "")) == str(table(n)):
            good.add(n)
        else:
            bad.append(["fwmark", f"{r.get('fwmark')}/{mask}", "lookup", str(r.get("table")), "priority", str(prio)])
    return good, bad


def _sync_rules(ids):
    """ip rule ровно для данных outbound'ов: лишние снять (полным описанием — не задеть чужие), недостающие добавить."""
    good, bad = _our_rules()
    for spec in bad + [_rule_spec(n) for n in good - set(ids)]:
        run(["ip", "rule", "del", *spec], check=False)
    try:
        for n in sorted(set(ids) - good):
            run(["ip", "rule", "add", *_rule_spec(n)])
    except (OSError, subprocess.CalledProcessError) as e:
        raise Fail("cascade_rule_failed", (getattr(e, "stderr", "") or str(e)).strip()) from None


def _mtu(ctx, n):
    """MTU outbound'а: из его конфига, иначе outbound.DEFAULT_MTU (awg-quick ставит 1420 — путь бывает уже).
    Не вышло — не повод оставлять outbound без маршрута: наблюдатель повторит."""
    want = outbound.mtu(ctx, n)
    try:
        with open(f"/sys/class/net/ob{n}/mtu") as f:
            if int(f.read()) == want:
                return
    except (OSError, ValueError):
        return
    run_ok(["ip", "link", "set", f"ob{n}", "mtu", str(want)])


def _route(ctx, n):
    """MTU, маршрут в таблицу outbound'а и мягкая проверка источника на нём (ответы приходят с внешних адресов).
    Итоговое значение — максимум из all и интерфейса, 2 и есть максимум."""
    name = f"ob{n}"
    _mtu(ctx, n)
    run(["ip", "route", "replace", "default", "dev", name, "table", str(table(n))])
    with open(f"/proc/sys/net/ipv4/conf/{name}/rp_filter", "w") as f:
        f.write("2")


def outbound_up(ctx, name):
    """ExecStartPost службы outbound'а: маршрут; пока таблица каскада нужна — и его ip rule
    (вдруг их снял systemd-networkd или кто-то ещё)."""
    m = re.fullmatch(r"ob([1-9][0-9]?)", name)
    if not m:
        raise Fail("bad_args", "obN", code=2)
    n = int(m.group(1))
    _route(ctx, n)
    if active(ctx):
        good, _ = _our_rules()
        if n not in good:
            _sync_rules(sorted(good | {n}))


# ---------- ufw ----------
def _ufw_sync(ctx, ids):
    """Разрешения ufw «awg0 → obN» ровно для данных outbound'ов. Свои правила узнаём по комментарию;
    show added видит правила и при выключенном ufw."""
    if not system.ufw_present():
        return
    want = {(ctx.iface, f"ob{n}") for n in ids} if ids and system.manages_firewall(ctx.server()) else set()
    have = set(re.findall(rf"^ufw route allow in on (\S+) out on (ob[0-9]+) comment '{re.escape(ctx.proto.package)}'$",
                          run(["ufw", "show", "added"], check=False), re.M))
    for i, o in have - want:
        run(["ufw", "--force", "route", "delete", "allow", "in", "on", i, "out", "on", o], check=False)
    for i, o in want - have:
        run(["ufw", "route", "allow", "in", "on", i, "out", "on", o, "comment", ctx.proto.package], check=False)




# ---------- применение ----------
def apply(ctx, firewall=True):
    """Поставить каскад по текущим данным: таблица и выбор (по состоянию наблюдателя) одной транзакцией, затем
    ip rule, маршруты поднятых outbound'ов и ufw. До ip rule помеченный трафик идёт в основную таблицу
    и блокируется."""
    text = build(ctx)
    if text is None:
        return
    nft_apply(text)
    _finish(ctx, _ids(ctx), firewall)


def _finish(ctx, ids, firewall=True):
    _sync_rules(ids)
    for n in ids:                               # поднятым — маршрут сразу; остальным его поставит их служба при подъёме
        if system.iface_up(f"ob{n}"):
            try:
                _route(ctx, n)
            except (OSError, subprocess.CalledProcessError):
                pass                            # интерфейс есть, но ещё не поднят (загрузка)
    if firewall:
        _ufw_sync(ctx, ids)


def teardown(ctx):
    """Снять таблицу, ip rule и разрешения ufw. Файлы включённости не трогаются (prerm, restore, setup)."""
    run(["nft", "delete", "table", "ip", nft_table(ctx)], check=False)
    _sync_rules([])
    _ufw_sync(ctx, [])


def heal(ctx, ids) -> bool:
    """Для наблюдателя: правила каскада пропали (nft flush, снятые ip rule) — вернуть; маршруты и MTU поднятых
    outbound'ов. True — возвращали правила."""
    healed = False
    if not run_ok(["nft", "list", "chain", "ip", nft_table(ctx), "clamp"]) or not set(ids) <= _our_rules()[0]:
        apply(ctx, firewall=False)
        healed = True
    routes = run(["ip", "-4", "-o", "route", "show", "table", "all", "default"], check=False)
    for n in ids:
        if f"dev ob{n} table {table(n)}" in routes:
            _mtu(ctx, n)                        # outbound'ы, поднятые прежней версией, — с MTU awg-quick
        elif system.iface_up(f"ob{n}"):
            try:
                _route(ctx, n)
            except (OSError, subprocess.CalledProcessError):
                pass
    return healed


def listing(ctx) -> str:
    """Таблица каскада без счётчиков: по ней наблюдатель видит, что его выбор на месте."""
    return run(["nft", "-s", "list", "table", "ip", nft_table(ctx)], check=False)


def forget(n):
    """Удалить соединения outbound'а N из conntrack (его удалили): следующий пакет получит другой выход."""
    run_ok(["conntrack", "-D", "--mark", f"{mark(n)}/{MASK}"])


def forget_client(c):
    """Удалить соединения клиента из conntrack (сменился его действующий маршрут): иначе помеченные шли бы
    прежним путём, а непомеченные висели бы до таймаута. Соединения с самим сервером подхватит следующий пакет
    (nf_conntrack_tcp_loose)."""
    for n in route.nets(c):
        extra = [] if n.prefixlen == 32 else ["--mask-src", str(n.netmask)]
        run_ok(["conntrack", "-D", "-s", str(n.network_address), *extra])


def boot(ctx):
    """Служба каскада при загрузке и ExecStartPre основной службы: таблица и ip rule (правила ufw хранит сам ufw).
    Ошибка — код возврата не 0, и VPN не запустится."""
    if active(ctx) and ctx.configured():
        apply(ctx, firewall=False)


def _sync_flag(ctx, act):
    """etc/cascade-pinned — для условий запуска служб каскада: каскад выключен, а таблица нужна закреплённым."""
    want = act and not enabled(ctx)
    if want and not os.path.isfile(_pinned_flag(ctx)):
        atomic_write(_pinned_flag(ctx), "on\n")
    elif not want and os.path.isfile(_pinned_flag(ctx)):
        os.unlink(_pinned_flag(ctx))


def sync(ctx, rebuild=True):
    """Привести систему к данным: после on/off, изменения outbound'ов и маршрутов, установки пакета, restore, setup.
    rebuild False — таблицу, если она уже стоит, не пересоздавать (команда только что поставила правила сама)."""
    if not ctx.proto.cascade or not ctx.configured():
        return
    act = active(ctx)
    _sync_flag(ctx, act)
    if act:
        if rebuild or not _table_present(ctx):
            apply(ctx)
        else:
            _finish(ctx, _ids(ctx))
        for u in (unit(ctx), obstate.unit(ctx)):  # служба каскада перезапускается вместе с nftables.service
            if not system.unit_active(u):
                system.systemctl("enable", "--now", u, check=False)
        return
    stop_units(ctx)
    if _table_present(ctx) or any(_our_rules()):
        teardown(ctx)


def stop_units(ctx):
    for u in (obstate.unit(ctx), unit(ctx)):
        if system.unit_enabled(u) or system.unit_active(u):
            system.systemctl("disable", "--now", u, check=False)


# ---------- состояние ----------
def _table_present(ctx) -> bool:
    return run_ok(["nft", "list", "table", "ip", nft_table(ctx)])


def _up(ctx, ids) -> list:
    st = outbound.states(ctx) if ids else {}
    return [n for n in ids if f"ob{n}" in st]


def routes_plan(ctx, clients=None, rows=None, on=None) -> dict:
    """Действующие маршруты клиентов (route.plan) по текущим или будущим данным и состоянию наблюдателя."""
    clients = ctx.clients() if clients is None else clients
    rows = outbound.rows(ctx) if rows is None else rows
    on = enabled(ctx) if on is None else on
    pick, dead, _ = obstate.choice(ctx, sorted(int(r["id"]) for r in rows))
    return route.plan(clients, rows, dead, on, bool(pick))


def route_views(ctx, clients=None) -> dict:
    """{имя клиента: объект маршрута для JSON}."""
    clients = ctx.clients() if clients is None else clients
    eff = routes_plan(ctx, clients)["eff"]
    return {c["name"]: route.view(c, eff[c["name"]]) for c in clients}


def state(ctx) -> dict:
    ids = _ids(ctx)
    on = enabled(ctx)
    clients = ctx.clients()
    act = active(ctx, clients)
    rules_ok = act and _table_present(ctx) and set(ids) <= _our_rules()[0]
    obs = obstate.read(ctx) if act else {}
    p = routes_plan(ctx, clients, on=on)
    return {"enabled": on, "active": act, "rules_ok": rules_ok, "outbounds_total": len(ids),
            "outbounds_up": len(_up(ctx, ids)), "balancer": obstate.mode(ctx),
            "observer": act and system.unit_active(obstate.unit(ctx)),
            "outbounds_alive": sum(1 for n in ids if obs.get(n, {}).get("alive")) if obs else None,
            "selected": _name(ctx, obstate.selected(ctx, ids, obs)) if obs and on else None,
            "routes": route.summary(clients, p["eff"])}


def _name(ctx, n):
    return None if n is None else next((r["name"] for r in outbound.rows(ctx) if r["id"] == str(n)), f"ob{n}")


def _routes_text(r) -> str:
    """«, клиенты: напрямую N, через свой outbound M, на резерве K» — только если есть особые маршруты."""
    if not (r["configured"]["direct"] or r["configured"]["outbound"]):
        return ""
    s = ", " + t("cascade_routes_v", r["effective"]["direct"], r["effective"]["outbound"])
    if r["effective"]["blocked"]:
        s += ", " + t("cascade_routes_blocked_v", r["effective"]["blocked"])
    if r["fallback_active"]:
        s += ", " + t("cascade_routes_fb_v", r["fallback_active"])
    return s


def text(st, prog) -> str:
    if not st["enabled"]:
        if not st.get("active"):
            return t("cascade_off")
        s = t("cascade_off_pinned_v", st["routes"]["configured"]["outbound"])
        s += ", " + (t("cascade_alive_v", st["outbounds_alive"]) if st["outbounds_alive"] is not None
                     else t("cascade_probing") if st["observer"] else t("cascade_no_observer"))
        s += _routes_text(st["routes"])
        return s if st["rules_ok"] else s + " — " + t("cascade_no_rules_pinned")
    s = t("cascade_on_v", st["outbounds_total"], st["outbounds_up"])
    s += ", " + (t("cascade_alive_v", st["outbounds_alive"]) if st["outbounds_alive"] is not None
                 else t("cascade_probing") if st["observer"] else t("cascade_no_observer"))
    s += ", " + t("cascade_mode_v", t("bal_mode_" + st["balancer"]))
    if st["selected"]:
        s += ", " + t("cascade_selected_v", st["selected"])
    s += _routes_text(st["routes"])
    return s if st["rules_ok"] else s + " — " + t("cascade_no_rules", prog)


def show(ctx):
    ctx.require_configured()
    st = state(ctx)
    if ui.json_mode():
        ui.emit_json({"cascade": st})
    else:
        print(f"{t('st_cascade')}: {text(st, ctx.prog)}")


def _ask_to(ctx, n, rows):
    """cascade off в терминале: куда направить клиентов с маршрутом cascade (direct или outbound)."""
    items = [("direct", None)] + [("outbound", r["name"]) for r in rows if r["name"] not in route.RESERVED]
    print(t("cascade_off_q_to", n))
    try:
        return ui.pick(items, lambda x: t("route_mode_direct_long") if x[0] == "direct" else t("route_mode_outbound", x[1]),
                       "q_number")
    except Back:
        return None


def turn(ctx, on: bool, to=None):
    """cascade on — только включить: маршруты клиентов не меняются. cascade off — балансер выключается;
    клиентам с маршрутом cascade нужно новое место (--to direct|OUTBOUND, в терминале — вопрос): их маршрут
    переписывается насовсем (outbound — с резервом blocked). Закреплённые за outbound'ами работают дальше."""
    ctx.require_configured()
    rows = outbound.rows(ctx)
    if on and not rows:
        raise Fail("cascade_no_outbounds", ctx.prog)
    was = enabled(ctx)
    clients = ctx.clients()
    moved, target = [], None
    if not on:
        pool = [c["name"] for c in clients if route.parse(c)[0] == "cascade"]
        if to is not None:
            target = route.resolve(to, {r["name"] for r in rows}, allow_cascade=False)
        elif pool and was:
            if ui.json_mode() or ui.yes_mode() or ui.check_mode() or not ui.interactive():
                raise Fail("cascade_off_need_to", len(pool), ctx.prog, code=2)
            target = _ask_to(ctx, len(pool), rows)
            if target is None:
                ui.say("cancelled")
                return
        if target is not None and pool:
            fields = route.encode(target[0], target[1], route.DEFAULT_FALLBACK)
            clients = [dict(c, **fields) if c["name"] in pool else c for c in clients]
            moved = pool
    if ui.check_mode():
        ui.check_report(stage(ctx, check=True, clients=clients, on=on))
        return
    stage(ctx, clients=clients, on=on)            # правила по будущему состоянию — до записи файлов
    if on:
        atomic_write(_flag(ctx), "on\n")
    elif was:
        os.unlink(_flag(ctx))
    if moved:
        ctx.save_clients(clients)
    try:
        sync(ctx)
    except Fail:
        if on and not was:                       # только что включённый без правил не оставлять
            os.unlink(_flag(ctx))
            try:
                sync(ctx)
            except Fail:
                teardown(ctx)
        raise
    st = state(ctx)                             # открытые соединения доживают на прежних путях, новые — по маршруту
    if ui.json_mode():
        out = {"ok": True, "cascade": st}
        if not on:
            out["moved"] = moved
            out["to"] = None if target is None else {"mode": target[0], "outbound": target[1]}
        ui.emit_json(out)
        return
    if on:
        ui.say("cascade_turned_on")
        if st["routes"]["configured"]["direct"]:
            ui.warn("cascade_turned_on_direct", st["routes"]["configured"]["direct"], ctx.prog)
        if st["outbounds_up"] < st["outbounds_total"]:
            ui.warn("cascade_some_down", st["outbounds_total"] - st["outbounds_up"], ctx.prog)
        return
    if moved:
        ui.say("cascade_off_moved", len(moved), t("route_mode_direct") if target[0] == "direct"
               else t("route_mode_outbound", target[1]))
    pinned = st["routes"]["configured"]["outbound"]
    ui.say("cascade_turned_off_pinned" if pinned else "cascade_turned_off", pinned)


# ---------- команда route ----------
def _describe(view) -> tuple:
    """(маршрут, при отказе, сейчас) — для таблицы route."""
    mode, ob = view["mode"], view["outbound"]
    conf = t("route_mode_outbound", ob) if mode == "outbound" else t("route_mode_" + mode)
    fb = t("route_fb_" + view["fallback"]) if view["fallback"] else "—"
    e = view["effective"]
    now = (t("route_mode_outbound", e["outbound"]) if e["target"] == "outbound" else
           t("route_now_blocked") if e["target"] == "blocked" else t("route_mode_" + e["target"]))
    if e["reason"]:
        now += " (" + t("route_reason_" + e["reason"], ob) + ")"
    return conf, fb, now


def brief(view) -> str:
    """Короткая запись для list: настроенный маршрут, а если действует другое — и оно."""
    conf, _, now = _describe(view)
    e = view["effective"]
    same = e["target"] == view["mode"] and e["outbound"] == view["outbound"] and not e["reason"]
    return conf if same else f"{conf} → {now}"


def route_show(ctx, name=None):
    ctx.require_configured()
    clients = ctx.clients()
    if name is not None:
        clients = [c for c in clients if c["name"] == name]
        if not clients:
            raise Fail("client_not_found", name)
    views = route_views(ctx, ctx.clients())
    p = routes_plan(ctx)
    if ui.json_mode():
        if name is not None:
            ui.emit_json({"client": name, "route": views[name]})
        else:
            ui.emit_json({"cascade": enabled(ctx), "routes": [{"name": c["name"], "ips": c["ips"].split(),
                                                                 "route": views[c["name"]]} for c in clients]})
        return
    if not clients:
        ui.say("no_clients")
        return
    ui.table(t("route_header"), [[c["name"], *_describe(views[c["name"]])] for c in clients])
    for key, n in p["warnings"]:
        if name is None or n == name:
            ui.warn(key, n)
    if not enabled(ctx):
        ui.say("route_cascade_off_note")
    _warn_reserved(ctx)


def _warn_reserved(ctx):
    for r in outbound.rows(ctx):
        if r["name"] in route.RESERVED:
            ui.warn("ob_reserved_legacy", r["name"], outbound.conf_path(ctx, r), ctx.prog)


def route_fields(ctx, value, fallback, rows=None) -> dict:
    """--route/--fallback команды add → поля строки клиента. Резерв — только у закреплённого за outbound'ом."""
    rows = outbound.rows(ctx) if rows is None else rows
    mode, ob = route.resolve(value, {r["name"] for r in rows}) if value else ("cascade", None)
    if fallback and mode != "outbound":
        raise Fail("route_fallback_needs_outbound", value or "cascade", code=2)
    return route.encode(mode, ob, fallback)


def route_set(ctx, names, value, fallback):
    """route ИМЯ [ИМЯ ...] cascade|direct|OUTBOUND [--fallback X] или route ИМЯ --fallback X (только резерв).
    Все клиенты — под одной блокировкой и одной транзакцией nft: всё или ничего."""
    ctx.require_configured()
    clients = ctx.clients()
    by = {c["name"]: c for c in clients}
    names = list(dict.fromkeys(names))
    for n in names:
        if n not in by:
            raise Fail("client_not_found", n)
    rows = outbound.rows(ctx)
    new = {}
    for n in names:
        if value is None:                        # только резерв: клиент должен быть закреплён
            mode, ob, _ = route.parse(by[n])
            if mode != "outbound":
                raise Fail("route_fallback_needs_outbound", n, code=2)
            new[n] = route.encode("outbound", ob, fallback)
        else:
            fb = fallback
            if fb is None and value not in route.RESERVED:     # смена outbound'а без --fallback сохраняет
                pm, _, pfb = route.parse(by[n])                # прежний резерв; у cascade/direct резерва нет
                fb = pfb if pm == "outbound" else None
            new[n] = route_fields(ctx, value, fb, rows)
    updated = [dict(c, **new[c["name"]]) if c["name"] in new else c for c in clients]
    if ui.check_mode():
        ui.check_report(stage(ctx, check=True, clients=updated))
        return
    before = routes_plan(ctx, clients, rows)["eff"]
    stage(ctx, clients=updated)                  # правила — до записи файла: ошибка nft ничего не меняет
    ctx.save_clients(updated)
    sync(ctx, rebuild=False)
    after = routes_plan(ctx, updated, rows)
    changed = [n for n in names if before[n] != after["eff"][n]]
    for c in updated:
        if c["name"] in changed:
            forget_client(c)
    views = {c["name"]: route.view(c, after["eff"][c["name"]]) for c in updated if c["name"] in new}
    if ui.json_mode():
        ui.emit_json({"ok": True, "clients": [{"name": n, "route": views[n]} for n in names],
                      "connections_reset": changed})
        return
    on = enabled(ctx)
    for n in names:
        v = views[n]
        conf, fb, now = _describe(v)
        ui.say("route_set_fb" if v["mode"] == "outbound" else "route_set", n, conf, fb)
        if v["mode"] == "direct":
            ui.warn("route_direct_warn", n)
        if v["fallback"] == "direct":
            ui.warn("route_fallback_direct_warn", n, v["outbound"])
        if v["mode"] == "cascade" and not on:
            ui.say("route_saved_inactive", n)
        elif v["effective"]["reason"] and v["mode"] == "outbound":
            ui.say("route_now", n, now)
    for key, n in after["warnings"]:
        if n in new:
            ui.warn(key, n)
