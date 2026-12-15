"""Движок AmneziaWG: модуль ядра (kernel), amneziawg-go из пакета (userspace) или своя свежая сборка (build).

awg-quick сам выбирает модуль ядра, если он загружается, иначе запускает amneziawg-go. Поэтому
kernel = «наш модуль собран через DKMS», а при userspace/build нашего модуля в системе нет.
"""

import os

from . import kmod, outbound, system, ui
from .i18n import t
from .util import Fail

ENGINES = ("kernel", "userspace", "build")


def kernel_problems(ctx) -> tuple:
    """(тексты причин, пакеты для установки, чужой модуль)."""
    foreign = kmod.foreign_module()
    if foreign:
        return [], [], foreign
    problems, pkgs = kmod.check(ctx)
    return [t(k, *args) for k, args in problems], pkgs, ""


def prepare_kernel(ctx, problems=None, pkgs=None, foreign=None) -> None:
    """Собрать и загрузить модуль. Fail с причиной, если нельзя; служба не трогается."""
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
    """dkms, заголовки и компилятор не удаляем: ими может пользоваться что-то ещё."""
    if kmod.installed("dkms"):
        ui.say("kmod_left_pkgs")


def running(ctx) -> str:
    """Что работает на самом деле: kernel | build | userspace | '' (интерфейса нет)."""
    kind = kmod.iface_kind(ctx.iface)
    if kind == "kernel":
        return "kernel"
    if not kind:
        return ""
    return "build" if os.access(os.path.join(ctx.proto.engine_dir, "amneziawg-go"), os.X_OK) else "userspace"


def engine_cmd(ctx, target):
    """awg-manager engine [kernel|userspace|build]: без аргумента — состояние, иначе переключение."""
    from . import manage, setup
    ctx.require_configured()
    s = ctx.server()
    if not target:
        return manage.status(ctx, engine_only=True)
    if target not in ENGINES:
        raise Fail("bad_args", "kernel | userspace | build", code=2)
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
    outbound.stop_all(ctx)                      # туннели outbound'ов тоже держат модуль ядра
    system.systemctl("stop", ctx.unit, check=False)
    removed = False
    if target != "kernel":
        removed = kmod.remove(ctx, quiet=True)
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
