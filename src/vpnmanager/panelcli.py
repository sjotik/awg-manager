"""awg-manager-panel: web panel for awg-manager and wg-manager, a separate package, one panel per server.

  awg-manager-panel                      state: mode, address, user, services
  awg-manager-panel local|public|off     mode (see panel.py: --port, --cert/--key, --host, --trial)
  awg-manager-panel login|path|allow …   login and password, secret path, IP access
  awg-manager-panel services             installed services and defaults for setting up a new one
  awg-manager-panel install awg|wg       install a service from the release matching the panel (signature, space)
  awg-manager-panel setup awg|wg …       initial service setup (--subnet --port --iface --endpoint --dns)
  awg-manager-panel update [check|install]   update the panel and services to one version
"""

import argparse
import os
import subprocess
import sys

from . import JSON_SCHEMA, __version__, i18n, panel, services, system, ui, update
from .i18n import t
from .proto import PANEL, PROTOS
from .store import Ctx
from .util import EXIT_ERR, EXIT_OK, EXIT_USAGE, Fail, Lock, Quit

WEB_ACTIONS = ["status", "off", "local", "public", "login", "path", "renew", "allow", "confirm", "rollback"]
ACTIONS = [*WEB_ACTIONS, "services", "install", "remove", "setup", "update", "_web", "_helper", "_postinst", "_prerm"]
SETUP_OPTS = ("subnet", "port", "iface", "endpoint", "dns")


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    for flag, kw in (("--json", {"action": "store_true"}), ("--lang", {"choices": ["ru", "en"]}),
                     ("-y", {"action": "store_true", "dest": "yes"}),
                     ("-h", {"action": "store_true", "dest": "help"})):
        common.add_argument(flag, default=argparse.SUPPRESS, **kw)
    ap = argparse.ArgumentParser(prog=PANEL.package, add_help=False, parents=[common])
    ap.set_defaults(json=False, lang=None, yes=False, help=False)
    ap.add_argument("action", nargs="?", default="status", choices=ACTIONS)
    ap.add_argument("args", nargs="*")
    for o in ("--port", "--cert", "--key", "--user", "--subnet", "--iface", "--endpoint", "--dns"):
        ap.add_argument(o)
    ap.add_argument("--trial", type=int)
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--host", action="append")
    return ap


def _svc(name):
    p = PROTOS.get(name or "")
    if not p:
        raise Fail("bad_args", "awg|wg", code=EXIT_USAGE)
    return p


def services_cmd(ctx, name=None):
    if name:                                    # defaults for the service setup form
        s = services.suggest(_svc(name))
        if ui.json_mode():
            ui.emit_json({"suggest": s})
        else:
            print(s)
        return
    lst = services.all_info()
    if ui.json_mode():
        ui.emit_json({"services": lst, "panel": __version__})
        return
    for d in lst:
        state = (t("running") if d.get("active") else t("stopped")) if d.get("configured") else \
            t("svc_not_configured") if d["installed"] else t("svc_not_installed")
        print(f"  {d['package']:<14} {d.get('version') or '—':<8} {state}")


def install_cmd(ctx, name):
    p = _svc(name)
    if services.installed(p):
        raise Fail("svc_installed", p.package, code=EXIT_USAGE)
    rel = update.run_install(ctx, [p.package], version=__version__, kind="service")
    if ui.json_mode():
        ui.emit_json({"ok": True, "started": True, "package": p.package, "version": rel["version"],
                      "unit": update.unit(ctx)})
    else:
        ui.say("svc_install_started", p.package, rel["version"], update.unit(ctx))


def remove_cmd(ctx, name):
    """Remove a service completely (purge): package, settings, clients, keys. Back up first if needed."""
    p = _svc(name)
    if not services.installed(p):
        raise Fail("svc_not_installed_err", p.package, code=EXIT_USAGE)
    if not ui.json_mode() and not ui.ask_yes_no(t("q_confirm_purge", p.package), False):
        ui.say("cancelled")
        return
    update.run_remove(ctx, p.package)
    if ui.json_mode():
        ui.emit_json({"ok": True, "started": True, "package": p.package, "unit": update.unit(ctx)})
    else:
        ui.say("svc_remove_started", p.package, update.unit(ctx))


def setup_cmd(ctx, a, name):
    """Initial service setup without questions: its own setup -y with the given values."""
    p = _svc(name)
    if not services.installed(p):
        raise Fail("svc_not_installed_err", p.package, code=EXIT_USAGE)
    if Ctx(p).configured():
        raise Fail("svc_configured", p.package, code=EXIT_USAGE)
    argv = [services.prog(p), "setup", "-y", "--lang", i18n.lang(), "--qr", "yes"]     # the panel brings qrencode
    for opt in SETUP_OPTS:
        v = getattr(a, opt)
        if v:
            argv += [f"--{opt}", v]
    if ui.json_mode():
        argv.insert(1, "--json")
    r = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    return r.returncode


def dispatch(ctx, a):
    act = a.action
    arg = (a.args or [None])[0]
    if act != "_web" and os.geteuid() != 0:     # only the panel unit runs without root
        raise Fail("need_root")
    if act in WEB_ACTIONS:
        a.action = None if act == "status" else act
        if act == "status":
            panel.show(ctx)
            if not ui.json_mode():
                services_cmd(ctx)
            return EXIT_OK
        with Lock(panel.lock_path(ctx)):
            panel.command(ctx, a)
        return EXIT_OK
    if act == "_web":                           # panel unit, as its own user
        from . import web
        web.serve(ctx)
        return EXIT_OK
    if act == "_helper":                        # panel helper (systemd socket)
        from . import helper
        helper.serve(ctx)
        return EXIT_OK
    if act == "_postinst":
        panel.postinst(ctx)
        return EXIT_OK
    if act == "_prerm":
        panel.remove_units(ctx)
        return EXIT_OK
    if act == "services":
        services_cmd(ctx, arg)
    elif act == "install":
        install_cmd(ctx, arg)
    elif act == "setup":
        return setup_cmd(ctx, a, arg)
    elif act == "remove":
        remove_cmd(ctx, arg)
    elif act == "update":
        a.action, a.files = (a.args[0] if a.args else "status"), a.args[1:]
        if a.action not in ("status", "check", "install", "apply", "purge"):
            raise Fail("bad_args", "update [check|install]", code=EXIT_USAGE)
        return update.command(ctx, a) or EXIT_OK
    return EXIT_OK


def main(argv=None) -> int:
    ctx = Ctx(PANEL)
    i18n.set_lang(i18n.detect_default())
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["web"]:                     # old form "… web local", still used in message hints
        argv = argv[1:]
    try:
        a = build_parser().parse_args(argv)
    except SystemExit as e:
        return EXIT_USAGE if e.code else EXIT_OK
    if a.lang:
        i18n.set_lang(a.lang)
    if a.help:
        print(t("panel_help").replace("{prog}", PANEL.package))
        return EXIT_OK
    ui.set_mode(json_mode=a.json, yes=a.yes, check=False)
    try:
        return dispatch(ctx, a)
    except Quit:
        return EXIT_OK
    except Fail as e:
        msg = t(e.key, *e.args_)
        if a.json:
            print(system.json_dumps({"schema": JSON_SCHEMA, "error": e.key, "message": msg, **e.extra}),
                  file=sys.stderr)
        else:
            print(t("error", msg), file=sys.stderr)
        return e.code
    except (OSError, subprocess.CalledProcessError) as e:
        key, args = (("os_error", (str(e),)) if isinstance(e, OSError)
                     else ("cmd_failed", (" ".join(map(str, e.cmd)), e.returncode)))
        print(t("error", t(key, *args)), file=sys.stderr)
        return EXIT_ERR
    except KeyboardInterrupt:
        return EXIT_ERR

