"""Команда web: включение и настройка веб-панели (только из терминала, от root).

  web                        состояние: режим, адрес для входа, логин, сертификат
  web off                    выключить панель
  web local [--port N]       только 127.0.0.1: вход через SSH-туннель
  web public [--port N] [--cert F --key F] [--host ИМЯ]   доступ из интернета, только HTTPS
  web login [--user ИМЯ]     сменить логин и пароль (все входы в панель завершаются)
  web path                   новый секретный путь
  web allow [add|remove|set АДРЕС…|clear]   с каких IP и подсетей открывается панель (пусто — с любых)
  web local|public … --trial С   пробная смена из панели: не подтвердили (web confirm) за С секунд — откат

Список IP (allow в web.conf) панель перечитывает сама, без перезапуска; соединение с другого адреса
сбрасывается до TLS. 127.0.0.1 и ::1 разрешены всегда — вход через SSH-туннель не отрезать.

Раскладка: panel/ (root:<пакет>-web 0750) — web.conf (0640, панель только читает), tls/ (root 0700:
самоподписанный сертификат), state/ (<пакет>-web 0700: auth.json, device.key — пишет и панель).
Сертификат и ключ root копирует в panel/cert (root:<пакет>-web 0640): исходные файлы (certbot, свои) панель
читать не может. certbot при продлении вызывает web renew — копия обновляется, панель перезапускается.
(LoadCredential systemd не подходит: в контейнерах — LXC, OpenVZ, Docker — он не работает.)
Сертификат: свой (--cert/--key), уже выпущенный certbot (/etc/letsencrypt/live) или самоподписанный через
openssl. Ничего не ставится, если нужная программа уже есть.
"""

import getpass
import glob
import hashlib
import ipaddress
import os
import pwd
import re
import secrets
import shutil
import ssl
import time

from . import firewall, system, ui, web
from .i18n import t
from .util import Fail, read_kv, write_kv
from . import limits

LE_LIVE = "/etc/letsencrypt/live"


def lock_path(ctx) -> str:
    """Замок команд панели: одна смена настроек за раз (каталог /run есть всегда)."""
    return f"/run/{ctx.proto.package}.lock"


def user_name(ctx) -> str:
    return f"{ctx.proto.package}-web"


def unit(ctx) -> str:
    return f"{ctx.proto.package}-web.service"


def socket_unit(ctx) -> str:
    return f"{ctx.proto.package}-helper.socket"


def dropin_dir(ctx) -> str:
    return f"/etc/systemd/system/{unit(ctx)}.d"


def served_dir(ctx) -> str:
    return os.path.join(web.panel_dir(ctx), "cert")


def tls_dir(ctx) -> str:
    return os.path.join(web.panel_dir(ctx), "tls")


def hook_path(ctx) -> str:
    return f"/etc/letsencrypt/renewal-hooks/deploy/{ctx.proto.package}-web"


def new_secret() -> str:
    """Секретный путь: 22 буквы и цифры (≈131 бит), без «-» и «_» — удобно копировать."""
    abc = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
    return "".join(secrets.choice(abc) for _ in range(limits.SECRET_PATH_LEN))


def conf(ctx) -> dict:
    return web.load_conf(ctx)


def prev_path(ctx) -> str:
    """Настройки до пробной смены из панели (откат по таймеру)."""
    return os.path.join(web.panel_dir(ctx), "web.conf.prev")


def rollback_unit(ctx) -> str:
    return f"{ctx.proto.package}-web-rollback"


def enabled(ctx) -> bool:
    return conf(ctx).get("mode") in ("local", "public")


# ---------- пользователь и каталоги ----------
def ensure_user(ctx):
    name = user_name(ctx)
    try:
        pwd.getpwnam(name)
    except KeyError:
        system.run(["useradd", "--system", "--user-group", "--no-create-home", "--home-dir", "/nonexistent",
                    "--shell", "/usr/sbin/nologin", name])
    pw = pwd.getpwnam(name)
    return pw.pw_uid, pw.pw_gid


def ensure_dirs(ctx):
    uid, gid = ensure_user(ctx)
    d, st, tl = web.panel_dir(ctx), web.state_dir(ctx), tls_dir(ctx)
    for path, owner, mode in ((d, (0, gid), 0o750), (st, (uid, gid), 0o700), (tl, (0, 0), 0o700)):
        os.makedirs(path, exist_ok=True)
        os.chown(path, *owner)
        os.chmod(path, mode)
    for f in os.listdir(st):
        os.chown(os.path.join(st, f), uid, gid)
    return uid, gid


def save_conf(ctx, c: dict):
    _, gid = ensure_dirs(ctx)
    path = web.conf_path(ctx)
    write_kv(path, c, "# веб-панель: меняется командой web, не вручную\n")
    os.chown(path, 0, gid)
    os.chmod(path, 0o640)


# ---------- логин и пароль ----------
def set_login(ctx, user=None, password=None, quiet=False) -> tuple:
    """Записать логин и пароль. Пароль не задан — придумывается. Возвращает (логин, пароль|None если задан)."""
    uid, gid = ensure_dirs(ctx)
    old = web.read_auth(ctx) or {}
    user = user or old.get("user") or "admin-" + secrets.token_hex(3)
    if not web.USER.fullmatch(user):
        raise Fail("web_bad_user", user, code=2)
    generated = password is None
    if generated:
        password = secrets.token_urlsafe(limits.GENERATED_PASSWORD_BYTES)
    elif not limits.PASSWORD_MIN <= len(password) <= limits.PASSWORD_MAX:
        raise Fail("web_weak_password", limits.PASSWORD_MIN, limits.PASSWORD_MAX, code=2)
    web.write_auth(ctx, web.make_auth(user, password))
    os.chown(web.auth_path(ctx), uid, gid)
    return user, password if generated else None


def reset_login(ctx):
    """Забыть логин и пароль: панель снова попросит задать их при первом входе. Все входы завершаются."""
    try:
        os.unlink(web.auth_path(ctx))
    except FileNotFoundError:
        pass
    if ui.json_mode():
        ui.emit_json({"ok": True, "setup_needed": True})
        return
    ui.say("web_login_reset")


def login_cmd(ctx, user=None):
    old = (web.read_auth(ctx) or {}).get("user")
    password = None
    if ui.interactive() and not ui.yes_mode() and not ui.json_mode():
        user = user or ui.ask(t("q_web_user"), old or "admin-" + secrets.token_hex(3))
        while True:
            p1 = getpass.getpass(t("q_web_password", limits.PASSWORD_MIN))
            if not p1:
                break                           # пустой — придумать
            if len(p1) < limits.PASSWORD_MIN:
                ui.say("web_weak_password", limits.PASSWORD_MIN, limits.PASSWORD_MAX)
                continue
            if getpass.getpass(t("q_web_password2")) != p1:
                ui.say("web_password_mismatch")
                continue
            password = p1
            break
    user, shown = set_login(ctx, user, password)
    if ui.json_mode():
        ui.emit_json({"ok": True, "user": user, **({"password": shown} if shown else {})})
        return
    ui.say("web_login_set", user)
    if shown:
        ui.say("web_password_generated", shown)
    if enabled(ctx):
        ui.say("web_sessions_dropped")


# ---------- порт ----------
def tcp_port_busy(port) -> bool:
    return bool(system.run(["ss", "-Hltn", f"sport = :{port}"], check=False).strip())


def pick_port(ctx, wanted=None, current=None) -> int:
    def ok(p):
        return (p.isdigit() and limits.PORT_MIN <= int(p) <= limits.PORT_MAX
                and (str(p) == str(current) or not tcp_port_busy(int(p))))
    if wanted is not None:
        if not ok(str(wanted)):
            raise Fail("web_bad_port", wanted, limits.PORT_MIN, limits.PORT_MAX, code=2)
        return int(wanted)
    std = str(limits.PANEL_PORT_DEFAULT)
    default = str(current) if current else (std if ok(std) else None)
    while default is None:                      # порт по умолчанию занят — свободный случайный
        cand = limits.random_port()
        if ok(cand):
            default = cand
    if not ui.interactive() or ui.yes_mode() or ui.json_mode():
        return int(default)
    while True:
        ans = ui.ask(t("q_web_port"), default)
        if ok(ans):
            return int(ans)
        ui.retry("web_bad_port", ans, limits.PORT_MIN, limits.PORT_MAX)


# ---------- сертификат ----------
def certbot_certs() -> list:
    """Имена сертификатов, уже выпущенных certbot: [(имя, fullchain, privkey)]."""
    out = []
    for d in sorted(glob.glob(os.path.join(LE_LIVE, "*"))):
        fc, pk = os.path.join(d, "fullchain.pem"), os.path.join(d, "privkey.pem")
        if os.path.isfile(fc) and os.path.isfile(pk):
            out.append((os.path.basename(d), fc, pk))
    return out


def _check_pair(cert, key):
    try:
        sc = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        sc.load_cert_chain(cert, key)
    except (OSError, ssl.SSLError) as e:
        raise Fail("web_bad_cert", cert, str(e), code=2) from None


def self_signed(ctx, host) -> tuple:
    """Самоподписанный сертификат на 10 лет. openssl ставится, только если его нет."""
    if not shutil.which("openssl"):
        ui.say("installing_pkg", "openssl")
        system.apt_install("openssl")
    d = tls_dir(ctx)
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    san = f"IP:{host}" if re.fullmatch(r"[0-9.]+|[0-9a-fA-F:]+", host) else f"DNS:{host}"
    system.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                "-days", "3650", "-subj", f"/CN={host}", "-addext", f"subjectAltName={san}",
                "-keyout", key, "-out", cert])
    os.chmod(key, 0o600)
    os.chmod(cert, 0o644)
    return cert, key


def fingerprint(cert) -> str:
    try:
        with open(cert) as f:
            der = ssl.PEM_cert_to_DER_cert(f.read().split("-----END CERTIFICATE-----")[0]
                                           + "-----END CERTIFICATE-----\n")
    except (OSError, ValueError):
        return ""
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def choose_cert(ctx, host, cert=None, key=None) -> dict:
    """Источник сертификата: свой, certbot или самоподписанный. Возвращает поля для web.conf."""
    if cert or key:
        if not (cert and key):
            raise Fail("web_cert_pair", code=2)
        cert, key = os.path.realpath(cert), os.path.realpath(key)
        _check_pair(cert, key)
        return {"cert_src": "files", "cert": cert, "key": key}
    le = certbot_certs()
    if le and ui.interactive() and not ui.yes_mode() and not ui.json_mode():
        ui.say("web_cert_found")
        for i, (name, _, _) in enumerate(le, 1):
            print(f"  {i}. certbot: {name}")
        print(f"  {len(le) + 1}. " + t("web_cert_self"))
        while True:
            ans = ui.ask(t("q_web_cert"), "1")
            if ans.isdigit() and 1 <= int(ans) <= len(le) + 1:
                break
            ui.retry("bad_choice")
        if int(ans) <= len(le):
            name, fc, pk = le[int(ans) - 1]
            _check_pair(fc, pk)
            return {"cert_src": "certbot", "cert": fc, "key": pk, "cert_name": name}
    elif le and ui.yes_mode():
        name, fc, pk = next(((n, f, k) for n, f, k in le if n == host), le[0])
        _check_pair(fc, pk)
        return {"cert_src": "certbot", "cert": fc, "key": pk, "cert_name": name}
    old = conf(ctx)
    if old.get("cert_src") == "self" and os.path.isfile(old.get("cert", "")):
        return {"cert_src": "self", "cert": old["cert"], "key": old["key"]}
    c, k = self_signed(ctx, host)
    return {"cert_src": "self", "cert": c, "key": k}


def install_cert(ctx, c: dict):
    """Копия сертификата и ключа для панели (root:<пакет>-web 0640); без TLS — копия удаляется."""
    d = served_dir(ctx)
    shutil.rmtree(dropin_dir(ctx), ignore_errors=True)          # прежний способ (LoadCredential)
    if c.get("tls") != "on":
        shutil.rmtree(d, ignore_errors=True)
    else:
        _, gid = ensure_dirs(ctx)
        os.makedirs(d, exist_ok=True)
        os.chown(d, 0, gid)
        os.chmod(d, 0o750)
        for src, name in ((c["cert"], "cert.pem"), (c["key"], "key.pem")):
            with open(src, "rb") as f:
                data = f.read()
            dst = os.path.join(d, name)
            tmp = dst + ".tmp"
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640), "wb") as f:
                f.write(data)
            os.chown(tmp, 0, gid)
            os.chmod(tmp, 0o640)
            os.replace(tmp, dst)
    hook = hook_path(ctx)
    if c.get("tls") == "on" and c.get("cert_src") == "certbot" and os.path.isdir(os.path.dirname(os.path.dirname(hook))):
        os.makedirs(os.path.dirname(hook), exist_ok=True)
        with open(hook, "w") as fh:     # certbot обновил сертификат — панель перечитает его
            fh.write(f"#!/bin/sh\n/opt/{ctx.proto.package}/bin/{ctx.proto.package} web renew\n")
        os.chmod(hook, 0o755)
    elif os.path.exists(hook):
        os.unlink(hook)


# ---------- фаервол ----------
def open_port(ctx, port):
    m = firewall.manager()
    if m == "ufw":
        system.run(["ufw", "allow", f"{port}/tcp", "comment", f"{ctx.proto.package}-web"], check=False)
    elif m == "firewalld":
        firewall._firewalld(["--add-port", f"{port}/tcp"])


def close_port(ctx, port):
    if not port:
        return
    if system.ufw_present():
        system.run(["ufw", "--force", "delete", "allow", f"{port}/tcp"], check=False)
    if firewall.firewalld_active():
        firewall._firewalld(["--remove-port", f"{port}/tcp"])


# ---------- включение ----------
def url(ctx, c=None) -> str:
    c = c or conf(ctx)
    if c.get("mode") not in ("local", "public"):
        return ""
    host = "127.0.0.1" if c["mode"] == "local" else (c.get("hosts", "").split(",")[0] or "SERVER")
    if ":" in host:
        host = f"[{host}]"
    return f"{'https' if c.get('tls') == 'on' else 'http'}://{host}:{c['port']}/{c.get('path', '')}/"


def apply(ctx, c: dict, defer=False):
    """Записать настройки и привести службы к ним. Логин и пароль здесь не создаются: их задают при первом входе.
    defer — перезапустить панель через 2 с отдельным юнитом: команду вызвала сама панель, её ответ должен уйти."""
    old, created = conf(ctx), None              # created — для совместимости вызовов: всегда None
    if old.get("mode") == "public" and (c.get("mode") != "public" or old.get("port") != c.get("port")):
        close_port(ctx, old.get("port"))
    save_conf(ctx, c)
    install_cert(ctx, c)
    system.systemctl("daemon-reload", check=False)
    if c.get("mode") in ("local", "public"):
        if c["mode"] == "public":
            open_port(ctx, c["port"])
        system.systemctl("enable", "--now", socket_unit(ctx), check=False)
        system.systemctl("enable", unit(ctx), check=False)
        if defer and shutil.which("systemd-run"):
            system.run(["systemd-run", "--quiet", "--collect", "--on-active=2", "--timer-property=AccuracySec=100ms",
                        f"--unit={ctx.proto.package}-web-switch",
                        "systemctl", "restart", unit(ctx)], check=False)
            return created
        system.systemctl("restart", unit(ctx), check=False)
        time.sleep(1.5)                         # упавшая сразу служба успевает выйти
        if not system.unit_active(unit(ctx)):
            raise Fail("service_failed", unit(ctx), unit(ctx))
    else:
        system.systemctl("disable", "--now", unit(ctx), check=False)
        system.systemctl("disable", "--now", socket_unit(ctx), check=False)
    return created


def enable(ctx, mode, port=None, cert=None, key=None, hosts=(), report=True, trial=None):
    old = conf(ctx)
    if trial is not None:
        if not str(trial).isdigit() or not limits.TRIAL_MIN <= int(trial) <= limits.TRIAL_MAX:
            raise Fail("web_bad_trial", trial, limits.TRIAL_MIN, limits.TRIAL_MAX, code=2)
        if old.get("mode") not in ("local", "public"):
            raise Fail("web_not_set", ctx.prog, code=2)
        if not hosts and old.get("mode") == "public":   # из панели: имена, заданные --host, сохраняются
            hosts = [h for h in old.get("hosts", "").split(",") if h]
    ensure_dirs(ctx)
    c = {"mode": mode, "port": str(pick_port(ctx, port, old.get("port"))),
         "path": old.get("path") if web.SECRET_PATH.fullmatch(old.get("path", "")) else new_secret()}
    if mode == "local":
        c.update(listen="127.0.0.1", tls="off", hosts="")
    else:
        from . import services
        endpoint = services.endpoint() or system.public_ip()
        names = [h for h in [*hosts, endpoint] if h]
        keep = (not cert and not key and old.get("tls") == "on" and old.get("cert_src") in ("files", "certbot")
                and os.path.isfile(old.get("cert", "")) and os.path.isfile(old.get("key", "")))
        tls = {k: old[k] for k in ("cert_src", "cert", "key", "cert_name") if old.get(k)} if keep else \
            choose_cert(ctx, names[0] if names else "localhost", cert, key)
        if tls.get("cert_name"):
            names.append(tls["cert_name"])
        c.update(listen="0.0.0.0", tls="on", hosts=",".join(dict.fromkeys(n.lower() for n in names)), **tls)
    if old.get("allow"):
        c["allow"] = old["allow"]
    if trial is not None:
        start_trial(ctx, old, c, int(trial))
        if ui.json_mode():
            ui.emit_json({"ok": True, "web": {**info(ctx), "url": url(ctx, c)}, "trial_until": int(c["trial_until"])})
        return None
    created = apply(ctx, c)
    if report:
        show(ctx, created)
    return created


# ---------- пробная смена из панели: подтвердить или откат ----------
def _stop_rollback(ctx):
    system.run(["systemctl", "stop", rollback_unit(ctx) + ".timer", rollback_unit(ctx) + ".service"], check=False)


def start_trial(ctx, old, c, seconds):
    if not os.path.isfile(prev_path(ctx)):      # уже идёт проба — откат к последним подтверждённым
        write_kv(prev_path(ctx), {k: v for k, v in old.items() if k != "trial_until"}, "# до пробной смены\n")
        os.chmod(prev_path(ctx), 0o600)
    _stop_rollback(ctx)
    until = int(time.time()) + seconds
    c["trial_until"] = str(until)
    # абсолютное время: таймер «через N секунд» systemd отсчитывает заново после каждого daemon-reload
    at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(until))
    system.run(["systemd-run", "--quiet", "--collect", f"--on-calendar={at}", "--timer-property=AccuracySec=1s",
                f"--unit={rollback_unit(ctx)}",
                os.path.join(ctx.root, "bin", ctx.proto.package), "rollback"], check=False)
    apply(ctx, c, defer=True)


def confirm(ctx):
    c = conf(ctx)
    _stop_rollback(ctx)
    had = os.path.isfile(prev_path(ctx)) or "trial_until" in c
    if os.path.isfile(prev_path(ctx)):
        os.unlink(prev_path(ctx))
    if "trial_until" in c:
        c.pop("trial_until")
        save_conf(ctx, c)                       # панель перечитает сама
    if ui.json_mode():
        ui.emit_json({"ok": True, "confirmed": had})
    else:
        ui.say("web_confirmed" if had else "web_no_trial")


def rollback(ctx):
    """Таймер пробной смены сработал: вернуть прежние настройки (список IP — нынешний)."""
    cur = conf(ctx)
    if not os.path.isfile(prev_path(ctx)) or int(cur.get("trial_until", "0") or 0) > time.time():
        return                                  # нечего откатывать или срок ещё не вышел
    old = read_kv(prev_path(ctx))
    try:
        os.unlink(prev_path(ctx))
    except FileNotFoundError:                   # откат уже сделал таймер systemd
        return
    if cur.get("allow") is not None:
        old["allow"] = cur["allow"]
    apply(ctx, old)
    ui.say("web_rolled_back")


# ---------- с каких адресов открывается панель ----------
def parse_allow(values) -> list:
    out = []
    for v in values:
        for item in str(v).replace(" ", ",").split(","):
            if not item:
                continue
            try:
                net = ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise Fail("web_bad_allow", item, code=2) from None
            if str(net) not in out:
                out.append(str(net))
    return out


def allow_cmd(ctx, args):
    c = conf(ctx)
    if not c:
        raise Fail("web_not_set", ctx.prog, code=2)
    sub, vals = (args[0], args[1:]) if args else ("list", [])
    cur = [x for x in c.get("allow", "").split(",") if x]
    if sub == "list":
        pass
    elif sub in ("add", "remove", "set"):
        if not vals and sub != "set":
            raise Fail("bad_args", f"web allow {sub} ADDRESS…", code=2)
        new = parse_allow(vals)
        if sub == "set":
            cur = new
        elif sub == "remove":
            cur = [x for x in cur if x not in new]
        else:
            cur = cur + [x for x in new if x not in cur]
    elif sub == "clear":
        cur = []
    else:
        raise Fail("bad_args", "web allow [add|remove|set ADDRESS…|clear]", code=2)
    if len(cur) > limits.ALLOW_MAX:
        raise Fail("web_allow_many", limits.ALLOW_MAX, code=2)
    if sub != "list":
        c["allow"] = ",".join(cur)
        save_conf(ctx, c)
    if ui.json_mode():
        ui.emit_json({"ok": True, "allow": cur})
    elif cur:
        ui.say("web_allow_list", ", ".join(cur))
    else:
        ui.say("web_allow_any")


def disable(ctx):
    c = conf(ctx)
    if c:
        apply(ctx, {**c, "mode": "off"})
    ui.say("web_off")


def new_path(ctx):
    c = conf(ctx)
    if not c:
        raise Fail("web_not_set", ctx.prog, code=2)
    c["path"] = new_secret()
    apply(ctx, c) if c.get("mode") in ("local", "public") else save_conf(ctx, c)
    show(ctx)


def info(ctx) -> dict:
    c = conf(ctx)
    auth = web.read_auth(ctx) or {}
    mode = c.get("mode") if c.get("mode") in ("local", "public") else "off"
    fp = fingerprint(c["cert"]) if c.get("tls") == "on" and c.get("cert_src") == "self" else ""
    return {"mode": mode, "url": url(ctx, c), "port": int(c["port"]) if c.get("port", "").isdigit() else None,
            "user": auth.get("user"), "setup_needed": not auth, "tls": c.get("tls") == "on", "cert": c.get("cert_src"),
            "fingerprint": fp or None, "hosts": [h for h in c.get("hosts", "").split(",") if h],
            "active": system.unit_active(unit(ctx))}


def show(ctx, created=None):
    c = conf(ctx)
    info_ = info(ctx)
    mode, fp = info_["mode"], info_["fingerprint"]
    if created:
        info_["password"] = created[1]
    if ui.json_mode():
        ui.emit_json({"web": info_})
        return
    if mode == "off":
        ui.say("web_status_off", ctx.prog)
        return
    ui.say("web_status", t("web_mode_" + mode), info_["url"], t("running") if info_["active"] else t("stopped"))
    if info_["user"]:
        ui.say("web_user", info_["user"])
    if created:
        ui.say("web_password_generated", created[1])
    if not info_["user"]:
        ui.say("web_first_login")
    if mode == "local":
        ui.say("web_tunnel", c["port"], c["port"], c["port"], c.get("path", ""))
    if fp:
        ui.say("web_fingerprint", fp)
    if mode == "public" and info_["hosts"]:
        ui.say("web_hosts", ", ".join(info_["hosts"]), ctx.prog)


def command(ctx, a):
    action = a.action or "status"
    if action == "status":
        show(ctx)
    elif action == "off":
        disable(ctx)
    elif action in ("local", "public"):
        enable(ctx, action, a.port, a.cert, a.key, a.host or (), trial=a.trial)
    elif action == "login" and getattr(a, "reset", False):
        reset_login(ctx)
    elif action == "login":
        login_cmd(ctx, a.user)
    elif action == "path":
        new_path(ctx)
    elif action == "allow":
        allow_cmd(ctx, a.args)
    elif action == "confirm":
        confirm(ctx)
    elif action == "rollback":                  # таймер пробной смены
        rollback(ctx)
    elif action == "renew":                     # certbot deploy hook: сертификат обновлён
        c = conf(ctx)
        if c.get("tls") == "on":
            install_cert(ctx, c)
            system.systemctl("try-restart", unit(ctx), check=False)


# ---------- удаление и обновление пакета ----------
def remove_units(ctx):
    """prerm: панель и помощник останавливаются вместе с пакетом, порт закрывается."""
    c = conf(ctx)
    system.systemctl("disable", "--now", unit(ctx), check=False)
    system.systemctl("disable", "--now", socket_unit(ctx), check=False)
    _stop_rollback(ctx)
    if c.get("mode") == "public":
        close_port(ctx, c.get("port"))
    if os.path.exists(hook_path(ctx)):
        os.unlink(hook_path(ctx))
    shutil.rmtree(dropin_dir(ctx), ignore_errors=True)
    # /run: сокет помощника (если systemd его не убрал) и каталог фоновых операций панели
    pkg = ctx.proto.package
    if os.path.exists(f"/run/{pkg}-helper.sock"):
        os.unlink(f"/run/{pkg}-helper.sock")
    shutil.rmtree(f"/run/{pkg}-helper", ignore_errors=True)


def first_install_ask(ctx):
    """Первая установка пакета: где открывать панель и на каком порту — и сразу включить, показать адрес.
    Без терминала (apt без вопросов, DEBIAN_FRONTEND=noninteractive) — из интернета на порту по умолчанию."""
    asking = ui.interactive() and os.environ.get("DEBIAN_FRONTEND") != "noninteractive"
    mode = "public"
    if asking:
        ui.say("q_web_intro")
        print("  1. " + t("web_opt_local"))
        print("  2. " + t("web_opt_public"))
        while True:
            ans = ui.ask(t("q_web_mode"), "2")
            if ans in ("1", "2"):
                break
            ui.retry("bad_choice")
        mode = {"1": "local", "2": "public"}[ans]
    else:
        ui.set_mode(json_mode=False, yes=True, check=False)
    try:
        enable(ctx, mode)                       # порт спросит pick_port (в терминале), адрес покажет show
    except Fail as e:
        ui.say("panel_enable_failed", t(e.key, *e.args_))


def postinst(ctx):
    """Первая установка — вопросы и включение; обновление — панель (если включена) перезапускается с новым кодом."""
    if not os.path.exists(web.conf_path(ctx)):
        if not os.environ.get(limits.PANEL_DEFER_ENV):
            first_install_ask(ctx)
        return
    if enabled(ctx):
        install_cert(ctx, conf(ctx))
        system.systemctl("daemon-reload", check=False)
        system.systemctl("enable", "--now", socket_unit(ctx), check=False)
        system.systemctl("enable", unit(ctx), check=False)
        system.systemctl("restart", unit(ctx), check=False)
        if conf(ctx).get("mode") == "public":
            open_port(ctx, conf(ctx)["port"])

