"""Помощник веб-панели (служебная команда _helper): единственное, через что панель что-то меняет.

Панель — отдельный пакет (awg-manager-panel) и управляет установленными сервисами (awg-manager, wg-manager):
операции сервиса идут с полем "svc" (awg|wg) и выполняются его программой, операции самой панели (доступ,
обновление, установка и настройка сервиса) — программой панели. Сервис проверяется по закрытому списку.

Панель работает от отдельного пользователя без прав. Всё, что требует root, она просит у помощника через
сокет /run/<пакет>-helper.sock (systemd: группа панели, 0660, Accept=yes — на каждое соединение свой короткий
процесс от root). Помощник принимает одну строку JSON {"op", "args", "lang", "size"}, сам проверяет имя
операции по закрытому списку и каждое значение — своими выражениями (проверки панели — только для удобства),
и запускает ту же программу с --json списком аргументов, без оболочки. Значения не начинаются с «-»: ни одно
не станет ключом команды. Ответ — строка JSON {"status", "data"}; у файлов (копия) после строки идут байты.

Долгие операции (перезапуск, остановка, движок, восстановление) идут заданиями через systemd-run: перезапуск
VPN не должен убивать саму операцию. Одновременно — одно задание (файл-замок, создаётся атомарно).
"""

import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

from .util import atomic_write
from . import limits

NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,31}")      # строже команд: не с дефиса и не с точки
MONTH = re.compile(r"[0-9]{4}-[0-9]{2}")
VALUE = re.compile(r"[\x21-\x7e]{1,200}")                    # значение настройки: печатное, без пробелов
IPV4 = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}(/32)?")
DNS = re.compile(r"[0-9a-fA-F.:,]{2,200}")
JOB_ID = re.compile(r"[0-9a-f]{12}")
CONFIG_KEYS = ("lang", "qr", "default_dns", "keepalive", "endpoint", "collect_interval", "history_days",
               "probe_targets")
MODES = ("ping", "random", "roundrobin", "load")
FALLBACKS = ("blocked", "cascade", "direct")
JOB_OPS = ("restart", "start", "stop", "engine", "restore")
ENGINES = ("kernel", "userspace", "build")
MAX_HEADER, MAX_UPLOAD = 64 << 10, 64 << 20
MAX_CONF = 64 << 10
CLI_TIMEOUT = 150
JOB_KEEP = 3600                     # законченные задания хранятся час, потом удаляются


class Bad(Exception):
    """Неверный запрос: в ответ — 400 с ключом ошибки."""

    def __init__(self, key, message=""):
        super().__init__(key)
        self.key, self.message = key, message


def socket_path(package) -> str:
    return f"/run/{package}-helper.sock"


# ---------- проверки значений ----------
def _name(v, what="bad_name"):
    v = v if isinstance(v, str) else ""
    if not NAME.fullmatch(v):
        raise Bad(what)
    return v


def _country(v):
    """Код страны (две латинские буквы) или auto."""
    if not isinstance(v, str) or not re.fullmatch(r"[A-Za-z]{2}|auto", v):
        raise Bad("bad_value", "country")
    return v.upper() if v != "auto" else v




def _web_allow(a):
    items = a.get("allow")
    if not isinstance(items, list) or len(items) > limits.ALLOW_MAX or \
            not all(isinstance(x, str) and re.fullmatch(r"[0-9A-Fa-f:.]{2,45}(/[0-9]{1,3})?", x) for x in items):
        raise Bad("bad_value", "allow")
    return ["allow", "set", *items]


def _web_set(a):
    mode = _enum(a.get("mode"), ("local", "public"))
    port = str(a.get("port", ""))
    if not re.fullmatch(r"[0-9]{1,5}", port) or not limits.PANEL_PORT_MIN <= int(port) <= limits.PORT_MAX:
        raise Bad("bad_value", "port")
    return [mode, "--port", port, "--trial", str(limits.TRIAL_SECONDS)]


def _enum(v, allowed):
    if v not in allowed:
        raise Bad("bad_value")
    return v


def _opt(args, key, rx, what):
    v = args.get(key)
    if v in (None, ""):
        return None
    if not isinstance(v, str) or not rx.fullmatch(v) or v.startswith("-"):
        raise Bad("bad_value", what)
    return v


# ---------- операции: имя -> аргументы команды ----------
def _client_add(a, proto):
    argv = ["add", _name(a.get("name"))]
    if isinstance(a.get("dns"), str):           # «8.8.8.8, 1.1.1.1» — как в терминале: пробелы не мешают
        a = {**a, "dns": re.sub(r"\s+", "", a["dns"]).strip(",")}
    ip, dns = _opt(a, "ip", IPV4, "ip"), _opt(a, "dns", DNS, "dns")
    if ip:
        argv += ["--ip", ip]
    if dns:
        argv += ["--dns", dns]
    ka = a.get("keepalive")
    if ka not in (None, ""):
        if not isinstance(ka, int) or isinstance(ka, bool) or not 0 <= ka <= 65535:
            raise Bad("bad_value", "keepalive")
        argv += ["--keepalive", str(ka)]
    route = a.get("route")
    if route not in (None, "", "cascade"):
        if not proto.cascade:
            raise Bad("bad_value", "route")
        argv += ["--route", _route_value(a)]
        if route == "outbound" and a.get("fallback"):
            argv += ["--fallback", _enum(a.get("fallback"), FALLBACKS)]
    return argv


def _route_value(a):
    mode = _enum(a.get("route") or a.get("mode"), ("cascade", "direct", "outbound"))
    return _name(a.get("outbound")) if mode == "outbound" else mode


def _route_set(a, proto):
    if not proto.cascade:
        raise Bad("not_found")
    names = a.get("names")
    if not isinstance(names, list) or not 1 <= len(names) <= 1000:
        raise Bad("bad_value", "names")
    argv = ["route", *[_name(n) for n in names]]
    if a.get("mode") not in (None, ""):
        argv.append(_route_value(a))
    fb = a.get("fallback")
    if fb not in (None, ""):
        argv += ["--fallback", _enum(fb, FALLBACKS)]
    elif len(argv) == 1 + len(names):
        raise Bad("bad_value", "mode")
    return argv


def _cascade_set(a, proto):
    if not proto.cascade:
        raise Bad("not_found")
    argv = ["cascade", _enum(a.get("state"), ("on", "off"))]
    to = a.get("to")
    if to not in (None, ""):
        argv += ["--to", "direct" if to == "direct" else _name(to)]
    return argv


def _config_set(a, proto):
    key = _enum(a.get("key"), CONFIG_KEYS)
    value = a.get("value")
    if isinstance(value, str) and key in ("default_dns", "probe_targets"):     # списки: пробелы после запятых
        value = re.sub(r"\s+", "", value).strip(",")
    if not isinstance(value, str) or not VALUE.fullmatch(value) or value.startswith("-"):
        raise Bad("bad_value")
    return ["config", "set", key, value]


def _stats(a, proto):
    argv = ["stats"]
    month = a.get("month")
    if month not in (None, ""):
        if not isinstance(month, str) or not MONTH.fullmatch(month):
            raise Bad("bad_value", "month")
        argv.append(month)
    if a.get("name") not in (None, ""):
        argv += ["--name", _name(a.get("name"))]
    return argv


def _cascade_only(argv):
    def build(a, proto):
        if not proto.cascade:
            raise Bad("not_found")
        return list(argv)
    return build


OPS = {
    # чтение
    "status": lambda a, p: ["status"],
    "list": lambda a, p: ["list"],
    "config.list": lambda a, p: ["config", "list"],
    "outbound.list": _cascade_only(["outbound", "list"]),
    "cascade.show": _cascade_only(["cascade"]),
    "balancer.show": _cascade_only(["balancer"]),
    "stats": _stats,
    "client.show": lambda a, p: ["show", _name(a.get("name"))],
    # изменения
    "client.add": _client_add,
    "client.remove": lambda a, p: ["remove", _name(a.get("name")), "-y"],
    "client.rename": lambda a, p: ["rename", _name(a.get("name")), _name(a.get("new"))],
    "client.reissue": lambda a, p: ["reissue", _name(a.get("name"))],
    "route.set": _route_set,
    "outbound.remove": lambda a, p: _cascade_only(["outbound", "remove", _name(a.get("name")), "-y"])(a, p),
    "outbound.rename": lambda a, p: _cascade_only(["outbound", "rename", _name(a.get("name")), _name(a.get("new"))])(a, p),
    "outbound.geo": lambda a, p: _cascade_only(["outbound", "geo", _name(a.get("name")), _country(a.get("country"))])(a, p),
    "cascade.set": _cascade_set,
    "balancer.set": lambda a, p: _cascade_only(["balancer", _enum(a.get("mode"), MODES)])(a, p),
    "config.set": _config_set,
    "collect": lambda a, p: ["collect", "--force"],
}

# операции самой панели: выполняет программа панели (awg-manager-panel)
PANEL_OPS = {
    "web.allow": _web_allow,
    "web.set": _web_set,
    "web.confirm": lambda a: ["confirm"],
    "web.rollback": lambda a: ["rollback"],                 # только после срока пробы — проверяет сама команда
    "update.show": lambda a: ["update"],
    "update.check": lambda a: ["update", "check"],
    "update.install": lambda a: ["update", "install"],      # скачать, проверить подпись, запустить установку
    "services": lambda a: ["services"],
    "service.suggest": lambda a: ["services", _svc_name(a.get("service"))],
    "service.install": lambda a: ["install", _svc_name(a.get("service"))],
    "service.remove": lambda a: ["remove", _svc_name(a.get("service")), "-y"],
    "service.setup": lambda a: _service_setup(a),
}
SUBNET = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}")
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}")
PORT = re.compile(r"[0-9]{1,5}")


def _svc_name(v):
    from .proto import PROTOS
    if v not in PROTOS:
        raise Bad("bad_value", "service")
    return v


def _service_setup(a):
    argv = ["setup", _svc_name(a.get("service"))]
    for key, rx in (("subnet", SUBNET), ("port", PORT), ("iface", NAME), ("endpoint", HOST), ("dns", DNS)):
        v = a.get(key)
        if isinstance(v, str) and key == "dns":
            v = re.sub(r"\s+", "", v).strip(",")
        v = _opt({key: v}, key, rx, key)
        if v:
            argv += [f"--{key}", v]
    return argv
# ответы этих операций содержат приватные ключи клиентов — их помощник отдаёт только в виде конфига
CONFIG_OPS = ("client.show", "client.add", "client.reissue")


def _clean(op, data):
    if not isinstance(data, dict):
        return data
    data.pop("schema", None)
    data.pop("private_key", None)
    client = data.get("client")
    if isinstance(client, dict):
        client.pop("private_key", None)
    if op in CONFIG_OPS and op != "client.show":
        data.pop("config", None)            # конфиг — только по отдельному запросу (показ, QR, файл)
    return data


# ---------- запуск команды ----------
def _prog(package) -> str:
    own = f"/opt/{package}/bin/{package}"
    return own if os.path.exists(own) else (shutil.which(package) or own)


def _parse(text):
    text = text.strip()
    if not text.startswith("{"):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def run_cli(package, lang, argv, timeout=CLI_TIMEOUT):
    try:
        r = subprocess.run([_prog(package), "--json", "--lang", lang, *argv], capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return 504, {"error": "timeout", "message": "command timed out"}
    data = _parse(r.stdout) or _parse(r.stderr)
    if data is None:                        # команды без JSON: итог по коду возврата
        text = (r.stdout + r.stderr).strip()[-2000:]
        data = {"ok": True, "message": text} if r.returncode == 0 else {"error": "failed", "message": text}
    if "error" in data or r.returncode != 0:
        data.setdefault("error", "failed")
        return 400, data
    return 200, data


# ---------- задания ----------
class Jobs:
    def __init__(self, package):
        self.package = package
        self.dir = f"/run/{package}-helper/jobs"
        self.lock = f"/run/{package}-helper/job.lock"

    def path(self, jid):
        return os.path.join(self.dir, jid)

    def get(self, jid):
        d = self.path(jid)
        try:
            with open(os.path.join(d, "meta.json")) as f:
                meta = json.load(f)
        except (OSError, ValueError):
            return None
        rc_file = os.path.join(d, "rc")
        if not os.path.exists(rc_file):
            if time.time() - meta["started"] > 5 and not _unit_alive(meta["unit"]):
                return {**meta, "state": "failed", "error": {"error": "lost", "message": "job ended without result"}}
            return {**meta, "state": "running"}

        def read(name):
            try:
                with open(os.path.join(d, name)) as f:
                    return f.read()
            except OSError:
                return ""
        rc = int(read("rc").strip() or 1)
        out, err = read("out"), read("err")
        data = _clean("job", _parse(out) or _parse(err) or {"message": (out + err).strip()[-500:]})
        meta["finished"] = int(os.path.getmtime(rc_file))
        if rc == 0 and "error" not in data:
            return {**meta, "state": "done", "result": data}
        data.setdefault("error", "failed")
        return {**meta, "state": "failed", "error": data}

    def current(self):
        """Идущее задание или None. Замок законченного (или потерянного) задания снимается."""
        try:
            with open(self.lock) as f:
                jid = f.read().strip()
        except OSError:
            return None
        j = self.get(jid) if JOB_ID.fullmatch(jid) else None
        if j and j["state"] == "running":
            return j
        try:
            os.unlink(self.lock)
        except OSError:
            pass
        return None

    def prune(self):
        try:
            names = os.listdir(self.dir)
        except OSError:
            return
        now = time.time()
        for jid in names:
            rc = os.path.join(self.path(jid), "rc")
            try:
                if os.path.exists(rc) and now - os.path.getmtime(rc) > JOB_KEEP:
                    shutil.rmtree(self.path(jid), ignore_errors=True)
            except OSError:
                pass

    def start(self, op, argv, lang, upload=None, prog=None):
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        self.prune()
        self.current()                          # снять замок законченного задания
        jid = secrets.token_hex(6)
        try:
            fd = os.open(self.lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return 409, {"error": "job_running", "message": "another operation is in progress"}
        with os.fdopen(fd, "w") as f:
            f.write(jid)
        d = self.path(jid)
        os.makedirs(d, mode=0o700)
        if upload is not None:
            os.rename(upload, os.path.join(d, "upload"))
            argv = [os.path.join(d, "upload") if x == "{upload}" else x for x in argv]
        unit = f"{self.package}-job-{jid}"
        cmd = [prog or _prog(self.package), "--json", "--lang", lang, *argv]
        # итог пишется атомарно; загруженный архив удаляется сразу после задания
        script = 'cd "$1"; shift; "$@" >out 2>err; echo $? >rc.tmp; rm -f upload; mv rc.tmp rc'
        meta = {"id": jid, "op": op, "started": int(time.time()), "unit": unit,
                "service": os.path.basename(prog) if prog else self.package}
        atomic_write(os.path.join(d, "meta.json"), json.dumps(meta))
        base = ["/bin/sh", "-c", script, "job", d, *cmd]
        if shutil.which("systemd-run") and os.path.isdir("/run/systemd/system"):
            subprocess.run(["systemd-run", "--quiet", "--collect", f"--unit={unit}", *base], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:                                   # без systemd: отдельный сеанс
            subprocess.Popen(base, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return 202, {"id": jid, "op": op}


def _unit_alive(unit) -> bool:
    if not shutil.which("systemctl"):
        return True
    return subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False).returncode == 0


# ---------- соединение ----------
def _peer_ok(sock, package) -> bool:
    """Собеседник — root или пользователь панели (права сокета это уже гарантируют, здесь — вторая проверка)."""
    try:
        creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _, uid, _ = struct.unpack("3i", creds)
    except OSError:
        return False
    if uid == 0:
        return True
    try:
        import pwd
        return uid == pwd.getpwnam(f"{package}-web").pw_uid
    except (KeyError, ImportError):
        return False


def _read_line(sock, limit):
    buf = b""
    while b"\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > limit:
            raise Bad("too_large")
    line, _, rest = buf.partition(b"\n")
    return line, rest


def _send(sock, status, data, body=None):
    head = {"status": status, "data": data}
    if body is not None:
        head["size"] = len(body)
    sock.sendall(json.dumps(head, ensure_ascii=False).encode() + b"\n")
    if body is not None:
        sock.sendall(body)


def _receive_upload(sock, rest, size, dirpath):
    os.makedirs(dirpath, mode=0o700, exist_ok=True)
    fd, path = tempfile.mkstemp(prefix="upload-", dir=dirpath)
    ok = False
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(rest[:size])
            left = size - len(rest[:size])
            while left:
                chunk = sock.recv(min(left, 1 << 16))
                if not chunk:
                    raise Bad("bad_value", "upload incomplete")
                f.write(chunk)
                left -= len(chunk)
        ok = True
        return path
    finally:
        if not ok:
            os.unlink(path)


def _service(req):
    """Сервис запроса: из закрытого списка и установленный."""
    from . import services
    from .proto import PROTOS
    p = PROTOS.get(req.get("svc")) if isinstance(req.get("svc"), str) else None
    if not p or not services.installed(p):
        raise Bad("no_service")
    return p


def handle(ctx, sock):
    package = ctx.proto.package
    sock.settimeout(15)
    if not _peer_ok(sock, package):
        return
    try:
        line, rest = _read_line(sock, MAX_HEADER)
        try:
            req = json.loads(line or b"{}")
        except ValueError:
            raise Bad("bad_request") from None
        if not isinstance(req, dict):
            raise Bad("bad_request")
        op, args = req.get("op"), req.get("args") or {}
        lang = req.get("lang") if req.get("lang") in ("ru", "en") else "en"
        if not isinstance(args, dict):
            raise Bad("bad_request")
        jobs = Jobs(package)
        if op in PANEL_OPS:
            code, data = run_cli(package, lang, PANEL_OPS[op](args))
            _send(sock, code, _clean(op, data))
            return
        if op == "job.get":
            jid = args.get("id")
            j = jobs.get(jid) if isinstance(jid, str) and JOB_ID.fullmatch(jid) else None
            _send(sock, 200 if j else 404, j or {"error": "not_found"})
            return
        proto = _service(req)                   # остальное — операции сервиса
        svc = proto.package
        if op == "overview":
            code, data = run_cli(svc, "en", ["_snapshot"])
            if code == 200:
                j = jobs.current()
                data["busy"] = {"op": j["op"], "since": j["started"], "id": j["id"]} if j else None
                data["now"] = int(time.time())      # время сервера: «давность» рукопожатий без учёта часов браузера
            _send(sock, code, _clean(op, data))
        elif op in OPS:
            code, data = run_cli(svc, lang, OPS[op](args, proto))
            _send(sock, code, _clean(op, data))
        elif op == "outbound.add":
            if not proto.cascade:
                raise Bad("not_found")
            name, conf = _name(args.get("name")), args.get("conf")
            if not isinstance(conf, str) or not conf.strip() or len(conf) > MAX_CONF:
                raise Bad("bad_value", "conf")
            with tempfile.TemporaryDirectory() as tmp:          # каталог 0700: ключ outbound'а не виден другим
                f = os.path.join(tmp, "outbound.conf")
                with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
                    fh.write(conf)
                code, data = run_cli(svc, lang, ["outbound", "add", name, "--conf", f])
            _send(sock, code, _clean(op, data))
        elif op == "backup":
            with tempfile.TemporaryDirectory() as tmp:
                f = os.path.join(tmp, "backup.tar.gz")
                code, data = run_cli(svc, lang, ["backup", f])
                if code != 200 or not os.path.isfile(f):
                    _send(sock, code if code != 200 else 500, _clean(op, data))
                    return
                with open(f, "rb") as fh:
                    _send(sock, 200, {"ok": True}, fh.read())
        elif op == "job.start":
            jop = _enum(args.get("op"), JOB_OPS)
            upload = None
            if jop == "engine":
                if not proto.bundled_bins:
                    raise Bad("not_found")
                argv = ["engine", _enum(args.get("target"), ENGINES), "-y"]
            elif jop == "restore":
                size = req.get("size")
                if not isinstance(size, int) or not 0 < size <= MAX_UPLOAD:
                    raise Bad("bad_value", "size")
                if jobs.current():              # не принимать архив, если всё равно откажем
                    raise Bad("job_running")
                upload = _receive_upload(sock, rest, size, os.path.dirname(jobs.dir))
                argv = ["restore", "{upload}", "-y"]
            else:
                argv = [jop]
            code, data = jobs.start(jop, argv, lang, upload, prog=_prog(svc))
            if upload and code != 202 and os.path.exists(upload):
                os.unlink(upload)
            _send(sock, code, data)
        else:
            raise Bad("not_found")
    except Bad as e:
        _send(sock, 404 if e.key in ("not_found", "no_service") else 409 if e.key == "job_running" else 400,
              {"error": e.key, "message": e.message})
    except (OSError, socket.timeout):
        pass


def serve(ctx):
    """Точка входа службы: соединение — дескриптор 0 (systemd Accept=yes, StandardInput=socket)."""
    try:
        sock = socket.socket(fileno=0)
    except OSError:
        print("_helper: run by systemd socket activation", file=sys.stderr)
        sys.exit(2)
    try:
        handle(ctx, sock)
    finally:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


# ---------- клиент (на стороне панели) ----------
def call(package, op, args=None, lang="en", body=None, timeout=CLI_TIMEOUT + 15, svc=None):
    """Запрос помощнику (svc — сервис для его операций). Возвращает (status, data, bytes|None)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(socket_path(package))
        req = {"op": op, "args": args or {}, "lang": lang, **({"svc": svc} if svc else {})}
        if body is not None:
            req["size"] = body if isinstance(body, int) else len(body)
        s.sendall(json.dumps(req).encode() + b"\n")
        if isinstance(body, (bytes, bytearray)):
            s.sendall(body)
        return _read_reply(s)
    except (OSError, ValueError, KeyError, Bad):
        return 503, {"error": "helper", "message": "privileged helper is not available"}, None
    finally:
        s.close()


def call_stream(package, op, args, lang, size, reader, timeout=600, svc=None):
    """Запрос с телом, которое читается частями из reader (загрузка архива) — без копии в памяти."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(socket_path(package))
        s.sendall(json.dumps({"op": op, "args": args, "lang": lang, "size": size, "svc": svc}).encode() + b"\n")
        left = size
        while left:
            chunk = reader(min(left, 1 << 16))
            if not chunk:
                raise ValueError("short body")
            s.sendall(chunk)
            left -= len(chunk)
        return _read_reply(s)
    except (OSError, ValueError, KeyError, Bad):
        return 503, {"error": "helper", "message": "privileged helper is not available"}, None
    finally:
        s.close()


def _read_reply(s):
    line, rest = _read_line(s, 8 << 20)
    head = json.loads(line)
    body = None
    if "size" in head:
        size = int(head["size"])
        chunks, got = [rest], len(rest)
        while got < size:
            chunk = s.recv(min(size - got, 1 << 16))
            if not chunk:
                raise ValueError("short reply")
            chunks.append(chunk)
            got += len(chunk)
        body = b"".join(chunks)[:size]
    return int(head["status"]), head.get("data") or {}, body
