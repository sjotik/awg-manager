"""Команда setup: новый сервер."""

import os
import secrets
import shutil
import subprocess
import tempfile
import time

from . import cascade, engine as engine_mod, firewall, i18n, kmod, netutil, system, ui
from .conf import normalize
from .i18n import t
from .util import Fail, atomic_write, run, write_tar
from . import limits

DEFAULT_SUBNET = limits.SERVICE_SUBNETS[0]


def gen_obfuscation() -> dict:
    """Jc/Jmin/Jmax как на рабочем сервере; S1, S2: S1 + 56 != S2; H1..H4 — разные числа больше 4."""
    s1 = 15 + secrets.randbelow(136)
    while True:
        s2 = 15 + secrets.randbelow(136)
        if s1 + 56 != s2:
            break
    hs = set()
    while len(hs) < 4:
        hs.add(5 + secrets.randbelow(2147483643))
    h = sorted(hs, key=lambda _: secrets.randbelow(1000))
    return {"jc": "4", "jmin": "40", "jmax": "70", "s1": str(s1), "s2": str(s2),
            "h1": str(h[0]), "h2": str(h[1]), "h3": str(h[2]), "h4": str(h[3])}


OBF_KEYS = ("Jc", "Jmin", "Jmax", "S1", "S2", "H1", "H2", "H3", "H4")
OBF_KEYS_2 = ("S3", "S4", "I1", "I2", "I3", "I4", "I5")    # AmneziaWG 2.0: бывают у подхваченных серверов


def obfuscation_lines(s: dict) -> str:
    return "".join(f"{k} = {s[k.lower()]}\n" for k in OBF_KEYS + OBF_KEYS_2 if s.get(k.lower()))


def server_conf(ctx, s: dict) -> str:
    p = ctx.proto
    nat, flt = f"{p.nft_prefix}-nat", f"{p.nft_prefix}-filter"
    text = (f"[Interface]\nPrivateKey = {s['private_key']}\nAddress = {s['server_ip']}/{s['subnet'].split('/')[1]}\n"
            f"ListenPort = {s['port']}\n")
    if p.obfuscation:
        text += obfuscation_lines(s)
    text += (f"PostUp = nft add table ip {nat}; nft add chain ip {nat} postrouting {{ type nat hook postrouting priority 100 \\; }}; "
             f"nft add rule ip {nat} postrouting ip saddr {s['subnet']} oifname \"{s['wan_iface']}\" masquerade; "
             f"nft add table inet {flt}; nft add chain inet {flt} forward {{ type filter hook forward priority 0 \\; }}; "
             f"nft add rule inet {flt} forward iifname \"%i\" accept\n"
             f"PostDown = nft delete table ip {nat}; nft delete table inet {flt}\n")
    return normalize(text)


def _check_port(ans, own_port=None):
    """Порт 1..65535 и свободен. Текущий порт самого сервера (переустановка) считается свободным:
    ядерный WireGuard держит сокет без имени процесса, и по ss его не отличить от чужого."""
    if not ans.isdigit() or not 1 <= int(ans, 10) <= 65535:
        return None
    port = int(ans, 10)
    if own_port and str(port) == str(own_port):
        return port
    if system.udp_port_owner(port):
        return ("busy", port)
    return port


def collect_params(ctx, a) -> dict:
    """Параметры установки: из ключей командной строки, остальное — вопросами (или по умолчанию с -y)."""
    p = ctx.proto
    interactive_q = not ui.yes_mode()

    def get(flag_value, prompt, default, check, err):
        def strict(value):
            v = check(str(value))
            if isinstance(v, tuple):
                raise Fail("port_busy", v[1], code=2)
            if v is None or v is False:
                raise Fail(err, value, code=2)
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
    if a.qr is not None:
        qr = a.qr == "yes"
    elif interactive_q:
        qr = ui.ask_yes_no(t("q_qr"), True)
    else:
        qr = True
    engine, kcheck = "userspace", None
    if p.bundled_bins:
        if a.engine is not None:
            engine = a.engine
        elif interactive_q:
            # модуль ядра — по умолчанию, если сервер подходит; без вопросов (-y) — userspace,
            # чтобы ~700 МБ пакетов для сборки не ставились без явного --engine kernel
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
    keepalive = str(a.keepalive) if a.keepalive is not None else "25"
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
    """Архив etc, clients, data в backup/ (или в path)."""
    path = path or os.path.join(ctx.backup_dir, f"{reason}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz")
    return write_tar(path, (ctx.etc, ctx.clients_dir, ctx.data))


def drop_engine(ctx):
    """Убрать свою сборку: служба вернётся к amneziawg-go из пакета."""
    shutil.rmtree(ctx.proto.engine_dir, ignore_errors=True)


def build_amneziawg_go(ctx):
    """Свежая сборка amneziawg-go на сервере (как в скрипте). При неудаче остаётся бинарник из пакета."""
    need = [p for p in ("git", "golang-go", "ca-certificates")
            if subprocess.run(["dpkg-query", "-W", "-f=${Status}", p], capture_output=True, text=True)
            .stdout.find("install ok installed") < 0]
    tmp = tempfile.mkdtemp()
    try:
        if need:
            system.apt_install(*need)
        ui.say("building_go", "master")
        run(["git", "clone", "-q", "--depth", "1", "https://github.com/amnezia-vpn/amneziawg-go", f"{tmp}/go"])
        env = dict(os.environ, CGO_ENABLED="0", HOME=tmp, GOCACHE=f"{tmp}/cache", GOPATH=f"{tmp}/gopath")
        with system.temp_swap():
            subprocess.run(["go", "build", "-trimpath", "-ldflags", "-s -w", "-o", f"{tmp}/amneziawg-go", "."],
                           cwd=f"{tmp}/go", env=env, check=True, capture_output=True)
        rev = run(["git", "-C", f"{tmp}/go", "rev-parse", "--short", "HEAD"]).strip()
        # в engine/, а не в bin/: bin/ принадлежит пакету и перезаписывается при обновлении
        d = ctx.proto.engine_dir
        os.makedirs(d, exist_ok=True)
        os.chmod(d, 0o755)
        shutil.copy(f"{tmp}/amneziawg-go", os.path.join(d, "amneziawg-go.new"))
        os.chmod(os.path.join(d, "amneziawg-go.new"), 0o755)
        os.replace(os.path.join(d, "amneziawg-go.new"), os.path.join(d, "amneziawg-go"))
        atomic_write(os.path.join(d, "VERSION"), f"amneziawg-go master ({rev}), built {time.strftime('%Y-%m-%d')}\n", 0o644)
        return True
    except Exception:
        ui.warn("build_failed")
        drop_engine(ctx)
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if need:
            ui.say("removing_build_pkgs", " ".join(need))
            env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
            subprocess.run(["apt-get", "purge", "-y", "-qq", *need], env=env, capture_output=True)
            subprocess.run(["apt-get", "autoremove", "-y", "-qq"], env=env, capture_output=True)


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

    if prm["qr"] and not system.run_ok(["sh", "-c", "command -v qrencode"]):
        ui.say("installing_qrencode")
        try:
            system.apt_install("qrencode")
        except subprocess.CalledProcessError:
            pass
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

    # ключи — до удаления старых файлов: если genkey упадёт, прежняя установка останется целой
    priv = system.genkey(ctx)
    pub = system.pubkey(ctx, priv)
    ctx.ensure_dirs()
    if reinstall:
        old = ctx.server()
        ui.say("backup_saved", backup(ctx, "setup-force"))
        old_unit, old_conf = ctx.unit, ctx.conf_path
        system.systemctl("disable", "--now", old_unit, check=False)
        if cascade.active(ctx):
            cascade.stop_units(ctx)             # наблюдатель вернул бы правила со старыми данными
            cascade.teardown(ctx)               # правила привязаны к прежним интерфейсу и подсети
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
        "server_ip": str(list(net.hosts())[0]),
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
    cascade.sync(ctx)                           # каскад остаётся включённым — с новыми интерфейсом и подсетью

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
    from . import panelsetup                    # веб-панель (отдельный пакет): выключена, локально или из интернета
    web_info = panelsetup.setup_ask(ctx, getattr(a, "web", None), getattr(a, "web_port", None))
    if ui.json_mode():
        ui.emit_json({"ok": True, "endpoint": s["endpoint"], "port": int(s["port"]), "subnet": s["subnet"],
                      "server_ip": s["server_ip"], "lang": i18n.lang(), **({"web": web_info} if web_info else {})})
    return 0


