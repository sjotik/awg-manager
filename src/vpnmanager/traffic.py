"""Трафик: сборщик (collect) и месячный отчёт (stats).

rx — получено сервером от клиента (отдал клиент), tx — отправлено сервером клиенту (скачал клиент).
В базе: rx_raw/tx_raw — сырые счётчики на момент снимка, rx_total/tx_total — накопленный итог,
который растёт монотонно и переживает сбросы счётчиков (перезапуск службы или сервера).
"""

import os
import re
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone

from . import system, ui
from .i18n import t
from .util import Fail

SCHEMA = """
CREATE TABLE IF NOT EXISTS traffic (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    peer_public_key TEXT NOT NULL,
    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    rx_raw INTEGER NOT NULL,
    tx_raw INTEGER NOT NULL,
    rx_total INTEGER NOT NULL,
    tx_total INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_peer_timestamp ON traffic(peer_public_key, timestamp);
"""


def parse_interval(s) -> int:
    """'30m', '12h', '1d', '3600s', '3600' → секунды."""
    m = re.fullmatch(r"\s*(\d+)\s*([smhd]?)\s*", str(s))
    if not m or int(m.group(1)) == 0:
        return 0
    return int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def connect(ctx, create=False):
    if not create and not os.path.exists(ctx.db_path):
        return None
    old = os.umask(0o077)
    try:
        os.makedirs(os.path.dirname(ctx.db_path), exist_ok=True)
        conn = sqlite3.connect(ctx.db_path, timeout=30, isolation_level=None)
    finally:
        os.umask(old)
    os.chmod(ctx.db_path, 0o600)
    if create:
        conn.executescript(SCHEMA)
    return conn


def _delta(cur, prev):
    """Прирост сырого счётчика; счётчик меньше прошлого — был сброс, весь текущий счётчик и есть прирост."""
    return cur - prev if cur >= prev else cur


def collect(ctx, force=False, quiet=False) -> int:
    if not ctx.configured():
        return 0
    cfg = ctx.config()
    conn = None
    try:
        conn = connect(ctx, create=True)
        interval = parse_interval(cfg.get("collect_interval", "12h"))
        if not force and interval:
            last = conn.execute("SELECT MAX(timestamp) FROM traffic").fetchone()[0]
            if last:
                age = time.time() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                if age < interval - 60:      # минута запаса на дрожание таймера
                    if not quiet:
                        ui.say("skipped_interval", _dur(age), cfg["collect_interval"])
                    return 0
        peers = system.dump(ctx)
        if not peers:
            if not quiet:
                ui.say("no_peers")
            return 0
        conn.execute("BEGIN IMMEDIATE")      # два одновременных запуска не посчитают трафик дважды
        for key, st in peers.items():
            row = conn.execute("SELECT rx_raw, tx_raw, rx_total, tx_total FROM traffic WHERE peer_public_key=? "
                               "ORDER BY id DESC LIMIT 1", (key,)).fetchone()
            if row is None:
                rx_t, tx_t = st["rx"], st["tx"]
                if not quiet:
                    ui.say("new_peer", key[:16], rx_t, tx_t)
            else:
                rx_t = row[2] + _delta(st["rx"], row[0])
                tx_t = row[3] + _delta(st["tx"], row[1])
            conn.execute("INSERT INTO traffic (peer_public_key, rx_raw, tx_raw, rx_total, tx_total) VALUES (?,?,?,?,?)",
                         (key, st["rx"], st["tx"], rx_t, tx_t))
        conn.execute("COMMIT")
        cleanup(conn, int(cfg.get("history_days", "0") or 0))
    except sqlite3.OperationalError as e:
        raise Fail("db_error", ctx.db_path, e) from e
    finally:
        if conn:
            conn.close()
    if not quiet:
        ui.say("processed", len(peers))
    return 0


def cleanup(conn, days):
    """Удаляет снимки старше days, но по каждому пиру оставляет последний снимок до границы:
    он нужен как точка отсчёта для отчёта за первый оставшийся месяц."""
    if days <= 0:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("""
        DELETE FROM traffic WHERE timestamp < ? AND id NOT IN (
            SELECT MAX(id) FROM traffic WHERE timestamp < ? GROUP BY peer_public_key)""", (cutoff, cutoff))
    conn.execute("COMMIT")


def _dur(sec):
    sec = int(sec)
    return f"{sec // 3600}h{sec % 3600 // 60:02d}m" if sec >= 3600 else f"{sec // 60}m"


def _utc_bound(year, month) -> str:
    """Начало месяца по системному часовому поясу — в UTC, в формате базы."""
    y, m = year + (month - 1) // 12, (month - 1) % 12 + 1
    return datetime(y, m, 1).astimezone().astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _last_before(conn, bound):
    """По каждому пиру последний снимок раньше bound: {ключ: (время, rx_total, tx_total)}."""
    rows = conn.execute("SELECT peer_public_key, timestamp, rx_total, tx_total FROM traffic WHERE id IN "
                        "(SELECT MAX(id) FROM traffic WHERE timestamp < ? GROUP BY peer_public_key)", (bound,))
    return {k: (ts, rx, tx) for k, ts, rx, tx in rows}


def usage(conn, month):
    """{ключ: (rx, tx)} за месяц: итог на последнем снимке месяца минус итог на последнем снимке до месяца.
    Границы месяца — по системному часовому поясу (в базе время UTC); читаются только нужные снимки."""
    y, m = map(int, month.split("-"))
    lo, hi = _utc_bound(y, m), _utc_bound(y, m + 1)
    start = _last_before(conn, lo)
    out = {}
    for k, (ts, rx, tx) in _last_before(conn, hi).items():
        if ts >= lo:                          # в самом месяце у пира есть снимок
            s = start.get(k, (None, 0, 0))
            out[k] = (rx - s[1], tx - s[2])
    return out


def live(conn, peers):
    """Прирост живых счётчиков с последнего снимка: {ключ: (rx, tx)}. Пир без снимков — весь счётчик.
    Та же арифметика, что у collect (обнуление счётчика — с нуля), но в базу ничего не пишется."""
    out = {}
    for key, st in peers.items():
        row = conn.execute("SELECT rx_raw, tx_raw FROM traffic WHERE peer_public_key=? ORDER BY id DESC LIMIT 1",
                           (key,)).fetchone() if conn else None
        d = (st["rx"], st["tx"]) if row is None else (_delta(st["rx"], row[0]), _delta(st["tx"], row[1]))
        if d[0] or d[1]:
            out[key] = d
    return out


def stats(ctx, month=None, name=None):
    month = month or date.today().strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise Fail("bad_month", date.today().strftime("%Y-%m"), code=2)
    names = {c["publickey"]: (c["name"], False) for c in ctx.clients()}
    for h in ctx.key_history():                 # старые ключи после reissue — тот же клиент
        names.setdefault(h["publickey"], (h["name"], False))
    for r in ctx.removed():
        names.setdefault(r["publickey"], (r["name"], True))

    conn = connect(ctx)
    has_table = bool(conn and conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='traffic'").fetchone())
    data = usage(conn, month) if has_table else {}
    current = month == date.today().strftime("%Y-%m")
    if current:                                 # текущий месяц: снимок + прирост с него — живые цифры
        for key, (rx, tx) in live(conn if has_table else None, system.dump(ctx)).items():
            a = data.get(key, (0, 0))
            data[key] = (a[0] + rx, a[1] + tx)
    if conn:
        conn.close()

    grouped = {}                                # один клиент с несколькими ключами — одна строка
    for key, (rx, tx) in data.items():
        nm, removed = names.get(key, (None, False))
        if name and nm != name:
            continue
        gk = (nm, removed) if nm is not None else (None, key)
        g = grouped.setdefault(gk, {"key": key, "name": nm, "removed": removed, "rx": 0, "tx": 0})
        g["rx"] += rx
        g["tx"] += tx
    rows = list(grouped.values())
    rows.sort(key=lambda r: r["rx"] + r["tx"], reverse=True)
    trx, ttx = sum(r["rx"] for r in rows), sum(r["tx"] for r in rows)

    if ui.json_mode():
        ui.emit_json({"month": month, "empty_db": not has_table and not data, "live": current,
                      "clients": [{"name": r["name"], "removed": r["removed"], "public_key": r["key"],
                                   "downloaded_bytes": r["tx"], "uploaded_bytes": r["rx"],
                                   "total_bytes": r["rx"] + r["tx"]} for r in rows],
                      "total": {"downloaded_bytes": ttx, "uploaded_bytes": trx, "total_bytes": trx + ttx}})
        return

    bar = "=" * 42
    print(f"{bar}\n{t('stats_title', ctx.proto.title, month)}\n{bar}\n")
    if not has_table and not data:
        print(t("empty_db") + "\n")
        return
    if not rows:
        print(t("no_data") + "\n")
        return

    def label(r):
        if r["name"] is None:
            return f"{r['key'][:16]}...{r['key'][-4:]}"
        return t("removed_mark", r["name"]) if r["removed"] else r["name"]

    body = [[label(r), ui.fmt_bytes(r["tx"]), ui.fmt_bytes(r["rx"]), ui.fmt_bytes(r["rx"] + r["tx"])] for r in rows]
    ui.table(t("stats_header"), body,
             total=[t("total"), ui.fmt_bytes(ttx), ui.fmt_bytes(trx), ui.fmt_bytes(trx + ttx)], right=(1, 2, 3))
    print(f"\n{t('note_dir')}\n{t('note_units')}\n")
