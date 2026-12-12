"""IP-адреса и подсети."""

import ipaddress
import re


def parse_subnet(s: str):
    """10.66.66.0/24 → IPv4Network; префикс /16../28, без хостовой части. Ведущие нули допускаются."""
    s = s.strip()
    m = re.fullmatch(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})/(\d{1,2})", s)
    if not m:
        return None
    octets = [int(x, 10) for x in m.groups()[:4]]
    pfx = int(m.group(5), 10)
    if any(o > 255 for o in octets) or not 16 <= pfx <= 28:
        return None
    try:
        return ipaddress.IPv4Network(f"{'.'.join(map(str, octets))}/{pfx}", strict=True)
    except ValueError:
        return None


def parse_ipv4(s: str):
    s = s.strip()
    m = re.fullmatch(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})", s)
    if not m:
        return None
    octets = [int(x, 10) for x in m.groups()]
    if any(o > 255 for o in octets):
        return None
    return ipaddress.IPv4Address(".".join(map(str, octets)))


def parse_dns(s: str):
    """«1.1.1.1, 8.8.8.8» → ['1.1.1.1', '8.8.8.8'] или None."""
    parts = [p for p in re.split(r"[,\s]+", s.strip()) if p]
    out = []
    for p in parts:
        ip = parse_ipv4(p)
        if ip is None:
            return None
        out.append(str(ip))
    return out or None


def valid_endpoint(s: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", s))


def first_free_ip(net, used: set):
    """Первый свободный адрес; первый адрес сети — сервер."""
    for host in list(net.hosts())[1:]:
        if str(host) not in used:
            return str(host)
    return None


def ips_of(allowed: str):
    """Список адресов из AllowedIPs: '10.0.0.2/32, fd00::2/128' → ['10.0.0.2/32', 'fd00::2/128']."""
    return [x.strip() for x in allowed.split(",") if x.strip()]


def host_ipv4s(ips):
    """IPv4-адреса хостов (/32) из списка AllowedIPs — для учёта занятых адресов."""
    out = set()
    for x in ips:
        try:
            n = ipaddress.ip_network(x, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            out.add(str(n.network_address)) if n.prefixlen == 32 else out.update(str(h) for h in n)
    return out
