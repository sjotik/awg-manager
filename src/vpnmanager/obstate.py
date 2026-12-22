"""Состояние наблюдателя каскада для остальных модулей: режим балансера, файл состояния, выбор по нему.

Отдельно от balancer.py, чтобы каскад и outbound'ы читали состояние без взаимного импорта.
"""

import json
import time

MODES = ("ping", "random", "roundrobin", "load")
INTERVAL = 5                    # секунд между проходами наблюдателя


def path(ctx) -> str:
    return f"/run/{ctx.proto.package}/balancer.json"


def unit(ctx) -> str:
    return f"{ctx.proto.package}-balancer.service"


def mode(ctx) -> str:
    m = ctx.config().get("balancer", "ping")
    return m if m in MODES else "ping"


def gen(m: str) -> str:
    """Генератор numgen для выбора в режиме m: по кругу — inc, иначе random (ping, пока самый быстрый не известен)."""
    return "inc" if m == "roundrobin" else "random"


def read(ctx, fresh=True) -> dict:
    """{номер outbound'а: {'alive', 'ms', 'via', 'avg', 'avg_via', 'rate', 'weight', 'share', 'key', 'selected'}}.
    fresh — только если наблюдатель писал недавно (с учётом длительности его прохода); иначе пусто."""
    try:
        with open(path(ctx)) as f:
            data = json.load(f)
        age = time.time() - float(data.get("updated", 0))
        limit = 3 * max(INTERVAL, float(data.get("pass_s", 0))) + 10
        if fresh and not -60 < age < limit:          # часы могли шагнуть назад
            return {}
        return {int(k): v for k, v in data.get("outbounds", {}).items() if isinstance(v, dict)}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def selected(ctx, ids, st=None, m=None):
    """Выбранный самый быстрый — только в режиме ping и пока он жив, иначе None. m — режим (по умолчанию из настроек)."""
    st = read(ctx) if st is None else st
    if (m or mode(ctx)) != "ping":
        return None
    return next((n for n in ids if st.get(n, {}).get("selected") and st[n].get("alive") is not False), None)


def choice(ctx, ids, m=None) -> tuple:
    """({куда новые соединения: вес}, мёртвые, numgen) для таблицы каскада по состоянию наблюдателя;
    непроверенные — живые (решит первая проба). Режим ping — самый быстрый, если наблюдатель его выбрал;
    load — доли наблюдателя. m — режим (balancer MODE ставит правила до записи настройки)."""
    m = m or mode(ctx)
    st = read(ctx)
    live = [n for n in ids if st.get(n, {}).get("alive") is not False]
    best = selected(ctx, ids, st, m)
    pick = {best: 1} if best is not None else dict.fromkeys(live, 1)
    if m == "load" and live and all(isinstance(st.get(n, {}).get("weight"), int) for n in live):
        pick = {n: st[n]["weight"] for n in live}       # доли наблюдателя; у нового ещё нет — поровну
    return pick, [n for n in ids if n not in live], gen(m)
