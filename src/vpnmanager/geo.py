"""Outbound country for the flag: server IP from the outbound config → country via public geo-IP services.

Detected on outbound add (and outbound geo NAME auto); on failure the cascade service retries later. The free,
keyless services are asked in turn until one answers; none → no country (neutral icon in the panel). A manual
country (outbound geo NAME CODE) is never overwritten.

Stored in etc/outbounds/geo.json: {name: {"cc": "DE", "src": "ipinfo|...|manual", "endpoint": "..."}};
a changed endpoint (outbound recreated under the same name) triggers a new lookup.
"""
import http.client
import ipaddress
import json
import os
import re
import socket
import time
import urllib.request

from .util import atomic_write

# (source, URL with {ip}, JSON field holding the country code)
SERVICES = (("ipinfo", "https://ipinfo.io/{ip}/json", "country"),
            ("geojs", "https://get.geojs.io/v1/ip/geo/{ip}.json", "country_code"),
            ("freeipapi", "https://free.freeipapi.com/api/v1/json/{ip}", "countryCode"),
            ("ip-api", "http://ip-api.com/json/{ip}?fields=countryCode", "countryCode"))
TIMEOUT = 4
RETRY_AFTER = 600               # seconds before retrying when no service answered
MAX_REPLY = 64 << 10
USER_AGENT = "Mozilla/5.0"
CC = re.compile(r"[A-Z]{2}")


def path(ctx) -> str:
    return os.path.join(ctx.etc, "outbounds", "geo.json")


def read(ctx) -> dict:
    try:
        with open(path(ctx)) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(v, dict) and CC.fullmatch(str(v.get("cc", "")))} \
        if isinstance(d, dict) else {}


def write(ctx, d: dict):
    atomic_write(path(ctx), json.dumps(d, ensure_ascii=False, sort_keys=True, indent=1) + "\n")


def set_manual(ctx, name: str, cc):
    """cc: country code, or None to go back to detection."""
    d = read(ctx)
    if cc is None:
        d.pop(name, None)
    else:
        d[name] = {"cc": cc, "src": "manual", "endpoint": ""}
    write(ctx, d)


def forget(ctx, name: str):
    d = read(ctx)
    if d.pop(name, None) is not None:
        write(ctx, d)


def rename(ctx, old: str, new: str):
    d = read(ctx)
    if old in d:
        d[new] = d.pop(old)
        write(ctx, d)


def country(entry, endpoint) -> tuple:
    """(code, source) for display; an entry for a previous endpoint does not count."""
    if not entry:
        return None, None
    if entry.get("src") != "manual" and entry.get("endpoint") != endpoint:
        return None, None
    return entry["cc"], entry["src"]


def endpoint_ip(endpoint: str):
    """Public IPv4 of the outbound server (host names resolved), None for private addresses."""
    host = endpoint.rsplit(":", 1)[0].strip("[]")
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError:
        try:
            ip = ipaddress.IPv4Address(socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0])
        except (OSError, ValueError, IndexError):
            return None
    return str(ip) if ip.is_global else None


def lookup(ip: str):
    """(code, source) from the first service that answers, or (None, None)."""
    for src, url, field in SERVICES:
        try:
            req = urllib.request.Request(url.format(ip=ip),
                                         headers={"Accept": "application/json", "User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                cc = str(json.loads(r.read(MAX_REPLY)).get(field, "")).upper()
        except (OSError, ValueError, http.client.HTTPException):
            continue
        if CC.fullmatch(cc):
            return cc, src
    return None, None


_tried = {}                     # (name, endpoint) → last failed attempt (in service memory)


def due(entry, endpoint, name, now=None) -> bool:
    """Is a lookup due for this outbound now."""
    if entry and (entry.get("src") == "manual" or entry.get("endpoint") == endpoint):
        return False
    now = time.monotonic() if now is None else now
    return now - _tried.get((name, endpoint), -RETRY_AFTER) >= RETRY_AFTER


def detect(ctx, name, endpoint):
    """Detect and store the outbound country; returns the code or None."""
    _tried[(name, endpoint)] = time.monotonic()
    ip = endpoint_ip(endpoint)
    cc, src = lookup(ip) if ip else (None, None)
    if not cc:
        return None
    d = read(ctx)
    cur = d.get(name)
    if cur and (cur.get("src") == "manual" or cur.get("endpoint") == endpoint):
        return cur["cc"]
    d[name] = {"cc": cc, "src": src, "endpoint": endpoint}
    write(ctx, d)
    return cc
