"""Services managed by the panel: which project packages are installed and configured, and setup defaults
for a new one (subnet and port not clashing with running services; interface and address from a neighbour).
"""

import contextlib
import ipaddress
import os

from . import limits, release, system
from .proto import PROTOS
from .store import Ctx
from .util import read_kv


def prog(proto) -> str:
    return os.path.join(proto.root, "bin", proto.package)


def installed(proto) -> bool:
    return os.access(prog(proto), os.X_OK)


def info(proto) -> dict:
    d = {"id": proto.name, "package": proto.package, "title": proto.title, "cascade": proto.cascade,
         "engine": proto.bundled_bins, "installed": installed(proto)}
    if d["installed"]:
        ctx = Ctx(proto)
        conf = ctx.configured()
        d.update(version=release.installed_version(proto.package), configured=conf,
                 active=conf and system.unit_active(ctx.unit))
    return d


def all_info() -> list:
    return [info(p) for p in PROTOS.values()]


def configured() -> list:
    return [p for p in PROTOS.values() if installed(p) and Ctx(p).configured()]


def endpoint(done=None) -> str:
    """Client-facing server address taken from a configured service, "" if none."""
    return next((e for p in (done or configured()) if (e := read_kv(Ctx(p).server_path).get("endpoint"))), "")


def suggest(proto) -> dict:
    """Defaults for the service setup form."""
    done = configured()
    used_nets, used_ports, wan = [], set(), ""
    for p in done:
        s = read_kv(Ctx(p).server_path)
        with contextlib.suppress(ValueError):
            used_nets.append(ipaddress.ip_network(s.get("subnet", ""), strict=False))
        used_ports.add(s.get("port"))
        wan = wan or s.get("wan_iface", "")
    subnet = next((x for x in limits.SERVICE_SUBNETS
                   if not any(ipaddress.ip_network(x).overlaps(n) for n in used_nets)), limits.SERVICE_SUBNETS[-1])
    port = limits.SERVICE_PORTS[proto.name]
    while port in used_ports or system.udp_port_owner(port):
        port = limits.random_port()
    return {"subnet": subnet, "port": port, "iface": wan or system.default_wan(),
            "ifaces": system.interfaces(exclude=tuple(Ctx(p).iface for p in done)),
            "endpoint": endpoint(done) or system.public_ip(), "dns": limits.DEFAULT_DNS}
