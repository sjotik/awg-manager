"""Archive checks before restore: an archive is data, never commands.

WireGuard configs run PostUp/PreUp/PostDown/PreDown through a root shell, so nothing is taken as is:
- etc/server: every value is validated like setup does (interface, port, subnet, keys, address);
- the server config: only known keys; hook commands only if equal to what the manager itself writes for
  these values (else refused; from a terminal restore --trust after a warning);
- outbound configs are parsed and rewritten like outbound add does (no hooks, DNS, Table);
- registries (clients.csv, outbounds.csv) are checked line by line;
- only known files stay in etc.
Unpacked size and file count are capped so an archive bomb cannot fill the disk.
"""

import ipaddress
import json
import os
import re
import shutil
import tarfile

from . import limits, netutil, outbound
from .conf import parse as parse_conf
from .store import CLIENT_FIELDS, read_csv, write_csv
from .util import Fail, read_kv

MAX_TOTAL, MAX_MEMBERS = 512 << 20, 20000       # unpacked bytes and entries
SAFE_MODE = 0o755                                 # no setuid/setgid/sticky or group/other write
HOOK_TAIL = 200                                 # chars of each foreign hook shown
KEY = r"[A-Za-z0-9+/]{42,43}=?"
IFACE = r"[A-Za-z0-9_=+.-]{1,15}"
NUM = r"[0-9]{1,10}"
HOOKS = ("PreUp", "PostUp", "PreDown", "PostDown")
IFACE_KEYS = {"PrivateKey", "Address", "ListenPort", "MTU", "Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4",
              "H1", "H2", "H3", "H4", "I1", "I2", "I3", "I4", "I5", *HOOKS}
PEER_KEYS = {"name", "PublicKey", "PresharedKey", "AllowedIPs", "PersistentKeepalive", "Endpoint"}
ETC_FILES = {"server", "config", "format_version", "import", "cascade", "cascade-pinned"}
SERVER_RULES = {
    "private_key": KEY, "public_key": KEY, "port": r"[0-9]{1,5}", "iface": IFACE, "wan_iface": IFACE,
    "engine": r"kernel|userspace|build", "server_ip": r"[0-9.]{7,15}", "subnet": r"[0-9./]{9,18}",
    **dict.fromkeys(("h1", "h2", "h3", "h4"), rf"{NUM}(-{NUM})?"),
    **dict.fromkeys(("jc", "jmin", "jmax", "s1", "s2", "s3", "s4"), NUM),
    **dict.fromkeys(("i1", "i2", "i3", "i4", "i5"), r"[<>A-Za-z0-9 ]{1,4096}"),
}


def bad(path, what):
    raise Fail("restore_bad_value", path, what)


def _rm(p):
    if os.path.isdir(p) and not os.path.islink(p):
        shutil.rmtree(p)
    else:
        os.unlink(p)


def check_members(tf, path):
    """Only regular files and dirs inside the archive; size and count limits."""
    total, members = 0, tf.getmembers()
    if len(members) > MAX_MEMBERS:
        raise Fail("restore_bad_archive", path)
    for m in members:
        if m.name.startswith("/") or ".." in m.name.split("/") or not (m.isfile() or m.isdir()):
            raise Fail("restore_bad_archive", path)
        total += max(m.size, 0)
        if total > MAX_TOTAL:
            raise Fail("restore_too_big", path, MAX_TOTAL >> 20)


def check_server(path, s: dict):
    for k in ("private_key", "public_key", "port", "subnet", "server_ip", "endpoint", "wan_iface"):
        if not s.get(k):
            bad(path, k)
    for k, rx in SERVER_RULES.items():
        if k in s and not re.fullmatch(rx, s[k]):
            bad(path, k)
    if not limits.PORT_MIN <= int(s["port"]) <= limits.PORT_MAX:
        bad(path, "port")
    net = netutil.parse_subnet(s["subnet"])
    if not net:
        bad(path, "subnet")
    try:
        if ipaddress.IPv4Address(s["server_ip"]) not in net:
            bad(path, "server_ip")
    except ValueError:
        bad(path, "server_ip")
    if not netutil.valid_endpoint(s["endpoint"]):
        bad(path, "endpoint")


def check_server_conf(ctx, path, text, s) -> list:
    """Validate server config keys. → foreign hook commands ([] if all are ours)."""
    from .setup import server_conf
    if "[Interface]" not in text:
        bad(path, "[Interface]")
    for line in text.replace("\r", "").split("\n"):
        st = line.strip()
        if st and not st.startswith("#") and not st.startswith("[") and "=" not in st:
            bad(path, "line")
        if st.startswith("[") and st not in ("[Interface]", "[Peer]"):
            bad(path, st[:20])
    iface, peers = parse_conf(text)
    for k in set(iface) - IFACE_KEYS:
        bad(path, k)
    for p in peers:
        for k in set(p) - PEER_KEYS:
            bad(path, k)
        if not re.fullmatch(KEY, p.get("PublicKey", "")):
            bad(path, "PublicKey")
    own, _ = parse_conf(server_conf(ctx, s))

    def hooks(d):
        return {k: d[k] if isinstance(d[k], list) else [d[k]] for k in HOOKS if k in d}
    foreign = hooks(iface) if hooks(iface) != hooks(own) else {}
    return [f"{k} = {v}" for k, vals in foreign.items() for v in vals]


def check_clients(path, csv_path):
    for c in read_csv(csv_path, CLIENT_FIELDS):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,63}", c.get("name", "")):
            bad(path, "clients.csv: name")
        if not re.fullmatch(KEY, c.get("publickey", "")):
            bad(path, "clients.csv: publickey")
        for ip in (c.get("ips") or "").split():
            if not re.fullmatch(r"[0-9.]{7,15}(/32)?", ip):
                bad(path, "clients.csv: ips")


def sanitize_outbounds(path, d):
    """Registry line by line; configs parsed and rewritten like outbound add."""
    if not os.path.isdir(d):
        return
    rows = read_csv(os.path.join(d, "outbounds.csv"), outbound.FIELDS)
    keep = []
    for r in rows:
        if not re.fullmatch(r"[1-9][0-9]?", r.get("id", "")) or not outbound.valid_name(r.get("name", "")):
            bad(path, "outbounds.csv")
        if r.get("address") and not re.fullmatch(r"[0-9.]{7,15}", r["address"]):
            bad(path, "outbounds.csv: address")
        if r.get("endpoint") and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}:[0-9]{1,5}", r["endpoint"]):
            bad(path, "outbounds.csv: endpoint")
        if r.get("kind") not in ("awg", "wg"):
            bad(path, "outbounds.csv: kind")
        f = os.path.join(d, f"ob{r['id']}.conf")
        if os.path.isfile(f):
            with open(f, encoding="utf-8", errors="replace") as fh:
                i, p, _, _ = outbound.parse(fh.read())
            with open(f, "w") as fh:
                fh.write(outbound.render(i, p))
        keep.append(f"ob{r['id']}.conf")
    write_csv(os.path.join(d, "outbounds.csv"), outbound.FIELDS, rows)
    # outbound countries (flags): known names, two-letter code, plausible source
    gp = os.path.join(d, "geo.json")
    if os.path.isfile(gp):
        names = {r["name"] for r in rows}
        try:
            with open(gp) as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            raw = {}
        clean = {k: {"cc": v["cc"], "src": v["src"], "endpoint": str(v.get("endpoint", ""))[:260]}
                 for k, v in (raw.items() if isinstance(raw, dict) else [])
                 if k in names and isinstance(v, dict) and re.fullmatch(r"[A-Z]{2}", str(v.get("cc", "")))
                 and re.fullmatch(r"[a-z.]{1,16}", str(v.get("src", "")))}
        with open(gp, "w") as fh:
            json.dump(clean, fh)
        keep.append("geo.json")
    for f in os.listdir(d):                     # anything else in the outbounds dir is not ours
        if f not in keep and f != "outbounds.csv":
            _rm(os.path.join(d, f))


def sanitize(ctx, tmp, path, trust=False) -> list:
    """Check and clean an unpacked archive. → foreign hook commands (when trust allowed them)."""
    etc = os.path.join(tmp, "etc")
    s = read_kv(os.path.join(etc, "server"))
    check_server(path, s)
    iface = s.get("iface") or ctx.proto.iface
    conf_file = os.path.join(etc, iface + ".conf")
    if not os.path.isfile(conf_file):
        raise Fail("restore_bad_archive", path)
    with open(conf_file, encoding="utf-8", errors="replace") as f:
        foreign = check_server_conf(ctx, path, f.read(), s)
    if foreign and not trust:
        raise Fail("restore_hooks", path, "\n  ".join(x[:HOOK_TAIL] for x in foreign))
    csv_path = os.path.join(tmp, "clients", "clients.csv")
    if os.path.isfile(csv_path):
        check_clients(path, csv_path)
    sanitize_outbounds(path, os.path.join(etc, "outbounds"))
    for f in os.listdir(etc):                   # only known files stay in etc
        p = os.path.join(etc, f)
        if not (f in ETC_FILES or f == iface + ".conf" or (f == "outbounds" and os.path.isdir(p))):
            _rm(p)
    cdir = os.path.join(tmp, "clients")
    if os.path.isdir(cdir):
        for f in os.listdir(cdir):
            p = os.path.join(cdir, f)
            ok = f in ("clients.csv", "removed.csv", "key_history.csv") or re.fullmatch(
                r"[A-Za-z0-9_][A-Za-z0-9._-]{0,63}\.conf", f)
            if not ok or not os.path.isfile(p):
                _rm(p)
    return foreign


def extract(path, dest):
    with tarfile.open(path, "r:gz") as tf:
        check_members(tf, path)
        if hasattr(tarfile, "data_filter"):
            tf.extractall(dest, filter="data")
        else:                                   # Python without extraction filters: same effect by hand
            for m in tf.getmembers():
                m.mode &= SAFE_MODE
                m.uid = m.gid = 0
                m.uname = m.gname = "root"
            tf.extractall(dest)                 # nosec B202 - members checked by check_members, modes reset
