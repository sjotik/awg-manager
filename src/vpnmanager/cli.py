"""Точка входа: разбор команд, меню, коды возврата."""

import argparse
import os
import subprocess
import sys

from . import (JSON_SCHEMA, __version__, balancer, cascade, clients, engine, firewall, i18n, importer, kmod, manage,
               obstate, outbound, route, setup as setup_mod, system, traffic, ui)
from .i18n import t
from .proto import PROTOS
from .store import Ctx
from .util import EXIT_ERR, EXIT_OK, EXIT_USAGE, Back, Fail, Lock, Quit, read_kv

def _common_args(sub_level):
    """Общие ключи можно писать и до команды, и после. У подкоманд умолчание SUPPRESS: иначе подпарсер
    затёр бы своим False значение, заданное до команды (`--json list`)."""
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
        ob.add_argument("arg2", nargs="?")       # geo: код страны; rename: новое имя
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

    wb = sub.add_parser("web", parents=[common], add_help=False)      # веб-панель
    wb.add_argument("action", nargs="?", choices=["status", "off", "local", "public", "login", "path", "renew",
                                                  "allow", "confirm", "rollback"])
    wb.add_argument("args", nargs="*")                # allow: add|remove|set|clear и адреса
    wb.add_argument("--trial")
    wb.add_argument("--reset", action="store_true")                        # пробная смена из панели: секунд до отката
    wb.add_argument("--port")
    wb.add_argument("--cert")
    wb.add_argument("--key")
    wb.add_argument("--host", action="append")
    wb.add_argument("--user")

    up = sub.add_parser("update", parents=[common], add_help=False)   # новая версия из релизов проекта
    up.add_argument("action", nargs="?", choices=["status", "check", "install", "apply"])
    up.add_argument("files", nargs="*")               # apply: проверенные пакеты (служба <пакет>-update)

    for name in ("restart", "start", "stop", "reload", "help", "status", "_postinst", "_prerm", "_cascade-boot",
                 "_snapshot"):
        sub.add_parser(name, parents=[common], add_help=False)
    return ap


def resolve_lang(ctx, a):
    saved = read_kv(ctx.config_path).get("lang")
    i18n.set_lang(a.lang or saved or i18n.detect_default())


def help_text(ctx):
    awg = ctx.proto.bundled_bins
    cas = ctx.proto.cascade
    return (t("help").replace("{prog}", ctx.prog).replace("{engine}", t("help_engine") if awg else "")
            .replace("{engine_cmd}", t("help_engine_cmd") if awg else "")
            .replace("{add_route}", t("help_add_route") if cas else "")
            .replace("{outbound}", t("help_outbound") + t("help_cascade") + t("help_balancer") + t("help_route") if cas else ""))


# ---------- служба ----------
def restart(ctx):
    ctx.require_configured()
    ui.say("restarting", ctx.unit)
    system.systemctl("restart", ctx.unit, check=False)
    if not system.unit_active(ctx.unit):
        raise Fail("restart_failed")
    ui.say("restarted", ctx.proto.title)


# ---------- жизненный цикл пакета ----------
def pkg_postinst(ctx):
    """Установка или обновление пакета. Если сервер уже настроен (данные остались после remove
    или это обновление) — включить службу и таймер, вернуть правила ufw. VPN при обновлении не трогаем."""
    system.systemctl("daemon-reload", check=False)
    if not ctx.configured():
        print(t("setup_hint", ctx.prog))
        return EXIT_OK
    s = ctx.server()
    if ctx.proto.bundled_bins and s.get("engine") == "kernel":
        _postinst_kmod(ctx)
    try:
        cascade.sync(ctx)                       # до запуска VPN; не встал — VPN не запустится (ExecStartPre)
    except Fail as e:
        print(ui.error_text(e.key, *e.args_), file=sys.stderr)
    if ctx.proto.cascade:
        system.systemctl("try-restart", obstate.unit(ctx), check=False)   # обновление: наблюдатель с новым кодом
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
    """Модуль ядра при установке пакета: собрать новую версию из обновлённого пакета или вернуть модуль
    после apt remove. apt здесь недоступен (dpkg держит блокировку) — только dkms и уже стоящие заголовки.
    Не получилось — служба работает на amneziawg-go, status подскажет, что делать."""
    try:
        if kmod.installed_versions():
            done, err = kmod.upgrade(ctx)
            if done:
                print(t("kmod_upgraded", kmod.bundled_version(ctx), ctx.prog))
            elif err:
                print(t("kmod_upgrade_failed", kmod.bundled_version(ctx), kmod.installed_versions()[0],
                        f"/root/{kmod.DKMS_NAME}-make.log"), file=sys.stderr)
        else:
            # после apt remove: dkms и заголовки обычно остались — собрать заново без apt
            problems, pkgs = kmod.check(ctx, refresh=False)
            if problems or pkgs:
                print(t("kmod_postinst_failed", ctx.prog), file=sys.stderr)
            else:
                kmod.install(ctx)
    except (Fail, OSError, subprocess.SubprocessError):
        print(t("kmod_postinst_failed", ctx.prog), file=sys.stderr)


def pkg_prerm(ctx):
    """Удаление пакета (не обновление): остановить службу и таймер, снять правила ufw. Данные остаются."""
    system.systemctl("disable", "--now", ctx.proto.collect_timer, check=False)
    system.systemctl("disable", "--now", ctx.unit, check=False)
    had_cascade = cascade.active(ctx)
    if had_cascade:                             # наблюдатель — до outbound'ов: не чинить то, что снимаем
        cascade.stop_units(ctx)
    outbound.stop_all(ctx)
    if had_cascade:                             # VPN уже остановлен; файлы включённости остаются в данных
        try:
            cascade.teardown(ctx)
        except (Fail, OSError):
            pass
    if ctx.proto.bundled_bins:
        try:
            kmod.remove(ctx, quiet=True)
        except OSError:
            pass
    if ctx.configured():
        try:
            s = ctx.server()
            if system.manages_firewall(s):
                firewall.drop(ctx, s.get("port"), s.get("wan_iface"))
        except Fail:
            pass
    return EXIT_OK


def uninstall(ctx, a):
    """Снять сервер и удалить пакет. Вся очистка — в prerm/postrm пакета, поэтому поведение
    то же, что у apt remove / apt purge. -y не удаляет данные: для этого нужен явный --purge."""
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
                       env=env, text=True, capture_output=True)
    if p.returncode != 0:
        lock = "lock" in (p.stderr or "").lower()
        last = ((p.stderr or "").strip().splitlines() or [""])[-1]
        raise Fail("uninstall_dpkg_busy" if lock else "uninstall_failed", last)
    ui.say("uninstalled_purge" if purge else "uninstalled", ctx.prog, ctx.root)
    return EXIT_OK


# ---------- меню ----------
def menu(ctx):
    p = ctx.proto
    while True:
        print()
        print(t("menu_title"))
        for line in t("menu_items"):
            print(line.format(p.title))
        choice = ui.read_line(t("q_choice") + ": ")
        if choice is None or choice.strip() == "0":    # конец ввода или 0 — выход
            return EXIT_OK
        choice = choice.strip()
        try:
            went_back = run_menu_action(ctx, choice)
        except Quit:
            return EXIT_OK
        except Fail as e:
            print(ui.error_text(e.key, *e.args_), file=sys.stderr)
            went_back = False
        resolve_lang(ctx, argparse.Namespace(lang=None))   # установка могла сменить язык
        if went_back:
            continue
        if not ui.pause():
            return EXIT_OK


def run_menu_action(ctx, choice) -> bool:
    """Возвращает True, если пользователь вернулся «назад» (тогда меню без паузы)."""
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


# ---------- запуск ----------
def dispatch(ctx, a):
    cmd = {"rm": "remove", "del": "remove", "ls": "list", "qr": "show"}.get(a.cmd, a.cmd)
    if a.help or cmd == "help":
        print(help_text(ctx))
        return EXIT_OK
    if a.version:
        print(f"{ctx.prog} {__version__}")
        return EXIT_OK
    if os.geteuid() != 0:
        raise Fail("need_root")
    if getattr(a, "keepalive", None) is not None and not 0 <= a.keepalive <= 65535:
        raise Fail("bad_args", "--keepalive 0..65535", code=EXIT_USAGE)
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
    if cmd == "_snapshot":                      # состояние одним JSON для веб-панели
        from . import snapshot
        snapshot.snapshot(ctx)
        return EXIT_OK
    if cmd == "update":                         # без Lock: apt и postinst нового пакета идут параллельно
        from . import update
        return update.command(ctx, a) or EXIT_OK
    if cmd == "web":                            # панель — отдельный пакет: команда уходит ей
        from . import panelsetup
        return panelsetup.command(ctx, a) or EXIT_OK
        return EXIT_OK
    if cmd == "_balancer":                      # служба наблюдателя
        balancer.serve(ctx)
        return EXIT_OK
    if cmd == "_cascade-boot":                  # служба каскада и ExecStartPre VPN: правила до запуска VPN
        cascade.boot(ctx)
        return EXIT_OK
    if cmd == "_outbound-up":                   # ExecStartPost службы outbound'а
        cascade.outbound_up(ctx, a.iface)
        return EXIT_OK
    if cmd == "add":
        with Lock(ctx.lock_path):
            try:
                clients.add(ctx, a.name, ip=a.ip, dns=a.dns, keepalive=a.keepalive,
                            route_value=getattr(a, "route", None), fallback=getattr(a, "fallback", None))
            except Back:
                pass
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
        try:
            menu_remove(ctx)
        except Quit:
            pass
        return EXIT_OK
    if cmd == "list":
        clients.list_(ctx)
        return EXIT_OK
    if cmd == "show":
        if a.name:
            clients.show(ctx, a.name, "conf" if a.conf else "qr" if a.only_qr else "both")
            return EXIT_OK
        try:
            menu_show(ctx)
        except Quit:
            pass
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
            raise Fail("bad_args", "config " + a.action + " KEY" + (" VALUE" if a.action == "set" else ""), code=EXIT_USAGE)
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
    if cmd == "_postinst":                      # из postinst пакета: данные найдены — поднять всё обратно
        return pkg_postinst(ctx)
    if cmd == "_prerm":                         # из prerm пакета при удалении: снять службы и правила
        return pkg_prerm(ctx)
    if cmd == "reload":                         # ExecReload службы
        ctx.require_configured()
        system.apply_conf(ctx)
        return EXIT_OK
    raise Fail("unknown_cmd", cmd, code=EXIT_USAGE)


def outbound_cmd(ctx, a):
    if a.conf and a.action != "add" or a.name and a.action == "list" or a.arg2 and a.action not in ("geo", "rename"):
        raise Fail("bad_args", "outbound [list] | add NAME --conf FILE | remove NAME | rename NAME NEW | geo NAME CC|auto",
                   code=EXIT_USAGE)
    if a.action == "geo":
        if not a.name or not a.arg2:
            raise Fail("bad_args", "outbound geo NAME CC|auto", code=EXIT_USAGE)
        with Lock(ctx.lock_path):
            outbound.set_country(ctx, a.name, a.arg2)
        return EXIT_OK
    if a.action == "rename":
        if not a.name or not a.arg2:
            raise Fail("bad_args", "outbound rename NAME NEW", code=EXIT_USAGE)
        def stage_rn(rows, clients):
            return cascade.stage(ctx, check=ui.check_mode(), rows=rows, clients=clients) if cascade.active(ctx) else "skipped"
        with Lock(ctx.lock_path):
            outbound.rename(ctx, a.name, a.arg2, stage=stage_rn)
            if not ui.check_mode():
                cascade.sync(ctx, rebuild=False)
        return EXIT_OK
    if a.action == "list":
        outbound.list_(ctx)
        return EXIT_OK
    if not a.name:
        raise Fail("bad_args", f"outbound {a.action} NAME" + (" --conf FILE" if a.action == "add" else ""), code=EXIT_USAGE)
    def stage(rows):                            # правила каскада с будущим реестром — до записи файлов
        return cascade.stage(ctx, check=ui.check_mode(), rows=rows) if cascade.active(ctx) else "skipped"

    if a.action == "add":
        if not a.conf:
            raise Fail("bad_args", "outbound add NAME --conf FILE", code=EXIT_USAGE)
        with Lock(ctx.lock_path):
            outbound.add(ctx, a.name, a.conf, on_saved=lambda: cascade.sync(ctx), stage=stage)   # сразу в выборе каскада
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
    """route — все клиенты; route ИМЯ — один; route ИМЯ [ИМЯ ...] MODE [--fallback X] — установить (последний
    аргумент — маршрут); route ИМЯ --fallback X — только резерв."""
    args = a.args
    if not args or (len(args) == 1 and not a.fallback):
        if a.fallback:
            raise Fail("bad_args", "route NAME [NAME ...] [cascade|direct|OUTBOUND] [--fallback blocked|cascade|direct]",
                       code=EXIT_USAGE)
        cascade.route_show(ctx, args[0] if args else None)
        return EXIT_OK
    names, value = (args, None) if len(args) == 1 else (args[:-1], args[-1])
    if value is not None and a.fallback:
        # route A B --fallback X: если последний аргумент — клиент, а не маршрут, меняется только резерв у всех
        clients = {c["name"] for c in ctx.clients()}
        is_route = value in route.RESERVED or value in {r["name"] for r in outbound.rows(ctx)}
        if value in clients and is_route:
            raise Fail("route_client_ambiguous", value, code=EXIT_USAGE)
        if value in clients:
            names, value = args, None
    with Lock(ctx.lock_path):
        cascade.route_set(ctx, names, value, a.fallback)
    return EXIT_OK


# команды с --check: проверка аргументов и будущих правил nft без изменений
CHECK_COMMANDS = "add, remove, rename, route, outbound add|remove, cascade on|off, balancer MODE, config set"


def _checkable(cmd, a) -> bool:
    if cmd in ("add", "rename"):
        return cmd != "add" or bool(a.name)
    return ((cmd == "remove" and bool(a.name)) or (cmd == "route" and (len(a.args) >= 2 or bool(a.fallback)))
            or (cmd == "outbound" and a.action in ("add", "remove", "rename", "geo")) or (cmd == "cascade" and a.state is not None)
            or (cmd == "balancer" and a.mode is not None) or (cmd == "config" and a.action == "set"))


def main(proto_name: str, argv=None) -> int:
    if proto_name == "panel":                   # отдельный пакет веб-панели — своя программа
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
    try:
        return dispatch(ctx, a)
    except Quit:
        return EXIT_OK
    except Fail as e:
        msg = t(e.key, *e.args_)
        if a.json:
            print(system.json_dumps({"schema": JSON_SCHEMA, "error": e.key, "message": msg, **e.extra}), file=sys.stderr)
        else:
            print(t("error", msg), file=sys.stderr)
        return e.code
    except (OSError, subprocess.CalledProcessError) as e:
        # непредвиденный сбой команды или файла: понятное сообщение (и JSON в stderr) вместо трассировки
        if isinstance(e, subprocess.CalledProcessError):
            detail = ((e.stderr or "").strip().splitlines() or [f"exit {e.returncode}"])[-1]
            key, args = "cmd_failed", (" ".join(map(str, e.cmd)), detail)
        else:
            key, args = "os_error", (str(e),)
        if a.json:
            print(system.json_dumps({"schema": JSON_SCHEMA, "error": key, "message": t(key, *args)}), file=sys.stderr)
        else:
            print(t("error", t(key, *args)), file=sys.stderr)
        return EXIT_ERR
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return EXIT_ERR
