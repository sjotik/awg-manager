"""Модуль ядра AmneziaWG: проверка сервера, сборка через DKMS, удаление, состояние.

Исходники модуля лежат в пакете (/opt/awg-manager/kmod, версия закреплена при сборке пакета).
При установке они копируются в /usr/src/<имя>-<версия>: так требует DKMS, и обновление пакета
не трогает исходники уже собранного модуля. После обновления ядра DKMS сам пересобирает модуль;
если пересборка не удалась, awg-quick не найдёт модуль и сам запустит amneziawg-go —
VPN продолжит работать в userspace, а status об этом предупредит.
"""

import os
import platform
import re
import shutil
import subprocess

from . import system, ui
from .util import Fail, run

DKMS_NAME = "awg-manager-amneziawg"
MODULE = "amneziawg"
MIN_DISK_MB = 1000                # заголовки ядра, компилятор и dkms занимают ~700 МБ
SECURE_BOOT_VAR = "/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"


def src_dir(ctx) -> str:
    return os.path.join(ctx.proto.root, "kmod")


def bundled_version(ctx) -> str:
    """Версия исходников в пакете (из dkms.conf)."""
    try:
        m = re.search(r'^PACKAGE_VERSION="?([^"\n]+)"?', open(os.path.join(src_dir(ctx), "dkms.conf")).read(), re.M)
        return m.group(1) if m else ""
    except OSError:
        return ""


def kernel() -> str:
    return os.environ.get("VPNM_KMOD_KERNEL") or platform.release()


# ---------- состояние ----------
def installed_versions() -> list:
    """Версии нашего модуля, добавленные в DKMS."""
    if not shutil.which("dkms"):
        return []
    out = run(["dkms", "status", "-m", DKMS_NAME], check=False)
    vers = []
    for line in out.splitlines():
        # «name/ver, kernel, arch: installed» (dkms 3) или «name, ver, kernel, arch: installed» (dkms 2)
        m = re.match(rf"{re.escape(DKMS_NAME)}[/,]\s*([^,:\s]+)", line)
        if m and m.group(1) not in vers:
            vers.append(m.group(1))
    return vers


def built_for(kver, ver=None, state="installed") -> bool:
    """Наш модуль (любой версии или версии ver) собран (state=built) или установлен для ядра kver."""
    if not shutil.which("dkms"):
        return False
    cmd = ["dkms", "status", "-m", DKMS_NAME, "-k", kver] + (["-v", ver] if ver else [])
    ok = ("installed",) if state == "installed" else ("built", "installed")
    return any(line.rstrip().endswith(ok) for line in run(cmd, check=False).splitlines())


def foreign_module() -> str:
    """Модуль amneziawg, поставленный не нами (например, пакет amneziawg-dkms): путь к файлу или ''."""
    path = run(["modinfo", "-k", kernel(), "-F", "filename", MODULE], check=False).strip()
    if not path or path.startswith("(builtin)"):
        return path
    return "" if built_for(kernel()) else path


def loaded() -> bool:
    return os.path.isdir(f"/sys/module/{MODULE}")


def iface_kind(iface) -> str:
    """kernel — интерфейс модуля ядра, userspace — tun от amneziawg-go, '' — интерфейса нет."""
    out = run(["ip", "-d", "link", "show", iface], check=False)
    if not out:
        return ""
    return "kernel" if re.search(rf"\b{MODULE}\b", out) else "userspace"


# ---------- проверка сервера ----------
def check(ctx, refresh=True) -> tuple:
    """Можно ли собрать и загрузить модуль. Возвращает (проблемы [(ключ, аргументы)], пакеты для установки)."""
    problems = []
    if platform.machine() not in ("x86_64", "aarch64"):
        return [("kmod_arch", (platform.machine(),))], []
    virt = run(["systemd-detect-virt", "--container"], check=False).strip()
    if virt and virt != "none" and not os.environ.get("VPNM_KMOD_ALLOW_CONTAINER"):
        return [("kmod_container", (virt,))], []
    try:
        if open("/proc/sys/kernel/modules_disabled").read().strip() != "0":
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
    """Включена ли Secure Boot: неподписанный модуль ядро не загрузит."""
    try:
        data = open(SECURE_BOOT_VAR, "rb").read()
        return len(data) >= 5 and data[4] == 1
    except OSError:
        return False


def installed(pkg) -> bool:
    out = run(["dpkg-query", "-W", "-f=${Status}", pkg], check=False)
    return "install ok installed" in out


_apt_updated = False


def apt_has(pkg, refresh=True) -> bool:
    """Есть ли пакет в репозиториях. Списки обновляются один раз за запуск, если пакет не найден."""
    global _apt_updated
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
    """Метапакет заголовков для семейства ядра (linux-headers-cloud-amd64, linux-headers-generic, ...):
    с ним заголовки новых ядер ставятся сами, и DKMS может пересобрать модуль после обновления."""
    owner = run(["dpkg-query", "-S", f"/boot/vmlinuz-{kv}"], check=False).split(":")[0].strip()
    if not owner:
        return ""
    rdeps = run(["apt-cache", "rdepends", "--installed", "--no-recommends", "--no-suggests", owner], check=False)
    for line in rdeps.splitlines()[2:]:
        name = line.strip().lstrip("|")
        # метапакет — без номера версии ядра в имени: linux-image-amd64, linux-image-generic-hwe-22.04
        if name.startswith("linux-image-") and not re.match(r"linux-image-(unsigned-)?\d", name):
            meta = "linux-headers-" + name[len("linux-image-"):]
            if installed(meta) or apt_has(meta):
                return meta
    return ""


def gcc_package() -> str:
    """Компилятор той же версии, что собирала ядро (из /proc/version), иначе gcc."""
    try:
        text = open("/proc/version").read()
    except OSError:
        return "gcc"
    m = re.search(r"gcc-(\d+)", text) or re.search(r"\bgcc (?:version )?(?:\([^)]*\) )?(\d+)\.", text)
    if m:
        p = f"gcc-{m.group(1)}"
        if installed(p) or apt_has(p, refresh=False):
            return p
    return "gcc"


# ---------- установка и удаление ----------
def install(ctx, pkgs=None) -> None:
    """Поставить пакеты для сборки, собрать модуль через DKMS для текущего ядра и загрузить его.
    При ошибке — Fail с причиной; ничего не загружено, служба останется на userspace."""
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
    old = [v for v in installed_versions() if v != ver]
    dst = f"/usr/src/{DKMS_NAME}-{ver}"
    if ver not in installed_versions():
        shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src_dir(ctx), dst)
        run(["dkms", "add", "-m", DKMS_NAME, "-v", ver], check=False)
    kv = kernel()
    ui.say("kmod_building", ver, kv)
    # сначала сборка новой версии, и только потом удаление старой: при ошибке остаётся рабочий модуль
    with system.temp_swap():
        r = subprocess.run(["dkms", "build", "-m", DKMS_NAME, "-v", ver, "-k", kv], capture_output=True, text=True)
    if r.returncode != 0 and not built_for(kv, ver, "built"):
        log = _make_log(ver)
        _dkms_remove(ver)
        shutil.rmtree(dst, ignore_errors=True)
        raise Fail("kmod_build_failed", _tail(r.stdout + r.stderr), log)
    for v in old:
        _dkms_remove(v)
        shutil.rmtree(f"/usr/src/{DKMS_NAME}-{v}", ignore_errors=True)
    r = subprocess.run(["dkms", "install", "-m", DKMS_NAME, "-v", ver, "-k", kv], capture_output=True, text=True)
    if not built_for(kv, ver):
        raise Fail("kmod_build_failed", _tail(r.stdout + r.stderr), _make_log(ver))
    # ядро, уже установленное, но ещё не загруженное (ждёт перезагрузки): собрать и для него
    newest = newest_installed_kernel()
    if newest and newest != kv and os.path.exists(f"/lib/modules/{newest}/build/Makefile"):
        with system.temp_swap():
            subprocess.run(["dkms", "install", "-m", DKMS_NAME, "-v", ver, "-k", newest], capture_output=True)
    if os.environ.get("VPNM_KMOD_NO_LOAD"):
        return
    if not loaded():
        r = subprocess.run(["modprobe", MODULE], capture_output=True, text=True)
        if r.returncode != 0:
            raise Fail("kmod_load_failed", _tail(r.stderr))


def remove(ctx, quiet=False) -> bool:
    """Убрать наш модуль из DKMS и выгрузить его. Служба должна быть остановлена. True — что-то удалено."""
    vers = installed_versions()
    # выгрузить до удаления файла: modprobe -r ищет модуль на диске; rmmod — запасной путь
    if vers and loaded():
        if subprocess.run(["modprobe", "-r", MODULE], capture_output=True).returncode != 0:
            subprocess.run(["rmmod", MODULE], capture_output=True)
    for v in vers:
        _dkms_remove(v)
    for d in _our_src_dirs():
        shutil.rmtree(d, ignore_errors=True)
    if vers and not quiet:
        ui.say("kmod_removed")
    return bool(vers)


def upgrade(ctx) -> tuple:
    """Из postinst: в пакете новая версия исходников — собрать её (без apt: dpkg держит блокировку).
    Возвращает (собрана ли новая версия, текст ошибки)."""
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
    subprocess.run(["dkms", "remove", "-m", DKMS_NAME, "-v", ver, "--all"], capture_output=True)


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


def _tail(text, n=6) -> str:
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    return "\n".join(lines[-n:])


def state(ctx, iface) -> dict:
    """Для status: что установлено и на чём сейчас работает интерфейс."""
    return {"configured": ctx.server().get("engine", "userspace"),
            "running": iface_kind(iface) or None,
            "module_version": (installed_versions() or [None])[0],
            "built_for_kernel": built_for(kernel()),
            "kernel": kernel(),
            "loaded": loaded(),
            "foreign": foreign_module() or None}
