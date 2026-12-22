"""Protocol descriptions: what differs between wg-manager and awg-manager."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Proto:
    name: str            # wg | awg
    package: str         # wg-manager | awg-manager
    title: str           # WireGuard | AmneziaWG
    iface: str           # wg0 | awg0
    obfuscation: bool    # Jc/Jmin/... in the config
    bundled_bins: bool   # binaries ship in /opt/X-manager/bin
    legacy_dir: str      # configs of a stock install (for import)
    legacy_unit: str     # stock unit, {} = interface
    nft_prefix: str      # nftables table prefix
    cascade: bool = False  # cascade: outbounds to exit servers

    @property
    def root(self) -> str:
        return os.environ.get("VPNM_ROOT", f"/opt/{self.package}")

    @property
    def bin_dir(self) -> str:
        return os.path.join(self.root, "bin")

    @property
    def engine_dir(self) -> str:
        """amneziawg-go built on the server (setup --engine build); outside package files so upgrades keep it."""
        return os.path.join(self.root, "engine")

    @property
    def tool(self) -> str:
        """wg, or the full path of the bundled awg."""
        return os.path.join(self.bin_dir, "awg") if self.bundled_bins else "wg"

    @property
    def quick(self) -> str:
        return os.path.join(self.bin_dir, "awg-quick") if self.bundled_bins else "wg-quick"

    @property
    def collect_timer(self) -> str:
        return f"{self.package}-collect.timer"

    def env(self) -> dict:
        """Environment for wg-quick/awg-quick: bundled binaries first in PATH."""
        e = dict(os.environ)
        if self.bundled_bins:
            e["PATH"] = self.bin_dir + ":" + e.get("PATH", "/usr/sbin:/usr/bin:/sbin:/bin")
            e["WG_QUICK_USERSPACE_IMPLEMENTATION"] = os.path.join(self.bin_dir, "amneziawg-go-run")
            e["WG_SUDO"] = "1"
        return e


WG = Proto(
    name="wg", package="wg-manager", title="WireGuard", iface="wg0",
    obfuscation=False, bundled_bins=False,
    legacy_dir="/etc/wireguard", legacy_unit="wg-quick@{}", nft_prefix="wgm",
)

AWG = Proto(
    name="awg", package="awg-manager", title="AmneziaWG", iface="awg0",
    obfuscation=True, bundled_bins=True,
    legacy_dir="/etc/amnezia/amneziawg", legacy_unit="awg-quick@{}", nft_prefix="awgm",
    cascade=True,
)

PROTOS = {"wg": WG, "awg": AWG}

# the web panel is a separate package managing any installed PROTOS service
PANEL = Proto(
    name="panel", package="awg-manager-panel", title="Panel", iface="",
    obfuscation=False, bundled_bins=False, legacy_dir="", legacy_unit="", nft_prefix="",
)
