"""Web panel helper (internal command _helper): the only way the panel changes anything.

The panel (package awg-manager-panel) manages the installed services (awg-manager, wg-manager): service ops
carry "svc" (awg|wg) and run that service's program; panel ops (access, update, service install/setup) run the
panel program. Services are checked against a closed list.

The panel runs as an unprivileged user and asks the helper for anything needing root over the socket
/run/<package>-helper.sock (systemd: panel group, 0660, Accept=yes: one short root process per connection).
The helper reads one JSON line {"op", "args", "lang", "size"}, checks the op against a closed list and every
value with its own patterns (panel checks are only for convenience), and runs the program with --json and an
argument list, no shell. Values never start with "-", so none can become an option. The reply is a JSON line
{"status", "data"}, followed by raw bytes for files (backup).

Long ops (restart, stop, engine, restore) run as jobs through systemd-run so a VPN restart cannot kill them;
one job at a time (atomically created lock file).
"""

import contextlib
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
from http import HTTPStatus

from . import limits
from .util import atomic_write

NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,31}")      # stricter than the CLI: no leading dash or dot
MONTH = re.compile(r"[0-9]{4}-[0-9]{2}")
VALUE = re.compile(r"[\x21-\x7e]{1,200}")                    # setting value: printable, no spaces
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
MAX_REPLY = 8 << 20
MAX_NAMES = 1000                    # clients in one route.set
CHUNK = 64 << 10
CLI_TIMEOUT = 150
CONN_TIMEOUT = 15                   # helper side: seconds to receive a request
UPLOAD_TIMEOUT = 600                # panel side: seconds for a streamed upload
JOB_KEEP = 3600                     # finished jobs are kept this many seconds
JOB_GRACE = 5                       # a job without a live unit after this many seconds is lost
OUTPUT_TAIL = 2000                  # chars of non-JSON command output returned
UNAVAILABLE = {"error": "helper", "message": "privileged helper is not available"}
JOB_TAIL = 500                      # chars of non-JSON job output returned


class Bad(Exception):
    """Bad request: answered with 400 and the error key."""

    def __init__(self, key, message=""):
        super().__init__(key)
        self.key, self.message = key, message


def socket_path(package) -> str:
    return f"/run/{package}-helper.sock"


# ---------- value checks ----------
def _name(v, what="bad_name"):
    v = v if isinstance(v, str) else ""
    if not NAME.fullmatch(v):
        raise Bad(what)
    return v


def _country(v):
    """Two-letter country code or auto."""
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


# ---------- ops: name → command arguments ----------
def _client_add(a, proto):
    argv = ["add", _name(a.get("name"))]
    if isinstance(a.get("dns"), str):           # "8.8.8.8, 1.1.1.1": spaces are fine, as in the terminal
        a = {**a, "dns": re.sub(r"\s+", "", a["dns"]).strip(",")}
    ip, dns = _opt(a, "ip", IPV4, "ip"), _opt(a, "dns", DNS, "dns")
    if ip:
        argv += ["--ip", ip]
    if dns:
        argv += ["--dns", dns]
    ka = a.get("keepalive")
    if ka not in (None, ""):
        if not isinstance(ka, int) or isinstance(ka, bool) or not 0 <= ka <= limits.KEEPALIVE_MAX:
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
    if not isinstance(names, list) or not 1 <= len(names) <= MAX_NAMES:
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
    if isinstance(value, str) and key in ("default_dns", "probe_targets"):     # lists: drop spaces after commas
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


def _cascade_only(build):
    """Op of the cascade (awg-manager only); build(args) → argv."""
    def op(a, proto):
        if not proto.cascade:
            raise Bad("not_found")
        return build(a)
    return op


OPS = {
    # read
    "status": lambda a, p: ["status"],
    "list": lambda a, p: ["list"],
    "config.list": lambda a, p: ["config", "list"],
    "outbound.list": _cascade_only(lambda a: ["outbound", "list"]),
    "cascade.show": _cascade_only(lambda a: ["cascade"]),
    "balancer.show": _cascade_only(lambda a: ["balancer"]),
    "stats": _stats,
    "client.show": lambda a, p: ["show", _name(a.get("name"))],
    # change
    "client.add": _client_add,
    "client.remove": lambda a, p: ["remove", _name(a.get("name")), "-y"],
    "client.rename": lambda a, p: ["rename", _name(a.get("name")), _name(a.get("new"))],
    "client.reissue": lambda a, p: ["reissue", _name(a.get("name"))],
    "route.set": _route_set,
    "outbound.remove": _cascade_only(lambda a: ["outbound", "remove", _name(a.get("name")), "-y"]),
    "outbound.rename": _cascade_only(lambda a: ["outbound", "rename", _name(a.get("name")), _name(a.get("new"))]),
    "outbound.geo": _cascade_only(lambda a: ["outbound", "geo", _name(a.get("name")), _country(a.get("country"))]),
    "cascade.set": _cascade_set,
    "balancer.set": _cascade_only(lambda a: ["balancer", _enum(a.get("mode"), MODES)]),
    "config.set": _config_set,
    "collect": lambda a, p: ["collect", "--force"],
}

# panel ops, run by the panel program (awg-manager-panel)
PANEL_OPS = {
    "web.allow": _web_allow,
    "web.set": _web_set,
    "web.confirm": lambda a: ["confirm"],
    "web.rollback": lambda a: ["rollback"],                 # the command itself checks the trial has expired
    "update.show": lambda a: ["update"],
    "update.check": lambda a: ["update", "check"],
    "update.install": lambda a: ["update", "install"],      # download, verify, start the install
    "services": lambda a: ["services"],
    "service.suggest": lambda a: ["services", _svc_name(a.get("service"))],
    "service.install": lambda a: ["install", _svc_name(a.get("service"))],
    "service.remove": lambda a: ["remove", _svc_name(a.get("service")), "-y"],
    "service.setup": lambda a: _service_setup(a),  # noqa: PLW0108 - defined below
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


# replies of these ops hold client private keys: the helper returns them only inside a config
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
        data.pop("config", None)            # the config only on explicit request (show, QR, file)
    return data


# ---------- running commands ----------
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
                           timeout=timeout, stdin=subprocess.DEVNULL, check=False,
                           env={**os.environ, limits.ACTION_SOURCE_ENV: "panel"})
    except subprocess.TimeoutExpired:
        return 504, {"error": "timeout", "message": "command timed out"}
    data = _parse(r.stdout) or _parse(r.stderr)
    if data is None:                        # commands without JSON: result by exit code
        text = (r.stdout + r.stderr).strip()[-OUTPUT_TAIL:]
        data = {"ok": True, "message": text} if r.returncode == 0 else {"error": "failed", "message": text}
    if "error" in data or r.returncode != 0:
        data.setdefault("error", "failed")
        return HTTPStatus.BAD_REQUEST, data
    return HTTPStatus.OK, data


# ---------- jobs ----------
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
            if time.time() - meta["started"] > JOB_GRACE and not _unit_alive(meta["unit"]):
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
        data = _clean("job", _parse(out) or _parse(err) or {"message": (out + err).strip()[-JOB_TAIL:]})
        meta["finished"] = int(os.path.getmtime(rc_file))
        if rc == 0 and "error" not in data:
            return {**meta, "state": "done", "result": data}
        data.setdefault("error", "failed")
        return {**meta, "state": "failed", "error": data}

    def current(self):
        """The running job or None; the lock of a finished (or lost) job is removed."""
        try:
            with open(self.lock) as f:
                jid = f.read().strip()
        except OSError:
            return None
        j = self.get(jid) if JOB_ID.fullmatch(jid) else None
        if j and j["state"] == "running":
            return j
        with contextlib.suppress(OSError):
            os.unlink(self.lock)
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
        self.current()                          # drop the lock of a finished job
        jid = secrets.token_hex(6)
        try:
            fd = os.open(self.lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return HTTPStatus.CONFLICT, {"error": "job_running", "message": "another operation is in progress"}
        with os.fdopen(fd, "w") as f:
            f.write(jid)
        d = self.path(jid)
        os.makedirs(d, mode=0o700)
        if upload is not None:
            os.rename(upload, os.path.join(d, "upload"))
            argv = [os.path.join(d, "upload") if x == "{upload}" else x for x in argv]
        unit = f"{self.package}-job-{jid}"
        cmd = [prog or _prog(self.package), "--json", "--lang", lang, *argv]
        # the result is written atomically; an uploaded archive is deleted right after the job
        script = 'cd "$1"; shift; "$@" >out 2>err; echo $? >rc.tmp; rm -f upload; mv rc.tmp rc'
        meta = {"id": jid, "op": op, "started": int(time.time()), "unit": unit,
                "service": os.path.basename(prog) if prog else self.package}
        atomic_write(os.path.join(d, "meta.json"), json.dumps(meta))
        base = ["/bin/sh", "-c", script, "job", d, *cmd]
        if shutil.which("systemd-run") and os.path.isdir("/run/systemd/system"):
            subprocess.run(["systemd-run", "--quiet", "--collect", f"--unit={unit}", *base], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:                                   # no systemd: a separate session
            subprocess.Popen(base, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return HTTPStatus.ACCEPTED, {"id": jid, "op": op}


def _unit_alive(unit) -> bool:
    if not shutil.which("systemctl"):
        return True
    return subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False).returncode == 0


# ---------- connection ----------
def _peer_ok(sock, package) -> bool:
    """The peer is root or the panel user (socket permissions ensure it; this is a second check)."""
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
        chunk = sock.recv(CHUNK)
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
                chunk = sock.recv(min(left, CHUNK))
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
    """The request's service: from the closed list and installed."""
    from . import services
    from .proto import PROTOS
    p = PROTOS.get(req.get("svc")) if isinstance(req.get("svc"), str) else None
    if not p or not services.installed(p):
        raise Bad("no_service")
    return p


def handle(ctx, sock):
    package = ctx.proto.package
    sock.settimeout(CONN_TIMEOUT)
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
            _send(sock, HTTPStatus.OK if j else HTTPStatus.NOT_FOUND, j or {"error": "not_found"})
            return
        proto = _service(req)                   # the rest are service ops
        svc = proto.package
        if op == "overview":
            code, data = run_cli(svc, "en", ["_snapshot"])
            if code == HTTPStatus.OK:
                j = jobs.current()
                data["busy"] = {"op": j["op"], "since": j["started"], "id": j["id"]} if j else None
                data["now"] = int(time.time())      # server time: handshake age independent of the browser clock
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
            with tempfile.TemporaryDirectory() as tmp:          # 0700 dir: the outbound key stays private
                f = os.path.join(tmp, "outbound.conf")
                with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
                    fh.write(conf)
                code, data = run_cli(svc, lang, ["outbound", "add", name, "--conf", f])
            _send(sock, code, _clean(op, data))
        elif op == "backup":
            with tempfile.TemporaryDirectory() as tmp:
                f = os.path.join(tmp, "backup.tar.gz")
                code, data = run_cli(svc, lang, ["backup", f])
                if code != HTTPStatus.OK or not os.path.isfile(f):
                    _send(sock, code if code != HTTPStatus.OK else HTTPStatus.INTERNAL_SERVER_ERROR, _clean(op, data))
                    return
                with open(f, "rb") as fh:
                    _send(sock, HTTPStatus.OK, {"ok": True}, fh.read())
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
                if jobs.current():              # do not accept an archive that would be refused anyway
                    raise Bad("job_running")
                upload = _receive_upload(sock, rest, size, os.path.dirname(jobs.dir))
                argv = ["restore", "{upload}", "-y"]
            else:
                argv = [jop]
            code, data = jobs.start(jop, argv, lang, upload, prog=_prog(svc))
            if upload and code != HTTPStatus.ACCEPTED and os.path.exists(upload):
                os.unlink(upload)
            _send(sock, code, data)
        else:
            raise Bad("not_found")
    except Bad as e:
        status = (HTTPStatus.NOT_FOUND if e.key in ("not_found", "no_service")
                  else HTTPStatus.CONFLICT if e.key == "job_running" else HTTPStatus.BAD_REQUEST)
        _send(sock, status,
              {"error": e.key, "message": e.message})
    except (TimeoutError, OSError):
        pass


def serve(ctx):
    """Unit entry point: the connection is fd 0 (systemd Accept=yes, StandardInput=socket)."""
    try:
        sock = socket.socket(fileno=0)
    except OSError:
        print("_helper: run by systemd socket activation", file=sys.stderr)
        sys.exit(2)
    try:
        handle(ctx, sock)
    finally:
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)


# ---------- client (panel side) ----------
def call(package, op, args=None, lang="en", body=None, timeout=CLI_TIMEOUT + 15, svc=None):
    """Request to the helper (svc: service of service ops). → (status, data, bytes|None)."""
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
        return HTTPStatus.SERVICE_UNAVAILABLE, dict(UNAVAILABLE), None
    finally:
        s.close()


def call_stream(package, op, args, lang, size, reader, timeout=UPLOAD_TIMEOUT, svc=None):
    """Request whose body is read in chunks from reader (archive upload), never held in memory."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(socket_path(package))
        s.sendall(json.dumps({"op": op, "args": args, "lang": lang, "size": size, "svc": svc}).encode() + b"\n")
        left = size
        while left:
            chunk = reader(min(left, CHUNK))
            if not chunk:
                raise ValueError("short body")
            s.sendall(chunk)
            left -= len(chunk)
        return _read_reply(s)
    except (OSError, ValueError, KeyError, Bad):
        return HTTPStatus.SERVICE_UNAVAILABLE, dict(UNAVAILABLE), None
    finally:
        s.close()


def _read_reply(s):
    line, rest = _read_line(s, MAX_REPLY)
    head = json.loads(line)
    body = None
    if "size" in head:
        size = int(head["size"])
        chunks, got = [rest], len(rest)
        while got < size:
            chunk = s.recv(min(size - got, CHUNK))
            if not chunk:
                raise ValueError("short reply")
            chunks.append(chunk)
            got += len(chunk)
        body = b"".join(chunks)[:size]
    return int(head["status"]), head.get("data") or {}, body
