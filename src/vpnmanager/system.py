"""System calls: keys, applying the config, units, ufw, network."""

import contextlib
import json
import os
import re
import shutil
import subprocess
import urllib.request

from . import ui
from .util import Fail, run, run_ok

PUBLIC_IP_URL = "https://api.ipify.org"
PUBLIC_IP_TIMEOUT = 5
BUILD_MIN_RAM_KB = 1_000_000        # less RAM and no swap: add a temporary swap file for the build
BUILD_SWAP_SIZE = "1G"
BUILD_SWAP_FILE = "/swapfile-awg-build"
DUMP_PEER_FIELDS = 8            # peer line of `wg show IFACE dump`; `wg show all dump` prefixes the interface


# ---------- keys ----------
def genkey(ctx) -> str:
    return run([ctx.proto.tool, "genkey"], env=ctx.proto.env()).strip()


def pubkey(ctx, priv) -> str:
    return run([ctx.proto.tool, "pubkey"], input=priv + "\n", env=ctx.proto.env()).strip()


# ---------- interface ----------
def iface_up(name) -> bool:
    return run_ok(["ip", "link", "show", name])


def apply_conf(ctx):
    """Apply the config to the running interface without dropping connections (strip + syncconf)."""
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


def dump(ctx, iface=None) -> dict:
    """Peers of our (or the given) interface: {pubkey: {'handshake', 'rx', 'tx', 'endpoint'}}."""
    p = ctx.proto
    test_file = os.environ.get("VPNM_DUMP_FILE")    # tests only: given counters
    try:
        if test_file:
            with open(test_file) as f:
                out = f.read()
        else:
            out = run([p.tool, "show", iface or ctx.iface, "dump"], env=p.env())
    except (subprocess.CalledProcessError, FileNotFoundError):
        return {}
    peers = {}
    for line in out.splitlines()[1:]:       # line 1 is the interface (holds the private key)
        f = line.split("\t")
        if len(f) != DUMP_PEER_FIELDS:
            continue
        try:
            peers[f[0]] = {"endpoint": f[2], "handshake": int(f[4]), "rx": int(f[5]), "tx": int(f[6])}
        except ValueError:
            continue
    return peers


# ---------- units ----------
def systemctl(*args, check=True):
    return run(["systemctl", *args], check=check)


def unit_active(unit) -> bool:
    return run_ok(["systemctl", "is-active", "--quiet", unit])


def unit_enabled(unit) -> bool:
    return run_ok(["systemctl", "is-enabled", "--quiet", unit])


# ---------- ufw ----------
def ufw_present() -> bool:
    return bool(shutil.which("ufw"))


def manages_firewall(server: dict) -> bool:
    """An imported install keeps its own NAT and firewall rules; the manager leaves them alone."""
    return server.get("managed_firewall", "yes") != "no"


def ufw_add(ctx, port, wan, quiet=False):
    """Port and forwarding rules. quiet (postinst): no messages, ufw errors do not abort the install."""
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


# ---------- network ----------
def default_wan():
    out = run(["ip", "-o", "-4", "route", "show", "to", "default"], check=False)
    m = re.search(r"\bdev (\S+)", out)
    return m.group(1) if m else ""


def interfaces(exclude=()):
    out = run(["ip", "-o", "link", "show"], check=False)
    names = [re.sub(r"@.*", "", ln.split(": ")[1]) for ln in out.splitlines() if ": " in ln]
    return [n for n in names if n != "lo" and n not in exclude]


def udp_port_owner(port) -> str:
    """Who listens on the UDP port: the ss line, or ""."""
    return run(["ss", "-Hulpn", f"sport = :{port}"], check=False).strip()


def public_ip() -> str:
    try:
        with urllib.request.urlopen(PUBLIC_IP_URL, timeout=PUBLIC_IP_TIMEOUT) as r:
            ip = r.read().decode().strip()
            if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
                return ip
    except Exception:  # noqa: BLE001 - any failure falls back to the WAN address
        pass
    wan = default_wan()
    out = run(["ip", "-o", "-4", "addr", "show", "dev", wan], check=False) if wan else ""
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
    return m.group(1) if m else ""


def qr(text):
    if not shutil.which("qrencode"):
        return
    print(run(["qrencode", "-t", "ansiutf8"], input=text), end="")


@contextlib.contextmanager
def temp_swap():
    """Temporary swap file for a build when RAM is low and there is no swap."""
    swap = None
    try:
        with open("/proc/meminfo") as f:
            mem_kb = int(f.read().split("MemTotal:")[1].split()[0])
        if mem_kb < BUILD_MIN_RAM_KB and not run(["swapon", "--show", "--noheadings"], check=False).strip():
            ui.say("temp_swap")
            swap = BUILD_SWAP_FILE
            ok = (run_ok(["fallocate", "-l", BUILD_SWAP_SIZE, swap])
                  and os.chmod(swap, 0o600) is None
                  and run_ok(["mkswap", "-q", swap])
                  and run_ok(["swapon", swap]))
            if not ok:
                ui.warn("swap_failed")
    except (OSError, IndexError, ValueError):
        pass
    try:
        yield
    finally:
        if swap:
            run_ok(["swapoff", swap])
            if os.path.exists(swap):
                os.unlink(swap)


def apt_install(*pkgs):
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    run(["apt-get", "install", "-y", "-qq", *pkgs], env=env)


def json_dumps(o):
    return json.dumps(o, ensure_ascii=False)
