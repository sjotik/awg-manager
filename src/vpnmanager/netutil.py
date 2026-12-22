"""IP addresses and subnets."""

import ipaddress
import itertools
import re

SUBNET_PREFIX = (16, 28)        # allowed VPN subnet sizes
_IPV4 = r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})"


def parse_ipv4(s: str):
    """Dotted IPv4 (leading zeros allowed) → IPv4Address or None."""
    m = re.fullmatch(_IPV4, s.strip())
    octets = [int(x, 10) for x in m.groups()] if m else [256]
    return None if any(o > 255 for o in octets) else ipaddress.IPv4Address(".".join(map(str, octets)))


def parse_subnet(s: str):
    """10.66.66.0/24 → IPv4Network; prefix within SUBNET_PREFIX, no host bits."""
    addr, _, pfx = s.strip().partition("/")
    ip = parse_ipv4(addr)
    if ip is None or not pfx.isdigit() or len(pfx) > 2 or not SUBNET_PREFIX[0] <= int(pfx) <= SUBNET_PREFIX[1]:
        return None
    try:
        return ipaddress.IPv4Network(f"{ip}/{int(pfx)}", strict=True)
    except ValueError:
        return None


def parse_dns(s: str):
    """"1.1.1.1, 8.8.8.8" → ['1.1.1.1', '8.8.8.8'], None if any entry is invalid."""
    ips = [parse_ipv4(p) for p in re.split(r"[,\s]+", s.strip()) if p]
    return None if not ips or None in ips else [str(ip) for ip in ips]


def valid_endpoint(s: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", s))


def first_free_ip(net, used: set):
    """First free host address; the first one belongs to the server."""
    return next((str(h) for h in itertools.islice(net.hosts(), 1, None) if str(h) not in used), None)


def ips_of(allowed: str):
    """AllowedIPs string → list: '10.0.0.2/32, fd00::2/128' → ['10.0.0.2/32', 'fd00::2/128']."""
    return [x.strip() for x in allowed.split(",") if x.strip()]


def host_ipv4s(ips):
    """IPv4 addresses covered by AllowedIPs entries, to know which addresses are taken."""
    out = set()
    for x in ips:
        try:
            n = ipaddress.ip_network(x, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            out.update(str(h) for h in n)
    return out
