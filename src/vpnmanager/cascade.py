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
"""

import ipaddress
import json
import os
import re
import subprocess

from . import obstate, outbound, system, ui
from .i18n import t
from .util import Fail, atomic_write, run, run_ok

SHIFT = 24
MASK = 0x7F << SHIFT            # свои биты метки (0xff0000 занят Tailscale)
RULE_PRIO = 1000                # приоритет ip rule outbound'а N: RULE_PRIO + N
FLOW = "ip saddr . ip daddr . meta l4proto . th sport . th dport"     # соединение для хеша выбора
TABLE_BASE = 100                # таблица маршрутов outbound'а N: TABLE_BASE + N


def mark(n: int) -> int:
    return n << SHIFT


def table(n: int) -> int:
    return TABLE_BASE + n


def _flag(ctx):
    return os.path.join(ctx.etc, "cascade")


def enabled(ctx) -> bool:
    return ctx.proto.cascade and os.path.isfile(_flag(ctx))


def nft_table(ctx) -> str:
    return f"{ctx.proto.nft_prefix}-cascade"


def unit(ctx) -> str:
    return f"{ctx.proto.package}-cascade.service"


def _ids(ctx) -> list:
    return sorted(int(r["id"]) for r in outbound.rows(ctx))


# ---------- nftables ----------
def selection(ctx, pick: dict, dead=(), gen="random") -> str:
    """Выбор для новых соединений и мёртвые outbound'ы — одной транзакцией nft (её применяет и наблюдатель).
    pick — {номер: вес} куда новые соединения (живые, но не выбранные сюда не входят и свои соединения сохраняют);
    доли — по хешу соединения (у каждого нового соединения свой порт — распределение случайное); gen inc —
    новые TCP-соединения по кругу, остальное по хешу; пусто — цепочка пуста, новые соединения блокируются.
    Здесь же MSS по MTU outbound'ов (ядро MSS только уменьшает): MTU в конфиге мог смениться.
    Затравка хеша — случайная, от ядра: текст при том же выборе одинаков, наблюдатель сравнивает его с прежним."""
    T = nft_table(ctx)
    lines = [f"flush chain ip {T} pick", f"flush set ip {T} dead", f"flush chain ip {T} clamp"]
    for n in _ids(ctx):
        for way in (f'oifname "ob{n}"', f'iifname "ob{n}"'):
            lines.append(f"add rule ip {T} clamp {way} tcp option maxseg size set {outbound.mtu(ctx, n) - 40}")
    pick = {int(n): int(w) for n, w in pick.items() if int(w) > 0}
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
    return "\n".join(lines) + "\n"


def _ruleset(ctx, ids) -> str:
    """Таблица каскада целиком. В текст попадают только сгенерированные значения: номера, подсеть из ipaddress,
    проверенное имя интерфейса клиентов."""
    T, cl = nft_table(ctx), ctx.iface
    net = ipaddress.IPv4Network(ctx.server()["subnet"], strict=False)
    names = ", ".join(f'"ob{n}"' for n in ids)
    ifs = f"elements = {{ {names} }}" if ids else ""
    return f"""add table ip {T}
delete table ip {T}
table ip {T} {{
    set obifs {{ type ifname; {ifs} }}
    set dead {{ type mark; }}
    chain pick {{ }}
    chain clamp {{ }}             # не «mss»: в nft 1.0.2 это зарезервированное слово
    chain prerouting {{
        type filter hook prerouting priority mangle; policy accept;
        iifname "{cl}" ip daddr != {net} ct state new ct mark and {MASK:#x} == 0 jump pick
        iifname "{cl}" ct mark and {MASK:#x} != 0 meta mark set ct mark and {MASK:#x}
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
        iifname "{cl}" oifname @obifs tcp flags syn / syn,rst jump clamp
        iifname @obifs oifname "{cl}" tcp flags syn / syn,rst jump clamp
        iifname "{cl}" oifname != @obifs oifname != "{cl}" counter drop
    }}
    chain postrouting {{
        type nat hook postrouting priority srcnat; policy accept;
        oifname @obifs masquerade
    }}
}}
"""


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
    """ExecStartPost службы outbound'а: маршрут; при включённом каскаде — и его ip rule
    (вдруг их снял systemd-networkd или кто-то ещё)."""
    m = re.fullmatch(r"ob([1-9][0-9]?)", name)
    if not m:
        raise Fail("bad_args", "obN", code=2)
    n = int(m.group(1))
    _route(ctx, n)
    if enabled(ctx):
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
    """Поставить каскад по текущему списку outbound'ов: таблица и выбор (по состоянию наблюдателя) одной
    транзакцией, затем ip rule, маршруты поднятых outbound'ов и ufw. До ip rule помеченный трафик идёт
    в основную таблицу и блокируется."""
    ids = _ids(ctx)
    try:
        run(["nft", "-f", "-"], input=_ruleset(ctx, ids) + selection(ctx, *obstate.choice(ctx, ids)))
    except (OSError, subprocess.CalledProcessError) as e:
        raise Fail("cascade_nft_failed", (getattr(e, "stderr", "") or str(e)).strip()) from None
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
    """Снять таблицу, ip rule и разрешения ufw. Файл включённости не трогается (prerm, restore, setup)."""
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


def boot(ctx):
    """Служба каскада при загрузке и ExecStartPre основной службы: таблица и ip rule (правила ufw хранит сам ufw).
    Ошибка — код возврата не 0, и VPN не запустится."""
    if enabled(ctx) and ctx.configured():
        apply(ctx, firewall=False)


def sync(ctx):
    """Привести систему к файлу включённости: после on/off, изменения outbound'ов, установки пакета, restore, setup."""
    if not ctx.proto.cascade or not ctx.configured():
        return
    if enabled(ctx):
        apply(ctx)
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


def state(ctx) -> dict:
    ids = _ids(ctx)
    on = enabled(ctx)
    rules_ok = on and _table_present(ctx) and set(ids) <= _our_rules()[0]
    obs = obstate.read(ctx) if on else {}
    return {"enabled": on, "rules_ok": rules_ok, "outbounds_total": len(ids), "outbounds_up": len(_up(ctx, ids)),
            "balancer": obstate.mode(ctx), "observer": on and system.unit_active(obstate.unit(ctx)),
            "outbounds_alive": sum(1 for n in ids if obs.get(n, {}).get("alive")) if obs else None,
            "selected": _name(ctx, obstate.selected(ctx, ids, obs)) if obs else None}


def _name(ctx, n):
    return None if n is None else next((r["name"] for r in outbound.rows(ctx) if r["id"] == str(n)), f"ob{n}")


def text(st, prog) -> str:
    if not st["enabled"]:
        return t("cascade_off")
    s = t("cascade_on_v", st["outbounds_total"], st["outbounds_up"])
    s += ", " + (t("cascade_alive_v", st["outbounds_alive"]) if st["outbounds_alive"] is not None
                 else t("cascade_probing") if st["observer"] else t("cascade_no_observer"))
    s += ", " + t("cascade_mode_v", t("bal_mode_" + st["balancer"]))
    if st["selected"]:
        s += ", " + t("cascade_selected_v", st["selected"])
    return s if st["rules_ok"] else s + " — " + t("cascade_no_rules", prog)


def show(ctx):
    ctx.require_configured()
    st = state(ctx)
    if ui.json_mode():
        ui.emit_json({"cascade": st})
    else:
        print(f"{t('st_cascade')}: {text(st, ctx.prog)}")


def turn(ctx, on: bool):
    ctx.require_configured()
    if on and not outbound.rows(ctx):
        raise Fail("cascade_no_outbounds", ctx.prog)
    was = enabled(ctx)
    if on:
        atomic_write(_flag(ctx), "on\n")
    elif was:
        os.unlink(_flag(ctx))
    try:
        sync(ctx)
    except Fail:
        if on and not was:                       # только что включённый без правил не оставлять
            os.unlink(_flag(ctx))
            teardown(ctx)
        raise
    st = state(ctx)
    if ui.json_mode():
        ui.emit_json({"ok": True, "cascade": st})
        return
    ui.say("cascade_turned_on" if on else "cascade_turned_off")
    if on and st["outbounds_up"] < st["outbounds_total"]:
        ui.warn("cascade_some_down", st["outbounds_total"] - st["outbounds_up"], ctx.prog)
