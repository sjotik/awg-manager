"""Наблюдатель каскада (служба awg-manager-balancer): пробы outbound'ов, жив/мёртв, выбор для новых соединений.

Проба outbound'а — изнутри туннеля, на внешние адреса (по умолчанию 1.1.1.1 и 8.8.8.8): сокет привязан
к интерфейсу outbound'а и несёт его метку, мимо туннеля проба не уйдёт. Основная — ICMP echo на все адреса
сразу; не ответил ни один — TCP-соединение на 443 ко всем сразу (сеть выхода может резать ICMP); не прошла
и она — проба провалена. Пинг точки туннеля не годится: он отвечает, когда у выхода пропал интернет.

Жив → мёртв после FAIL_N проваленных проб подряд, мёртв → жив после OK_N удачных: выход после перезапуска
не дёргает выбор. Новый (ещё не проверенный) outbound решается первой пробой; пропал интерфейс — мёртв сразу.
Каждый проход: состояние в файл, затем выбор и набор dead одной транзакцией nft (TCP мёртвых рвётся сбросом),
записи UDP/ICMP мёртвых удаляются из conntrack — потоки уходят на живые; правила каскада проверяются и
возвращаются (nft flush, systemd-networkd снимает чужие ip rule). Запись в nft — под общей блокировкой без
ожидания: идёт команда — проход ничего не пишет. Мёртвый дольше RESTART_AFTER — перезапуск его службы
(пропавший интерфейс, сменившийся адрес Endpoint-домена), не чаще RESTART_EVERY.
"""

import fcntl
import ipaddress
import json
import os
import random
import re
import select
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor

from . import cascade, netutil, obstate, outbound, system, ui
from .i18n import t
from .util import Fail, atomic_write, run

FAIL_N = 3                      # провалов подряд — мёртв
OK_N = 3                        # удачных подряд — снова жив
ICMP_TIMEOUT = 1.0
TCP_TIMEOUT = 2.0
TCP_PORT = 443
RESTART_AFTER = 60
RESTART_EVERY = 300
SO_MARK = 36                    # socket.SO_MARK есть не во всех сборках Python
SOL_RAW, ICMP_FILTER = 255, 1   # фильтр типов ICMP у raw-сокета: только echo reply
DEFAULT_TARGETS = "1.1.1.1,8.8.8.8"


def targets(ctx) -> list:
    return parse_targets(ctx.config().get("probe_targets", "")) or DEFAULT_TARGETS.split(",")


def local_addresses() -> set:
    return set(re.findall(r"\binet ([0-9.]+)/", run(["ip", "-4", "-o", "addr", "show"], check=False) or ""))


def parse_targets(value: str, local=()):
    """1–4 IPv4 без повторов, иначе None. Нельзя: свои адреса сервера и loopback — ответили бы мимо туннеля;
    широковещательные, мультикаст, служебные — не ответят никогда. Частные можно: бывают сети за выходом."""
    d = netutil.parse_dns(value)
    if not d or len(d) > 4 or len(set(d)) != len(d):
        return None
    for x in d:
        ip = ipaddress.IPv4Address(x)
        if (x in local or ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local
                or ip.is_reserved or ip == ipaddress.IPv4Address("255.255.255.255")):
            return None
    return d


# ---------- пробы ----------
def _checksum(b: bytes) -> int:
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    s = (s >> 16) + (s & 0xFFFF)
    return ~(s + (s >> 16)) & 0xFFFF


def _bind(s, n):
    s.setsockopt(socket.SOL_SOCKET, SO_MARK, cascade.mark(n))
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, f"ob{n}".encode())


def icmp_ms(n: int, tgts, timeout=ICMP_TIMEOUT):
    """ICMP echo на все адреса сразу через outbound n; задержка первого ответа в мс или None."""
    ident, seq = random.randint(1, 0xFFFF), random.randint(1, 0xFFFF)
    body = os.urandom(16)
    pkt = struct.pack("!BBHHH", 8, 0, _checksum(struct.pack("!BBHHH", 8, 0, 0, ident, seq) + body), ident, seq) + body
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP) as s:
            _bind(s, n)
            s.setsockopt(SOL_RAW, ICMP_FILTER, struct.pack("I", ~1 & 0xFFFFFFFF))
            t0 = time.monotonic()
            for tg in tgts:
                s.sendto(pkt, (tg, 0))
            deadline = t0 + timeout
            while (left := deadline - time.monotonic()) > 0:
                if not select.select([s], [], [], left)[0]:
                    break
                data, addr = s.recvfrom(2048)
                ihl = (data[0] & 0x0F) * 4 if data else 0
                if addr[0] not in tgts or len(data) < ihl + 8:
                    continue
                typ, _, _, rid, rseq = struct.unpack("!BBHHH", data[ihl:ihl + 8])
                if typ == 0 and rid == ident and rseq == seq and data[ihl + 8:] == body:
                    return (time.monotonic() - t0) * 1000
    except OSError:
        pass
    return None


def tcp_ms(n: int, tgts, timeout=TCP_TIMEOUT):
    """TCP-соединения на 443 ко всем адресам сразу через outbound n; время первого ответа в мс или None.
    Отказ в соединении — тоже ответ с той стороны: интернет за выходом есть."""
    socks = {}
    try:
        t0 = time.monotonic()
        for tg in tgts:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            socks[s] = tg
            _bind(s, n)
            s.setblocking(False)
            s.connect_ex((tg, TCP_PORT))
        pending = list(socks)
        deadline = t0 + timeout
        while pending and (left := deadline - time.monotonic()) > 0:
            _, ready, _ = select.select([], pending, [], left)
            for s in ready:
                if s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) in (0, 111):    # 111 — ECONNREFUSED
                    return (time.monotonic() - t0) * 1000
                pending.remove(s)
    except OSError:
        pass
    finally:
        for s in socks:
            s.close()
    return None


def probe(n: int, tgts) -> tuple:
    """(мс, 'icmp'|'tcp') или (None, None)."""
    ms = icmp_ms(n, tgts)
    if ms is not None:
        return ms, "icmp"
    ms = tcp_ms(n, tgts)
    return (ms, "tcp") if ms is not None else (None, None)


# ---------- наблюдатель ----------
class Observer:
    def __init__(self, ctx):
        self.ctx = ctx
        self.st = {}                # номер: {alive, fail, ok, ms, via, key, dead_since, restarted}
        self.flush = set()          # мёртвые, чьи записи conntrack ещё не удалены
        self.last_err = None
        self.pass_s = 0.0
        for n, v in obstate.read(ctx, fresh=False).items():   # после перезапуска службы — прежнее жив/мёртв
            if isinstance(v.get("alive"), bool):
                self._new(n, v.get("key"))["alive"] = v["alive"]
                if not v["alive"]:
                    self.st[n]["dead_since"] = time.monotonic()
                    self.flush.add(n)

    def log(self, key, *args):
        print(t(key, *args), flush=True)

    def _new(self, n, key):
        self.st[n] = {"alive": None, "fail": 0, "ok": 0, "ms": None, "via": None, "key": key,
                      "dead_since": None, "restarted": None, "probed": False}
        return self.st[n]

    def update(self, n, key, up, ms, via, now):
        s = self.st.get(n)
        if s is None or s["key"] != key:            # новый или удалён и добавлен заново с тем же номером
            s = self._new(n, key)
        was = s["alive"]
        if not up:
            # интерфейс пропал у проверенного этим процессом — мёртв сразу; ещё не проверенный (новый, после
            # перезапуска наблюдателя, restore, загрузки) ждёт подъёма FAIL_N проходов
            s.update(fail=s["fail"] + 1, ok=0, ms=None, via=None)
            if s["probed"] or s["fail"] >= FAIL_N:
                s["alive"] = False
        else:
            s["probed"] = True
            if ms is None:
                s.update(fail=s["fail"] + 1, ok=0, ms=None, via=None)
            else:
                s.update(ok=s["ok"] + 1, fail=0, ms=round(ms, 1), via=via)
            if was is None:
                s["alive"] = ms is not None
            elif was and s["fail"] >= FAIL_N:
                s["alive"] = False
            elif not was and s["ok"] >= OK_N:
                s["alive"] = True
        if s["alive"] is False and was is not False:
            s["dead_since"] = now
            self.flush.add(n)
            if was:
                self.log("bal_dead", f"ob{n}")
        elif s["alive"] and was is False:
            s["dead_since"] = None
            self.flush.discard(n)
            self.log("bal_alive", f"ob{n}")

    def save(self):
        data = {"updated": time.time(), "pass_s": round(self.pass_s, 1), "mode": obstate.mode(self.ctx),
                "outbounds": {str(n): {k: s[k] for k in ("alive", "ms", "via", "key")} for n, s in self.st.items()}}
        os.makedirs(os.path.dirname(obstate.path(self.ctx)), mode=0o700, exist_ok=True)
        atomic_write(obstate.path(self.ctx), json.dumps(data))

    def write_rules(self, ids):
        """Под блокировкой без ожидания: правила на месте, выбор и dead — каждый проход (команда могла
        переписать таблицу), затем conntrack мёртвых."""
        with open(self.ctx.lock_path, "w") as lk:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return                              # идёт команда: она сама поставит выбор по файлу состояния
            if cascade.heal(self.ctx, ids):
                self.log("bal_healed")
            alive = [n for n in ids if self.st[n]["alive"] is not False]
            dead = [n for n in ids if self.st[n]["alive"] is False]
            run(["nft", "-f", "-"], input=cascade.selection(self.ctx, alive, dead, obstate.gen(self.ctx)))
            for n in sorted(self.flush & set(dead)):   # TCP рвёт reject по набору dead
                for proto in ("udp", "icmp"):
                    run(["conntrack", "-D", "-p", proto, "--mark", f"{cascade.mark(n)}/{cascade.MASK}"], check=False)
                self.flush.discard(n)

    def restart_dead(self, now):
        for n, s in self.st.items():
            if (s["alive"] is False and now - s["dead_since"] >= RESTART_AFTER
                    and (s["restarted"] is None or now - s["restarted"] >= RESTART_EVERY)):
                s["restarted"] = now
                self.log("bal_restart", f"ob{n}")
                system.systemctl("--no-block", "restart", f"{self.ctx.proto.package}-outbound@ob{n}.service",
                                 check=False)

    def step(self, pool):
        t0 = now = time.monotonic()
        rows = {int(r["id"]): (r["name"], r["endpoint"], r["added"]) for r in outbound.rows(self.ctx)}
        ids = sorted(rows)
        for n in set(self.st) - set(ids):
            del self.st[n]
            self.flush.discard(n)
        tg = targets(self.ctx)
        live = outbound.states(self.ctx) if ids else {}
        up = {n for n in ids if f"ob{n}" in live}
        res = list(pool.map(lambda n: probe(n, tg) if n in up else (None, None), ids))
        for n, (ms, via) in zip(ids, res, strict=True):
            self.update(n, "|".join(rows[n]), n in up, ms, via, now)
        self.pass_s = time.monotonic() - t0
        self.save()                                 # до nft: команда, пересобирающая таблицу, возьмёт свежий выбор
        self.write_rules(ids)
        self.restart_dead(now)

    def loop(self):
        with ThreadPoolExecutor(max_workers=outbound.MAX_ID) as pool:
            while cascade.enabled(self.ctx):
                t0 = time.monotonic()
                try:
                    self.step(pool)
                    self.last_err = None
                except Exception as e:              # noqa: BLE001 — служба не должна падать по кругу
                    msg = ui.error_text(e.key, *e.args_) if isinstance(e, Fail) else f"{type(e).__name__}: {e}"
                    if msg != self.last_err:        # одна строка на ошибку, без повторов каждые 5 с
                        print(msg, flush=True)
                        self.last_err = msg
                time.sleep(max(1.0, obstate.INTERVAL - (time.monotonic() - t0)))


def serve(ctx):
    """ExecStart службы наблюдателя."""
    if cascade.enabled(ctx) and ctx.configured():
        Observer(ctx).loop()


# ---------- команда balancer ----------
def show(ctx):
    ctx.require_configured()
    obs = system.unit_active(obstate.unit(ctx))
    if ui.json_mode():
        ui.emit_json({"balancer": obstate.mode(ctx), "observer": obs, "probe_targets": targets(ctx)})
        return
    print(t("bal_show", t("bal_mode_" + obstate.mode(ctx)), t("bal_observer_on") if obs else t("bal_observer_off"),
            ", ".join(targets(ctx))))


def set_mode(ctx, m):
    ctx.require_configured()
    c = ctx.config()
    c["balancer"] = m
    ctx.save_config(c)
    if cascade.enabled(ctx):
        cascade.apply(ctx, firewall=False)      # новый выбор сразу, не дожидаясь прохода наблюдателя
    if ui.json_mode():
        ui.emit_json({"ok": True, "balancer": m})
    else:
        ui.say("bal_set", t("bal_mode_" + m))
