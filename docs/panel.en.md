# awg-manager: web panel

awg-manager makes it easy to manage WireGuard and AmneziaWG users on your own server. Adding a client takes a couple of clicks, and the QR code or config file is ready right away. Traffic is counted per client and per month. The server can also act as a cascading AmneziaWG node: client traffic leaves for the internet through exit servers (outbounds), either balanced across them or through a fixed exit chosen per client.

The panel is a separate package, `awg-manager-panel`, one per server: it manages both AmneziaWG (awg-manager) and WireGuard (wg-manager). With both installed you switch between them at the top of the side menu; each has its own clients, traffic and settings. Until one is set up, the panel opens on the Services screen, where you can install and set them up.

Everything in the panel is also available in the terminal; the commands are listed at the end of each section.

> Red frames with numbers on the screenshots mark what the text next to them describes.

## Sign-in and access

The panel opens at a secret address like `https://server:port/<secret-path>/` (default port 12345) and asks for a login and password. On the first visit you choose them: a login and a password of 6+ characters, entered twice. The mode and port are changed in Server → Panel access or in the terminal (`awg-manager web …`, `wg-manager web …` and `awg-manager-panel …` are the same):

- `awg-manager web local`: from the server itself only (127.0.0.1); open it through an SSH tunnel, `ssh -L 12345:127.0.0.1:12345 root@server`;
- `awg-manager web public`: from the internet, HTTPS only; without your own certificate the panel creates one and shows its fingerprint to compare;
- `awg-manager web off`: turn it off.

`awg-manager web` shows the address and mode, `web path` issues a new secret path, `web login` sets a new password without the current one (`web login --reset` sets it on the first visit again), `web allow` limits access to a list of IPs (`web allow clear` lifts the limit if your address has changed).

## Overview

![Overview](img/en-overview.webp)

1. **Menu**: the panel's sections.
2. **Summary**: the service, clients online, live outbounds and balancer mode, traffic this month. Each card leads to its section.
3. **Map**: how traffic flows right now, from clients to the server, the balancer, the outbounds and the internet. Line colour shows the client's route: blue for cascade, purple for pinned to an outbound, yellow for direct, red dashes for a dead exit. Each outbound shows its country flag, latency and state; hover a node for details. "Online" keeps only connected clients on the map.
4. **Top bar**: data freshness, this help, language, theme, sign out.

When something needs attention (the service is stopped, packet forwarding is off, all outbounds are dead, the cascade rules are missing), a warning appears above the summary with a link to where it can be fixed.

## Clients

![Clients](img/en-clients.webp)

1. **New client**: a name, a route and, if you like, custom DNS and address.
2. **Search and filters**: by name or IP, online only, by route.
3. **Route** of each client: cascade, direct, or through a specific outbound.
4. **Row actions**: QR code, copy the config, remove the client.
5. **Bulk actions**: tick clients to change the route or remove them all at once.

Click a row to open the client card.

### New client

![New client](img/en-client-add.webp)

1. **Name**: Latin letters, digits, dot, dash, underscore.
2. **Route**:
   - **Cascade**: through the balancer and live outbounds (available when the cascade is on);
   - **Direct**: to the internet from this server's address;
   - **Via outbound**: always through the chosen exit.
3. **If the outbound is unavailable** (for "Via outbound" only): block, send through the cascade, or go direct. Blocking prevents leaks: websites never see the server's address.

"Advanced" holds custom DNS (comma-separated, spaces are fine) and the client address.

### Client card and QR

![Client card](img/en-client-panel.webp)

1. Tabs: **Connect** (QR and config), **Route**, **Traffic** this month, **Details** (rename, issue new keys, remove). New keys make the old config stop working.

![QR code](img/en-client-qr.webp)

Scan the QR with the AmneziaWG or WireGuard app on a phone. You can also copy the config or download the `.conf` file here.

Terminal: `awg-manager add NAME [--route cascade|direct|OUTBOUND] [--fallback blocked|cascade|direct]`, `show NAME`, `route NAME… ROUTE`, `rename`, `reissue`, `remove`.

## Cascade

The cascade sends client traffic to the internet through other servers (outbounds) instead of this one. An outbound is a WireGuard or AmneziaWG client config from an exit server; this server keeps a tunnel to it.

Setting it up from scratch: add at least one outbound, turn the cascade on, pick a balancer mode, and pin individual clients to exits if needed.

![Cascade controls](img/en-cascade.webp)

1. **Turn the cascade on or off.** It cannot be turned on without outbounds. When you turn it off, the panel asks where to send the cascade clients: direct or to a specific outbound.
2. **Balancer**: how new connections are spread across live outbounds:
   - **By ping**: all through the fastest one;
   - **Random**: each to a random one;
   - **Round robin**: new TCP connections take turns;
   - **By load**: more new connections to the outbound that currently carries less traffic.
3. **Probe addresses**: what the cascade service checks through every outbound every 5 seconds to see whether it is alive. Use 1 to 4 entries, each an IPv4 address or a host name (names are re-resolved every 5 minutes). An outbound is considered dead after three failed checks in a row. Saving triggers a check right away.

### Outbounds

![Outbounds](img/en-outbounds.webp)

1. **State**: a green check means alive; a red cross means not responding; a yellow triangle means the tunnel is up (fresh handshake) but the probe addresses do not answer through it. The balancer does not use such an outbound; the card explains why and links to the probe addresses, which are the usual culprit.
2. **Rename**: the name changes at once, the tunnel is not restarted, and pinned clients stay with it.
3. **Country**: detected from the server IP in the config when the outbound is added. Click the flag to pick a country manually or go back to "Auto". A globe instead of a flag means the country could not be detected.
4. **Reason** for the yellow state.
5. **Remove.** An outbound with pinned clients cannot be removed; change their route first. The last outbound cannot be removed while the cascade is on.

The card also shows latency, the share of new traffic (in "By load" mode), handshake time and traffic volume.

Terminal: `awg-manager outbound add NAME --conf FILE`, `outbound list|remove|rename|geo`, `cascade on|off [--to direct|OUTBOUND]`, `balancer ping|random|roundrobin|load`, `config set probe_targets 1.1.1.1,example.com`.

## Traffic

![Traffic](img/en-traffic.webp)

1. **Month**: the arrows move between months.
2. **Collect now**: write a snapshot to the history immediately instead of waiting for the scheduled collection.

You get a monthly summary and a per-client table: downloaded, uploaded, total. The current month is shown live: the last snapshot plus the counter growth since it, and the page refreshes by itself. Snapshots are written to the history on a schedule (the interval is the `collect_interval` setting) and before every service stop, so restarts and reboots do not lose traffic.

Terminal: `awg-manager stats [YYYY-MM] [--name NAME]`, `collect --force`.

## Server

![Server](img/en-server-state.webp)

1. **Sections**: state, engine, settings, backups, services, panel access, diagnostics.
2. **Service**: restart or stop it. Restarting and stopping drop client connections.

**Updates** (below the service): "Check for updates" asks GitHub for the latest release; the server never goes there by itself, only on the button. When a new version exists, "Update" and a "what's new" link appear, plus a "vX available" mark at the bottom of the menu. Everything installed is updated at once, the panel and both services, to one version. The package is installed only if the author's signature and the checksum match; the VPN is not restarted, the panel restarts and the page reloads by itself.

**Engine**: how AmneziaWG runs, as a kernel module (faster) or in userspace (works everywhere); "build" compiles the kernel module on the server. Switching the engine restarts the VPN.

![Settings](img/en-server-settings.webp)

**Settings**: the server address in client configs, DNS and keepalive for new clients, the traffic collection interval, how long history is kept. Language and QR affect terminal output only. Changed fields are marked; "Save" applies them.

**Backups**: download an archive with all keys and settings, or restore the server from one. The archive contains secrets, so keep it like a password. The backup belongs to the selected service.

**Services**: AmneziaWG and WireGuard on this server: installed, set up, running. A missing one is installed with "Install" from the project release of the same version as the panel; the signature, checksums and free space are checked first, and a running VPN is not restarted. Then "Set up": the subnet, port, network interface and server address are already chosen so they do not overlap with the running service. The trash button removes a service completely: the package, settings, clients, keys, outbounds and traffic history; you can download a backup first.

![Panel access](img/en-server-access.webp)

**Panel access**:

- **Mode and port**: 127.0.0.1 only (sign-in through an SSH tunnel) or from the internet over HTTPS. The change is a trial, as on routers: the panel restarts at the new address, where you press "Confirm" in the bar at the bottom within 2 minutes. If you do not, the previous settings come back, so a port closed at the hosting provider or a missing tunnel cannot lock you out. Switching to 127.0.0.1 requires typing the word `local`.
- **Access by IP**: the addresses and subnets the panel opens from (e.g. `192.0.2.10`, `198.51.100.0/24`). Connections from other addresses are dropped at once, so the panel is invisible from outside. 127.0.0.1 is always allowed. The panel will not save a list without your current address.
- **Login and password**: change the login and password (the current password is required).

![Diagnostics](img/en-server-diagnostics.webp)

**Diagnostics**: checks for the "client connected but has no internet" case: kernel packet forwarding, firewall rules, conflicting rules, traffic collection times. Each item has a "?" with an explanation (1), and if something is wrong, the fix is written next to it.

Terminal: `awg-manager status`, `restart|start|stop`, `update check|install`, `awg-manager-panel install|setup|remove awg|wg`, `engine kernel|userspace`, `config list|set`, `backup`, `restore FILE`.
