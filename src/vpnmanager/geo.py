"""Страна outbound'а для флага: IP сервера из конфига outbound'а → страна по открытым сервисам геолокации.

Определяется при outbound add (и outbound geo ИМЯ auto); не вышло — служба каскада повторит позже.
Сервисы бесплатные, без ключа, спрашиваются по очереди до первого ответа; ни один не ответил — страны нет
(в панели нейтральный значок). Страну можно задать вручную (outbound geo ИМЯ КОД); ручная не перезаписывается.

Хранится в etc/outbounds/geo.json: {имя: {"cc": "DE", "src": "ipinfo|...|manual", "endpoint": "..."}};
сменился endpoint (outbound пересоздан с тем же именем) — определяется заново.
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

# (источник, адрес с {ip}, поле с кодом страны в JSON-ответе)
SERVICES = (("ipinfo", "https://ipinfo.io/{ip}/json", "country"),
            ("geojs", "https://get.geojs.io/v1/ip/geo/{ip}.json", "country_code"),
            ("freeipapi", "https://free.freeipapi.com/api/v1/json/{ip}", "countryCode"),
            ("ip-api", "http://ip-api.com/json/{ip}?fields=countryCode", "countryCode"))
TIMEOUT = 4
RETRY_AFTER = 600               # ни один сервис не ответил — повторить не раньше чем через столько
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
    """cc — код страны или None (вернуть автоопределение)."""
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
    """(код, источник) для вывода; запись от прежнего endpoint'а не считается."""
    if not entry:
        return None, None
    if entry.get("src") != "manual" and entry.get("endpoint") != endpoint:
        return None, None
    return entry["cc"], entry["src"]


def endpoint_ip(endpoint: str):
    """IPv4 сервера outbound'а (имя хоста — через DNS); внутренний адрес — None."""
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
    """(код, источник) по первому ответившему сервису или (None, None)."""
    for src, url, field in SERVICES:
        try:
            req = urllib.request.Request(url.format(ip=ip), headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                cc = str(json.loads(r.read(65536)).get(field, "")).upper()
        except (OSError, ValueError, http.client.HTTPException):
            continue
        if CC.fullmatch(cc):
            return cc, src
    return None, None


_tried = {}                     # имя → когда пробовали без результата (в памяти службы)


def due(entry, endpoint, name, now=None) -> bool:
    """Нужно ли определять страну этому outbound'у сейчас."""
    if entry and (entry.get("src") == "manual" or entry.get("endpoint") == endpoint):
        return False
    now = time.monotonic() if now is None else now
    return now - _tried.get((name, endpoint), -RETRY_AFTER) >= RETRY_AFTER


def detect(ctx, name, endpoint):
    """Определить и записать страну outbound'а; возвращает код или None."""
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
