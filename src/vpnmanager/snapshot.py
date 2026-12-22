"""Internal command _snapshot: server state as one JSON for the web panel.

Collects the --json output of status, list, outbound list and balancer in one process (the panel polls every
few seconds). Parts come from the commands themselves, so the snapshot always matches the CLI. A failing part
does not break the others: it becomes {"error", "message"}.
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
