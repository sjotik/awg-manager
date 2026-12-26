"""Maintenance: config, rename, reissue, status, backup, restore."""

import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import time
from datetime import date, datetime, timezone

from . import (
    __version__,
    balancer,
    cascade,
    conf,
    engine,
    firewall,
    i18n,
    kmod,
    limits,
    netutil,
    obstate,
    outbound,
    system,
    traffic,
    ui,
)
from .clients import client_conf_text, public_view, valid_name
from .i18n import t
from .setup import backup as setup_backup
from .util import EXIT_USAGE, Fail, atomic_write, read_text, run

MIN_COLLECT_INTERVAL = 300      # collect_interval floor, seconds (the timer fires every 5 min)
HOOK_TAIL = 200                 # chars of each foreign hook shown in warnings

# ---------- config ----------
CONFIG_KEYS = ["lang", "qr", "default_dns", "keepalive", "endpoint", "collect_interval", "history_days"]
CASCADE_KEYS = ["probe_targets"]


def _dns(value):
    d = netutil.parse_dns(value)
    return ",".join(d) if d else None


def _probe_targets(value):
    """1–4 IPv4 addresses or host names, not addresses of this server."""
    d = balancer.parse_targets(value, balancer.local_addresses())
    return ",".join(d) if d else None


VALIDATORS = {
    "lang": lambda v: v if v in ("ru", "en") else None,
    "qr": lambda v: v if v in ("yes", "no") else None,
    "default_dns": _dns,
    "keepalive": lambda v: v if v.isdigit() and int(v) <= limits.KEEPALIVE_MAX else None,
    "endpoint": lambda v: v if netutil.valid_endpoint(v) else None,
    "collect_interval": lambda v: v.strip() if traffic.parse_interval(v) >= MIN_COLLECT_INTERVAL else None,
    "history_days": lambda v: v if v.isdigit() else None,
    "probe_targets": _probe_targets,
}


def config_keys_all() -> list:
    """Every config key of either protocol (for the journal: a key is logged only if it is a known word)."""
    return CONFIG_KEYS + CASCADE_KEYS


def config_keys(ctx) -> list:
    return CONFIG_KEYS + (CASCADE_KEYS if ctx.proto.cascade else [])


def config_values(ctx) -> dict:
    c = ctx.config()
    keys = config_keys(ctx)
    out = {k: c.get(k, "") for k in keys if k != "endpoint"}
    out["endpoint"] = ctx.server().get("endpoint", "") if ctx.configured() else ""
    if "probe_targets" in keys:
        out["probe_targets"] = ",".join(balancer.targets(ctx))
    return {k: out[k] for k in keys}


def config_cmd(ctx, action, key=None, value=None):
    ctx.require_configured()
    vals = config_values(ctx)
    if action == "list":
        if ui.json_mode():
            ui.emit_json({"config": vals})
        else:
            ui.table(t("config_header"), [[k, v, t("cfg_" + k)] for k, v in vals.items()])
        return
    if key not in config_keys(ctx):
        raise Fail("config_unknown_key", key, ", ".join(config_keys(ctx)), code=EXIT_USAGE)
    if action == "get":
        if ui.json_mode():
            ui.emit_json({key: vals[key]})
        else:
            print(vals[key])
        return
    v = VALIDATORS[key](value or "")
    if v is None:
        raise Fail("config_bad_value", key, value, t("cfg_" + key), code=EXIT_USAGE)
    if ui.check_mode():                         # settings do not change nft rules: check the current ones
        ui.check_report(cascade.stage(ctx, check=True) if cascade.active(ctx) else "skipped")
        return
    if key == "endpoint":
        s = ctx.server()
        s["endpoint"] = v
        ctx.save_server(s)
    else:
        c = ctx.config()
        c[key] = v
        ctx.save_config(c)
        if key == "lang":
            i18n.set_lang(v)
        if key == "probe_targets":              # new probe targets: the watcher re-probes right away
            system.systemctl("kill", "--signal=USR1", obstate.unit(ctx), check=False)
    if ui.json_mode():
        ui.emit_json({"ok": True, key: v})
    else:
        ui.say("config_set", key, v)


# ---------- rename and reissue ----------
def rename(ctx, old, new):
    ctx.require_configured()
    c = ctx.find(old) if valid_name(old) else None
    if not c:
        raise Fail("client_not_found", old)
    if not valid_name(new):
        raise Fail("bad_nick", new, code=EXIT_USAGE)
    if ctx.find(new):
        raise Fail("nick_taken", new)
    if ui.check_mode():                         # the route moves with the client row; addresses stay
        ui.check_report(cascade.stage(ctx, check=True) if cascade.active(ctx) else "skipped")
        return
    atomic_write(ctx.conf_path, conf.rename_peer(read_text(ctx.conf_path), c["publickey"], new))
    ctx.save_clients([{**r, "name": new} if r["name"] == old else r for r in ctx.clients()])
    ctx.save_key_history([{**h, "name": new} if h["name"] == old else h for h in ctx.key_history()])
    p_old, p_new = ctx.client_conf_path(old), ctx.client_conf_path(new)
    if os.path.exists(p_old):
        os.replace(p_old, p_new)
    if ui.json_mode():
        ui.emit_json({"ok": True, "old": old, "new": new})
    else:
        ui.say("client_renamed", old, new)


def _client_overrides(ctx, name):
    """DNS and PersistentKeepalive of the old client config, so add --dns/--keepalive survive a reissue."""
    try:
        iface, peers = conf.parse(read_text(ctx.client_conf_path(name)))
    except OSError:
        return None, None
    dns = iface.get("DNS") if isinstance(iface.get("DNS"), str) else None
    return dns, (peers[0].get("PersistentKeepalive") if peers else None)


def reissue(ctx, name):
    """New keys for the same name and address; the old key is kept so traffic history stays with the client."""
    ctx.require_configured()
    c = ctx.find(name) if valid_name(name) else None
    if not c:
        raise Fail("client_not_found", name)
    server, cfg = ctx.server(), ctx.config()
    text = conf.drop_peer(read_text(ctx.conf_path), c["publickey"])
    hist = ctx.key_history()
    hist.append({"name": name, "publickey": c["publickey"], "until": date.today().isoformat()})
    priv = system.genkey(ctx)
    c.update({"privatekey": priv, "publickey": system.pubkey(ctx, priv)})
    if c.get("psk"):
        c["psk"] = run([ctx.proto.tool, "genpsk"], env=ctx.proto.env()).strip()
    c["source"] = "created"
    atomic_write(ctx.conf_path, conf.add_peer(text, name, c["publickey"], ", ".join(c["ips"].split()),
                                              c.get("psk", "")))
    ctx.save_clients([c if r["name"] == name else r for r in ctx.clients()])
    ctx.save_key_history(hist)
    client_text = client_conf_text(ctx, server, cfg, c, *_client_overrides(ctx, name))
    atomic_write(ctx.client_conf_path(name), client_text)
    system.apply_conf(ctx)
    if ui.json_mode():
        ui.emit_json({"ok": True, "client": public_view(ctx, c, {}), "config": client_text, "private_key": priv})
        return
    ui.say("client_reissued", name)
    ui.say("client_conf", ctx.client_conf_path(name))
    if cfg["qr"] == "yes":
        system.qr(client_text)


# ---------- status ----------
def _timer_next(unit):
    out = run(["systemctl", "show", unit, "-p", "NextElapseUSecRealtime", "--value"], check=False).strip()
    return out or None


def _forward_override():
    """A sysctl file setting ip_forward=0, which systemd-sysctl may apply and turn forwarding off."""
    d = "/etc/sysctl.d"
    files = ["/etc/sysctl.conf"] + (sorted(os.path.join(d, f) for f in os.listdir(d)) if os.path.isdir(d) else [])
    for f in files:
        try:
            if re.search(r"^\s*net\.ipv4\.ip_forward\s*=\s*0\s*$", read_text(f), re.M):
                return f
        except OSError:
            continue
    return None


def engine_info(ctx, s) -> dict:
    """awg engine: configured vs actually running, binary and module versions."""
    p = ctx.proto
    own = os.path.join(p.engine_dir, "amneziawg-go")
    has_build = os.access(own, os.X_OK)
    effective = engine.running(ctx) or ("kernel" if kmod.loaded() else "build" if has_build else "userspace")
    try:
        bins = read_text(os.path.join(p.root, "VERSIONS")).strip().splitlines()
    except OSError:
        bins = []
    if has_build:
        try:
            built = read_text(os.path.join(p.engine_dir, "VERSION")).strip()
        except OSError:
            built = "amneziawg-go " + own
        bins = [built, *(b for b in bins if not b.startswith("amneziawg-go "))]
    km = {"version": (kmod.installed_versions() or [None])[0], "kernel": kmod.kernel(),
          "built_for_kernel": kmod.built_for(kmod.kernel()), "loaded": kmod.loaded(),
          "foreign": kmod.foreign_module() or None, "bundled": kmod.bundled_version(ctx) or None}
    return {"engine": effective, "engine_configured": s.get("engine", "userspace"), "binaries": bins, "kmod": km}


def engine_rows(st) -> list:
    km = st["kmod"]
    if st["engine"] == "kernel":
        what = t("engine_kernel") + ": " + (f"{kmod.MODULE} {km['version']} (DKMS), " if km["version"] else
                                             (km["foreign"] or kmod.MODULE) + ", ") + t("st_kernel", km["kernel"])
    else:
        what = t("engine_" + st["engine"]) + ("; " + "; ".join(st["binaries"]) if st["binaries"] else "")
    rows = [[t("st_engine"), what]]
    if st["engine_configured"] == "kernel" and st["engine"] != "kernel":
        why = t("st_kmod_not_built", km["kernel"]) if not km["built_for_kernel"] else t("st_kmod_not_loaded")
        rows.append(["", "⚠ " + t("st_kmod_fallback", why)])
    return rows


def _firewall_text(st) -> str:
    fw = st["firewall"]

    def mark(ok):
        return " ✓" if ok else " ✗"
    if not fw["managed"]:
        head = t("st_fw_not_managed")
    elif fw["manager"] == "ufw" and st["ufw"]:
        head = "ufw: " + ", ".join([t("st_ufw_on") if st["ufw"]["active"] else t("st_ufw_off"),
                                    t("st_port_rule") + mark(st["ufw"]["port_rule"]),
                                    t("st_fwd_rule") + mark(st["ufw"]["forward_rule"])])
    elif fw["manager"] == "firewalld":
        head = "firewalld: " + ", ".join([t("st_port_rule") + mark(fw["firewalld"]["port_rule"]),
                                          t("st_fwd_rule") + mark(fw["firewalld"]["forward_rule"])])
    else:
        head = t("st_fw_none")
    return head + "; " + t("st_fw_blocked") if fw["blockers"] else head


def status(ctx, engine_only=False):
    p = ctx.proto
    if engine_only:
        info = engine_info(ctx, ctx.server())
        if ui.json_mode():
            ui.emit_json({"engine": info})
            return 0
        for k, v in engine_rows(info):
            print(f"{k:<8}{v}")
        return 0
    configured = ctx.configured()
    st = {"package": p.package, "version": __version__, "configured": configured,
          "service": "active" if system.unit_active(ctx.unit) else "inactive",
          "interface_up": system.iface_up(ctx.iface)}
    if configured:
        s, cfg = ctx.server(), ctx.config()
        live = system.dump(ctx)
        now = int(time.time())
        clients = ctx.clients()
        st.update({
            "endpoint": s["endpoint"], "port": int(s["port"]), "subnet": s["subnet"], "wan_iface": s["wan_iface"],
            "clients": len(clients),
            "online": sum(0 < now - live.get(c["publickey"], {}).get("handshake", 0) < limits.ONLINE_SECONDS
                          for c in clients),
            "ip_forward": read_text("/proc/sys/net/ipv4/ip_forward").strip() == "1",
            "ip_forward_override": _forward_override(),
            "ufw": None,
            "collect_interval": cfg["collect_interval"],
            "timer": "active" if system.unit_active(p.collect_timer) else "inactive",
            "next_collect": _timer_next(p.collect_timer),
            "last_collect": None,
        })
        if system.ufw_present():
            ufw = run(["ufw", "status"], check=False)
            st["ufw"] = {"active": "Status: active" in ufw,
                         "port_rule": bool(re.search(rf"^{s['port']}/udp\s+ALLOW", ufw, re.M)),
                         "forward_rule": bool(re.search(rf"ALLOW FWD\s+Anywhere on {ctx.iface}\b", ufw))}
        st["firewall"] = {"manager": firewall.manager() or None,
                          "managed": system.manages_firewall(s),
                          "blockers": firewall.blockers(ctx, s["port"])}
        if st["firewall"]["manager"] == "firewalld":
            ports = run(["firewall-cmd", "--list-ports"], check=False).split()
            trusted = run(["firewall-cmd", "--zone", "trusted", "--list-interfaces"], check=False).split()
            st["firewall"]["firewalld"] = {"port_rule": f"{s['port']}/udp" in ports,
                                           "forward_rule": ctx.iface in trusted}
        conn = traffic.connect(ctx)
        if conn:
            try:
                last = conn.execute("SELECT MAX(timestamp) FROM traffic").fetchone()[0]
                if last:
                    st["last_collect"] = datetime.strptime(last, traffic.TS_FORMAT).replace(
                        tzinfo=timezone.utc).astimezone().strftime(traffic.TS_FORMAT)
            except (sqlite3.Error, ValueError):
                pass
            conn.close()
        if p.bundled_bins:
            st.update(engine_info(ctx, s))
        if p.cascade:
            st["cascade"] = cascade.state(ctx)
    if ui.json_mode():
        ui.emit_json({"status": st})
        return None
    yes, no = t("st_yes"), t("st_no")
    rows = [[t("st_package"), f"{p.package} {__version__}"],
            [t("st_service"), st["service"] + (" (" + ctx.iface + (" up" if st["interface_up"] else " down") + ")")]]
    if configured:
        rows += [[t("st_server"), f"{st['endpoint']}:{st['port']}/udp, {st['subnet']}, NAT → {st['wan_iface']}"],
                 [t("st_clients"), t("st_clients_v", st["clients"], st["online"])],
                 [t("st_forward"), (yes if st["ip_forward"] else no) +
                  (" — " + t("st_forward_override", st["ip_forward_override"]) if st["ip_forward_override"] else "")],
                 [t("st_firewall"), _firewall_text(st)],
                 [t("st_collect"), t("st_collect_v", st["collect_interval"], st["last_collect"] or t("never"),
                                     st["next_collect"] or "—")]]
        if p.cascade:
            rows.append([t("st_cascade"), cascade.text(st["cascade"], ctx.prog)])
        if p.bundled_bins:
            rows += engine_rows(st)
    else:
        rows.append([t("st_server"), t("setup_hint", ctx.prog)])
    w = max(len(r[0]) for r in rows)
    for k, v in rows:
        print(f"{k.ljust(w)}  {v}")
    if configured and st["firewall"]["blockers"]:
        firewall.warn_blockers(st["firewall"]["blockers"])
    return None


# ---------- backup and restore ----------
def backup(ctx, path=None) -> str:
    ctx.require_configured()
    path = setup_backup(ctx, "manual", path)
    if ui.json_mode():
        ui.emit_json({"ok": True, "backup": path})
    else:
        ui.say("backup_saved", path)
    return path


def restore(ctx, path, trust=False):
    """Restore from a backup. The archive is data: configs are checked and rebuilt (restorecheck); foreign
    hook commands only with trust (restore --trust from a terminal, after a warning)."""
    from . import restorecheck
    if not os.path.isfile(path):
        raise Fail("restore_no_file", path, code=EXIT_USAGE)
    p = ctx.proto
    ctx.ensure_dirs()
    tmp = tempfile.mkdtemp(dir=ctx.root)        # on disk, not tmpfs /tmp: the unpack is capped but can be big
    try:
        try:
            restorecheck.extract(path, tmp)
        except (tarfile.TarError, OSError, EOFError):
            raise Fail("restore_bad_archive", path) from None
        # everything is checked before the current install is touched
        foreign = restorecheck.sanitize(ctx, tmp, path, trust)
        if foreign:
            ui.warn("restore_hooks_trusted", "\n  ".join(x[:HOOK_TAIL] for x in foreign))
        old_server = ctx.server() if ctx.configured() else {}
        if ctx.configured():
            ui.say("backup_saved", setup_backup(ctx, "restore"))
        system.systemctl("disable", "--now", ctx.unit, check=False)
        had_cascade = cascade.active(ctx)
        if had_cascade:
            cascade.stop_units(ctx)             # the watcher must not read etc while it is replaced
        outbound.stop_all(ctx)                  # while the configs exist: after the swap they cannot be stopped
        if had_cascade:
            cascade.teardown(ctx)               # rules built from the old interface and outbounds
        if old_server and system.manages_firewall(old_server):
            firewall.drop(ctx, old_server.get("port"), old_server.get("wan_iface"))
        ctx.ensure_dirs()
        for d, dst in (("etc", ctx.etc), ("clients", ctx.clients_dir), ("data", ctx.data)):
            src = os.path.join(tmp, d)
            if os.path.isdir(src):
                if os.path.isdir(dst):
                    shutil.rmtree(dst)
                shutil.copytree(src, dst)
                os.chmod(dst, 0o700)
                for root, _, files in os.walk(dst):
                    for f in files:
                        os.chmod(os.path.join(root, f), 0o600)
        s = ctx.server()
        try:
            cascade.sync(ctx)                   # cascade from the archive before the VPN starts
        except Fail as e:
            raise Fail("cascade_blocks_vpn", t(e.key, *e.args_), ctx.prog) from None
        system.systemctl("enable", ctx.unit, check=False)
        system.systemctl("start", ctx.unit, check=False)
        system.systemctl("enable", "--now", p.collect_timer, check=False)    # purge disables the timer
        outbound.start_all(ctx)
        if system.manages_firewall(s):
            firewall.add(ctx, s["port"], s["wan_iface"])
        if not system.unit_active(ctx.unit):
            raise Fail("service_failed", ctx.unit, ctx.unit)
        lang = ctx.config().get("lang")
        if lang:
            i18n.set_lang(lang)
        if ui.json_mode():
            ui.emit_json({"ok": True, "restored": path, "clients": len(ctx.clients())})
        else:
            ui.say("restored", path, len(ctx.clients()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)



