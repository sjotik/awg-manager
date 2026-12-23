"""setup command: a new server."""

import contextlib
import os
import secrets
import shutil
import subprocess
import tempfile
import time

from . import cascade, firewall, i18n, kmod, limits, netutil, system, ui
from . import engine as engine_mod
from .conf import normalize
from .i18n import t
from .store import DEFAULT_CONFIG
from .util import EXIT_USAGE, Fail, atomic_write, run, write_tar

DEFAULT_SUBNET = limits.SERVICE_SUBNETS[0]
# AmneziaWG obfuscation: junk packets Jc/Jmin/Jmax, padding S1/S2 (S1 + S_FORBIDDEN_GAP must not equal S2:
# init and response packets would get the same size), header magics H1..H4 (distinct, above the WireGuard types)
OBF_JUNK = {"jc": "4", "jmin": "40", "jmax": "70"}
S_RANGE = (15, 150)
S_FORBIDDEN_GAP = 56
H_RANGE = (5, 2147483647)
H_COUNT = 4                     # H1-H4
GO_REPO = "https://github.com/amnezia-vpn/amneziawg-go"
GO_BUILD_PKGS = ("git", "golang-go", "ca-certificates")


def _rand(lo, hi) -> int:
    return lo + secrets.randbelow(hi - lo + 1)


def gen_obfuscation() -> dict:
    s1 = _rand(*S_RANGE)
    s2 = _rand(*S_RANGE)
    while s1 + S_FORBIDDEN_GAP == s2:
        s2 = _rand(*S_RANGE)
    hs = set()
    while len(hs) < H_COUNT:
        hs.add(_rand(*H_RANGE))
    h = list(hs)
    secrets.SystemRandom().shuffle(h)
    return {**OBF_JUNK, "s1": str(s1), "s2": str(s2), **{f"h{i}": str(v) for i, v in enumerate(h, 1)}}


OBF_KEYS = ("Jc", "Jmin", "Jmax", "S1", "S2", "H1", "H2", "H3", "H4")
OBF_KEYS_2 = ("S3", "S4", "I1", "I2", "I3", "I4", "I5")    # AmneziaWG 2.0, seen on imported servers


def obfuscation_lines(s: dict) -> str:
    return "".join(f"{k} = {s[k.lower()]}\n" for k in OBF_KEYS + OBF_KEYS_2 if s.get(k.lower()))


def server_conf(ctx, s: dict) -> str:
    p = ctx.proto
    nat, flt = f"{p.nft_prefix}-nat", f"{p.nft_prefix}-filter"
    text = (f"[Interface]\nPrivateKey = {s['private_key']}\n"
            f"Address = {s['server_ip']}/{s['subnet'].split('/')[1]}\nListenPort = {s['port']}\n")
    if p.obfuscation:
        text += obfuscation_lines(s)
    # the exact text matters: restore accepts only hooks identical to these (restorecheck)
    text += (f"PostUp = nft add table ip {nat}; "
             f"nft add chain ip {nat} postrouting {{ type nat hook postrouting priority 100 \\; }}; "
             f"nft add rule ip {nat} postrouting ip saddr {s['subnet']} oifname \"{s['wan_iface']}\" masquerade; "
             f"nft add table inet {flt}; "
             f"nft add chain inet {flt} forward {{ type filter hook forward priority 0 \\; }}; "
             f"nft add rule inet {flt} forward iifname \"%i\" accept\n"
             f"PostDown = nft delete table ip {nat}; nft delete table inet {flt}\n")
    return normalize(text)


def _check_port(ans, own_port=None):
    """A free valid port. The server's own port (reinstall) counts as free: kernel WireGuard holds the socket
    without a process name, so ss cannot tell it from a foreign one."""
    if not ans.isdigit() or not limits.PORT_MIN <= int(ans, 10) <= limits.PORT_MAX:
        return None
    port = int(ans, 10)
    if own_port and str(port) == str(own_port):
        return port
    if system.udp_port_owner(port):
        return ("busy", port)
    return port


def collect_params(ctx, a) -> dict:
    """Setup parameters from options; the rest asked (or defaults with -y)."""
    p = ctx.proto
    interactive_q = not ui.yes_mode()

    def get(flag_value, prompt, default, check, err):
        def strict(value):
            v = check(str(value))
            if isinstance(v, tuple):
                raise Fail("port_busy", v[1], code=EXIT_USAGE)
            if v is None or v is False:
                raise Fail(err, value, code=EXIT_USAGE)
            return v
        if flag_value is not None:
            return strict(flag_value)
        if not interactive_q:
            return strict(default)
        while True:
            ans = ui.ask(prompt, default)
            v = check(ans)
            if isinstance(v, tuple) and v[0] == "busy":
                ui.retry("port_busy", v[1])
                continue
            if v is not None and v is not False:
                return v
            ui.retry(err, ans)

    subnet = get(a.subnet, t("q_subnet"), DEFAULT_SUBNET, netutil.parse_subnet, "bad_subnet")
    own_port = ctx.server().get("port") if ctx.configured() else None
    port = get(a.port, t("q_port"), own_port or limits.random_port(),
               lambda x: _check_port(x, own_port), "bad_port")
    wans = system.interfaces(exclude=(ctx.iface,))
    wan = get(a.iface, t("q_wan", " ".join(wans)), system.default_wan(),
              lambda x: x if x in wans else None, "no_iface")
    endpoint = get(a.endpoint, t("q_endpoint"), system.public_ip(),
                   lambda x: x if x and netutil.valid_endpoint(x) else None, "bad_endpoint")
    dns = get(a.dns, t("q_dns"), limits.DEFAULT_DNS, netutil.parse_dns, "bad_dns")
    qr = a.qr == "yes" if a.qr is not None else not interactive_q or ui.ask_yes_no(t("q_qr"), True)
    engine, kcheck = "userspace", None
    if p.bundled_bins:
        if a.engine is not None:
            engine = a.engine
        elif interactive_q:
            # kernel by default when the server supports it; with -y userspace, so ~700 MB of build
            # packages are never installed without an explicit --engine kernel
            ui.say("kmod_checking")
            kcheck = engine_mod.kernel_problems(ctx)
            problems = kcheck[0]
            ok_k = not problems
            ui.say("q_engine_intro")
            print("  1. " + t("engine_opt_kernel") + ("" if ok_k else " — " + t("engine_unavailable")))
            for x in problems:
                print("       " + x)
            print("  2. " + t("engine_opt_userspace"))
            print("  3. " + t("engine_opt_build"))

            def pick_engine(x):
                if x == "1" and not ok_k:
                    return None
                return {"1": "kernel", "2": "userspace", "3": "build"}.get(x)
            engine = get(None, t("q_engine"), "1" if ok_k else "2", pick_engine, "bad_engine")
    keepalive = str(a.keepalive) if a.keepalive is not None else DEFAULT_CONFIG["keepalive"]
    return {"subnet": subnet, "port": port, "wan": wan, "endpoint": endpoint, "dns": dns,
            "qr": qr, "engine": engine, "kcheck": kcheck, "keepalive": keepalive}


def choose_lang(ctx, a):
    if a.lang:
        i18n.set_lang(a.lang)
        return
    if ui.yes_mode():
        return
    default = "2" if i18n.lang() == "ru" else "1"
    while True:
        ans = ui.ask(t("q_lang"), default)
        if ans in ("1", "en", "EN"):
            i18n.set_lang("en")
            return
        if ans in ("2", "ru", "RU"):
            i18n.set_lang("ru")
            return
        ui.retry("bad_lang")


def check_conflicts(ctx):
    p = ctx.proto
    name = ctx.proto.iface
    legacy = p.legacy_unit.format(name)
    if system.unit_active(f"{p.package}@{name}.service"):
        return
    if system.iface_up(name) or system.unit_enabled(legacy) or system.unit_active(legacy):
        raise Fail("iface_busy", name, legacy, p.package)


def backup(ctx, reason, path=None) -> str:
    """tar.gz of etc, clients and data into backup/ (or path)."""
    path = path or os.path.join(ctx.backup_dir, f"{reason}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz")
    return write_tar(path, (ctx.etc, ctx.clients_dir, ctx.data))


def drop_engine(ctx):
    """Drop the local build; the service goes back to the packaged amneziawg-go."""
    shutil.rmtree(ctx.proto.engine_dir, ignore_errors=True)


def build_amneziawg_go(ctx):
    """Build fresh amneziawg-go on the server; on failure the packaged binary stays."""
    need = [p for p in GO_BUILD_PKGS if not kmod.installed(p)]
    tmp = tempfile.mkdtemp()
    try:
        if need:
            system.apt_install(*need)
        ui.say("building_go", "master")
        run(["git", "clone", "-q", "--depth", "1", GO_REPO, f"{tmp}/go"])
        env = dict(os.environ, CGO_ENABLED="0", HOME=tmp, GOCACHE=f"{tmp}/cache", GOPATH=f"{tmp}/gopath")
        with system.temp_swap():
            subprocess.run(["go", "build", "-trimpath", "-ldflags", "-s -w", "-o", f"{tmp}/amneziawg-go", "."],
                           cwd=f"{tmp}/go", env=env, check=True, capture_output=True)
        rev = run(["git", "-C", f"{tmp}/go", "rev-parse", "--short", "HEAD"]).strip()
        # engine/, not bin/: bin/ belongs to the package and is overwritten on upgrade
        d = ctx.proto.engine_dir
        os.makedirs(d, exist_ok=True)
        os.chmod(d, 0o755)
        new = os.path.join(d, "amneziawg-go.new")
        shutil.copy(f"{tmp}/amneziawg-go", new)
        os.chmod(new, 0o755)
        os.replace(new, os.path.join(d, "amneziawg-go"))
        atomic_write(os.path.join(d, "VERSION"),
                     f"amneziawg-go master ({rev}), built {time.strftime('%Y-%m-%d')}\n", 0o644)
        return True
    except Exception:  # noqa: BLE001 - any build failure falls back to the packaged binary
        ui.warn("build_failed")
        drop_engine(ctx)
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if need:
            ui.say("removing_build_pkgs", " ".join(need))
            env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
            subprocess.run(["apt-get", "purge", "-y", "-qq", *need], env=env, capture_output=True, check=False)
            subprocess.run(["apt-get", "autoremove", "-y", "-qq"], env=env, capture_output=True, check=False)


def setup(ctx, a):
    p = ctx.proto
    reinstall = ctx.configured()
    if reinstall and not a.force:
        raise Fail("already_configured", p.title, p.package)
    check_conflicts(ctx)
    if reinstall:
        ui.say("reinstall_warning")
        if not ui.ask_yes_no(t("q_reinstall"), False):
            ui.say("cancelled")
            return 0

    choose_lang(ctx, a)
    if not ui.yes_mode():
        ui.say("install_hint")
    prm = collect_params(ctx, a)

    if prm["qr"] and not shutil.which("qrencode"):
        ui.say("installing_qrencode")
        with contextlib.suppress(subprocess.CalledProcessError):
            system.apt_install("qrencode")
    if p.bundled_bins and prm["engine"] == "kernel":
        try:
            engine_mod.prepare_kernel(ctx, *(prm["kcheck"] or (None, None, None)))
        except Fail as e:
            ui.warn("kmod_setup_failed", t(e.key, *e.args_))
            prm["engine"] = "userspace"
    if p.bundled_bins and prm["engine"] == "build":
        if not build_amneziawg_go(ctx):
            prm["engine"] = "userspace"
    elif p.bundled_bins:
        drop_engine(ctx)

    # keys first: if genkey fails, the previous install stays intact
    priv = system.genkey(ctx)
    pub = system.pubkey(ctx, priv)
    ctx.ensure_dirs()
    if reinstall:
        old = ctx.server()
        ui.say("backup_saved", backup(ctx, "setup-force"))
        old_unit, old_conf = ctx.unit, ctx.conf_path
        system.systemctl("disable", "--now", old_unit, check=False)
        if cascade.active(ctx):
            cascade.stop_units(ctx)             # the watcher would restore rules with old data
            cascade.teardown(ctx)               # rules are bound to the old interface and subnet
        if old_conf != os.path.join(ctx.etc, ctx.proto.iface + ".conf") and os.path.exists(old_conf):
            os.unlink(old_conf)
        if os.path.exists(os.path.join(ctx.etc, "import")):
            os.unlink(os.path.join(ctx.etc, "import"))
        if system.manages_firewall(old):
            firewall.drop(ctx, old.get("port"), old.get("wan_iface"))
        if p.bundled_bins and prm["engine"] != "kernel" and kmod.remove(ctx, quiet=True):
            ui.say("kmod_removed")
            engine_mod.left_packages_hint()
        for f in (ctx.clients_csv, ctx.removed_csv, ctx.history_csv):
            if os.path.exists(f):
                os.unlink(f)
        for f in os.listdir(ctx.clients_dir):
            if f.endswith(".conf"):
                os.unlink(os.path.join(ctx.clients_dir, f))

    net = prm["subnet"]
    s = {
        "private_key": priv,
        "public_key": pub,
        "endpoint": prm["endpoint"],
        "port": str(prm["port"]),
        "subnet": str(net),
        "server_ip": str(next(net.hosts())),
        "wan_iface": prm["wan"],
        "iface": ctx.proto.iface,
    }
    if p.obfuscation:
        s.update(gen_obfuscation())
        s["engine"] = prm["engine"]
    ctx.save_server(s)
    cfg = ctx.config()
    cfg.update({"lang": i18n.lang(), "qr": "yes" if prm["qr"] else "no",
                "default_dns": ",".join(prm["dns"]), "keepalive": prm["keepalive"]})
    ctx.save_config(cfg)
    ctx.save_clients([])
    ctx.write_format_version()
    atomic_write(ctx.conf_path, server_conf(ctx, s))
    cascade.sync(ctx)                           # cascade stays on, with the new interface and subnet

    system.systemctl("daemon-reload", check=False)
    system.systemctl("enable", ctx.unit, check=False)
    system.systemctl("restart", ctx.unit, check=False)
    system.systemctl("enable", "--now", p.collect_timer, check=False)
    firewall.add(ctx, s["port"], s["wan_iface"])

    if not system.unit_active(ctx.unit):
        raise Fail("service_failed", ctx.unit, ctx.unit)
    ui.say("started", p.title, s["endpoint"], s["port"], s["subnet"], s["server_ip"])
    if not ui.json_mode():
        firewall.warn_blockers(firewall.blockers(ctx, s["port"]))
    ui.say("setup_next", p.package)
    from . import panelsetup  # web panel (separate package): off, local or public
    web_info = panelsetup.setup_ask(ctx, getattr(a, "web", None), getattr(a, "web_port", None))
    if ui.json_mode():
        ui.emit_json({"ok": True, "endpoint": s["endpoint"], "port": int(s["port"]), "subnet": s["subnet"],
                      "server_ip": s["server_ip"], "lang": i18n.lang(), **({"web": web_info} if web_info else {})})
    return 0


