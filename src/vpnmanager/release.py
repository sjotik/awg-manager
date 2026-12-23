"""Packages from the project's GitHub releases: find, download, verify signature and sums, check disk space,
install. Shared by update and by service install from the panel.

Authenticity: the release SHA256SUMS is signed by the author (SHA256SUMS.asc); the public key ships in every
package (share/release-key.gpg) and is checked with what apt uses: gpgv (Debian 12, Ubuntu) or sqv (Debian 13).
No signature, a foreign one, or a mismatching sum/package name → nothing is installed. apt-get runs as a separate
systemd unit because the packages restart the panel and helper that started the install.

/etc/awg-manager/release-source (test beds only): api= replaces the GitHub API, keyring= the key.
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
from http import HTTPStatus

from . import __version__, limits, system
from .util import EXIT_USAGE, Fail, read_kv

REPO = "sjotik/awg-manager"
API = f"https://api.github.com/repos/{REPO}/releases"
SOURCE_FILE = "/etc/awg-manager/release-source"
PACKAGES = ("awg-manager", "wg-manager", "awg-manager-panel")     # everything the project releases
VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
DEB = re.compile(rf"({'|'.join(PACKAGES)})_\d+\.\d+\.\d+_[a-z0-9]+\.deb")
ERR_TAIL = 300                  # chars of tool output kept in an error
CHUNK = 1 << 20


def source(root) -> dict:
    s = read_kv(SOURCE_FILE) if os.path.isfile(SOURCE_FILE) else {}
    return {"api": (s.get("api") or API).rstrip("/"),
            "keyring": s.get("keyring") or os.path.join(root, "share", "release-key.gpg")}


def parse_version(v):
    m = VERSION.fullmatch(str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def installed_version(package):
    """Installed package version or None."""
    out = system.run(["dpkg-query", "-W", "-f", "${db:Status-Abbrev}|${Version}", package], check=False).strip()
    st, _, ver = out.partition("|")
    return ver if st.startswith("ii") and parse_version(ver) else None


def arch(package) -> str:
    if package != "awg-manager":                # wg-manager and the panel ship no binaries
        return "all"
    return system.run(["dpkg", "--print-architecture"], check=False).strip() or "amd64"


def deb_name(package, version) -> str:
    return f"{package}_{version}_{arch(package)}.deb"


def _private(path, mode):
    """Open a file created as 0600."""
    return open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), mode)


def _get(url, limit, accept="application/octet-stream"):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": f"awg-manager-release/{__version__}"})
    with urllib.request.urlopen(req, timeout=limits.RELEASE_TIMEOUT) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise Fail("update_too_big", url.rsplit("/", 1)[-1])
    return data


def fetch(root, version=None) -> dict:
    """Latest release or the given version: {version, url, assets {name: url}, signed}."""
    api = source(root)["api"]
    url = f"{api}/tags/v{version}" if version else f"{api}/latest"
    try:
        rel = json.loads(_get(url, limits.RELEASE_MAX_JSON, "application/vnd.github+json"))
    except urllib.error.HTTPError as e:
        missing = e.code == HTTPStatus.NOT_FOUND
        err = Fail("release_not_found", version or "latest") if missing else Fail("update_check_failed", e)
        raise err from None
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
    tool = shutil.which("gpgv") or shutil.which("sqv")      # what apt uses for repositories
    if not tool:
        raise Fail("update_no_gpgv")
    r = subprocess.run([tool, "--keyring", os.path.realpath(keyring), sig, sums],
                       capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise Fail("update_bad_signature", version)


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def download(root, rel, packages, workdir) -> list:
    """Download release packages to workdir and verify the SHA256SUMS signature, sums, package name and version."""
    version = rel["version"]
    if not rel["signed"]:
        raise Fail("update_unsigned", version)
    names = [deb_name(p, version) for p in packages]
    for n in [*names, "SHA256SUMS"]:
        if not rel["assets"].get(n):
            raise Fail("update_no_asset", version, n)
    os.makedirs(workdir, mode=0o700, exist_ok=True)
    os.chmod(workdir, 0o700)
    for f in os.listdir(workdir):               # earlier downloads
        if f.endswith(".deb") or f.startswith("SHA256SUMS"):
            os.unlink(os.path.join(workdir, f))
    files = {}
    try:
        wanted = [(n, limits.RELEASE_MAX_DEB) for n in names]
        wanted += [(n, limits.RELEASE_MAX_SMALL) for n in ("SHA256SUMS", "SHA256SUMS.asc")]
        for n, limit in wanted:
            path = os.path.join(workdir, n)
            data = _get(rel["assets"][n], limit)
            with _private(path, "wb") as fh:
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
    """Is there enough disk space. Only simulates apt (-s), so nothing gets installed. Need = unpacked project
    packages + dependencies (download and unpacked size from apt-cache) + margin."""
    env = {**os.environ, "LC_ALL": "C", "LANG": "C", "DEBIAN_FRONTEND": "noninteractive"}
    r = subprocess.run(["apt-get", "install", "-s", *debs], capture_output=True, text=True, env=env,
                       stdin=subprocess.DEVNULL, check=False)
    errors = [x for x in (r.stdout + r.stderr).splitlines() if x.startswith("E:")]
    if errors or r.returncode != 0:            # dependencies cannot be installed (missing, conflict, no network)
        raise Fail("install_deps_failed", (errors or [(r.stderr or r.stdout).strip()[-ERR_TAIL:]])[-1][:ERR_TAIL])
    own = {}
    for d in debs:
        info = system.run(["dpkg-deb", "-f", d, "Package", "Installed-Size"], check=False)
        m = re.search(r"^Package: (\S+)", info, re.M)
        own[m.group(1) if m else d] = _field(info, "Installed-Size") << 10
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


def _start(root, prog, unit, *args):
    """Run `prog update ARGS…` as a separate systemd unit; the command records its own result."""
    r = subprocess.run(["systemd-run", "--quiet", "--collect", f"--unit={unit}",
                        f"--property=TimeoutStartSec={limits.INSTALL_TIMEOUT}",
                        os.path.join(root, "bin", prog), "update", *args], capture_output=True, text=True, check=False)
    if r.returncode != 0:
        raise Fail("update_start_failed", (r.stderr or r.stdout).strip()[-ERR_TAIL:])


def start_install(root, prog, unit, debs):
    _start(root, prog, unit, "apply", *debs)


def start_purge(root, prog, unit, package):
    _start(root, prog, unit, "purge", package)


def _apt(log, args, env_extra=None) -> bool:
    """apt-get ARGS non-interactively with output to a private log."""
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive", **(env_extra or {})}
    with _private(log, "w") as out:
        return subprocess.run(["apt-get", *args], stdout=out, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, env=env, check=False).returncode == 0


def apply(workdir, debs, env_extra=None) -> tuple:
    """Install unit: install the verified packages. → (ok, log path)."""
    d = os.path.realpath(workdir)
    paths = [os.path.realpath(x) for x in debs]
    if not paths or any(os.path.dirname(x) != d or not DEB.fullmatch(os.path.basename(x)) for x in paths):
        raise Fail("bad_args", "update apply FILE…", code=EXIT_USAGE)
    log = os.path.join(d, "install.log")
    ok = _apt(log, ["install", "-y", "-o", "Dpkg::Options::=--force-confold", *paths], env_extra)
    if ok:
        for x in paths:
            os.unlink(x)
    return ok, log


def purge(workdir, package) -> tuple:
    """Removal unit: apt-get purge of a service package. → (ok, log path)."""
    os.makedirs(workdir, mode=0o700, exist_ok=True)
    log = os.path.join(os.path.realpath(workdir), "remove.log")
    return _apt(log, ["purge", "-y", package]), log


def now() -> int:
    return int(time.time())
