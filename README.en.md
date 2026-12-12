# wg-manager and awg-manager

**English** · [Русский](README.md)

A terminal utility for your own WireGuard or AmneziaWG VPN server. It installs on top of plain `wg` / `amneziawg` and adds a manager that makes it easy to add clients and keep track of how much traffic each of them uses.

Install the .deb package, answer a few questions, and the server is up. A client is added with one command, the config and QR code are printed right away, and traffic is counted per month.

| Package | Protocol | Architectures |
|---|---|---|
| `awg-manager` | [AmneziaWG](https://github.com/amnezia-vpn) — WireGuard with obfuscation against signature-based blocking | amd64, arm64 |
| `wg-manager` | plain WireGuard | all |

The packages are independent and can be installed on the same server: each has its own interface (`awg0` / `wg0`), port, subnet and directory.

## Supported systems

Debian 12, Debian 13, Ubuntu 22.04, Ubuntu 24.04.

Requires root. Python 3.10 or newer (shipped by default on these systems), no external libraries.

## Installation

Download the package for your architecture and the `SHA256SUMS` file from [Releases](../../releases), then verify the checksum:

```bash
sha256sum -c SHA256SUMS --ignore-missing
sudo apt install ./awg-manager_0.1.0_amd64.deb
sudo awg-manager setup
```

`setup` asks for the port, subnet, server address for clients, DNS and engine (see below). The same can be passed as options, without questions:

```bash
sudo awg-manager setup --port 443 --subnet 10.8.0.0/24 --endpoint vpn.example.com --dns 1.1.1.1 -y
```

`wg-manager` works the same way, only the command name differs.

## Managing clients

```bash
awg-manager add <client_name>                # new client: keys, free IP, config and QR in the terminal
awg-manager list                             # clients, IPs, last handshake, traffic
awg-manager show <client_name>               # config and QR again (--conf or --qr for just one)
awg-manager rename <client_name> <new_name>  # rename, traffic history is kept
awg-manager reissue <client_name>            # new keys, same IP
awg-manager remove <client_name>             # remove (asks for confirmation)
awg-manager stats 2026-10                    # monthly traffic, --name for a single client
```

Adding and removing clients does not drop other clients' connections. Run `awg-manager` without arguments to open the menu.

## All commands

| Command | What it does |
|---|---|
| `setup` | set up a new server; `--force` reinstalls with a backup |
| `import` | take over an existing WireGuard / AmneziaWG setup (see below); `--rollback` restores it |
| `add`, `remove`, `rename`, `reissue` | clients |
| `list`, `show`, `stats` | viewing |
| `status` | service, port, clients, firewall, forwarding, traffic collection; for awg also the engine and kernel module |
| `engine [kernel\|userspace\|build]` | awg only: show or switch what runs the VPN |
| `start`, `stop`, `restart`, `reload` | VPN service |
| `config list\|get\|set` | settings: language, traffic collection interval, history retention, DNS and keepalive for new clients, server address |
| `backup [FILE]`, `restore FILE` | archive of settings, clients and traffic history |
| `collect` | take a traffic snapshot manually (normally done by a timer) |
| `uninstall [--keep-data\|--purge]` | tear down the server and remove the package |

Common options: `--lang ru|en`, `-y` (no questions; data is never deleted without asking), `--json` (machine-readable output), `-h`, `--version`.

Exit codes: 0 success, 1 error, 2 invalid arguments, 3 server not set up yet.

## AmneziaWG engines

`awg-manager` can run the VPN in three ways:

| Engine | What it is |
|---|---|
| `kernel` | kernel module built on the server via DKMS. The fastest. Default when the server supports it |
| `userspace` | `amneziawg-go` from the package. Works everywhere, but slower |
| `build` | a fresh `amneziawg-go` build made on the server |

Switching on a running server: `awg-manager engine kernel`. The VPN restarts.

About the kernel module:
- It installs `dkms`, `make`, kernel headers and a compiler, about 700 MB of disk. With `-y` and without `--engine kernel` these are not installed, and the VPN runs on `userspace`.
- With less than 1 GB of RAM, a temporary swap file is enabled for the build and removed afterwards.
- After a kernel upgrade DKMS rebuilds the module automatically. Until the module for the new kernel is ready, the VPN runs on `amneziawg-go` and `status` warns about it.
- The module is not installed (the VPN stays on `userspace`) in LXC/OpenVZ containers, with Secure Boot, when module loading is disabled, without headers for the running kernel, or when disk space is low. `setup` explains why.
- The module is registered in DKMS under its own name `awg-manager-amneziawg` and does not conflict with the official `amneziawg-dkms` package. If a module from another package is already installed, that one is used.

## Firewall

- **ufw** and **firewalld** are configured automatically: the VPN port is opened and forwarding is allowed. The rules are removed with the package.
- **Custom nftables or iptables rules** (for example your own `/etc/nftables.conf` or Docker rules) are left untouched. The package checks whether they block the VPN, and if they do, `setup` and `status` print the exact lines to add.

## Migrating an existing setup

`import` takes over a server configured by hand with `wg-quick` / `awg-quick`: it reads the config, asks for client names (or takes them from a `key,name` file), makes a backup, disables the stock service and starts its own. `import --rollback` puts everything back.

Import refuses if the server is managed by another panel (wg-easy, WGDashboard) or AmneziaWG runs in an AmneziaVPN Docker container.

## File layout

Everything lives in one directory, `/opt/awg-manager` (or `/opt/wg-manager`):

```
bin/      the program; for awg also awg, awg-quick, amneziawg-go
kmod/     awg only: kernel module sources for DKMS
etc/      settings, server parameters, interface config
clients/  client list and their configs
data/     traffic history (SQLite)
backup/   backups
```

Outside `/opt` there is only the `/usr/bin/awg-manager` link, systemd units (`awg-manager@awg0.service`, the traffic collection timer) and firewall rules.

## Upgrade and removal

- **Upgrading the package** does not stop the VPN. The data format is migrated automatically when needed.
- **`apt remove`** removes the service and firewall rules; data in `/opt` is kept, so reinstalling brings the server back as it was.
- **`apt purge`** first saves an archive to `/root/awg-manager-backup-DATE.tar.gz`, then deletes everything.
- Packages used to build the kernel module (`dkms`, headers, compiler) stay installed; `status` and the removal message show how to remove them.

## Building

Requires Docker. AmneziaWG versions are pinned in `build/binaries.sh` and `build/kmod-src.sh`.

```bash
build/build.sh              # all packages into dist/
build/build.sh awg amd64    # a single package
```

- `amneziawg-go` is built statically (Go, `CGO_ENABLED=0`) and `awg` statically with musl, so the same binaries run on every supported system.
- Only the kernel module sources go into the package; the module itself is built on the server.

### Kernel module patch

`build/kmod-patches/` contains the fix from [PR #265](https://github.com/amnezia-vpn/amneziawg-linux-kernel-module/pull/265) (issue [#259](https://github.com/amnezia-vpn/amneziawg-linux-kernel-module/issues/259)). Without it the module does not build on Ubuntu 7.0.0-38 kernels (HWE for 24.04, 26.04) and Proxmox 7.0.14. Applied patches are listed in `/opt/awg-manager/kmod/VERSION`. Once the fix lands in an AmneziaWG release, the patch should be dropped.

## License

[MIT](LICENSE).

The `awg-manager` package bundles AmneziaWG components under their own licenses: `amneziawg-go` (MIT), `amneziawg-tools` and the kernel module sources (GPL-2.0).
