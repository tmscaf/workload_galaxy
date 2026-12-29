# Workload Galaxy

[![Tests](https://github.com/tmscaf/workload_galaxy/actions/workflows/tests.yml/badge.svg)](https://github.com/tmscaf/workload_galaxy/actions/workflows/tests.yml)
[![Licence: AGPL v3](https://img.shields.io/badge/licence-AGPL--3.0-blue.svg)](LICENSE)

Explore Kubernetes, network traffic and ESXi hosts in live 3D maps. The Database preview
lets you investigate a simulated MySQL workload. Each module shows what went wrong,
what to check first and how to tell when the problem has cleared.

![The Galaxy view of a Kubernetes cluster on a bad release day](docs/screenshots/kubernetes-galaxy.png)

| Module | Watches | Version | Start here |
|---|---|---|---|
| [Kubernetes](#kubernetes) | Kubernetes and OpenShift projects: workloads, pods, hosts, who calls whom, and where latency starts | 0.12.0 | [Kubernetes module](modules/kubernetes/README.md) |
| [Network](#network) | A home or small-office network behind a pfSense router: every device, what it talks to, what the firewall turns away, Wi-Fi and VPN | 0.6.0 | [Network module](modules/network/README.md) |
| [ESXi](#esxi) | A VMware ESXi host: virtual machines, the networks and datastores they hang off, capacity and right-sizing | 0.3.0 | [ESXi module](modules/esxi/README.md) |
| [Database](#database) | Simulated MySQL databases, table relationships, query activity and findings | 0.4.0 | [Database module](modules/database/README.md) |

Each module is a separate service: run one on its own, or put several behind
[one bar](#one-bar-for-all-of-them). Everything runs on your own machines. Every screenshot here
comes from the built-in demo data, so you can reproduce all of them on a laptop with no cluster,
router or host ([Try it](#try-it)).

## Kubernetes

For Kubernetes and OpenShift. Start in **Triage** when something is broken: every problem with
its likely cause, the evidence, copy-ready `oc` / `kubectl` commands and sized fixes ("raise the
CPU limit from 500m to 1"), with symptoms folded under the root cause they clear with. Then see
the same cluster as a galaxy, as stacked layers, as a call waterfall or as a city.

![Triage: 13 problems, grouped by project, with ways to fix each](docs/screenshots/kubernetes-triage.png)

<p>
  <a href="docs/screenshots/kubernetes-gibson.png"><img src="docs/screenshots/kubernetes-gibson.png" width="49%" alt="Gibson view: the cluster as a city"></a>
  <a href="docs/screenshots/kubernetes-cascade.png"><img src="docs/screenshots/kubernetes-cascade.png" width="49%" alt="Cascade view: the call graph as a waterfall"></a>
</p>

**[Kubernetes module](modules/kubernetes/README.md)**: more screenshots, what it can diagnose,
the 24 fault scenarios in the demo, and deploying to k3s, Rancher or OpenShift.

## Network

For a home or small-office network behind a pfSense router. A star is a device, a point beyond
the gateway is an internet service, and a line is traffic. **Triage** reports what looks wrong
in plain words, and **Strata** stacks the network in planes with its defences in between: DNS
blocking, the firewall and your own block list, each with a line for whatever it stopped.
**Wi-Fi** shows where a connection breaks, and an optional **World map** shows where on Earth
your traffic comes from and goes to. Addresses, and whole countries, can be blocked from the
page behind a separate password.

![The Galaxy view of a home network](docs/screenshots/network-galaxy.png)

<p>
  <a href="docs/screenshots/network-strata.png"><img src="docs/screenshots/network-strata.png" width="49%" alt="Strata: the network in planes, with its defences between the internet and the devices"></a>
  <a href="docs/screenshots/network-worldmap.png"><img src="docs/screenshots/network-worldmap.png" width="49%" alt="World map: where traffic comes from and goes to"></a>
</p>

**[Network module](modules/network/README.md)**: more screenshots, what it reports, router
setup, the ad blocker and world map plugins, and what blocking has been tested on.

## ESXi

For a VMware ESXi host; the free licence is enough. The host sits at the centre, its VMs orbit
it sized by the memory they have been given, and datastores, port groups and network cards sit
on the rim. **Triage** shows how full the host is and every finding with sized ways to fix it:
which VMs could give memory back, which snapshots hold the most space.

![The Galaxy view of an ESXi host](docs/screenshots/esxi-galaxy.png)

<p>
  <a href="docs/screenshots/esxi-triage.png"><img src="docs/screenshots/esxi-triage.png" width="49%" alt="ESXi triage: capacity, groups and findings"></a>
  <a href="docs/screenshots/esxi-strata.png"><img src="docs/screenshots/esxi-strata.png" width="49%" alt="Strata view of an ESXi host"></a>
</p>

**[ESXi module](modules/esxi/README.md)**: more screenshots, what it checks, the read-only
account it needs, graphics cards, and its limits.

## Database

Why are players waiting to cancel bids? In **Schema**, follow a blocked bid to the
auction settlement transaction holding the lock. Open the table to see the first
check to run, a read-only MySQL example and the queue and latency targets for recovery.

Database Galaxy uses simulated MySQL 8 data. Explore 18 tables across three game
databases, or switch to **Titan** to see 100 tables and 98 relationships in one schema.
You can replay five scenarios without a database server or credentials.

![Database Galaxy tracing a blocked bid to the auction settlement worker](docs/screenshots/database-troubleshooting.png)

<p>
  <a href="docs/screenshots/database-strata.png"><img src="docs/screenshots/database-strata.png" width="49%" alt="Strata connects query patterns, databases, tables, indexes and the MySQL server"></a>
  <a href="docs/screenshots/database-titan.png"><img src="docs/screenshots/database-titan.png" width="49%" alt="Titan highlights two tables with lock waits among 100 tables"></a>
</p>

**[Database module](modules/database/README.md)** · [Run the sample](modules/database/README.md#run-the-sample) · [Trace a lock](modules/database/README.md#troubleshooting-a-table) · [Explore Titan](modules/database/README.md#titan)

## One bar for all of them

The [shell](shell/README.md) puts the modules behind one address. Its drop-down switches module
and shows how many things need attention in each, so trouble in one is visible while you are
looking at another. **Settings** configures the live collectors behind one admin sign-in.
The Database preview starts with its own sample data.

![The suite bar with the module selector open](docs/screenshots/suite-bar.png)

## Try it

Every module runs on made-up data with nothing to connect to. The quickest is the Kubernetes
demo, which needs only Docker:

```bash
git clone https://github.com/tmscaf/workload_galaxy.git && cd workload_galaxy
modules/kubernetes/scripts/demo-local.sh        # opens http://127.0.0.1:8099/?view=triage
modules/kubernetes/scripts/demo-local.sh stop
```

Each part has its own sample data, and the commands to run it in Docker or from a Python
virtual environment:

| To try | Sample data | Commands |
|---|---|---|
| Kubernetes | A simulated OpenShift cluster with six deployments failing six ways, and 24 single fault scenarios | [Showcase on your machine](modules/kubernetes/README.md#showcase-on-your-machine-docker-no-cluster) |
| Network | A network of 16 devices with one of each kind of finding | [Run it without a router](modules/network/README.md#run-it-without-a-router) |
| ESXi | A host with 16 VMs and one of each kind of finding | [Run it without a host](modules/esxi/README.md#run-it-without-a-host) |
| Database | Three game databases plus an optional 100-table sample | [Run the sample](modules/database/README.md#run-the-sample) |
| The suite bar | Whichever of the modules above you have running | [Run it](shell/README.md#run-it) |

## Documentation

| Page | What is in it |
|---|---|
| [Kubernetes module](modules/kubernetes/README.md) · [Network module](modules/network/README.md) · [ESXi module](modules/esxi/README.md) · [Database module](modules/database/README.md) | What each module shows and checks, where its data comes from, setup, configuration and limits |
| [The shell](shell/README.md) | The suite bar, Settings, full screen, and use on a phone or tablet |
| [Deploying](docs/deploying.md) | Running the suite on a cluster: overlays, secrets, and k3s without a registry |
| [How it fits together](docs/architecture.md) | What the modules share, plugins, and what is where in the repository |
| [Roadmap](docs/roadmap.md) | What is planned and not yet built |
| [Changelog](CHANGELOG.md) | What changed in the suite; each module keeps its own beside its README |

## Contributing and security

[CONTRIBUTING.md](CONTRIBUTING.md) says how to run each part and what a change needs.
Contributions come in under a [Contributor Licence Agreement](CLA.md), signed once on your first
pull request, and everyone taking part is expected to follow the
[Code of Conduct](CODE_OF_CONDUCT.md). Security problems are reported privately: see
[SECURITY.md](SECURITY.md), which also sets out what the suite does and does not protect.

## Licence

Copyright (C) 2026 Troy Scafuro.

Workload Galaxy is free software: you can redistribute it and modify it under the terms of the
[GNU Affero General Public License, version 3](LICENSE) (`AGPL-3.0-only`; each source file says
so in its first lines). It comes with no warranty. If you run a
modified version as a service for others, the licence asks you to offer them its source.

Three.js, which the modules' front ends include, is under the MIT licence
(`web/vendor/THREE-LICENSE` in each module).

### Commercial licence

If the AGPL's terms do not fit how you want to use Workload Galaxy (for example, building it
into a product or a hosted service without publishing your changes), it can be licensed to you
under separate commercial terms. To ask, open an issue titled "Commercial licence" saying only
how to reach you, and you will be contacted.

### Name

"Workload Galaxy" and its logo are trademarks of Troy Scafuro. The licence covers the code, not
the name: a modified version you distribute or host needs a name of its own that cannot be
mistaken for this project.
