# How it fits together

Workload Galaxy is a set of modules, one per kind of system, and a small shell that puts them
behind one address. Each module is a separate service with its own image, version and
deployment. This page says what they share. Back to the [suite README](../README.md).

Every module has the same three parts:

| Part | What it is |
|---|---|
| `collector/` | A Python (FastAPI) service that reads its data source, builds a graph of nodes and calls, scores risk, and serves the API and the UI from one container |
| `web/` | The UI uses vendored Three.js. No build step or CDN is required |
| `deploy/` | Kustomize manifests; the collector runs as a non-root container |

They also share an API shape under `/api/v1/` (`meta`, `topology`, `node`, `workloads`,
`calls`, `search`, `hotspots`, `triage`) and an embedding contract: any module's UI runs
in an iframe with `?embed=1` and exchanges selection and view changes over `postMessage`.

The shared part lives in `core/py/galaxy_core`: declaring a module's settings once, building
nodes, edges and findings in the graph format, the refresh loop, and the API above. The ESXi
and Database modules use it. The Kubernetes and Network modules came first: they use the core for
their settings, and still carry their own copies of the rest.

A module can also carry **plugins**: optional add-ons inside it, each off until it is turned on
in Settings. A plugin declares its settings and may add findings, a page of its own and API
routes under `/api/v1/plugins/<id>`. Plugins ship in this repository with the module they
belong to and are listed by name in its code; a module never loads code from anywhere else. The
Network module has two: an ad blocker and a world map.

Every module serves a manifest at `/api/v1/module` (what it is, what it
needs, and the settings it takes). Modules with live collectors also serve a settings API
the suite's Settings page reads and writes. The Database preview runs only on sample data.
A module accepts changes only from a caller that presents the settings token it shares with the
shell.

## What is where

```
core/
  py/galaxy_core/   settings, plugins, graph builders, scoping, tables, refresh loop, shared API; tests
modules/
  kubernetes/   collector, node agent, web UI, deploy (k8s base, openshift overlay), tests
  network/      collector (with its plugins), web UI, deploy (k8s base, router sync script), tests
  esxi/         collector, web UI, deploy (k8s base), tests
  database/     simulated MySQL collector, web UI, deploy (k8s base), tests
shell/            the suite bar and module selector: app, web UI, deploy (k8s base), tests
tools/            deploy-k3s.sh (build, ship and apply one part) and cluster-secrets.sh (one private
                  secrets file on the cluster -> Kubernetes Secrets)
docs/             this page, deploying.md, roadmap.md, and the screenshots
```

## Tests

Tests run per module, from a virtual environment in the module directory:

```bash
cd modules/kubernetes        # or modules/network, modules/esxi, modules/database
python3 -m venv .venv && .venv/bin/pip install -r collector/requirements.txt pytest httpx
.venv/bin/python -m pytest -q tests
```

The shared core and the suite bar have tests of their own; [CONTRIBUTING.md](../CONTRIBUTING.md)
lists all six suites.
