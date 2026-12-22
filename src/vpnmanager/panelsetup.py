"""Веб-панель со стороны сервиса (awg-manager, wg-manager): панель — отдельный пакет awg-manager-panel.

`<сервис> web …` передаёт команду панели. Если панели нет, а её включают (web local|public, вопрос в setup),
пакет панели ставится из релиза той же версии: подпись и сумма проверяются, место на диске — тоже (release.py).
Панель одна на сервер и управляет всеми установленными сервисами; включённую панель setup не трогает.
"""

import json
import os
import subprocess

from . import __version__, i18n, limits, release, ui
from .i18n import t
from .proto import PANEL
from .util import Fail


def prog() -> str:
    return os.path.join(PANEL.root, "bin", PANEL.package)


def installed() -> bool:
    return os.access(prog(), os.X_OK)


def ensure(ctx):
    """Поставить пакет панели той же версии, если его нет."""
    if installed():
        return
    ui.say("panel_installing", __version__)
    rel = release.fetch(ctx.root, __version__)
    work = os.path.join(ctx.root, "update")
    debs = release.download(ctx.root, rel, [PANEL.package], work)
    release.check_space(debs)
    ok, log = release.apply(work, debs, {limits.PANEL_DEFER_ENV: "1"})    # режим и порт выберет setup
    if not ok:
        raise Fail("panel_install_failed", log)


def run(args, capture=False):
    """Команда панели; вывод — как есть (или перехваченный JSON при capture)."""
    argv = [prog(), "--lang", i18n.lang(), *(["--json"] if ui.json_mode() or capture else []), *(["-y"] if ui.yes_mode() else []), *args]
    r = subprocess.run(argv, capture_output=capture, text=True, stdin=None if ui.interactive() and not capture else subprocess.DEVNULL)
    return r


def state() -> dict:
    """Состояние панели ({} — пакета нет)."""
    if not installed():
        return {}
    r = run([], capture=True)
    try:
        return json.loads(r.stdout).get("web") or {}
    except ValueError:
        return {}


def command(ctx, a):
    """`<сервис> web …` — то же, что `awg-manager-panel …`."""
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
            raise Fail("panel_not_installed_err", ctx.prog, code=2)
        ensure(ctx)
    return run(args).returncode


def setup_ask(ctx, mode=None, port=None):
    """Вопрос о панели в конце setup. Без терминала и без --web — ничего. Включённую панель не трогаем:
    она уже управляет этим сервисом. Возвращает состояние панели для JSON setup или None."""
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
    except Fail as e:                            # VPN уже настроен — панель можно поставить позже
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

