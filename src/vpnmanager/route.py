"""Client route: cascade (balancer), direct (from this server) or a pinned outbound (awg-manager only).

Stored as the last two clients.csv columns: route = cascade | direct | outbound:NAME (empty/garbage = cascade),
fallback = blocked | cascade | direct for when the pinned outbound is dead or gone (empty/garbage = blocked).
Outbounds are referenced by name (numbers are reused); the outbound: prefix keeps an outbound named "direct"
from 0.2.0 unambiguous.

No back imports (like obstate.py): clients, outbound registry, dead set and cascade state come in as arguments.
"""

import ipaddress

from .util import EXIT_USAGE, Fail

MODES = ("cascade", "direct")                   # route keywords besides an outbound name
FALLBACKS = ("blocked", "cascade", "direct")
DEFAULT_FALLBACK = "blocked"
RESERVED = ("cascade", "direct", "blocked")     # outbound names that would clash with keywords
PREFIX = "outbound:"


def parse(c) -> tuple:
    """Client row → (mode, outbound name or None, fallback — only for pinned clients, else None)."""
    r = (c.get("route") or "").strip()
    if r == "direct":
        return "direct", None, None
    if r.startswith(PREFIX) and r[len(PREFIX):]:
        fb = (c.get("fallback") or "").strip()
        return "outbound", r[len(PREFIX):], fb if fb in FALLBACKS else DEFAULT_FALLBACK
    return "cascade", None, None


def encode(mode, ob=None, fallback=None) -> dict:
    """(mode, outbound, fallback) → client row fields. The fallback is always written explicitly so a future
    default change does not alter configured clients."""
    if mode == "outbound":
        return {"route": PREFIX + ob, "fallback": fallback or DEFAULT_FALLBACK}
    return {"route": "direct" if mode == "direct" else "cascade", "fallback": ""}


def pinned(clients, ob=None) -> list:
    """Names of clients pinned to outbound ob (None: to any)."""
    return [c["name"] for c in clients
            if (r := parse(c))[0] == "outbound" and (ob is None or r[1] == ob)]


def resolve(value, ob_names, allow_cascade=True) -> tuple:
    """Route value from a command → (mode, outbound): keywords first, then outbound names. A keyword that is
    also a 0.2.0 outbound name is refused with a hint to recreate the outbound."""
    v = (value or "").strip()
    if v in RESERVED and v in ob_names:
        raise Fail("route_ambiguous", v, v)
    if v == "direct" or (v == "cascade" and allow_cascade):
        return v, None
    if v in RESERVED:
        raise Fail("route_bad_value", v, code=EXIT_USAGE)
    if v not in ob_names:
        raise Fail("route_ob_not_found", v, ", ".join(sorted(n for n in ob_names if n not in RESERVED)) or "—")
    return "outbound", v


def nets(c) -> list:
    """Client IPv4 networks from ips as stored (/32, or a prefix for imported clients with networks behind)."""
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
    """Route in effect: (target cascade|direct|outbound|blocked, outbound, reason).
    reason: None | cascade_off | all_dead | outbound_dead | outbound_missing. Unprobed counts as alive.
    With cascade off there is no balancer: route cascade goes direct, while fallback cascade blocks
    (a pinned client must never silently expose this server's address)."""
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
    """Effective routes of all clients and nft address groups:
    {'eff': {name: (target, outbound, reason)}, 'direct': [net], 'blocked': [net], 'pin': [(net, outbound no.)],
    'guard': [net], 'warnings': [(key, name)]}. guard = pinned clients with a working outbound (the only ones
    barred from direct exit while cascade is off). Overlapping networks: the first client in the file wins and
    the rest are skipped with a warning, since nft would reject the whole transaction and the VPN would not start."""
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
            continue                            # shared flow: balancer (or plain routing when cascade is off)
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
    """Route for JSON: configured and effective."""
    mode, ob, fb = parse(c)
    target, eob, reason = eff
    return {"mode": mode, "outbound": ob, "fallback": fb,
            "effective": {"target": target, "outbound": eob, "reason": reason}}


def summary(clients, eff) -> dict:
    """Summary for cascade/status: clients per configured and effective route."""
    conf = {"cascade": 0, "direct": 0, "outbound": 0}
    now = {"cascade": 0, "direct": 0, "outbound": 0, "blocked": 0}
    fb = 0
    for c in clients:
        conf[parse(c)[0]] += 1
        target, _, reason = eff.get(c["name"], ("cascade", None, None))
        now[target] += 1
        fb += reason in ("outbound_dead", "outbound_missing")
    return {"configured": conf, "effective": now, "fallback_active": fb}
