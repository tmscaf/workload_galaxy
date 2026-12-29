# Contributing

Thanks for looking. This page says how to run things, what a change needs before it is merged,
and the terms a contribution comes in under. Everyone taking part is expected to follow the
[Code of Conduct](CODE_OF_CONDUCT.md).

## Run it

Every part runs on made-up data with nothing to connect to; the [README](README.md#try-it)
links to the commands for each. You need Python 3.12 or newer, and Docker only for the demo
commands that use it and for building images.

Each part keeps its own virtual environment and its own tests:

| Part | Tests |
|---|---|
| Shared core | `python -m pytest -q core/py/tests` |
| Kubernetes module | `python -m pytest -q modules/kubernetes/tests` |
| Network module | `python -m pytest -q modules/network/tests` |
| ESXi module | `python -m pytest -q modules/esxi/tests` |
| Database module | `python -m pytest -q modules/database/tests` |
| Suite bar and Settings | `python -m pytest -q shell/tests` |

Install a part's `requirements.txt` plus `pytest` and `httpx` first. The same six suites run on
every push and pull request.

## Where things go

- **Something every module needs** belongs in [`core/py/galaxy_core`](core). Settings, the graph
  format, the tables and the settings API live there.
- **Something about one kind of system** belongs in that module: where its data comes from
  (`collector/`), how it is drawn (`web/`), how it is deployed (`deploy/`).
- **A plugin** is an optional add-on to one module: it lives in that module's `collector/<package>/plugins`
  (and `web/js/plugins/<id>.js` if it has a page), is added by name to the module's plugin list, and is
  off until someone turns it on. [`galaxy_core/plugins.py`](core/py/galaxy_core/plugins.py) says what one
  provides. Plugins are part of this repository and reviewed with it; a module does not load code from
  anywhere else. One that fetches data made by others (a block list, say) fetches it at run time and
  never bundles it.
- **A new module** starts as a copy of the shape of [`modules/esxi`](modules/esxi), the first one
  built on the core. Open a "new module" issue first so the map and the checks can be talked
  through before code is written.

## What a change needs

- **Tests** for what it changes, in that part's `tests/`. The sample and demo data are the
  fixtures: a new check should have something in the sample that triggers it.
- **Read-only by default.** A module watches; it does not change what it watches. Anything that
  does (the Network module's block list is the one example) is opt-in, behind a password, and
  designed so the watched system pulls the change and can refuse it.
- **Plain words on the page.** A finding says what was seen, why it matters and what to do, for
  someone who does not know the product's internals. Include the evidence it rests on.
- **No real environments in the repository.** Addresses, host names, account names, captured
  logs and screenshots come from the sample or demo data, or from documentation ranges
  (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`, `example.net`).
- **No secrets, ever.** Not in code, tests, manifests or commit messages. See
  [Secrets](docs/deploying.md#secrets).
- **The licence header on new source files.** Every source file starts with the same two lines,
  in that language's comment style: `Copyright (C) 2026 Troy Scafuro` and
  `SPDX-License-Identifier: AGPL-3.0-only`. Copy them from the file next to yours.
- **The changelog and version** of the part you changed (`CHANGELOG.md`, `VERSION`), when
  behaviour changes.

## Licence of contributions

Workload Galaxy is licensed under the [GNU Affero General Public License v3.0](LICENSE).

Contributions come in under the [Contributor Licence Agreement](CLA.md). Its main points:

1. the contribution is your own work, or you have the right to submit it;
2. you keep your copyright in it;
3. you license it to the project under AGPL-3.0, and you also give the project's owner the
   right to license it under other terms, including commercial ones.

The third point is what lets the project be offered under a commercial licence to people who
cannot use AGPL software, which is how its development is meant to be paid for. If you are not
comfortable with it, open an issue describing the change instead and it can be written
independently.

You sign once, on your first pull request: a check asks you to post a one-line comment, and
records your GitHub user name and the date. A pull request is merged only after everyone who
wrote it has signed.

## Security problems

Please do not open a public issue. See [SECURITY.md](SECURITY.md).
