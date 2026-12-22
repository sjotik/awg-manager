"""The web panel as seen from a service (awg-manager, wg-manager); the panel is the awg-manager-panel package.

`<service> web …` forwards to the panel. Enabling a missing panel (web local|public, or the setup question)
installs it from the release of the same version, verified like any update (release.py). One panel per server
manages all installed services; setup leaves an enabled panel alone.
"""

import json
import os
import subprocess

from . import __version__, i18n, limits, release, ui
from .i18n import t
from .proto import PANEL
from .util import EXIT_USAGE, Fail


def prog() -> str:
    return os.path.join(PANEL.root, "bin", PANEL.package)


def installed() -> bool:
    return os.access(prog(), os.X_OK)


def ensure(ctx):
    """Install the panel package of the same version if missing."""
    if installed():
        return
    ui.say("panel_installing", __version__)
    rel = release.fetch(ctx.root, __version__)
    work = os.path.join(ctx.root, "update")
    debs = release.download(ctx.root, rel, [PANEL.package], work)
    release.check_space(debs)
    ok, log = release.apply(work, debs, {limits.PANEL_DEFER_ENV: "1"})    # setup picks mode and port
    if not ok:
        raise Fail("panel_install_failed", log)


def run(args, capture=False):
    """Run a panel command; output passes through, or is captured as JSON."""
    argv = [prog(), "--lang", i18n.lang(), *(["--json"] if ui.json_mode() or capture else []),
            *(["-y"] if ui.yes_mode() else []), *args]
    stdin = None if ui.interactive() and not capture else subprocess.DEVNULL
    return subprocess.run(argv, capture_output=capture, text=True, stdin=stdin, check=False)


def state() -> dict:
    """Panel state ({} if the package is missing)."""
    if not installed():
        return {}
    try:
        return json.loads(run([], capture=True).stdout).get("web") or {}
    except ValueError:
        return {}


def command(ctx, a):
    """`<service> web …` = `awg-manager-panel …`."""
    action = a.action or "status"
    args = [action, *(a.args or [])]
    for opt in ("port", "cert", "key", "user", "trial"):
        if getattr(a, opt, None):
            args += [f"--{opt}", getattr(a, opt)]
    if getattr(a, "reset", False):
        args.append("--reset")
    for h in a.host or ():
        args += ["--host", h]
    if not installed():
        if action not in ("local", "public"):
            if action == "status" and not ui.json_mode():
                ui.say("panel_not_installed", ctx.prog)
                return 0
            raise Fail("panel_not_installed_err", ctx.prog, code=EXIT_USAGE)
        ensure(ctx)
    return run(args).returncode


def setup_ask(ctx, mode=None, port=None):
    """Panel question at the end of setup; nothing without a terminal and --web. An enabled panel is left alone
    (it already manages this service). → panel state for setup JSON, or None."""
    if mode is None and (not ui.interactive() or ui.yes_mode() or ui.json_mode()):
        return None
    cur = state()
    if cur.get("mode") in ("local", "public"):
        if mode is None and not ui.json_mode():
            ui.say("panel_already", cur.get("url", ""))
        return cur if mode is not None else None
    if mode is None:
        ui.say("q_web_intro")
        print("  1. " + t("web_opt_off", ctx.prog))
        print("  2. " + t("web_opt_local"))
        print("  3. " + t("web_opt_public"))
        while True:
            ans = ui.ask(t("q_web_mode"), "2")
            if ans in ("1", "2", "3"):
                break
            ui.retry("bad_choice")
        mode = {"1": "off", "2": "local", "3": "public"}[ans]
    if mode == "off":
        return {"mode": "off"}
    try:
        ensure(ctx)
    except Fail as e:                            # the VPN is set up; the panel can be installed later
        ui.say("panel_install_later", t(e.key, *e.args_), ctx.prog)
        return {"mode": "off", "error": e.key}
    args = [mode, *(["--port", str(port)] if port else [])]
    if ui.json_mode():
        r = run(args, capture=True)
        try:
            return json.loads(r.stdout).get("web") or {"mode": mode}
        except ValueError:
            return {"mode": "off", "error": "panel_failed"}
    run(args)
    return None

