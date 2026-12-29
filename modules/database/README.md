# Database Galaxy

Follow a slow query or a blocked transaction from the first warning to a recovery
check. Database Galaxy simulates MySQL 8 using a five-minute workload that updates
every five seconds. It runs locally without database credentials and never executes SQL.

The default sample covers **18 tables and 40 indexes** across Aetherfall, Realm and
Telemetry. [Titan](#titan) is a separate 100-table sample for exploring a larger schema.

[Run the sample](#run-the-sample) · [Explore the views](#explore) · [Trace a lock](#troubleshooting-a-table) · [Replay a scenario](#schema-and-replay)

![Galaxy showing tables in Aetherfall, Realm and Telemetry during the auction surge](../../docs/screenshots/database-galaxy.png)

## Run the sample

From the repository root with Docker running, build and start the module.

```bash
docker build -f modules/database/Dockerfile -t database-galaxy:demo .
docker run -d --rm --name database-galaxy-demo --read-only -p 127.0.0.1:8096:8080 database-galaxy:demo
```

Open [Database Galaxy](http://127.0.0.1:8096/) or jump to the
[auction incident](http://127.0.0.1:8096/?view=schema&incident=auction&id=Realm.bids).
The localhost links on this page work while the sample is running.
Stop the container with `docker stop database-galaxy-demo`.

To run from source with Python 3.12 or newer, use a virtual environment.

```bash
cd modules/database
python3 -m venv .venv
.venv/bin/python -m pip install -r collector/requirements.txt pytest httpx
.venv/bin/python -m pytest -q tests
PYTHONPATH=../../core/py:collector .venv/bin/python -m uvicorn dbgalaxy.main:app --port 8096
```

To add the local preview to a [suite shell](../../shell/README.md) on the same machine, include
`database=http://127.0.0.1:8096` in `GALAXY_MODULES`. For a cluster, the Kustomize base is in
`deploy/k8s`. This version has no live collector, connection settings or credentials.

## Explore

| View | When to use it | What to try |
|---|---|---|
| [Galaxy](http://127.0.0.1:8096/?view=galaxy) | Find a hot table across databases | Switch **Color by** between Health and Activity. Larger dots use more storage. In Health, amber signals a warning and red a critical finding. |
| [Strata](http://127.0.0.1:8096/?view=strata) | Connect a query to its table and indexes | Select a gold query hexagon or a violet index to open table details. Select a pink database diamond to isolate its tables. |
| [Activity](http://127.0.0.1:8096/?view=activity) | Compare load and latency | Sort by p95 to find slow lookups, then compare reads and writes over the last five minutes. The p95 value is the time within which 95% of executions finish. |
| [Triage](http://127.0.0.1:8096/?view=triage) | Decide which problem to investigate | Filter by severity. Select a finding to open its troubleshooting guide, even when the table has several issues. |
| [Schema](http://127.0.0.1:8096/?view=schema) | Trace a queue or inspect a relationship | Switch between Structure, Activity, Contention and Latency. Use the timeline to inspect a spike. |

In Galaxy and Strata, drag to rotate and scroll to zoom. **Pause** stops the animation
while counters keep refreshing. Press `/` to search for a table and Escape to close its details.

<p>
  <a href="../../docs/screenshots/database-strata.png"><img src="../../docs/screenshots/database-strata.png" width="49%" alt="Strata shows the path from query patterns to the server"></a>
  <a href="../../docs/screenshots/database-activity.png"><img src="../../docs/screenshots/database-activity.png" width="49%" alt="Realm tables sorted by p95 latency in Activity"></a>
</p>

<p>
  <a href="../../docs/screenshots/database-triage.png"><img src="../../docs/screenshots/database-triage.png" width="49%" alt="Triage lists lock waits and growth warnings for Realm"></a>
  <a href="../../docs/screenshots/database-schema.png"><img src="../../docs/screenshots/database-schema.png" width="49%" alt="Schema shows the auction and bid queues in Contention mode"></a>
</p>

## Titan

Open [Titan at the auction peak](http://127.0.0.1:8096/?view=schema&titan=1&incident=auction)
or select **Titan · 100 tables** in Schema. Titan has **204 indexes and 98 relationships**.
Each row in **Overview** groups ten tables by game system. Look for `auctions` and
`bids` in the Market row. Select **Full cards** for column names, key markers and
activity trends. Scroll in either direction or press `/` to find a table.

![Titan showing 100 tables and auction lock waits](../../docs/screenshots/database-titan.png)

The same five scenarios run against this separate simulated database. Choose
**Live** to watch the simulation, or **Small samples** to return to the original
three databases. Titan uses generated metrics and relationships for visual testing.
It does not measure the performance of a real MySQL server.

## Troubleshooting a table

In the **Auction surge** scenario, players are waiting to cancel bids. Both `bids`
and `auctions` have seven waiting transactions. Follow the wait chain to find the
worker to investigate first.

1. [Open bids at the auction peak](http://127.0.0.1:8096/?view=schema&incident=auction&id=Realm.bids).
   The **Blocked downstream** message explains that Place bid holds a lock on
   `bids` while waiting on `auctions`.
2. Choose **Follow blocker**. Read the trace from left to right. Cancel bid
   (TX 4822) waits on Place bid (TX 4821), which waits on Auction settlement
   (TX 4820). The sample stays paused while you inspect the chain.

<p>
  <a href="../../docs/screenshots/database-downstream.png"><img src="../../docs/screenshots/database-downstream.png" width="49%" alt="The bids drawer identifies Place bid as a downstream blocker"></a>
  <a href="../../docs/screenshots/database-lock-trace.png"><img src="../../docs/screenshots/database-lock-trace.png" width="49%" alt="The three transactions leading to Auction settlement and the SQL it ran"></a>
</p>

3. Select **Troubleshoot auctions**. The settlement worker has held the lock for
   31 seconds. **Start here** suggests checking the worker logs for a slow call
   or a missing commit after the update.
4. Expand **Check in MySQL 8** to see a [read-only query and how to interpret it](../../docs/screenshots/database-mysql-check.png).
   **Copy SQL** puts the example on your clipboard. Adapt the schema name and filter
   values in your own client. The transaction IDs and worker names here are simulated.
5. Open **What to do next** for separate guidance on a progressing or stalled worker.
   Under **Verify recovery**, check that both queues stay empty and the p95 for
   `auctions` returns near its usual 18 ms over several samples.

![The root blocker, first check and recovery targets for auctions](../../docs/screenshots/database-troubleshooting.png)

When multiple findings affect one table, switch issues in the drawer.
[Try inventory](http://127.0.0.1:8096/?view=schema&incident=inventory&id=Aetherfall.inventory)
to compare a temporary queue with an ongoing slow lookup. Triage opens the issue
you chose. A traffic spike alone can show guidance without raising a new alert.

## Schema and replay

[Open the inventory incident](http://127.0.0.1:8096/?view=schema&incident=inventory)
and select **Follow blocker**. The snapshot stays paused while you choose a waiting
transaction. The arrows in the trace run from the waiter to the transaction holding
the requested lock. The last step shows the root blocker and its example SQL.

| Overlay | What to look for |
|---|---|
| Structure | Solid lines show foreign keys, dashed lines show observed joins and dotted lines indicate possible relationships. |
| Activity | Each table shows current reads and writes per second, and its own five-minute activity trend. Amber starts at twice the table's configured baseline and red at five times. |
| Contention | Amber indicates one or more waiting transactions and red indicates at least five. Red arrows show waits across tables. A transaction can hold a lock and wait for another at the same time. |
| Latency | The p95 time for each query pattern turns amber at 100 ms and red at 300 ms. |

The Scenario list jumps to the latest peak of each phase. Try **Mass login** for heavy
reads, **Auction surge** and **Inventory lock** for queues, **World save** for slow
writes without lock waits, and **Normal traffic** for the baseline. Select a table for
its query pattern and indexes. Animated links represent modeled join activity.
The simulator defines lock dependencies separately.

The timeline shows server operations per second. Red bars mark samples with lock
waits anywhere on the server. Drag the playhead to inspect a sample, or select
**Replay** to advance through the window. Wider windows display a subset of samples.
The history is reconstructed from the repeating simulation, even before the service
started. **Live** resumes the current simulation. Replay is local to the Schema view.

## How it works

`collector/dbgalaxy/sample.py` defines the default schemas and Titan, and generates the workload.
`findings.py` defines checks and troubleshooting guidance.
`main.py` builds the shared graph and serves the suite API through
`galaxy_core`. The maps use the same vendored Three.js, OrbitControls and procedural marker
textures as Network Galaxy. The schema and charts use SVG. All assets ship in the image.
