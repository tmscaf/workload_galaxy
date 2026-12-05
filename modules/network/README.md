# Network Galaxy

A live map of a home or small-office network behind a pfSense router: every device, what each
one is talking to on the internet, what the firewall is turning away, and anything that looks
abnormal, reported in plain words with what to do about it.

![The Galaxy view of a home network](../../docs/screenshots/network-galaxy.png)

It is the Network module of the [Workload Galaxy](../../README.md) suite, and it runs on its
own: one container, on a machine of yours.

- **It watches; it does not manage the router.** It reads ntopng with a login that has no admin
  rights and listens to the firewall's log. It never connects to the router to change it.
- **No cloud.** It runs on your network and no address is sent anywhere to be looked up. The
  optional plugins download public lists (block lists, a places database) and nothing else.
- **Blocking is optional and yours to approve.** With a small script on the router, addresses
  and whole countries can be blocked from the page behind a separate password; the router pulls
  the list and checks it again itself. Leave the script out and nothing is ever blocked.
- **Tested on one router:** a Netgate 3100 on pfSense Plus 23.09.1. See
  [Set up the router](#set-up-the-router-pfsense) before installing anything on yours.

Every screenshot here is the built-in sample network, which you can
[run without a router](#run-it-without-a-router).

## Contents

- [A look around](#a-look-around) · [Run it without a router](#run-it-without-a-router)
- [What it reports](#what-it-reports) · [Where the data comes from](#where-the-data-comes-from)
- [Blocking](#blocking) · [Blocking a whole country](#blocking-a-whole-country)
- [Defences on the map](#defences-on-the-map)
- [Plugins](#plugins): [Ad blocker](#ad-blocker) · [World map](#world-map)
- [VPN connections](#vpn-connections) · [Wi-Fi: where does a connection break?](#wi-fi-where-does-a-connection-break)
- [Set up the router (pfSense)](#set-up-the-router-pfsense) · [Deploy to Kubernetes](#deploy-to-kubernetes) · [The site file](#the-site-file)
- [Configuration](#configuration) · [Limits](#limits) · [Layout](#layout)

## A look around

| On the map | Means |
|---|---|
| A star | A device on your network, grouped by kind (servers, computers, phones & tablets, TV & media, smart home, printers, network gear, unidentified) |
| A point beyond the gateway | An internet service your devices use, grouped by service ("Netflix", "github.com"), not by address |
| A line | Traffic; brighter means more of it |
| "The internet (inbound)" | What the outside can reach through your port forwards |
| A pink diamond | A defence: DNS blocking, the firewall, or your block list. A dashed line to it is something it stopped |
| Triage | Findings in plain words: what was seen, why it matters, what to do |
| Wi-Fi | Where a connection breaks: latency and loss hop by hop, access points, every Wi-Fi device's signal and drops |

**Strata** stacks the same network in planes: the internet, the defences in between (DNS
blocking, the firewall, your own block list), your devices, the addresses in use, and the router.
A dashed red line to a defence is something that was stopped there; see
[Defences on the map](#defences-on-the-map).

![Strata: the internet, the defences, devices, addresses and the router as stacked planes](../../docs/screenshots/network-strata.png)

**Triage** reports findings in plain words: a device talking to a known-bad address, unusual
upload volume, port forwards open to everyone, port scans, repeated blocked lookups, newly
joined devices.

![Network triage](../../docs/screenshots/network-triage.png)

**Wi-Fi** shows where a connection breaks, and the optional **World map** plugin shows where on
Earth the traffic comes from and goes to. Each has its own section below:
[Wi-Fi](#wi-fi-where-does-a-connection-break), [World map](#world-map).

<p>
  <a href="#wi-fi-where-does-a-connection-break"><img src="../../docs/screenshots/network-wifi.png" width="49%" alt="Wi-Fi: the shared path, access points and per-device signal"></a>
  <a href="#world-map"><img src="../../docs/screenshots/network-worldmap.png" width="49%" alt="The world map plugin's page"></a>
</p>

It uses the same 3D front end and graph format as the suite's
[Kubernetes module](../kubernetes/README.md), fed by a pfSense router instead of a cluster.

## Run it without a router

In Docker, from a clone of the repository:

```bash
docker build -f modules/network/Dockerfile -t network-galaxy .
docker run --rm -p 8098:8080 --read-only --tmpfs /tmp \
  -e NETGALAXY_MODE=sample -e NETGALAXY_SYSLOG_PORT=0 -e NETGALAXY_SINKHOLE_IPS=10.99.0.1 \
  -e NETGALAXY_ROUTER_IP=10.20.0.1 -e NETGALAXY_LAN_CIDRS=10.20.0.0/24 \
  -e NETGALAXY_WORLDMAP_ENABLED=true -e NETGALAXY_ADBLOCK_ENABLED=true network-galaxy
# open http://127.0.0.1:8098/
```

Or from a Python virtual environment:

```bash
cd modules/network
python3 -m venv .venv && .venv/bin/pip install -r collector/requirements.txt pytest
cd collector
PYTHONPATH=../../../core/py NETGALAXY_MODE=sample NETGALAXY_SYSLOG_PORT=0 NETGALAXY_SINKHOLE_IPS=10.99.0.1 \
  NETGALAXY_ROUTER_IP=10.20.0.1 NETGALAXY_LAN_CIDRS=10.20.0.0/24 \
  ../.venv/bin/uvicorn netgalaxy.main:app --port 8098
# open http://127.0.0.1:8098/
```

`sample` mode serves a made-up network (16 devices) with one of each kind of finding. The two
`_ENABLED` settings in the Docker command turn on the plugins' pages; add them to the second
command for the same.

Tests: `cd collector && ../.venv/bin/python -m pytest -q ../tests`.

## What it reports

| Category | Examples |
|---|---|
| Known-bad contact | A device with open connections to an address on a threat list; an attempt to reach one that the firewall stopped |
| Unusual behaviour | A device uploading far more than its own normal; contacting far more hosts than usual; a high ntopng behaviour score |
| Open to the internet | Every port forward; admin services (SSH, databases, remote desktop, Webmin) open to everyone; forwards pointing at a machine that is off |
| Turned away | Connection attempts the firewall dropped, the busiest sources and ports, port scans |
| Blocked lookups | Devices that keep asking for names on the DNS block list |
| Wi-Fi & connection | The internet line, router or DNS slow or dropping pings; an access point offline, on a crowded channel, mesh-linked or on a slow cable; a device with a weak signal, a noisy link, or that keeps dropping |
| Devices | Devices that joined in the last day; devices that could not be identified |
| Monitoring | ntopng unreachable; router logs not arriving; UniFi controller unreadable; pings not running |

"Unusual" is judged against each device's own history, so it needs about an hour of readings
before it says anything, and nothing is called "new" during the first day.

## Where the data comes from

| Source | What it gives | How |
|---|---|---|
| ntopng on the router | Devices, their traffic rates, who talks to whom, application names, threat-list flags | REST API, polled every 30 s with a login that has no admin rights |
| Router syslog | Firewall blocks, DHCP leases (address ↔ MAC ↔ the name a device gave itself) | The router sends UDP syslog to this app |
| Reachability checks | Whether a quiet server is still up | One TCP connection, opened and closed, to each port-forward target and each server named in the site file, every 2 minutes |
| UniFi controller | Access points and switches, which access point each Wi-Fi device is on, signal, re-sent frames, channel use, joins and drops | Its API, read every 30 s with a View Only login |
| Pings | Round-trip time and loss to the router, the ISP gateway, the internet, each access point and each Wi-Fi device; one DNS lookup through the router | ICMP echo from the app: every 5 s for the shared path, access points and watched devices, every 30 s for other Wi-Fi devices |
| Site file (JSON) | What cannot be observed: port forwards, names for your servers, which machines are VMs on which host | the suite's Settings page, or a JSON file mounted read-only |

The app never connects to the router to change it. The one thing it can influence is the list of
addresses you chose to block, which the router pulls (see Blocking).

## Blocking

Findings about a known-bad address or a port scan, and internet services that are a bare address,
get a **Block** button. Blocking needs the action password; viewing does not.

```
you click Block (reason, 1 day / 7 days / 30 days / permanent)
  -> the app adds the address to its list (data volume, survives restarts)
  -> every minute the router runs /root/netgalaxy/netgalaxy-sync.php: it fetches the list
     (token + the router's own address are checked), validates every line again, and loads what
     passes into the pfBlockerNG table pfB_NetGalaxy_v4, blocked in both directions
  -> on its next fetch it reports the hash of what it loaded, so the app shows "on the router since ..."
```

What can never be blocked, checked by the app and again by the router: anything that is not a
public IPv4 address, ranges wider than /24, your LAN, the router's own addresses and gateways, the
DNS servers in `NETGALAXY_BLOCK_PROTECT` and `/root/netgalaxy/protect`, and more than 2000 entries.
The app holds no router credentials, so the most a compromised app can do is add internet
addresses to that one list.

### Blocking a whole country

On the world map (the [World map](#world-map) plugin), click a country and choose **Block all of
...**. The panel says how much that covers before anything is blocked, and which of your devices
are talking to that country right now.

```
you block a country (reason, 1 day / 7 days / 30 days / permanent)
  -> the app keeps one entry, "country:CN"
  -> for the router it becomes every IPv4 range registered in that country (about 8,000 for China),
     from DB-IP's free country list, which the app fetches once a month and keeps in its data folder;
     protected addresses are cut out of the ranges that hold them
  -> the router's sync script asks for countries, checks each range again, and loads them into the
     same table, after the addresses
  -> the country is drawn struck out on the map with a red border that pulses (a small country gets
     a ring round it as well), and shows "on the router since ..." once loaded
```

A country block stops traffic **in both directions for every device**: sites and services hosted
there stop working, and so does anything one of your devices needs from there. It is IPv4 only,
like the rest of the list. A country is where an address is registered, so a service that is run
from one country on addresses registered in another is not caught, and the other way round.

What keeps it in bounds:

- The app refuses the country your own connection is in (the country of the site details'
  `publicAddress`, else of the ISP gateway), more than 25 countries, and more than 120,000 ranges
  in all. The United States alone is about 156,000.
- The router's script loads a country's ranges only while `ALLOW_COUNTRIES` at its top is `true`.
  Set it to `false` and that router never loads anything wider than a /24, whatever the app sends.
- On the router each range is checked like any other line, may be no wider than a /8, and may
  not touch your networks, the router's addresses and gateways, `/root/netgalaxy/protect`, or any
  private or reserved range. At most 150,000.
- A router still running the older script is handed the addresses alone, as before. The country
  is kept and the page says the script has to be updated.
- While the monthly list cannot be read, the router is told to keep the list it has; it is never
  handed one with a country missing.
- Before it loads a list with countries in it, the router's script checks that the firewall's
  tables have room for it **twice over**, counting what every other table holds: pf keeps two
  copies of each table while it reloads its rules, and a list that only just fits can stop the
  next reload. Short of room, nothing is changed.
- If the firewall cannot load the list, or there is not that room (*System > Advanced > Firewall &
  NAT > Firewall Maximum Table Entries*), what was loaded before stays, and the page says so.

The pfBlockerNG list `NetGalaxy` (Deny Both, local feed `/var/db/pfblockerng/netgalaxy.txt`) keeps
the table across filter reloads and reboots. Its feed always contains `192.0.2.1`, a documentation
address, because pfBlockerNG removes a list's rules while the list is empty.

Router setup (once, and again when the script changes, as it did for country blocks in 0.5.0):
copy `deploy/router/netgalaxy-sync.php` to `/root/netgalaxy/`, put the list's
URL in `/root/netgalaxy/url` and the token in `/root/netgalaxy/token` (mode 600), add the pfBlockerNG
list above, and add a cron entry `* * * * * root /usr/local/bin/php -q /root/netgalaxy/netgalaxy-sync.php`.
App setup: Secret `network-galaxy-actions` with `admin-password` and `blocklist-token`.

> **Tested on one router only.** The sync script has run on a single **Netgate 3100** (32-bit ARM,
> 2 GB of memory) with **pfSense Plus 23.09.1** (PHP 8.2) and pfBlockerNG, and nowhere else: not on
> other Netgate models, not on pfSense CE, not on other versions. It runs as root every minute and
> changes what the firewall blocks. Read it before you install it, keep a copy of the script it
> replaces, and install it at your own discretion and risk. Country blocks load thousands of
> ranges into the firewall; on a router with little memory, or if you are in any doubt, set
> `ALLOW_COUNTRIES` to `false` at the top of the script, and the router then never loads anything
> wider than a /24. Nothing in this module is needed for the router to keep working: delete the
> cron entry and the script, and it is as it was.

## Defences on the map

What stands between your devices and the internet is drawn too. In **Strata** it has a plane of
its own, *Defences*, between the internet and your devices; in **Galaxy** the same points ring
the centre. A dashed, red-grey line to one of them is something that was stopped there. It
carries a count, never a rate, and is not listed among the connections.

![The Defences plane in Strata, with DNS blocking selected](../../docs/screenshots/network-defences.png)

| Point | Shown when | Lines to it | Its panel |
|---|---|---|---|
| **DNS blocking** | `NETGALAXY_SINKHOLE_IPS` is set | From each device connecting to the block page now | Blocked connections per device; with the [ad blocker](#ad-blocker) on, how many names it publishes and a link to its page |
| **Firewall** | The router's firewall log is arriving | From *The internet (inbound)* when there are port forwards; from a device whose outgoing attempt was refused | Attempts turned away, how many sources, how many on a known-bad list, and who knocked most |
| **Your block list** | You have blocked at least one address | From each blocked service still on the map | How many addresses, and whether the router has applied them |

Two limits. Outside addresses the firewall turned away are not on the map, so they show as one
count and one line, not a line each. And DNS blocking shows which devices are being blocked and
how much, not which names they asked for.

## Plugins

A plugin is an optional add-on inside the module. Each has a switch in the suite's Settings page,
under a heading of its own in the Network form, and is off until you turn it on. The plugins are
the ones in [`collector/netgalaxy/plugins`](collector/netgalaxy/plugins); the module loads no
others.

### Ad blocker

Publishes one list of ad and tracker names for the router's DNS blocking to pull, and shows which
devices are running into it.

![The ad blocker's page](../../docs/screenshots/network-adblock.png)

```
Settings names the block lists to use, plus names of your own to always block or never block
  -> the plugin fetches each list from its publisher, keeps only what is a plain host name,
     joins them, takes out what must never be blocked, and publishes the result at
     /api/v1/plugins/adblock/feed (the router token and the router's own address are checked)
  -> the router's DNS blocking fetches that address on its own schedule, like any other list
```

It keeps the rule the rest of the module follows: the app holds no router credentials and never
connects to the router. It also bundles no block list. Each one is fetched while the plugin runs,
from the address you give it, and stays under its publisher's licence.

**Turn it on.** Settings > Network > *Plugin: Ad blocker*:

| Setting | Variable | Meaning |
|---|---|---|
| Turn on the ad blocker | `NETGALAXY_ADBLOCK_ENABLED` | Off by default |
| Block lists | `NETGALAXY_ADBLOCK_LISTS` | Web addresses of block lists, one per line. Hosts files, lists of one name per line, and plain ad-blocker rules are all read |
| Always block | `NETGALAXY_ADBLOCK_BLOCK` | Names of your own to block |
| Never block | `NETGALAXY_ADBLOCK_ALLOW` | Names that must keep working. Covers the name and everything under it, and wins over every list |
| Fetch the lists every (hours) | `NETGALAXY_ADBLOCK_REFRESH_HOURS` | `24` |
| Most names to publish | `NETGALAXY_ADBLOCK_MAX_NAMES` | `300000`. A small router has limited memory for DNS blocking |

The list is served only when the router token (`NETGALAXY_BLOCKLIST_TOKEN`, Settings > Network >
Blocking) is set, and only to the addresses allowed to fetch the block list.

**Router setup (once).** In pfBlockerNG, add a DNSBL group with one source: the address the
plugin's page shows under *The router*, with your router token on the end
(`http://<this app>/api/v1/plugins/adblock/feed?token=<token>`). Set the group's action to Unbound
and its update frequency to what suits you; once an hour is the most often pfBlockerNG fetches.
Then run pfBlockerNG's update once. The plugin's page shows when the router last fetched the list
and whether it has the current one.

**What is kept from reaching the router:**

- Names for your own network (`.lan`, `.local`, `.home.arpa`, `.internal` and the like), bare
  words and addresses are never published, whatever a list says.
- An ad-blocker rule about part of a page (`site##.banner`), a rule with options or a path, and an
  exception rule are ignored; none of them puts the site itself on the list.
- A list that cannot be fetched keeps its last good copy, in the data folder if there is one, so
  a publisher's outage or a restart does not shrink what the router blocks.
- While a list has no good copy yet, the feed answers 503 for the first 15 minutes of a run, so
  the router keeps the list it has instead of loading a short one.

Triage says when a list cannot be fetched, when a setting was left out and why, when the list is
full, and when the router has stopped fetching it.

**Limits.** Blocking by name cannot stop ads that come from the same name as the content, or
reach a device that looks names up somewhere else over an encrypted connection. Changes reach the
router when it next fetches, not at once. Which names each device asked for is not shown; the
page counts connections to the block page, as the rest of the module does.

### World map

Shows where on Earth the other end of your network's traffic is: a map of the world with a line
between home and each place, moving the way the traffic goes.

![The world map plugin's page](../../docs/screenshots/network-worldmap.png)

Five kinds of traffic, each a layer you can switch off:

| Layer | What it is | Read from |
|---|---|---|
| Turned away by the firewall | Connection attempts from the internet that the firewall blocked | The router's firewall log |
| Coming in through your port forwards | Who on the internet is connected to something you have opened | ntopng's connections |
| Where your devices are talking to | The internet services your devices are using, by data rate | ntopng's connections |
| Stopped on the way out | What the firewall refused to let a device send | The firewall log |
| VPN connections and knocks | Where VPN connections come from, failed logins, and packets sent to the VPN port without your key | The VPN status report and log |

The two firewall layers can look back 15 minutes, an hour or 24 hours; the others are what is
happening now. Countries are shaded by how much they have on the layers that are showing. Click a
place for its addresses, who each belongs to, the ports it knocked on or the device using it, and
a Block button where blocking makes sense. Click a country for its totals, and to
[block it as a whole](#blocking-a-whole-country). The wheel zooms, a
drag moves the map, and *Full screen* fills the screen with it. On a phone, where the browser
usually has no full screen for a page (Safari on an iPhone), the button lays the map over the
whole window instead, and the suite bar steps aside for as long; turn the phone on its side for
the widest map. The browser's own bars stay, as only the browser can hide those.

The plugin collects nothing new: it places what the module already reads. The firewall's day of
history is kept in memory, in five-minute steps, and starts again when the module restarts.

**Where the places come from.** Each address is looked up in a database kept in the module's data
folder. No address is sent anywhere to be looked up. The one thing fetched from the internet is
the database itself: by default [DB-IP](https://db-ip.com)'s free "lite" databases, under their
licence (CC BY 4.0), which the page credits. A new edition is fetched once a month, and a
download that fails keeps the copy already in use. Nothing is bundled.

**Turn it on.** Settings > Network > *Plugin: World map*:

| Setting | Variable | Meaning |
|---|---|---|
| Turn on the world map | `NETGALAXY_WORLDMAP_ENABLED` | Off by default |
| Where home is | `NETGALAXY_WORLDMAP_HOME` | A latitude and a longitude, e.g. `51.5, -0.12`. Empty: placed from your public internet address (the site details' `publicAddress`, else the address the internet has been knocking on) |
| Detail | `NETGALAXY_WORLDMAP_DETAIL` | `city` (default): each address in its city, a 60 MB download each month, about 125 MB in the data folder. `country`: the country only, a 4 MB download |
| Your own places database | `NETGALAXY_WORLDMAP_DATABASE` | The file path or web address of another database in MMDB format, such as MaxMind's GeoLite2-City. Empty: DB-IP's |

It needs the data folder to be writable and the module to be able to reach `download.db-ip.com`.
With city detail, leave about 300 MB free in the data folder: a new edition is written beside the
old one, and where there is no room for both the old one is removed first. The Kubernetes base's
200 MB volume is enough for that.

Triage says when a database could not be fetched or refreshed, and when *Where home is* cannot be
read.

**Limits.** A place is where an address is registered: usually right to the city for a home line,
and often only the data centre, or the company's head office, for anything hosted. An address
behind a VPN service or a content network shows where that service's server is, not where the
person is. Only the busiest 300 places per layer are drawn; the rest are counted. Connections are
the busiest ones the module reads from ntopng each refresh, not every one. The outline of the
world is [Natural Earth](https://www.naturalearthdata.com)'s, at 1:110m, which is too coarse to
show the smallest countries; their places are still drawn.

## VPN connections

The **VPN** tab lists who is connected to the router's OpenVPN server right now (user, device, where
they connect from, tunnel address, how long, data used) and recent connects, disconnects and failed
logins. On the map each session is a node in the **VPN connections** group, hanging off the router,
with lines to the home devices it uses (what ntopng sees from its tunnel address).

Two feeds, both started by the router:

- **Status, once a minute**: the same sync script that pulls the block list also posts the VPN
  server's client list (pfSense's `openvpn_get_active_servers()`) to `/api/v1/vpn-status`, with the
  same token and sender check. This decides who is "connected now".
- **The VPN log**: remote logging's *VPN Events* forwards OpenVPN's log over the syslog feed, so
  connects and disconnects show within seconds, and failed logins and scanners knocking on the VPN
  port are counted.

Nothing here can disconnect anyone or change the VPN. Set `NETGALAXY_VPN_CIDRS` to the tunnel
network so tunnel addresses are drawn as VPN sessions, not as devices. Sessions and the last 300
events are kept in `vpn.json` in the data folder.

## Wi-Fi: where does a connection break?

![Wi-Fi: the shared path, access points and per-device signal](../../docs/screenshots/network-wifi.png)

A Wi-Fi device reaches the internet over a chain, and each link fails in its own way:

```
device ~~ radio link ~~ access point -- cable or mesh -- router -- ISP gateway -- the internet
```

The **Wi-Fi** tab measures every link of that chain and names the first one that looks wrong.

| It says | Because |
|---|---|
| Internet line / Internet | The router answers but the ISP's gateway or the internet beyond it is slow or losing pings |
| Router | The router itself answers late or drops pings on the wired network |
| Name lookups | The connection is fine but the router's DNS resolver is slow or failing |
| Access point | The access point is offline, loses pings on its wired side, is mesh-linked, or its cable linked below 1 Gbps |
| Crowded or noisy air | The channel is 70%+ busy, or 20%+ of frames to the device are re-sent although its signal is strong |
| Weak signal | The device's signal is below -72 dBm (very weak below -80) |
| Keeps dropping | It fell off the Wi-Fi and came back 3+ times in an hour or 6+ in a day, or hops between access points |
| The device itself | Everything above is healthy, yet the device answers pings poorly while in use |

Open a device for its path hop by hop, 24 hours of history on one clock for the device, its access
point, the router and the internet (who stopped answering first), its signal over time and its events.
**Test now** pings all its hops side by side for a few seconds; **Watch closely** pings it every 5 s
instead of every 30 s and keeps pinging while it is off the Wi-Fi.

Things to know:

- Pings come from where the app runs: a wired machine. A healthy router and access point with a
  struggling device therefore points at the radio link between them.
- Phones and tablets sleep and ignore pings while idle. Loss on an idle or power-saving device is not
  counted against it; its signal, re-sent frames and drops are.
- Drops come from the controller's own event list when it serves one, and are otherwise worked out
  from the change between two readings (a device that re-joins between readings still shows, because
  its association time restarts).
- Nothing is changed on the controller: the app signs in and reads. A **View Only** admin is enough
  (UniFi: Settings > Admins > add a local admin with the role View Only).

Setup: `NETGALAXY_UNIFI_URL` plus the login (on Kubernetes: the Secret `network-galaxy-unifi`, keys
`user` and `password`, written from `UNIFI_USER` and `UNIFI_PASSWORD` in the cluster's secrets file),
and `NETGALAXY_ISP_GATEWAY` for the first hop beyond the router. On Kubernetes the pod needs the
sysctl `net.ipv4.ping_group_range` (it is in `deploy/k8s`); no capability or root is needed.

## Set up the router (pfSense)

All of this has been run against one router, a Netgate 3100 on pfSense Plus 23.09.1; see the
note under [Blocking a whole country](#blocking-a-whole-country) before installing the script
that blocking needs.

1. **ntopng** (Diagnostics > ntopng Settings): enabled on the LAN interface.
2. **A read-only ntopng user** for this app: in ntopng, Settings > Users > add a user with the
   role "Non Privileged User". Its name and password go into the Kubernetes Secret (below).
3. **Remote logging** (Status > System Logs > Settings): tick *Enable Remote Logging*, set a remote
   log server to `<this app's address>:5514`, and tick *Firewall Events*, *DHCP Events* and *VPN Events*.
4. **pfBlockerNG** (optional): put its DNS-block address in `NETGALAXY_SINKHOLE_IPS` and the rule id
   of its IP block rule (the number after `id:` in `pfctl -sr | grep pfB_`) in
   `NETGALAXY_BLOCKLIST_TRACKERS`, so known-bad hits are told apart from ordinary noise.

## Deploy to Kubernetes

```bash
tools/deploy-k3s.sh network        # from the repository root
```

For a k3s cluster without a registry: the tool builds the image for amd64, ships it to the node,
creates the namespace `network-galaxy` on first use, writes the module's Secrets from the
cluster's private secrets file (see [Secrets](../../docs/deploying.md#secrets); nothing secret is passed
to the tool), and applies your overlay. The overlay and the cluster it goes to are kept outside
the repository; see [docs/deploying.md](../../docs/deploying.md).

The base in `deploy/k8s` is one pod with a small volume, so the device inventory and saved
settings survive restarts. Syslog is received on UDP 5514: expose that port to the router as
well as the UI.

## The site file

```json
{
  "forwards": [{"name": "Game server", "port": "27015", "proto": "udp", "target": "192.168.1.20", "targetPort": "27015"}],
  "devices":  [{"ip": "192.168.1.20", "name": "game-server", "type": "server"},
               {"mac": "AA:BB:CC:00:11:22", "name": "Kitchen display", "type": "media"}],
  "hosts":    [{"id": "esxi", "name": "ESXi host", "ouis": ["00:0C:29"], "ips": ["192.168.1.5"]}]
}
```

- `forwards` mirrors the router's NAT port forwards (and sites published through a reverse proxy).
  Keep it in step with the router by hand: the app cannot read the router's configuration.
- `devices` names a device by MAC (preferred, it survives address changes) or IP. Types: `server`,
  `vm`, `nas`, `computer`, `laptop`, `phone`, `tablet`, `tv`, `media`, `console`, `iot`, `camera`,
  `printer`, `network`, `wifi`.
- `hosts` says which machines run VMs; a device whose MAC starts with one of the `ouis` is drawn on that host.

## Configuration

Every setting is an environment variable. Most can also be changed from the suite's Settings
page, which needs `NETGALAXY_SETTINGS_TOKEN` to hold the same token the suite shell has. What is
saved there is kept in the data folder (`settings.json`, readable only by the app), wins over
the environment, and takes effect when the app restarts itself, a few seconds after saving. The
port forwards, device names and hosts of [the site file](#the-site-file) can be pasted into
Settings as JSON instead of being kept in a file.

Set where the app is deployed only: the syslog port, the site file path, the data folder, the
settings token.

| Variable | Default | Meaning |
|---|---|---|
| `NETGALAXY_MODE` | `live` | `live`, or `sample` for the built-in sample network |
| `NETGALAXY_NETWORK_NAME` | `Home network` | Name shown in the UI |
| `NETGALAXY_NTOPNG_URL` / `_USER` / `_PASSWORD` | | ntopng address and read-only login |
| `NETGALAXY_NTOPNG_IFID` | `0` | ntopng interface id (the LAN interface) |
| `NETGALAXY_NTOPNG_VERIFY_TLS` | `false` | The pfSense package serves a self-signed certificate |
| `NETGALAXY_REFRESH_SECONDS` | `30` | How often ntopng is read |
| `NETGALAXY_FLOW_LIMIT` | `600` | Busiest flows read per refresh (listing flows is slow on small routers) |
| `NETGALAXY_SYSLOG_PORT` | `5514` | UDP port for the router's syslog; `0` turns the receiver off |
| `NETGALAXY_SYSLOG_ALLOW` | router IP | Senders whose syslog is accepted |
| `NETGALAXY_LAN_CIDRS` | private ranges | What counts as "your network" |
| `NETGALAXY_ROUTER_IP` / `_NAME` | | The router's LAN address and display name |
| `NETGALAXY_WAN_INTERFACES` | all | Router interfaces that face the internet (e.g. `pppoe0`) |
| `NETGALAXY_SINKHOLE_IPS` | | Where DNS blocking sends blocked names |
| `NETGALAXY_BLOCKLIST_TRACKERS` | | Firewall rule ids that mean "known-bad address" |
| `NETGALAXY_OFFLINE_HOURS` | `24` | How long a device that left stays on the map, dimmed |
| `NETGALAXY_EXTERNAL_LIMIT` | `70` | Internet services drawn one by one; the rest are folded into one node |
| `NETGALAXY_CONFIG_FILE` | | Path of the site file |
| `NETGALAXY_DATA_DIR` | | Where the device inventory and saved settings are kept; empty = memory only |
| `NETGALAXY_SETTINGS_TOKEN` | | Shared with the suite shell, which presents it to read and change settings. Empty: settings come from the environment only |
| `NETGALAXY_SITE` | | The site file's content as JSON, for when it is not kept in a file (this is what Settings saves) |
| `NETGALAXY_VPN_CIDRS` | | Tunnel networks handed to VPN clients (e.g. `10.8.0.0/24`): drawn as VPN sessions |
| `NETGALAXY_UNIFI_URL` / `_USER` / `_PASSWORD` | | UniFi controller address (e.g. `https://192.168.1.5:8443`) and a View Only login; empty = no Wi-Fi data |
| `NETGALAXY_UNIFI_SITE` | `default` | The controller's site id |
| `NETGALAXY_UNIFI_SECONDS` | `30` | How often the controller is read |
| `NETGALAXY_PING` | `true` | Measure latency and loss with pings |
| `NETGALAXY_PING_FAST_SECONDS` / `_SLOW_SECONDS` | `5` / `30` | Ping interval for the shared path, access points and watched devices / for other Wi-Fi devices |
| `NETGALAXY_PING_INTERNET` | `1.1.1.1,8.8.8.8` | Public addresses that stand for "the internet" (it is as good as the best of them) |
| `NETGALAXY_ISP_GATEWAY` | | The first hop beyond the router; empty = not measured |
| `NETGALAXY_DNS_PROBE_NAME` | `example.com` | Name looked up through the router to time DNS; empty = off |
| `NETGALAXY_ADMIN_PASSWORD` | | Password for blocking; empty = watch-only |
| `NETGALAXY_BLOCKLIST_TOKEN` | | Token the router presents to fetch the block list; empty = list not served |
| `NETGALAXY_BLOCKLIST_SENDERS` | router IP | Addresses allowed to fetch the block list |
| `NETGALAXY_BLOCK_PROTECT` | | Extra addresses or ranges that can never be blocked (gateway, DNS servers) |

## Limits

- **Encrypted traffic:** it sees who a device talks to and how much, never the content.
- **Flows are sampled by size:** only the busiest flows are read each refresh, so a device's list of
  destinations is its heaviest ones, not all of them. Upload and download rates per device are exact.
- **Presence:** a device is "online" while ntopng has seen it in the last 15 minutes. A sleeping
  phone drops off and comes back; servers named in the site file are checked directly instead.
- **Private Wi-Fi addresses:** phones that rotate their MAC address appear as a new device each time.
- **History:** firewall events are a rolling hour in memory; baselines are a slow average per
  device, not a time series. For long-term graphs use ntopng itself.
- **Blocked lookups** are counted from connections to the block page, not read from pfBlockerNG's
  own log, so the names are not shown (pfBlockerNG > Reports has them).

## Layout

```
collector/netgalaxy/   ntopng.py (client), syslog.py (receiver + parsers), devices.py (inventory),
                       blocks.py (block list), auth.py (action password),
                       probes.py (reachability), graph.py (builder), findings.py (checks),
                       pinger.py (latency and loss), unifi.py (controller client), wifi.py (where a connection breaks),
                       state.py (refresh loop), main.py (API), sample.py (sample network),
                       scale.py + graphops.py (shared with the Kubernetes module),
                       plugins/ (optional add-ons: adblock.py, worldmap.py)
web/                   the front end (Three.js, no build step); js/plugins/ holds each plugin's page,
                       data/ the outline of the world the world map draws
deploy/k8s (the kustomize base), deploy/router (pfSense sync script)
tests/
```
