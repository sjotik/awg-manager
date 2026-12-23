# Web panel

One panel per server for AmneziaWG (`awg-manager`) and WireGuard (`wg-manager`): clients with QR codes, routes, the cascade, monthly traffic, settings, backups and updates. The panel is a separate package, `awg-manager-panel`; the services can be installed and set up right from it. With both installed you switch between them at the top of the side menu; each has its own clients, traffic and settings.

The panel is optional: everything in it is also available in the terminal; the commands are listed at the end of each section.

> Red frames with numbers on the screenshots mark what the text next to them describes.

## First visit and access

The panel opens at a secret address like `https://server:port/<secret-path>/` (default port 12345). The address is shown on install and by `awg-manager-panel`. Without the secret path the panel is not visible, so on the first visit the login and password are chosen by whoever was shown the address: a login and a password of 6+ characters, entered twice. You can change them later in Server → Panel access.

The mode and port are changed there or in the terminal (`awg-manager-panel …`, as well as `awg-manager web …` and `wg-manager web …`, are the same):

- `awg-manager-panel local`: from the server itself only (127.0.0.1); open it through an SSH tunnel, `ssh -L 12345:127.0.0.1:12345 root@server`;
- `awg-manager-panel public`: from the internet, HTTPS only; without your own certificate the panel creates one and shows its fingerprint to compare;
- `awg-manager-panel off`: turn it off.

`awg-manager-panel` shows the address and mode, `path` issues a new secret path, `login` sets a new password without the current one (`login --reset` sets it on the first visit again), `allow` limits access to a list of IPs (`allow clear` lifts the limit if your address has changed).

## Services

![Services](img/en-services.webp)

Server → Services shows AmneziaWG and WireGuard on this server: installed or not, set up or not, running or not. Until one is set up, the panel opens right here.

1. **"+ second service"** in the menu links here while only one is installed.
2. **Install**: the missing service is installed from the project release of the same version as the panel. The signature, checksums and free space are checked first; a running VPN is not restarted. Only one install, update or removal runs at a time.

After the install the panel offers to **set up** the service: the subnet, port, network interface and server address are already picked so they do not clash with the running one. Once both are set up, the menu shows an AmneziaWG / WireGuard switch.

![Removing a service](img/en-service-remove.webp)

The trash button removes a service completely: the package, settings, clients, keys, outbounds and traffic history. You can download a backup first. So that a stray click or someone else's open browser cannot wipe anything, type the package name (1) and the panel password (2).

Terminal: `awg-manager-panel services`, `install awg|wg`, `setup awg|wg`, `remove awg|wg`.

## Overview

![Overview](img/en-overview.webp)

1. **Menu**: the panel sections.
2. **Service switch**: AmneziaWG or WireGuard, when both are set up.
3. **Summary**: the service, clients online, live outbounds and the balancer mode, traffic this month. The cards lead to their sections.
4. **Map**: how traffic flows right now: clients → server → balancer → outbounds → internet. The line colour is the client's route: blue is the cascade, purple is pinned to an outbound, yellow is direct, a red dashed line is a dead exit. Each outbound shows its country flag, latency and state; hover over a node for details. "Online" keeps only connected clients on the map. WireGuard has no cascade: its map shows the clients and the server.
5. **Top bar**: data freshness, this help, language, theme, sign out.

When something needs attention (the service is stopped, packet forwarding is off, all outbounds are dead, the cascade rules are missing), a warning appears above the summary with a link to where it can be fixed.

## Clients

![Clients](img/en-clients.webp)

1. **New client**: a name and, optionally, your own DNS and address; for AmneziaWG also the route.
2. **Search and filters**: by name or IP, online only, by route.
3. **Route** of the client (AmneziaWG): cascade, direct or through a specific outbound.
4. **Quick row actions**: QR code, copy the config, remove the client.
5. **Actions on selected clients**: tick the clients to change their route or remove them all at once.

Clicking a row opens the client card.

### New client

![New client](img/en-client-add.webp)

1. **Name**: Latin letters, digits, dot, hyphen, underscore.
<!-- awg -->
2. **Route**:
   - **Cascade**: through the balancer and live outbounds (available while the cascade is on);
   - **Direct**: to the internet from this server's address;
   - **Through outbound**: always through the chosen exit.
3. **If the outbound is down** (only for "Through outbound"): block, send through the cascade or direct. Blocking prevents leaks: sites never see the server's address.
<!-- /awg -->

"More" holds your own DNS (comma-separated, spaces are fine) and the client address.

### Client card and QR

![Client card](img/en-client-panel.webp)

1. Tabs: **Connect** (QR and config), **Route** (AmneziaWG), **Traffic** this month, **Details** (rename, issue new keys, remove). New keys make the old config stop working.

![QR code](img/en-client-qr.webp)

Scan the QR with the AmneziaWG or WireGuard app on a phone. You can also copy the config or download the `.conf` file here.

Terminal: `awg-manager add NAME`, `show NAME`, `rename`, `reissue`, `remove`; for AmneziaWG also `add NAME --route cascade|direct|OUTBOUND [--fallback blocked|cascade|direct]` and `route NAME… ROUTE`.

<!-- awg -->
## Cascade

AmneziaWG only. The cascade sends client traffic to the internet not from this server but through other servers, the outbounds. An outbound is a WireGuard or AmneziaWG client config from an exit server; the server keeps a tunnel to it.

Setting it up from scratch: add at least one outbound → turn the cascade on → pick the balancer mode → pin individual clients to exits if needed.

![Cascade controls](img/en-cascade.webp)

1. **Turn the cascade on / off.** It cannot be turned on without outbounds. When turning it off, the panel asks where to move the cascade clients: direct or to a specific outbound.
2. **Balancer**: how new connections are spread across live outbounds:
   - **By ping**: all through the fastest;
   - **Random**: each to a random one;
   - **Round robin**: new TCP connections take turns;
   - **By load**: more new connections to the one carrying less traffic right now.
3. **Probe addresses**: what the cascade service knocks on through each outbound every 5 seconds to see whether it is alive. 1 to 4 addresses: IPv4 or a host name (names are re-resolved every 5 minutes). An outbound is dead after three failed checks in a row. Checks run right after saving.

### Outbounds

![Outbounds](img/en-outbounds.webp)

1. **State**: a green tick is alive; a red cross is not answering; a yellow triangle means the tunnel is up (fresh handshake) but the probe addresses do not answer through it. The balancer does not use such an outbound; the card explains why and links to the probe addresses, which are usually the culprit.
2. **Rename**: the name changes at once, the tunnel is not restarted, pinned clients stay with it.
3. **Country**: detected from the server IP in the config when the outbound is added. Click the flag to pick a country by hand or go back to "Auto". A globe instead of a flag means the country could not be detected.
4. **Reason** for the yellow state.
5. **Remove.** An outbound with pinned clients cannot be removed; change their route first. The last outbound cannot be removed while the cascade is on.

The card also shows latency, the share of new traffic (in "By load" mode), handshake time and traffic volume.

Terminal: `awg-manager outbound add NAME --conf FILE`, `outbound list|remove|rename|geo`, `cascade on|off [--to direct|OUTBOUND]`, `balancer ping|random|roundrobin|load`, `config set probe_targets 1.1.1.1,example.com`.
<!-- /awg -->

## Traffic

![Traffic](img/en-traffic.webp)

1. **Month**: the current calendar month by default, the arrows go to earlier ones.
2. **Collect now**: write a snapshot to the history right away instead of waiting for the scheduled run.

A month summary and a per-client table: downloaded, uploaded, total. The current month is shown live: the last snapshot plus the counter growth since then, and the page refreshes by itself. Snapshots are written to the history on a schedule (the period is set in the settings, `collect_interval`) and before every service stop, so restarts and reboots do not lose traffic.

Terminal: `awg-manager stats [YYYY-MM] [--name NAME]`, `collect --force`.

## Server

![Server](img/en-server-state.webp)

1. **Sections**: state, engine (AmneziaWG), settings, backups, services, panel access, diagnostics.
2. **Service**: restart or stop it. Restarting and stopping drop client connections.

**Updates** (below the service): "Check for updates" asks GitHub for the latest release; the server never goes there on its own, only on the button. If there is a new version, "Update" and a "what's new" link appear, and a "vX available" badge shows at the bottom of the menu. Everything installed is updated at once, the panel and both services, to one version. A package is installed only if the author's signature and the checksum match; the VPN is not restarted, the panel restarts and the page reloads by itself.

<!-- awg -->
**Engine** (AmneziaWG): how to run the VPN, as a kernel module (faster) or in userspace (works everywhere); "build" builds the kernel module on the server. Changing the engine restarts the VPN.
<!-- /awg -->

![Settings](img/en-server-settings.webp)

**Settings**: the server address in client configs, DNS and keepalive for new clients, the traffic collection period, how long to keep history. Language and QR affect terminal output only. Changed fields are marked and saved with "Save".

**Backups**: download an archive with all keys and settings, or restore the server from one. The archive holds secrets; keep it like a password. The backup belongs to the selected service.

![Panel access](img/en-server-access.webp)

**Panel access**:

- **Mode and port**: 127.0.0.1 only (sign in through an SSH tunnel) or from the internet over HTTPS. The change is a trial, as in routers: the panel restarts on the new address, and there you have 2 minutes to press "Confirm" in the bar at the bottom of the screen. Without confirmation the previous settings return, so a port closed by the hoster or a forgotten tunnel cannot lock you out. Switching to 127.0.0.1 requires typing `local`.
- **Access by IP**: addresses and subnets the panel opens from (for example `192.0.2.10`, `198.51.100.0/24`). Connections from other addresses are dropped at once, the panel is invisible from outside. 127.0.0.1 is always allowed. The panel will not save a list without your current address.
- **Login and password**: change the login and password (the current password is required).

![Diagnostics](img/en-server-diagnostics.webp)

**Diagnostics**: checks for "the client connected but there is no internet": kernel packet forwarding, firewall rules, conflicting rules, traffic collection time. Each item has a "?" with an explanation (1); if something is wrong, the fix is written next to it.

Terminal: `awg-manager status`, `restart|start|stop`, `update check|install`, `config list|set`, `backup`, `restore FILE`; for AmneziaWG also `engine kernel|userspace|build`.
