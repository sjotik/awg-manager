"""Command web: enable and configure the web panel (terminal only, as root).

  web                        state: mode, login address, user, certificate
  web off                    disable the panel
  web local [--port N]       127.0.0.1 only: access through an SSH tunnel
  web public [--port N] [--cert F --key F] [--host NAME]   internet access, HTTPS only
  web login [--user NAME]    change login and password (ends all panel sessions)
  web path                   new secret path
  web allow [add|remove|set ADDRESS…|clear]   addresses and subnets allowed to open the panel (empty = any)
  web local|public … --trial S   trial change from the panel: rolled back unless confirmed (web confirm) in S s

The panel re-reads the allow list (web.conf) itself; other addresses are dropped before TLS. Loopback is always
allowed so the SSH tunnel keeps working.

Layout: panel/ (root:<package>-web 0750): web.conf (0640, read-only for the panel), tls/ (root 0700,
self-signed cert), state/ (<package>-web 0700: auth.json, device.key, also written by the panel).
Root copies cert and key to panel/cert (root:<package>-web 0640) since the panel cannot read the sources
(certbot, own files); certbot calls web renew on renewal to refresh the copy and restart the panel.
(systemd LoadCredential does not work in LXC, OpenVZ and Docker containers.)
Certificate: own (--cert/--key), an existing certbot one (/etc/letsencrypt/live) or self-signed via openssl;
nothing is installed if the program is already there.
"""

import contextlib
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
import stat
import time

from . import firewall, helper, limits, system, ui, web
from .i18n import t
from .util import EXIT_USAGE, Fail, read_kv, write_kv

LE_LIVE = "/etc/letsencrypt/live"
SECRET_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
CERT_DAYS = "3650"
APPLY_DELAY = 2                     # seconds before a deferred panel restart (the reply must go out first)
START_CHECK = 1.5                   # seconds for a failing unit to exit after restart
USER_SUFFIX_BYTES = 3               # default user name admin-<hex>
MODES = ("local", "public")


def lock_path(ctx) -> str:
    """Lock of panel commands: one settings change at a time (/run always exists)."""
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
    """Secret path of letters and digits without look-alikes, "-" or "_": easy to copy."""
    return "".join(secrets.choice(SECRET_ALPHABET) for _ in range(limits.SECRET_PATH_LEN))


def conf(ctx) -> dict:
    return web.load_conf(ctx)


def prev_path(ctx) -> str:
    """Settings before a trial change from the panel (restored by the timer)."""
    return os.path.join(web.panel_dir(ctx), "web.conf.prev")


def rollback_unit(ctx) -> str:
    return f"{ctx.proto.package}-web-rollback"


def enabled(ctx) -> bool:
    return conf(ctx).get("mode") in MODES


def _default_user() -> str:
    return "admin-" + secrets.token_hex(USER_SUFFIX_BYTES)


# ---------- user and directories ----------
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
    for f in os.listdir(st):                    # the web user owns st: never follow links planted there
        p = os.path.join(st, f)
        if stat.S_ISREG(os.lstat(p).st_mode):
            os.chown(p, uid, gid, follow_symlinks=False)
    return uid, gid


def save_conf(ctx, c: dict):
    _, gid = ensure_dirs(ctx)
    path = web.conf_path(ctx)
    write_kv(path, c, "# web panel: changed by the web command, not by hand\n")
    os.chown(path, 0, gid)
    os.chmod(path, 0o640)


# ---------- login and password ----------
def set_login(ctx, user=None, password=None) -> tuple:
    """Write login and password (generated if not given). → (user, generated password or None)."""
    uid, gid = ensure_dirs(ctx)
    old = web.read_auth(ctx) or {}
    user = user or old.get("user") or _default_user()
    if not web.USER.fullmatch(user):
        raise Fail("web_bad_user", user, code=EXIT_USAGE)
    generated = password is None
    if generated:
        password = secrets.token_urlsafe(limits.GENERATED_PASSWORD_BYTES)
    elif not limits.PASSWORD_MIN <= len(password) <= limits.PASSWORD_MAX:
        raise Fail("web_weak_password", limits.PASSWORD_MIN, limits.PASSWORD_MAX, code=EXIT_USAGE)
    web.write_auth(ctx, web.make_auth(user, password), owner=(uid, gid))
    return user, password if generated else None


def reset_login(ctx):
    """Forget login and password: the panel asks for new ones on the next visit; all sessions end."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(web.auth_path(ctx))
    if ui.json_mode():
        ui.emit_json({"ok": True, "setup_needed": True})
        return
    ui.say("web_login_reset")


def login_cmd(ctx, user=None):
    old = (web.read_auth(ctx) or {}).get("user")
    password = None
    if ui.interactive() and not ui.yes_mode() and not ui.json_mode():
        user = user or ui.ask(t("q_web_user"), old or _default_user())
        while True:
            p1 = getpass.getpass(t("q_web_password", limits.PASSWORD_MIN))
            if not p1:
                break                           # empty: generate one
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


# ---------- port ----------
def tcp_port_busy(port) -> bool:
    return bool(system.run(["ss", "-Hltn", f"sport = :{port}"], check=False).strip())


def pick_port(ctx, wanted=None, current=None) -> int:
    def ok(p):
        return (p.isdigit() and limits.PORT_MIN <= int(p) <= limits.PORT_MAX
                and (str(p) == str(current) or not tcp_port_busy(int(p))))
    if wanted is not None:
        if not ok(str(wanted)):
            raise Fail("web_bad_port", wanted, limits.PORT_MIN, limits.PORT_MAX, code=EXIT_USAGE)
        return int(wanted)
    std = str(limits.PANEL_PORT_DEFAULT)
    default = str(current) if current else (std if ok(std) else None)
    while default is None:                      # default port busy: a free random one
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


# ---------- certificate ----------
def certbot_certs() -> list:
    """Certificates already issued by certbot: [(name, fullchain, privkey)]."""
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
        raise Fail("web_bad_cert", cert, str(e), code=EXIT_USAGE) from None


def self_signed(ctx, host) -> tuple:
    """Self-signed certificate for CERT_DAYS; openssl is installed only if missing."""
    if not shutil.which("openssl"):
        ui.say("installing_pkg", "openssl")
        system.apt_install("openssl")
    d = tls_dir(ctx)
    cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
    san = f"IP:{host}" if re.fullmatch(r"[0-9.]+|[0-9a-fA-F:]+", host) else f"DNS:{host}"
    system.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                "-days", CERT_DAYS, "-subj", f"/CN={host}", "-addext", f"subjectAltName={san}",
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
    """Certificate source: own, certbot or self-signed. → web.conf fields."""
    if cert or key:
        if not (cert and key):
            raise Fail("web_cert_pair", code=EXIT_USAGE)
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
    """Copy cert and key for the panel (root:<package>-web 0640); removed without TLS."""
    d = served_dir(ctx)
    shutil.rmtree(dropin_dir(ctx), ignore_errors=True)          # the old way (LoadCredential)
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
    hooks = os.path.dirname(hook)
    if c.get("tls") == "on" and c.get("cert_src") == "certbot" and os.path.isdir(os.path.dirname(hooks)):
        os.makedirs(hooks, exist_ok=True)
        with open(hook, "w") as fh:     # certbot renewed the cert: the panel reloads it
            fh.write(f"#!/bin/sh\n/opt/{ctx.proto.package}/bin/{ctx.proto.package} web renew\n")
        os.chmod(hook, 0o755)
    elif os.path.exists(hook):
        os.unlink(hook)


# ---------- firewall ----------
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


# ---------- enabling ----------
def url(ctx, c=None) -> str:
    c = c or conf(ctx)
    if c.get("mode") not in MODES:
        return ""
    host = "127.0.0.1" if c["mode"] == "local" else (c.get("hosts", "").split(",")[0] or "SERVER")
    if ":" in host:
        host = f"[{host}]"
    return f"{'https' if c.get('tls') == 'on' else 'http'}://{host}:{c['port']}/{c.get('path', '')}/"


def apply(ctx, c: dict, defer=False):
    """Write settings and bring the units in line (login is set on the first visit, not here).
    defer: restart the panel APPLY_DELAY s later from a separate unit, since the panel itself called this."""
    old = conf(ctx)
    if old.get("mode") == "public" and (c.get("mode") != "public" or old.get("port") != c.get("port")):
        close_port(ctx, old.get("port"))
    save_conf(ctx, c)
    install_cert(ctx, c)
    system.systemctl("daemon-reload", check=False)
    if c.get("mode") not in MODES:
        system.systemctl("disable", "--now", unit(ctx), check=False)
        system.systemctl("disable", "--now", socket_unit(ctx), check=False)
        return
    if c["mode"] == "public":
        open_port(ctx, c["port"])
    system.systemctl("enable", "--now", socket_unit(ctx), check=False)
    system.systemctl("enable", unit(ctx), check=False)
    if defer and shutil.which("systemd-run"):
        system.run(["systemd-run", "--quiet", "--collect", f"--on-active={APPLY_DELAY}",
                    "--timer-property=AccuracySec=100ms", f"--unit={ctx.proto.package}-web-switch",
                    "systemctl", "restart", unit(ctx)], check=False)
        return
    system.systemctl("restart", unit(ctx), check=False)
    time.sleep(START_CHECK)
    if not system.unit_active(unit(ctx)):
        raise Fail("service_failed", unit(ctx), unit(ctx))


def enable(ctx, mode, port=None, cert=None, key=None, hosts=(), report=True, trial=None):
    old = conf(ctx)
    if trial is not None:
        if not str(trial).isdigit() or not limits.TRIAL_MIN <= int(trial) <= limits.TRIAL_MAX:
            raise Fail("web_bad_trial", trial, limits.TRIAL_MIN, limits.TRIAL_MAX, code=EXIT_USAGE)
        if old.get("mode") not in MODES:
            raise Fail("web_not_set", ctx.prog, code=EXIT_USAGE)
        if not hosts and old.get("mode") == "public":   # from the panel: keep names set with --host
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
            ui.emit_json({"ok": True, "web": {**info(ctx), "url": url(ctx, c)},
                          "trial_until": int(c["trial_until"])})
        return
    apply(ctx, c)
    if report:
        show(ctx)


# ---------- trial change from the panel: confirm or roll back ----------
def _stop_rollback(ctx):
    system.run(["systemctl", "stop", rollback_unit(ctx) + ".timer", rollback_unit(ctx) + ".service"], check=False)


def start_trial(ctx, old, c, seconds):
    if not os.path.isfile(prev_path(ctx)):      # a trial is running: roll back to the last confirmed state
        write_kv(prev_path(ctx), {k: v for k, v in old.items() if k != "trial_until"}, "# before a trial change\n")
        os.chmod(prev_path(ctx), 0o600)
    _stop_rollback(ctx)
    until = int(time.time()) + seconds
    c["trial_until"] = str(until)
    # absolute time: a relative systemd timer restarts counting after every daemon-reload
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
        save_conf(ctx, c)                       # the panel re-reads it
    if ui.json_mode():
        ui.emit_json({"ok": True, "confirmed": had})
    else:
        ui.say("web_confirmed" if had else "web_no_trial")


def rollback(ctx):
    """Trial timer fired: restore previous settings (keeping the current allow list)."""
    cur = conf(ctx)
    if not os.path.isfile(prev_path(ctx)) or int(cur.get("trial_until", "0") or 0) > time.time():
        return                                  # nothing to roll back or not expired yet
    old = read_kv(prev_path(ctx))
    try:
        os.unlink(prev_path(ctx))
    except FileNotFoundError:                   # the systemd timer already rolled back
        return
    if cur.get("allow") is not None:
        old["allow"] = cur["allow"]
    apply(ctx, old)
    ui.say("web_rolled_back")


# ---------- addresses allowed to open the panel ----------
def parse_allow(values) -> list:
    out = []
    for v in values:
        for item in str(v).replace(" ", ",").split(","):
            if not item:
                continue
            try:
                net = ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise Fail("web_bad_allow", item, code=EXIT_USAGE) from None
            if str(net) not in out:
                out.append(str(net))
    return out


def allow_cmd(ctx, args):
    c = conf(ctx)
    if not c:
        raise Fail("web_not_set", ctx.prog, code=EXIT_USAGE)
    sub, vals = (args[0], args[1:]) if args else ("list", [])
    cur = [x for x in c.get("allow", "").split(",") if x]
    if sub == "list":
        pass
    elif sub in ("add", "remove", "set"):
        if not vals and sub != "set":
            raise Fail("bad_args", f"web allow {sub} ADDRESS…", code=EXIT_USAGE)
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
        raise Fail("bad_args", "web allow [add|remove|set ADDRESS…|clear]", code=EXIT_USAGE)
    if len(cur) > limits.ALLOW_MAX:
        raise Fail("web_allow_many", limits.ALLOW_MAX, code=EXIT_USAGE)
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
        raise Fail("web_not_set", ctx.prog, code=EXIT_USAGE)
    c["path"] = new_secret()
    if c.get("mode") in MODES:
        apply(ctx, c)
    else:
        save_conf(ctx, c)
    show(ctx)


def info(ctx) -> dict:
    c = conf(ctx)
    auth = web.read_auth(ctx) or {}
    mode = c.get("mode") if c.get("mode") in MODES else "off"
    fp = fingerprint(c["cert"]) if c.get("tls") == "on" and c.get("cert_src") == "self" else ""
    return {"mode": mode, "url": url(ctx, c), "port": int(c["port"]) if c.get("port", "").isdigit() else None,
            "user": auth.get("user"), "setup_needed": not auth, "tls": c.get("tls") == "on",
            "cert": c.get("cert_src"),
            "fingerprint": fp or None, "hosts": [h for h in c.get("hosts", "").split(",") if h],
            "active": system.unit_active(unit(ctx))}


def show(ctx):
    c = conf(ctx)
    info_ = info(ctx)
    mode, fp = info_["mode"], info_["fingerprint"]
    if ui.json_mode():
        ui.emit_json({"web": info_})
        return
    if mode == "off":
        ui.say("web_status_off", ctx.prog)
        return
    ui.say("web_status", t("web_mode_" + mode), info_["url"], t("running") if info_["active"] else t("stopped"))
    if info_["user"]:
        ui.say("web_user", info_["user"])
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
    elif action in MODES:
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
    elif action == "rollback":                  # trial timer
        rollback(ctx)
    elif action == "renew":                     # certbot deploy hook: the certificate was renewed
        c = conf(ctx)
        if c.get("tls") == "on":
            install_cert(ctx, c)
            system.systemctl("try-restart", unit(ctx), check=False)


# ---------- package removal and upgrade ----------
def remove_units(ctx):
    """prerm: stop the panel and helper with the package and close the port."""
    c = conf(ctx)
    system.systemctl("disable", "--now", unit(ctx), check=False)
    system.systemctl("disable", "--now", socket_unit(ctx), check=False)
    _stop_rollback(ctx)
    if c.get("mode") == "public":
        close_port(ctx, c.get("port"))
    if os.path.exists(hook_path(ctx)):
        os.unlink(hook_path(ctx))
    shutil.rmtree(dropin_dir(ctx), ignore_errors=True)
    # /run: the helper socket (if systemd left it), the command lock and the panel job directory
    pkg = ctx.proto.package
    for f in (helper.socket_path(pkg), lock_path(ctx)):
        if os.path.exists(f):
            os.unlink(f)
    shutil.rmtree(f"/run/{pkg}-helper", ignore_errors=True)


def first_install_ask(ctx):
    """First install: ask where to open the panel and on which port, enable it and show the address.
    Without a terminal (DEBIAN_FRONTEND=noninteractive) it goes public on the default port."""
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
        enable(ctx, mode)                       # pick_port asks for the port, show prints the address
    except Fail as e:
        ui.say("panel_enable_failed", t(e.key, *e.args_))


def postinst(ctx):
    """First install: ask and enable; upgrade: restart an enabled panel with the new code."""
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
        c = conf(ctx)
        if c.get("mode") == "public":
            open_port(ctx, c["port"])

