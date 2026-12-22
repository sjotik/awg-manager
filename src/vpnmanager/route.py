"""Маршрут клиента: cascade (балансер), direct (прямо с этого сервера) или свой outbound (только awg-manager).

Хранится в clients.csv двумя колонками в конце: route — cascade | direct | outbound:ИМЯ (пусто или мусор —
cascade), fallback — blocked | cascade | direct (что делать, когда outbound клиента мёртв или его нет; пусто или
мусор — blocked). Outbound — по имени, а не по номеру: номера переиспользуются, имя уникально. Префикс outbound:
делает запись однозначной и для outbound'а с именем direct, оставшегося от 0.2.0.

Без обратных импортов (как obstate.py): данные (клиенты, реестр outbound'ов, мёртвые, включён ли каскад)
передаются аргументами, модуль только считает.
"""

import ipaddress

from .util import Fail

MODES = ("cascade", "direct")                   # ключевые слова маршрута, кроме имени outbound'а
FALLBACKS = ("blocked", "cascade", "direct")
DEFAULT_FALLBACK = "blocked"
RESERVED = ("cascade", "direct", "blocked")     # такие имена outbound'ов не даются: совпали бы с ключевыми словами
PREFIX = "outbound:"


def parse(c) -> tuple:
    """Строка клиента → (mode, outbound, fallback): mode cascade | direct | outbound; outbound — имя или None;
    fallback — значение только у закреплённого за outbound'ом, иначе None."""
    r = (c.get("route") or "").strip()
    if r == "direct":
        return "direct", None, None
    if r.startswith(PREFIX) and r[len(PREFIX):]:
        fb = (c.get("fallback") or "").strip()
        return "outbound", r[len(PREFIX):], fb if fb in FALLBACKS else DEFAULT_FALLBACK
    return "cascade", None, None


def encode(mode, ob=None, fallback=None) -> dict:
    """(mode, outbound, fallback) → поля строки клиента. Резерв у закреплённого пишется явно: будущая смена
    умолчания в коде не поменяет поведение уже настроенных клиентов."""
    if mode == "outbound":
        return {"route": PREFIX + ob, "fallback": fallback or DEFAULT_FALLBACK}
    return {"route": "direct" if mode == "direct" else "cascade", "fallback": ""}


def pinned(clients, ob=None) -> list:
    """Имена клиентов, закреплённых за outbound'ом ob (None — за любым)."""
    out = []
    for c in clients:
        m, o, _ = parse(c)
        if m == "outbound" and (ob is None or o == ob):
            out.append(c["name"])
    return out


def resolve(value, ob_names, allow_cascade=True) -> tuple:
    """Значение маршрута из команды → (mode, outbound). Сначала ключевые слова, затем имя outbound'а.
    Ключевое слово, совпавшее с именем outbound'а из 0.2.0, — отказ с подсказкой пересоздать outbound:
    молча выбрать одно из двух значений нельзя."""
    v = (value or "").strip()
    if v in RESERVED and v in ob_names:
        raise Fail("route_ambiguous", v, v)
    if v == "direct" or (v == "cascade" and allow_cascade):
        return v, None
    if v in RESERVED:
        raise Fail("route_bad_value", v, code=2)
    if v not in ob_names:
        raise Fail("route_ob_not_found", v, ", ".join(sorted(n for n in ob_names if n not in RESERVED)) or "—")
    return "outbound", v


def nets(c) -> list:
    """IPv4-сети клиента из ips (как есть: /32 или префикс — у подхваченных бывают сети за клиентом)."""
    out = []
    for x in (c.get("ips") or "").split():
        try:
            n = ipaddress.ip_network(x, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            out.append(n)
    return out


def effective(mode, ob, fallback, ids_by_name, dead, on, pick_ok) -> tuple:
    """Что действует сейчас: (target, outbound, reason). target cascade | direct | outbound | blocked.
    reason: None | cascade_off | all_dead | outbound_dead | outbound_missing.
    Непроверенный outbound считается живым (как в obstate.choice). Каскад выключен — балансера нет: маршрут
    cascade выходит напрямую (как без каскада), а резерв cascade — блокировка (закреплённый клиент не должен
    молча светить адрес этого сервера)."""
    if mode == "direct":
        return "direct", None, None
    if mode == "cascade":
        if not on:
            return "direct", None, "cascade_off"
        return ("cascade", None, None) if pick_ok else ("blocked", None, "all_dead")
    n = ids_by_name.get(ob)
    if n is not None and n not in dead:
        return "outbound", ob, None
    reason = "outbound_dead" if n is not None else "outbound_missing"
    if fallback == "direct":
        return "direct", None, reason
    if fallback == "cascade" and on and pick_ok:
        return "cascade", None, reason
    return "blocked", None, reason


def plan(clients, rows, dead, on, pick_ok) -> dict:
    """Действующие маршруты всех клиентов и группы адресов для nft.
    Возвращает {'eff': {имя: (target, outbound, reason)}, 'direct': [сеть], 'blocked': [сеть],
    'pin': [(сеть, номер outbound'а)], 'guard': [сеть], 'warnings': [(ключ, имя)]}.
    guard — адреса закреплённых, чей outbound работает: при выключенном каскаде только они под запретом
    прямого выхода. Пересечения сетей между клиентами в группах — первый по порядку в файле выигрывает,
    остальные пропускаются с предупреждением: иначе nft отклонил бы всю транзакцию, а провал правил при
    загрузке — это VPN, который не запустился."""
    ids_by_name = {r["name"]: int(r["id"]) for r in rows}
    dead = set(dead)
    out = {"eff": {}, "direct": [], "blocked": [], "pin": [], "guard": [], "warnings": []}
    taken = []
    for c in clients:
        mode, ob, fb = parse(c)
        target, eob, reason = effective(mode, ob, fb, ids_by_name, dead, on, pick_ok)
        out["eff"][c["name"]] = (target, eob, reason)
        group = ("direct" if target == "direct" and not (mode == "cascade" and not on) else
                 "pin" if target == "outbound" else
                 "blocked" if target == "blocked" and mode == "outbound" else None)
        if group is None:
            continue                            # общий поток: балансер (или без каскада — как без него)
        ns = nets(c)
        if not ns:
            out["warnings"].append(("route_no_ipv4", c["name"]))
            continue
        if any(n.overlaps(t) for n in ns for t in taken):
            out["warnings"].append(("route_overlap", c["name"]))
            continue
        taken += ns
        if group == "pin":
            out["pin"] += [(n, ids_by_name[eob]) for n in ns]
            out["guard"] += ns
        else:
            out[group] += ns
    for k in ("direct", "blocked", "guard"):
        out[k].sort()
    out["pin"].sort()
    return out


def view(c, eff) -> dict:
    """Объект маршрута для JSON: настроенный и действующий."""
    mode, ob, fb = parse(c)
    target, eob, reason = eff
    return {"mode": mode, "outbound": ob, "fallback": fb,
            "effective": {"target": target, "outbound": eob, "reason": reason}}


def summary(clients, eff) -> dict:
    """Сводка для cascade/status: сколько клиентов с каким маршрутом настроено и что действует."""
    conf = {"cascade": 0, "direct": 0, "outbound": 0}
    now = {"cascade": 0, "direct": 0, "outbound": 0, "blocked": 0}
    fb = 0
    for c in clients:
        conf[parse(c)[0]] += 1
        target, _, reason = eff.get(c["name"], ("cascade", None, None))
        now[target] += 1
        fb += reason in ("outbound_dead", "outbound_missing")
    return {"configured": conf, "effective": now, "fallback_active": fb}
