"""Input and output: messages, questions (0 = exit, Enter/b = back), tables, JSON, units."""

import json
import sys

from . import JSON_SCHEMA
from .i18n import t
from .util import Back, Fail, Quit

_state = {"json": False, "yes": False, "check": False}


def set_mode(json_mode=False, yes=False, check=False):
    _state.update(json=json_mode, yes=yes, check=check)


def json_mode() -> bool:
    return _state["json"]


def yes_mode() -> bool:
    return _state["yes"]


def check_mode() -> bool:
    """--check: validate arguments and future nft rules without changing anything (like nginx -t)."""
    return _state["check"]


def check_report(nft):
    """--check result. nft: ok = checked with nft -c; none = no cascade table needed; skipped = not affected."""
    if _state["json"]:
        emit_json({"ok": True, "check": True, "nft": nft})
    else:
        say("check_ok", t("check_nft_" + nft))


def say(key, *args):
    """Message to the user; with --json it goes to stderr so stdout stays JSON."""
    print(t(key, *args), file=sys.stderr if _state["json"] else sys.stdout, flush=True)


def warn(key, *args):
    print(t("warn", t(key, *args)), file=sys.stderr, flush=True)


def error_text(key, *args) -> str:
    return t("error", t(key, *args))


def emit_json(obj):
    print(json.dumps({"schema": JSON_SCHEMA, **obj}, ensure_ascii=False, indent=2))


def interactive() -> bool:
    return sys.stdin.isatty()


def read_line(prompt):
    """One input line, None at end of input; the prompt is shown only on a terminal."""
    try:
        if interactive():
            return input(prompt)
        line = sys.stdin.readline()
        return None if line == "" else line.rstrip("\n")
    except EOFError:
        return None


def ask(prompt, default=""):
    """Question; 0 raises Quit, empty answer or end of input gives the default."""
    ans = (read_line(f"{prompt} [{default}]: " if default else f"{prompt}: ") or "").strip()
    if ans == "0":
        raise Quit()
    return ans or default


def ask_yes_no(prompt, default=False) -> bool:
    if _state["yes"]:
        return True
    ans = (read_line(f"{prompt} [{t('yes_no') if default else t('no_yes')}]: ") or "").strip()
    if ans == "0":
        raise Quit()
    if not ans:
        return default
    return ans[0] in "YyДд" or ans.lower().startswith(("yes", "да"))


def retry(key, *args):
    """Bad answer: on a terminal say so and let the caller ask again, otherwise fail."""
    if not interactive():
        raise Fail(key, *args)
    say(key, *args)


def pause() -> bool:
    """Enter continues (True); 0 or end of input exits (False)."""
    ans = read_line(t("press_enter"))
    return ans is not None and ans.strip() != "0"


def pick(items, label_fn, prompt="q_client_number"):
    """Pick a list item by number; b/Enter/end of input raise Back, 0 raises Quit."""
    while True:
        for i, it in enumerate(items, 1):
            print(f"{i}. {label_fn(it)}")
        print(t("list_nav"))
        ans = read_line(t(prompt) + ": ")
        if ans is None:
            raise Back()
        ans = ans.strip()
        if ans == "0":
            raise Quit()
        if ans in ("", "b", "B", "н", "Н"):
            raise Back()
        if ans.isdigit() and 1 <= int(ans) <= len(items):
            return items[int(ans) - 1]
        retry("bad_choice")


def table(header, rows, total=None, right=()):
    """Table with a rule under the header and above the total; right = indexes of right-aligned columns."""
    allrows = [header, *rows, *([total] if total else [])]
    widths = [max(len(str(r[i])) for r in allrows) for i in range(len(header))]

    def fmt(r):
        return "  ".join(str(c).rjust(w) if i in right else str(c).ljust(w)
                         for i, (c, w) in enumerate(zip(r, widths, strict=False))).rstrip()

    sep = "-" * max(len(fmt(r)) for r in allrows)
    lines = [fmt(header), sep, *(fmt(r) for r in rows)]
    if total:
        lines += [sep, fmt(total)]
    print("\n".join(lines))


def fmt_bytes(b) -> str:
    b = int(b or 0)
    for unit, size in (("TiB", 1 << 40), ("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10)):
        if b >= size:
            return f"{b / size:.2f} {unit}"
    return f"{b} B"


def ago(seconds) -> str:
    s = int(seconds)
    for key, unit, limit in (("ago_s", 1, 60), ("ago_m", 60, 3600), ("ago_h", 3600, 86400)):
        if s < limit:
            return t(key, s // unit)
    return t("ago_d", s // 86400)
