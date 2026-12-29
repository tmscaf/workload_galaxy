# Changelog

The suite as a whole. Each part keeps its own, with the detail:
[Kubernetes](modules/kubernetes/CHANGELOG.md) · [Network](modules/network/CHANGELOG.md) ·
[ESXi](modules/esxi/CHANGELOG.md) · [Database](modules/database/CHANGELOG.md).

## Unreleased

- [Database Galaxy 0.4.0](modules/database/README.md) previews three simulated game
  databases and a separate 100-table sample in five views, with replay, lock tracing and table troubleshooting. Suite bar 0.4.1 recognizes the new module.

## 0.2.0

Kubernetes module 0.12.0, Network module 0.6.0, ESXi module 0.3.0, suite bar 0.4.0.

- **A world map for the Network module.** A second plugin places the network's traffic on a map
  of the world: what the firewall turned away, port forwards, where devices are talking to, and
  the VPN. Addresses are looked up in a database kept by the module, fetched monthly; none is
  sent anywhere. The shared core gained the lookup (`galaxy_core.geo`). See the
  [Network module's README](modules/network/README.md#world-map).
- **Blocking a whole country**, from the world map. The router pulls the country's address
  ranges like any other block, and its sync script has a switch to refuse them. The script on
  the router has to be updated for this. See
  [Blocking a whole country](modules/network/README.md#blocking-a-whole-country).
- **Defences on the Network map.** DNS blocking, the firewall and your block list are drawn as
  points, on a plane of their own in Strata, with a dashed line for whatever was stopped at each.
  See the [Network module's README](modules/network/README.md#defences-on-the-map).
- **Graphics cards in the ESXi module.** A card a VM holds is drawn beside the host, and an
  optional plugin, the module's first, reads how busy it is from inside the VM, along with the
  models an Ollama server there has loaded. See the
  [ESXi module's README](modules/esxi/README.md#graphics-cards).
- **Full screen for the whole suite.** A button in the bar fills the screen with the bar and the
  module and hides the browser's own bars. Where the browser has no full screen for a page (an
  iPhone, some browsers on an iPad), the suite can be added to the Home Screen and opens from
  there as an app of its own, with no browser bars: the page now carries a web app manifest and
  icons. See the [shell's README](shell/README.md#on-a-phone-or-tablet).
- **Full screen on phones** for the world map. A module can ask the suite bar for the whole
  window (a `fill` message from its frame), and the bar steps aside until the module is done.
- **The documentation is split up.** The suite's README is now a short front page with each
  module's screenshots; each module's README opens with its own tour, a demo command and a list
  of contents. How the parts fit together and the roadmap moved to
  [docs/architecture.md](docs/architecture.md) and [docs/roadmap.md](docs/roadmap.md), and
  secrets to [docs/deploying.md](docs/deploying.md#secrets). The Network and ESXi modules gained
  a Docker command for their sample data.
- **Plugins.** A module can carry optional add-ons, each with its own switch and settings in
  Settings. The shared core has the frame; the Network module has the first one, an **ad
  blocker** that publishes one list of ad and tracker names for the router's DNS blocking to
  pull. See the [Network module's README](modules/network/README.md#plugins).
- **Modules can be turned on and off from Settings.** Each module has a switch. A module that is
  off leaves the drop-down and is no longer checked; it stays in Settings, where it can be set
  up and turned back on. `GALAXY_MODULES_OFF` sets which modules start off.
- The suite bar's Kubernetes base now includes a small volume, where those choices are kept.
- **A link back to the project.** The logo and name in the suite bar, and in each module's own
  top bar, open the project's page on GitHub, where the source and the licence are. The container
  images carry the same address and the licence as labels.

## 0.1.0

The first release of Workload Galaxy as a suite: Kubernetes module 0.12.0, Network module 0.3.0,
ESXi module 0.2.0, suite bar 0.2.1.

- **Three modules in one repository**, each its own service: Kubernetes and OpenShift, a home or
  small-office network behind a pfSense router, and a VMware ESXi host.
- **One bar for all of them.** The suite bar lists the modules in a drop-down with how many
  things need attention in each, and shows the one you pick underneath.
- **Settings.** Every module can be told what to read from one page behind one sign-in: forms
  are drawn from the settings each module declares, values can be tested before they are saved,
  and passwords are never shown back.
- **A shared core** for settings, the graph format, the tables and the API. The ESXi module is
  built on it; the Kubernetes and Network modules use it for their settings.
- **Secrets in one private file on the cluster**, turned into Kubernetes Secrets by
  `tools/cluster-secrets.sh`, so none are passed on a command line or kept in the repository.
- **Automated tests** for all five parts on every push.
- **Licensed under AGPL-3.0.**
