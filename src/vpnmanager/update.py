"""update command: new versions from project releases, only on request (panel button or terminal);
no background checks, no auto-update.

  update            result of the last check and install (offline)
  update check      ask GitHub for the latest release
  update install    download, verify signature and sums, install

Everything installed from the project (awg-manager, wg-manager, awg-manager-panel) is updated together to one
version. Download and checks live in release.py; state and downloads in the package's update/ (root, 0700).
The VPN is not restarted by an update.
"""

import contextlib
import json
import os

from . import __version__, release, system, ui
from .i18n import t
from .util import EXIT_USAGE, Fail, Lock, atomic_write

UPDATE_LOCK = "update.lock"            # in the package root: one install/update/removal at a time


def update_dir(ctx) -> str:
    return os.path.join(ctx.root, "update")


def state_path(ctx) -> str:
    return os.path.join(update_dir(ctx), "state.json")


def unit(ctx) -> str:
    return f"{ctx.proto.package}-update"


def packages(ctx) -> list:
    """What to update: every installed project package, to one version, whoever starts it."""
    return [p for p in release.PACKAGES if release.installed_version(p)] or [ctx.proto.package]


def read_state(ctx) -> dict:
    try:
        with open(state_path(ctx)) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(ctx, d):
    os.makedirs(update_dir(ctx), mode=0o700, exist_ok=True)
    os.chmod(update_dir(ctx), 0o700)
    atomic_write(state_path(ctx), json.dumps(d, ensure_ascii=False, indent=1) + "\n", 0o600)


def view(ctx, st=None) -> dict:
    st = read_state(ctx) if st is None else st
    cur = release.parse_version(__version__)
    latest = st.get("latest")
    lv = release.parse_version(latest)
    installed = {p: release.installed_version(p) for p in packages(ctx)}
    behind = [p for p, v in installed.items() if lv and v and release.parse_version(v) < lv]
    newer = bool(lv and cur and (lv > cur or behind))
    return {"current": __version__, "latest": latest, "newer": newer, "url": st.get("url"),
            "checked": st.get("checked"), "signed": st.get("signed"), "packages": installed,
            "install": st.get("install"), "installing": system.unit_active(unit(ctx))}


def _remember(ctx, rel):
    st = read_state(ctx)
    st.update(latest=rel["version"], url=rel["url"], signed=rel["signed"], checked=release.now())
    write_state(ctx, st)
    return st


def check(ctx):
    show(ctx, _remember(ctx, release.fetch(ctx.root)))


def show(ctx, st=None):
    v = view(ctx, st)
    if ui.json_mode():
        ui.emit_json({"update": v})
        return
    if v["installing"]:
        ui.say("update_installing", unit(ctx))
    elif not v["checked"]:
        ui.say("update_never", ctx.prog)
    elif v["newer"]:
        ui.say("update_available", v["latest"], v["current"], v["url"], ctx.prog)
    else:
        ui.say("update_latest", v["current"])
    inst = v.get("install") or {}
    if inst.get("result") == "failed" and not v["installing"]:
        ui.say("update_last_failed", inst.get("version", "?"), inst.get("log", ""))


def _busy(ctx):
    if system.unit_active(unit(ctx)):
        raise Fail("update_busy", unit(ctx), code=EXIT_USAGE)


@contextlib.contextmanager
def _exclusive(ctx):
    """One install/update/removal at a time, from the check through download to the unit start."""
    lock = Lock(os.path.join(ctx.root, UPDATE_LOCK), wait=0)
    try:
        lock.__enter__()
    except Fail:
        raise Fail("update_busy", unit(ctx), code=EXIT_USAGE) from None
    try:
        _busy(ctx)
        yield
    finally:
        lock.__exit__()


def _launch(ctx, st, record, start):
    """Record a running job in the state, start its unit, mark it failed if the unit did not start."""
    st["install"] = {**record, "result": "running", "started": release.now()}
    write_state(ctx, st)
    try:
        start()
    except Fail:
        st["install"]["result"] = "failed"
        write_state(ctx, st)
        raise


def _finish(ctx, ok, log):
    """Install/remove unit: record the result. → the job record."""
    st = read_state(ctx)
    inst = st.get("install") or {}
    inst.update(result="ok" if ok else "failed", finished=release.now(), log=log)
    st["install"] = inst
    write_state(ctx, st)
    return inst


def run_install(ctx, pkgs, version=None, kind="update"):
    """Download and verify release packages (latest or version), check space, start the install."""
    with _exclusive(ctx):
        return _run_install(ctx, pkgs, version, kind)


def _run_install(ctx, pkgs, version, kind):
    rel = release.fetch(ctx.root, version)
    st = _remember(ctx, rel) if version is None else read_state(ctx)
    debs = release.download(ctx.root, rel, pkgs, update_dir(ctx))
    release.check_space(debs)
    _launch(ctx, st, {"kind": kind, "version": rel["version"], "packages": pkgs,
                      "log": os.path.join(update_dir(ctx), "install.log")},
            lambda: release.start_install(ctx.root, ctx.proto.package, unit(ctx), debs))
    return rel


def install(ctx):
    rel = release.fetch(ctx.root)
    lv = release.parse_version(rel["version"])
    behind = [p for p in packages(ctx) if release.parse_version(release.installed_version(p) or "0.0.0") < lv]
    if not behind:
        raise Fail("update_not_newer", __version__, rel["version"], code=EXIT_USAGE)
    run_install(ctx, behind)
    if ui.json_mode():
        ui.emit_json({"ok": True, "started": True, "version": rel["version"], "packages": behind, "unit": unit(ctx)})
    else:
        ui.say("update_started", rel["version"], unit(ctx))


def apply(ctx, debs):
    """<package>-update unit: install the verified packages and record the result."""
    ok, log = release.apply(update_dir(ctx), debs)
    inst = _finish(ctx, ok, log)
    print(t("update_done" if ok else "update_last_failed", inst.get("version", "?"), log))
    return 0 if ok else 1


def run_remove(ctx, package):
    """Purge a service package (settings, clients and keys included) in a separate unit."""
    with _exclusive(ctx):
        _launch(ctx, read_state(ctx), {"kind": "remove", "packages": [package],
                                       "log": os.path.join(update_dir(ctx), "remove.log")},
                lambda: release.start_purge(ctx.root, ctx.proto.package, unit(ctx), package))


def purge(ctx, package):
    """<package>-update unit: apt-get purge of a project service package and record the result."""
    from .proto import PROTOS
    if package not in {p.package for p in PROTOS.values()} or package == ctx.proto.package:
        raise Fail("bad_args", "update purge PACKAGE", code=EXIT_USAGE)
    ok, log = release.purge(update_dir(ctx), package)
    _finish(ctx, ok, log)
    print(t("svc_removed" if ok else "svc_remove_failed", package, log))
    return 0 if ok else 1


def command(ctx, a):
    action = a.action or "status"
    if action == "status":
        show(ctx)
    elif action == "check":
        check(ctx)
    elif action == "install":
        install(ctx)
    elif action == "apply":
        return apply(ctx, a.files)
    elif action == "purge" and len(a.files) == 1:
        return purge(ctx, a.files[0])
    return 0
