# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""The world map plugin: what goes on each layer, where home is, and what it says when it cannot place anything."""
import importlib
from types import SimpleNamespace

from conftest import settle
from netgalaxy import syslog
from netgalaxy.plugins.worldmap import MAX_POINTS, WorldMap, parse_home
from netgalaxy.syslog import EventStore

T0 = 1_800_000_000          # the start of a five-minute step


def _line(src, port, action="block", tracker="5", dst="192.0.2.1"):
    return f"<134>filterlog[1]: 5,,,{tracker},wan0,match,{action},in,4,0x0,,244,1,0,none,6,tcp,44,{src},{dst},40000,{port},0,S"


# ---------------------------------------------------------------------------------------------- the day of history
def test_blocked_traffic_is_remembered_for_a_day_in_five_minute_steps():
    ev = EventStore()
    for _ in range(3):
        ev.ingest(_line("203.0.113.5", 22), ts=T0 + 10)
    ev.ingest(_line("203.0.113.5", 23), ts=T0 + 20)
    ev.ingest(_line("203.0.113.6", 22), ts=T0 - 7200)
    ev.ingest(_line("203.0.113.7", 22, action="pass"), ts=T0 + 5)             # let through: not part of the history
    recent = ev.blocked(900, now=T0 + 30)
    assert [(r["src"], r["count"], r["ports"], r["last"]) for r in recent] == [("203.0.113.5", 4, {"22/tcp": 3, "23/tcp": 1}, T0 + 20)]
    assert sorted(r["src"] for r in ev.blocked(86400, now=T0 + 30)) == ["203.0.113.5", "203.0.113.6"]
    # A day later the old steps are gone, and stop taking room.
    ev.ingest(_line("203.0.113.8", 22), ts=T0 + 90000)
    assert [r["src"] for r in ev.blocked(86400 * 7, now=T0 + 90010)] == ["203.0.113.8"] and ev.history_size == 1


def test_the_history_has_a_ceiling(monkeypatch):
    monkeypatch.setattr(syslog, "HISTORY_MAX", 2)
    ev = EventStore()
    for i, src in enumerate(["203.0.113.1", "203.0.113.2", "203.0.113.3", "203.0.113.1"]):
        ev.ingest(_line(src, 1000 + i), ts=T0 + i)
    rows = {r["src"]: r["count"] for r in ev.blocked(900, now=T0 + 10)}
    assert rows == {"203.0.113.1": 2, "203.0.113.2": 1} and ev.history_missed == 1     # a flood cannot grow it without end
    for port in range(40):
        ev.ingest(_line("203.0.113.1", port + 1), ts=T0 + 5)
    assert len(next(r for r in ev.blocked(900, now=T0 + 10) if r["src"] == "203.0.113.1")["ports"]) == syslog.PORTS_KEPT


def test_home_is_a_latitude_and_a_longitude():
    assert parse_home("51.5, -0.12") == ((51.5, -0.12), "") and parse_home("51.5 -0.12")[0] == (51.5, -0.12)
    assert parse_home("") == (None, "")
    assert parse_home("London")[0] is None and "latitude" in parse_home("London")[1]
    assert parse_home("151.5, 0")[0] is None and parse_home("1, 2, 3")[0] is None


# ---------------------------------------------------------------------------------------------- the plugin on the sample network
def _ctx(settings, state, mode="sample", **net):
    return SimpleNamespace(
        mode=mode, data_dir="", graph=state.current, events=lambda: state.events,
        flows=lambda: (state.snapshot() or {}).get("flows", []), vpn=lambda: state.vpn.snapshot(),
        net=SimpleNamespace(**{"is_lan": settings.is_lan, "is_vpn": settings.is_vpn, "wan_interfaces": settings.wan_interfaces,
                               "blocklist_trackers": settings.blocklist_trackers, "sinkhole_ips": settings.sinkhole_ips,
                               "public_address": settings.site.get("publicAddress", ""), **net}))


def _plugin(ctx, geo=None, **own):
    return WorldMap(SimpleNamespace(**{"home": "", "detail": "city", "database": "", **own}), ctx, geo=geo)


class FakeGeo:
    def __init__(self, places=None, ready=True, error=None):
        self.places, self.ready, self.error = places or {}, ready, error

    def start(self): ...
    def stop(self): ...

    def lookup(self, ip):
        return self.places.get(ip)

    def status(self, now=None):
        one = {"ready": self.ready, "name": "fake", "fetching": False, "error": self.error, "built": None, "ageS": None, "bytes": 0,
               "fetchedS": 7200 if self.ready else None}
        return {"ready": self.ready, "detail": "city", "places": one, "networks": {**one, "error": None}, "own": False, "kept": True,
                "credit": None}


def _place(city, cc, lat, lon, precise=True):
    return {"cc": cc, "country": {"GB": "United Kingdom", "NL": "Netherlands"}.get(cc, cc), "region": "", "city": city, "lat": lat,
            "lon": lon, "precise": precise, "asn": 64500, "org": "Example Hosting"}


def test_each_kind_of_traffic_is_a_layer(settings, state):
    settle(state)
    m = _plugin(_ctx(settings, state)).map("1h")
    by = {l["id"]: l for l in m["layers"]}
    assert list(by) == ["blockedIn", "inbound", "outbound", "blockedOut", "vpn"] and m["ready"] and m["window"] == "1h"

    fw = by["blockedIn"]                                         # the sample firewall log: 23 sources on a threat list, one scanner
    assert (fw["total"], fw["addresses"], fw["knownBad"], fw["unplaced"], fw["way"], fw["history"]) == (164, 24, 23, 0, "in", True)
    assert sum(c["count"] for c in fw["countries"]) == 164 and sum(p["addresses"] for p in fw["points"]) == 24
    scanner = next(a for p in fw["points"] for a in p["top"] if a["ip"] == "203.0.113.200")
    assert scanner["count"] == 24 and not scanner["knownBad"] and len(scanner["ports"]) == 6 and scanner["blockable"] and scanner["org"]

    inb = by["inbound"]["points"][0]["top"][0]                   # someone on the internet using the game server's port forward
    assert (inb["ip"], inb["ports"], inb["devices"]) == ("192.0.2.44", ["27015/udp"], ["game-server"]) and inb["bps"] > 0

    out = {a["ip"]: a for p in by["outbound"]["points"] for a in p["top"]}
    assert by["outbound"]["addresses"] == 15 and by["outbound"]["byRate"] and "10.99.0.1" not in out      # never the DNS block page
    assert out["203.0.113.66"]["knownBad"] and out["203.0.113.66"]["blockable"] and out["203.0.113.66"]["devices"] == ["android-5c1f0e"]
    # A named service shares its addresses with others, so blocking one address of it is not offered.
    assert out["198.51.100.10"]["names"][0] == "Netflix" and not out["198.51.100.10"]["blockable"]

    vpn = {a["ip"]: a for p in by["vpn"]["points"] for a in p["top"]}
    assert vpn["198.51.100.200"]["what"] == "connected" and vpn["198.51.100.200"]["names"] == ["sam · iPhone / iPad"]
    assert vpn["203.0.113.90"]["what"] == "knocked without your VPN key" and vpn["203.0.113.90"]["count"] == 3
    assert by["blockedOut"]["total"] == 0 and m["home"]["from"] == "sample"


def test_a_shorter_look_back_only_changes_the_firewall_layers(settings, state):
    settle(state)
    p = _plugin(_ctx(settings, state))
    import time
    later = time.time() + 2 * 3600                               # the sample's firewall lines are two hours old by then
    hour, day = p.map("1h", now=later), p.map("24h", now=later)
    pick = lambda m, lid: next(l for l in m["layers"] if l["id"] == lid)
    assert pick(hour, "blockedIn")["total"] == 0 and pick(day, "blockedIn")["total"] == 164
    assert pick(hour, "outbound")["addresses"] == pick(day, "outbound")["addresses"] == 15
    assert p.map("a week")["window"] == "1h"                     # an unknown look back is the default one


def test_only_the_busiest_places_are_drawn_and_the_rest_are_counted(settings, state):
    settle(state)
    for i in range(MAX_POINTS + 40):
        state.events.ingest(_line(f"198.18.{i // 250}.{i % 250 + 1}", 22, dst="192.0.2.1"))
    geo = FakeGeo()
    geo.lookup = lambda ip: (_place(f"Town {ip}", "NL", 30 + int(ip.split(".")[3]) / 10, 5.0 + 10 * int(ip.split(".")[2]))
                             if ip.startswith("198.18.") else None)             # every address in a town of its own
    fw = _plugin(_ctx(settings, state, mode="live"), geo=geo).map("1h")["layers"][0]
    assert len(fw["points"]) == MAX_POINTS and fw["more"] > 0 and fw["unplaced"] == 24          # the sample's own sources have no place here
    assert fw["countries"][0]["cc"] == "NL" and fw["countries"][0]["addresses"] == MAX_POINTS + 40


def test_home_comes_from_settings_or_from_your_public_address(settings, state):
    settle(state)
    geo = FakeGeo({"192.0.2.1": _place("Leeds", "GB", 53.8, -1.55)})
    assert _plugin(_ctx(settings, state, mode="live"), geo=geo).map()["home"] == {"lat": 53.8, "lon": -1.55, "from": "address",
                                                                                 "near": "Leeds, United Kingdom", "cc": "GB"}
    # No public address in the site details: it is the address the internet has been knocking on.
    guessed = _plugin(_ctx(settings, state, mode="live", public_address=""), geo=geo).map()
    assert guessed["home"]["near"] == "Leeds, United Kingdom"
    own = _plugin(_ctx(settings, state, mode="live"), geo=geo, home="48.85, 2.35").map()["home"]
    assert (own["lat"], own["lon"], own["from"]) == (48.85, 2.35, "settings")
    lost = _plugin(_ctx(settings, state, mode="live"), geo=FakeGeo()).map()
    assert lost["home"] is None and "not in the places database" in lost["homeWhy"]


class _Collect:
    def __init__(self):
        self.found = {}

    def add(self, category, key, title, **kw):
        self.found[key] = {"category": category, "title": title, **kw}


def test_without_a_database_nothing_is_placed_and_a_finding_says_why(settings, state):
    settle(state)
    p = _plugin(_ctx(settings, state, mode="live"), geo=FakeGeo(ready=False, error="could not be fetched (ConnectTimeout)"), home="north")
    m = p.map()
    fw = m["layers"][0]
    assert not m["ready"] and fw["total"] == 164 and fw["unplaced"] == 24 and fw["points"] == [] and m["home"] is None
    d = _Collect()
    p.diagnose(d)
    assert d.found["worldmap-database:places"]["severity"] == "warning" and "could not be fetched" in d.found["worldmap-database:places"]["title"]
    assert "north" in d.found["worldmap-home"]["detail"]
    assert p.source() == {"enabled": True, "ready": False, "detail": "city", "database": "fake", "error": "could not be fetched (ConnectTimeout)"}
    quiet = _Collect()
    _plugin(_ctx(settings, state)).diagnose(quiet)               # the sample network: nothing to report
    assert quiet.found == {}


# ---------------------------------------------------------------------------------------------- over HTTP
def _client(monkeypatch, **env):
    from fastapi.testclient import TestClient
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import netgalaxy.main as main
    importlib.reload(main)
    return main, TestClient(main.app)


def test_the_map_is_served_once_the_plugin_is_on(settings, monkeypatch):
    monkeypatch.delenv("NETGALAXY_WORLDMAP_ENABLED", raising=False)
    main, client = _client(monkeypatch)
    with client:
        assert client.get("/api/v1/plugins/worldmap").status_code == 404
        mine = [f for f in client.get("/api/v1/module").json()["settings"] if f["group"] == "Plugin: World map"]
        assert [f["name"] for f in mine] == ["worldmap_enabled", "worldmap_home", "worldmap_detail", "worldmap_database"]
        assert mine[0]["default"] is False and mine[2]["choices"] == ["city", "country"]
    main, client = _client(monkeypatch, NETGALAXY_WORLDMAP_ENABLED="true", NETGALAXY_WORLDMAP_HOME="51.5, -0.12")
    with client:
        main.state.refresh_once()
        page = client.get("/api/v1/plugins/worldmap").json()
        assert page["title"] == "World map" and page["window"] == "1h" and page["home"]["from"] == "settings"
        assert [l["id"] for l in page["layers"]][0] == "blockedIn" and page["layers"][0]["total"] == 164
        day = client.get("/api/v1/plugins/worldmap/map?window=24h")
        assert day.status_code == 200 and day.json()["window"] == "24h"
        assert client.get("/api/v1/plugins/worldmap/map?window=1y").status_code == 400
        tab = next(p for p in client.get("/api/v1/meta").json()["plugins"] if p["id"] == "worldmap")
        assert tab["enabled"] and tab["tab"]["title"] == "World map"
        assert client.get("/data/world-110m.json").json()["countries"][0]["rings"]
