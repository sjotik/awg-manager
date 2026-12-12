"""Обращения к системе: ключи, применение конфига, служба, ufw, сеть."""

import contextlib
import json
import os
import re
import subprocess
import urllib.request

from . import ui
from .util import Fail, run, run_ok


# ---------- ключи ----------
def genkey(ctx) -> str:
    return run([ctx.proto.tool, "genkey"], env=ctx.proto.env()).strip()


def pubkey(ctx, priv) -> str:
    return run([ctx.proto.tool, "pubkey"], input=priv + "\n", env=ctx.proto.env()).strip()


# ---------- интерфейс ----------
def iface_up(name) -> bool:
    return run_ok(["ip", "link", "show", name])


def apply_conf(ctx):
    """Применяет конфиг к работающему интерфейсу без разрыва соединений (strip + syncconf)."""
    p = ctx.proto
    if not iface_up(ctx.iface):
        ui.warn("iface_down", ctx.iface)
        return
    try:
        stripped = run([p.quick, "strip", ctx.conf_path], env=p.env())
    except subprocess.CalledProcessError:
        raise Fail("conf_unreadable", ctx.conf_path) from None
    if "[Interface]" not in stripped:
        raise Fail("conf_empty", ctx.conf_path)
    run([p.tool, "syncconf", ctx.iface, "/dev/stdin"], input=stripped, env=p.env())


def dump(ctx) -> dict:
    """Состояние пиров своего интерфейса: {pubkey: {'handshake', 'rx', 'tx', 'endpoint'}}."""
    p = ctx.proto
    test_file = os.environ.get("VPNM_DUMP_FILE")    # только для тестов: заданные счётчики
    try:
        out = open(test_file).read() if test_file else run([p.tool, "show", ctx.iface, "dump"], env=p.env())
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    peers = {}
    for i, line in enumerate(out.splitlines()):
        f = line.split("\t")
        if i == 0 or len(f) != 8:      # первая строка — интерфейс (у awg в ней приватный ключ)
            continue
        try:
            peers[f[0]] = {"endpoint": f[2], "handshake": int(f[4]), "rx": int(f[5]), "tx": int(f[6])}
        except ValueError:
            continue
    return peers


# ---------- служба ----------
def systemctl(*args, check=True):
    return run(["systemctl", *args], check=check)


def unit_active(unit) -> bool:
    return run_ok(["systemctl", "is-active", "--quiet", unit])


def unit_enabled(unit) -> bool:
    return run_ok(["systemctl", "is-enabled", "--quiet", unit])


# ---------- ufw ----------
def ufw_present() -> bool:
    return run_ok(["sh", "-c", "command -v ufw"])


def manages_firewall(server: dict) -> bool:
    """У подхваченной установки свои правила NAT и фаервола — менеджер их не трогает."""
    return server.get("managed_firewall", "yes") != "no"


def ufw_add(ctx, port, wan, quiet=False):
    """Правила порта и пересылки. quiet — из postinst: без сообщений, ошибки ufw не прерывают установку."""
    if not ufw_present():
        if not quiet:
            ui.say("ufw_missing")
        return
    tag = ctx.proto.package
    run(["ufw", "allow", f"{port}/udp", "comment", tag], check=not quiet)
    run(["ufw", "route", "allow", "in", "on", ctx.iface, "out", "on", wan, "comment", tag], check=not quiet)
    if quiet:
        return
    ui.say("ufw_added", port, wan)
    if "Status: active" not in run(["ufw", "status"], check=False):
        ui.warn("ufw_inactive")


def ufw_drop(ctx, port, wan):
    if not ufw_present() or not port:
        return
    run(["ufw", "--force", "delete", "allow", f"{port}/udp"], check=False)
    if wan:
        run(["ufw", "--force", "route", "delete", "allow", "in", "on", ctx.iface, "out", "on", wan], check=False)


# ---------- сеть ----------
def default_wan():
    out = run(["ip", "-o", "-4", "route", "show", "to", "default"], check=False)
    m = re.search(r"\bdev (\S+)", out)
    return m.group(1) if m else ""


def interfaces(exclude=()):
    out = run(["ip", "-o", "link", "show"], check=False)
    names = [re.sub(r"@.*", "", ln.split(": ")[1]) for ln in out.splitlines() if ": " in ln]
    return [n for n in names if n != "lo" and n not in exclude]


def udp_port_owner(port) -> str:
    """Кто слушает UDP-порт: строка из ss или пусто."""
    return run(["ss", "-Hulpn", f"sport = :{port}"], check=False).strip()


def public_ip() -> str:
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=5) as r:
            ip = r.read().decode().strip()
            if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
                return ip
    except Exception:
        pass
    wan = default_wan()
    out = run(["ip", "-o", "-4", "addr", "show", "dev", wan], check=False) if wan else ""
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
    return m.group(1) if m else ""


def qr(text):
    if not run_ok(["sh", "-c", "command -v qrencode"]):
        return
    print(run(["qrencode", "-t", "ansiutf8"], input=text), end="")


@contextlib.contextmanager
def temp_swap():
    """Временный swap на 1 ГБ на время сборки, если памяти меньше 1 ГБ и swap нет."""
    swap = None
    try:
        mem_kb = int(open("/proc/meminfo").read().split("MemTotal:")[1].split()[0])
        if mem_kb < 1000000 and not run(["swapon", "--show", "--noheadings"], check=False).strip():
            ui.say("temp_swap")
            swap = "/swapfile-awg-build"
            ok = (subprocess.run(["fallocate", "-l", "1G", swap]).returncode == 0
                  and os.chmod(swap, 0o600) is None
                  and subprocess.run(["mkswap", "-q", swap], capture_output=True).returncode == 0
                  and subprocess.run(["swapon", swap], capture_output=True).returncode == 0)
            if not ok:
                ui.warn("swap_failed")
    except (OSError, IndexError, ValueError):
        pass
    try:
        yield
    finally:
        if swap:
            subprocess.run(["swapoff", swap], capture_output=True)
            if os.path.exists(swap):
                os.unlink(swap)


def apt_install(*pkgs):
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    run(["apt-get", "install", "-y", "-qq", *pkgs], env=env)


def json_dumps(o):
    return json.dumps(o, ensure_ascii=False)
