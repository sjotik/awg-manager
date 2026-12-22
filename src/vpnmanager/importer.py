"""import: take over an existing WireGuard/AmneziaWG install from /etc.

The original config in /etc is left untouched as a fallback; the manager works on a copy in /opt.
--rollback brings back the stock unit and the original config.
"""

import glob
import ipaddress
import os
import re
import shutil
import time
from datetime import date

from . import cascade, conf, i18n, netutil, system, ui
from .i18n import t
from .setup import OBF_KEYS, OBF_KEYS_2
from . import limits
from .util import EXIT_USAGE, Fail, atomic_write, read_kv, read_text, run, write_kv, write_tar

IFACE_RE = r"[A-Za-z0-9_=+.-]{1,15}"


def import_path(ctx):
    return os.path.join(ctx.etc, "import")


def find_configs(ctx):
    files = sorted(glob.glob(os.path.join(ctx.proto.legacy_dir, "*.conf")))
    return [f for f in files if re.fullmatch(IFACE_RE + r"\.conf", os.path.basename(f))]


def other_managers(ctx) -> list:
    """Other tools that edit the same config; running alongside them is not supported."""
    found = []
    ps = run(["ps", "-eo", "args"], check=False)
    if re.search(r"wgdashboard|WGDashboard|dashboard\.py", ps):
        found.append("WGDashboard")
    if shutil.which("docker"):
        out = run(["docker", "ps", "--format", "{{.Image}} {{.Names}}"], check=False)
        if re.search(r"wg-easy", out):
            found.append("wg-easy")
        if ctx.proto.name == "awg" and re.search(r"amnezia", out, re.I):
            found.append("AmneziaVPN (Docker)")
    return found


def _peer_label(p, live):
    key = p.get("PublicKey", "")
    st = live.get(key, {})
    hs = st.get("handshake", 0)
    seen = ui.ago(int(time.time()) - hs) if hs else t("never")
    return t("import_peer", key[:10] + "…", p.get("AllowedIPs", "?"), seen,
             ui.fmt_bytes(st.get("rx", 0) + st.get("tx", 0)))


def _read_names(path):
    """--names file: "PUBLICKEY,name" lines."""
    names = {}
    for line in read_text(path).splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "," in line:
            k, v = line.split(",", 1)
            names[k.strip()] = v.strip()
    return names


def do_import(ctx, conf_path=None, names_file=None):
    from .clients import valid_name
    p = ctx.proto
    if ctx.configured():
        raise Fail("already_configured", p.title, p.package)
    mgrs = other_managers(ctx)
    if mgrs:
        raise Fail("import_other_manager", ", ".join(mgrs))

    # --- which config ---
    if conf_path:
        if not os.path.isfile(conf_path):
            raise Fail("restore_no_file", conf_path, code=EXIT_USAGE)
        src = conf_path
    else:
        found = find_configs(ctx)
        if not found:
            raise Fail("import_none", p.legacy_dir)
        if len(found) == 1:
            src = found[0]
        elif ui.yes_mode() or not ui.interactive():
            raise Fail("import_many", ", ".join(found), code=EXIT_USAGE)
        else:
            src = ui.pick(found, os.path.basename)
    legacy_iface = os.path.basename(src)[:-5] if src.endswith(".conf") else ""
    if not re.fullmatch(IFACE_RE, legacy_iface):    # the interface name comes from the file name
        raise Fail("import_bad_conf", src)
    legacy_unit = p.legacy_unit.format(legacy_iface)
    text = read_text(src).replace("\r", "")
    iface, peers = conf.parse(text)

    # --- server parameters from the config ---
    priv = iface.get("PrivateKey")
    port = iface.get("ListenPort")
    addrs = []
    for a in (iface.get("Address") if isinstance(iface.get("Address"), list) else [iface.get("Address", "")]):
        addrs += netutil.ips_of(a or "")
    v4 = [a for a in addrs if ":" not in a]
    if not priv or not port or not v4:
        raise Fail("import_bad_conf", src)
    if p.obfuscation and not all(k in iface for k in OBF_KEYS):
        raise Fail("import_bad_conf", src)
    server_if = ipaddress.ip_interface(v4[0])
    names = _read_names(names_file) if names_file else {}

    # --- peer names ---
    live = system.dump(ctx, legacy_iface)
    rows, used = [], set()
    if peers:
        ui.say("import_found", len(peers), src)
    for pr in peers:
        key = pr.get("PublicKey", "")
        if not key:
            continue
        ips = netutil.ips_of(pr.get("AllowedIPs", ""))
        first_v4 = next((x.split("/")[0] for x in ips if ":" not in x), None)
        default = names.get(key) or (pr["name"] if valid_name(pr.get("name", "")) else "") \
            or f"peer-{(first_v4 or key[:8]).replace(':', '-')}"
        while default in used:
            default += "-1"
        if names_file or ui.yes_mode():
            name = default
        else:
            print(_peer_label(pr, live))
            while True:
                name = ui.ask(t("q_import_name"), default)
                if valid_name(name) and name not in used:
                    break
                ui.retry("bad_nick", name)
        if not valid_name(name):
            raise Fail("bad_nick", name, code=EXIT_USAGE)
        used.add(name)
        rows.append({"name": name, "privatekey": "", "publickey": key, "psk": pr.get("PresharedKey", ""),
                     "ips": " ".join(ips), "created": date.today().isoformat(), "source": "imported"})

    # --- new config: the original with peer names and without SaveConfig ---
    new_text = text
    if re.search(r"^\s*SaveConfig\s*=\s*true", new_text, re.M | re.I):
        ui.warn("import_saveconfig")
        new_text = re.sub(r"^\s*SaveConfig\s*=.*\n?", "", new_text, flags=re.M | re.I)
    for r in rows:
        new_text = conf.rename_peer(new_text, r["publickey"], r["name"])
    new_text = conf.normalize(new_text)

    endpoint = system.public_ip()
    s = {"private_key": priv, "public_key": system.pubkey(ctx, priv), "endpoint": endpoint, "port": str(port),
         "subnet": str(server_if.network), "server_ip": str(server_if.ip), "wan_iface": system.default_wan(),
         "managed_firewall": "no", "iface": legacy_iface}
    if p.obfuscation:
        s.update({k.lower(): iface[k] for k in OBF_KEYS + OBF_KEYS_2 if k in iface})
        s["engine"] = "userspace"

    # --- switch over ---
    ctx.ensure_dirs()
    tar = write_tar(os.path.join(ctx.backup_dir, f"import-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"),
                    (p.legacy_dir,))
    ui.say("backup_saved", tar)

    was_enabled = system.unit_enabled(legacy_unit)
    write_kv(import_path(ctx), {"legacy_conf": src, "legacy_unit": legacy_unit, "legacy_iface": legacy_iface,
                                "legacy_enabled": "yes" if was_enabled else "no", "backup": tar,
                                "date": time.strftime("%Y-%m-%d %H:%M:%S")})
    ctx.save_server(s)
    cfg = ctx.config()
    cfg.update({"lang": i18n.lang(), "qr": "yes",
                "default_dns": ",".join(netutil.parse_dns(iface.get("DNS", "")) or [limits.DEFAULT_DNS])})
    ctx.save_config(cfg)
    ctx.save_clients(rows)
    ctx.write_format_version()
    atomic_write(ctx.conf_path, new_text)
    cascade.sync(ctx)                           # a leftover cascade flag: rules from the new data

    # SaveConfig = true makes wg-quick/awg-quick overwrite the original on stop, so keep it byte for byte
    with open(src, "rb") as f:
        original = f.read()
    mode = os.stat(src).st_mode & 0o777
    system.systemctl("stop", legacy_unit, check=False)
    if system.iface_up(legacy_iface):                 # brought up by hand, without the unit
        run([p.quick, "down", src], env=p.env(), check=False)
    with open(src, "rb") as f:
        changed = f.read() != original
    if changed:
        with open(src, "wb") as f:
            f.write(original)
        os.chmod(src, mode)
    system.systemctl("disable", legacy_unit, check=False)
    system.systemctl("daemon-reload", check=False)
    system.systemctl("enable", ctx.unit, check=False)
    system.systemctl("restart", ctx.unit, check=False)
    system.systemctl("enable", "--now", p.collect_timer, check=False)
    if not system.unit_active(ctx.unit):
        ui.warn("import_failed_rollback")
        rollback(ctx, quiet=True)
        raise Fail("service_failed", ctx.unit, ctx.unit)

    if ui.json_mode():
        ui.emit_json({"ok": True, "imported": len(rows), "source": src, "backup": tar, "endpoint": endpoint,
                      "clients": [r["name"] for r in rows]})
    else:
        ui.say("import_done", len(rows), src, ctx.unit)
        ui.say("import_endpoint", endpoint or "?", ctx.prog)
        ui.say("import_no_keys", ctx.prog)


def rollback(ctx, quiet=False):
    p = ctx.proto
    info = read_kv(import_path(ctx))
    if not info.get("legacy_unit"):
        raise Fail("import_no_rollback")
    system.systemctl("disable", "--now", p.collect_timer, check=False)
    system.systemctl("disable", "--now", ctx.unit, check=False)
    system.systemctl("reset-failed", ctx.unit, check=False)
    if cascade.active(ctx):                     # after rollback the manager is unconfigured: no cascade
        cascade.stop_units(ctx)
        cascade.teardown(ctx)
    if info.get("legacy_enabled") == "yes":
        system.systemctl("enable", info["legacy_unit"], check=False)
    system.systemctl("start", info["legacy_unit"], check=False)
    # move the manager state into a backup so it is "not configured" again
    keep = os.path.join(ctx.backup_dir, f"after-rollback-{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(keep, exist_ok=True)
    for d in (ctx.etc, ctx.clients_dir):
        if os.path.isdir(d):
            shutil.move(d, os.path.join(keep, os.path.basename(d)))
    if not quiet:
        if ui.json_mode():
            ui.emit_json({"ok": True, "restored_unit": info["legacy_unit"]})
        else:
            ui.say("import_rolled_back", info["legacy_unit"], info.get("legacy_conf", "?"))
