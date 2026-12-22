"""Cascade: client traffic reaches the internet only through outbounds (awg-manager only).

Data path:
  client → awg0 → [prerouting] a new connection not to the client subnet gets a conntrack mark (MASK bits)
                  = outbound number from chain pick; every packet gets the connection mark
          → [ip rule] fwmark N/MASK → table TABLE_BASE+N: default dev obN (set when the outbound comes up)
          → [forward] from awg0 only to outbounds and back to awg0, else drop: no pick, outbound down or no
                      route means clients are blocked, never sent direct; connections of a dead outbound
                      (set dead) are cut
          → [postrouting] masquerade on obN
Outbound MTU comes from its config (else outbound.DEFAULT_MTU) because the path to an exit may be narrower than
1500; MSS is clamped both ways (chain clamp) so clients do not depend on ICMP "fragmentation needed".
The exit of a connection is a hash of its addresses and ports, so packets that arrive before conntrack knows
the connection (DNS sends A and AAAA together from one port) share an exit; numgen would split them and
conntrack would drop one. Round robin (numgen inc) is used for TCP only, which starts with a single SYN.
A connection stays "new" until the first reply, so the pick applies only while unmarked; otherwise SYN
retries, slow pings and one-way UDP would hop between exits already bound by NAT.
New connections from an outbound (an untrusted exit) are refused; invalid packets are not forwarded to clients.
The server itself accepts invalid ones (probe replies through tunnels can look like that).
Enabled = file etc/cascade. The cascade unit installs the table early at boot, before the network, and before
every VPN start (ExecStartPre); if that fails the VPN does not start and clients never go direct.

Client routes (route.py): chain route sends a new connection to direct (DIRECT mark, main table, the server's
own NAT), blocked (no mark, cut in forward), pin (its outbound's mark) or the balancer (pick). The DIRECT mark
lets connections opened on a direct fallback live on after the outbound returns while other unmarked ones are
still cut. With cascade off but clients pinned to outbounds the table stays without pick and only pinned
clients (set guard) are barred from direct exit; with nothing pinned the table is removed.
etc/cascade-pinned marks that state for the units.
"""

import ipaddress
import json
import os
import re
import subprocess

from . import obstate, outbound, route, system, ui
from .i18n import t
from .util import EXIT_USAGE, Back, Fail, atomic_write, run, run_ok

SHIFT = 24
MASK = 0x7F << SHIFT            # our mark bits (0xff0000 belongs to Tailscale)
RULE_PRIO = 1000                # ip rule priority of outbound N: RULE_PRIO + N
FLOW = "ip saddr . ip daddr . meta l4proto . th sport . th dport"     # connection tuple for the pick hash
TABLE_BASE = 100                # routing table of outbound N: TABLE_BASE + N
DIRECT = MASK                   # "direct" connection mark: 127 is outside outbound numbers and has no ip rule
TCP_IP_HEADERS = 40             # MSS = MTU - IPv4 and TCP headers
RP_FILTER_LOOSE = "2"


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
    """The cascade table is needed: cascade on, or clients pinned to outbounds."""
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
    """One nft transaction (also used by the watcher) with the pick for new connections, the dead set, MSS clamp
    and client route groups.
    pick = {no.: weight}: shares by connection hash; gen inc = TCP round robin, the rest by hash; empty = new
    connections blocked (always empty with cascade off). MSS follows outbound MTUs (configs may change).
    Groups (direct, blocked, guard, pin) come from client routes. Elements are sorted and the hash seed comes from
    the kernel, so equal data gives equal text and the watcher can compare it."""
    T = nft_table(ctx)
    rows = outbound.rows(ctx) if rows is None else rows
    on = enabled(ctx) if on is None else on
    lines = [f"flush chain ip {T} pick", f"flush set ip {T} dead", f"flush chain ip {T} clamp"]
    lines += [f"flush set ip {T} {s}" for s in ("direct", "blocked", "guard")] + [f"flush map ip {T} pin"]
    for n in sorted(int(r["id"]) for r in rows):
        for way in (f'oifname "ob{n}"', f'iifname "ob{n}"'):
            mss = outbound.mtu(ctx, n) - TCP_IP_HEADERS
            lines.append(f"add rule ip {T} clamp {way} tcp option maxseg size set {mss}")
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
            lines.append(f"add rule ip {T} pick meta l4proto tcp ct mark set numgen inc mod {len(pick)} "
                         f"map {{ {m} }}")
            lines.append(f"add rule ip {T} pick meta l4proto != tcp ct mark set {by_hash}")
        else:
            lines.append(f"add rule ip {T} pick ct mark set {by_hash}")
    if dead:
        lines.append(f"add element ip {T} dead {{ {', '.join(f'{mark(n):#x}' for n in dead)} }}")
    try:
        p = route.plan(ctx.clients() if clients is None else clients, rows, dead, on, bool(pick))
    except (OSError, ValueError, KeyError, TypeError) as e:
        # a route error must not break the cascade (or the VPN at boot): everyone goes to the shared flow
        ui.warn("route_plan_failed", str(e))
        p = {"direct": [], "blocked": [], "guard": [], "pin": []}
    for s in ("direct", "blocked", "guard"):
        if p[s]:
            lines.append(f"add element ip {T} {s} {{ {', '.join(_elem(n) for n in p[s])} }}")
    if p["pin"]:
        pins = ", ".join(f"{_elem(n)} : {mark(i):#x}" for n, i in p["pin"])
        lines.append(f"add element ip {T} pin {{ {pins} }}")
    return "\n".join(lines) + "\n"


def _ruleset(ctx, ids, on=True) -> str:
    """The whole cascade table. Only generated values go in: numbers, the subnet from ipaddress, the validated
    client interface name. on False: cascade off, the table serves pinned clients only (no balancer, only set
    guard is barred from direct exit)."""
    T, cl = nft_table(ctx), ctx.iface
    net = ipaddress.IPv4Network(ctx.server()["subnet"], strict=False)
    names = ", ".join(f'"ob{n}"' for n in ids)
    ifs = f"elements = {{ {names} }}" if ids else ""
    if on:
        tail = f"""        ct mark and {MASK:#x} != 0 return
        jump pick
"""
        who = "ip saddr != @direct"
    else:
        tail = ""
        who = "ip saddr @guard"
    kill = f'iifname "{cl}" oifname != @obifs oifname != "{cl}" {who} ct mark and {MASK:#x} != {DIRECT:#x} counter drop'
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
    chain clamp {{ }}             # not "mss": a reserved word in nft 1.0.2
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
    """Full nft text (table + pick from the watcher state) for current or future data (commands apply rules
    before writing files); None if no table is needed."""
    clients = ctx.clients() if clients is None else clients
    rows = outbound.rows(ctx) if rows is None else rows
    on = enabled(ctx) if on is None else on
    if not (on or route.pinned(clients)):
        return None
    ids = sorted(int(r["id"]) for r in rows)
    pick, dead, gen = obstate.choice(ctx, ids, mode)
    return _ruleset(ctx, ids, on) + selection(ctx, pick, dead, gen, clients, rows, on)


def _err(e) -> str:
    return (getattr(e, "stderr", "") or str(e)).strip()


def _nft(text, check=False):
    """nft -f (or nft -c: the kernel validates the whole transaction and changes nothing)."""
    try:
        run(["nft", *(["-c"] if check else []), "-f", "-"], input=text)
    except (OSError, subprocess.CalledProcessError) as e:
        raise Fail("check_nft_failed" if check else "cascade_nft_failed", _err(e)) from None


def nft_apply(text):
    _nft(text)


def nft_check(text):
    _nft(text, check=True)


def stage(ctx, check=False, clients=None, rows=None, on=None, mode=None) -> str:
    """Apply rules for future data before files are written: an nft error leaves files and old rules intact
    (atomic transaction). check: only nft -c. If the table exists and only routes or the balancer mode change,
    just the selection transaction runs. → ok (applied/checked), none (no table needed; sync removes it after
    the files are written), skipped (no cascade: wg-manager or not configured)."""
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


# ---------- ip rules and routes ----------
def _rule_spec(n) -> list:
    return ["fwmark", f"{mark(n):#x}/{MASK:#x}", "lookup", str(table(n)), "priority", str(RULE_PRIO + n)]


def _our_rules() -> tuple:
    """(outbound numbers with correct rules, full specs of our stale or broken rules)."""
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
    """ip rules exactly for these outbounds: delete extras by full spec (never touching foreign ones), add missing."""
    good, bad = _our_rules()
    for spec in [*bad, *(_rule_spec(n) for n in good - set(ids))]:
        run(["ip", "rule", "del", *spec], check=False)
    try:
        for n in sorted(set(ids) - good):
            run(["ip", "rule", "add", *_rule_spec(n)])
    except (OSError, subprocess.CalledProcessError) as e:
        raise Fail("cascade_rule_failed", _err(e)) from None


def _mtu(ctx, n):
    """Set the outbound MTU from its config (awg-quick sets 1420, the path may be narrower).
    Failure is not a reason to leave the outbound without a route: the watcher retries."""
    want = outbound.mtu(ctx, n)
    try:
        with open(f"/sys/class/net/ob{n}/mtu") as f:
            if int(f.read()) == want:
                return
    except (OSError, ValueError):
        return
    run_ok(["ip", "link", "set", f"ob{n}", "mtu", str(want)])


def _route(ctx, n):
    """MTU, default route in the outbound table and loose rp_filter (replies come from outside addresses;
    the effective value is max(all, iface), and 2 is the maximum)."""
    name = f"ob{n}"
    _mtu(ctx, n)
    run(["ip", "route", "replace", "default", "dev", name, "table", str(table(n))])
    with open(f"/proc/sys/net/ipv4/conf/{name}/rp_filter", "w") as f:
        f.write(RP_FILTER_LOOSE)


def outbound_up(ctx, name):
    """ExecStartPost of an outbound unit: its route, and its ip rule while the cascade table is needed
    (systemd-networkd or others may have removed it)."""
    m = re.fullmatch(r"ob([1-9][0-9]?)", name)
    if not m:
        raise Fail("bad_args", "obN", code=EXIT_USAGE)
    n = int(m.group(1))
    _route(ctx, n)
    if active(ctx):
        good, _ = _our_rules()
        if n not in good:
            _sync_rules(sorted(good | {n}))


# ---------- ufw ----------
def _ufw_sync(ctx, ids):
    """ufw "awg0 → obN" rules exactly for these outbounds; ours are recognized by the comment
    (show added lists rules even with ufw inactive)."""
    if not system.ufw_present():
        return
    want = {(ctx.iface, f"ob{n}") for n in ids} if ids and system.manages_firewall(ctx.server()) else set()
    ours = rf"^ufw route allow in on (\S+) out on (ob[0-9]+) comment '{re.escape(ctx.proto.package)}'$"
    have = set(re.findall(ours, run(["ufw", "show", "added"], check=False), re.M))
    for i, o in have - want:
        run(["ufw", "--force", "route", "delete", "allow", "in", "on", i, "out", "on", o], check=False)
    for i, o in want - have:
        run(["ufw", "route", "allow", "in", "on", i, "out", "on", o, "comment", ctx.proto.package], check=False)


# ---------- applying ----------
def apply(ctx, firewall=True):
    """Apply the cascade for current data: table and pick in one transaction, then ip rules, routes of running
    outbounds and ufw. Until the ip rules exist marked traffic hits the main table and is blocked."""
    text = build(ctx)
    if text is None:
        return
    nft_apply(text)
    _finish(ctx, _ids(ctx), firewall)


def _finish(ctx, ids, firewall=True):
    _sync_rules(ids)
    for n in ids:                               # running ones get the route now, others from their unit
        if system.iface_up(f"ob{n}"):
            try:
                _route(ctx, n)
            except (OSError, subprocess.CalledProcessError):
                pass                            # interface exists but is not up yet (boot)
    if firewall:
        _ufw_sync(ctx, ids)


def teardown(ctx):
    """Remove the table, ip rules and ufw rules; flag files stay (prerm, restore, setup)."""
    run(["nft", "delete", "table", "ip", nft_table(ctx)], check=False)
    _sync_rules([])
    _ufw_sync(ctx, [])


def heal(ctx, ids) -> bool:
    """For the watcher: restore vanished cascade rules (nft flush, removed ip rules), routes and MTU of running
    outbounds. True if rules were restored."""
    healed = False
    if not run_ok(["nft", "list", "chain", "ip", nft_table(ctx), "clamp"]) or not set(ids) <= _our_rules()[0]:
        apply(ctx, firewall=False)
        healed = True
    routes = run(["ip", "-4", "-o", "route", "show", "table", "all", "default"], check=False)
    for n in ids:
        if f"dev ob{n} table {table(n)}" in routes:
            _mtu(ctx, n)                        # outbounds started by an older version have awg-quick's MTU
        elif system.iface_up(f"ob{n}"):
            try:
                _route(ctx, n)
            except (OSError, subprocess.CalledProcessError):
                pass
    return healed


def listing(ctx) -> str:
    """The cascade table without counters, so the watcher can see its pick is in place."""
    return run(["nft", "-s", "list", "table", "ip", nft_table(ctx)], check=False)


def forget(n):
    """Drop conntrack entries of a removed outbound N so the next packet picks another exit."""
    run_ok(["conntrack", "-D", "--mark", f"{mark(n)}/{MASK}"])


def forget_client(c):
    """Drop a client's conntrack entries after its effective route changed; otherwise marked ones keep the old
    path and unmarked ones hang until timeout. Connections to the server itself resume (nf_conntrack_tcp_loose)."""
    for n in route.nets(c):
        extra = [] if n.prefixlen == 32 else ["--mask-src", str(n.netmask)]
        run_ok(["conntrack", "-D", "-s", str(n.network_address), *extra])


def boot(ctx):
    """Cascade unit at boot and ExecStartPre of the VPN unit: table and ip rules (ufw keeps its own rules).
    An error exits non-zero and the VPN does not start."""
    if active(ctx) and ctx.configured():
        apply(ctx, firewall=False)


def _sync_flag(ctx, act):
    """etc/cascade-pinned (unit start condition): cascade off but pinned clients need the table."""
    want = act and not enabled(ctx)
    if want and not os.path.isfile(_pinned_flag(ctx)):
        atomic_write(_pinned_flag(ctx), "on\n")
    elif not want and os.path.isfile(_pinned_flag(ctx)):
        os.unlink(_pinned_flag(ctx))


def sync(ctx, rebuild=True):
    """Bring the system in line with the data (after on/off, outbound/route changes, install, restore, setup).
    rebuild False: keep an existing table (the command just applied the rules itself)."""
    if not ctx.proto.cascade or not ctx.configured():
        return
    act = active(ctx)
    _sync_flag(ctx, act)
    if act:
        if rebuild or not _table_present(ctx):
            apply(ctx)
        else:
            _finish(ctx, _ids(ctx))
        for u in (unit(ctx), obstate.unit(ctx)):  # the cascade unit restarts along with nftables.service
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


# ---------- state ----------
def _table_present(ctx) -> bool:
    return run_ok(["nft", "list", "table", "ip", nft_table(ctx)])


def _up(ctx, ids) -> list:
    st = outbound.states(ctx) if ids else {}
    return [n for n in ids if f"ob{n}" in st]


def routes_plan(ctx, clients=None, rows=None, on=None) -> dict:
    """Effective client routes (route.plan) for current or future data and the watcher state."""
    clients = ctx.clients() if clients is None else clients
    rows = outbound.rows(ctx) if rows is None else rows
    on = enabled(ctx) if on is None else on
    pick, dead, _ = obstate.choice(ctx, sorted(int(r["id"]) for r in rows))
    return route.plan(clients, rows, dead, on, bool(pick))


def route_views(ctx, clients=None) -> dict:
    """{client name: route object for JSON}."""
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
            "outbounds_alive": sum(bool(obs.get(n, {}).get("alive")) for n in ids) if obs else None,
            "selected": _name(ctx, obstate.selected(ctx, ids, obs)) if obs and on else None,
            "routes": route.summary(clients, p["eff"])}


def _name(ctx, n):
    return None if n is None else next((r["name"] for r in outbound.rows(ctx) if r["id"] == str(n)), f"ob{n}")


def _routes_text(r) -> str:
    """", clients: direct N, own outbound M, on fallback K" — only when special routes exist."""
    if not (r["configured"]["direct"] or r["configured"]["outbound"]):
        return ""
    s = ", " + t("cascade_routes_v", r["effective"]["direct"], r["effective"]["outbound"])
    if r["effective"]["blocked"]:
        s += ", " + t("cascade_routes_blocked_v", r["effective"]["blocked"])
    if r["fallback_active"]:
        s += ", " + t("cascade_routes_fb_v", r["fallback_active"])
    return s


def text(st, prog) -> str:
    if not st["enabled"] and not st.get("active"):
        return t("cascade_off")
    alive = (t("cascade_alive_v", st["outbounds_alive"]) if st["outbounds_alive"] is not None
             else t("cascade_probing") if st["observer"] else t("cascade_no_observer"))
    if not st["enabled"]:
        s = t("cascade_off_pinned_v", st["routes"]["configured"]["outbound"]) + ", " + alive
        s += _routes_text(st["routes"])
        return s if st["rules_ok"] else s + " — " + t("cascade_no_rules_pinned")
    s = t("cascade_on_v", st["outbounds_total"], st["outbounds_up"]) + ", " + alive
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
    """cascade off on a terminal: where clients with route cascade go (direct or an outbound)."""
    items = [("direct", None), *(("outbound", r["name"]) for r in rows if r["name"] not in route.RESERVED)]
    print(t("cascade_off_q_to", n))

    def label(x):
        return t("route_mode_direct_long") if x[0] == "direct" else t("route_mode_outbound", x[1])
    try:
        return ui.pick(items, label, "q_number")
    except Back:
        return None


def turn(ctx, on: bool, to=None):
    """cascade on only enables; client routes stay. cascade off stops the balancer, so clients with route
    cascade need a new place (--to direct|OUTBOUND, asked on a terminal) written permanently (an outbound with
    fallback blocked). Pinned clients keep working."""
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
                raise Fail("cascade_off_need_to", len(pool), ctx.prog, code=EXIT_USAGE)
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
    stage(ctx, clients=clients, on=on)            # rules for the future state before files are written
    if on:
        atomic_write(_flag(ctx), "on\n")
    elif was:
        os.unlink(_flag(ctx))
    if moved:
        ctx.save_clients(clients)
    try:
        sync(ctx)
    except Fail:
        if on and not was:                       # do not leave a just-enabled cascade without rules
            os.unlink(_flag(ctx))
            try:
                sync(ctx)
            except Fail:
                teardown(ctx)
        raise
    st = state(ctx)                             # open connections stay on their paths, new ones follow routes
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


# ---------- route command ----------
def _describe(view) -> tuple:
    """(route, fallback, now) for the route table."""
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
    """Short form for list: the configured route, plus the effective one if different."""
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
    every = ctx.clients()
    views = route_views(ctx, every)
    p = routes_plan(ctx, every)
    if ui.json_mode():
        if name is not None:
            ui.emit_json({"client": name, "route": views[name]})
        else:
            ui.emit_json({"cascade": enabled(ctx), "routes": [
                {"name": c["name"], "ips": c["ips"].split(), "route": views[c["name"]]} for c in clients]})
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
    """add --route/--fallback → client row fields; a fallback only for a pinned client."""
    rows = outbound.rows(ctx) if rows is None else rows
    mode, ob = route.resolve(value, {r["name"] for r in rows}) if value else ("cascade", None)
    if fallback and mode != "outbound":
        raise Fail("route_fallback_needs_outbound", value or "cascade", code=EXIT_USAGE)
    return route.encode(mode, ob, fallback)


def route_set(ctx, names, value, fallback):
    """route NAME [NAME ...] cascade|direct|OUTBOUND [--fallback X], or route NAME --fallback X.
    All clients under one lock and one nft transaction: all or nothing."""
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
        if value is None:                        # fallback only: the client must be pinned
            mode, ob, _ = route.parse(by[n])
            if mode != "outbound":
                raise Fail("route_fallback_needs_outbound", n, code=EXIT_USAGE)
            new[n] = route.encode("outbound", ob, fallback)
        else:
            fb = fallback
            if fb is None and value not in route.RESERVED:     # changing the outbound keeps the old fallback
                pm, _, pfb = route.parse(by[n])
                fb = pfb if pm == "outbound" else None
            new[n] = route_fields(ctx, value, fb, rows)
    updated = [dict(c, **new[c["name"]]) if c["name"] in new else c for c in clients]
    if ui.check_mode():
        ui.check_report(stage(ctx, check=True, clients=updated))
        return
    before = routes_plan(ctx, clients, rows)["eff"]
    stage(ctx, clients=updated)                  # rules first: an nft error changes nothing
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
