# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Table findings and diagnostic checks for the simulated MySQL workload."""
from collections import Counter

from galaxy_core import nodes

from .sample import Table


def lock_guide(nid, table, stats, transactions):
    # Each simulated queue has one immediate owner. Walk wait edges, never joins.
    by_id = {tx["id"]: tx for tx in transactions}
    waiter = max((tx for tx in transactions if tx["table"] == nid and tx["waitsFor"]),
                 key=lambda tx: tx["waitMs"])
    owner = by_id[waiter["waitsFor"]]
    root = owner
    while root["waitsFor"]:
        root = by_id[root["waitsFor"]]
    db, source = root["table"].split(".")
    queues = Counter(tx["table"].split(".")[1] for tx in transactions if tx["waitsFor"])
    if root == owner:
        downstream = ", ".join(f"{count} on {name}" for name, count in queues.items() if name != source)
        title = f"Root blocker · TX {root['id']}"
        cause = (f"{root['owner']} has held the lock for {root['heldMs'] / 1000:.1f} s. "
                 + (f"Downstream waits include {downstream}." if downstream else ""))
        fix = (f"Trace TX {root['id']} in the {root['owner']} worker. "
               f"Check for a slow call or missing commit after the update to {source}.")
    else:
        title = f"Blocked downstream · TX {owner['id']}"
        cause = (f"{owner['owner']} holds a lock on {table.name} while waiting for "
                 f"TX {root['id']} on {source}.")
        fix = (f"Inspect {root['owner']} on {source} first. "
               f"Check whether TX {owner['id']} resumes when TX {root['id']} releases its lock.")
    return dict(
        headline=title, waiter=waiter["id"], rootTable=root["table"], rootTx=root["id"],
        detail=f"{stats['waiting']} waiting · {stats['blockers']} blocking · {stats['oldestMs'] / 1000:.1f} s oldest",
        cause=cause, fix=fix,
        check=dict(
            sql=("SELECT w.waiting_trx_id, w.blocking_trx_id,\n"
                 "       w.locked_table_name, w.locked_index,\n"
                 "       w.wait_age_secs, w.blocking_pid,\n"
                 "       t.trx_started, t.trx_rows_modified\n"
                 "FROM sys.innodb_lock_waits AS w\n"
                 "LEFT JOIN information_schema.innodb_trx AS t\n"
                 "  ON t.trx_id = w.blocking_trx_id\n"
                 f"WHERE w.locked_table_schema = '{db}'\n"
                 "ORDER BY w.wait_age_secs DESC;"),
            read=("Follow each blocking_trx_id to its own waiting row. A blocker with no such row may be "
                  "the root. Check other schemas before concluding. Match blocking_pid to the worker connection. "
                  "If no rows appear, sample again during the stall.")),
        options=[
            dict(title="If the worker is progressing",
                 detail="Check the trace and rows modified again in 5 seconds. If work advances, let it finish and watch the queue drain."),
            dict(title="If the worker is stalled",
                 detail=f"Give the {root['owner']} owner the connection ID, start time and locked index. "
                        "Confirm the transaction outcome with them before retrying. Use the service’s rollback procedure if needed."),
            dict(title="If it repeats",
                 detail="Check for network calls inside the transaction. Move nonessential work after commit and acquire shared rows in the same order across workers."),
        ],
        targets=[*[dict(label=f"{name} waits", current=count, usual=0) for name, count in queues.items()],
                 dict(label=f"{table.name} p95", current=f"{stats['p95']:,} ms", usual=f"{table.p95} ms")],
        verify="Check that the queues stay empty and latency settles near its usual level over several samples.")


def load_guide(db, table, stats, event):
    saving = event == "save"
    slow = stats["p95"] >= 100
    rate = (stats["reads"] + stats["writes"]) / stats["baseline"]
    if saving:
        title = "World save · Write burst"
        fix = "Compare the save schedule with disk latency and pending writes. Check whether other tables slow down at the same time."
        options = [
            dict(title="If disk latency rises across tables",
                 detail="Stagger save workers and test smaller batches. Measure total save time so the next save does not overlap."),
            dict(title="If only this table slows down",
                 detail="Trace the slowest save batch. Compare rows per transaction and time spent updating secondary indexes."),
        ]
    elif slow:
        title = "High latency · No local queue"
        fix = "Compare the request trace with inventory lock waits. Check how long the request spends waiting for a connection before this lookup."
        options = [
            dict(title="If the pool is full", detail="Look for connections tied up in the inventory queue. Recheck this lookup once that queue drains."),
            dict(title="If the lookup itself is slow", detail="Compare its query plan and rows examined with a quiet interval."),
        ]
    else:
        title = "Traffic surge · No lock waits"
        fix = "Compare request volume with active players and retries. Check whether p95 settles as traffic falls."
        options = [
            dict(title="If retries dominate", detail="Trace repeated requests from the same session. Check timeout settings and retry backoff."),
            dict(title="If player traffic explains the rise", detail="Watch connection pool usage and p95 during the peak. Extra volume alone does not require a schema change."),
        ]
    return dict(
        headline=title,
        detail=f"{rate:.1f}× usual activity · {stats['writes']:,} writes/s · p95 {stats['p95']:,} ms",
        cause=f"Usual p95 is {table.p95} ms. No row lock waits on {table.name}.", fix=fix, options=options,
        check=dict(
            sql=("SELECT table_name, rows_fetched,\n"
                 "       rows_inserted, rows_updated, rows_deleted,\n"
                 "       io_write_requests, io_write_latency\n"
                 "FROM sys.x$schema_table_statistics\n"
                 f"WHERE table_schema = '{db}'\n"
                 "ORDER BY table_name;"),
            read=("Take two snapshots 5 seconds apart and subtract the first counters from the second. "
                  "Compare row activity across tables. Divide the change in write latency by the change "
                  "in write requests when positive to estimate time per write in picoseconds.")),
        verify=f"Look for p95 near {table.p95} ms again when traffic returns to about {stats['baseline']:,} ops/s. "
               "Compare the next peak at similar load.")


def lookup_guide(db, table):
    inventory = table.name == "inventory"
    columns = "(character_id, storage)" if inventory else "(region, duration)"
    columns_sql = "item_id" if inventory else "AVG(duration)"
    predicate = "character_id = 42 AND storage = 'bag'" if inventory else "region = 'NA'"
    example = f"SELECT {columns_sql}\nFROM `{db}`.`{table.name}`\nWHERE {predicate};"
    return dict(
        headline="Expensive lookup",
        detail=f"The query examines {table.scanned:,} rows to return {table.returned:,}.",
        cause=f"No index starts with the filter column {'character_id' if inventory else 'region'}.",
        fix=f"Compare the current plan with a {columns} index in staging. Use representative values and the same data for both tests.",
        check=dict(sql=f"EXPLAIN {example}",
                   read="Replace the example values with typical inputs. Compare key, type and rows. A NULL key with type ALL suggests a full scan. The row count is an estimate."),
        options=[
            dict(title="If the new plan scans fewer rows",
                 detail="Measure p95 and write throughput under the same load. A second index costs space and adds work to each write."),
            dict(title="If the scan stays large",
                 detail=("Check common character IDs and storage values for skew. Verify the parameter types match the columns."
                         if inventory else "A region can cover many sessions. Test a precomputed regional summary if the report can tolerate a delay.")),
        ],
        verify=f"With lock waits at zero, confirm identical results, fewer than {table.scanned:,} rows examined and lower p95 without slowing writes.")


def growth_guide(db, table):
    return dict(
        headline="Storage growth",
        detail=f"Up {table.growth:,} MB in 24 hours. At this rate the next 30 days add {table.growth * .03:.1f} GB.",
        cause="Growth consumes disk space and can lengthen backups.",
        fix=f"Compare that estimate with free space on the data volume. Take daily snapshots of {table.name} to separate data growth from index growth.",
        check=dict(sql=("SELECT table_rows,\n"
                        "       ROUND(data_length / 1e6) AS data_mb,\n"
                        "       ROUND(index_length / 1e6) AS index_mb\n"
                        "FROM information_schema.tables\n"
                        f"WHERE table_schema = '{db}'\n"
                        f"  AND table_name = '{table.name}';"),
                   read="InnoDB sizes and row counts are estimates. Compare snapshots at the same time each day and check free disk space separately."),
        options=[
            dict(title="If data accounts for most growth",
                 detail=f"Review retention by {'sent_at' if table.name == 'mail' else 'created_at'}. Test archiving a small date range in staging and restore it before changing retention."),
            dict(title="If indexes grow faster",
                 detail="Check recent index changes and overlap. Review query plans and constraint dependencies before considering removal."),
        ],
        verify="Recalculate the 30-day projection from several daily samples. Confirm there is room for projected growth and backups.")


def diagnose(findings: nodes.Findings, nid: str, table: Table, stats: dict, event: str, transactions: list):
    db = nid.split(".")[0]
    p95 = stats["p95"]
    if stats["waiting"]:
        count = stats["waiting"]
        findings.add("locks", nid, f"{count} transaction{'s' if count != 1 else ''} waiting on {table.name}",
                     subject=nid, weight=.91, **lock_guide(nid, table, stats, transactions))
    elif event == "save" and table.p95 < 100 and p95 >= 250:
        findings.add("latency", nid, f"High latency on {table.name}", subject=nid, weight=.48,
                     **load_guide(db, table, stats, event))
    elif stats["reads"] + stats["writes"] >= 2 * stats["baseline"] or (p95 >= 100 > table.p95):
        # Overlay context only. A traffic spike alone does not add a Triage alert.
        stats["surge"] = load_guide(db, table, stats, event)
    if table.scanned / table.returned >= 500:
        findings.add("queries", nid, f"Slow {table.name} lookup", subject=nid, weight=.83 if p95 > 500 else .49,
                     **lookup_guide(db, table))
    if table.growth > 500:
        findings.add("storage", nid, f"{table.name.capitalize()} growing quickly", subject=nid, weight=.38,
                     **growth_guide(db, table))
