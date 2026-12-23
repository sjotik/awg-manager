"""Cascade outbounds: wg/awg tunnels to exit servers (awg-manager only).

An outbound config is the exit server's client config. Only allowed keys with validated values are kept:
hooks (PreUp/PostUp/…), DNS, Table, FwMark and SaveConfig are dropped since awg-quick would run them as root.
The cascade sets routes, so Table = off and AllowedIPs = 0.0.0.0/0 (IPv4 only). The tunnel address is a single
IPv4 /32 (a prefix would make the kernel route that subnet through the outbound). Plain WireGuard runs on the
same awg-quick: without obfuscation parameters AmneziaWG is compatible with it.
"""

import contextlib
import ipaddress
import os
import re
import stat
import subprocess
import time
from datetime import date

from . import geo, limits, netutil, obstate, route, system, ui
from .clients import valid_name
from .i18n import t
from .store import read_csv, write_csv
from .util import EXIT_USAGE, Fail, atomic_write, run, run_ok

FIELDS = ["name", "id", "kind", "endpoint", "added", "address"]   # read by position: new fields go last
MAX_ID = 99                     # interface obN and the connection mark bits
MAX_CONF = 64 * 1024
U32 = 2 ** 32 - 1
SHOWN_VALUE = 60                # chars of a bad value echoed in errors

_KEY = r"[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]="
_NUM = r"[0-9]{1,10}"
# canonical key names and value checks (ASCII only: \d would accept other scripts' digits)
IFACE_KEYS = {
    "privatekey": ("PrivateKey", _KEY),
    "address": ("Address", None),                         # checked separately
    "mtu": ("MTU", r"[0-9]{3,4}"),
    **{k.lower(): (k, _NUM) for k in ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4")},
    **{k.lower(): (k, rf"{_NUM}(-{_NUM})?") for k in ("H1", "H2", "H3", "H4")},
    **{k.lower(): (k, r"[<>A-Za-z0-9 ]{1,4096}") for k in ("I1", "I2", "I3", "I4", "I5")},
}
PEER_KEYS = {
    "publickey": ("PublicKey", _KEY),
    "presharedkey": ("PresharedKey", _KEY),
    "endpoint": ("Endpoint", None),                       # checked separately
    "persistentkeepalive": ("PersistentKeepalive", r"[0-9]{1,5}"),
}
OBF = {"jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4", "i1", "i2", "i3", "i4", "i5"}
SECRET = ("PrivateKey", "PresharedKey")


# ---------- paths and registry ----------
def _dir(ctx):
    return os.path.join(ctx.etc, "outbounds")


def iface(row) -> str:
    return f"ob{row['id']}"


MTU_MIN, MTU_MAX = 576, 9000
DEFAULT_MTU = 1360              # the path to an exit can be narrower than 1500 (seen: 1392); override with MTU


def mtu(ctx, n) -> int:
    """MTU of outbound N from its config (may be hand-edited), DEFAULT_MTU if missing or invalid."""
    try:
        with open(os.path.join(_dir(ctx), f"ob{n}.conf"), encoding="utf-8", errors="replace") as f:
            m = re.search(r"^[ \t]*MTU[ \t]*=[ \t]*([0-9]{3,4})[ \t\r]*(?:#.*)?$", f.read(), re.M | re.I)
    except OSError:
        m = None
    v = int(m.group(1)) if m else DEFAULT_MTU
    return v if MTU_MIN <= v <= MTU_MAX else DEFAULT_MTU


def conf_path(ctx, row) -> str:
    return os.path.join(_dir(ctx), iface(row) + ".conf")


def unit(ctx, row) -> str:
    return f"{ctx.proto.package}-outbound@{iface(row)}.service"


def rows(ctx) -> list:
    """Registry; rows with a broken id (hand edits) are skipped."""
    items = read_csv(os.path.join(_dir(ctx), "outbounds.csv"), FIELDS)
    return [r for r in items if re.fullmatch(r"[1-9][0-9]?", r["id"])]


def _save(ctx, items):
    write_csv(os.path.join(_dir(ctx), "outbounds.csv"), FIELDS, items)


# ---------- config ----------
def _endpoint(v: str) -> str:
    m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9.-]{0,252}):([0-9]{1,5})", v)
    if not m or not limits.PORT_MIN <= int(m.group(2)) <= limits.PORT_MAX:
        raise Fail("ob_bad_value", "Endpoint", v)
    return v


def _address(v: str):
    """First IPv4 of Address → (address without prefix, whether other addresses were dropped)."""
    found = []
    for a in (x.strip() for x in v.split(",")):
        ip = netutil.parse_ipv4(a.split("/")[0]) if re.fullmatch(r"[0-9.]+(/[0-9]{1,2})?", a) else None
        if ip is not None:
            found.append(str(ip))
    if not found:
        raise Fail("ob_bad_conf", t("ob_no_ipv4"))
    return found[0], len(v.split(",")) > 1


def _ranges(i: dict):
    """Obfuscation numbers fit uint32, Jmin ≤ Jmax, H ranges ascending; MTU in range."""
    for k in ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4"):
        if k in i:
            nums = [int(x) for x in i[k].split("-")]
            if any(n > U32 for n in nums) or nums != sorted(nums):
                raise Fail("ob_bad_value", k, i[k])
    if "Jmin" in i and "Jmax" in i and int(i["Jmin"]) > int(i["Jmax"]):
        raise Fail("ob_bad_value", "Jmin/Jmax", f"{i['Jmin']}/{i['Jmax']}")
    if "MTU" in i and not MTU_MIN <= int(i["MTU"]) <= MTU_MAX:
        raise Fail("ob_bad_value", "MTU", i["MTU"])


def parse(text: str):
    """Client config text → (interface, peer, kind, dropped); Fail('ob_bad_conf'/'ob_bad_value') on errors.
    Messages show only key names and line numbers, never content: lines may hold keys."""
    sections, cur, dropped = [], None, []
    for n, line in enumerate(text.replace("\r", "").split("\n"), 1):
        s = line.split("#", 1)[0].strip()       # comments, also trailing ones (values never contain "#")
        if not s:
            continue
        head = re.fullmatch(r"\[\s*([A-Za-z]+)\s*\]", s)
        if head:
            cur = {"name": head.group(1).lower(), "kv": {}}
            sections.append(cur)
            continue
        if cur is None or "=" not in s:
            raise Fail("ob_bad_conf", t("ob_line", n))
        k, v = (x.strip() for x in s.split("=", 1))
        kl = k.lower()
        keys = IFACE_KEYS if cur["name"] == "interface" else PEER_KEYS if cur["name"] == "peer" else {}
        if kl == "address" and "address" in cur["kv"]:
            cur["kv"]["address"] += ", " + v
        elif kl in keys:
            cur["kv"].setdefault(kl, v)
        elif kl != "allowedips":
            dropped.append(k if re.fullmatch(r"[A-Za-z0-9]{1,32}", k) else t("ob_line", n))
    ifs = [x for x in sections if x["name"] == "interface"]
    peers = [x for x in sections if x["name"] == "peer"]
    if len(ifs) != 1 or len(peers) != 1:
        raise Fail("ob_bad_conf", t("ob_need_sections"))

    def checked(kv, keys, required):
        for k in required:
            if k not in kv:
                raise Fail("ob_bad_conf", t("ob_no_key", keys[k][0]))
        out = {}
        for k, v in kv.items():
            name, rx = keys[k]
            if rx and not re.fullmatch(rx, v):
                raise Fail("ob_bad_value", name, "***" if name in SECRET else v[:SHOWN_VALUE])
            out[name] = v
        return out

    i = checked(ifs[0]["kv"], IFACE_KEYS, ("privatekey", "address"))
    i["Address"], extra = _address(i["Address"])
    if extra:
        dropped.append("Address")
    _ranges(i)
    p = checked(peers[0]["kv"], PEER_KEYS, ("publickey", "endpoint"))
    p["Endpoint"] = _endpoint(p["Endpoint"])
    if int(p.get("PersistentKeepalive", 0)) > limits.KEEPALIVE_MAX:
        raise Fail("ob_bad_value", "PersistentKeepalive", p["PersistentKeepalive"])
    kind = "awg" if OBF & set(ifs[0]["kv"]) else "wg"
    return i, p, kind, dropped


def render(i: dict, p: dict) -> str:
    lines = ["[Interface]", "Table = off",
             *(f"{k} = {v}/32" if k == "Address" else f"{k} = {v}" for k, v in i.items()),
             "", "[Peer]", *(f"{k} = {v}" for k, v in p.items()), "AllowedIPs = 0.0.0.0/0"]
    return "\n".join(lines) + "\n"


def _read_conf(path) -> str:
    """Regular file of at most MAX_CONF only, so a FIFO or /dev/zero cannot hang the command."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        raise Fail("restore_no_file", path) from None
    except OSError as e:
        raise Fail("ob_conf_unreadable", path, e.strerror) from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise Fail("ob_conf_unreadable", path, t("ob_not_regular"))
    with os.fdopen(fd, "rb") as f:
        data = f.read(MAX_CONF + 1)
    if len(data) > MAX_CONF:
        raise Fail("ob_conf_unreadable", path, t("ob_too_big", MAX_CONF // 1024))
    return data.decode("utf-8", errors="replace")


def _check_address(ctx, addr, items):
    """The tunnel address must not clash with the client subnet, server addresses or other outbounds."""
    ip = ipaddress.IPv4Address(addr)
    if ip in ipaddress.IPv4Network(ctx.server()["subnet"], strict=False):
        raise Fail("ob_addr_conflict", addr, t("ob_addr_clients"))
    taken = {r["address"]: r["name"] for r in items if r["address"]}
    if addr in taken:
        raise Fail("ob_addr_conflict", addr, taken[addr])
    if re.search(rf"\binet {re.escape(addr)}/", run(["ip", "-4", "-o", "addr", "show"], check=False) or ""):
        raise Fail("ob_addr_conflict", addr, t("ob_addr_local"))


# ---------- state ----------
def states(ctx) -> dict:
    """{iface: {'handshake', 'rx', 'tx'}} in one call; a missing interface is down."""
    try:
        out = run([ctx.proto.tool, "show", "all", "dump"], env=ctx.proto.env())
    except (OSError, subprocess.CalledProcessError):
        return {}
    st = {}
    for line in out.splitlines():
        f = line.split("\t")
        if not re.fullmatch(r"ob[0-9]{1,2}", f[0]):
            continue
        st.setdefault(f[0], {"handshake": 0, "rx": 0, "tx": 0})
        # peer line: iface, key, psk, endpoint, ips, handshake, rx, tx, keepalive
        if len(f) == system.DUMP_PEER_FIELDS + 1 and f[5].isdigit():
            st[f[0]] = {"handshake": int(f[5]), "rx": int(f[6]), "tx": int(f[7])}
    return st


def _view(row, st, obs=None, best=None, pinned=(), geo_d=None) -> dict:
    s = st.get(iface(row))
    o = (obs or {}).get(int(row["id"]), {})
    cc, src = geo.country((geo_d or {}).get(row["name"]), row["endpoint"])
    return {"name": row["name"], "iface": iface(row), "kind": row["kind"], "endpoint": row["endpoint"],
            "country": cc, "country_src": src,
            "pinned_clients": list(pinned),
            "address": row["address"], "added": row["added"], "up": s is not None,
            "latest_handshake": (s or {}).get("handshake") or None,
            "rx_bytes": (s or {}).get("rx", 0), "tx_bytes": (s or {}).get("tx", 0),
            "alive": o.get("alive"), "latency_ms": o.get("avg", o.get("ms")), "selected": int(row["id"]) == best,
            "load_bps": o["rate"] * 8 if isinstance(o.get("rate"), int) else None,
            "share_pct": o.get("share") if isinstance(o.get("share"), int) else None}


# ---------- commands ----------
def add(ctx, name, path, on_saved=None, stage=None):
    """on_saved runs after saving and starting, before output (the cascade rebuilds its pick).
    stage(future registry) applies cascade rules before files are written (only checks with --check)."""
    ctx.require_configured()
    if not valid_name(name):
        raise Fail("bad_nick", name or "")
    if name in route.RESERVED:
        raise Fail("ob_name_reserved", name, code=EXIT_USAGE)
    items = rows(ctx)
    if any(r["name"] == name for r in items):
        raise Fail("ob_exists", name)
    i, p, kind, dropped = parse(_read_conf(path))
    _check_address(ctx, i["Address"], items)
    used = {r["id"] for r in items}
    n = next((n for n in range(1, MAX_ID + 1) if str(n) not in used and not system.iface_up(f"ob{n}")), None)
    if n is None:
        raise Fail("ob_too_many", MAX_ID)
    row = {"name": name, "id": str(n), "kind": kind, "endpoint": p["Endpoint"], "address": i["Address"],
           "added": date.today().isoformat()}
    res = stage([*items, row]) if stage else "skipped"
    if ui.check_mode():
        ui.check_report(res)
        return
    os.makedirs(_dir(ctx), mode=0o700, exist_ok=True)
    os.chmod(_dir(ctx), 0o700)
    atomic_write(conf_path(ctx, row), render(i, p))
    _save(ctx, [*items, row])

    # the tunnel alone is harmless without the cascade: no routes (Table = off), no traffic goes in
    system.systemctl("enable", "--now", unit(ctx, row), check=False)
    if on_saved:
        on_saved()
    if not ui.json_mode() and dropped:
        ui.warn("ob_dropped", ", ".join(dropped))
    if not system.unit_active(unit(ctx, row)):
        raise Fail("ob_start_failed", name, unit(ctx, row))       # the entry stays so it can be fixed
    with contextlib.suppress(Exception):        # a flag never fails the add; the cascade service retries
        geo.detect(ctx, name, row["endpoint"])  # country by server IP
    if ui.json_mode():
        ui.emit_json({"ok": True, "outbound": _view(row, states(ctx), geo_d=geo.read(ctx)),
                      "ignored_keys": dropped})
    else:
        ui.say("ob_added", name, t("ob_kind_" + kind), p["Endpoint"], iface(row))


def remove(ctx, name, stage=None):
    """An outbound with pinned clients is not removed (error lists them; --json: pinned_clients).
    stage: as in add."""
    ctx.require_configured()
    items = rows(ctx)
    row = next((r for r in items if r["name"] == name), None)
    if not row:
        raise Fail("ob_not_found", name)
    pinned = route.pinned(ctx.clients(), name)
    if pinned:
        raise Fail("ob_pinned", name, ", ".join(pinned), ctx.prog, " ".join(pinned),
                   extra={"pinned_clients": pinned})
    rest = [r for r in items if r is not row]
    if not rest and os.path.exists(os.path.join(ctx.etc, "cascade")):
        # with no outbounds an enabled cascade only blocks clients: decide where they go first
        raise Fail("ob_last_cascade", name, ctx.prog)
    res = stage(rest) if stage else "skipped"
    if ui.check_mode():
        ui.check_report(res)
        return
    system.systemctl("disable", "--now", unit(ctx, row), check=False)
    system.systemctl("reset-failed", unit(ctx, row), check=False)     # drop a failed unit from the list
    if system.iface_up(iface(row)):             # the unit did not stop it: take it down while the config exists
        run_ok([ctx.proto.quick, "down", conf_path(ctx, row)], env=ctx.proto.env())
        if system.iface_up(iface(row)):
            ui.warn("ob_still_up", iface(row), iface(row))
    if os.path.exists(conf_path(ctx, row)):
        os.unlink(conf_path(ctx, row))
    _save(ctx, rest)
    geo.forget(ctx, name)
    if ui.json_mode():
        ui.emit_json({"ok": True, "removed": name})
    else:
        ui.say("ob_removed", name)


def rename(ctx, old, new, stage=None):
    """Rename an outbound. Tunnel, unit and config are bound to the number (obN) and stay, traffic is not
    interrupted; registry, pinned client routes and country change. stage(registry, clients): as in add."""
    ctx.require_configured()
    items = rows(ctx)
    row = next((r for r in items if r["name"] == old), None)
    if not row:
        raise Fail("ob_not_found", old)
    if not valid_name(new):
        raise Fail("bad_nick", new or "")
    if new in route.RESERVED:
        raise Fail("ob_name_reserved", new, code=EXIT_USAGE)
    if new == old:
        raise Fail("ob_rename_same", old, code=EXIT_USAGE)
    if any(r["name"] == new for r in items):
        raise Fail("ob_exists", new)
    renamed = [dict(r, name=new) if r is row else r for r in items]
    clients = ctx.clients()
    moved = route.pinned(clients, old)
    new_clients = [dict(c, route=route.PREFIX + new) if c["name"] in moved else c for c in clients]
    res = stage(renamed, new_clients) if stage else "skipped"
    if ui.check_mode():
        ui.check_report(res)
        return
    # clients first, then the registry: if interrupted, clients point at a not-yet-existing name and use
    # their fallback rather than someone else's outbound; repeating the command completes it
    if moved:
        ctx.save_clients(new_clients)
    _save(ctx, renamed)
    geo.rename(ctx, old, new)
    if ui.json_mode():
        ui.emit_json({"ok": True, "renamed": old, "name": new, "pinned_clients": moved})
    else:
        ui.say("ob_renamed", old, new, iface(row))
        if moved:
            ui.say("ob_renamed_clients", len(moved), ", ".join(moved))


def set_country(ctx, name, value):
    """outbound geo NAME CODE sets the country by hand; auto goes back to detection."""
    ctx.require_configured()
    if not any(r["name"] == name for r in rows(ctx)):
        raise Fail("ob_not_found", name)
    v = value.strip().upper()
    if v != "AUTO" and not geo.CC.fullmatch(v):
        raise Fail("ob_geo_bad", value, code=EXIT_USAGE)
    if ui.check_mode():
        ui.check_report("skipped")
        return
    geo.set_manual(ctx, name, None if v == "AUTO" else v)
    if v == "AUTO":
        row = next(r for r in rows(ctx) if r["name"] == name)
        v = geo.detect(ctx, name, row["endpoint"]) or "AUTO"
    if ui.json_mode():
        ui.emit_json({"ok": True, "name": name, "country": None if v == "AUTO" else v})
    else:
        auto = value.strip().upper() == "AUTO"
        ui.say("ob_geo_set" if not auto else "ob_geo_found" if v != "AUTO" else "ob_geo_auto", name, v)


def list_(ctx):
    ctx.require_configured()
    items = rows(ctx)
    st = states(ctx) if items else {}
    obs = obstate.read(ctx) if items else {}
    best = obstate.selected(ctx, [int(r["id"]) for r in items], obs) if obs else None
    if obstate.mode(ctx) != "load":                 # the state may still be from load mode for one pass
        obs = {n: {**v, "share": None} for n, v in obs.items()}
    clients = ctx.clients() if ctx.proto.cascade else []
    pins = {r["name"]: route.pinned(clients, r["name"]) for r in items}
    geo_d = geo.read(ctx)
    if ui.json_mode():
        ui.emit_json({"outbounds": [_view(r, st, obs, best, pins[r["name"]], geo_d) for r in items]})
        return
    if not items:
        ui.say("ob_none", ctx.prog)
        return
    now = int(time.time())
    out = []
    for r in items:
        s = st.get(iface(r))
        hs = t("ob_down") if s is None else ui.ago(now - s["handshake"]) if s["handshake"] else t("never")
        o = obs.get(int(r["id"]), {})
        ms = o.get("avg", o.get("ms"))
        alive = "—" if o.get("alive") is None else t("ob_dead") if not o["alive"] else \
            t("ob_alive_ms", round(ms)) if ms is not None else t("ob_alive")
        if int(r["id"]) == best:
            alive += ", " + t("ob_selected")
        if isinstance(o.get("share"), int):
            alive += ", " + t("ob_share", o["share"])
        if pins[r["name"]]:
            alive += ", " + t("ob_pinned_n", len(pins[r["name"]]))
        cc = geo.country(geo_d.get(r["name"]), r["endpoint"])[0] or "—"
        out.append([r["name"], cc, iface(r), t("ob_kind_" + r["kind"]), r["endpoint"], alive, hs,
                    ui.fmt_bytes((s or {}).get("rx", 0)), ui.fmt_bytes((s or {}).get("tx", 0)), r["added"]])
    ui.table(t("ob_header"), out)
    for r in items:
        if r["name"] in route.RESERVED:
            ui.warn("ob_reserved_legacy", r["name"], conf_path(ctx, r), ctx.prog)


# ---------- lifecycle: package, restore, engine switch ----------
def start_all(ctx):
    """Enable and start tunnels of all registered outbounds that have a config."""
    if ctx.proto.cascade:
        for r in rows(ctx):
            if os.path.isfile(conf_path(ctx, r)):
                system.systemctl("enable", "--now", unit(ctx, r), check=False)


def stop_all(ctx):
    """Stop and disable outbound tunnels; configs stay."""
    if ctx.proto.cascade:
        for r in rows(ctx):
            system.systemctl("disable", "--now", unit(ctx, r), check=False)
