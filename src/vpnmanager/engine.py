"""AmneziaWG engine: kernel module (kernel), packaged amneziawg-go (userspace) or a fresh local build (build).

awg-quick uses the kernel module when it loads and falls back to amneziawg-go, so kernel means "our module is
built with DKMS", while with userspace/build our module is not installed.
"""

import os

from . import kmod, outbound, system, ui
from .i18n import t
from .util import EXIT_USAGE, Fail

ENGINES = ("kernel", "userspace", "build")


def kernel_problems(ctx) -> tuple:
    """(reason texts, packages to install, foreign module)."""
    foreign = kmod.foreign_module()
    if foreign:
        return [], [], foreign
    problems, pkgs = kmod.check(ctx)
    return [t(k, *args) for k, args in problems], pkgs, ""


def prepare_kernel(ctx, problems=None, pkgs=None, foreign=None) -> None:
    """Build and load the module; Fail with the reason if impossible. The service is left alone."""
    if problems is None:
        problems, pkgs, foreign = kernel_problems(ctx)
    if foreign:
        ui.say("kmod_foreign", foreign)
        return
    if problems:
        raise Fail("kmod_unsupported", "\n".join("  - " + x for x in problems))
    if pkgs:
        ui.say("kmod_pkgs_note", " ".join(pkgs))
    kmod.install(ctx, pkgs)


def left_packages_hint() -> None:
    """dkms, headers and the compiler stay: something else may use them."""
    if kmod.installed("dkms"):
        ui.say("kmod_left_pkgs")


def running(ctx) -> str:
    """What actually runs: kernel | build | userspace | '' (no interface)."""
    kind = kmod.iface_kind(ctx.iface)
    if kind == "kernel":
        return "kernel"
    if not kind:
        return ""
    return "build" if os.access(os.path.join(ctx.proto.engine_dir, "amneziawg-go"), os.X_OK) else "userspace"


def engine_cmd(ctx, target):
    """awg-manager engine [kernel|userspace|build]: show the state, or switch."""
    from . import manage, setup
    ctx.require_configured()
    if not target:
        return manage.status(ctx, engine_only=True)
    if target not in ENGINES:
        raise Fail("bad_args", "kernel | userspace | build", code=EXIT_USAGE)
    if not ui.ask_yes_no(t("q_engine_switch", t("engine_" + target)), True):
        ui.say("cancelled")
        return 0
    if target == "kernel":
        prepare_kernel(ctx)
    elif target == "build":
        if not setup.build_amneziawg_go(ctx):
            raise Fail("engine_build_failed")
    else:
        setup.drop_engine(ctx)
    outbound.stop_all(ctx)                      # outbound tunnels hold the kernel module too
    system.systemctl("stop", ctx.unit, check=False)
    removed = target != "kernel" and kmod.remove(ctx, quiet=True)
    s = ctx.server()
    s["engine"] = target
    ctx.save_server(s)
    system.systemctl("start", ctx.unit, check=False)
    outbound.start_all(ctx)
    now = running(ctx)
    if ui.json_mode():
        ui.emit_json({"ok": now == target, "engine": target, "running": now or None})
    else:
        ui.say("engine_switched", t("engine_" + (now or target)))
        if target == "kernel" and now != "kernel":
            ui.warn("engine_kernel_not_running")
        if target != "kernel" and now == "kernel":
            ui.warn("engine_foreign_kernel", kmod.foreign_module() or kmod.MODULE)
        if removed:
            ui.say("kmod_removed")
            left_packages_hint()
    return 0
