"""Обслуживание: config, rename, reissue, status, backup, restore."""

import os
import re
import shutil
import tarfile
import tempfile
import time
from datetime import date, datetime, timezone

from . import __version__, balancer, cascade, conf, engine, firewall, i18n, kmod, netutil, obstate, outbound, system, traffic, ui
from .clients import client_conf_text, public_view, valid_name
from .i18n import t
from .setup import backup as setup_backup
from .util import Fail, atomic_write, run

# ---------- config ----------
CONFIG_KEYS = ["lang", "qr", "default_dns", "keepalive", "endpoint", "collect_interval", "history_days"]
CASCADE_KEYS = ["probe_targets"]


def config_keys(ctx) -> list:
    return CONFIG_KEYS + (CASCADE_KEYS if ctx.proto.cascade else [])


def _check_value(key, value):
    if key == "lang":
        return value if value in ("ru", "en") else None
    if key == "qr":
        return value if value in ("yes", "no") else None
    if key == "default_dns":
        d = netutil.parse_dns(value)
        return ",".join(d) if d else None
    if key == "keepalive":
        return value if value.isdigit() and 0 <= int(value) <= 65535 else None
    if key == "endpoint":
        return value if netutil.valid_endpoint(value) else None
    if key == "collect_interval":
        sec = traffic.parse_interval(value)
        return value.strip() if sec >= 300 else None
    if key == "history_days":
        return value if value.isdigit() else None
    if key == "probe_targets":                  # адреса проб: 1–4 IPv4 или имени хоста, не адреса этого сервера
        d = balancer.parse_targets(value, balancer.local_addresses())
        return ",".join(d) if d else None
    return None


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
        raise Fail("config_unknown_key", key, ", ".join(config_keys(ctx)), code=2)
    if action == "get":
        if ui.json_mode():
            ui.emit_json({key: vals[key]})
        else:
            print(vals[key])
        return
    v = _check_value(key, value or "")
    if v is None:
        raise Fail("config_bad_value", key, value, t("cfg_" + key), code=2)
    if ui.check_mode():                         # настройки правил nft не меняют: проверяются текущие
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
        if key == "probe_targets":              # новые адреса проб — наблюдатель проверяет outbound'ы сразу
            system.systemctl("kill", "--signal=USR1", obstate.unit(ctx), check=False)
    if ui.json_mode():
        ui.emit_json({"ok": True, key: v})
    else:
        ui.say("config_set", key, v)


# ---------- rename и reissue ----------
def rename(ctx, old, new):
    ctx.require_configured()
    c = ctx.find(old) if valid_name(old) else None
    if not c:
        raise Fail("client_not_found", old)
    if not valid_name(new):
        raise Fail("bad_nick", new, code=2)
    if ctx.find(new):
        raise Fail("nick_taken", new)
    if ui.check_mode():                         # маршрут едет вместе со строкой клиента, адреса не меняются
        ui.check_report(cascade.stage(ctx, check=True) if cascade.active(ctx) else "skipped")
        return
    atomic_write(ctx.conf_path, conf.rename_peer(open(ctx.conf_path).read(), c["publickey"], new))
    rows = ctx.clients()
    for r in rows:
        if r["name"] == old:
            r["name"] = new
    ctx.save_clients(rows)
    hist = ctx.key_history()
    for h in hist:
        if h["name"] == old:
            h["name"] = new
    ctx.save_key_history(hist)
    p_old, p_new = ctx.client_conf_path(old), ctx.client_conf_path(new)
    if os.path.exists(p_old):
        os.replace(p_old, p_new)
    if ui.json_mode():
        ui.emit_json({"ok": True, "old": old, "new": new})
    else:
        ui.say("client_renamed", old, new)


def _client_overrides(ctx, name):
    """DNS и PersistentKeepalive из прежнего конфига клиента: заданные при add (--dns, --keepalive) не теряются."""
    try:
        iface, peers = conf.parse(open(ctx.client_conf_path(name)).read())
    except OSError:
        return None, None
    dns = iface.get("DNS") if isinstance(iface.get("DNS"), str) else None
    return dns, (peers[0].get("PersistentKeepalive") if peers else None)


def reissue(ctx, name):
    """Новые ключи для того же имени и адреса. Старый ключ запоминается, чтобы история трафика осталась за клиентом."""
    ctx.require_configured()
    c = ctx.find(name) if valid_name(name) else None
    if not c:
        raise Fail("client_not_found", name)
    server, cfg = ctx.server(), ctx.config()
    text = conf.drop_peer(open(ctx.conf_path).read(), c["publickey"])
    hist = ctx.key_history()
    hist.append({"name": name, "publickey": c["publickey"], "until": date.today().isoformat()})
    priv = system.genkey(ctx)
    c.update({"privatekey": priv, "publickey": system.pubkey(ctx, priv)})
    if c.get("psk"):
        c["psk"] = run([ctx.proto.tool, "genpsk"], env=ctx.proto.env()).strip()
    c["source"] = "created"
    atomic_write(ctx.conf_path, conf.add_peer(text, name, c["publickey"], ", ".join(c["ips"].split()), c.get("psk", "")))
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
    """Если /etc/sysctl.conf или /etc/sysctl.d явно ставят ip_forward=0 — systemd-sysctl может сбросить пересылку."""
    d = "/etc/sysctl.d"
    files = ["/etc/sysctl.conf"] + (sorted(os.path.join(d, f) for f in os.listdir(d)) if os.path.isdir(d) else [])
    for f in files:
        try:
            for line in open(f):
                if re.match(r"\s*net\.ipv4\.ip_forward\s*=\s*0\s*$", line):
                    return f
        except OSError:
            continue
    return None


def engine_info(ctx, s) -> dict:
    """Движок awg: что выбрано, что работает на самом деле, версии бинарников и модуля."""
    p = ctx.proto
    own = os.path.join(p.engine_dir, "amneziawg-go")
    has_build = os.access(own, os.X_OK)
    effective = engine.running(ctx) or ("kernel" if kmod.loaded() else "build" if has_build else "userspace")
    try:
        bins = open(os.path.join(p.root, "VERSIONS")).read().strip().splitlines()
    except OSError:
        bins = []
    if has_build:
        try:
            built = open(os.path.join(p.engine_dir, "VERSION")).read().strip()
        except OSError:
            built = "amneziawg-go " + own
        bins = [built] + [b for b in bins if not b.startswith("amneziawg-go ")]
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
    mark = lambda ok: " ✓" if ok else " ✗"   # noqa: E731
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
    if fw["blockers"]:
        return head + "; " + t("st_fw_blocked")
    return head


def status(ctx, engine_only=False):
    p = ctx.proto
    if engine_only:
        info = engine_info(ctx, ctx.server())
        if ui.json_mode():
            ui.emit_json({"engine": info})
            return 0
        for k, v in engine_rows(info):
            print(f"{k:<8}{v}" if k else f"{'':<8}{v}")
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
            "online": sum(1 for c in clients if 0 < now - live.get(c["publickey"], {}).get("handshake", 0) < 180),
            "ip_forward": open("/proc/sys/net/ipv4/ip_forward").read().strip() == "1",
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
            st["firewall"]["firewalld"] = {"port_rule": f"{s['port']}/udp" in ports, "forward_rule": ctx.iface in trusted}
        conn = traffic.connect(ctx)
        if conn:
            try:
                last = conn.execute("SELECT MAX(timestamp) FROM traffic").fetchone()[0]
                if last:
                    st["last_collect"] = datetime.strptime(last, "%Y-%m-%d %H:%M:%S").replace(
                        tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                pass
            conn.close()
        if p.bundled_bins:
            st.update(engine_info(ctx, s))
        if p.cascade:
            st["cascade"] = cascade.state(ctx)
    if ui.json_mode():
        ui.emit_json({"status": st})
        return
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


# ---------- backup и restore ----------
def backup(ctx, path=None) -> str:
    ctx.require_configured()
    path = setup_backup(ctx, "manual", path)
    if ui.json_mode():
        ui.emit_json({"ok": True, "backup": path})
    else:
        ui.say("backup_saved", path)
    return path


def restore(ctx, path, trust=False):
    """Восстановление из копии. Архив — данные: конфиги проверяются и пересобираются (restorecheck), чужие
    команды в конфиге сервера — только с trust (restore --trust из терминала, после предупреждения)."""
    from . import restorecheck
    if not os.path.isfile(path):
        raise Fail("restore_no_file", path, code=2)
    p = ctx.proto
    ctx.ensure_dirs()
    tmp = tempfile.mkdtemp(dir=ctx.root)        # на диске, а не в /tmp (tmpfs): распаковка ограничена, но крупна
    try:
        try:
            restorecheck.extract(path, tmp)
        except (tarfile.TarError, OSError, EOFError):
            raise Fail("restore_bad_archive", path) from None
        # всё проверяем до того, как трогать текущую установку
        foreign = restorecheck.sanitize(ctx, tmp, path, trust)
        if foreign:
            ui.warn("restore_hooks_trusted", "\n  ".join(x[:200] for x in foreign))
        old_server = ctx.server() if ctx.configured() else {}
        if ctx.configured():
            ui.say("backup_saved", setup_backup(ctx, "restore"))
        system.systemctl("disable", "--now", ctx.unit, check=False)
        had_cascade = cascade.active(ctx)
        if had_cascade:
            cascade.stop_units(ctx)             # наблюдатель не должен читать etc во время замены
        outbound.stop_all(ctx)                  # пока конфиги на месте: после замены etc их не снять
        if had_cascade:
            cascade.teardown(ctx)               # правила по прежним данным: интерфейс, outbound'ы
        if old_server and system.manages_firewall(old_server):
            firewall.drop(ctx, old_server.get("port"), old_server.get("wan_iface"))
        ctx.ensure_dirs()
        for d in ("etc", "clients", "data"):
            src, dst = os.path.join(tmp, d), getattr(ctx, {"etc": "etc", "clients": "clients_dir", "data": "data"}[d])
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
            cascade.sync(ctx)                   # каскад из архива — до запуска VPN
        except Fail as e:
            raise Fail("cascade_blocks_vpn", t(e.key, *e.args_), ctx.prog) from None
        system.systemctl("enable", ctx.unit, check=False)
        system.systemctl("start", ctx.unit, check=False)
        system.systemctl("enable", "--now", p.collect_timer, check=False)    # после purge таймер выключен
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



