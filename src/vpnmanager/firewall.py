"""Фаервол: ufw и firewalld настраиваются сами; ручные правила nftables/iptables только проверяются.

Что мешает VPN, определяется по фактическим правилам ядра, а не по установленным программам:
цепочка входящих или пересылаемых пакетов с политикой drop (или с безусловным drop в конце),
в которой нет разрешения для нашего UDP-порта или интерфейса. В чужие таблицы и файлы правил
менеджер не пишет: при перезагрузке правил из файла вставка пропала бы и VPN сломался бы молча.
Вместо этого setup и status показывают готовые строки, что и куда добавить.
"""

import json
import shutil
import sys

from . import system, ui
from .i18n import t
from .util import run, run_ok


# ---------- какой фаервол управляем сами ----------
def firewalld_active() -> bool:
    return bool(shutil.which("firewall-cmd")) and run_ok(["firewall-cmd", "--state"])


def manager() -> str:
    """firewalld | ufw | '' — фаервол, правила которого менеджер ставит сам."""
    if firewalld_active():
        return "firewalld"
    if system.ufw_present():
        return "ufw"
    return ""


def add(ctx, port, wan, quiet=False):
    """Открыть порт и пересылку в управляемом фаерволе. quiet — из postinst: без сообщений и ошибок."""
    m = manager()
    if m == "ufw":
        system.ufw_add(ctx, port, wan, quiet=quiet)
    elif m == "firewalld":
        _firewalld(["--add-port", f"{port}/udp"], ["--zone", "trusted", "--add-interface", ctx.iface])
        if not quiet:
            ui.say("firewalld_added", port, ctx.iface)
    elif not quiet:
        ui.say("fw_no_manager")


def drop(ctx, port, wan):
    """Снять свои правила из ufw и firewalld (из какого есть)."""
    system.ufw_drop(ctx, port, wan)
    if port and firewalld_active():
        _firewalld(["--remove-port", f"{port}/udp"], ["--zone", "trusted", "--remove-interface", ctx.iface])


def _firewalld(*changes):
    # --permanent переживает перезагрузку, --reload применяет; trusted-зона пропускает пересылку из awg0/wg0
    for ch in changes:
        run(["firewall-cmd", "--permanent", "-q", *ch], check=False)
    run(["firewall-cmd", "-q", "--reload"], check=False)


# ---------- проверка ручных правил ----------
def blockers(ctx, port) -> list:
    """Цепочки, которые не пропустят VPN: [{"family","table","chain","hook","what": input|forward, "hint": [...]}]."""
    ours = (ctx.proto.nft_prefix + "-",)
    m = manager()
    ufw_on = m == "ufw" and "Status: active" in run(["ufw", "status"], check=False)
    out = []
    chains, all_rules = _nft_chains()
    for ch in chains:
        fam, table, hook = ch["family"], ch["table"], ch["hook"]
        if table.startswith(ours) or (m == "firewalld" and table == "firewalld"):
            continue
        if ufw_on and fam in ("ip", "ip6") and table == "filter":
            continue        # таблицы iptables-nft, которыми управляет ufw: там свои правила (status проверяет их)
        if not ch["drops"]:
            continue
        rules = _expand(ch, all_rules)
        if hook == "input" and not _allows_port(rules, port):
            out.append(_entry(ch, "input", port, ctx.iface))
        if hook == "forward" and not _allows_iface(rules, ctx.iface):
            out.append(_entry(ch, "forward", port, ctx.iface))
    out += _legacy_blockers(port, ctx.iface)
    return out


def _nft_chains() -> tuple:
    """(базовые цепочки input/forward, правила всех цепочек по (семейство, таблица, цепочка))."""
    try:
        data = json.loads(run(["nft", "-j", "list", "ruleset"], check=False) or "{}")
    except ValueError:
        return [], {}
    chains, rules = {}, {}
    for item in data.get("nftables", []):
        if "chain" in item and item["chain"].get("hook") in ("input", "forward"):
            c = item["chain"]
            chains[(c["family"], c["table"], c["name"])] = {
                "family": c["family"], "table": c["table"], "name": c["name"], "hook": c["hook"],
                "policy": c.get("policy", "accept")}
        elif "rule" in item:
            r = item["rule"]
            rules.setdefault((r["family"], r["table"], r["chain"]), []).append(r.get("expr", []))
    for key, c in chains.items():
        c["rules"] = rules.get(key, [])
        last = c["rules"][-1] if c["rules"] else []
        final_drop = len(last) == 1 and ("drop" in last[0] or "reject" in last[0])
        c["drops"] = c["policy"] == "drop" or final_drop
    return list(chains.values()), rules


def _expand(ch, all_rules, depth=0, seen=None) -> list:
    """Правила цепочки вместе с правилами цепочек, куда она переходит (jump/goto): например,
    FORWARD → DOCKER-USER у Docker, где и надо разрешать пересылку."""
    seen = seen if seen is not None else set()
    key = (ch["family"], ch["table"], ch["name"])
    if key in seen or depth > 8:
        return []
    seen.add(key)
    out = []
    for expr in all_rules.get(key, []):
        out.append(expr)
        for e in expr:
            for verb in ("jump", "goto"):
                if verb in e and isinstance(e[verb], dict):
                    sub = {"family": ch["family"], "table": ch["table"], "name": e[verb].get("target", "")}
                    out += _expand(sub, all_rules, depth + 1, seen)
    return out


def _accepts(expr) -> bool:
    return any("accept" in e for e in expr)


def _matches(expr, pred) -> bool:
    return any("match" in e and pred(e["match"]) for e in expr)


def _right_has(right, value) -> bool:
    if isinstance(right, dict) and "set" in right:
        return any(_right_has(x, value) for x in right["set"])
    if isinstance(right, dict) and "range" in right:
        lo, hi = right["range"]
        return isinstance(lo, int) and isinstance(hi, int) and lo <= value <= hi
    return right == value


def _allows_port(rules, port) -> bool:
    port = int(port)

    def pred(m):
        left = m.get("left", {})
        return (m.get("op") in ("==", "in") and isinstance(left, dict)
                and left.get("payload", {}).get("field") == "dport"
                and left.get("payload", {}).get("protocol") in ("udp", "th")
                and _right_has(m.get("right"), port))
    return any(_accepts(r) and _matches(r, pred) for r in rules)


def _allows_iface(rules, iface) -> bool:
    def pred(m):
        left = m.get("left", {})
        return (m.get("op") in ("==", "in") and isinstance(left, dict)
                and left.get("meta", {}).get("key") in ("iifname", "iif") and _right_has(m.get("right"), iface))
    return any(_accepts(r) and _matches(r, pred) for r in rules)


def _entry(ch, what, port, iface) -> dict:
    fam, table, name = ch["family"], ch["table"], ch["name"]
    if fam in ("ip", "ip6") and table == "filter" and name.isupper():
        # таблица iptables-nft: правят её командами iptables
        hint = _iptables_hint(what, port, iface, docker=_has_chain(fam, table, "DOCKER-USER") and what == "forward")
        kind = "iptables"
    else:
        lines = ([f"udp dport {port} accept"] if what == "input" else
                 [f'iifname "{iface}" accept', f'oifname "{iface}" ct state established,related accept'])
        hint = {"file_lines": lines,
                "now": [f"nft insert rule {fam} {table} {name} {x}" for x in lines]}
        kind = "nftables"
    return {"kind": kind, "family": fam, "table": table, "chain": name, "what": what, "hint": hint}


def _has_chain(fam, table, name) -> bool:
    return run_ok(["nft", "list", "chain", fam, table, name])


def _iptables_hint(what, port, iface, docker=False) -> dict:
    if what == "input":
        cmds = [f"iptables -I INPUT -p udp --dport {port} -j ACCEPT"]
    else:
        chain = "DOCKER-USER" if docker else "FORWARD"
        cmds = [f"iptables -I {chain} -i {iface} -j ACCEPT",
                f"iptables -I {chain} -o {iface} -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT"]
    return {"now": cmds}


def _legacy_blockers(port, iface) -> list:
    """Старый iptables (legacy) — правила не видны в nft."""
    if not shutil.which("iptables-legacy"):
        return []
    out = []
    for chain, what in (("INPUT", "input"), ("FORWARD", "forward")):
        rules = run(["iptables-legacy", "-S", chain], check=False)
        if f"-P {chain} DROP" not in rules:
            continue
        ok = (f"--dport {port} -j ACCEPT" in rules if what == "input"
              else f"-i {iface} -j ACCEPT" in rules)
        if not ok:
            out.append({"kind": "iptables-legacy", "family": "ip", "table": "filter", "chain": chain, "what": what,
                        "hint": _iptables_hint(what, port, iface)})
    return out


def warn_blockers(found):
    """Предупреждение с готовыми строками для каждой мешающей цепочки — целиком в stderr,
    чтобы строки подсказки не перемешивались с предупреждением."""
    def err(text):
        print(text, file=sys.stderr, flush=True)
    for b in found:
        h = b["hint"]
        ui.warn("fw_blocks_input" if b["what"] == "input" else "fw_blocks_forward",
                b["kind"], f'{b["family"]} {b["table"]} {b["chain"]}')
        if "file_lines" in h:
            err(t("fw_hint_file", b["chain"], b["table"]))
            for x in h["file_lines"]:
                err("    " + x)
            err(t("fw_hint_now"))
        else:
            err(t("fw_hint_cmds"))
        for x in h["now"]:
            err("    " + x)
        if b["kind"].startswith("iptables"):
            err(t("fw_hint_save"))
