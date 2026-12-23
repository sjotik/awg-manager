"""Helpers: user-facing errors, running commands, atomic writes, locking, key=value files."""

import fcntl
import os
import subprocess
import tarfile
import tempfile
import time

LOCK_WAIT = 30              # seconds to wait for another run to release the lock
LOCK_POLL = 0.1


class Fail(Exception):
    """Error for the user: message key and args, exit code; extra holds additional --json fields."""

    def __init__(self, key, *args, code=1, extra=None):
        super().__init__(key)
        self.key = key
        self.args_ = args
        self.code = code
        self.extra = extra or {}


class Quit(Exception):
    """The user chose "0 — exit"."""


class Back(Exception):
    """The user chose "back"."""


EXIT_OK, EXIT_ERR, EXIT_USAGE, EXIT_NOT_CONFIGURED = 0, 1, 2, 3


def run(cmd, *, input=None, check=True, env=None):
    """Run a command and return its stdout."""
    r = subprocess.run(cmd, input=input, env=env, text=True, capture_output=True, check=False)
    if check and r.returncode != 0:
        raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
    return r.stdout


def run_ok(cmd, **kw) -> bool:
    try:
        run(cmd, **kw)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def atomic_write(path, text, mode=0o600, owner=None):
    """Write through a temp file and rename, so the file is never half-written.
    Mode and owner (uid, gid) are set on the temp file: nothing follows a link planted at the path."""
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.chmod(tmp, mode)
        if owner:
            os.chown(tmp, *owner)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class Lock:
    """Exclusive lock so two runs never edit the files at once."""

    def __init__(self, path, wait=LOCK_WAIT):
        self.path = path
        self.wait = wait
        self.f = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, "w")  # held until __exit__
        deadline = time.monotonic() + self.wait
        while True:
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    self.f.close()
                    raise Fail("locked") from None
                time.sleep(LOCK_POLL)

    def __exit__(self, *a):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def write_tar(path, dirs):
    """tar.gz of the dirs without lock files; created as 0600 from the start since it holds keys."""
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
    """key=value file: blank lines and # comments skipped, \\r stripped. Missing/unreadable file → {}."""
    out = {}
    try:
        with open(path) as f:
            for raw in f:
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def read_text(path) -> str:
    with open(path) as f:
        return f.read()


def write_kv(path, data: dict, header=""):
    atomic_write(path, header + "".join(f"{k}={v}\n" for k, v in data.items()))
