"""Cascade watcher state for other modules: balancer mode, state file, selection by it.

Kept apart from balancer.py so cascade and outbound read the state without circular imports.
"""

import json
import time

MODES = ("ping", "random", "roundrobin", "load")
INTERVAL = 5                    # seconds between watcher passes
STALE_PASSES, STALE_GRACE = 3, 10   # state older than 3 passes + 10 s is stale
CLOCK_BACK = 60                 # tolerate the clock stepping back


def path(ctx) -> str:
    return f"/run/{ctx.proto.package}/balancer.json"


def unit(ctx) -> str:
    return f"{ctx.proto.package}-balancer.service"


def mode(ctx) -> str:
    m = ctx.config().get("balancer", "ping")
    return m if m in MODES else "ping"


def gen(m: str) -> str:
    """nft numgen for mode m: inc for roundrobin, else random (ping until the fastest is known)."""
    return "inc" if m == "roundrobin" else "random"


def read(ctx, fresh=True) -> dict:
    """{outbound no.: {'alive', 'ms', 'via', 'avg', 'avg_via', 'rate', 'weight', 'share', 'key', 'selected'}}.
    With fresh, {} unless the watcher wrote recently (allowing for the length of its pass)."""
    try:
        with open(path(ctx)) as f:
            data = json.load(f)
        age = time.time() - float(data.get("updated", 0))
        limit = STALE_PASSES * max(INTERVAL, float(data.get("pass_s", 0))) + STALE_GRACE
        if fresh and not -CLOCK_BACK < age < limit:
            return {}
        return {int(k): v for k, v in data.get("outbounds", {}).items() if isinstance(v, dict)}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def selected(ctx, ids, st=None, m=None):
    """The fastest outbound picked by the watcher: only in ping mode and while alive, else None."""
    st = read(ctx) if st is None else st
    if (m or mode(ctx)) != "ping":
        return None
    return next((n for n in ids if st.get(n, {}).get("selected") and st[n].get("alive") is not False), None)


def choice(ctx, ids, m=None) -> tuple:
    """({target of new connections: weight}, dead, numgen) for the cascade table from the watcher state.
    Unprobed counts as alive. ping: the picked fastest; load: watcher shares. m overrides the configured mode
    (balancer MODE applies rules before saving the setting)."""
    m = m or mode(ctx)
    st = read(ctx)
    live = [n for n in ids if st.get(n, {}).get("alive") is not False]
    best = selected(ctx, ids, st, m)
    pick = {best: 1} if best is not None else dict.fromkeys(live, 1)
    if m == "load" and live and all(isinstance(st.get(n, {}).get("weight"), int) for n in live):
        pick = {n: st[n]["weight"] for n in live}
    return pick, [n for n in ids if n not in live], gen(m)
