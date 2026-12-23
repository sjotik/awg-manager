"""Interface config (wg0.conf / awg0.conf): tidy format, add/remove/rename peers, parsing."""

import re


def normalize(text: str) -> str:
    """No blank lines inside sections, one blank line between sections, no trailing spaces."""
    out, seen = [], False
    for line in text.replace("\r", "").split("\n"):
        if not line.strip():
            continue
        if line.startswith("["):
            if seen:
                out.append("")
            seen = True
        out.append(line.rstrip())
    return "\n".join(out) + "\n" if out else ""


def _sections(text):
    """Split into blocks of lines; each block but the preamble starts with its [Section] header."""
    blocks, cur = [], []
    for line in text.replace("\r", "").split("\n"):
        if line.startswith("[") and cur:
            blocks.append(cur)
            cur = []
        cur.append(line)
    if cur:
        blocks.append(cur)
    return blocks


def _kv(line):
    if "=" not in line or line.lstrip().startswith("#"):
        return None, None
    k, v = line.split("=", 1)
    return k.strip(), v.strip()


def _is_peer(block, pubkey):
    return block[0].strip() == "[Peer]" and any(_kv(x) == ("PublicKey", pubkey) for x in block)


def drop_peer(text: str, pubkey: str) -> str:
    """Remove the whole [Peer] section with this PublicKey."""
    return normalize("\n".join(x for b in _sections(text) if not _is_peer(b, pubkey) for x in b))


def add_peer(text: str, name: str, pubkey: str, allowed: str, psk: str = "") -> str:
    block = f"\n[Peer]\n# {name}\nPublicKey = {pubkey}\n"
    if psk:
        block += f"PresharedKey = {psk}\n"
    block += f"AllowedIPs = {allowed}\n"
    return normalize(text + block)


def rename_peer(text: str, pubkey: str, new_name: str) -> str:
    """Set (or add) the name comment of the peer."""
    out = []
    for b in _sections(text):
        if _is_peer(b, pubkey):
            out.extend([b[0], f"# {new_name}", *(x for x in b[1:] if not x.lstrip().startswith("#"))])
        else:
            out.extend(b)
    return normalize("\n".join(out))


def parse(text: str):
    """→ (interface: dict, peers: list[dict]); keys as in the file, peers also get 'name' from the comment."""
    iface, peers = {}, []
    for b in _sections(text):
        head = b[0].strip()
        if head == "[Interface]":
            for x in b[1:]:
                k, v = _kv(x)
                if k:
                    iface.setdefault(k, []).append(v)
        elif head == "[Peer]":
            p = {"name": ""}
            for x in b[1:]:
                m = re.match(r"\s*#\s*(\S.*)$", x)
                if m and not p["name"]:
                    p["name"] = m.group(1).strip()
                    continue
                k, v = _kv(x)
                if k:
                    p[k] = v if k not in p else p[k] + ", " + v
            peers.append(p)
    return {k: v if len(v) > 1 else v[0] for k, v in iface.items()}, peers
