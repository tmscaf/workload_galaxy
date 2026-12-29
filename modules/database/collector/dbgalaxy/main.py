# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Build the suite graph from a sample. Tables are workloads, indexes their children."""
import os
from pathlib import Path
import time
from datetime import datetime, timezone
from typing import Literal

from fastapi import HTTPException

from galaxy_core import nodes, read_version
from galaxy_core.graphops import summarize
from galaxy_core.state import State
from galaxy_core.webapp import Galaxy

from .findings import diagnose
from .sample import (DATABASES, JOIN_SHARE, LINKS, SECONDS, TITAN_AREAS, TITAN_LINKS, TITAN_TABLES,
                     lock_snapshot, metrics, phase, series, timeline)

HOST = "host:mysql-01"
MANIFEST = {"id": "database", "title": "Database Galaxy",
            "summary": "Explore a simulated MySQL server, its tables and query activity.",
            "settings": []}


def build_graph(tick: int, titan: bool = False) -> dict:
    event, label, database = phase(tick)
    databases = {"Titan": TITAN_TABLES} if titan else DATABASES
    relationships = {"Titan": TITAN_LINKS} if titan else LINKS
    if titan:
        database = "Titan"
    locks = lock_snapshot(tick, titan)
    server = nodes.host(HOST, "mysql-01", "MySQL", pinned=True)
    objects = {HOST: server}
    edges = {}
    findings = nodes.Findings(objects, edges)
    for db, tables in databases.items():
        for pos, table in enumerate(tables):
            nid = f"{db}.{table.name}"
            indexes = ["id", *table.indexes]
            history = series(table, tick)
            reads, writes, p95 = metrics(table, tick)
            waiting = [tx for tx in locks if tx["table"] == nid and tx["waitsFor"]]
            stats = dict(mb=table.mb, rows=table.rows, p95=p95, indexes=indexes,
                         baseline=table.reads + table.writes, waiting=len(waiting),
                         blockers=len({tx["waitsFor"] for tx in waiting}),
                         oldestMs=max((tx["waitMs"] for tx in waiting), default=0),
                         columns=["id", *table.fields.split()], query=table.query, history=history,
                         reads=reads, writes=writes, position=pos)
            if titan:
                stats["area"] = TITAN_AREAS[table.name]
            objects[nid] = nodes.workload(nid, table.name, db, "Table", table=stats,
                                         pods=[nodes.pod(key, HOST) for key in indexes])
            diagnose(findings, nid, table, stats, event, locks)
        for source, target, kind in relationships[db]:
            name, column = source.split(".")
            edge = nodes.edge(f"{db}.{name}", f"{db}.{target}", kind, observed=kind == "observed",
                              column=column, details=[f"{source} → {target}.id"])
            if source in JOIN_SHARE:
                stats = objects[edge["source"]]["table"]
                edge["flow"] = {op: round(stats[op] * JOIN_SHARE[source]) for op in ("reads", "writes")}
            edges[edge["id"]] = edge

    nodes.score(objects.values())
    items = findings.sorted()
    all_nodes, links = list(objects.values()), list(edges.values())
    graph = dict(generatedAt=datetime.fromtimestamp(tick * SECONDS, timezone.utc).isoformat(),
                 sample=dict(tick=tick, event=event, label=label, db=database, transactions=locks),
                 cluster=dict(name=server["name"], product="MySQL 8.0"),
                 sources=dict(mode="sample"), nodes=all_nodes, edges=links, findings=items,
                 hotspots=nodes.hotspots(objects, links), paths=[], changes=[], cascades=[],
                 namespaces=nodes.group_rows(all_nodes, items, [(db, db) for db in databases]))
    graph.update({k: v for k, v in summarize(items).items() if k != "findings"})
    return graph


class DatabaseState(State):
    refresh_seconds = SECONDS
    index_options = {"workload_cols": lambda n: {k: n["table"][k] for k in ("reads", "writes", "mb", "rows", "p95")}}

    def build(self):
        return build_graph(int(time.time() // self.refresh_seconds)), None


def create_app():
    root = Path(__file__).resolve().parents[2] / "web"
    galaxy = Galaxy(app_id="database-galaxy", title=MANIFEST["title"], manifest=MANIFEST,
                    build=os.getenv("DBGALAXY_BUILD", "local"), version=read_version("DBGALAXY_VERSION", __file__),
                    web_root=os.getenv("DBGALAXY_WEB_ROOT", str(root)), mode="sample", state=DatabaseState())

    def sample_tick(tick):
        now = int(time.time() // SECONDS)
        if tick is None:
            return now
        if tick > now or tick < now - 2 * 86400 // SECONDS:
            raise HTTPException(422, "Choose a sample within the last 48 hours")
        return tick

    @galaxy.app.get("/api/v1/demo/timeline")
    def history(minutes: Literal["5", "15", "60", "360", "1440"] = "5", end: int | None = None,
                titan: bool = False):
        return timeline(sample_tick(end), int(minutes), titan)

    @galaxy.app.get("/api/v1/demo/frame")
    def frame(tick: int | None = None, titan: bool = False):
        return build_graph(sample_tick(tick), titan)

    return galaxy.mount_ui()


app = create_app()
