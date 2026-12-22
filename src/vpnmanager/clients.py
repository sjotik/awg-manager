"""Клиенты: add, remove, rename, list, show."""

import os
import re
import time
from datetime import date

from . import conf, netutil, system, ui
from .i18n import t
from .util import Back, Fail, atomic_write

NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,32}")


def valid_name(name) -> bool:
    return bool(NAME_RE.fullmatch(name or "")) and not name.startswith(".")


def used_ipv4(ctx, server) -> set:
    used = {server["server_ip"]}
    for c in ctx.clients():
        used |= netutil.host_ipv4s(c["ips"].split())
    _, peers = conf.parse(open(ctx.conf_path).read())
    for p in peers:
        used |= netutil.host_ipv4s(netutil.ips_of(p.get("AllowedIPs", "")))
    return used


def client_conf_text(ctx, server, cfg, c, dns=None, keepalive=None) -> str:
    from .setup import obfuscation_lines
    addrs = ", ".join(c["ips"].split())
    text = f"[Interface]\nPrivateKey = {c['privatekey']}\nAddress = {addrs}\nDNS = {dns or cfg['default_dns'].replace(',', ', ')}\n"
    if ctx.proto.obfuscation:
        text += obfuscation_lines(server)
    text += f"\n[Peer]\nPublicKey = {server['public_key']}\n"
    if c.get("psk"):
        text += f"PresharedKey = {c['psk']}\n"
    text += (f"Endpoint = {server['endpoint']}:{server['port']}\nAllowedIPs = 0.0.0.0/0\n"
             f"PersistentKeepalive = {keepalive or cfg['keepalive']}\n")
    return text


def add(ctx, name=None, ip=None, dns=None, keepalive=None, route_value=None, fallback=None):
    """Возвращает имя добавленного клиента. Без имени в меню: Enter — Back, 0 — Quit.
    route_value, fallback — маршрут (только awg-manager): без них — cascade."""
    ctx.require_configured()
    server, cfg = ctx.server(), ctx.config()
    asked = name is None
    while True:
        if asked:
            name = ui.ask(t("q_nick"))
            if not name:
                raise Back()
        if not valid_name(name):
            if not asked:
                raise Fail("bad_nick", name)
            ui.retry("bad_nick", name)
            continue
        if ctx.find(name):
            if not asked:
                raise Fail("nick_taken", name)
            ui.retry("nick_taken", name)
            continue
        break

    net = netutil.parse_subnet(server["subnet"])
    used = used_ipv4(ctx, server)
    if ip:
        addr = netutil.parse_ipv4(ip)
        if addr is None or addr not in net or str(addr) in used or addr in (net.network_address, net.broadcast_address):
            raise Fail("bad_ip", ip, server["subnet"], code=2)
        ip = str(addr)
    else:
        ip = netutil.first_free_ip(net, used)
        if not ip:
            raise Fail("no_free_ip", server["subnet"])
    if dns is not None:
        d = netutil.parse_dns(dns)
        if not d:
            raise Fail("bad_dns", code=2)
        dns = ", ".join(d)
    fields = {}
    if ctx.proto.cascade:
        from . import cascade
        fields = cascade.route_fields(ctx, route_value, fallback)
        if ui.check_mode():
            ui.check_report(cascade.stage(ctx, check=True, clients=ctx.clients() + [{"name": name, "ips": f"{ip}/32",
                                                                                     **fields}]))
            return name
        if fields["route"] != "cascade":    # правила с новым клиентом — до записи файлов
            cascade.stage(ctx, clients=ctx.clients() + [{"name": name, "ips": f"{ip}/32", **fields}])
    elif ui.check_mode():
        ui.check_report("skipped")
        return name

    priv = system.genkey(ctx)
    c = {"name": name, "privatekey": priv, "publickey": system.pubkey(ctx, priv), "psk": "",
         "ips": f"{ip}/32", "created": date.today().isoformat(), "source": "created", **fields}
    text = conf.add_peer(open(ctx.conf_path).read(), name, c["publickey"], c["ips"])
    atomic_write(ctx.conf_path, text)
    clients = ctx.clients()
    clients.append(c)
    ctx.save_clients(clients)
    client_text = client_conf_text(ctx, server, cfg, c, dns=dns, keepalive=keepalive)
    atomic_write(ctx.client_conf_path(name), client_text)
    system.apply_conf(ctx)
    if fields.get("route", "cascade") != "cascade":
        from . import cascade
        cascade.sync(ctx, rebuild=False)        # закреплённый при выключенном каскаде: таблица и службы

    if ui.json_mode():
        ui.emit_json({"ok": True, "client": public_view(ctx, c, {}), "config": client_text,
                      "private_key": c["privatekey"]})
    else:
        ui.say("client_added", name, ip)
        if fields.get("route", "cascade") != "cascade":
            from . import cascade
            ui.say("client_route", cascade.brief(cascade.route_views(ctx)[name]))
        ui.say("client_conf", ctx.client_conf_path(name))
        if cfg["qr"] == "yes":
            system.qr(client_text)
    return name


def remove(ctx, name):
    ctx.require_configured()
    c = ctx.find(name) if valid_name(name) else None
    if not c:
        raise Fail("client_not_found", name)
    rest = [x for x in ctx.clients() if x["name"] != name]
    special = ctx.proto.cascade and (c.get("route") or "cascade") != "cascade"
    if ui.check_mode() or special:
        # адрес уходит из групп маршрутов сразу: first_free_ip отдаст его следующему клиенту, и тот не должен
        # унаследовать чужой маршрут до прохода наблюдателя
        from . import cascade
        res = cascade.stage(ctx, check=ui.check_mode(), clients=rest)
        if ui.check_mode():
            ui.check_report(res)
            return
    text = conf.drop_peer(open(ctx.conf_path).read(), c["publickey"])
    atomic_write(ctx.conf_path, text)
    ctx.save_clients(rest)
    ctx.mark_removed(c)
    p = ctx.client_conf_path(name)
    if os.path.exists(p):
        os.unlink(p)
    system.apply_conf(ctx)
    if special:
        from . import cascade
        cascade.sync(ctx, rebuild=False)        # последний закреплённый при выключенном каскаде — таблица снимается
    if ui.json_mode():
        ui.emit_json({"ok": True, "removed": name})
    else:
        ui.say("client_removed", name)


def public_view(ctx, c, live, routes=None) -> dict:
    """Клиент для JSON без ключей. У awg-manager — маршрут (routes — заранее посчитанные cascade.route_views)."""
    st = live.get(c["publickey"], {})
    hs = st.get("handshake", 0)
    v = {"name": c["name"], "ips": c["ips"].split(), "created": c["created"], "source": c["source"] or "created",
         "latest_handshake": hs or None, "rx_bytes": st.get("rx", 0), "tx_bytes": st.get("tx", 0),
         "endpoint": st.get("endpoint") if st.get("endpoint") not in (None, "(none)") else None}
    if ctx.proto.cascade:
        from . import cascade
        v["route"] = (routes if routes is not None else cascade.route_views(ctx))[c["name"]]
    return v


def _routes(ctx):
    if not ctx.proto.cascade:
        return None
    from . import cascade
    return cascade.route_views(ctx)


def list_(ctx):
    ctx.require_configured()
    server = ctx.server()
    live = system.dump(ctx)
    clients = ctx.clients()
    routes = _routes(ctx)
    if ui.json_mode():
        ui.emit_json({"server": {"endpoint": server["endpoint"], "port": int(server["port"]),
                                 "subnet": server["subnet"]},
                      "clients": [public_view(ctx, c, live, routes) for c in clients]})
        return
    ui.say("list_server", server["endpoint"], server["port"], server["subnet"])
    now = int(time.time())
    rows = []
    for c in clients:
        st = live.get(c["publickey"], {})
        hs = st.get("handshake", 0)
        rows.append([c["name"], " ".join(x.split("/")[0] if x.endswith("/32") else x for x in c["ips"].split()),
                     ui.ago(now - hs) if hs else t("never"),
                     ui.fmt_bytes(st.get("rx", 0)), ui.fmt_bytes(st.get("tx", 0)), c["created"],
                     t("src_" + (c["source"] or "created"))])
        if routes is not None:
            from . import cascade
            rows[-1].append(cascade.brief(routes[c["name"]]))
    ui.table(t("list_header") + ([t("list_route")] if routes is not None else []), rows)


def show(ctx, name, what="both"):
    ctx.require_configured()
    c = ctx.find(name) if valid_name(name) else None
    if not c:
        raise Fail("client_not_found", name)
    if not c["privatekey"]:
        raise Fail("no_private_key", name, ctx.prog, name)
    p = ctx.client_conf_path(name)
    if not os.path.exists(p):
        raise Fail("client_conf_missing", name)
    text = open(p).read()
    if ui.json_mode():
        ui.emit_json({"client": public_view(ctx, c, system.dump(ctx)), "config": text, "private_key": c["privatekey"]})
        return
    if what in ("both", "conf"):
        print(text, end="")
    if what in ("both", "qr") and (ctx.config()["qr"] == "yes" or what == "qr"):
        system.qr(text)
