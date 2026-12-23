"""Firewall: ufw and firewalld are configured automatically; hand-written nftables/iptables rules are only checked.

Blockers are found in the live kernel rules, not by installed tools: an input or forward chain with a drop
policy (or an unconditional final drop) that does not allow our UDP port or interface. The manager never
writes into foreign tables or rule files (a reload from file would silently drop the insert); setup and
status print ready-made lines to add instead.
"""

import json
import shutil
import sys

from . import system, ui
from .i18n import t
from .util import run, run_ok

JUMP_DEPTH = 8          # how deep to follow jump/goto between chains


# ---------- firewall managed by us ----------
def firewalld_active() -> bool:
    return bool(shutil.which("firewall-cmd")) and run_ok(["firewall-cmd", "--state"])


def manager() -> str:
    """firewalld | ufw | '': the firewall whose rules the manager sets itself."""
    if firewalld_active():
        return "firewalld"
    if system.ufw_present():
        return "ufw"
    return ""


def add(ctx, port, wan, quiet=False):
    """Open the port and forwarding in the managed firewall. quiet (postinst): no messages or errors."""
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
    """Remove our rules from ufw and/or firewalld."""
    system.ufw_drop(ctx, port, wan)
    if port and firewalld_active():
        _firewalld(["--remove-port", f"{port}/udp"], ["--zone", "trusted", "--remove-interface", ctx.iface])


def _firewalld(*changes):
    # --permanent survives reboot, --reload applies; the trusted zone passes forwarding from awg0/wg0
    for ch in changes:
        run(["firewall-cmd", "--permanent", "-q", *ch], check=False)
    run(["firewall-cmd", "-q", "--reload"], check=False)


# ---------- checking hand-written rules ----------
def blockers(ctx, port) -> list:
    """Chains that block the VPN: [{"kind", "family", "table", "chain", "what": input|forward, "hint"}]."""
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
            continue        # iptables-nft tables managed by ufw (status checks ufw itself)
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
    """(base input/forward chains, rules of every chain by (family, table, chain))."""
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
    """Chain rules plus rules of chains it jumps to (e.g. Docker's FORWARD → DOCKER-USER)."""
    seen = seen if seen is not None else set()
    key = (ch["family"], ch["table"], ch["name"])
    if key in seen or depth > JUMP_DEPTH:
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


def _allows(rules, left_ok, value) -> bool:
    """Some accepting rule matches `left == value` (or value in a set/range) with left_ok(left)."""
    def hit(m):
        left = m.get("left")
        return (m.get("op") in ("==", "in") and isinstance(left, dict) and left_ok(left)
                and _right_has(m.get("right"), value))
    return any(any("accept" in e for e in r) and any("match" in e and hit(e["match"]) for e in r) for r in rules)


def _right_has(right, value) -> bool:
    if isinstance(right, dict) and "set" in right:
        return any(_right_has(x, value) for x in right["set"])
    if isinstance(right, dict) and "range" in right:
        lo, hi = right["range"]
        return isinstance(lo, int) and isinstance(hi, int) and lo <= value <= hi
    return right == value


def _allows_port(rules, port) -> bool:
    def udp_dport(left):
        p = left.get("payload", {})
        return p.get("field") == "dport" and p.get("protocol") in ("udp", "th")
    return _allows(rules, udp_dport, int(port))


def _allows_iface(rules, iface) -> bool:
    return _allows(rules, lambda left: left.get("meta", {}).get("key") in ("iifname", "iif"), iface)


def _entry(ch, what, port, iface) -> dict:
    fam, table, name = ch["family"], ch["table"], ch["name"]
    if fam in ("ip", "ip6") and table == "filter" and name.isupper():
        # an iptables-nft table: edited with iptables commands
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
    """Legacy iptables: its rules are invisible to nft."""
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
    """Warning with ready-made lines per blocking chain, all on stderr so hints and warnings stay in order."""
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
