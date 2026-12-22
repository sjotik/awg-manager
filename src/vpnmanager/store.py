"""Paths, settings, server parameters, client registry."""

import csv
import io
import os
import re
from datetime import date

from . import FORMAT_VERSION
from . import limits
from .util import EXIT_NOT_CONFIGURED, Fail, atomic_write, read_kv, write_kv

# CSV is read by position, so new fields go last. route/fallback: client route (route.py), empty = cascade
CLIENT_FIELDS = ["name", "privatekey", "publickey", "psk", "ips", "created", "source", "route", "fallback"]
REMOVED_FIELDS = ["name", "publickey", "ips", "created", "removed"]
HISTORY_FIELDS = ["name", "publickey", "until"]   # old client keys after reissue

DEFAULT_CONFIG = {
    "lang": "en",
    "qr": "yes",
    "default_dns": limits.DEFAULT_DNS,
    "keepalive": "25",
    "collect_interval": "12h",
    "history_days": "0",
}


class Ctx:
    """What commands need: the protocol and paths."""

    def __init__(self, proto):
        self.proto = proto
        r = self.root = proto.root
        self.etc = os.path.join(r, "etc")
        self.clients_dir = os.path.join(r, "clients")
        self.data = os.path.join(r, "data")
        self.backup_dir = os.path.join(r, "backup")
        self.server_path = os.path.join(self.etc, "server")
        self.config_path = os.path.join(self.etc, "config")
        self.format_path = os.path.join(self.etc, "format_version")
        self.clients_csv = os.path.join(self.clients_dir, "clients.csv")
        self.removed_csv = os.path.join(self.clients_dir, "removed.csv")
        self.history_csv = os.path.join(self.clients_dir, "key_history.csv")
        self.db_path = os.environ.get("VPNM_DB", os.path.join(self.data, "traffic.db"))
        self.lock_path = os.path.join(self.etc, ".lock")
        self.prog = proto.package

    # ---------- interface and unit ----------
    @property
    def iface(self) -> str:
        """wg0/awg0 for a new install; an imported one keeps its old name (its rules refer to it)."""
        name = read_kv(self.server_path).get("iface", "")
        return name if re.fullmatch(r"[A-Za-z0-9_=+.-]{1,15}", name) else self.proto.iface

    @property
    def conf_path(self) -> str:
        return os.path.join(self.etc, self.iface + ".conf")

    @property
    def unit(self) -> str:
        return f"{self.proto.package}@{self.iface}.service"

    # ---------- state ----------
    def configured(self) -> bool:
        return (os.path.isfile(self.conf_path) and os.path.getsize(self.conf_path) > 0
                and os.path.isfile(self.server_path))

    def require_configured(self):
        if not self.configured():
            raise Fail("not_configured", self.prog, code=EXIT_NOT_CONFIGURED)

    def ensure_dirs(self):
        for d in (self.root, self.etc, self.clients_dir, self.data, self.backup_dir):
            os.makedirs(d, exist_ok=True)
        for d in (self.etc, self.clients_dir, self.data, self.backup_dir):
            os.chmod(d, 0o700)

    # ---------- settings and server ----------
    def config(self) -> dict:
        return {**DEFAULT_CONFIG, **read_kv(self.config_path)}

    def save_config(self, c: dict):
        write_kv(self.config_path, c, header=f"# {self.prog}: настройки / settings\n")

    def server(self) -> dict:
        s = read_kv(self.server_path)
        if not s.get("public_key") or not s.get("port"):
            raise Fail("file_broken", self.server_path)
        return s

    def save_server(self, s: dict):
        write_kv(self.server_path, s, header=f"# {self.prog}: параметры сервера / server parameters\n")

    def write_format_version(self):
        atomic_write(self.format_path, f"{FORMAT_VERSION}\n")

    # ---------- clients ----------
    def clients(self) -> list:
        return read_csv(self.clients_csv, CLIENT_FIELDS)

    def save_clients(self, rows):
        write_csv(self.clients_csv, CLIENT_FIELDS, rows)

    def find(self, name):
        return next((c for c in self.clients() if c["name"] == name), None)

    def removed(self) -> list:
        return read_csv(self.removed_csv, REMOVED_FIELDS)

    def mark_removed(self, c):
        rows = self.removed()
        rows.append({"name": c["name"], "publickey": c["publickey"], "ips": c["ips"],
                     "created": c["created"], "removed": date.today().isoformat()})
        write_csv(self.removed_csv, REMOVED_FIELDS, rows)

    def key_history(self) -> list:
        return read_csv(self.history_csv, HISTORY_FIELDS)

    def save_key_history(self, rows):
        write_csv(self.history_csv, HISTORY_FIELDS, rows)

    def client_conf_path(self, name):
        return os.path.join(self.clients_dir, name + ".conf")


def read_csv(path, fields):
    """CSV with a header; a hand-edited file without one is still read by position. \\r is stripped."""
    try:
        with open(path, newline="") as f:
            text = f.read().replace("\r", "")
    except FileNotFoundError:
        return []
    lines = [x for x in text.split("\n") if x.strip()]
    if lines and lines[0].split(",")[0] == fields[0]:
        lines = lines[1:]
    pad = [""] * len(fields)
    return [dict(zip(fields, (rec + pad)[:len(fields)], strict=True)) for rec in csv.reader(lines)]


def write_csv(path, fields, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    atomic_write(path, buf.getvalue())
