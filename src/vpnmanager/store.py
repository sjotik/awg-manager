"""Пути, настройки, параметры сервера, реестр клиентов."""

import csv
import io
import os
import re
from datetime import date

from . import FORMAT_VERSION
from .util import Fail, atomic_write, read_kv, write_kv
from . import limits

# CSV читается по позициям: новые поля — в конец. route, fallback — маршрут клиента (route.py), пусто — cascade
CLIENT_FIELDS = ["name", "privatekey", "publickey", "psk", "ips", "created", "source", "route", "fallback"]
REMOVED_FIELDS = ["name", "publickey", "ips", "created", "removed"]
HISTORY_FIELDS = ["name", "publickey", "until"]   # старые ключи клиента после reissue

DEFAULT_CONFIG = {
    "lang": "en",
    "qr": "yes",
    "default_dns": limits.DEFAULT_DNS,
    "keepalive": "25",
    "collect_interval": "12h",
    "history_days": "0",
}


class Ctx:
    """Всё, что нужно командам: протокол и пути."""

    def __init__(self, proto):
        self.proto = proto
        r = proto.root
        self.root = r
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

    # ---------- интерфейс и служба ----------
    @property
    def iface(self) -> str:
        """Имя интерфейса: у новой установки wg0/awg0, у подхваченной — прежнее (на него ссылаются её правила)."""
        name = read_kv(self.server_path).get("iface", "")
        return name if re.fullmatch(r"[A-Za-z0-9_=+.-]{1,15}", name) else self.proto.iface

    @property
    def conf_path(self) -> str:
        return os.path.join(self.etc, self.iface + ".conf")

    @property
    def unit(self) -> str:
        return f"{self.proto.package}@{self.iface}.service"

    # ---------- состояние ----------
    def configured(self) -> bool:
        return (os.path.isfile(self.conf_path) and os.path.getsize(self.conf_path) > 0
                and os.path.isfile(self.server_path))

    def require_configured(self):
        if not self.configured():
            raise Fail("not_configured", self.prog, code=3)

    def ensure_dirs(self):
        for d in (self.root, self.etc, self.clients_dir, self.data, self.backup_dir):
            os.makedirs(d, exist_ok=True)
        for d in (self.etc, self.clients_dir, self.data, self.backup_dir):
            os.chmod(d, 0o700)

    # ---------- настройки и сервер ----------
    def config(self) -> dict:
        c = dict(DEFAULT_CONFIG)
        c.update(read_kv(self.config_path))
        return c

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

    # ---------- клиенты ----------
    def clients(self) -> list:
        return read_csv(self.clients_csv, CLIENT_FIELDS)

    def save_clients(self, rows):
        write_csv(self.clients_csv, CLIENT_FIELDS, rows)

    def find(self, name):
        for c in self.clients():
            if c["name"] == name:
                return c
        return None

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
    """CSV с заголовком. Без заголовка (ручная правка) — строки всё равно читаются по позициям; \\r срезается."""
    try:
        with open(path, newline="") as f:
            text = f.read().replace("\r", "")
    except FileNotFoundError:
        return []
    lines = [x for x in text.split("\n") if x.strip()]
    if lines and lines[0].split(",")[0] == fields[0]:
        lines = lines[1:]
    rows = []
    for rec in csv.reader(lines):
        rec = (rec + [""] * len(fields))[:len(fields)]
        rows.append(dict(zip(fields, rec, strict=True)))
    return rows


def write_csv(path, fields, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow(r)
    atomic_write(path, buf.getvalue())
