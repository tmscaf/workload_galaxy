# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

import re
import time

from fastapi.testclient import TestClient
import pytest

from dbgalaxy.main import DatabaseState, build_graph, create_app


@pytest.fixture
def client(monkeypatch):
    # Exercise HTTP scoping and counts at the reproducible peak of the auction.
    monkeypatch.setattr(DatabaseState, "build", lambda self: (build_graph(18), None))
    with TestClient(create_app()) as api:
        for _ in range(100):
            if api.get("/readyz").is_success:
                break
            time.sleep(.01)
        assert api.get("/readyz").is_success
        yield api


def test_schema_links_and_indexes():
    graph = build_graph(1)
    tables = {n["id"]: n["table"] for n in graph["nodes"] if n["kind"] == "workload"}
    assert len(tables) == 18
    assert {e["type"] for e in graph["edges"]} == {"observed", "inferred", "foreign"}
    for e in graph["edges"]:
        source, target = tables[e["source"]], tables[e["target"]]
        assert e["column"] in source["columns"]
        assert target["indexes"][0] == "id"
        if e["type"] == "foreign":
            assert e["column"] in [key.split(",")[0] for key in source["indexes"]]
    for table in tables.values():
        for key in table["indexes"]:
            assert set(key.split(", ")) <= set(table["columns"])


def test_activity_rolls_forward_without_rewriting_history():
    a, b = build_graph(101), build_graph(102)
    for old, new in zip(a["nodes"][1:], b["nodes"][1:]):
        stats = new["table"]
        assert old["table"]["history"][1:] == stats["history"][:-1]
        assert len(stats["history"]) == 60
        assert stats["history"][-1] == [stats["reads"], stats["writes"]]


def test_shell_and_embedded_ui(client):
    assert client.get("/api/v1/module").json()["id"] == "database"
    meta = client.get("/api/v1/meta").json()
    assert meta["mode"] == "sample" and meta["cluster"]["name"] == "mysql-01"
    html = client.get("/?embed=1").text
    for path in re.findall(r'(?:src|href)="(v/[^"]+)"', html):
        assert client.get("/" + path).is_success
    assert f'v/{meta["assetBuild"]}/js/main.js' in html
    triage = client.get("/api/v1/triage?severity=critical").json()
    assert triage["summary"]["problems"] == 6
    assert triage["summary"]["problemsCritical"] == 3
    assert {f["category"] for f in triage["findings"]} == {"queries", "locks"}


def test_map_assets_available_offline(client):
    build = client.get("/api/v1/meta").json()["assetBuild"]
    for path in ("vendor/three.module.min.js", "vendor/addons/controls/OrbitControls.js",
                 f"v/{build}/js/scene.js", f"v/{build}/js/schema.js", f"v/{build}/js/guide.js", f"v/{build}/js/textures.js"):
        response = client.get("/" + path)
        assert response.is_success and "javascript" in response.headers["content-type"]


def test_drilldown_and_scope(client):
    topo = client.get("/api/v1/topology?ns=Telemetry").json()
    tables = [n for n in topo["nodes"] if "table" in n]
    assert len(tables) == 6 and all(n["namespace"] == "Telemetry" for n in tables)
    assert {f["subjectName"] for f in topo["findings"]} == {"events", "latency"}
    assert client.get("/api/v1/workloads?sort=mb").json()["rows"][0]["name"] == "events"
    hit = client.get("/api/v1/search?q=inventory").json()["hits"][0]
    detail = client.get("/api/v1/node", params={"id": hit["id"]}).json()
    assert detail["at"] == "Aetherfall.inventory"
    assert detail["findings"][0]["severity"] == "critical"
    assert detail["findings"][0]["fix"]
    assert len(detail["edges"]) == 3
    assert client.get("/api/v1/node?id=absent").status_code == 404


def test_replay_reconstructs_metrics_and_locks_without_changing_live_graph(client):
    timeline = client.get("/api/v1/demo/timeline?minutes=5").json()
    assert len(timeline["points"]) == 61
    points = {tick: (ops, waits) for tick, ops, waits in timeline["points"]}
    assert [j["key"] for j in timeline["jumps"]] == ["login", "auction", "inventory", "save", "normal"]
    for jump in timeline["jumps"]:
        tick = jump["tick"]
        frame = client.get("/api/v1/demo/frame", params={"tick": tick}).json()
        assert frame["sample"]["event"] == jump["key"]
        tables = {n["name"]: n["table"] for n in frame["nodes"] if "table" in n}
        assert points[tick] == (sum(t["reads"] + t["writes"] for t in tables.values()),
                               sum(t["waiting"] for t in tables.values()))
        if jump["key"] == "login":
            assert tables["accounts"]["reads"] > 6000 and points[tick][1] == 0
        if jump["key"] == "save":
            assert tables["events"]["p95"] > 500 and points[tick][1] == 0
            assert any(f["category"] == "latency" for f in frame["findings"])
        if jump["key"] == "normal":
            assert not frame["sample"]["transactions"]
    assert client.get("/api/v1/topology").json()["sample"]["tick"] == 18


@pytest.mark.parametrize("tick,total,root", [(18, 14, "Realm.auctions"), (30, 22, "Aetherfall.inventory")])
def test_blocker_chain_is_explicit_and_consistent(tick, total, root):
    graph = build_graph(tick)
    tx = {t["id"]: t for t in graph["sample"]["transactions"]}
    assert len(tx) == total + 1
    assert len({t["waitsFor"] for t in tx.values() if t["waitsFor"]}) == 2
    depths = []
    for t in tx.values():
        depth = 0
        while t["waitsFor"]:
            t = tx[t["waitsFor"]]
            depth += 1
            assert depth <= 2
        depths.append(depth)
        assert t["table"] == root
    assert max(depths) == 2
    for n in graph["nodes"]:
        if "table" not in n:
            continue
        waits = [t for t in tx.values() if t["table"] == n["id"] and t["waitsFor"]]
        assert n["table"]["waiting"] == len(waits)
        assert n["table"]["oldestMs"] == max((t["waitMs"] for t in waits), default=0)
    assert all("flow" not in e for e in graph["edges"] if e["type"] == "inferred")


def test_timeline_bounds(client):
    for minutes in [5, 15, 60, 360, 1440]:
        points = client.get(f"/api/v1/demo/timeline?minutes={minutes}").json()["points"]
        assert len(points) <= 241 and points[-1][0] - points[0][0] == minutes * 12
    assert client.get("/api/v1/demo/timeline?minutes=7").status_code == 422
    assert client.get("/api/v1/demo/frame?tick=-1").status_code == 422
    assert client.get("/api/v1/demo/frame?tick=99999999999").status_code == 422


@pytest.mark.parametrize("tick,source,queued,tx_id,owner", [
    (18, "Realm.auctions", "Realm.bids", 4820, "Auction settlement"),
    (30, "Aetherfall.inventory", "Aetherfall.characters", 7310, "Inventory transfer"),
])
def test_lock_guides_follow_owners_and_measure_recovery(tick, source, queued, tx_id, owner):
    frame = build_graph(tick)
    locks = {f["subject"]: f for f in frame["findings"] if f["category"] == "locks"}
    transactions = {t["id"]: t for t in frame["sample"]["transactions"]}
    tables = {n["name"]: n["table"] for n in frame["nodes"] if "table" in n}
    assert "Root blocker" in locks[source]["headline"]
    assert "downstream" in locks[queued]["headline"]
    for nid in (source, queued):
        guide = locks[nid]
        assert guide["rootTable"] == source and guide["rootTx"] == tx_id
        assert owner in guide["fix"]
        assert transactions[guide["waiter"]]["table"] == nid
        assert "sys.innodb_lock_waits" in guide["check"]["sql"]
        assert len(guide["targets"]) == 3
        for metric in guide["targets"][:-1]:
            table = tables[metric["label"].split()[0]]
            assert metric["current"] == table["waiting"] and metric["usual"] == 0
    assert not any(f["category"] == "locks" for f in build_graph(54)["findings"])


def test_guidance_distinguishes_coexisting_problems_and_load():
    for tick, nid, expected in [
        (30, "Aetherfall.inventory", {"locks", "queries"}),
        (42, "Telemetry.events", {"latency", "storage"}),
    ]:
        findings = [f for f in build_graph(tick)["findings"] if f["subject"] == nid]
        assert {f["category"] for f in findings} == expected
        assert len({f["check"]["sql"] for f in findings}) == 2
    login = build_graph(6)
    accounts = next(n for n in login["nodes"] if n["name"] == "accounts")
    assert "Traffic surge" in accounts["table"]["surge"]["headline"]
    assert not any(f["subject"] == accounts["id"] for f in login["findings"])
    quiet = build_graph(54)
    assert all("surge" not in node.get("table", {}) for node in quiet["nodes"])


def test_diagnostic_examples_are_read_only_and_available_in_api(client):
    finding = client.get("/api/v1/node?id=Realm.bids").json()["findings"][0]
    assert finding["rootTable"] == "Realm.auctions"
    for tick in (6, 18, 30, 42, 54):
        frame = build_graph(tick)
        guides = frame["findings"] + [n["table"]["surge"] for n in frame["nodes"] if "surge" in n.get("table", {})]
        for guide in guides:
            sql = guide["check"]["sql"]
            assert sql.startswith(("SELECT ", "EXPLAIN SELECT ")) and sql.count(";") == 1
            assert not re.search(r"\b(UPDATE|DELETE|INSERT|ALTER|DROP|KILL|CALL|INTO)\b", sql, re.I)
            assert guide["check"]["read"] and guide["options"] and guide["verify"]


def test_titan_has_ten_groups_of_ten_linked_tables(client):
    graph = client.get("/api/v1/demo/frame?titan=1").json()
    tables = {n["id"]: n["table"] for n in graph["nodes"] if "table" in n}
    assert len(tables) == 100 and all(key.startswith("Titan.") for key in tables)
    groups = {t["area"] for t in tables.values()}
    assert len(groups) == 10
    assert all(sum(t["area"] == area for t in tables.values()) == 10 for area in groups)
    assert {t["position"] for t in tables.values()} == set(range(100))
    assert len(graph["edges"]) == 98
    for edge in graph["edges"]:
        assert edge["target"] in tables
        source = tables[edge["source"]]
        assert edge["column"] in source["columns"]
        if edge["type"] == "foreign":
            assert edge["column"] in [key.split(",")[0] for key in source["indexes"]]
    assert len([n for n in client.get("/api/v1/topology").json()["nodes"] if "table" in n]) == 18


def test_titan_scenario_replay_and_troubleshooting(client):
    history = client.get("/api/v1/demo/timeline?titan=1").json()
    samples = {tick: (ops, waits) for tick, ops, waits in history["points"]}
    for jump in history["jumps"]:
        tick = jump["tick"]
        graph = client.get(f"/api/v1/demo/frame?titan=1&tick={tick}").json()
        assert jump["db"] == graph["sample"]["db"] == "Titan"
        stats = [n["table"] for n in graph["nodes"] if "table" in n]
        assert samples[tick] == (sum(t["reads"] + t["writes"] for t in stats), sum(t["waiting"] for t in stats))
        if jump["key"] in ("inventory", "auction"):
            assert all(tx["table"].startswith("Titan.") for tx in graph["sample"]["transactions"])
            guides = [f for f in graph["findings"] if f["category"] == "locks"]
            assert len(guides) == 2
            assert all(f["rootTable"].startswith("Titan.") and "'Titan'" in f["check"]["sql"] for f in guides)
