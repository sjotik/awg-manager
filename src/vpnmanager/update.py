"""Команда update: новая версия из релизов проекта — только по команде (кнопка в панели или терминал),
без фоновых проверок и без автообновления.

  update            итог последней проверки и установки (без сети)
  update check      спросить GitHub о последнем релизе
  update install    скачать, проверить подпись и суммы, поставить

Обновляется всё установленное из проекта разом (awg-manager, wg-manager, awg-manager-panel) — одной версией:
панель ставит второй сервис той же версии, что сама. Скачивание и проверки — release.py.
Состояние и загрузки — в update/ пакета (root 0700). VPN при обновлении не перезапускается.
"""

import json
import os

from . import __version__, release, system, ui
from .i18n import t
from .util import Fail, atomic_write


def update_dir(ctx) -> str:
    return os.path.join(ctx.root, "update")


def state_path(ctx) -> str:
    return os.path.join(update_dir(ctx), "state.json")


def unit(ctx) -> str:
    return f"{ctx.proto.package}-update"


def packages(ctx) -> list:
    """Что обновлять: всё установленное из проекта (сервисы и панель) — одной версией, кто бы ни запустил."""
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
    st = st if st is not None else read_state(ctx)
    cur = release.parse_version(__version__)
    latest = st.get("latest")
    lv = release.parse_version(latest)
    installed = {p: release.installed_version(p) for p in packages(ctx)}
    behind = [p for p, v in installed.items() if lv and v and release.parse_version(v) < lv]
    newer = bool(lv and cur and (lv > cur or behind))
    return {"current": __version__, "latest": latest, "newer": newer, "url": st.get("url"), "checked": st.get("checked"),
            "signed": st.get("signed"), "packages": installed, "install": st.get("install"),
            "installing": system.unit_active(unit(ctx))}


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


def run_install(ctx, pkgs, version=None, kind="update"):
    """Скачать и проверить пакеты релиза (последнего или version), проверить место, запустить установку."""
    if system.unit_active(unit(ctx)):
        raise Fail("update_busy", unit(ctx), code=2)
    rel = release.fetch(ctx.root, version)
    st = _remember(ctx, rel) if version is None else read_state(ctx)
    debs = release.download(ctx.root, rel, pkgs, update_dir(ctx))
    release.check_space(debs)
    st["install"] = {"kind": kind, "version": rel["version"], "packages": pkgs, "result": "running",
                     "started": release.now(), "log": os.path.join(update_dir(ctx), "install.log")}
    write_state(ctx, st)
    try:
        release.start_install(ctx.root, ctx.proto.package, unit(ctx), debs)
    except Fail:
        st["install"]["result"] = "failed"
        write_state(ctx, st)
        raise
    return rel


def install(ctx):
    rel = release.fetch(ctx.root)
    lv = release.parse_version(rel["version"])
    behind = [p for p in packages(ctx) if release.parse_version(release.installed_version(p) or "0.0.0") < lv]
    if not behind:
        raise Fail("update_not_newer", __version__, rel["version"], code=2)
    run_install(ctx, behind)
    if ui.json_mode():
        ui.emit_json({"ok": True, "started": True, "version": rel["version"], "packages": behind, "unit": unit(ctx)})
    else:
        ui.say("update_started", rel["version"], unit(ctx))


def apply(ctx, debs):
    """Служба <пакет>-update: поставить проверенные пакеты и записать итог."""
    ok, log = release.apply(update_dir(ctx), debs)
    st = read_state(ctx)
    inst = st.get("install") or {}
    inst.update(result="ok" if ok else "failed", finished=release.now(), log=log)
    st["install"] = inst
    write_state(ctx, st)
    print(t("update_done" if ok else "update_last_failed", inst.get("version", "?"), log))
    return 0 if ok else 1


def run_remove(ctx, package):
    """Удалить пакет сервиса (purge: с настройками, клиентами и ключами) отдельной службой."""
    if system.unit_active(unit(ctx)):
        raise Fail("update_busy", unit(ctx), code=2)
    st = read_state(ctx)
    st["install"] = {"kind": "remove", "packages": [package], "result": "running", "started": release.now(),
                     "log": os.path.join(update_dir(ctx), "remove.log")}
    write_state(ctx, st)
    try:
        release.start_purge(ctx.root, ctx.proto.package, unit(ctx), package)
    except Fail:
        st["install"]["result"] = "failed"
        write_state(ctx, st)
        raise


def purge(ctx, package):
    """Служба <пакет>-update: apt-get purge сервиса и записать итог. Только пакеты сервисов проекта."""
    from .proto import PROTOS
    if package not in {p.package for p in PROTOS.values()} or package == ctx.proto.package:
        raise Fail("bad_args", "update purge PACKAGE", code=2)
    ok, log = release.purge(update_dir(ctx), package)
    st = read_state(ctx)
    inst = st.get("install") or {}
    inst.update(result="ok" if ok else "failed", finished=release.now(), log=log)
    st["install"] = inst
    write_state(ctx, st)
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
