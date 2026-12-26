"""Cascade watcher (awg-manager-balancer unit): probes outbounds, tracks alive/dead, picks routes for new connections.

Probes run inside each tunnel (socket bound to the outbound interface and carrying its mark) to external
targets (default 1.1.1.1, 8.8.8.8): ICMP echo to all at once, then TCP connect to port 443 if ICMP is filtered.
Pinging the tunnel peer is useless: it answers even when the exit has lost its internet.

alive → dead after FAIL_N failed probes in a row, dead → alive after OK_N good ones; an unprobed outbound is
decided by its first probe, a vanished interface is dead at once. Modes:
- ping: new connections use the fastest by smoothed latency (EWMA of one probe method); switch only if another
  is clearly faster (SWITCH_MS and SWITCH_PCT), probes cleanly and the current one held for HOLD. The fastest is
  tracked in every mode so switching to ping is instant.
- load: shares inversely proportional to interface rate + LOAD_FLOOR (idle ones split evenly, none gets 0),
  unknown rate gets the mean share; one share is capped at LOAD_CAP equal shares (rate shows traffic, not
  saturation, so a slow exit at its ceiling would otherwise look idle and take everything).
- random / roundrobin: all live outbounds.
Each pass writes the state file, then (if changed) pick, dead set and client route groups in one nft transaction;
TCP of dead outbounds is reset, their UDP/ICMP conntrack entries are deleted so flows move. Pinned clients go
back to a revived outbound for new connections only. Cascade rules are verified and restored (nft flush,
systemd-networkd dropping foreign ip rules). nft writes take the shared lock without waiting. An outbound dead
longer than RESTART_AFTER gets its unit restarted (lost interface, changed Endpoint DNS), at most every
RESTART_EVERY.
"""

import errno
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

FAIL_N = 3                      # failed probes in a row → dead
OK_N = 6                        # good probes in a row → alive again (~30 s): a flapping outbound gets no new connections
ICMP_TIMEOUT = 1.0
TCP_TIMEOUT = 2.0
TCP_PORT = 443
EWMA = 0.3                      # weight of a new sample in smoothed latency and rate
SWITCH_MS = 20                  # ping mode: another outbound must be faster by at least this many ms
SWITCH_PCT = 0.3                # ... and by this share of the current latency
HOLD = 30                       # ... and the current one held for this many seconds
LOAD_FLOOR = 125_000            # load mode: 1 Mbit/s, the rate at which load starts moving shares
LOAD_CAP = 3                    # load mode: one share is at most this many equal shares
LOAD_TOTAL = 1000               # load mode: sum of nft weights (share precision)
RESTART_AFTER = 60
RESTART_EVERY = 300
SO_MARK = 36                    # socket.SO_MARK is missing in some Python builds
SOL_RAW, ICMP_FILTER = 255, 1   # raw socket ICMP type filter: echo reply only
DEFAULT_TARGETS = "1.1.1.1,8.8.8.8"
MAX_TARGETS = 4
IPS_PER_HOST = 2                # resolved addresses used per probe host name
RESOLVE_EVERY = 300             # seconds between re-resolving probe host names
ICMP_PAYLOAD = 16
WAKE_POLL = 0.2                 # seconds between checks for an early wake-up (SIGUSR1)
MIN_PAUSE = 1.0
GEO_WORKERS = 2
HOST = re.compile(r"(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))*\.[a-z][a-z0-9-]{0,62}(?<!-)")


def targets(ctx) -> list:
    return parse_targets(ctx.config().get("probe_targets", "")) or DEFAULT_TARGETS.split(",")


def local_addresses() -> set:
    return set(re.findall(r"\binet ([0-9.]+)/", run(["ip", "-4", "-o", "addr", "show"], check=False) or ""))


def bad_target_ip(x: str, local=()) -> bool:
    """Own and loopback addresses would answer outside the tunnel; broadcast, multicast and reserved ones
    never answer. Private addresses are fine (networks behind an exit)."""
    ip = ipaddress.IPv4Address(x)
    return (x in local or ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local
            or ip.is_reserved or ip == ipaddress.IPv4Address("255.255.255.255"))


def parse_targets(value: str, local=()):
    """1–MAX_TARGETS distinct IPv4 addresses or host names, else None; names are resolved later by the service."""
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
    if not d or len(d) > MAX_TARGETS or len(set(d)) != len(d):
        return None
    return d


_resolved = {}                  # name → (time, [IPv4]); the last good answer survives DNS failures


def resolve_targets(tgts, local=None, now=None) -> list:
    """Probe targets → IPv4 list. Names are resolved every RESOLVE_EVERY (the previous answer is kept on
    failure); own and reserved addresses are dropped."""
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
                got = [a for a in got if not bad_target_ip(a, local)][:IPS_PER_HOST]
                if got:
                    ips = got
            except OSError:
                pass                                # DNS down: keep the previous answer
            _resolved[tg] = (now, ips)
        out.extend(ips)
    # nothing resolved and no IPv4 given: probe the defaults rather than declare every outbound dead
    return list(dict.fromkeys(out)) or DEFAULT_TARGETS.split(",")


# ---------- probes ----------
def _checksum(b: bytes) -> int:
    s = sum(struct.unpack(f"!{len(b) // 2}H", b))
    s = (s >> 16) + (s & 0xFFFF)
    return ~(s + (s >> 16)) & 0xFFFF


def _bind(s, n):
    s.setsockopt(socket.SOL_SOCKET, SO_MARK, cascade.mark(n))
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, f"ob{n}".encode())


def icmp_ms(n: int, tgts, timeout=ICMP_TIMEOUT):
    """ICMP echo to all targets at once through outbound n; ms to the first reply or None."""
    ident, seq = random.randint(1, 0xFFFF), random.randint(1, 0xFFFF)
    body = os.urandom(ICMP_PAYLOAD)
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
    """TCP connects to TCP_PORT of all targets through outbound n; ms to the first answer or None.
    A refused connection is an answer too: the exit has internet."""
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
                if s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) in (0, errno.ECONNREFUSED):
                    return (time.monotonic() - t0) * 1000
                pending.remove(s)
    except OSError:
        pass
    finally:
        for s in socks:
            s.close()
    return None


def probe(n: int, tgts) -> tuple:
    """(ms, 'icmp'|'tcp') or (None, None)."""
    ms = icmp_ms(n, tgts)
    if ms is not None:
        return ms, "icmp"
    ms = tcp_ms(n, tgts)
    return (ms, "tcp") if ms is not None else (None, None)


# ---------- watcher ----------
class Observer:
    def __init__(self, ctx):
        self.ctx = ctx
        # no.: {alive, fail, ok, ms, via (last probe); avg, avg_via (smoothed latency and its method);
        #       bytes, bytes_t, rate (interface counter, when read, smoothed bytes/s); weight, share (nft weight, %);
        #       key, dead_since, restarted, probed}
        self.st = {}
        self.flush = set()          # dead outbounds whose conntrack entries are not deleted yet
        self.applied = None         # (selection text, table after it): unchanged → not rewritten
        self.last_err = None
        self.pass_s = 0.0
        self.best, self.best_since = None, 0.0     # the fastest (used in ping mode)
        self.tg_seen = None         # previous probe targets: on change the next probe decides liveness
        self.wake = False           # SIGUSR1 (config set probe_targets): run a pass right away
        self.gpool, self.geo_busy = None, set()
        for n, v in obstate.read(ctx, fresh=False).items():   # keep alive/dead across service restarts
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
            s["key"] = key                          # pre-0.3 signature (with the name): same outbound
        if s is None or s["key"] != key:            # new, or removed and re-added under the same number
            s = self._new(n, key)
        was = s["alive"]
        if not up:
            # a vanished interface probed by this process is dead at once; an unprobed one (new, after a
            # watcher restart, restore or boot) gets FAIL_N passes to come up
            s.update(fail=s["fail"] + 1, ok=0, ms=None, via=None)
            if s["probed"] or s["fail"] >= FAIL_N:
                s["alive"] = False
        else:
            s["probed"] = True
            if ms is None:
                s.update(fail=s["fail"] + 1, ok=0, ms=None, via=None)
            else:
                # smoothed latency; ICMP and TCP are not mixed (a method change restarts the average)
                avg = ms if s["avg"] is None or s["avg_via"] != via else EWMA * ms + (1 - EWMA) * s["avg"]
                s.update(ok=s["ok"] + 1, fail=0, ms=round(ms, 1), via=via, avg=round(avg, 1), avg_via=via)
            if was is None or s.pop("recheck", False):     # new, or probe targets changed: decide now
                s["alive"] = ms is not None
            elif was and s["fail"] >= FAIL_N:
                s["alive"] = False
            elif not was and s["ok"] >= OK_N:
                s["alive"] = True
        if not s["alive"]:
            s.update(avg=None, avg_via=None)        # latency starts over when it comes back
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
        """Where new connections go: {no.: weight}; see the module docstring."""
        alive = [n for n in ids if self.st[n]["alive"] is not False]
        timed = {n: self.st[n]["avg"] for n in alive if self.st[n]["alive"] and self.st[n]["avg"] is not None}
        cur = self.best if self.best in timed else None
        if not timed:
            self.best = None                        # nothing measured yet: random for now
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
        """Smoothed interface rate (rx + tx) since the last pass. cnt None: no interface, rate unknown;
        a smaller counter (interface recreated) starts over."""
        s = self.st[n]
        if cnt is None:
            s.update(bytes=None, bytes_t=None, rate=None)
            return
        if s["bytes"] is not None and cnt >= s["bytes"] and now > s["bytes_t"]:
            r = (cnt - s["bytes"]) / (now - s["bytes_t"])
            s["rate"] = round(r if s["rate"] is None else EWMA * r + (1 - EWMA) * s["rate"])
        s.update(bytes=cnt, bytes_t=now)

    def weights(self, alive) -> dict:
        """Load weights of live outbounds (out of LOAD_TOTAL, at least 1); percent share in st[n]['share']."""
        if not alive:
            return {}
        known = {n: 1 / (self.st[n]["rate"] + LOAD_FLOOR) for n in alive if self.st[n]["rate"] is not None}
        mean = sum(known.values()) / len(known) if known else 1.0
        p = {n: known.get(n, mean) for n in alive}
        p = {n: v / sum(p.values()) for n, v in p.items()}
        cap, fixed = LOAD_CAP / len(alive), set()
        while True:                                 # redistribute the excess above the cap proportionally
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
        if mode == "ping":                          # other modes do not use the fastest: stay quiet
            if old is None:
                self.log("bal_selected", f"ob{n}", round(timed[n]))
            else:
                self.log("bal_switched", f"ob{n}", round(timed[n]), f"ob{old}", round(timed[old]))
        self.best, self.best_since = n, now

    def save(self, mode):
        def entry(n, s):
            return {**{k: s[k] for k in ("alive", "ms", "via", "avg", "avg_via", "rate", "key")},
                    **{k: s[k] if mode == "load" and s["alive"] is not False else None for k in ("weight", "share")},
                    "selected": n == self.best}
        data = {"updated": time.time(), "pass_s": round(self.pass_s, 1), "mode": mode,
                "outbounds": {str(n): entry(n, s) for n, s in self.st.items()}}
        os.makedirs(os.path.dirname(obstate.path(self.ctx)), mode=0o700, exist_ok=True)
        atomic_write(obstate.path(self.ctx), json.dumps(data))

    def write_rules(self, ids, pick, mode):
        """Under a non-blocking lock: heal rules, write pick and dead set if they changed or a command rewrote the
        table (rewriting resets the roundrobin counter), then flush conntrack of dead outbounds."""
        with open(self.ctx.lock_path, "w") as lk:
            try:
                fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return                              # a command is running; it applies the pick from the state file
            if cascade.heal(self.ctx, ids):
                self.log("bal_healed")
            dead = [n for n in ids if self.st[n]["alive"] is False]
            text = cascade.selection(self.ctx, pick, dead, obstate.gen(mode))
            if self.applied != (text, cascade.listing(self.ctx)):
                run(["nft", "-f", "-"], input=text)
                self.applied = (text, cascade.listing(self.ctx))
            for n in sorted(self.flush & set(dead)):   # TCP is reset by the dead-set reject rule
                for proto in ("udp", "icmp"):
                    run(["conntrack", "-D", "-p", proto, "--mark", f"{cascade.mark(n)}/{cascade.MASK}"],
                        check=False)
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
            for s in self.st.values():              # new targets: old streak counters do not apply
                s.update(recheck=True, fail=0, ok=0)
            self.log("bal_targets", ", ".join(conf_tg))
        self.tg_seen = conf_tg
        tg = resolve_targets(conf_tg)
        live = outbound.states(self.ctx) if ids else {}
        up = {n for n in ids if f"ob{n}" in live}
        res = list(pool.map(lambda n: probe(n, tg) if n in up else (None, None), ids))
        for n, (ms, via) in zip(ids, res, strict=True):
            self.update(n, "|".join(rows[n][1:]), n in up, ms, via, now)   # no name: a rename is the same outbound
            v = live.get(f"ob{n}")
            self.traffic(n, v["rx"] + v["tx"] if v else None, now)
        if self.gpool:
            self.geo_check(ids, rows, self.gpool)
        mode = obstate.mode(self.ctx)
        pick = self.choose(ids, mode, now)
        self.pass_s = time.monotonic() - t0
        self.save(mode)                             # before nft: a command rebuilding the table reads the fresh pick
        self.write_rules(ids, pick, mode)
        self.restart_dead(now)

    def geo_check(self, ids, rows, gpool):
        """Background country lookup for outbounds without one (after restore, or when add got no answer)."""
        try:
            d = geo.read(self.ctx)
        except Exception:                           # noqa: BLE001 - a flag never breaks probing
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
        self.gpool = ThreadPoolExecutor(max_workers=GEO_WORKERS)
        with ThreadPoolExecutor(max_workers=outbound.MAX_ID) as pool:
            while cascade.active(self.ctx):         # cascade on, or pinned clients exist
                t0 = time.monotonic()
                try:
                    self.step(pool)
                    self.last_err = None
                except Exception as e:              # noqa: BLE001 - the service must not crash-loop
                    msg = ui.error_text(e.key, *e.args_) if isinstance(e, Fail) else f"{type(e).__name__}: {e}"
                    if msg != self.last_err:        # log each error once, not every pass
                        print(msg, flush=True)
                        self.last_err = msg
                until = time.monotonic() + max(MIN_PAUSE, obstate.INTERVAL - (time.monotonic() - t0))
                while not self.wake and time.monotonic() < until:
                    time.sleep(WAKE_POLL)
                self.wake = False


def serve(ctx):
    """ExecStart of the watcher unit."""
    obs = None
    # install the handler first: SIGUSR1 terminates the process by default
    signal.signal(signal.SIGUSR1, lambda *_: obs and setattr(obs, "wake", True))
    if cascade.active(ctx) and ctx.configured():
        obs = Observer(ctx)
        obs.loop()


# ---------- balancer command ----------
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
        cascade.stage(ctx, mode=m)              # apply the new pick now, before saving the setting
    c = ctx.config()
    c["balancer"] = m
    ctx.save_config(c)
    if ui.json_mode():
        ui.emit_json({"ok": True, "balancer": m})
    else:
        ui.say("bal_set", t("bal_mode_" + m))

