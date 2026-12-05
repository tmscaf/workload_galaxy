# ESXi Galaxy

A live map of a VMware ESXi host: every virtual machine, the networks and datastores it hangs
off, how full the host is, and what needs attention, with sized ways to fix it.

![The Galaxy view of an ESXi host](../../docs/screenshots/esxi-galaxy.png)

It is the ESXi module of the [Workload Galaxy](../../README.md) suite, and it runs on its own:
one container, on a machine of yours.

- **Read-only.** It reads the host through the vSphere API with a read-only account. It changes
  nothing on the host and installs nothing on it.
- **The free ESXi licence is enough,** and no vCenter is needed.
- **Tested against one host:** a standalone ESXi 7.0 U3. See [Limits](#limits).

Every screenshot here is the built-in sample host, which you can
[run without a host](#run-it-without-a-host).

## Contents

- [A look around](#a-look-around) · [Run it without a host](#run-it-without-a-host)
- [What it reports](#what-it-reports) · [Where the data comes from](#where-the-data-comes-from)
- [Set up the account](#set-up-the-account) · [Give it a host](#give-it-a-host) · [Run it against a host](#run-it-against-a-host)
- [Deploy to Kubernetes](#deploy-to-kubernetes) · [The site file](#the-site-file)
- [Graphics cards](#graphics-cards)
- [Configuration](#configuration) · [Limits](#limits) · [Layout](#layout)

## A look around

| On the map | Means |
|---|---|
| The box at the centre | The ESXi host |
| A star | A virtual machine, grouped into arms, sized by the memory it has been given |
| A dimmed star | A VM that is powered off (it still holds disk space) |
| An orange point on the rim | A datastore; lines to it carry each VM's disk reads and writes |
| A green point on the rim | A port group (a virtual network); lines to it carry each VM's network traffic |
| A gold point beyond the rim | A physical network card carrying a virtual switch out of the host |
| A lime chip beside the host | A graphics card a VM holds; the ring around it fills with how busy the card is, when that is being read (see [Graphics cards](#graphics-cards)) |
| A dashed line | Attached but not live: a powered-off VM's disks, an unplugged adapter |

**Triage** is the page to start on: how full the host is, what is busiest, and every finding with
why it matters and what to do. Several come with sized options: which VMs could give memory back
and how much that frees, which snapshots and powered-off VMs hold the most space on a full
datastore.

![ESXi triage: capacity, groups and findings](../../docs/screenshots/esxi-triage.png)

Click a VM for what it is using now, the busiest it has been, its disks, adapters and snapshots.

![A VM selected, with its snapshot finding and usage](../../docs/screenshots/esxi-galaxy-detail.png)

**Strata** shows the same thing as stacked planes: networks, virtual machines, what each VM uses
(its running slot on the host, each of its disks, and a graphics card if it holds one), and the
host with its graphics cards and datastores underneath.

![Strata view of an ESXi host](../../docs/screenshots/esxi-strata.png)

## Run it without a host

In Docker, from a clone of the repository:

```bash
docker build -f modules/esxi/Dockerfile -t esxi-galaxy .
docker run --rm -p 8097:8080 --read-only --tmpfs /tmp -e ESXIGALAXY_MODE=sample esxi-galaxy
# open http://127.0.0.1:8097/
```

Or from a Python virtual environment:

```bash
cd modules/esxi
python3 -m venv .venv && .venv/bin/pip install -r collector/requirements.txt
cd collector
PYTHONPATH=../../../core/py ESXIGALAXY_MODE=sample ../.venv/bin/uvicorn esxigalaxy.main:app --port 8097
# open http://127.0.0.1:8097/
```

`sample` mode serves a made-up host (16 VMs, two datastores, two virtual switches) with one of
each kind of finding.

## What it reports

| Category | Examples |
|---|---|
| Capacity | Host memory nearly full; more memory promised to VMs than the host has; many vCPUs per core; a VM having memory ballooned or swapped by the host; a graphics card's video memory nearly full ¹ |
| Performance | A VM waiting for a physical core (CPU ready time); disk latency; the host's CPU nearly full; a graphics card running hot ¹; a model running partly on the CPU because it did not fit on the card ¹ |
| Storage & snapshots | A datastore filling up or inaccessible; thin disks promising more than the datastore holds; old or large snapshots; disks needing consolidation; a nearly full filesystem inside a guest; powered-off VMs holding space |
| VM setup | VMware Tools missing, stopped or out of date; a network adapter not connected; an ISO left attached; a VM stopped waiting for an answer; a graphics card held by a powered-off VM, or set aside for passthrough with no VM using it |
| Networking | A virtual switch with a single uplink; an uplink with no link, or linked below 1 Gbps or at half duplex; a port group in promiscuous mode, accepting forged transmits or MAC changes, or trunking every VLAN |
| Host security | SSH or the ESXi Shell running; management services open to any address in the host's firewall |
| Right-sizing | VMs given far more memory or vCPUs than they have used, with a suggested size (information only) |
| Platform | The host's clock out of step and NTP off; a release past its end of general support; hardware sensors reporting trouble; maintenance mode; the host not answering |

¹ With the [Graphics card readings](#plugin-graphics-card-readings) plugin on.

Several findings come with **Ways to fix it**: concrete options with numbers, such as which VMs
could give memory back and how much that frees, or which snapshots and powered-off VMs hold the
most space on a full datastore.

### How sizing advice is worked out

The module remembers the busiest each VM has been, per day, for 14 days. A memory suggestion is
four times the most memory the VM has had in active use, never under 2 GB, and is only made when
it at least halves the allocation. A vCPU suggestion keeps the busiest moment under about 60%.
Nothing is suggested until a VM has been watched for an hour.

"Active" memory is the host's own estimate, made by sampling which pages a guest touched
recently. It leaves out file cache and reads low for anything that sits on a large cache (a
database, a JVM), so treat a suggestion as a prompt to check inside the guest, not as a number
to apply.

## Where the data comes from

One HTTPS connection to the host's vSphere API (port 443), kept open and reused. Each refresh
(every 30 seconds by default) reads:

- the host: hardware, usage, virtual switches, port groups, physical cards, firewall rule sets,
  services, time settings, hardware sensors, graphics cards
- every VM: configuration, power state, guest details from VMware Tools, disks, adapters,
  snapshots, storage used, host devices passed through to it
- every datastore: capacity, free space, what has been promised
- 20-second performance counters for the host and each running VM, averaged over three minutes

The account needs the built-in **Read-only** role and nothing else. The free ESXi licence is
enough: it limits changes through the API, and this module makes none.

## Set up the account

In the ESXi Host Client:

1. **Manage > Security & users > Users > Add user.** Pick a name and a password.
2. Right-click **Host** in the navigator, **Permissions > Manage permissions > Add user**. Choose
   the user, the role **Read-only**, and leave **Propagate to all children** ticked.

Creating the user is not enough on its own: without step 2 the host accepts the password and
then refuses every read.

## Give it a host

Two ways, and they mix:

- **From the suite's Settings page.** Deploy the module with nothing but a settings token, open
  Settings in the suite bar, pick ESXi, fill in the host, user and password, press **Test
  connection**, then **Save and apply**. The module keeps what was saved in its data folder and
  starts reading at once.
- **Where it is deployed.** Set `ESXIGALAXY_HOST`, `ESXIGALAXY_USER` and `ESXIGALAXY_PASSWORD`
  in its environment (a ConfigMap and a Secret on Kubernetes).

Anything saved from the page wins over the environment. The password is never shown again
once entered, and it is forgotten if the host, user or port is changed without entering it
again, so it cannot be sent to a different host by accident.

## Run it against a host

Same as above, with the host in place of the sample:

```bash
PYTHONPATH=../../../core/py ESXIGALAXY_HOST=192.168.1.10 ESXIGALAXY_USER=galaxy ESXIGALAXY_PASSWORD='...' \
  ../.venv/bin/uvicorn esxigalaxy.main:app --port 8097
```

Or as a container. The image is built from the repository root, because it includes the shared
core package:

```bash
docker build -f modules/esxi/Dockerfile -t esxi-galaxy .
docker run --rm -p 8097:8080 --read-only --tmpfs /tmp \
  -e ESXIGALAXY_HOST=192.168.1.10 -e ESXIGALAXY_USER=galaxy -e ESXIGALAXY_PASSWORD='...' esxi-galaxy
```

## Deploy to Kubernetes

`deploy/k8s` is the base: one Deployment, a Service and a small volume for the history. It runs
as non-root with a read-only root filesystem, no capabilities and no access to the Kubernetes
API. Nothing else is required. Optional, in the same namespace:

- Secret `esxi-galaxy-settings` with key `token`: the settings token shared with the suite
  shell, which turns on configuring the module from the Settings page
- ConfigMap `esxi-galaxy-config` with `ESXIGALAXY_*` settings, and Secret `esxi-galaxy-host`
  with keys `user` and `password`, for deployments that set them here instead

The overlay for your cluster lives outside the repository; [docs/deploying.md](../../docs/deploying.md)
shows one and how `tools/deploy-k3s.sh esxi` builds, ships and applies it. The account and the
settings token come from the cluster's private secrets file (see
[Secrets](../../docs/deploying.md#secrets)); nothing secret is passed to the tool.

## The site file

By default VMs are grouped by guest OS (Linux, Windows, BSD & Unix, Other). The **VM groups**
setting sorts them into groups of your own, one per line:

```
Web servers: web-*, proxy-*
Databases: db-*, *-cache
```

A site file says the same thing as JSON, for deployments that keep it in a file:

```json
{
  "groups": [
    {"id": "web", "title": "Web servers", "match": ["web-*", "proxy-*"]},
    {"id": "data", "title": "Databases", "match": ["db-*", "*-cache"]}
  ]
}
```

Patterns are shell-style (`*`, `?`), compared without regard to case; the first group that
matches wins, and a VM that matches none falls back to its guest OS. Templates always get their
own group. Point `ESXIGALAXY_SITE_FILE` at the file. If both are set, the VM groups setting wins.

## Graphics cards

A graphics card in the host is drawn beside it when a VM holds it: handed whole to one VM
(passthrough) or shared between VMs (vGPU). The VM has a line to the card and the card as one
of its parts in Strata. The host's page lists every card, including one that only drives its
own console, which is not drawn.

This much comes from the host and needs no setup. It says which card and which VM, and
nothing about load: a card in passthrough is driven by the guest, so how busy it is, its video
memory and its temperature exist only inside that VM.

### Plugin: Graphics card readings

A plugin is an optional add-on inside the module, with a switch in the suite's Settings page
under a heading of its own; it is off until you turn it on. This one is in
[`collector/esxigalaxy/plugins`](collector/esxigalaxy/plugins), and the module loads no others.

With it on, the module reads two things that may be running inside each VM that holds a card:

```
a metrics exporter, port 9835   how busy the card is, video memory, temperature, power, fan
an Ollama server, port 11434    the models it has loaded, and how much of each is on the card
```

On the map the card's ring becomes a gauge and the line from its VM brightens with its load.
The card's page shows the last ten minutes as a small chart, with the peak and average of the
last five; the VM's page lists the loaded models. A model that did not fit in video memory
runs partly on the CPU, many times slower, and is reported as a finding.

**Turn it on.** Settings > ESXi > *Plugin: Graphics card readings*:

| Setting | Variable | What it does |
|---|---|---|
| Turn on the graphics card readings | `ESXIGALAXY_GPU_ENABLED` | Off by default |
| Exporter port | `ESXIGALAXY_GPU_METRICS_PORT` | `9835` (nvidia_gpu_exporter); `9400` for NVIDIA's DCGM exporter; `0` does not ask |
| Ollama port | `ESXIGALAXY_GPU_OLLAMA_PORT` | `11434`; `0` does not ask |
| VM addresses | `ESXIGALAXY_GPU_ADDRESSES` | Only when a VM reports no address or the wrong one: one `VM name = address` per line |
| Read every (seconds) | `ESXIGALAXY_GPU_POLL_SECONDS` | `10`. A card's load comes in bursts, so it is read more often than the host |
| Video memory warning at (% used) | `ESXIGALAXY_GPU_VRAM_WARN_PCT` | `90` |
| Temperature warning at (°C) | `ESXIGALAXY_GPU_TEMP_WARN` | `85`; ten degrees above it is critical |

**In the VM (once).** Install a metrics exporter next to the card's driver. For an NVIDIA card,
[nvidia_gpu_exporter](https://github.com/utkuozdemir/nvidia_gpu_exporter) wraps `nvidia-smi`
and works with consumer cards; its packages install and start a service:

```bash
# in the VM, with the release you downloaded from the project's releases page
sudo dpkg -i nvidia-gpu-exporter_X.Y.Z_linux_amd64.deb       # or: sudo rpm -i ...
systemctl status nvidia_gpu_exporter
curl -s localhost:9835/metrics | grep nvidia_smi_utilization_gpu_ratio
```

Ollama needs nothing installed, only to listen on an address this module can reach
(`OLLAMA_HOST=0.0.0.0`). Without an exporter the loaded models are still listed; the card's
load is not.

**What it asks, and of whom.** Only VMs that hold a card, at the address VMware Tools reports
(or the one you typed), with a plain HTTP GET to `/metrics`, `/api/ps` and `/api/version`. It
sends nothing, follows no redirect, uses no login and changes nothing in the VM. Both services
answer anyone who can reach their port, so keep those ports on a network you trust.

**Limits.** The metric names of nvidia_gpu_exporter and of NVIDIA's DCGM exporter are read, as
their projects document them; the plugin has been run against neither yet. Other vendors'
exporters are not understood. Several cards in one VM are matched to the exporter's cards in
order. Readings are kept in memory for an hour and start again when the module restarts.
A shared (vGPU) card is drawn, but which share of it each VM uses is not worked out.

## Configuration

Every setting is an environment variable, and most can also be changed from the suite's
Settings page (the last column). The same list, with labels and help text, is served at
`/api/v1/module`.

| Variable | Default | What it is | In Settings |
|---|---|---|---|
| `ESXIGALAXY_MODE` | live | `live` reads a real host; `sample` shows a made-up host with one of each kind of finding | yes |
| `ESXIGALAXY_HOST` | | Name or IP address of the ESXi host (or vCenter) | yes |
| `ESXIGALAXY_USER` | | An account with the built-in Read-only role on the host | yes |
| `ESXIGALAXY_PASSWORD` | | Its password | yes, write-only |
| `ESXIGALAXY_PORT` | 443 | HTTPS port of the vSphere API | yes |
| `ESXIGALAXY_VERIFY_TLS` | off | Check the host's certificate. Off by default because hosts ship a self-signed one | yes |
| `ESXIGALAXY_NAME` | | Display name in the top bar. Empty uses the host's own name | yes |
| `ESXIGALAXY_REFRESH_SECONDS` | 30 | How often to read the host. Its counters are 20-second samples, so under 20 gains nothing | yes |
| `ESXIGALAXY_GROUPS` | | VM groups, one `Title: pattern, pattern` per line | yes |
| `ESXIGALAXY_DATASTORE_WARN_PCT` | 80 | Datastore warning at this percentage used | yes |
| `ESXIGALAXY_DATASTORE_CRIT_PCT` | 90 | Datastore critical at this percentage used | yes |
| `ESXIGALAXY_MEMORY_WARN_PCT` | 90 | Host memory warning at this percentage used | yes |
| `ESXIGALAXY_SNAPSHOT_DAYS` | 7 | A snapshot counts as old after this many days | yes |
| `ESXIGALAXY_READY_WARN_PCT` | 5 | Report a VM when its vCPUs wait this long for a physical core (percent per vCPU) | yes |
| `ESXIGALAXY_GPU_*` | | The [Graphics card readings](#plugin-graphics-card-readings) plugin's switch and settings | yes |
| `ESXIGALAXY_SETTINGS_TOKEN` | | Shared with the suite shell, which presents it to read and change settings. Empty: settings come from the environment only | no |
| `ESXIGALAXY_SITE_FILE` | | JSON file that sorts VMs into named groups | no |
| `ESXIGALAXY_DATA_DIR` | | Where saved settings, usage peaks and the change list are kept between restarts. Empty keeps them in memory | no |
| `ESXIGALAXY_WEB_ROOT` | | Folder the UI is served from (set by the image) | no |
| `ESXIGALAXY_LOG_LEVEL` | INFO | Log level | no |

## Limits

- **Tested against one host:** a standalone ESXi 7.0 U3 on the free licence. A vCenter answers
  the same API calls, but that path has not been run, and clusters, vMotion and DRS are not
  drawn.
- **Distributed switches are not drawn.** An adapter on a distributed port group is listed on
  its VM but has no line on the map.
- **No view of who talks to whom.** The host knows how much each VM sends and receives, not
  with whom. Lines to port groups show volume only.
- **Changes are noticed, not read from the host.** The list starts when the module does (plus
  snapshots and boots the host itself dates), and anything that happens while it is down is
  seen only as a difference afterwards.
- **Snapshot sizes are estimates**, added up from the snapshot files' names.
- **Guest details need VMware Tools:** address, host name and filesystem usage are missing for
  a VM without it.
- **The clock check compares the host with the machine this module runs on.** If that machine's
  clock is wrong, the finding is too.
- **Hardware health needs the host to expose sensors.** Many self-built machines expose none.
- **A graphics card's load is not something the host knows.** It is read from inside the VM by a
  plugin, and only where an exporter runs there (see [Graphics cards](#graphics-cards)).
- **Viewing has no sign-in.** Anyone who can reach the page can read it. Keep it on a trusted
  network or behind a proxy that authenticates. Changing settings does need the suite's admin
  sign-in and the settings token.
- **Saved settings are kept as a plain file** in the data folder, readable only by the module's
  own user. That includes the host password; protect the volume accordingly.

## Layout

```
collector/esxigalaxy/   vsphere.py (the reader), sample.py (sample host), graph.py (builder),
                        findings.py (checks and sizing), history.py (peaks and changes),
                        state.py (refresh loop), config.py (settings and manifest), main.py (API),
                        plugins/gpu.py (graphics card readings from inside a VM)
web/                    the front end (Three.js, no build step)
deploy/k8s                the kustomize base
tests/
```

The API, the refresh loop, the tables and the graph format come from
[`core/py/galaxy_core`](../../core/py/galaxy_core).

Tests: `.venv/bin/pip install pytest httpx` once, then `.venv/bin/python -m pytest -q tests`
from this directory.
