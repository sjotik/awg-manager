"""Наблюдатель каскада (служба awg-manager-balancer): пробы outbound'ов, жив/мёртв, выбор для новых соединений.

Проба outbound'а — изнутри туннеля, на внешние адреса (по умолчанию 1.1.1.1 и 8.8.8.8): сокет привязан
к интерфейсу outbound'а и несёт его метку, мимо туннеля проба не уйдёт. Основная — ICMP echo на все адреса
сразу; не ответил ни один — TCP-соединение на 443 ко всем сразу (сеть выхода может резать ICMP); не прошла
и она — проба провалена. Пинг точки туннеля не годится: он отвечает, когда у выхода пропал интернет.

Жив → мёртв после FAIL_N проваленных проб подряд, мёртв → жив после OK_N удачных: выход после перезапуска
не дёргает выбор. Новый (ещё не проверенный) outbound решается первой пробой; пропал интерфейс — мёртв сразу.
Режим ping: новые соединения — через самый быстрый по сглаженной задержке (EWMA по удачным замерам одного
способа). На другой — только если тот заметно быстрее (SWITCH_MS и SWITCH_PCT), проходит пробы без провалов
и выбранный продержался HOLD; выбранный умер — сразу самый быстрый из живых. Самый быстрый считается во всех
режимах, применяется только в ping: после переключения на ping выбор сразу готов.
Режим load: нагрузка outbound'а — скорость его интерфейса (приём + передача, байт/с, сглаженная); доли новых
соединений обратно пропорциональны нагрузке + LOAD_FLOOR (простаивающие делят поровну, ни один не получает 0);
скорость неизвестна (интерфейс ещё не поднят, первый замер) — средняя доля. Доля одного — не больше LOAD_CAP
равных: скорость показывает трафик, а не загруженность, и медленный выход, упёршийся в потолок, иначе
выглядел бы свободным и забирал почти всё.
Каждый проход: состояние в файл, затем, если изменились, выбор, набор dead и группы маршрутов клиентов одной
транзакцией nft (TCP мёртвых рвётся сбросом), записи UDP/ICMP мёртвых удаляются из conntrack — потоки уходят на
живые. Ожил outbound, за которым закреплены клиенты: их новые соединения снова идут через него, а открытые на
резерве доживают там, где открылись (conntrack не трогается). Правила каскада проверяются и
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
import signal
import socket
import struct
import time
from concurrent.futures import ThreadPoolExecutor

from . import cascade, geo, netutil, obstate, outbound, system, ui
from .i18n import t
from .util import Fail, atomic_write, run

FAIL_N = 3                      # провалов подряд — мёртв
OK_N = 3                        # удачных подряд — снова жив
ICMP_TIMEOUT = 1.0
TCP_TIMEOUT = 2.0
TCP_PORT = 443
EWMA = 0.3                      # вес нового замера в сглаженных задержке и скорости
SWITCH_MS = 20                  # режим ping: другой outbound быстрее выбранного хотя бы на столько мс
SWITCH_PCT = 0.3                # ... и на такую долю задержки выбранного
HOLD = 30                       # ... и выбранный продержался хотя бы столько секунд (если жив)
LOAD_FLOOR = 125_000             # режим load: 1 Мбит/с — масштаб, с которого нагрузка заметно сдвигает доли
LOAD_CAP = 3                    # режим load: доля одного не больше стольких равных долей
LOAD_TOTAL = 1000               # режим load: сумма весов в nft (точность долей)
RESTART_AFTER = 60
RESTART_EVERY = 300
SO_MARK = 36                    # socket.SO_MARK есть не во всех сборках Python
SOL_RAW, ICMP_FILTER = 255, 1   # фильтр типов ICMP у raw-сокета: только echo reply
DEFAULT_TARGETS = "1.1.1.1,8.8.8.8"
RESOLVE_EVERY = 300             # имена хостов в адресах проб: переразрешать раз в столько секунд
HOST = re.compile(r"(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))*\.[a-z][a-z0-9-]{0,62}(?<!-)")


def targets(ctx) -> list:
    return parse_targets(ctx.config().get("probe_targets", "")) or DEFAULT_TARGETS.split(",")


def local_addresses() -> set:
    return set(re.findall(r"\binet ([0-9.]+)/", run(["ip", "-4", "-o", "addr", "show"], check=False) or ""))


def bad_target_ip(x: str, local=()) -> bool:
    """Свои адреса сервера и loopback ответили бы мимо туннеля; широковещательные, мультикаст, служебные —
    не ответят никогда. Частные можно: бывают сети за выходом."""
    ip = ipaddress.IPv4Address(x)
    return (x in local or ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local
            or ip.is_reserved or ip == ipaddress.IPv4Address("255.255.255.255"))


def parse_targets(value: str, local=()):
    """1–4 адреса без повторов: IPv4 или имя хоста (example.com), иначе None. Имя разрешается позже, в службе."""
    d = []
    for x in (p for p in re.split(r"[,\s]+", (value or "").strip().lower()) if p):
        ip = netutil.parse_ipv4(x)
        if ip is not None:
            if bad_target_ip(str(ip), local):
                return None
            d.append(str(ip))
        elif HOST.fullmatch(x):
            d.append(x)
        else:
            return None
    if not d or len(d) > 4 or len(set(d)) != len(d):
        return None
    return d


_resolved = {}                  # имя → (время, [IPv4]): последний удачный ответ держится и при сбое DNS


def resolve_targets(tgts, local=None, now=None) -> list:
    """Адреса проб → IPv4 для пинга. Имена разрешаются системным резолвером сервера раз в RESOLVE_EVERY;
    не разрешилось — берётся прошлый ответ, если был; адреса самого сервера и служебные отбрасываются."""
    now = time.monotonic() if now is None else now
    out = []
    for tg in tgts:
        if netutil.parse_ipv4(tg) is not None:
            out.append(tg)
            continue
        at, ips = _resolved.get(tg, (None, []))
        if at is None or now - at >= RESOLVE_EVERY:
            try:
                got = sorted({a[4][0] for a in socket.getaddrinfo(tg, None, socket.AF_INET, socket.SOCK_RAW)})
                if local is None:
                    local = local_addresses()
                got = [a for a in got if not bad_target_ip(a, local)][:2]
                if got:
                    ips = got
            except OSError:
                pass                                # DNS недоступен — остаётся прошлый ответ
            _resolved[tg] = (now, ips)
        out.extend(ips)
    # ни одно имя не разрешилось и IPv4 не задано: пробовать адреса по умолчанию, а не объявить мёртвыми все
    return list(dict.fromkeys(out)) or DEFAULT_TARGETS.split(",")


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
        # номер: {alive, fail, ok, ms, via — последняя проба; avg, avg_via — сглаженная задержка и её способ;
        #         bytes, bytes_t, rate — счётчик интерфейса, когда снят, сглаженная скорость (байт/с); weight, share — вес в nft и доля в процентах;
        #         key, dead_since, restarted, probed}
        self.st = {}
        self.flush = set()          # мёртвые, чьи записи conntrack ещё не удалены
        self.applied = None         # (текст выбора, таблица после него): то же на месте — не переписывать
        self.last_err = None
        self.pass_s = 0.0
        self.best, self.best_since = None, 0.0     # самый быстрый (применяется в режиме ping)
        self.tg_seen = None         # адреса проб прошлого прохода: сменились — живость решает первая же проба
        self.wake = False           # SIGUSR1 (config set probe_targets): проход сразу, не дожидаясь паузы
        for n, v in obstate.read(ctx, fresh=False).items():   # после перезапуска службы — прежнее жив/мёртв
            if isinstance(v.get("alive"), bool):
                self._new(n, v.get("key"))["alive"] = v["alive"]
                if not v["alive"]:
                    self.st[n]["dead_since"] = time.monotonic()
                    self.flush.add(n)
                elif v.get("selected"):
                    self.best, self.best_since = n, time.monotonic()
                if isinstance(v.get("avg"), (int, float)) and v["alive"] and v.get("avg_via") in ("icmp", "tcp"):
                    self.st[n].update(avg=v["avg"], avg_via=v["avg_via"])

    def log(self, key, *args):
        print(t(key, *args), flush=True)

    def _new(self, n, key):
        self.st[n] = {"alive": None, "fail": 0, "ok": 0, "ms": None, "via": None, "avg": None, "avg_via": None,
                      "bytes": None, "bytes_t": None, "rate": None, "weight": None, "share": None, "key": key,
                      "dead_since": None, "restarted": None, "probed": False}
        return self.st[n]

    def update(self, n, key, up, ms, via, now):
        s = self.st.get(n)
        if s is not None and s["key"] != key and str(s["key"]).split("|", 1)[-1] == key:
            s["key"] = key                          # подпись до 0.3 (с именем) — тот же outbound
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
                # сглаженная задержка; ICMP и TCP-соединение не смешиваются — сменился способ, считать заново
                # (провал пробы среднее не трогает)
                avg = ms if s["avg"] is None or s["avg_via"] != via else EWMA * ms + (1 - EWMA) * s["avg"]
                s.update(ok=s["ok"] + 1, fail=0, ms=round(ms, 1), via=via, avg=round(avg, 1), avg_via=via)
            if was is None or s.pop("recheck", False):     # новый или сменились адреса проб — сразу по пробе
                s["alive"] = ms is not None
            elif was and s["fail"] >= FAIL_N:
                s["alive"] = False
            elif not was and s["ok"] >= OK_N:
                s["alive"] = True
        if not s["alive"]:
            s.update(avg=None, avg_via=None)        # вернётся — задержка заново
        if s["alive"] is False and was is not False:
            s["dead_since"] = now
            self.flush.add(n)
            if was:
                self.log("bal_dead", f"ob{n}")
        elif s["alive"] and was is False:
            s["dead_since"] = None
            self.flush.discard(n)
            self.log("bal_alive", f"ob{n}")

    def choose(self, ids, mode, now) -> dict:
        """Куда новые соединения: {номер: вес}. Самый быстрый (self.best) считается всегда, в выбор идёт в ping;
        load — доли по нагрузке; random и roundrobin — все живые с весом 1. Подробности — в описании модуля."""
        alive = [n for n in ids if self.st[n]["alive"] is not False]
        timed = {n: self.st[n]["avg"] for n in alive if self.st[n]["alive"] and self.st[n]["avg"] is not None}
        cur = self.best if self.best in timed else None
        if not timed:
            self.best = None                        # ещё не измерено — пока случайно
        elif cur is None:
            self._switch(min(timed, key=timed.get), None, timed, now, mode)
        else:
            ready = {n: v for n, v in timed.items() if n == cur or self.st[n]["fail"] == 0}
            fast = min(ready, key=ready.get)
            if fast != cur and now - self.best_since >= HOLD and \
                    timed[cur] - timed[fast] >= max(SWITCH_MS, SWITCH_PCT * timed[cur]):
                self._switch(fast, cur, timed, now, mode)
        if mode == "ping" and self.best is not None:
            return {self.best: 1}
        if mode == "load":
            return self.weights(alive)
        return dict.fromkeys(alive, 1)

    def traffic(self, n, cnt, now):
        """Скорость интерфейса по счётчику (приём + передача) с прошлого прохода, сглаженная. cnt None — нет
        интерфейса: скорость неизвестна. Счётчик уменьшился (интерфейс пересоздан) — отсчёт заново."""
        s = self.st[n]
        if cnt is None:
            s.update(bytes=None, bytes_t=None, rate=None)
            return
        if s["bytes"] is not None and cnt >= s["bytes"] and now > s["bytes_t"]:
            r = (cnt - s["bytes"]) / (now - s["bytes_t"])
            s["rate"] = round(r if s["rate"] is None else EWMA * r + (1 - EWMA) * s["rate"])
        s.update(bytes=cnt, bytes_t=now)

    def weights(self, alive) -> dict:
        """Веса живых (из LOAD_TOTAL, не меньше 1) по нагрузке; доля в процентах — в st[n]['share']."""
        if not alive:
            return {}
        known = {n: 1 / (self.st[n]["rate"] + LOAD_FLOOR) for n in alive if self.st[n]["rate"] is not None}
        mean = sum(known.values()) / len(known) if known else 1.0
        p = {n: known.get(n, mean) for n in alive}
        p = {n: v / sum(p.values()) for n, v in p.items()}
        cap, fixed = LOAD_CAP / len(alive), set()
        while True:                                 # лишнее сверх потолка — остальным пропорционально
            over = {n for n in p if n not in fixed and p[n] > cap + 1e-9}
            if not over:
                break
            fixed |= over
            rest = [n for n in p if n not in fixed]
            free, tot = 1 - cap * len(fixed), sum(p[n] for n in rest)
            p = {n: cap if n in fixed else p[n] * free / tot for n in p}
        w = {n: max(1, round(LOAD_TOTAL * v)) for n, v in p.items()}
        for n in alive:
            self.st[n].update(weight=w[n], share=round(100 * w[n] / sum(w.values())))
        return w

    def _switch(self, n, old, timed, now, mode):
        if mode == "ping":                          # в других режимах самый быстрый не применяется — не шуметь
            if old is None:
                self.log("bal_selected", f"ob{n}", round(timed[n]))
            else:
                self.log("bal_switched", f"ob{n}", round(timed[n]), f"ob{old}", round(timed[old]))
        self.best, self.best_since = n, now

    def save(self, mode):
        data = {"updated": time.time(), "pass_s": round(self.pass_s, 1), "mode": mode,
                "outbounds": {str(n): {**{k: s[k] for k in ("alive", "ms", "via", "avg", "avg_via", "rate", "key")},
                                       **{k: s[k] if mode == "load" and s["alive"] is not False else None
                                          for k in ("weight", "share")},
                                       "selected": n == self.best} for n, s in self.st.items()}}
        os.makedirs(os.path.dirname(obstate.path(self.ctx)), mode=0o700, exist_ok=True)
        atomic_write(obstate.path(self.ctx), json.dumps(data))

    def write_rules(self, ids, pick, mode):
        """Под блокировкой без ожидания: правила на месте, выбор и dead — если изменились или таблицу
        переписала команда (перезапись сбросила бы счётчик roundrobin), затем conntrack мёртвых."""
        with open(self.ctx.lock_path, "w") as lk:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return                              # идёт команда: она сама поставит выбор по файлу состояния
            if cascade.heal(self.ctx, ids):
                self.log("bal_healed")
            dead = [n for n in ids if self.st[n]["alive"] is False]
            text = cascade.selection(self.ctx, pick, dead, obstate.gen(mode))
            if self.applied != (text, cascade.listing(self.ctx)):
                run(["nft", "-f", "-"], input=text)
                self.applied = (text, cascade.listing(self.ctx))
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
        conf_tg = targets(self.ctx)
        if self.tg_seen is not None and conf_tg != self.tg_seen:
            for s in self.st.values():              # новые адреса: прежние подряд-счётчики к ним не относятся
                s.update(recheck=True, fail=0, ok=0)
            self.log("bal_targets", ", ".join(conf_tg))
        self.tg_seen = conf_tg
        tg = resolve_targets(conf_tg)
        live = outbound.states(self.ctx) if ids else {}
        up = {n for n in ids if f"ob{n}" in live}
        res = list(pool.map(lambda n: probe(n, tg) if n in up else (None, None), ids))
        for n, (ms, via) in zip(ids, res, strict=True):
            self.update(n, "|".join(rows[n][1:]), n in up, ms, via, now)   # без имени: переименование — тот же outbound
            v = live.get(f"ob{n}")
            self.traffic(n, v["rx"] + v["tx"] if v else None, now)
        if getattr(self, "gpool", None):
            self.geo_check(ids, rows, self.gpool)
        mode = obstate.mode(self.ctx)
        pick = self.choose(ids, mode, now)
        self.pass_s = time.monotonic() - t0
        self.save(mode)                             # до nft: команда, пересобирающая таблицу, возьмёт свежий выбор
        self.write_rules(ids, pick, mode)
        self.restart_dead(now)

    def geo_check(self, ids, rows, gpool):
        """Страна outbound'а без страны — в фоне (после restore или если при add сервисы не ответили)."""
        try:
            d = geo.read(self.ctx)
        except Exception:                           # noqa: BLE001 — флаг не важнее проб
            return
        for n in ids:
            name, endpoint = rows[n][0], rows[n][1]
            if n not in self.geo_busy and geo.due(d.get(name), endpoint, name):
                self.geo_busy.add(n)
                gpool.submit(self._geo_one, n, name, endpoint)

    def _geo_one(self, n, name, endpoint):
        try:
            geo.detect(self.ctx, name, endpoint)
        except Exception:                           # noqa: BLE001
            pass
        finally:
            self.geo_busy.discard(n)

    def loop(self):
        self.geo_busy = set()
        self.gpool = ThreadPoolExecutor(max_workers=2)
        with ThreadPoolExecutor(max_workers=outbound.MAX_ID) as pool:
            while cascade.active(self.ctx):         # каскад включён или есть закреплённые клиенты
                t0 = time.monotonic()
                try:
                    self.step(pool)
                    self.last_err = None
                except Exception as e:              # noqa: BLE001 — служба не должна падать по кругу
                    msg = ui.error_text(e.key, *e.args_) if isinstance(e, Fail) else f"{type(e).__name__}: {e}"
                    if msg != self.last_err:        # одна строка на ошибку, без повторов каждые 5 с
                        print(msg, flush=True)
                        self.last_err = msg
                until = time.monotonic() + max(1.0, obstate.INTERVAL - (time.monotonic() - t0))
                while not self.wake and time.monotonic() < until:
                    time.sleep(0.2)
                self.wake = False


def serve(ctx):
    """ExecStart службы наблюдателя."""
    obs = None
    # обработчик — до любой работы: SIGUSR1 по умолчанию завершил бы процесс
    signal.signal(signal.SIGUSR1, lambda *_: obs and setattr(obs, "wake", True))
    if cascade.active(ctx) and ctx.configured():
        obs = Observer(ctx)
        obs.loop()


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
    if ui.check_mode():
        ui.check_report(cascade.stage(ctx, check=True, mode=m) if cascade.active(ctx) else "skipped")
        return
    if cascade.active(ctx):
        cascade.stage(ctx, mode=m)              # новый выбор сразу, не дожидаясь прохода наблюдателя; до записи настройки
    c = ctx.config()
    c["balancer"] = m
    ctx.save_config(c)
    if ui.json_mode():
        ui.emit_json({"ok": True, "balancer": m})
    else:
        ui.say("bal_set", t("bal_mode_" + m))

