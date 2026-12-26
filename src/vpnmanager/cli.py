"""Entry point: argument parsing, menu, exit codes."""

import argparse
import contextlib
import os
import subprocess
import sys
import syslog

from . import (
    JSON_SCHEMA,
    __version__,
    balancer,
    cascade,
    clients,
    engine,
    firewall,
    i18n,
    importer,
    kmod,
    limits,
    manage,
    obstate,
    outbound,
    route,
    system,
    traffic,
    ui,
)
from . import setup as setup_mod
from .i18n import t
from .proto import PROTOS
from .store import Ctx
from .util import EXIT_ERR, EXIT_OK, EXIT_USAGE, Back, Fail, Lock, Quit, read_kv

ALIASES = {"rm": "remove", "del": "remove", "ls": "list", "qr": "show"}
# commands with --check: validate arguments and future nft rules without changes
CHECK_COMMANDS = "add, remove, rename, route, outbound add|remove, cascade on|off, balancer MODE, config set"


def _common_args(sub_level):
    """Common options go before or after the command. Subcommands default to SUPPRESS, otherwise the subparser
    would overwrite a value given before the command (`--json list`) with False."""
    d = {"default": argparse.SUPPRESS} if sub_level else {}
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", **d)
    common.add_argument("--lang", choices=["ru", "en"], **d)
    common.add_argument("-y", "--yes", action="store_true", **d)
    common.add_argument("-h", "--help", action="store_true", **d)
    common.add_argument("--check", action="store_true", **d)
    return common


def build_parser(proto):
    ap = argparse.ArgumentParser(prog=proto.package, add_help=False, parents=[_common_args(False)])
    ap.add_argument("--version", action="store_true")
    common = _common_args(True)
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("setup", parents=[common], add_help=False)
    s.add_argument("--subnet")
    s.add_argument("--port")
    s.add_argument("--iface")
    s.add_argument("--endpoint")
    s.add_argument("--dns")
    s.add_argument("--qr", choices=["yes", "no"])
    s.add_argument("--keepalive", type=int)
    s.add_argument("--force", action="store_true")
    s.add_argument("--web", choices=["off", "local", "public"])
    s.add_argument("--web-port")
    s.add_argument("--engine", choices=["kernel", "userspace", "build"] if proto.bundled_bins else [])

    if proto.bundled_bins:
        en = sub.add_parser("engine", parents=[common], add_help=False)
        en.add_argument("target", nargs="?")

    if proto.cascade:
        ob = sub.add_parser("outbound", parents=[common], add_help=False)
        ob.add_argument("action", nargs="?", choices=["add", "remove", "list", "geo", "rename"], default="list")
        ob.add_argument("name", nargs="?")
        ob.add_argument("arg2", nargs="?")       # geo: country code; rename: new name
        ob.add_argument("--conf")
        cs = sub.add_parser("cascade", parents=[common], add_help=False)
        cs.add_argument("state", nargs="?", choices=["on", "off"])
        cs.add_argument("--to")
        rt = sub.add_parser("route", parents=[common], add_help=False)
        rt.add_argument("args", nargs="*")
        rt.add_argument("--fallback", choices=list(route.FALLBACKS))
        bl = sub.add_parser("balancer", parents=[common], add_help=False)
        bl.add_argument("mode", nargs="?", choices=list(obstate.MODES))
        sub.add_parser("_balancer", parents=[common], add_help=False)
        up = sub.add_parser("_outbound-up", parents=[common], add_help=False)
        up.add_argument("iface")

    a = sub.add_parser("add", parents=[common], add_help=False)
    a.add_argument("name", nargs="?")
    a.add_argument("--ip")
    a.add_argument("--dns")
    a.add_argument("--keepalive", type=int)
    if proto.cascade:
        a.add_argument("--route")
        a.add_argument("--fallback", choices=list(route.FALLBACKS))

    r = sub.add_parser("remove", aliases=["rm", "del"], parents=[common], add_help=False)
    r.add_argument("name", nargs="?")

    sub.add_parser("list", aliases=["ls"], parents=[common], add_help=False)

    sh = sub.add_parser("show", aliases=["qr"], parents=[common], add_help=False)
    sh.add_argument("name", nargs="?")
    g = sh.add_mutually_exclusive_group()
    g.add_argument("--conf", action="store_true")
    g.add_argument("--qr", action="store_true", dest="only_qr")

    st = sub.add_parser("stats", parents=[common], add_help=False)
    st.add_argument("month", nargs="?")
    st.add_argument("--name")

    c = sub.add_parser("collect", parents=[common], add_help=False)
    c.add_argument("--force", action="store_true")
    c.add_argument("--quiet", action="store_true")

    un = sub.add_parser("uninstall", parents=[common], add_help=False)
    g = un.add_mutually_exclusive_group()
    g.add_argument("--keep-data", action="store_true")
    g.add_argument("--purge", action="store_true")

    im = sub.add_parser("import", parents=[common], add_help=False)
    im.add_argument("--conf")
    im.add_argument("--names")
    im.add_argument("--rollback", action="store_true")

    cf = sub.add_parser("config", parents=[common], add_help=False)
    cf.add_argument("action", choices=["list", "get", "set"])
    cf.add_argument("key", nargs="?")
    cf.add_argument("value", nargs="?")

    rn = sub.add_parser("rename", parents=[common], add_help=False)
    rn.add_argument("old")
    rn.add_argument("new")

    ri = sub.add_parser("reissue", parents=[common], add_help=False)
    ri.add_argument("name")

    bk = sub.add_parser("backup", parents=[common], add_help=False)
    bk.add_argument("file", nargs="?")

    rs = sub.add_parser("restore", parents=[common], add_help=False)
    rs.add_argument("file")
    rs.add_argument("--trust", action="store_true")

    wb = sub.add_parser("web", parents=[common], add_help=False)      # web panel (separate package)
    wb.add_argument("action", nargs="?", choices=["status", "off", "local", "public", "login", "path", "renew",
                                                  "allow", "confirm", "rollback"])
    wb.add_argument("args", nargs="*")                # allow: add|remove|set|clear and addresses
    wb.add_argument("--trial")                        # trial change from the panel: seconds until rollback
    wb.add_argument("--reset", action="store_true")
    wb.add_argument("--port")
    wb.add_argument("--cert")
    wb.add_argument("--key")
    wb.add_argument("--host", action="append")
    wb.add_argument("--user")

    up = sub.add_parser("update", parents=[common], add_help=False)   # new version from project releases
    up.add_argument("action", nargs="?", choices=["status", "check", "install", "apply"])
    up.add_argument("files", nargs="*")               # apply: verified packages (<package>-update unit)

    for name in ("restart", "start", "stop", "reload", "help", "status", "_postinst", "_prerm", "_cascade-boot",
                 "_snapshot"):
        sub.add_parser(name, parents=[common], add_help=False)
    return ap


def resolve_lang(ctx, a):
    saved = read_kv(ctx.config_path).get("lang")
    i18n.set_lang(a.lang or saved or i18n.detect_default())


def help_text(ctx):
    awg, cas = ctx.proto.bundled_bins, ctx.proto.cascade
    parts = {"{engine}": t("help_engine") if awg else "", "{engine_cmd}": t("help_engine_cmd") if awg else "",
             "{add_route}": t("help_add_route") if cas else "",
             "{outbound}": "".join(t(k) for k in ("help_outbound", "help_cascade", "help_balancer", "help_route"))
             if cas else ""}
    text = t("help").replace("{prog}", ctx.prog)
    for k, v in parts.items():
        text = text.replace(k, v)
    return text


# ---------- service ----------
def restart(ctx):
    ctx.require_configured()
    ui.say("restarting", ctx.unit)
    system.systemctl("restart", ctx.unit, check=False)
    if not system.unit_active(ctx.unit):
        raise Fail("restart_failed")
    ui.say("restarted", ctx.proto.title)


# ---------- package lifecycle ----------
def pkg_postinst(ctx):
    """Package install or upgrade. If the server is configured (data kept after remove, or an upgrade), enable
    the unit and timer and restore ufw rules; a running VPN is not touched on upgrade."""
    system.systemctl("daemon-reload", check=False)
    if not ctx.configured():
        print(t("setup_hint", ctx.prog))
        return EXIT_OK
    s = ctx.server()
    if ctx.proto.bundled_bins and s.get("engine") == "kernel":
        _postinst_kmod(ctx)
    try:
        cascade.sync(ctx)                       # before the VPN starts; on failure ExecStartPre stops the VPN
    except Fail as e:
        print(ui.error_text(e.key, *e.args_), file=sys.stderr)
    if ctx.proto.cascade:
        system.systemctl("try-restart", obstate.unit(ctx), check=False)   # upgrade: watcher with the new code
    system.systemctl("enable", ctx.unit, check=False)
    system.systemctl("enable", ctx.proto.collect_timer, check=False)
    if not system.unit_active(ctx.unit):
        system.systemctl("start", ctx.unit, check=False)
    system.systemctl("start", ctx.proto.collect_timer, check=False)
    if system.manages_firewall(s):
        firewall.add(ctx, s["port"], s["wan_iface"], quiet=True)
    outbound.start_all(ctx)
    print(t("postinst_found", ctx.root, ctx.unit))
    return EXIT_OK


def _postinst_kmod(ctx):
    """Kernel module on package install: build the new version or bring it back after apt remove. apt is
    unavailable here (dpkg holds the lock), so only dkms and installed headers are used. On failure the
    service runs on amneziawg-go and status explains what to do."""
    try:
        if kmod.installed_versions():
            done, err = kmod.upgrade(ctx)
            if done:
                print(t("kmod_upgraded", kmod.bundled_version(ctx), ctx.prog))
            elif err:
                print(t("kmod_upgrade_failed", kmod.bundled_version(ctx), kmod.installed_versions()[0],
                        f"/root/{kmod.DKMS_NAME}-make.log"), file=sys.stderr)
        else:
            # after apt remove dkms and headers usually remain: rebuild without apt
            problems, pkgs = kmod.check(ctx, refresh=False)
            if problems or pkgs:
                print(t("kmod_postinst_failed", ctx.prog), file=sys.stderr)
            else:
                kmod.install(ctx)
    except (Fail, OSError, subprocess.SubprocessError):
        print(t("kmod_postinst_failed", ctx.prog), file=sys.stderr)


def pkg_prerm(ctx):
    """Package removal (not upgrade): stop the unit and timer, drop ufw rules; data stays."""
    system.systemctl("disable", "--now", ctx.proto.collect_timer, check=False)
    system.systemctl("disable", "--now", ctx.unit, check=False)
    had_cascade = cascade.active(ctx)
    if had_cascade:                             # stop the watcher first so it does not heal what we remove
        cascade.stop_units(ctx)
    outbound.stop_all(ctx)
    if had_cascade:                             # the VPN is stopped; flag files stay with the data
        with contextlib.suppress(Fail, OSError):
            cascade.teardown(ctx)
    if ctx.proto.bundled_bins:
        with contextlib.suppress(OSError):
            kmod.remove(ctx, quiet=True)
    if ctx.configured():
        try:
            s = ctx.server()
            if system.manages_firewall(s):
                firewall.drop(ctx, s.get("port"), s.get("wan_iface"))
        except Fail:
            pass
    return EXIT_OK


def uninstall(ctx, a):
    """Remove the server and the package. Cleanup lives in prerm/postrm, so this matches apt remove / purge.
    -y keeps the data: deleting it needs an explicit --purge."""
    status = system.run(["dpkg-query", "-W", "-f=${Status}", ctx.prog], check=False)
    if "install ok installed" not in status:
        raise Fail("uninstall_not_pkg", ctx.prog)
    if a.purge:
        purge = True
    elif a.keep_data or ui.yes_mode():
        purge = False
    else:
        purge = not ui.ask_yes_no(t("q_keep_data", ctx.root), True)
    if not ui.ask_yes_no(t("q_confirm_purge" if purge else "q_confirm_uninstall", ctx.prog), False):
        ui.say("cancelled")
        return EXIT_OK
    ui.say("uninstalling_purge" if purge else "uninstalling", ctx.prog)
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    p = subprocess.run(["apt-get", "-y", "-q", "purge" if purge else "remove", ctx.prog],
                       env=env, text=True, capture_output=True, check=False)
    if p.returncode != 0:
        lock = "lock" in (p.stderr or "").lower()
        last = ((p.stderr or "").strip().splitlines() or [""])[-1]
        raise Fail("uninstall_dpkg_busy" if lock else "uninstall_failed", last)
    ui.say("uninstalled_purge" if purge else "uninstalled", ctx.prog, ctx.root)
    return EXIT_OK


# ---------- menu ----------
def menu(ctx):
    p = ctx.proto
    while True:
        print()
        print(t("menu_title"))
        for line in t("menu_items"):
            print(line.format(p.title))
        choice = ui.read_line(t("q_choice") + ": ")
        if choice is None or choice.strip() == "0":    # end of input or 0: exit
            return EXIT_OK
        choice = choice.strip()
        try:
            went_back = run_menu_action(ctx, choice)
        except Quit:
            return EXIT_OK
        except Fail as e:
            print(ui.error_text(e.key, *e.args_), file=sys.stderr)
            went_back = False
        resolve_lang(ctx, argparse.Namespace(lang=None))   # setup may have changed the language
        if went_back:
            continue
        if not ui.pause():
            return EXIT_OK


def run_menu_action(ctx, choice) -> bool:
    """True if the user went back (the menu then shows without a pause)."""
    if choice == "1":
        with Lock(ctx.lock_path):
            setup_mod.setup(ctx, argparse.Namespace(
                subnet=None, port=None, iface=None, endpoint=None, dns=None, qr=None,
                keepalive=None, force=ctx.configured(), engine=None, lang=None))
    elif choice == "2":
        try:
            with Lock(ctx.lock_path):
                clients.add(ctx)
        except Back:
            return True
    elif choice == "3":
        return menu_remove(ctx)
    elif choice == "4":
        clients.list_(ctx)
    elif choice == "5":
        return menu_show(ctx)
    elif choice == "6":
        restart(ctx)
    else:
        ui.say("bad_choice")
        return True
    return False


def _label(c):
    return f"{c['name']} ({' '.join(x.split('/')[0] for x in c['ips'].split())})"


def menu_remove(ctx) -> bool:
    ctx.require_configured()
    while True:
        cl = ctx.clients()
        if not cl:
            ui.say("no_clients")
            return False
        try:
            c = ui.pick(cl, _label)
        except Back:
            return True
        if not ui.ask_yes_no(t("q_confirm_remove", c["name"]), False):
            ui.say("cancelled")
            continue
        with Lock(ctx.lock_path):
            clients.remove(ctx, c["name"])


def menu_show(ctx) -> bool:
    ctx.require_configured()
    while True:
        cl = ctx.clients()
        if not cl:
            ui.say("no_clients")
            return False
        try:
            c = ui.pick(cl, _label)
        except Back:
            return True
        try:
            clients.show(ctx, c["name"])
        except Fail as e:
            print(ui.error_text(e.key, *e.args_), file=sys.stderr)
        if not ui.pause():
            raise Quit()


# ---------- journal ----------
# Changing commands, one line each: the action only. No client or outbound names, addresses, keys, configs or
# values: "config set KEY" without the value, "engine kernel", "balancer ping" (fixed words).
PLAIN = {"setup", "add", "remove", "rename", "reissue", "import", "backup", "restore", "uninstall",
         "start", "stop", "restart", "reload"}
SUB_CHANGE = {"outbound": ("add", "remove", "geo", "rename"), "update": ("install", "apply"),
              "web": ("off", "local", "public", "login", "path", "renew", "allow", "confirm", "rollback")}


def action_of(a, cmd) -> str | None:
    """What a command changes, as fixed words; None for reads, --check and internal commands."""
    if getattr(a, "check", False) or not cmd or cmd.startswith("_"):
        return None
    if cmd in PLAIN:
        return cmd
    if cmd in SUB_CHANGE:
        act = getattr(a, "action", None)
        return f"{cmd} {act}" if act in SUB_CHANGE[cmd] else None
    if cmd == "cascade" and a.state:
        return f"cascade {a.state}"
    if cmd == "balancer" and a.mode:
        return f"balancer {a.mode}"
    if cmd == "engine" and a.target in ("kernel", "userspace", "build"):
        return f"engine {a.target}"
    if cmd == "route" and (a.fallback or len(a.args) > 1):
        return "route"
    if cmd == "config" and a.action == "set":
        return f"config set {a.key}" if a.key in manage.config_keys_all() else "config set"
    return None


def journal(ctx, action, result):
    source = "panel" if os.environ.get(limits.ACTION_SOURCE_ENV) == "panel" else "cli"
    try:
        syslog.openlog(ctx.proto.package, 0, syslog.LOG_DAEMON)
        syslog.syslog(syslog.LOG_INFO if result == "ok" else syslog.LOG_WARNING,
                      f"action={action.replace(' ', '.')} result={result} source={source}")
        syslog.closelog()
    except OSError:
        pass                                    # no syslog socket: the command itself still works


# ---------- dispatch ----------
def dispatch(ctx, a):
    cmd = ALIASES.get(a.cmd, a.cmd)
    if a.help or cmd == "help":
        print(help_text(ctx))
        return EXIT_OK
    if a.version:
        print(f"{ctx.prog} {__version__}")
        return EXIT_OK
    if os.geteuid() != 0:
        raise Fail("need_root")
    if getattr(a, "keepalive", None) is not None and not 0 <= a.keepalive <= limits.KEEPALIVE_MAX:
        raise Fail("bad_args", f"--keepalive 0..{limits.KEEPALIVE_MAX}", code=EXIT_USAGE)
    if getattr(a, "check", False) and not _checkable(cmd, a):
        raise Fail("check_unsupported", cmd or "—", CHECK_COMMANDS, code=EXIT_USAGE)
    if cmd is None:
        if ui.json_mode():
            raise Fail("json_menu", code=EXIT_USAGE)
        return menu(ctx)

    if cmd == "setup":
        with Lock(ctx.lock_path):
            return setup_mod.setup(ctx, a)
    if cmd == "engine":
        with Lock(ctx.lock_path):
            return engine.engine_cmd(ctx, a.target)
    if cmd == "outbound":
        return outbound_cmd(ctx, a)
    if cmd == "cascade":
        if a.to is not None and a.state != "off":
            raise Fail("bad_args", "cascade off --to direct|OUTBOUND", code=EXIT_USAGE)
        if a.state is None:
            cascade.show(ctx)
        else:
            with Lock(ctx.lock_path):
                cascade.turn(ctx, a.state == "on", a.to)
        return EXIT_OK
    if cmd == "route":
        return route_cmd(ctx, a)
    if cmd == "balancer":
        if a.mode is None:
            balancer.show(ctx)
        else:
            with Lock(ctx.lock_path):
                balancer.set_mode(ctx, a.mode)
        return EXIT_OK
    if cmd == "_snapshot":                      # whole state as one JSON for the web panel
        from . import snapshot
        snapshot.snapshot(ctx)
        return EXIT_OK
    if cmd == "update":                         # no Lock: apt and the new postinst run in parallel
        from . import update
        return update.command(ctx, a) or EXIT_OK
    if cmd == "web":                            # the panel is a separate package: forward the command
        from . import panelsetup
        return panelsetup.command(ctx, a) or EXIT_OK
    if cmd == "_balancer":                      # watcher unit
        balancer.serve(ctx)
        return EXIT_OK
    if cmd == "_cascade-boot":                  # cascade unit and VPN ExecStartPre: rules before the VPN
        cascade.boot(ctx)
        return EXIT_OK
    if cmd == "_outbound-up":                   # ExecStartPost of an outbound unit
        cascade.outbound_up(ctx, a.iface)
        return EXIT_OK
    if cmd == "add":
        with Lock(ctx.lock_path), contextlib.suppress(Back):
            clients.add(ctx, a.name, ip=a.ip, dns=a.dns, keepalive=a.keepalive,
                        route_value=getattr(a, "route", None), fallback=getattr(a, "fallback", None))
        return EXIT_OK
    if cmd == "remove":
        if a.name:
            if not ui.yes_mode() and not ui.check_mode() and ui.interactive() and \
                    not ui.ask_yes_no(t("q_confirm_remove", a.name), False):
                ui.say("cancelled")
                return EXIT_OK
            with Lock(ctx.lock_path):
                clients.remove(ctx, a.name)
            return EXIT_OK
        with contextlib.suppress(Quit):
            menu_remove(ctx)
        return EXIT_OK
    if cmd == "list":
        clients.list_(ctx)
        return EXIT_OK
    if cmd == "show":
        if a.name:
            clients.show(ctx, a.name, "conf" if a.conf else "qr" if a.only_qr else "both")
            return EXIT_OK
        with contextlib.suppress(Quit):
            menu_show(ctx)
        return EXIT_OK
    if cmd == "stats":
        traffic.stats(ctx, a.month, a.name)
        return EXIT_OK
    if cmd == "collect":
        return traffic.collect(ctx, force=a.force, quiet=a.quiet)
    if cmd == "restart":
        restart(ctx)
        return EXIT_OK
    if cmd in ("start", "stop"):
        ctx.require_configured()
        system.systemctl(cmd, ctx.unit, check=False)
        return EXIT_OK
    if cmd == "uninstall":
        return uninstall(ctx, a)
    if cmd == "import":
        with Lock(ctx.lock_path):
            if a.rollback:
                importer.rollback(ctx)
            else:
                importer.do_import(ctx, a.conf, a.names)
        return EXIT_OK
    if cmd == "status":
        manage.status(ctx)
        return EXIT_OK
    if cmd == "config":
        if a.action in ("get", "set") and not a.key:
            raise Fail("bad_args", f"config {a.action} KEY" + (" VALUE" if a.action == "set" else ""),
                       code=EXIT_USAGE)
        if a.action == "set" and a.value is None:
            raise Fail("bad_args", "config set KEY VALUE", code=EXIT_USAGE)
        if a.action == "set":
            with Lock(ctx.lock_path):
                manage.config_cmd(ctx, "set", a.key, a.value)
        else:
            manage.config_cmd(ctx, a.action, a.key)
        return EXIT_OK
    if cmd == "rename":
        with Lock(ctx.lock_path):
            manage.rename(ctx, a.old, a.new)
        return EXIT_OK
    if cmd == "reissue":
        if not ui.yes_mode() and ui.interactive() and not ui.ask_yes_no(t("q_confirm_reissue", a.name), False):
            ui.say("cancelled")
            return EXIT_OK
        with Lock(ctx.lock_path):
            manage.reissue(ctx, a.name)
        return EXIT_OK
    if cmd == "backup":
        with Lock(ctx.lock_path):
            manage.backup(ctx, a.file)
        return EXIT_OK
    if cmd == "restore":
        with Lock(ctx.lock_path):
            manage.restore(ctx, a.file, a.trust)
        return EXIT_OK
    if cmd == "_postinst":                      # package postinst: bring everything back if data exists
        return pkg_postinst(ctx)
    if cmd == "_prerm":                         # package prerm on removal: stop units, drop rules
        return pkg_prerm(ctx)
    if cmd == "reload":                         # unit ExecReload
        ctx.require_configured()
        system.apply_conf(ctx)
        return EXIT_OK
    raise Fail("unknown_cmd", cmd, code=EXIT_USAGE)


def outbound_cmd(ctx, a):
    if ((a.conf and a.action != "add") or (a.name and a.action == "list")
            or (a.arg2 and a.action not in ("geo", "rename"))):
        raise Fail("bad_args",
                   "outbound [list] | add NAME --conf FILE | remove NAME | rename NAME NEW | geo NAME CC|auto",
                   code=EXIT_USAGE)

    def stage(rows, clients=None):              # cascade rules for the future registry, before files are written
        if not cascade.active(ctx):
            return "skipped"
        return cascade.stage(ctx, check=ui.check_mode(), rows=rows, clients=clients)

    if a.action == "geo":
        if not a.name or not a.arg2:
            raise Fail("bad_args", "outbound geo NAME CC|auto", code=EXIT_USAGE)
        with Lock(ctx.lock_path):
            outbound.set_country(ctx, a.name, a.arg2)
        return EXIT_OK
    if a.action == "rename":
        if not a.name or not a.arg2:
            raise Fail("bad_args", "outbound rename NAME NEW", code=EXIT_USAGE)
        with Lock(ctx.lock_path):
            outbound.rename(ctx, a.name, a.arg2, stage=stage)
            if not ui.check_mode():
                cascade.sync(ctx, rebuild=False)
        return EXIT_OK
    if a.action == "list":
        outbound.list_(ctx)
        return EXIT_OK
    if not a.name:
        raise Fail("bad_args", f"outbound {a.action} NAME" + (" --conf FILE" if a.action == "add" else ""),
                   code=EXIT_USAGE)
    if a.action == "add":
        if not a.conf:
            raise Fail("bad_args", "outbound add NAME --conf FILE", code=EXIT_USAGE)
        with Lock(ctx.lock_path):
            # the new outbound joins the cascade pick at once
            outbound.add(ctx, a.name, a.conf, on_saved=lambda: cascade.sync(ctx), stage=stage)
        return EXIT_OK
    if not ui.yes_mode() and not ui.check_mode() and ui.interactive() and \
            not ui.ask_yes_no(t("ob_q_remove", a.name), False):
        ui.say("cancelled")
        return EXIT_OK
    with Lock(ctx.lock_path):
        n = next((int(r["id"]) for r in outbound.rows(ctx) if r["name"] == a.name), None)
        outbound.remove(ctx, a.name, stage=stage)
        if ui.check_mode():
            return EXIT_OK
        if cascade.active(ctx):
            cascade.sync(ctx)
            cascade.forget(n)
    return EXIT_OK


def route_cmd(ctx, a):
    """route: all clients; route NAME: one; route NAME [NAME ...] MODE [--fallback X]: set (the last argument is
    the route); route NAME --fallback X: fallback only."""
    args = a.args
    if not args or (len(args) == 1 and not a.fallback):
        if a.fallback:
            raise Fail("bad_args",
                       "route NAME [NAME ...] [cascade|direct|OUTBOUND] [--fallback blocked|cascade|direct]",
                       code=EXIT_USAGE)
        cascade.route_show(ctx, args[0] if args else None)
        return EXIT_OK
    names, value = (args, None) if len(args) == 1 else (args[:-1], args[-1])
    if value is not None and a.fallback:
        # route A B --fallback X: if the last argument is a client, not a route, only fallbacks change
        clients = {c["name"] for c in ctx.clients()}
        is_route = value in route.RESERVED or value in {r["name"] for r in outbound.rows(ctx)}
        if value in clients and is_route:
            raise Fail("route_client_ambiguous", value, code=EXIT_USAGE)
        if value in clients:
            names, value = args, None
    with Lock(ctx.lock_path):
        cascade.route_set(ctx, names, value, a.fallback)
    return EXIT_OK


def _checkable(cmd, a) -> bool:
    return ((cmd == "rename") or (cmd in ("add", "remove") and bool(a.name))
            or (cmd == "route" and (len(a.args) >= 2 or bool(a.fallback)))
            or (cmd == "outbound" and a.action in ("add", "remove", "rename", "geo"))
            or (cmd == "cascade" and a.state is not None) or (cmd == "balancer" and a.mode is not None)
            or (cmd == "config" and a.action == "set"))


def main(proto_name: str, argv=None) -> int:
    if proto_name == "panel":                   # the web panel package has its own program
        from . import panelcli
        return panelcli.main(argv)
    proto = PROTOS[proto_name]
    ctx = Ctx(proto)
    i18n.set_lang(read_kv(ctx.config_path).get("lang") or i18n.detect_default())
    ap = build_parser(proto)
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return EXIT_USAGE if e.code else EXIT_OK
    resolve_lang(ctx, a)
    ui.set_mode(json_mode=a.json, yes=a.yes, check=a.check)
    action = action_of(a, ALIASES.get(a.cmd, a.cmd)) if os.geteuid() == 0 else None
    try:
        rc = dispatch(ctx, a)
        if action:
            journal(ctx, action, "ok" if rc == EXIT_OK else f"exit{rc}")
        return rc
    except Quit:
        if action:
            journal(ctx, action, "cancelled")
        return EXIT_OK
    except Fail as e:
        if action:
            journal(ctx, action, e.key)
        msg = t(e.key, *e.args_)
        if a.json:
            print(system.json_dumps({"schema": JSON_SCHEMA, "error": e.key, "message": msg, **e.extra}),
                  file=sys.stderr)
        else:
            print(t("error", msg), file=sys.stderr)
        return e.code
    except (OSError, subprocess.CalledProcessError) as e:
        if action:
            journal(ctx, action, "os_error" if isinstance(e, OSError) else "cmd_failed")
        # unexpected command or file failure: a clear message (JSON on stderr) instead of a traceback
        if isinstance(e, subprocess.CalledProcessError):
            detail = ((e.stderr or "").strip().splitlines() or [f"exit {e.returncode}"])[-1]
            key, args = "cmd_failed", (" ".join(map(str, e.cmd)), detail)
        else:
            key, args = "os_error", (str(e),)
        if a.json:
            print(system.json_dumps({"schema": JSON_SCHEMA, "error": key, "message": t(key, *args)}),
                  file=sys.stderr)
        else:
            print(t("error", t(key, *args)), file=sys.stderr)
        return EXIT_ERR
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return EXIT_ERR
