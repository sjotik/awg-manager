"""Web panel (internal command _web, unit <package>-web): the UI from web/ and the API.

The panel runs as the unprivileged user <package>-web; anything needing root goes to the helper (helper.py)
over a socket, and the helper validates every op itself. Breaking into the panel does not give root.

Settings: panel/web.conf (written by root via the CLI, read-only here): mode local | public, address, port,
secret path, host names, TLS; cert and key are copied to panel/cert. Login: user and password
(panel/state/auth.json, PBKDF2); the generation "gen" changes on every change, terminal included, which
invalidates all older sessions at once.

Hardening: answers only inside the secret path (404 elsewhere) and only for allowed Host names; TLS handshake in
the worker thread with a timeout; read timeout; connection limits overall and per address; request body up to
PRE_AUTH_BODY before login and AUTH_BODY after (restore archives stream to the helper). Failed logins are limited
per address, per subnet and overall, counted before the password check; a browser that logged in before
(device cookie) bypasses the shared limits so brute force cannot lock the admin out. Session cookie HttpOnly,
SameSite=Strict (Secure and __Host- with HTTPS); changes need a CSRF token and a matching Origin. Logins and
actions are logged to journald with control characters escaped.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import __version__, helper, limits
from .helper import MONTH, NAME
from .proto import PROTOS
from .util import atomic_write, read_kv

USER = re.compile(limits.USER_PATTERN)
SECRET_PATH = re.compile(r"[A-Za-z0-9_-]{16,64}")
CONTENT_LENGTH = re.compile(r"[0-9]{1,9}")
ITERATIONS = 600_000
PRE_AUTH_BODY, AUTH_BODY, MAX_UPLOAD = 4 << 10, 64 << 10, helper.MAX_UPLOAD
READ_TIMEOUT, TLS_TIMEOUT = 15, 10
MAX_CONN, MAX_CONN_IP = 64, 12
HELPER_SLOTS = 4
SESSION_IDLE = {"local": 12 * 3600, "public": 3600}
SESSION_MAX = {"local": 7 * 86400, "public": 86400}
MAX_SESSIONS = 20
FAIL_WINDOW = 600
FAIL_IP, FAIL_NET, FAIL_GLOBAL = 5, 20, 60          # failures per window: per address, per network, overall
FAIL_NET_V4, FAIL_NET_V6 = 24, 64                   # network prefix for FAIL_NET
DEVICE_TTL = 180 * 86400
SNAPSHOT_TTL, STATS_TTL, SERVICES_TTL = 2, 10, 5      # cache seconds (stats are live for the current month)
TRIAL_POLL, TRIAL_GRACE, TRIAL_RETRY = 30, 5, 60     # fallback trial rollback: poll, grace after expiry, retry
HASH_WAIT_DEVICE, HASH_WAIT = 5, 0.05                # seconds to wait for the password hasher
INFLIGHT_WAIT = 65                                   # seconds to wait for a shared helper call
QR_TIMEOUT, QR_MARGIN = 10, "2"
USER_FIELD, PASSWORD_FIELD = 64, 256                 # login fields are cut to this length
LOG_VALUE = 200                                      # chars of a logged value
LOG_TARGETS = 5                                      # names logged for a bulk route change
SALT_BYTES, TOKEN_BYTES, GEN_BYTES, DEVICE_KEY_BYTES = 16, 32, 8, 32
# form limits for the UI: the same ones the server checks
UI_LIMITS = {"user_min": limits.USER_MIN, "user_max": limits.USER_MAX, "password_min": limits.PASSWORD_MIN,
             "password_max": limits.PASSWORD_MAX, "port_min": limits.PANEL_PORT_MIN, "port_max": limits.PORT_MAX,
             "allow_max": limits.ALLOW_MAX, "trial_seconds": limits.TRIAL_SECONDS,
             "online_seconds": limits.ONLINE_SECONDS}
SERVICES = tuple(PROTOS)
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2"}
CSP = ("default-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
       "object-src 'none'; frame-ancestors 'none'; form-action 'self'")


# ---------- paths and credentials ----------
def panel_dir(ctx) -> str:
    return os.path.join(ctx.proto.root, "panel")


def conf_path(ctx) -> str:
    return os.path.join(panel_dir(ctx), "web.conf")


def state_dir(ctx) -> str:
    return os.path.join(panel_dir(ctx), "state")


def auth_path(ctx) -> str:
    return os.path.join(state_dir(ctx), "auth.json")


def _pbkdf2(password: str, salt: bytes, iterations=ITERATIONS) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations).hex()


def make_auth(user: str, password: str) -> dict:
    salt = secrets.token_bytes(SALT_BYTES)
    return {"user": user, "hash": f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${_pbkdf2(password, salt)}",
            "gen": secrets.token_hex(GEN_BYTES), "changed": int(time.time())}


def read_auth(ctx):
    try:
        with open(auth_path(ctx)) as f:
            a = json.load(f)
        return a if isinstance(a, dict) and a.get("user") and a.get("hash") and a.get("gen") else None
    except (OSError, ValueError):
        return None


def write_auth(ctx, auth: dict, owner=None):
    atomic_write(auth_path(ctx), json.dumps(auth) + "\n", 0o600, owner)


def verify(auth, user: str, password: str) -> bool:
    """Check user and password; the hash is always computed so timing does not reveal the user name."""
    try:
        _, it, salt, want = auth["hash"].split("$")
        got = _pbkdf2(password, bytes.fromhex(salt), int(it))
    except (KeyError, ValueError, TypeError):
        _pbkdf2(password, b"\0" * SALT_BYTES)
        return False
    ok_user = hmac.compare_digest(user.encode(), str(auth.get("user", "")).encode())
    return hmac.compare_digest(got, want) and ok_user


def _esc(v) -> str:
    """For the log: no control characters or spaces inside a value."""
    return "".join(c if c.isprintable() and c != " " else f"\\x{ord(c):02x}" for c in str(v))[:LOG_VALUE]


def audit(event, **kw):
    sys.stderr.write(event + "".join(f" {k}={_esc(v)}" for k, v in kw.items()) + "\n")
    sys.stderr.flush()


def _net(ip) -> str:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    prefix = FAIL_NET_V6 if isinstance(a, ipaddress.IPv6Address) else FAIL_NET_V4
    return str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))


# ---------- panel state ----------
class Panel:
    def __init__(self, ctx, conf):
        self.ctx, self.package = ctx, ctx.proto.package
        self.mode = conf.get("mode", "local")
        self.secure = conf.get("tls") == "on"
        self.prefix = "/" + conf["path"] + "/" if SECRET_PATH.fullmatch(conf.get("path", "")) else "/"
        port = conf.get("port", "")
        self.hosts = {h.strip().lower().strip("[]") for h in conf.get("hosts", "").split(",") if h.strip()}
        if self.mode == "local" or self.hosts:      # an empty list in public means any name: keep it open
            self.hosts |= set(limits.LOOPBACK_HOSTS)    # SSH tunnel access in any mode
        self.port = port
        self.cookie = "__Host-sid" if self.secure else "sid"
        self.static = os.path.realpath(os.path.join(ctx.proto.root, "web"))
        self.sessions, self.attempts = {}, []     # login attempts: [time, address, subnet, ok|None]
        self.lock = threading.Lock()
        self.setup_lock = threading.Lock()
        self.hashing = threading.BoundedSemaphore(1)
        self.slots = threading.BoundedSemaphore(HELPER_SLOTS)
        self.cache, self.cache_lock, self.inflight = {}, threading.Lock(), {}
        self.auth_mtime, self.auth = None, None
        self.conf, self.conf_mtime, self.allow = conf, None, []
        self.refresh_conf()
        self.device_key = self._device_key()

    # ----- web.conf: allow list and trial changes apply without a restart -----
    def refresh_conf(self):
        try:
            m = os.stat(conf_path(self.ctx)).st_mtime_ns
        except OSError:
            return
        if m == self.conf_mtime:
            return
        c = read_kv(conf_path(self.ctx))
        nets = []
        for item in c.get("allow", "").split(","):
            try:
                nets.append(ipaddress.ip_network(item.strip(), strict=False))
            except ValueError:
                continue
        with self.lock:
            self.conf, self.conf_mtime, self.allow = c, m, nets

    def allowed(self, ip) -> bool:
        """Address in the allow list (empty = any); loopback always (SSH tunnel)."""
        self.refresh_conf()
        try:
            a = ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            return False
        if getattr(a, "ipv4_mapped", None):
            a = a.ipv4_mapped
        return a.is_loopback or not self.allow or any(a in n for n in self.allow if n.version == a.version)

    def access_info(self, ip) -> dict:
        self.refresh_conf()
        c = self.conf
        until = int(c["trial_until"]) if c.get("trial_until", "").isdigit() else None
        return {"mode": c.get("mode"), "port": int(c["port"]) if c.get("port", "").isdigit() else None,
                "tls": c.get("tls") == "on", "hosts": [h for h in c.get("hosts", "").split(",") if h],
                "allow": [str(n) for n in self.allow], "client_ip": ip,
                "trial_until": until if until and until > time.time() else None, "now": int(time.time())}

    # ----- credentials: re-read whenever the file changes (e.g. from the terminal) -----
    def current_auth(self):
        try:
            m = os.stat(auth_path(self.ctx)).st_mtime_ns
        except OSError:
            return None
        with self.lock:
            if m != self.auth_mtime:
                self.auth, self.auth_mtime = read_auth(self.ctx), m
            return self.auth

    def _device_key(self) -> bytes:
        f = os.path.join(state_dir(self.ctx), "device.key")
        try:
            with open(f, "rb") as fh:
                k = fh.read()
            if len(k) >= DEVICE_KEY_BYTES:
                return k
        except OSError:
            pass
        k = secrets.token_bytes(DEVICE_KEY_BYTES)
        try:
            with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:
                fh.write(k)
        except OSError:
            pass
        return k

    def device_cookie(self) -> str:
        ts = str(int(time.time()))
        return ts + "." + hmac.new(self.device_key, b"dev:" + ts.encode(), hashlib.sha256).hexdigest()[:32]

    def known_device(self, value) -> bool:
        try:
            ts, sig = (value or "").split(".")
            want = hmac.new(self.device_key, b"dev:" + ts.encode(), hashlib.sha256).hexdigest()[:32]
            return hmac.compare_digest(sig, want) and time.time() - int(ts) < DEVICE_TTL
        except ValueError:
            return False

    # ----- helper -----
    def call(self, op, args=None, lang="en", svc=None):
        if not self.slots.acquire(blocking=False):
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": "busy", "message": "too many concurrent requests"}, None
        try:
            return helper.call(self.package, op, args, lang, svc=svc)
        finally:
            self.slots.release()

    def cached(self, key, ttl, fn):
        """fn() result no older than ttl; concurrent callers share one run."""
        while True:
            with self.cache_lock:
                hit = self.cache.get(key)
                if hit and time.time() - hit[0] < ttl:
                    return hit[1], hit[2]
                ev = self.inflight.get(key)
                if ev is None:
                    ev = self.inflight[key] = threading.Event()
                    break
            ev.wait(INFLIGHT_WAIT)
        try:
            code, data, _ = fn()
            if code == HTTPStatus.OK:
                with self.cache_lock:
                    self.cache[key] = (time.time(), code, data)
            return code, data
        finally:
            with self.cache_lock:
                self.inflight.pop(key, None)
            ev.set()

    def invalidate(self, key=None):
        with self.cache_lock:
            if key:
                self.cache.pop(key, None)
            else:
                self.cache.clear()

    # ----- sessions -----
    def new_session(self, gen) -> tuple:
        sid, csrf = secrets.token_urlsafe(TOKEN_BYTES), secrets.token_urlsafe(TOKEN_BYTES)
        now = time.time()
        with self.lock:
            if len(self.sessions) >= MAX_SESSIONS:
                oldest = min(self.sessions, key=lambda k: self.sessions[k]["seen"])
                del self.sessions[oldest]
            self.sessions[sid] = {"csrf": csrf, "seen": now, "born": now, "gen": gen}
        return sid, csrf

    def session(self, sid):
        auth = self.current_auth()
        with self.lock:
            s = self.sessions.get(sid or "")
            now = time.time()
            if (s and auth and s["gen"] == auth["gen"] and now - s["seen"] < SESSION_IDLE[self.mode]
                    and now - s["born"] < SESSION_MAX[self.mode]):
                s["seen"] = now
                return s
            self.sessions.pop(sid or "", None)
        return None

    def drop_sessions(self, keep=None):
        with self.lock:
            for sid in list(self.sessions):
                if sid != keep:
                    del self.sessions[sid]

    # ----- login throttling -----
    def reserve_attempt(self, ip, device_ok):
        """Count an attempt before the password check (parallel requests cannot bypass it); None = refused."""
        net = _net(ip)
        with self.lock:
            now = time.time()
            self.attempts = [a for a in self.attempts if now - a[0] < FAIL_WINDOW]
            fails = [a for a in self.attempts if a[3] is not True]      # failures and checks in progress
            if not device_ok and (sum(a[1] == ip for a in fails) >= FAIL_IP
                                  or sum(a[2] == net for a in fails) >= FAIL_NET or len(fails) >= FAIL_GLOBAL):
                return None
            rec = [now, ip, net, None]
            self.attempts.append(rec)
            return rec

    def finish_attempt(self, rec, ok):
        with self.lock:
            rec[3] = bool(ok)
            if ok:          # a successful login clears this address's failures
                self.attempts = [a for a in self.attempts if not (a[1] == rec[1] and a[3] is False)]


# ---------- HTTP ----------
class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, addr, handler_cls, panel, tls_ctx=None):
        self.panel, self.tls_ctx = panel, tls_ctx
        self.conns, self.per_ip, self.conn_lock = 0, {}, threading.Lock()
        self.address_family = socket.AF_INET6 if ":" in addr[0] else socket.AF_INET
        super().__init__(addr, handler_cls)

    def process_request(self, request, client_address):
        ip = client_address[0]
        if not self.panel.allowed(ip):          # not allowed: drop before TLS so the panel stays invisible
            self.shutdown_request(request)
            return
        with self.conn_lock:
            over = self.conns >= MAX_CONN or self.per_ip.get(ip, 0) >= MAX_CONN_IP
            if not over:
                self.conns += 1
                self.per_ip[ip] = self.per_ip.get(ip, 0) + 1
        if over:
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address):
        try:
            if self.tls_ctx is not None:        # handshake here, not in accept: a silent client blocks no one
                request.settimeout(TLS_TIMEOUT)
                try:
                    request = self.tls_ctx.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
                    request.do_handshake()
                except (OSError, ssl.SSLError):
                    self.shutdown_request(request)
                    return
            super().process_request_thread(request, client_address)
        finally:
            ip = client_address[0]
            with self.conn_lock:
                self.conns -= 1
                self.per_ip[ip] -= 1
                if self.per_ip[ip] <= 0:
                    del self.per_ip[ip]


def handler(panel):
    ctx = panel.ctx

    class H(BaseHTTPRequestHandler):
        timeout = READ_TIMEOUT
        server_version = sys_version = ""

        def log_message(self, fmt, *a):         # address, request, code; no bodies, cookies or secret path
            line = (fmt % a).replace(panel.prefix, "/<path>/") if panel.prefix != "/" else fmt % a
            sys.stderr.write(f"http ip={self.client_address[0]} {_esc(line).replace(chr(92) + 'x20', ' ')}\n")

        def send_response(self, code, message=None):     # no Server header
            self.log_request(code)
            self.send_response_only(code, message)
            self.send_header("Date", self.date_time_string())

        # ----- responses -----
        def _headers(self, code, ctype, length, extra=()):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("Connection", "close")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()

        def send_json(self, code, obj, extra=()):
            body = json.dumps(obj, ensure_ascii=False).encode()
            self._headers(code, "application/json; charset=utf-8", len(body), extra)
            self.wfile.write(body)

        def send_bytes(self, code, body, ctype, extra=()):
            self._headers(code, ctype, len(body), extra)
            self.wfile.write(body)

        def fail(self, code, key, message=""):
            self.send_json(code, {"error": key, "message": message})

        def not_found(self):                    # outside the secret path: a bare 404 with no panel traits
            self.send_response(HTTPStatus.NOT_FOUND)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()

        # ----- request -----
        def cookies(self):
            return SimpleCookie(self.headers.get("Cookie", ""))

        def cookie(self, name):
            c = self.cookies()
            return c[name].value if name in c else None

        def query(self, key, default=""):
            return parse_qs(urlsplit(self.path).query).get(key, [default])[0]

        def lang(self):
            q = self.query("lang")
            return q if q in ("ru", "en") else "en"

        def length(self, limit) -> int:
            if self.headers.get("Transfer-Encoding"):
                raise ValueError("chunked")
            raw = self.headers.get("Content-Length") or "0"
            if not CONTENT_LENGTH.fullmatch(raw) or int(raw) > limit:
                raise ValueError("length")
            return int(raw)

        def jbody(self, limit=AUTH_BODY) -> dict:
            n = self.length(limit)
            try:
                d = json.loads(self.rfile.read(n) or b"{}") if n else {}
                return d if isinstance(d, dict) else {}
            except ValueError:
                return {}

        def host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").strip().lower()
            if not host:
                return False
            if host.startswith("["):
                name, _, rest = host[1:].partition("]")
                port = rest[1:] if rest.startswith(":") else ""
            else:
                name, _, port = host.partition(":")
            # loopback names: any port, an SSH tunnel may use another local port
            if port and port != panel.port and name not in limits.LOOPBACK_HOSTS:
                return False
            return not panel.hosts or name in panel.hosts

        def same_origin(self) -> bool:
            site = self.headers.get("Sec-Fetch-Site")
            if site and site not in ("same-origin", "none"):
                return False
            origin = self.headers.get("Origin")
            return not origin or urlsplit(origin).netloc.lower() == (self.headers.get("Host") or "").lower()

        def authed(self, write):
            s = panel.session(self.cookie(panel.cookie))
            if not s:
                self.fail(HTTPStatus.UNAUTHORIZED, "auth")
                return None
            if write and (not hmac.compare_digest(self.headers.get("X-CSRF-Token", ""), s["csrf"])
                          or not self.same_origin()):
                self.fail(HTTPStatus.FORBIDDEN, "csrf")
                return None
            return s

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def do_PUT(self):
            self.route("PUT")

        def do_DELETE(self):
            self.route("DELETE")

        def do_HEAD(self):
            self.not_found()

        def route(self, method):
            self.close_connection = True
            try:
                if not self.host_ok():
                    self.send_response(HTTPStatus.MISDIRECTED_REQUEST)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                path = urlsplit(self.path).path
                if path + "/" == panel.prefix:
                    self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                    self.send_header("Location", panel.prefix)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if not path.startswith(panel.prefix):
                    self.not_found()
                    return
                rel = path[len(panel.prefix):]
                if rel.startswith("api/"):
                    self.api(method, rel[4:].rstrip("/"))
                elif method == "GET":
                    self.static(rel)
                else:
                    self.not_found()
            except ValueError:
                self.fail(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "too_large")
            except (TimeoutError, BrokenPipeError, ConnectionResetError):
                pass

        def static(self, rel):
            rel = rel or "index.html"
            f = os.path.realpath(os.path.join(panel.static, rel))
            if not f.startswith(panel.static + os.sep) or not os.path.isfile(f):
                self.not_found()
                return
            with open(f, "rb") as fh:
                data = fh.read()
            self.send_bytes(HTTPStatus.OK, data, TYPES.get(os.path.splitext(f)[1], "application/octet-stream"))

        def reply(self, code, data, invalidate=False):
            if invalidate:
                panel.invalidate()
            self.send_json(code, data)

        def svc(self):
            """Request service: the X-Service header, or ?svc= for file links (QR, config) the browser opens
            directly; the helper checks that it is installed."""
            v = self.headers.get("X-Service", "") or (self.query("svc") if self.command == "GET" else "")
            return v if v in SERVICES else None

        def call(self, op, args=None, lang=None):
            return panel.call(op, args, lang or self.lang(), svc=self.svc())

        def act(self, s, op, args=None, target="", invalidate=True, svc=True):
            code, data, _ = panel.call(op, args, self.lang(), svc=self.svc() if svc else None)
            audit("action", op=op, svc=self.svc() if svc else "-", target=target or "-", ip=self.client_address[0],
                  sid=s["tag"], result="ok" if code == HTTPStatus.OK else data.get("error", code))
            self.reply(code, data, invalidate)
            return code, data

        def cookie_header(self, name, value, max_age=None):
            path = "/" if self.secure_cookie(name) else panel.prefix
            flags = "; Secure" if panel.secure else ""
            age = f"; Max-Age={max_age}" if max_age is not None else ""
            return ("Set-Cookie", f"{name}={value}; Path={path}; HttpOnly; SameSite=Strict{flags}{age}")

        def secure_cookie(self, name):
            return name.startswith("__Host-")

        # ----- API -----
        def api(self, method, p):
            ip = self.client_address[0]
            if p == "session" and method == "GET":
                s = panel.session(self.cookie(panel.cookie))
                # the package name is for the login page logo, seen only by those who know the secret path
                info = {"authenticated": bool(s), "package": ctx.proto.package}
                if not s and not panel.current_auth():
                    info.update(setup=True, limits=UI_LIMITS)   # first visit: the user sets login and password
                if s:
                    auth = panel.current_auth() or {}
                    code, data = panel.cached("services", SERVICES_TTL, lambda: panel.call("services"))
                    info.update(csrf=s["csrf"], client_ip=ip, limits=UI_LIMITS, user=auth.get("user"),
                                mode=panel.mode, version=__version__,
                                services=data.get("services", []) if code == HTTPStatus.OK else [])
                self.send_json(HTTPStatus.OK, info)
                return
            if p == "setup" and method == "POST":
                self.first_setup(ip)
                return
            if p == "login" and method == "POST":
                if not self.same_origin():
                    self.fail(HTTPStatus.FORBIDDEN, "csrf")
                    return
                d = self.jbody(PRE_AUTH_BODY)
                device_ok = panel.known_device(self.cookie("dev"))
                rec = panel.reserve_attempt(ip, device_ok)
                if rec is None:
                    audit("auth", result="throttled", ip=ip)
                    self.fail(HTTPStatus.TOO_MANY_REQUESTS, "too_many_attempts")
                    return
                # one hash at a time; without the device cookie do not queue
                if not panel.hashing.acquire(timeout=HASH_WAIT_DEVICE if device_ok else HASH_WAIT):
                    panel.finish_attempt(rec, False)
                    self.fail(HTTPStatus.TOO_MANY_REQUESTS, "too_many_attempts")
                    return
                try:
                    auth = panel.current_auth()
                    user, pw = str(d.get("user", ""))[:USER_FIELD], str(d.get("password", ""))[:PASSWORD_FIELD]
                    ok = bool(auth) and verify(auth, user, pw)
                finally:
                    panel.hashing.release()
                panel.finish_attempt(rec, ok)
                audit("auth", result="ok" if ok else "fail", user=user, ip=ip, device="yes" if device_ok else "no")
                if not ok:
                    self.fail(HTTPStatus.UNAUTHORIZED, "bad_credentials")
                    return
                sid, csrf = panel.new_session(auth["gen"])
                self.send_json(HTTPStatus.OK, {"ok": True, "csrf": csrf},
                               [self.cookie_header(panel.cookie, sid),
                                self.cookie_header("dev", panel.device_cookie(), DEVICE_TTL)])
                return
            if method != "GET":
                self.length(MAX_UPLOAD if p == "jobs" else AUTH_BODY)    # size check before the session check
            s = self.authed(write=method != "GET")
            if not s:
                return
            s.setdefault("tag", hashlib.sha256(self.cookie(panel.cookie).encode()).hexdigest()[:8])
            if p == "logout" and method == "POST":
                with panel.lock:
                    panel.sessions.pop(self.cookie(panel.cookie) or "", None)
                audit("logout", ip=ip, sid=s["tag"])
                self.send_json(HTTPStatus.OK, {"ok": True}, [self.cookie_header(panel.cookie, "", 0)])
                return
            if p == "credentials" and method == "POST":
                self.credentials(s)
                return
            if p.startswith("access"):
                self.access(s, method, p)
                return
            if p == "update" and method == "GET":
                self.reply(*panel.call("update.show", None, self.lang())[:2])
                return
            if p in ("update/check", "update/install") and method == "POST":
                self.jbody()
                self.act(s, p.replace("/", "."), {}, "-", invalidate=False, svc=False)
                return
            if p == "services" or p.startswith("services/"):
                self.services(s, method, p)
                return
            self.commands(s, method, p)

        # ----- services: list, install from a release, initial setup -----
        def services(self, s, method, p):
            m = re.fullmatch(rf"services/({'|'.join(SERVICES)})/(suggest|install|setup|remove)", p)
            if method == "GET" and p == "services":
                panel.invalidate("services")
                code, data = panel.cached("services", SERVICES_TTL, lambda: panel.call("services"))
                self.reply(code, data)
            elif m and method == "GET" and m.group(2) == "suggest":
                self.reply(*panel.call("service.suggest", {"service": m.group(1)}, self.lang())[:2])
            elif m and method == "POST" and m.group(2) == "install":
                self.jbody()
                self.act(s, "service.install", {"service": m.group(1)}, m.group(1), svc=False)
            elif m and method == "POST" and m.group(2) == "remove":    # purge: keys and clients go too
                if self.password_ok(s, self.jbody().get("password", ""), "service.remove"):
                    self.act(s, "service.remove", {"service": m.group(1)}, m.group(1), svc=False)
            elif m and method == "POST" and m.group(2) == "setup":
                d = self.jbody()
                self.act(s, "service.setup", {"service": m.group(1), **{k: d.get(k) for k in
                         ("subnet", "port", "iface", "endpoint", "dns")}}, m.group(1), svc=False)
            else:
                self.fail(HTTPStatus.NOT_FOUND, "not_found")

        # ----- panel access: mode and port (trial with rollback), allow list -----
        def access(self, s, method, p):
            ip = self.client_address[0]
            if method == "GET" and p == "access":
                self.send_json(HTTPStatus.OK, {"access": panel.access_info(ip)})
                return
            if method != "POST":
                self.not_found()
                return
            d = self.jbody()
            if p == "access/allow":
                items = d.get("allow")
                if not isinstance(items, list) or not all(isinstance(x, str) for x in items):
                    self.fail(HTTPStatus.BAD_REQUEST, "bad_value")
                    return
                nets = []
                for x in items:
                    try:
                        nets.append(ipaddress.ip_network(x.strip(), strict=False))
                    except ValueError:
                        self.fail(HTTPStatus.BAD_REQUEST, "web_bad_allow", x[:LOG_VALUE])
                        return
                me = ipaddress.ip_address(ip.split("%")[0])
                me = getattr(me, "ipv4_mapped", None) or me
                if nets and not me.is_loopback and not any(me in n for n in nets if n.version == me.version):
                    self.fail(HTTPStatus.BAD_REQUEST, "allow_locks_you_out", ip)   # never lock yourself out
                    return
                self.act(s, "web.allow", {"allow": [str(n) for n in nets]}, ",".join(map(str, nets)) or "-",
                         invalidate=False, svc=False)
            elif p == "access/mode":
                self.act(s, "web.set", {"mode": d.get("mode"), "port": d.get("port")},
                         f"{d.get('mode')}:{d.get('port')}", invalidate=False, svc=False)
            elif p == "access/confirm":
                self.act(s, "web.confirm", {}, "-", invalidate=False, svc=False)
            else:
                self.not_found()

        def first_setup(self, ip):
            """First visit: whoever opened the secret path sets login and password, only while none exist."""
            if not self.same_origin():
                self.fail(HTTPStatus.FORBIDDEN, "csrf")
                return
            if panel.current_auth():                # claimed already: answer before any hashing
                audit("setup", result="exists", ip=ip)
                self.fail(HTTPStatus.CONFLICT, "already_set")
                return
            d = self.jbody(PRE_AUTH_BODY)
            user, pw = str(d.get("user", "")).strip(), str(d.get("password", ""))
            if not USER.fullmatch(user):
                self.fail(HTTPStatus.BAD_REQUEST, "bad_user")
                return
            if not limits.PASSWORD_MIN <= len(pw) <= limits.PASSWORD_MAX:
                self.fail(HTTPStatus.BAD_REQUEST, "weak_password")
                return
            if not panel.hashing.acquire(timeout=HASH_WAIT):     # one hash at a time, no queue
                self.fail(HTTPStatus.TOO_MANY_REQUESTS, "too_many_attempts")
                return
            try:
                auth = make_auth(user, pw)
            finally:
                panel.hashing.release()
            with panel.setup_lock:              # of two concurrent requests only the first one wins
                if panel.current_auth():
                    audit("setup", result="exists", ip=ip)
                    self.fail(HTTPStatus.CONFLICT, "already_set")
                    return
                write_auth(ctx, auth)
                panel.current_auth()
            audit("setup", result="ok", user=user, ip=ip)
            sid, csrf = panel.new_session(auth["gen"])
            self.send_json(HTTPStatus.OK, {"ok": True, "csrf": csrf},
                           [self.cookie_header(panel.cookie, sid),
                            self.cookie_header("dev", panel.device_cookie(), DEVICE_TTL)])

        def password_ok(self, s, password, op) -> bool:
            """Re-check the current password before a sensitive change; answers 403/429 itself."""
            ip = self.client_address[0]
            rec = panel.reserve_attempt(ip, True)
            if rec is None:
                audit(op, result="throttled", ip=ip, sid=s["tag"])
                self.fail(HTTPStatus.TOO_MANY_REQUESTS, "too_many_attempts")
                return False
            auth = panel.current_auth()
            with panel.hashing:
                ok = bool(auth) and verify(auth, auth["user"], str(password)[:PASSWORD_FIELD])
            panel.finish_attempt(rec, ok)
            if not ok:
                audit(op, result="bad_password", ip=ip, sid=s["tag"])
                self.fail(HTTPStatus.FORBIDDEN, "bad_password")
            return ok

        def credentials(self, s):
            """Change login and password: needs the current password; other sessions end."""
            d = self.jbody()
            user, new = str(d.get("user", "")), str(d.get("new", ""))
            if not self.password_ok(s, d.get("old", ""), "credentials"):
                return
            auth = panel.current_auth()
            if not USER.fullmatch(user):
                self.fail(HTTPStatus.BAD_REQUEST, "bad_user")
                return
            if new and not limits.PASSWORD_MIN <= len(new) <= limits.PASSWORD_MAX:
                self.fail(HTTPStatus.BAD_REQUEST, "weak_password")
                return
            fresh = make_auth(user, new) if new else {**auth, "user": user, "gen": secrets.token_hex(GEN_BYTES),
                                                       "changed": int(time.time())}
            write_auth(ctx, fresh)
            panel.current_auth()
            with panel.lock:
                s["gen"] = fresh["gen"]
            panel.drop_sessions(keep=self.cookie(panel.cookie))
            audit("credentials", result="ok", user=user, ip=self.client_address[0], sid=s["tag"])
            self.send_json(HTTPStatus.OK, {"ok": True, "user": user})

        def commands(self, s, method, p):
            m = re.fullmatch(r"clients/([^/]+)(?:/(rename|reissue|qr\.svg|conf|config|stats|route))?", p)
            ob = re.fullmatch(r"outbounds/([^/]+)", p)
            jm = re.fullmatch(r"jobs/([0-9a-f]{12})", p)
            if (m and not NAME.fullmatch(m.group(1))) or (ob and not NAME.fullmatch(ob.group(1))):
                self.fail(HTTPStatus.BAD_REQUEST, "bad_name")
                return
            lang = self.lang()
            reads = {"status": "status", "clients": "list", "outbounds": "outbound.list",
                     "cascade": "cascade.show", "balancer": "balancer.show", "config": "config.list"}
            svc = self.svc()
            if not svc:
                self.fail(HTTPStatus.BAD_REQUEST, "no_service")
                return
            if method == "GET" and p == "overview":
                self.reply(*panel.cached(f"overview:{svc}", SNAPSHOT_TTL, lambda: self.call("overview", None, "en")))
            elif method == "GET" and p in reads:
                code, data, _ = self.call(reads[p], None, lang)
                self.reply(code, data)
            elif method == "GET" and p == "stats":
                month = self.query("month")
                month = month if MONTH.fullmatch(month) else ""
                self.reply(*panel.cached(f"stats:{svc}:{month}:{lang}", STATS_TTL,
                                         lambda: self.call("stats", {"month": month}, lang)))
            elif method == "POST" and p == "collect":
                self.act(s, "collect")
            elif method == "POST" and p == "clients":
                d = self.jbody()
                fields = ("name", "ip", "dns", "keepalive", "route", "outbound", "fallback")
                self.act(s, "client.add", {k: d.get(k) for k in fields}, str(d.get("name", "")))
            elif method == "POST" and p == "routes":
                d = self.jbody()
                names = d.get("names") if isinstance(d.get("names"), list) else []
                self.act(s, "route.set", {k: d.get(k) for k in ("names", "mode", "outbound", "fallback")},
                         ",".join(str(n) for n in names[:LOG_TARGETS]))
            elif m and method == "GET" and m.group(2) is None:
                code, data, _ = self.call("client.show", {"name": m.group(1)}, lang)
                data.pop("config", None)        # the config holds the key: only on explicit request
                self.reply(code, data)
            elif m and method == "DELETE" and m.group(2) is None:
                self.act(s, "client.remove", {"name": m.group(1)}, m.group(1))
            elif m and method == "POST" and m.group(2) == "rename":
                self.act(s, "client.rename", {"name": m.group(1), "new": self.jbody().get("new")}, m.group(1))
            elif m and method == "POST" and m.group(2) == "reissue":
                self.act(s, "client.reissue", {"name": m.group(1)}, m.group(1))
            elif m and method == "GET" and m.group(2) == "stats":
                month = self.query("month")
                code, data, _ = self.call("stats", {"month": month if MONTH.fullmatch(month) else "",
                                                    "name": m.group(1)}, lang)
                self.reply(code, data)
            elif m and method == "GET" and m.group(2) in ("qr.svg", "conf", "config"):
                self.client_file(s, m.group(1), m.group(2))
            elif method == "POST" and p == "outbounds":
                d = self.jbody()
                self.act(s, "outbound.add", {"name": d.get("name"), "conf": d.get("conf")}, str(d.get("name", "")))
            elif (orn := re.fullmatch(r"outbounds/([^/]+)/rename", p)) and method == "POST":
                d = self.jbody()
                self.act(s, "outbound.rename", {"name": orn.group(1), "new": d.get("new")}, orn.group(1))
            elif (og := re.fullmatch(r"outbounds/([^/]+)/geo", p)) and method == "POST":
                d = self.jbody()
                self.act(s, "outbound.geo", {"name": og.group(1), "country": d.get("country")}, og.group(1))
            elif ob and method == "DELETE":
                self.act(s, "outbound.remove", {"name": ob.group(1)}, ob.group(1))
            elif method == "POST" and p == "cascade":
                d = self.jbody()
                self.act(s, "cascade.set", {"state": d.get("state"), "to": d.get("to")}, str(d.get("state")))
            elif method == "POST" and p == "balancer":
                d = self.jbody()
                self.act(s, "balancer.set", {"mode": d.get("mode")}, str(d.get("mode")))
            elif method == "POST" and p == "config":
                d = self.jbody()
                self.act(s, "config.set", {"key": d.get("key"), "value": d.get("value")}, str(d.get("key")))
            elif method == "GET" and p == "backup":
                self.backup(s)
            elif method == "POST" and p == "jobs":
                self.job_start(s)
            elif method == "GET" and jm:
                code, data, _ = self.call("job.get", {"id": jm.group(1)})
                self.reply(code, data)
            else:
                self.fail(HTTPStatus.NOT_FOUND, "not_found")

        def client_file(self, s, name, kind):
            code, data, _ = self.call("client.show", {"name": name})
            audit("export", what=kind, target=name, ip=self.client_address[0], sid=s["tag"],
                  result="ok" if code == HTTPStatus.OK and data.get("config") else "fail")
            if code != HTTPStatus.OK or not data.get("config"):
                self.send_json(code if code != HTTPStatus.OK else HTTPStatus.NOT_FOUND,
                               data if code != HTTPStatus.OK else {"error": "no_config", "message": ""})
                return
            if kind == "config":
                self.send_json(HTTPStatus.OK, {"config": data["config"]})
            elif kind == "conf":
                self.send_bytes(HTTPStatus.OK, data["config"].encode(), "text/plain; charset=utf-8",
                                [("Content-Disposition", f'attachment; filename="{name}.conf"')])
            elif not shutil.which("qrencode"):
                self.fail(HTTPStatus.NOT_FOUND, "no_qrencode", "qrencode is not installed")
            else:
                svg = subprocess.run(["qrencode", "-t", "SVG", "-m", QR_MARGIN, "-o", "-"],
                                     input=data["config"].encode(), capture_output=True, timeout=QR_TIMEOUT,
                                     check=False).stdout
                self.send_bytes(HTTPStatus.OK, svg, "image/svg+xml")

        def backup(self, s):
            code, data, body = self.call("backup")
            audit("export", what="backup", ip=self.client_address[0], sid=s["tag"],
                  result="ok" if body is not None else data.get("error", code))
            if body is None:
                self.send_json(code if code != HTTPStatus.OK else HTTPStatus.INTERNAL_SERVER_ERROR, data)
                return
            name = f"{PROTOS[self.svc()].package}-backup-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
            self.send_bytes(HTTPStatus.OK, body, "application/gzip",
                            [("Content-Disposition", f'attachment; filename="{name}"')])

        def job_start(self, s):
            op, ip = self.query("op"), self.client_address[0]
            if op == "restore":                 # the archive streams to the helper, never stored by the panel
                n = self.length(MAX_UPLOAD)
                if not n:
                    self.fail(HTTPStatus.BAD_REQUEST, "bad_value")
                    return
                code, data, _ = helper.call_stream(panel.package, "job.start", {"op": "restore"}, self.lang(), n,
                                                   self.rfile.read, svc=self.svc())
                if code == HTTPStatus.ACCEPTED:
                    panel.drop_sessions(keep=self.cookie(panel.cookie))
            else:
                code, data, _ = self.call("job.start", {"op": op, "target": self.query("target")})
            audit("action", op="job." + _esc(op), target=self.query("target") or "-", ip=ip, sid=s["tag"],
                  result="ok" if code == HTTPStatus.ACCEPTED else data.get("error", code))
            self.reply(code, data, invalidate=True)

    return H


def trial_watch(panel):
    """Fallback trial rollback: the systemd timer lives in /run and is lost on a reboot during the trial."""
    while True:
        panel.refresh_conf()
        until = panel.conf.get("trial_until", "")
        if not until.isdigit():
            time.sleep(TRIAL_POLL)
            continue
        wait = int(until) + TRIAL_GRACE - time.time()
        if wait > 0:
            time.sleep(min(wait, TRIAL_POLL))
            continue
        panel.call("web.rollback")              # not confirmed: restore settings, the panel restarts
        time.sleep(TRIAL_RETRY)


def load_conf(ctx) -> dict:
    return read_kv(conf_path(ctx))


def serve(ctx):
    conf = load_conf(ctx)
    if conf.get("mode") not in ("local", "public"):
        print(f"panel is off: {ctx.proto.package} local | public", file=sys.stderr)
        sys.exit(1)
    tls_ctx = None
    if conf.get("tls") == "on":
        d = os.path.join(panel_dir(ctx), "cert")
        cert, key = os.path.join(d, "cert.pem"), os.path.join(d, "key.pem")
        tls_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        tls_ctx.load_cert_chain(cert, key)
    elif conf.get("mode") == "public":
        print("public mode needs TLS", file=sys.stderr)
        sys.exit(1)
    panel = Panel(ctx, conf)
    threading.Thread(target=trial_watch, args=(panel,), daemon=True).start()
    listen = conf.get("listen") or ("127.0.0.1" if conf["mode"] == "local" else "0.0.0.0")
    port = int(conf.get("port") or 0)
    httpd = Server((listen, port), handler(panel), panel, tls_ctx)
    audit("start", mode=panel.mode, listen=listen, port=port, tls="on" if tls_ctx else "off")
    httpd.serve_forever()
