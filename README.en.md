# wg-manager and awg-manager

**English** · [Русский](README.md)

A manager for your own WireGuard and AmneziaWG VPN server. It installs as a .deb package on top of the stock `wg` / `amneziawg`: answer a few questions and the server is up. A client is added with one command or a couple of clicks, the config and QR code are ready right away, and traffic is counted per client and per month.

It works as a terminal utility (commands and a menu, `--json` output for scripts) and, optionally, through a web panel, one per server for both services.

![Web panel](docs/img/en-readme.webp)

## What it does

- **Clients**: add, rename, issue new keys, remove; the config and QR in the terminal, in the panel or as a `.conf` file. Adding and removing never drops the others' connections.
- **Traffic**: downloaded and uploaded per client for each calendar month, history in SQLite, kept across restarts and reboots.
- **[Cascade](#cascade)** (AmneziaWG): clients reach the internet through other VPN servers, the fastest, random, round robin or by load; each client can be pinned to its own exit or sent direct. Dead exits are taken out automatically, without leaking the server's address.
- **[Engines](#amneziawg-engines)** for AmneziaWG: a kernel module via DKMS (faster) or userspace (works everywhere, LXC included).
- **[Firewall](#firewall)**: ufw and firewalld are configured automatically; other nftables/iptables rules are left alone but checked for conflicts.
- **[Migration](#migrating-an-existing-setup)** of a running `wg-quick` / `awg-quick` server, with rollback.
- **Backups** and restore; **updates** from the project releases with signature checks, on command only.
- **[Web panel](#web-panel)** (optional): all of the above in a browser, installing and setting up services, switching between AmneziaWG and WireGuard, access through an SSH tunnel only or from the internet over HTTPS, with an IP allow list.

| Package | What it is | Architectures |
|---|---|---|
| `awg-manager` | [AmneziaWG](https://github.com/amnezia-vpn) — WireGuard with obfuscation against signature-based blocking; cascade and engines | amd64, arm64 |
| `wg-manager` | plain WireGuard | all |
| `awg-manager-panel` | the web panel for both services | all |

The services are independent and can be installed on the same server: each has its own interface (`awg0` / `wg0`), port, subnet and directory. The panel is optional: without it everything is available in the terminal.

## Supported systems

Debian 12, Debian 13, Ubuntu 22.04, Ubuntu 24.04.

Requires root. Python 3.10 or newer (shipped by default on these systems), no external libraries.

## Installation

Download the package for your architecture and the `SHA256SUMS` file from [Releases](../../releases), then verify the checksum:

```bash
sha256sum -c SHA256SUMS --ignore-missing
sudo apt install ./awg-manager_*_amd64.deb
sudo awg-manager setup
```

`setup` asks for the port, subnet, server address for clients, DNS and engine (see below). The same can be passed as options, without questions:

```bash
sudo awg-manager setup --port 443 --subnet 10.8.0.0/24 --endpoint vpn.example.com --dns 1.1.1.1 -y
```

`wg-manager` works the same way, only the command name differs. Both services can run on one server: each has its own subnet, port and interface.

The web panel is a separate package, `awg-manager-panel`, one per server for both services. Install in either order:

- **service first**: at the end of `setup` you are asked "Web panel: no / local / from the internet" — if you choose the panel, its package of the same version is downloaded from the release and installed (signature and checksum are verified);
- **panel first**: `sudo apt install ./awg-manager-panel_*_all.deb` — the installer asks where to open the panel (127.0.0.1 or the internet) and the port, enables it and prints the address; without a terminal — from the internet on port 12345. Then install and set up AmneziaWG, WireGuard or both in the panel (Server → Services). The signature, checksums and free disk space are checked before installing.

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

## Web panel

The same can be done in a browser: clients with QR codes, routes, the cascade and balancer, monthly traffic, settings, backups and updates. The panel is a separate package, `awg-manager-panel`, one per server: it installs and sets up a missing service from the release, and with both installed you switch between them at the top of the side menu. Removing a service from the panel requires the panel password; installs, updates and removals run one at a time. Panel commands:

```bash
awg-manager-panel                      # status: mode, address, certificate fingerprint, services
awg-manager-panel local                # 127.0.0.1 only; open it through an SSH tunnel
awg-manager-panel public [--port N]    # from the internet, HTTPS only (default port 12345)
awg-manager-panel login                # new login and password (the current one is not needed); --reset — set on the first visit
awg-manager-panel allow add 192.0.2.10 # open the panel only from these addresses; allow clear lifts it
awg-manager-panel off                  # turn it off
awg-manager-panel install wg           # install the second service from the release (awg | wg); setup wg sets it up
awg-manager-panel remove wg            # remove a service completely (purge): settings, clients, keys
```

`awg-manager web …` and `wg-manager web …` do the same: the command is passed to the panel, and if the panel is missing and being enabled, its package installs itself. Removing the panel (`apt purge awg-manager-panel`) does not touch the VPN.

No login or password is generated: on the first visit the panel asks you to choose them (password of 6+ characters, entered twice). The address contains the secret path and the panel is invisible without it, so only someone who was shown the address can create the sign-in.

The panel runs as a separate unprivileged user; actions are carried out by a root helper service. A walkthrough of every section with screenshots is in [docs/panel.en.md](docs/panel.en.md); the same help opens inside the panel (the book icon at the top).

## All commands

| Command | What it does |
|---|---|
| `setup` | set up a new server; `--force` reinstalls with a backup |
| `import` | take over an existing WireGuard / AmneziaWG setup (see below); `--rollback` restores it |
| `add`, `remove`, `rename`, `reissue` | clients |
| `list`, `show`, `stats` | viewing |
| `status` | service, port, clients, firewall, forwarding, traffic collection; for awg also the engine and kernel module |
| `engine [kernel\|userspace\|build]` | awg only: show or switch what runs the VPN |
| `outbound [list\|add\|remove]` | awg only: exit servers of the cascade |
| `cascade [on\|off [--to direct\|OUTBOUND]]` | awg only: turn the cascade on or off; without an argument, show its state |
| `route [NAME ...] [cascade\|direct\|OUTBOUND] [--fallback ...]` | awg only: client route — through the balancer, direct or through its own outbound |
| `balancer [ping\|random\|roundrobin\|load]` | awg only: how the cascade picks an exit |
| `start`, `stop`, `restart`, `reload` | VPN service |
| `config list\|get\|set` | settings: language, traffic collection interval, history retention, DNS and keepalive for new clients, server address, cascade probe addresses |
| `backup [FILE]`, `restore FILE` | archive of settings, clients and traffic history |
| `collect` | take a traffic snapshot manually (normally done by a timer) |
| `uninstall [--keep-data\|--purge]` | tear down the server and remove the package |

Common options: `--lang ru|en`, `-y` (no questions; data is never deleted without asking), `--json` (machine-readable output), `--check` (check a command without changing anything), `-h`, `--version`.

Exit codes: 0 success, 1 error, 2 invalid arguments, 3 server not set up yet.

## AmneziaWG engines

`awg-manager` can run the VPN in three ways:

| Engine | What it is |
|---|---|
| `kernel` | kernel module built on the server via DKMS. The fastest. Default when the server supports it |
| `userspace` | `amneziawg-go` from the package. Works everywhere, but slower and needs more memory |
| `build` | a fresh `amneziawg-go` build made on the server |

Switching on a running server: `awg-manager engine kernel`. The VPN restarts.

About the kernel module:
- It installs `dkms`, `make`, kernel headers and a compiler, about 700 MB of disk. With `-y` and without `--engine kernel` these are not installed, and the VPN runs on `userspace`.
- With less than 1 GB of RAM, a temporary swap file is enabled for the build and removed afterwards.
- After a kernel upgrade DKMS rebuilds the module automatically. Until the module for the new kernel is ready, the VPN runs on `amneziawg-go` and `status` warns about it.
- The module is not installed (the VPN stays on `userspace`) in LXC/OpenVZ containers, with Secure Boot, when module loading is disabled, without headers for the running kernel, or when disk space is low. `setup` explains why.
- The module is registered in DKMS under its own name `awg-manager-amneziawg` and does not conflict with the official `amneziawg-dkms` package. If a module from another package is already installed, that one is used.

About `userspace`:
- The kernel module uses almost no memory. On `userspace` every interface is a separate `amneziawg-go` process: the VPN itself and each cascade outbound. Under load a process takes up to 200 MB and does not give the memory back.
- On servers with little memory, set a limit for these processes via systemd. For example, with 48 MB a process stays within 20–25 MB, at about 230 Mbit/s on one CPU core.

```bash
mkdir -p /etc/systemd/system/awg-manager@.service.d /etc/systemd/system/awg-manager-outbound@.service.d
printf '[Service]\nEnvironment=GOMEMLIMIT=48MiB\n' | tee /etc/systemd/system/awg-manager@.service.d/memlimit.conf \
  > /etc/systemd/system/awg-manager-outbound@.service.d/memlimit.conf
systemctl daemon-reload && systemctl restart 'awg-manager@*' 'awg-manager-outbound@*'
```

The lower the limit, the lower the speed. The setting lives in `/etc` and survives package upgrades. To remove the limit, delete both `memlimit.conf` files and run the last command again.

## Cascade

`awg-manager` only. Clients connect to this server as usual but reach the internet through other WireGuard or AmneziaWG servers, called outbounds. Websites see the exit server's address, not this one.

```bash
awg-manager outbound add nl --conf nl.conf   # the exit server's client config: wg or awg
awg-manager outbound add de --conf de.conf
awg-manager cascade on                       # from now on clients go out only through outbounds
awg-manager outbound list                    # alive or dead, latency, share
awg-manager balancer load                    # change the mode
awg-manager cascade off --to direct          # back to direct
```

An outbound needs a regular client config of the exit server. Keys, address, server and AmneziaWG parameters are taken from it; routes, DNS and `PostUp`-style commands are not, because the cascade manages routing itself. You can add up to 99 outbounds, mixing plain WireGuard and AmneziaWG. While the cascade is off, outbounds stay up but client traffic does not use them.

**Balancer modes** decide where new connections go:

| Mode | How the exit is chosen |
|---|---|
| `ping` | the lowest latency (default). It switches only to a noticeably faster one, so the choice does not flap |
| `random` | at random |
| `roundrobin` | in turn (TCP), everything else at random |
| `load` | the less traffic through an exit, the more new connections it gets |

An open connection stays on its exit until it ends, even if the choice changes.

**Exit checks.** The `awg-manager-balancer` service checks every outbound from inside its tunnel every 5 seconds: a ping to external addresses (1.1.1.1 and 8.8.8.8 by default, changed with `config set probe_targets`), or a TCP connection to port 443 if ICMP is blocked. Pinging the exit server itself is not enough: it answers even when the server has lost its internet connection.

- After three failed checks in a row an exit counts as dead: new connections go through the live ones, UDP flows move to the live ones, TCP connections through the dead exit are cut. An exit is taken back into use after 30 seconds of steady replies, so a flapping exit does not take new connections.
- An exit dead for more than a minute is restarted (at most once every 5 minutes). This helps when the exit's domain now points to a new address or its tunnel has gone down.
- After three successful checks in a row the exit is back in use.

**Client route.** Every client has its own route:

| Route | Where the client's new connections go |
|---|---|
| `cascade` | through the balancer (default) |
| `direct` | straight from this server, bypassing the cascade |
| an outbound name | always through that outbound |

```bash
awg-manager route                             # all clients: route, fallback, what is in effect now
awg-manager route alice nl                    # pin to outbound nl
awg-manager route alice nl --fallback cascade # if nl is dead, use the balancer
awg-manager route bob carol direct            # several clients at once: all or nothing
awg-manager route alice bob --fallback direct # change only the fallback, keep the route
awg-manager add dave --route nl               # set the route when adding (no --route means cascade)
```

- The **fallback** (`--fallback`) is what to do when the client's outbound is dead: `blocked` (default: no internet, but this server's address is never exposed), `cascade` (through the other outbounds) or `direct` (straight from this server). Changing the outbound without `--fallback` keeps the previous fallback. While the cascade is off, the `cascade` fallback works as `blocked`. When the outbound is alive again, new connections go through it, while connections opened on the fallback stay where they are until they end.
- An outbound with pinned clients cannot be removed: the command lists them, change their route first.
- The names `cascade`, `direct` and `blocked` are reserved for outbounds. If such an outbound is left from an earlier version, it keeps working, but no client can be pinned to it: `outbound list` shows how to re-add it under another name.
- **`cascade off`** turns the balancer off. Clients with the `cascade` route need a new place: `cascade off --to direct` or `--to OUTBOUND_NAME` (in a terminal the command asks). Their route changes permanently. Clients pinned to outbounds keep going through them, and their rules and outbound checks stay; if there are none, the cascade is removed completely.
- **`cascade on`** only turns the balancer on; it does not change any client's route.
- `--check` (like `nginx -t`) checks the command and the resulting rules (`nft -c`) without changing anything: `awg-manager route alice nl --check`. It works with `route`, `add`, `remove`, `rename`, `outbound add|remove`, `cascade on|off`, `balancer`, `config set`. The commands themselves apply the rules in one transaction first and write files only after that: if something fails, everything stays as it was.

**No leaks.** While the cascade is on, clients (except those given the `direct` route or fallback) never reach the internet directly, whatever fails: all outbounds dead, the check service crashed, rules flushed. Clients are left without internet, but this server's address is never exposed. Flushed rules are put back by the service. The cascade survives a reboot, a package upgrade (without dropping connections) and `backup` / `restore`.

**MTU** of the tunnel to an exit is 1360: the path to an exit server can be narrower than usual, and large packets would be lost silently. If the outbound config has an `MTU` line, that value is used. TCP segment size is adjusted to the MTU in both directions.

Limitations:
- IPv4 only.
- A download through an exit that dies in the middle of it is cut only when the client sends something. If the client only receives data, the download hangs until the program times out. New connections go through live exits right away.
- An exit that keeps going up and down gets new connections until it is declared dead, and some of them fail. Partial packet loss does not take an exit out of use: that takes three failed checks in a row.
- If the outbound config sets its own `MTU` (for example 1420 from the exit server's config) and the path is narrower, large packets may be lost. Remove the line or lower the value and restart the outbound: `systemctl restart awg-manager-outbound@ob1`.

## Firewall

- **ufw** and **firewalld** are configured automatically: the VPN port is opened and forwarding is allowed, including forwarding to outbounds while the cascade is on. The rules are removed with the package.
- **Custom nftables or iptables rules** (for example your own `/etc/nftables.conf` or Docker rules) are left untouched. The package checks whether they block the VPN, and if they do, `setup` and `status` print the exact lines to add.

## Migrating an existing setup

`import` takes over a server configured by hand with `wg-quick` / `awg-quick`: it reads the config, asks for client names (or takes them from a `key,name` file), makes a backup, disables the stock service and starts its own. `import --rollback` puts everything back.

Import refuses if the server is managed by another panel (wg-easy, WGDashboard) or AmneziaWG runs in an AmneziaVPN Docker container.

## File layout

Everything lives in one directory, `/opt/awg-manager` (or `/opt/wg-manager`):

```
bin/      the program; for awg also awg, awg-quick, amneziawg-go
kmod/     awg only: kernel module sources for DKMS
etc/      settings, server parameters, interface config; for awg also outbounds/ with outbound configs
clients/  client list and their configs
data/     traffic history (SQLite)
backup/   backups
```

The panel lives in `/opt/awg-manager-panel` (settings, login, certificate, interface); its units are `awg-manager-panel-web.service` and `awg-manager-panel-helper.socket`.

Outside `/opt` there is only the `/usr/bin/awg-manager` link, systemd units (`awg-manager@awg0.service`, the traffic collection timer; for the cascade `awg-manager-cascade`, `awg-manager-balancer` and `awg-manager-outbound@obN`) and firewall rules. While the cascade is on or some clients are pinned to outbounds, there are also the `awgm-cascade` nftables table and `ip rule` routing rules.

Logs go to the system journal (journald); there are no separate log files:
- changing commands (from the terminal and from the panel): `journalctl -t awg-manager` (or `-t wg-manager`). Only the action and the result are written, for example `action=add result=ok source=cli`, without client names, addresses, keys or setting values;
- the panel (sign-ins, actions, downloads): `journalctl -u awg-manager-panel-web`;
- the cascade balancer (exit dead or alive, restarts): `journalctl -u awg-manager-balancer`;
- the VPN and outbounds: `journalctl -u awg-manager@awg0`, `journalctl -u awg-manager-outbound@ob1`.

## Upgrade and removal

- **Upgrading the package** does not stop the VPN. The data format is migrated automatically when needed.
- **Updating from the panel or the terminal**: `awg-manager update check` tells whether a new release exists, `awg-manager update install` downloads and installs it. Everything installed from the project (services and panel) is updated to one version. The package is installed only if the `SHA256SUMS` signature by the author's key (the public key ships in the package) and the checksum match. Checks run only on command; there is no automatic updating.
- **`apt remove`** removes the service and firewall rules; data in `/opt` is kept, so reinstalling brings the server back as it was.
- **`apt purge`** first saves an archive to `/root/awg-manager-backup-DATE.tar.gz`, then deletes everything.
- Packages used to build the kernel module (`dkms`, headers, compiler) stay installed; `status` and the removal message show how to remove them.

## Building

Building the packages from source, release signing and the kernel module patch: [docs/building.en.md](docs/building.en.md).

## License

[MIT](LICENSE).

The `awg-manager` package bundles AmneziaWG components under their own licenses: `amneziawg-go` (MIT), `amneziawg-tools` and the kernel module sources (GPL-2.0).
