"""Состояние наблюдателя каскада для остальных модулей: режим балансера, файл состояния, выбор по нему.

Отдельно от balancer.py, чтобы каскад и outbound'ы читали состояние без взаимного импорта.
"""

import json
import time

MODES = ("ping", "random", "roundrobin")
INTERVAL = 5                    # секунд между проходами наблюдателя


def path(ctx) -> str:
    return f"/run/{ctx.proto.package}/balancer.json"


def unit(ctx) -> str:
    return f"{ctx.proto.package}-balancer.service"


def mode(ctx) -> str:
    m = ctx.config().get("balancer", "ping")
    return m if m in MODES else "ping"


def gen(ctx) -> str:
    """Генератор numgen для выбора: по кругу — inc, иначе random (ping до следующего этапа — тоже random)."""
    return "inc" if mode(ctx) == "roundrobin" else "random"


def read(ctx, fresh=True) -> dict:
    """{номер outbound'а: {'alive', 'ms', 'via'}}. fresh — только если наблюдатель писал недавно
    (с учётом длительности его прохода); иначе пусто."""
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


def choice(ctx, ids) -> tuple:
    """(живые, мёртвые, numgen) для таблицы каскада по состоянию наблюдателя; непроверенные — живые
    (решит первая проба)."""
    st = read(ctx)
    alive = [n for n in ids if st.get(n, {}).get("alive") is not False]
    return alive, [n for n in ids if n not in alive], gen(ctx)
