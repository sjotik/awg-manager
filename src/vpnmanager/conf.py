"""Конфиг интерфейса wg0.conf / awg0.conf: аккуратный формат, добавление и удаление пиров, разбор."""

import re


def normalize(text: str) -> str:
    """Без пустых строк внутри секций, ровно одна пустая строка между секциями, без хвостовых пробелов."""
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
    """Разбивает конфиг на блоки: каждый блок — список строк, первая строка блока — заголовок [..] (кроме преамбулы)."""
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


def drop_peer(text: str, pubkey: str) -> str:
    """Удаляет секцию [Peer] с указанным PublicKey целиком."""
    keep = []
    for b in _sections(text):
        is_peer = b and b[0].strip() == "[Peer]"
        hit = is_peer and any(_kv(x) == ("PublicKey", pubkey) for x in b)
        if not hit:
            keep.extend(b)
    return normalize("\n".join(keep))


def add_peer(text: str, name: str, pubkey: str, allowed: str, psk: str = "") -> str:
    block = f"\n[Peer]\n# {name}\nPublicKey = {pubkey}\n"
    if psk:
        block += f"PresharedKey = {psk}\n"
    block += f"AllowedIPs = {allowed}\n"
    return normalize(text + block)


def rename_peer(text: str, pubkey: str, new_name: str) -> str:
    """Меняет комментарий-имя в секции пира (или добавляет его)."""
    out = []
    for b in _sections(text):
        if b and b[0].strip() == "[Peer]" and any(_kv(x) == ("PublicKey", pubkey) for x in b):
            body = [x for x in b[1:] if not re.match(r"\s*#", x)]
            b = [b[0], f"# {new_name}"] + body
        out.extend(b)
    return normalize("\n".join(out))


def parse(text: str):
    """→ (interface: dict, peers: list[dict]). Ключи как в конфиге; у пира ещё 'name' из комментария."""
    iface, peers = {}, []
    for b in _sections(text):
        head = b[0].strip() if b else ""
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
