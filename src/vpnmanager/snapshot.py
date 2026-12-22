"""Служебная команда _snapshot: состояние сервера одним JSON для веб-панели.

Собирает то же, что выводят status, list, outbound list и balancer с --json, за один запуск программы:
панель обновляет обзор раз в несколько секунд, и пять отдельных запусков стоили бы впятеро дороже.
Части берутся из самих команд (их вывод перехватывается), поэтому снимок никогда не расходится с CLI.
Ошибка одной части не роняет остальные: на её месте {"error", "message"}.
"""

import io
import json
import time
from contextlib import redirect_stdout

from . import balancer, clients, manage, outbound, ui
from .util import Fail


def _part(fn) -> dict:
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            fn()
    except Fail as e:
        return {"error": e.key, "message": ui.error_text(e.key, *e.args_)}
    try:
        data = json.loads(buf.getvalue() or "{}")
    except ValueError:
        return {"error": "bad_output", "message": buf.getvalue()[:200]}
    data.pop("schema", None)
    return data


def snapshot(ctx):
    ui.set_mode(json_mode=True, yes=True)
    out = {"generated_at": int(time.time()), "status": _part(lambda: manage.status(ctx)).get("status")}
    if ctx.configured():
        out["clients"] = _part(lambda: clients.list_(ctx))
        if ctx.proto.cascade:
            out["outbounds"] = _part(lambda: outbound.list_(ctx)).get("outbounds", [])
            out["balancer"] = _part(lambda: balancer.show(ctx))
    ui.emit_json(out)
