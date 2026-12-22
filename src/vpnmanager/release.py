"""Пакеты из релизов проекта на GitHub: найти релиз, скачать, проверить подпись и сумму, место на диске, поставить.
Общее для обновлений (update) и установки сервиса из панели (awg-manager-panel install).

Подлинность: SHA256SUMS релиза подписан ключом автора (SHA256SUMS.asc), открытый ключ лежит в каждом пакете
(share/release-key.gpg). Проверяет то же, чем apt проверяет репозитории: gpgv (Debian 12, Ubuntu) или sqv
(Debian 13). Нет подписи, подпись чужая, сумма или имя пакета не сходятся — ничего не ставится.
Ставит apt-get отдельной службой systemd: пакеты перезапускают панель и помощника, которые установку запустили.

/etc/awg-manager/release-source (только для стендов и тестов): api= — адрес вместо API GitHub, keyring= — ключ.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request

from . import __version__, system
from .util import Fail, read_kv
from . import limits

REPO = "sjotik/awg-manager"
API = f"https://api.github.com/repos/{REPO}/releases"
SOURCE_FILE = "/etc/awg-manager/release-source"
PACKAGES = ("awg-manager", "wg-manager", "awg-manager-panel")     # всё, что выпускает проект
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
DEB = re.compile(r"(awg-manager|wg-manager|awg-manager-panel)_\d+\.\d+\.\d+_[a-z0-9]+\.deb")


def source(root) -> dict:
    s = read_kv(SOURCE_FILE) if os.path.isfile(SOURCE_FILE) else {}
    return {"api": (s.get("api") or API).rstrip("/"), "keyring": s.get("keyring") or os.path.join(root, "share", "release-key.gpg")}


def parse_version(v):
    m = VERSION.fullmatch(str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def installed_version(package):
    """Версия установленного пакета или None."""
    out = system.run(["dpkg-query", "-W", "-f", "${db:Status-Abbrev}|${Version}", package], check=False).strip()
    st, _, ver = out.partition("|")
    return ver if st.startswith("ii") and parse_version(ver) else None


def arch(package) -> str:
    if package != "awg-manager":                # wg-manager и панель — без бинарников
        return "all"
    return system.run(["dpkg", "--print-architecture"], check=False).strip() or "amd64"


def deb_name(package, version) -> str:
    return f"{package}_{version}_{arch(package)}.deb"


def _get(url, limit, accept="application/octet-stream"):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": f"awg-manager-release/{__version__}"})
    with urllib.request.urlopen(req, timeout=limits.RELEASE_TIMEOUT) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise Fail("update_too_big", url.rsplit("/", 1)[-1])
    return data


def fetch(root, version=None) -> dict:
    """Релиз: последний или заданной версии. {version, url, assets{имя: адрес}, signed}."""
    api = source(root)["api"]
    url = f"{api}/tags/v{version}" if version else f"{api}/latest"
    try:
        rel = json.loads(_get(url, limits.RELEASE_MAX_JSON, "application/vnd.github+json"))
    except urllib.error.HTTPError as e:
        raise Fail("release_not_found", version or "latest") if e.code == 404 else Fail("update_check_failed", e) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Fail("update_check_failed", getattr(e, "reason", None) or e) from None
    ver = parse_version(rel.get("tag_name"))
    if not ver:
        raise Fail("update_check_failed", f"tag {rel.get('tag_name')!r}")
    assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets") or []
              if isinstance(a, dict) and isinstance(a.get("name"), str)}
    return {"version": ".".join(map(str, ver)), "url": rel.get("html_url") or f"https://github.com/{REPO}/releases",
            "assets": assets, "signed": "SHA256SUMS.asc" in assets}


def _verify_sig(root, sums, sig, version):
    keyring = source(root)["keyring"]
    if not os.path.isfile(keyring):
        raise Fail("update_no_key")
    tool = shutil.which("gpgv") or shutil.which("sqv")      # тем же, чем apt проверяет репозитории
    if not tool:
        raise Fail("update_no_gpgv")
    r = subprocess.run([tool, "--keyring", os.path.realpath(keyring), sig, sums], capture_output=True, text=True)
    if r.returncode != 0:
        raise Fail("update_bad_signature", version)


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(root, rel, packages, workdir) -> list:
    """Скачать пакеты релиза в workdir и проверить: подпись SHA256SUMS, суммы, имя и версию в пакете."""
    version = rel["version"]
    if not rel["signed"]:
        raise Fail("update_unsigned", version)
    names = [deb_name(p, version) for p in packages]
    for n in names + ["SHA256SUMS"]:
        if not rel["assets"].get(n):
            raise Fail("update_no_asset", version, n)
    os.makedirs(workdir, mode=0o700, exist_ok=True)
    os.chmod(workdir, 0o700)
    for f in os.listdir(workdir):               # прежние загрузки
        if f.endswith(".deb") or f.startswith("SHA256SUMS"):
            os.unlink(os.path.join(workdir, f))
    files = {}
    try:
        for n, limit in [(n, limits.RELEASE_MAX_DEB) for n in names] + [("SHA256SUMS", limits.RELEASE_MAX_SMALL), ("SHA256SUMS.asc", limits.RELEASE_MAX_SMALL)]:
            path = os.path.join(workdir, n)
            data = _get(rel["assets"][n], limit)
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as fh:
                fh.write(data)
            files[n] = path
    except (urllib.error.URLError, OSError) as e:
        raise Fail("update_download_failed", getattr(e, "reason", None) or e) from None
    _verify_sig(root, files["SHA256SUMS"], files["SHA256SUMS.asc"], version)
    sums = {}
    with open(files["SHA256SUMS"]) as fh:
        for line in fh:
            p = line.split()
            if len(p) == 2:
                sums[p[1].lstrip("*")] = p[0].lower()
    for pkg, n in zip(packages, names, strict=True):
        if sums.get(n) != _sha256(files[n]):
            raise Fail("update_bad_sum", n)
        out = system.run(["dpkg-deb", "-f", files[n], "Package", "Version"], check=False)
        got = dict(line.split(": ", 1) for line in out.splitlines() if ": " in line)
        if got.get("Package") != pkg or got.get("Version") != version:
            raise Fail("update_bad_sum", n)
    return [files[n] for n in names]


def _field(text, name) -> int:
    m = re.search(rf"^{name}: (\d+)", text, re.M)
    return int(m.group(1)) if m else 0


def check_space(debs):
    """Хватит ли места. Только симуляция apt (-s): ничего не ставится, даже если apt не задал бы вопросов.
    Размер — пакеты проекта после распаковки, плюс зависимости (их загрузка и распаковка по apt-cache), плюс запас."""
    env = {**os.environ, "LC_ALL": "C", "LANG": "C", "DEBIAN_FRONTEND": "noninteractive"}
    r = subprocess.run(["apt-get", "install", "-s", *debs], capture_output=True, text=True, env=env,
                       stdin=subprocess.DEVNULL)
    errors = [x for x in (r.stdout + r.stderr).splitlines() if x.startswith("E:")]
    if errors or r.returncode != 0:            # зависимости не ставятся (нет пакета, конфликт, нет сети)
        raise Fail("install_deps_failed", (errors or [(r.stderr or r.stdout).strip()[-300:]])[-1][:300])
    own = {}
    for d in debs:
        info = system.run(["dpkg-deb", "-f", d, "Package", "Installed-Size"], check=False)
        own[re.search(r"^Package: (\S+)", info, re.M).group(1) if "Package: " in info else d] = _field(info, "Installed-Size") << 10
    need = sum(own.values())
    for name, ver in re.findall(r"^Inst (\S+) (?:\[[^\]]*\] )?\((\S+)", r.stdout, re.M):
        if name in own:
            continue
        info = system.run(["apt-cache", "show", "--no-all-versions", f"{name}={ver}"], check=False)
        need += (_field(info, "Installed-Size") << 10) + _field(info, "Size")
    need += limits.SPACE_MARGIN
    for path in ("/opt", "/var/cache/apt/archives"):
        free = shutil.disk_usage(path if os.path.isdir(path) else "/").free
        if free < need:
            raise Fail("no_space", path, need >> 20, free >> 20)
    return need


def start_install(root, prog, unit, debs):
    """apt-get install отдельной службой: `prog update apply ПАКЕТ…` (итог пишет сама команда)."""
    r = subprocess.run(["systemd-run", "--quiet", "--collect", f"--unit={unit}", f"--property=TimeoutStartSec={limits.INSTALL_TIMEOUT}",
                        os.path.join(root, "bin", prog), "update", "apply", *debs], capture_output=True, text=True)
    if r.returncode != 0:
        raise Fail("update_start_failed", (r.stderr or r.stdout).strip()[-300:])


def apply(workdir, debs, env_extra=None) -> tuple:
    """Служба установки: поставить проверенные пакеты. Возвращает (успех, журнал)."""
    d = os.path.realpath(workdir)
    paths = [os.path.realpath(x) for x in debs]
    if not paths or any(os.path.dirname(x) != d or not DEB.fullmatch(os.path.basename(x)) for x in paths):
        raise Fail("bad_args", "update apply FILE…", code=2)
    log = os.path.join(d, "install.log")
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", **(env_extra or {})}
    with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        r = subprocess.run(["apt-get", "install", "-y", "-o", "Dpkg::Options::=--force-confold", *paths],
                           stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
    if r.returncode == 0:
        for x in paths:
            os.unlink(x)
    return r.returncode == 0, log


def start_purge(root, prog, unit, package):
    """apt-get purge отдельной службой: `prog update purge ПАКЕТ` (итог пишет сама команда)."""
    r = subprocess.run(["systemd-run", "--quiet", "--collect", f"--unit={unit}", f"--property=TimeoutStartSec={limits.INSTALL_TIMEOUT}",
                        os.path.join(root, "bin", prog), "update", "purge", package], capture_output=True, text=True)
    if r.returncode != 0:
        raise Fail("update_start_failed", (r.stderr or r.stdout).strip()[-300:])


def purge(workdir, package) -> tuple:
    """Служба удаления: apt-get purge пакета сервиса. Возвращает (успех, журнал)."""
    os.makedirs(workdir, mode=0o700, exist_ok=True)
    log = os.path.join(os.path.realpath(workdir), "remove.log")
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    with open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as out:
        r = subprocess.run(["apt-get", "purge", "-y", package], stdout=out, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, env=env)
    return r.returncode == 0, log


def now() -> int:
    return int(time.time())
