"""Сервисы под управлением панели: какие пакеты проекта установлены, настроены ли, и значения для первичной
настройки нового (подсеть и порт, не пересекающиеся с уже работающим; интерфейс и адрес — от соседа).
"""

import ipaddress
import os

from . import release, system
from .proto import PROTOS
from .store import Ctx
from .util import read_kv
from . import limits


def prog(proto) -> str:
    return os.path.join(proto.root, "bin", proto.package)


def installed(proto) -> bool:
    return os.access(prog(proto), os.X_OK)


def info(proto) -> dict:
    d = {"id": proto.name, "package": proto.package, "title": proto.title, "cascade": proto.cascade,
         "engine": proto.bundled_bins, "installed": installed(proto)}
    if d["installed"]:
        ctx = Ctx(proto)
        d.update(version=release.installed_version(proto.package), configured=ctx.configured(),
                 active=ctx.configured() and system.unit_active(ctx.unit))
    return d


def all_info() -> list:
    return [info(p) for p in PROTOS.values()]


def configured() -> list:
    return [p for p in PROTOS.values() if installed(p) and Ctx(p).configured()]


def endpoint() -> str:
    """Адрес сервера для клиентов: из настроенного сервиса, иначе — определить."""
    for p in configured():
        e = read_kv(Ctx(p).server_path).get("endpoint")
        if e:
            return e
    return ""


def suggest(proto) -> dict:
    """Значения формы первичной настройки сервиса."""
    used_nets, used_ports, wan = [], set(), ""
    for p in configured():
        s = read_kv(Ctx(p).server_path)
        try:
            used_nets.append(ipaddress.ip_network(s.get("subnet", ""), strict=False))
        except ValueError:
            pass
        used_ports.add(s.get("port"))
        wan = wan or s.get("wan_iface", "")
    subnet = next((x for x in limits.SERVICE_SUBNETS
                   if not any(ipaddress.ip_network(x).overlaps(n) for n in used_nets)), limits.SERVICE_SUBNETS[-1])
    port = limits.SERVICE_PORTS[proto.name]
    while port in used_ports or system.udp_port_owner(port):
        port = limits.random_port()
    return {"subnet": subnet, "port": port, "iface": wan or system.default_wan(),
            "ifaces": system.interfaces(exclude=tuple(Ctx(p).iface for p in configured())),
            "endpoint": endpoint() or system.public_ip(), "dns": limits.DEFAULT_DNS}
