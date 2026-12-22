"""Ввод и вывод: сообщения, вопросы (0 — выход, Enter/b — назад), таблицы, JSON, единицы."""

import json
import sys

from . import JSON_SCHEMA
from .i18n import t
from .util import Back, Quit

_state = {"json": False, "yes": False, "check": False}


def set_mode(json_mode=False, yes=False, check=False):
    _state["json"] = json_mode
    _state["yes"] = yes
    _state["check"] = check


def json_mode() -> bool:
    return _state["json"]


def yes_mode() -> bool:
    return _state["yes"]


def check_mode() -> bool:
    """--check: проверить аргументы и будущие правила nft, ничего не меняя (как nginx -t)."""
    return _state["check"]


def check_report(nft):
    """Итог --check. nft: ok — правила проверены nft -c; none — таблица каскада не нужна; skipped — не затронута."""
    if _state["json"]:
        emit_json({"ok": True, "check": True, "nft": nft})
    else:
        say("check_ok", t("check_nft_" + nft))


def say(key, *args):
    """Сообщение пользователю. В режиме --json сообщения идут в stderr, чтобы stdout оставался JSON."""
    print(t(key, *args), file=sys.stderr if _state["json"] else sys.stdout, flush=True)


def warn(key, *args):
    print(t("warn", t(key, *args)), file=sys.stderr, flush=True)


def error_text(key, *args) -> str:
    return t("error", t(key, *args))


def emit_json(obj):
    out = {"schema": JSON_SCHEMA}
    out.update(obj)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def interactive() -> bool:
    return sys.stdin.isatty()


def read_line(prompt):
    """Строка как есть; None — конец ввода."""
    return _read(prompt)


def _read(prompt):
    """Строка ввода; конец ввода — None. Подсказку печатаем сами только в терминале."""
    try:
        if interactive():
            return input(prompt)
        line = sys.stdin.readline()
        return None if line == "" else line.rstrip("\n")
    except EOFError:
        return None


def ask(prompt, default=""):
    """Вопрос. Ответ 0 — выход (Quit). Пустой ответ или конец ввода — значение по умолчанию."""
    p = f"{prompt} [{default}]: " if default else f"{prompt}: "
    ans = _read(p)
    ans = (ans or "").strip()
    if ans == "0":
        raise Quit()
    return ans or default


def ask_yes_no(prompt, default=False) -> bool:
    if _state["yes"]:
        return True
    hint = t("yes_no") if default else t("no_yes")
    ans = _read(f"{prompt} [{hint}]: ")
    ans = (ans or "").strip()
    if ans == "0":
        raise Quit()
    if not ans:
        return default
    return ans[0] in "YyДд" or ans.lower().startswith(("yes", "да"))


def retry(key, *args):
    """Неверный ответ: в терминале — переспросить (вернуть управление), иначе — ошибка."""
    from .util import Fail
    if not interactive():
        raise Fail(key, *args)
    say(key, *args)


def pause() -> bool:
    """Enter — продолжить (True), 0 или конец ввода — выход (False)."""
    ans = _read(t("press_enter"))
    return ans is not None and ans.strip() != "0"


def pick(items, label_fn, prompt="q_client_number"):
    """Выбор из списка по номеру. Возвращает элемент; b/Enter/конец ввода — Back; 0 — Quit."""
    while True:
        for i, it in enumerate(items, 1):
            print(f"{i}. {label_fn(it)}")
        print(t("list_nav"))
        ans = _read(t(prompt) + ": ")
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
    """Таблица с чертой под шапкой и, если есть итог, над ним. right — номера колонок, выровненных вправо."""
    allrows = [header] + rows + ([total] if total else [])
    widths = [max(len(str(r[i])) for r in allrows) for i in range(len(header))]

    def fmt(r):
        cells = []
        for i, c in enumerate(r):
            c = str(c)
            cells.append(c.rjust(widths[i]) if i in right else c.ljust(widths[i]))
        return "  ".join(cells).rstrip()

    lines = [fmt(header)]
    width = max(len(fmt(r)) for r in allrows)
    sep = "-" * width
    lines.append(sep)
    lines += [fmt(r) for r in rows]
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
    if s < 60:
        return t("ago_s", s)
    if s < 3600:
        return t("ago_m", s // 60)
    if s < 86400:
        return t("ago_h", s // 3600)
    return t("ago_d", s // 86400)
