"""AmneziaWG kernel module: server checks, DKMS build, removal, state.

Module sources ship in the package (/opt/awg-manager/kmod, version pinned at build) and are copied to
/usr/src/<name>-<version> as DKMS requires, so a package upgrade never touches a built module's sources.
DKMS rebuilds the module after kernel upgrades; if that fails, awg-quick falls back to amneziawg-go and
status warns about it.
"""

import os
import platform
import re
import shutil
import subprocess

from . import system, ui
from .util import Fail, read_text, run

DKMS_NAME = "awg-manager-amneziawg"
MODULE = "amneziawg"
MIN_DISK_MB = 1000                # headers, compiler and dkms take ~700 MB
KMOD_ARCHES = ("x86_64", "aarch64")
LOG_TAIL = 6                      # error lines shown from build output
SECURE_BOOT_VAR = "/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"
EFI_ATTR_BYTES = 4              # efivarfs files start with the attributes, then the value


def src_dir(ctx) -> str:
    return os.path.join(ctx.proto.root, "kmod")


def bundled_version(ctx) -> str:
    """Version of the bundled sources (from dkms.conf)."""
    try:
        m = re.search(r'^PACKAGE_VERSION="?([^"\n]+)"?', read_text(os.path.join(src_dir(ctx), "dkms.conf")), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


def kernel() -> str:
    return os.environ.get("VPNM_KMOD_KERNEL") or platform.release()


# ---------- state ----------
def installed_versions() -> list:
    """Versions of our module added to DKMS."""
    if not shutil.which("dkms"):
        return []
    out = run(["dkms", "status", "-m", DKMS_NAME], check=False)
    vers = []
    for line in out.splitlines():
        # "name/ver, kernel, arch: installed" (dkms 3) or "name, ver, kernel, arch: installed" (dkms 2)
        m = re.match(rf"{re.escape(DKMS_NAME)}[/,]\s*([^,:\s]+)", line)
        if m and m.group(1) not in vers:
            vers.append(m.group(1))
    return vers


def built_for(kver, ver=None, state="installed") -> bool:
    """Our module (any version, or ver) is built (state=built) or installed for kernel kver."""
    if not shutil.which("dkms"):
        return False
    cmd = ["dkms", "status", "-m", DKMS_NAME, "-k", kver] + (["-v", ver] if ver else [])
    ok = ("installed",) if state == "installed" else ("built", "installed")
    return any(line.rstrip().endswith(ok) for line in run(cmd, check=False).splitlines())


def foreign_module() -> str:
    """Path of an amneziawg module installed by someone else (e.g. amneziawg-dkms), or ''."""
    path = run(["modinfo", "-k", kernel(), "-F", "filename", MODULE], check=False).strip()
    if not path or path.startswith("(builtin)"):
        return path
    return "" if built_for(kernel()) else path


def loaded() -> bool:
    return os.path.isdir(f"/sys/module/{MODULE}")


def iface_kind(iface) -> str:
    """kernel (module interface), userspace (amneziawg-go tun) or '' (no interface)."""
    out = run(["ip", "-d", "link", "show", iface], check=False)
    if not out:
        return ""
    return "kernel" if re.search(rf"\b{MODULE}\b", out) else "userspace"


# ---------- server checks ----------
def check(ctx, refresh=True) -> tuple:
    """Can the module be built and loaded: (problems [(key, args)], packages to install)."""
    problems = []
    if platform.machine() not in KMOD_ARCHES:
        return [("kmod_arch", (platform.machine(),))], []
    virt = run(["systemd-detect-virt", "--container"], check=False).strip()
    if virt and virt != "none" and not os.environ.get("VPNM_KMOD_ALLOW_CONTAINER"):
        return [("kmod_container", (virt,))], []
    try:
        if read_text("/proc/sys/kernel/modules_disabled").strip() != "0":
            return [("kmod_modules_disabled", ())], []
    except OSError:
        pass
    if secure_boot():
        problems.append(("kmod_secure_boot", ()))
    kv = kernel()
    pkgs = []
    if not os.path.exists(f"/lib/modules/{kv}/build/Makefile"):
        hdr = f"linux-headers-{kv}"
        if not apt_has(hdr, refresh):
            newest = newest_installed_kernel()
            if newest and newest != kv:
                problems.append(("kmod_reboot_first", (kv, newest)))
            else:
                problems.append(("kmod_no_headers", (kv, hdr)))
        else:
            pkgs.append(hdr)
    meta = headers_meta(kv)
    if meta and not installed(meta):
        pkgs.append(meta)
    for p in ("dkms", "make", gcc_package()):
        if p and not installed(p):
            pkgs.append(p)
    free_mb = shutil.disk_usage("/usr").free // 1048576
    if pkgs and free_mb < MIN_DISK_MB:
        problems.append(("kmod_disk", (free_mb, MIN_DISK_MB)))
    return problems, pkgs


def secure_boot() -> bool:
    """Secure Boot is on: the kernel will not load an unsigned module."""
    try:
        with open(SECURE_BOOT_VAR, "rb") as f:
            data = f.read()
        return len(data) > EFI_ATTR_BYTES and data[EFI_ATTR_BYTES] == 1
    except OSError:
        return False


def installed(pkg) -> bool:
    out = run(["dpkg-query", "-W", "-f=${Status}", pkg], check=False)
    return "install ok installed" in out


_apt_updated = False


def apt_has(pkg, refresh=True) -> bool:
    """The package is in the repositories; lists are refreshed once per run if it is not found."""
    global _apt_updated                         # noqa: PLW0603 - one apt-get update per run
    for attempt in (0, 1):
        out = run(["apt-cache", "policy", pkg], check=False)
        m = re.search(r"Candidate:\s*(\S+)", out)
        if m and m.group(1) != "(none)":
            return True
        if attempt or _apt_updated or not refresh:
            return False
        run(["apt-get", "update", "-qq"], check=False)
        _apt_updated = True
    return False


def newest_installed_kernel() -> str:
    try:
        vers = [d for d in os.listdir("/lib/modules") if os.path.isdir(f"/lib/modules/{d}/kernel")]
    except OSError:
        return ""
    return sorted(vers, key=_vkey)[-1] if vers else ""


def _vkey(v):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", v)]


def headers_meta(kv) -> str:
    """Headers metapackage of the kernel flavour (linux-headers-cloud-amd64, linux-headers-generic, ...),
    so headers of future kernels get installed and DKMS can rebuild after upgrades."""
    owner = run(["dpkg-query", "-S", f"/boot/vmlinuz-{kv}"], check=False).split(":")[0].strip()
    if not owner:
        return ""
    rdeps = run(["apt-cache", "rdepends", "--installed", "--no-recommends", "--no-suggests", owner], check=False)
    for line in rdeps.splitlines()[2:]:
        name = line.strip().lstrip("|")
        # metapackages have no kernel version in the name: linux-image-amd64, linux-image-generic-hwe-22.04
        if name.startswith("linux-image-") and not re.match(r"linux-image-(unsigned-)?\d", name):
            meta = "linux-headers-" + name[len("linux-image-"):]
            if installed(meta) or apt_has(meta):
                return meta
    return ""


def gcc_package() -> str:
    """The gcc version that built the kernel (from /proc/version), else gcc."""
    try:
        text = read_text("/proc/version")
    except OSError:
        return "gcc"
    m = re.search(r"gcc-(\d+)", text) or re.search(r"\bgcc (?:version )?(?:\([^)]*\) )?(\d+)\.", text)
    if m:
        p = f"gcc-{m.group(1)}"
        if installed(p) or apt_has(p, refresh=False):
            return p
    return "gcc"


# ---------- install and remove ----------
def install(ctx, pkgs=None) -> None:
    """Install build packages, build the module with DKMS for the running kernel and load it.
    On error Fail with the reason; nothing is loaded and the service stays on userspace."""
    ver = bundled_version(ctx)
    if not ver:
        raise Fail("kmod_no_source", src_dir(ctx))
    if pkgs:
        ui.say("kmod_installing_pkgs", " ".join(pkgs))
        try:
            env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
            run(["apt-get", "install", "-y", "-qq", "--no-install-recommends", *pkgs], env=env)
        except subprocess.CalledProcessError as e:
            raise Fail("kmod_pkgs_failed", _tail(e.stderr or e.stdout)) from None
    have = installed_versions()
    old = [v for v in have if v != ver]
    dst = f"/usr/src/{DKMS_NAME}-{ver}"
    if ver not in have:
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src_dir(ctx), dst)
        run(["dkms", "add", "-m", DKMS_NAME, "-v", ver], check=False)
    kv = kernel()
    ui.say("kmod_building", ver, kv)
    # build the new version before removing the old one, so a failure leaves a working module
    with system.temp_swap():
        r = subprocess.run(["dkms", "build", "-m", DKMS_NAME, "-v", ver, "-k", kv],
                           capture_output=True, text=True, check=False)
    if r.returncode != 0 and not built_for(kv, ver, "built"):
        log = _make_log(ver)
        _dkms_remove(ver)
        shutil.rmtree(dst, ignore_errors=True)
        raise Fail("kmod_build_failed", _tail(r.stdout + r.stderr), log)
    for v in old:
        _dkms_remove(v)
        shutil.rmtree(f"/usr/src/{DKMS_NAME}-{v}", ignore_errors=True)
    r = subprocess.run(["dkms", "install", "-m", DKMS_NAME, "-v", ver, "-k", kv],
                           capture_output=True, text=True, check=False)
    if not built_for(kv, ver):
        raise Fail("kmod_build_failed", _tail(r.stdout + r.stderr), _make_log(ver))
    # also build for an installed kernel that waits for a reboot
    newest = newest_installed_kernel()
    if newest and newest != kv and os.path.exists(f"/lib/modules/{newest}/build/Makefile"):
        with system.temp_swap():
            subprocess.run(["dkms", "install", "-m", DKMS_NAME, "-v", ver, "-k", newest],
                           capture_output=True, check=False)
    if os.environ.get("VPNM_KMOD_NO_LOAD"):
        return
    if not loaded():
        r = subprocess.run(["modprobe", MODULE], capture_output=True, text=True, check=False)
        if r.returncode != 0:
            raise Fail("kmod_load_failed", _tail(r.stderr))


def remove(ctx, quiet=False) -> bool:
    """Unload our module and remove it from DKMS (the service must be stopped). True if anything was removed."""
    vers = installed_versions()
    # unload before deleting the file: modprobe -r looks the module up on disk; rmmod is the fallback
    unload = vers and loaded()
    if unload and subprocess.run(["modprobe", "-r", MODULE], capture_output=True, check=False).returncode != 0:
        subprocess.run(["rmmod", MODULE], capture_output=True, check=False)
    for v in vers:
        _dkms_remove(v)
    for d in _our_src_dirs():
        shutil.rmtree(d, ignore_errors=True)
    if vers and not quiet:
        ui.say("kmod_removed")
    return bool(vers)


def upgrade(ctx) -> tuple:
    """postinst: build newer bundled sources (no apt: dpkg holds the lock). → (built, error key)."""
    ver = bundled_version(ctx)
    have = installed_versions()
    if not have or have == [ver]:
        return False, ""
    try:
        install(ctx)
    except Fail as e:
        return False, e.key
    return True, ""


def _dkms_remove(ver):
    subprocess.run(["dkms", "remove", "-m", DKMS_NAME, "-v", ver, "--all"], capture_output=True, check=False)


def _our_src_dirs():
    try:
        return [os.path.join("/usr/src", d) for d in os.listdir("/usr/src") if d.startswith(DKMS_NAME + "-")]
    except OSError:
        return []


def _make_log(ver) -> str:
    p = f"/var/lib/dkms/{DKMS_NAME}/{ver}/build/make.log"
    if os.path.exists(p):
        keep = f"/root/{DKMS_NAME}-make.log"
        try:
            shutil.copy(p, keep)
            return keep
        except OSError:
            return p
    return ""


def _tail(text, n=LOG_TAIL) -> str:
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    return "\n".join(lines[-n:])

