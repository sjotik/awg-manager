"""Служебное: ошибки, запуск команд, атомарная запись, блокировка, key=value файлы."""

import fcntl
import os
import subprocess
import tarfile
import tempfile
import time


class Fail(Exception):
    """Ошибка для пользователя: ключ сообщения и аргументы, код возврата; extra — дополнительные поля ответа
    --json (например, список клиентов, из-за которых отказ)."""

    def __init__(self, key, *args, code=1, extra=None):
        super().__init__(key)
        self.key = key
        self.args_ = args
        self.code = code
        self.extra = extra or {}


class Quit(Exception):
    """Пользователь выбрал «0 — выход»."""


class Back(Exception):
    """Пользователь выбрал «назад»."""


# Коды возврата
EXIT_OK, EXIT_ERR, EXIT_USAGE, EXIT_NOT_CONFIGURED = 0, 1, 2, 3


def run(cmd, *, input=None, check=True, env=None, capture=True):
    """Запуск команды. Возвращает stdout (str)."""
    r = subprocess.run(
        cmd, input=input, env=env, text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
    return r.stdout if capture else ""


def run_ok(cmd, **kw) -> bool:
    try:
        run(cmd, **kw)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def atomic_write(path, text, mode=0o600):
    """Запись через временный файл и rename: файл никогда не бывает наполовину записан."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class Lock:
    """Блокировка: два запуска не правят файлы одновременно."""

    def __init__(self, path):
        self.path = path
        self.f = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, "w")
        for _ in range(300):          # до 30 секунд
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                time.sleep(0.1)
        raise Fail("locked")

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def write_tar(path, dirs):
    """Архив tar.gz каталогов (без файлов блокировки). Файл создаётся сразу с правами 600: внутри ключи."""
    os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
    old = os.umask(0o077)
    try:
        with tarfile.open(path, "w:gz") as tf:
            for d in dirs:
                if os.path.isdir(d):
                    tf.add(d, arcname=os.path.basename(d), filter=lambda ti: None if ti.name.endswith(".lock") else ti)
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    return path


def read_kv(path) -> dict:
    """Файл key=value: пустые строки и # пропускаются, \\r срезается."""
    out = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip().rstrip("\r")
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:          # нет файла или нет прав (запуск не от root) — как будто файла нет
        pass
    return out


def write_kv(path, data: dict, header=""):
    text = header + "".join(f"{k}={v}\n" for k, v in data.items())
    atomic_write(path, text)
