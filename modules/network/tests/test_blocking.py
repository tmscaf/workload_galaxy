# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Blocking: what may be blocked, the action login, and the list the router pulls."""
import importlib
import ipaddress
import time

import pytest
from conftest import settle

from netgalaxy import blocks as blocks_mod
from netgalaxy.auth import Auth
from netgalaxy.blocks import BlockError, BlockList, country_code, normalise

PROTECT = ["192.168.1.0/24", "192.168.1.1", "198.51.100.7"]


@pytest.mark.parametrize("target,why", [
    ("192.168.1.20", "protected"), ("10.0.0.5", "private"), ("198.51.100.7", "protected"),
    ("8.8.0.0/16", "too wide"), ("0.0.0.0/0", "too wide"), ("not-an-ip", "not an IP"), ("2001:db8::1", "IPv4"),
    ("203.0.113.9", "private or reserved"),                   # documentation range: never a real target
])
def test_refuses_what_must_never_be_blocked(target, why):
    with pytest.raises(BlockError, match=why):
        normalise(target, protected=PROTECT)


def test_accepts_internet_addresses_and_small_ranges():
    assert normalise(" 45.155.205.233 ", protected=PROTECT) == "45.155.205.233"
    assert normalise("45.155.205.0/24", protected=PROTECT) == "45.155.205.0/24"
    assert normalise("45.155.205.7/24", protected=PROTECT) == "45.155.205.0/24"
    assert normalise("45.155.205.7/32", protected=PROTECT) == "45.155.205.7"


def test_entries_expire_and_persist(tmp_path):
    bl = BlockList(str(tmp_path), PROTECT)
    bl.add("45.155.205.233", reason="scanner", by="admin", expires="1d", now=1000.0)
    bl.add("94.183.174.0/24", reason="threat list", by="admin", expires="never", now=1000.0)
    body, digest = bl.text(now=2000.0)
    assert body == "45.155.205.233\n94.183.174.0/24\n" and len(digest) == 16
    again = BlockList(str(tmp_path), PROTECT)
    assert set(again.entries) == {"45.155.205.233", "94.183.174.0/24"}
    assert again.text(now=1000.0 + 86401)[0] == "94.183.174.0/24\n"           # the 1-day block expired
    assert again.history[-1]["how"] == "expired"


def test_router_reports_what_it_applied(tmp_path):
    bl = BlockList(str(tmp_path), PROTECT)
    bl.add("45.155.205.233", reason="", by="admin", now=1000.0)
    _body, digest = bl.text(now=1001.0)
    bl.router_fetch(have=None, rejected=None, sender="192.168.1.1", now=1002.0)
    assert not bl.snapshot(now=1003.0)["inSync"] and bl.entries["45.155.205.233"]["appliedAt"] is None
    bl.router_fetch(have=digest, rejected=0, sender="192.168.1.1", now=1060.0)
    snap = bl.snapshot(now=1061.0)
    assert snap["inSync"] and snap["entries"][0]["appliedAt"] == 1060.0 and snap["router"]["rejected"] == 0


def test_a_block_shows_as_applied_even_while_more_are_being_added(tmp_path):
    # The router reports the list it loaded a minute ago. Someone adding a block every few seconds never lets that
    # match the list as it is now, and every block used to stay "waiting for the router" until they stopped.
    bl = BlockList(str(tmp_path), PROTECT)
    bl.add("45.155.205.233", reason="", by="admin", now=1000.0)
    _body, first = bl.text(now=1001.0)
    bl.router_fetch(have=None, rejected=None, sender="192.168.1.1", now=1002.0)        # the router takes the list of one
    bl.add("45.155.205.234", reason="", by="admin", now=1030.0)
    bl.router_fetch(have=first, rejected=0, sender="192.168.1.1", now=1062.0)          # ... and reports it, a block later
    assert bl.entries["45.155.205.233"]["appliedAt"] == 1062.0 and bl.entries["45.155.205.234"]["appliedAt"] is None
    assert not bl.snapshot(now=1063.0)["inSync"]                                       # the newest one really is still on its way
    bl.router_fetch(have="0123456789abcdef", rejected=0, sender="192.168.1.1", now=1122.0)   # a list this app never handed out
    assert bl.entries["45.155.205.234"]["appliedAt"] is None
    bl.router_fetch(have=bl.text(now=1180.0)[1], rejected=0, sender="192.168.1.1", now=1182.0)
    assert bl.entries["45.155.205.234"]["appliedAt"] == 1182.0 and bl.snapshot(now=1183.0)["inSync"]


# ---------------------------------------------------------------------------------------------- whole countries
class Ranges:
    """A stand-in for the list of country ranges."""
    edition = "2026-12"
    TABLE = {"CN": ["45.112.0.0/14", "45.116.0.0/22", "8.0.0.0/7"], "RU": ["94.100.176.0/20"], "GB": ["81.2.69.0/24"]}

    def name(self, cc):
        return {"CN": "China", "RU": "Russia", "GB": "United Kingdom"}.get(cc, cc)

    def cidrs(self, cc):
        if cc == "XX":
            raise OSError("the list of country ranges has not been fetched yet")
        return [ipaddress.ip_network(n) for n in self.TABLE.get(cc, [])]


def test_a_country_is_one_entry_and_many_lines_for_a_router_that_takes_them(tmp_path):
    bl = BlockList(str(tmp_path), PROTECT + ["45.113.7.9/32", "9.9.9.0/24"], ranges=Ranges())
    bl.add("45.155.205.233", reason="scanner", by="admin", now=1000.0)
    e = bl.add_country("CN", reason="World map: country block", by="admin", expires="30d", now=1000.0)
    assert (e["target"], e["label"], e["country"], e["expiresAt"]) == ("country:CN", "China", "CN", 1000.0 + 30 * 86400)
    lines = bl.country_lines("CN")
    nets = [ipaddress.ip_network(x, strict=False) for x in lines]
    assert e["ranges"] == len(lines) and e["addresses"] == sum(n.num_addresses for n in nets)
    assert "8.0.0.0/8" in lines and all(n.prefixlen >= 8 for n in nets)                  # the /7 went in as /8s
    covered = lambda ip: any(ipaddress.ip_address(ip) in n for n in nets)
    assert covered("45.113.7.8") and covered("45.113.7.10") and not covered("45.113.7.9")       # a protected address is cut out,
    assert covered("9.9.8.255") and not covered("9.9.9.9") and covered("9.9.10.0")              # and the rest of its range stays
    # A router whose script does not say it takes countries gets the addresses alone, as before.
    assert bl.text(now=1001.0)[0] == "45.155.205.233\n"
    body, digest = bl.text(now=1001.0, countries=True)
    assert body.startswith("45.155.205.233\n# country CN\n") and body.count("\n") == 2 + len(lines)
    again = BlockList(str(tmp_path), PROTECT, ranges=Ranges())                           # the entry survives a restart
    assert again.entries["country:CN"]["label"] == "China" and again.snapshot(now=1002.0)["countries"]["blocked"] == 1
    assert bl.covering("45.113.1.1") is None                                             # a country never matches as an address
    assert bl.remove("country:cn", by="admin", now=1003.0)["target"] == "country:CN" and "country:CN" not in bl.entries


def test_a_country_block_has_limits_and_never_your_own_country(tmp_path, monkeypatch):
    bl = BlockList(str(tmp_path), PROTECT, ranges=Ranges())
    for bad in ("country:", "country:CHN", "country:1X", "country:C N"):
        with pytest.raises(BlockError, match="two-letter"):
            country_code(bad)
    assert country_code("country:ru") == "RU" and country_code("45.155.205.233") is None
    with pytest.raises(BlockError, match="cut you off"):
        bl.add_country("GB", reason="", by="admin", home="GB")
    with pytest.raises(BlockError, match="no address ranges"):
        bl.add_country("JP", reason="", by="admin")
    with pytest.raises(BlockError, match="cannot be had"):
        bl.add_country("XX", reason="", by="admin")
    with pytest.raises(BlockError, match="expiry"):
        bl.add_country("RU", reason="", by="admin", expires="soon")
    monkeypatch.setattr(blocks_mod, "MAX_COUNTRY_RANGES", 4)
    bl.add_country("CN", reason="", by="admin")
    with pytest.raises(BlockError, match="sized for"):
        bl.add_country("RU", reason="", by="admin")
    assert bl.describe_country("RU")["ranges"] == 1 and bl.describe_country("GB", home="GB")["home"] is True
    with pytest.raises(BlockError, match="not available"):
        BlockList("", PROTECT).add_country("CN", reason="", by="admin")


def test_a_country_shows_as_applied_only_once_a_router_that_takes_countries_has_loaded_it(tmp_path):
    bl = BlockList(str(tmp_path), PROTECT, ranges=Ranges())
    bl.add("45.155.205.233", reason="", by="admin", now=1000.0)
    bl.add_country("RU", reason="", by="admin", now=1000.0)
    narrow = bl.text(now=1001.0)[1]
    bl.router_fetch(have=None, rejected=None, sender="192.168.1.1", now=1002.0)          # the old script: addresses only
    bl.router_fetch(have=narrow, rejected=0, sender="192.168.1.1", now=1062.0)
    snap = bl.snapshot(now=1063.0)
    assert bl.entries["45.155.205.233"]["appliedAt"] == 1062.0 and bl.entries["country:RU"]["appliedAt"] is None
    assert snap["inSync"] and snap["router"]["countries"] is False                       # in step, as far as that script goes
    wide = bl.text(now=1064.0, countries=True)[1]
    bl.router_fetch(have=narrow, rejected=0, sender="192.168.1.1", now=1122.0, countries=True)     # the new script's first fetch
    assert not bl.snapshot(now=1123.0)["inSync"]
    # It left two ranges out, so the hash of what it loaded is its own; the hash of what it fetched names the list.
    bl.router_fetch(have="feedfacefeedface", saw=wide, rejected=0, skipped=2, sender="192.168.1.1", now=1182.0, countries=True)
    snap = bl.snapshot(now=1183.0)
    assert bl.entries["country:RU"]["appliedAt"] == 1182.0 and snap["inSync"] and snap["router"]["skipped"] == 2
    bl.router_fetch(have="feedfacefeedface", saw=wide, rejected=0, sender="192.168.1.1", now=1242.0, countries=True, failed=True)
    assert bl.snapshot(now=1243.0)["router"]["failed"] is True
    # Countries switched off on the router again: it no longer has the country loaded, and the page must not say it does.
    bl.router_fetch(have=narrow, rejected=0, sender="192.168.1.1", now=1302.0)
    assert bl.entries["country:RU"]["appliedAt"] is None and bl.entries["45.155.205.233"]["appliedAt"] == 1062.0


def test_the_router_is_never_handed_a_list_with_a_country_missing(tmp_path):
    ranges = Ranges()
    bl = BlockList(str(tmp_path), PROTECT, ranges=ranges)
    bl.add_country("RU", reason="", by="admin", now=1000.0)
    ranges.edition, ranges.TABLE = "2027-01", {}                 # a new month, and the new list cannot be read yet

    def gone(cc):
        raise OSError("the list of country ranges could not be fetched")
    ranges.cidrs = gone
    with pytest.raises(BlockError, match="cannot be had"):
        bl.text(now=1001.0, countries=True)
    assert bl.text(now=1001.0)[0] == ""                          # the addresses alone are still served
    snap = bl.snapshot(now=1002.0)
    assert snap["countries"]["waiting"] is None                  # (this router has not said it takes countries)
    bl.router_fetch(have=None, rejected=None, sender="192.168.1.1", now=1003.0, countries=True)
    assert "cannot be had" in bl.snapshot(now=1004.0)["countries"]["waiting"]


def test_login_locks_out_after_repeated_failures():
    a = Auth("correct horse")
    for _ in range(5):
        assert a.login("10.0.0.9", "wrong", now=100.0) is None
    assert a.locked("10.0.0.9", now=101.0) > 0
    assert a.login("10.0.0.9", "correct horse", now=101.0) is None             # locked even with the right one
    token = a.login("10.0.0.8", "correct horse", now=101.0)                    # another client is fine
    assert a.valid(token, now=102.0) and not a.valid(token, now=101.0 + 13 * 3600) and not a.valid(token + "x", now=102.0)
    assert not Auth("").enabled and Auth("").login("x", "") is None


def test_findings_offer_block_and_show_blocked(state):
    settle(state)
    g = state.refresh_once()
    threat = next(f for f in g["findings"] if f["category"] == "threat")
    assert threat["block"] == [{"target": "203.0.113.66", "blocked": None}]
    state.blocks.add("203.0.113.66", reason="threat", by="admin")              # sample mode allows documentation ranges
    g = state.refresh_once()
    threat = next(f for f in g["findings"] if f["category"] == "threat")
    assert threat["block"][0]["blocked"]["target"] == "203.0.113.66"
    ext = next(n for n in g["nodes"] if n["id"] == "ext:ip:203.0.113.66")
    assert ext["ext"]["allBlocked"] and ext["ext"]["blockTargets"] == ["203.0.113.66"]
    netflix = next(n for n in g["nodes"] if n["id"] == "ext:app:netflix")
    assert netflix["ext"]["blockTargets"] == []                                # a named service is never offered


def _client(monkeypatch, **env):
    from fastapi.testclient import TestClient
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import netgalaxy.main as main
    importlib.reload(main)
    return main, TestClient(main.app)


def test_api_actions_need_a_session(settings, monkeypatch):
    main, client = _client(monkeypatch, NETGALAXY_ADMIN_PASSWORD="s3cret pass", NETGALAXY_BLOCKLIST_TOKEN="tok123")
    H = {"X-Requested-With": "network-galaxy"}
    with client:
        assert client.get("/api/v1/session").json() == {"signedIn": False, "actions": True, "routerSync": True, "lockedFor": 0}
        assert client.post("/api/v1/blocks", json={"target": "203.0.113.66"}, headers=H).status_code == 401
        assert client.post("/api/v1/login", json={"password": "nope"}, headers=H).status_code == 401
        assert client.post("/api/v1/login", json={"password": "s3cret pass"}).status_code == 403    # no action header
        assert client.post("/api/v1/login", json={"password": "s3cret pass"}, headers=H).status_code == 200
        assert client.post("/api/v1/blocks", json={"target": "203.0.113.66"}).status_code == 403      # no action header
        r = client.post("/api/v1/blocks", json={"target": "203.0.113.66", "reason": "test", "expires": "1d"}, headers=H)
        assert r.status_code == 200 and r.json()["count"] == 1
        bad = client.post("/api/v1/blocks", json={"target": "10.20.0.30"}, headers=H)
        assert bad.status_code == 400 and "protected" in bad.json()["detail"]
        # The router fetch: token and sender both checked (the test client's address is "testclient").
        assert client.get("/api/v1/blocklist?token=tok123").status_code == 403
        main.settings.blocklist_senders = ["testclient"]
        assert client.get("/api/v1/blocklist?token=wrong").status_code == 403
        lst = client.get("/api/v1/blocklist?token=tok123")
        assert lst.text == "203.0.113.66\n" and lst.headers["X-Blocklist-Hash"]
        client.get(f"/api/v1/blocklist?token=tok123&have={lst.headers['X-Blocklist-Hash']}&rejected=0")
        assert client.get("/api/v1/blocks").json()["inSync"] is True
        assert client.delete("/api/v1/blocks/203.0.113.66", headers=H).status_code == 200
        assert client.get("/api/v1/blocks").json()["count"] == 0
        client.post("/api/v1/logout", headers=H)
        assert client.delete("/api/v1/blocks/203.0.113.66", headers=H).status_code == 401


def test_api_blocks_a_country_and_hands_its_ranges_only_to_a_router_that_asks(settings, monkeypatch):
    main, client = _client(monkeypatch, NETGALAXY_ADMIN_PASSWORD="s3cret pass", NETGALAXY_BLOCKLIST_TOKEN="tok123")
    H = {"X-Requested-With": "network-galaxy"}
    with client:
        main.settings.blocklist_senders = ["testclient"]
        home = main.state.home_country()                         # the sample network's public address is somewhere made up
        cc = next(c for c in ("CN", "RU") if c != home)
        pre = client.get(f"/api/v1/blocks/country/{cc.lower()}").json()                  # asking blocks nothing, and needs no sign-in
        assert pre["ranges"] == 3 and pre["home"] is False and pre["blocked"] is None and pre["error"] is None
        assert client.get(f"/api/v1/blocks/country/{home}").json()["home"] is True
        assert client.get("/api/v1/blocks/country/china").status_code == 400
        assert client.post("/api/v1/blocks", json={"target": f"country:{cc}"}, headers=H).status_code == 401
        client.post("/api/v1/login", json={"password": "s3cret pass"}, headers=H)
        mine = client.post("/api/v1/blocks", json={"target": f"country:{home}"}, headers=H)
        assert mine.status_code == 400 and "cut you off" in mine.json()["detail"]
        r = client.post("/api/v1/blocks", json={"targets": [f"country:{cc}", "203.0.113.66"], "reason": "test", "expires": "7d"}, headers=H)
        assert r.status_code == 200 and {e["target"] for e in r.json()["added"]} == {f"country:{cc}", "203.0.113.66"}
        assert r.json()["countries"] == {"available": True, "max": 25, "waiting": None, "blocked": 1}
        assert client.get("/api/v1/blocklist?token=tok123").text == "203.0.113.66\n"                # the old sync script
        wide = client.get("/api/v1/blocklist?token=tok123&countries=1")
        lines = wide.text.splitlines()
        assert lines[:2] == ["203.0.113.66", f"# country {cc}"] and len(lines) == 5
        client.get(f"/api/v1/blocklist?token=tok123&countries=1&saw={wide.headers['X-Blocklist-Hash']}&have=0000&rejected=0&skipped=1")
        snap = client.get("/api/v1/blocks").json()
        land = next(e for e in snap["entries"] if e["target"] == f"country:{cc}")
        assert snap["inSync"] and land["appliedAt"] and land["ranges"] == 3 and snap["router"]["countries"] and snap["router"]["skipped"] == 1
        assert client.delete(f"/api/v1/blocks/country:{cc}", headers=H).status_code == 200
        assert client.get("/api/v1/blocks").json()["countries"]["blocked"] == 0


def test_api_actions_off_without_a_password(settings, monkeypatch):
    monkeypatch.delenv("NETGALAXY_ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("NETGALAXY_BLOCKLIST_TOKEN", raising=False)
    _main, client = _client(monkeypatch)
    with client:
        assert client.post("/api/v1/login", json={"password": "x"}, headers={"X-Requested-With": "network-galaxy"}).status_code == 403
        assert client.get("/api/v1/blocklist?token=").status_code == 404
