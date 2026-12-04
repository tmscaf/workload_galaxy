# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Placing an address on Earth: what a record says, when the database is fetched, and what happens when it cannot be."""
import gzip
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from galaxy_core import geo
from galaxy_core.geo import CountryRanges, GeoDb, GeoError, SampleGeo, SampleRanges, fetch_to, is_public, month_of, place_of

CITY = {"city": {"names": {"en": "Mountain View"}}, "country": {"iso_code": "US", "names": {"en": "United States"}},
        "location": {"latitude": 37.4223, "longitude": -122.085}, "subdivisions": [{"names": {"en": "California"}}]}
DEC = time.mktime(time.strptime("2026-12-04 12:00", "%Y-%m-%d %H:%M"))


def test_a_record_becomes_a_place():
    assert place_of(CITY) == {"cc": "US", "country": "United States", "region": "California", "city": "Mountain View",
                              "lat": 37.422, "lon": -122.085, "precise": True}
    # Only the country is known: the place is a point inside that country, and says so.
    only = place_of({"country": {"iso_code": "sg"}})
    assert (only["cc"], only["country"], only["precise"], only["city"]) == ("SG", "Singapore", False, "")
    assert abs(only["lat"] - 1.37) < 0.1 and abs(only["lon"] - 103.8) < 0.1
    assert place_of(None) is None and place_of({}) is None and place_of({"country": {"iso_code": "ZZ"}}) is None


def test_only_internet_addresses_have_a_place():
    assert is_public("8.8.8.8") and is_public("2606:4700:4700::1111")
    assert not any(is_public(ip) for ip in ("10.0.0.1", "192.168.1.9", "127.0.0.1", "169.254.1.1", "100.64.0.1", "not an address"))


def test_months():
    assert (month_of(DEC), month_of(DEC, 1), month_of(DEC, 12)) == ("2026-12", "2026-11", "2025-12")


# ---------------------------------------------------------------------------------------------- a stand-in for the publisher
class Publisher:
    """Hands out made-up databases by address, and reads them back the way the real reader would."""

    def __init__(self):
        self.pages: dict[str, dict] = {}
        self.fetched: list[str] = []

    def put(self, kind, month, records, built=1000):
        self.pages[geo.DBIP_URL.format(kind=kind, month=month)] = {"type": f"Fake-{kind}", "built": built, "records": records}

    def fetch(self, url, path, make_room=None):
        self.fetched.append(url)
        if url not in self.pages:
            raise GeoError("the database's server answered 404")
        body = json.dumps(self.pages[url]).encode()
        if make_room:
            make_room(len(body))
        with open(path, "wb") as fh:
            fh.write(body)
        return len(body)

    @staticmethod
    def open(path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as err:
            raise GeoError("is not a readable database") from err
        return SimpleNamespace(get=data["records"].get, close=lambda: None,
                               metadata=lambda: SimpleNamespace(database_type=data["type"], build_epoch=data["built"]))


def _db(tmp_path, pub, **kw):
    return GeoDb(str(tmp_path) if tmp_path else "", fetch=pub.fetch, opener=pub.open, **kw)


def test_both_databases_are_fetched_and_answer_together(tmp_path):
    pub = Publisher()
    pub.put("city", "2026-12", {"8.8.8.8": CITY})
    pub.put("asn", "2026-12", {"8.8.8.8": {"autonomous_system_number": 15169, "autonomous_system_organization": "Example Search LLC"}})
    db = _db(tmp_path, pub)
    assert not db.ready and db.lookup("8.8.8.8") is None
    assert db.refresh(DEC) is True and db.ready
    hit = db.lookup("8.8.8.8")
    assert (hit["city"], hit["cc"], hit["asn"], hit["org"]) == ("Mountain View", "US", 15169, "Example Search LLC")
    assert db.lookup("9.9.9.9") is None and db.lookup("10.0.0.1") is None          # not in the database; not on the internet
    st = db.status(DEC)
    assert st["ready"] and st["places"]["name"] == "Fake-city" and st["credit"]["url"] == "https://db-ip.com" and st["kept"]
    assert db.refresh(DEC + 3600) is False                                          # nothing is due for the rest of the month


def test_early_in_a_month_last_months_edition_is_used(tmp_path):
    pub = Publisher()
    pub.put("city", "2026-11", {"8.8.8.8": CITY})
    pub.put("asn", "2026-11", {})
    db = _db(tmp_path, pub)
    db.refresh(DEC)
    assert db.ready and db.places.month == "2026-11" and db.places.error is None
    # It asks again later for this month's, and takes it when it appears.
    assert db.refresh(DEC + 3600) is False
    pub.put("city", "2026-12", {"8.8.8.8": {**CITY, "city": {"names": {"en": "Elsewhere"}}}})
    assert db.refresh(DEC + 7 * 3600) is True
    assert db.places.month == "2026-12" and db.lookup("8.8.8.8")["city"] == "Elsewhere"


def test_a_failed_refresh_keeps_the_copy_in_use_and_a_restart_does_not_fetch_again(tmp_path):
    pub = Publisher()
    pub.put("country", "2026-12", {"8.8.8.8": {"country": {"iso_code": "US"}}})
    pub.put("asn", "2026-12", {})
    db = _db(tmp_path, pub, detail="country")
    db.refresh(DEC)
    assert db.lookup("8.8.8.8")["precise"] is False and db.status(DEC)["detail"] == "country"

    again = _db(tmp_path, pub, detail="country")                 # a restart: the files on disk are opened, nothing is fetched
    before = len(pub.fetched)
    assert again.ready and again.refresh(DEC + 60) is False and len(pub.fetched) == before

    def down(url, path, make_room=None):
        raise GeoError("could not be fetched (ConnectTimeout)")
    again.fetch = down
    january = DEC + 31 * 86400
    assert again.refresh(january) is True                        # a month has turned: it is due, and the publisher is down
    assert again.ready and again.lookup("8.8.8.8")["cc"] == "US" and "ConnectTimeout" in again.status(january)["places"]["error"]
    assert again.refresh(january + 600) is False                 # not tried again straight away


def test_changing_the_detail_does_not_reuse_the_other_database(tmp_path):
    pub = Publisher()
    pub.put("city", "2026-12", {"8.8.8.8": CITY})
    pub.put("country", "2026-12", {"8.8.8.8": {"country": {"iso_code": "US"}}})
    pub.put("asn", "2026-12", {})
    _db(tmp_path, pub).refresh(DEC)
    db = _db(tmp_path, pub, detail="country")
    assert not db.ready                                          # the city file on disk is not the database that was asked for
    db.refresh(DEC)
    assert db.lookup("8.8.8.8")["city"] == ""


def test_a_file_that_cannot_be_read_never_replaces_a_good_one(tmp_path):
    pub = Publisher()
    pub.put("city", "2026-11", {"8.8.8.8": CITY})
    pub.put("asn", "2026-11", {})
    db = _db(tmp_path, pub)
    db.refresh(DEC)

    def junk(url, path, make_room=None):
        with open(path, "w") as fh:
            fh.write("<html>not a database</html>")
        return 27
    db.fetch = junk
    db.refresh(DEC + 7 * 3600)
    assert db.lookup("8.8.8.8")["city"] == "Mountain View" and "not a readable database" in db.places.error


def test_where_the_folder_is_too_small_for_two_copies_the_old_one_goes_first(tmp_path, monkeypatch):
    pub = Publisher()
    pub.put("city", "2026-11", {"8.8.8.8": CITY})
    pub.put("asn", "2026-11", {})
    db = _db(tmp_path, pub)
    db.refresh(DEC)
    pub.put("city", "2026-12", {"8.8.8.8": CITY})
    seen = []
    real = pub.fetch

    def watching(url, path, make_room=None):
        def room(n):
            make_room(n)
            seen.append((tmp_path / "geo" / "places.mmdb").exists())
        return real(url, path, make_room=room)
    db.fetch = watching
    monkeypatch.setattr(geo.shutil, "disk_usage", lambda p: SimpleNamespace(free=10))
    db.refresh(DEC + 7 * 3600)
    assert seen[0] is False and db.ready and db.places.month == "2026-12"


def test_your_own_database_file_is_used_as_it_is(tmp_path):
    pub = Publisher()
    pub.put("asn", "2026-12", {})
    own = tmp_path / "mine.mmdb"
    own.write_text(json.dumps({"type": "Mine", "built": 5, "records": {"8.8.8.8": CITY}}))
    db = _db(tmp_path / "data", pub, source=str(own))
    assert db.ready and db.lookup("8.8.8.8")["city"] == "Mountain View"
    db.refresh(DEC)
    assert all("asn" in u for u in pub.fetched)                 # only the network owners are fetched


# ---------------------------------------------------------------------------------------------- the download itself
@pytest.fixture
def server():
    pages = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = pages.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield pages, f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_a_download_is_unpacked_on_the_way_and_a_cut_one_is_refused(server, tmp_path):
    pages, base = server
    body = os.urandom(60000)                                     # does not compress, so cutting the end cuts real data
    pages["/db.mmdb.gz"] = gzip.compress(body)
    pages["/plain.mmdb"] = body
    pages["/cut.mmdb.gz"] = gzip.compress(body)[:-200]
    out = tmp_path / "out"
    asked = []
    assert fetch_to(base + "/db.mmdb.gz", str(out), make_room=asked.append) == len(body) and out.read_bytes() == body
    assert asked == [len(pages["/db.mmdb.gz"])]
    assert fetch_to(base + "/plain.mmdb", str(out)) == len(body) and out.read_bytes() == body
    with pytest.raises(GeoError, match="cut short|damaged"):
        fetch_to(base + "/cut.mmdb.gz", str(out))
    with pytest.raises(GeoError, match="answered 404"):
        fetch_to(base + "/missing.mmdb.gz", str(out))


def test_sample_places_are_made_up_and_the_same_every_time():
    g = SampleGeo()
    a, b = g.lookup("203.0.113.7"), g.lookup("203.0.113.7")
    assert a == b and a["precise"] and a["cc"] and a["org"]
    assert g.lookup("10.20.0.5") is None and g.ready and g.status()["credit"] is None


# ---------------------------------------------------------------------------------------------- a country's address ranges
def _csv(rows):
    return gzip.compress("".join(f"{a},{b},{cc}\n" for a, b, cc in rows).encode())


ROWS = [("0.0.0.0", "0.255.255.255", "ZZ"), ("1.0.0.0", "1.0.0.255", "AU"), ("1.0.1.0", "1.0.3.255", "CN"),
        ("1.0.4.0", "1.0.7.255", "AU"), ("1.0.8.0", "1.0.15.255", "CN"), ("1.0.16.0", "1.0.16.9", "CN"),
        ("2001:200::", "2001:200:ffff:ffff:ffff:ffff:ffff:ffff", "JP")]


def _ranges(tmp_path, monkeypatch, editions, min_rows=3):
    """A CountryRanges whose publisher is `editions`: {month: rows}."""
    monkeypatch.setattr(geo, "MIN_ROWS", min_rows)
    asked = []

    def fetch(url, path, unpack_gzip=True, make_room=None):
        asked.append(url)
        month = url.rsplit("-lite-", 1)[1][:7]
        if month not in editions:
            raise GeoError("the database's server answered 404")
        with open(path, "wb") as fh:
            fh.write(_csv(editions[month]))
        return 1
    return CountryRanges(str(tmp_path) if tmp_path else "", fetch=fetch), asked


def test_a_countrys_ranges_are_as_few_networks_as_cover_it(tmp_path, monkeypatch):
    cr, asked = _ranges(tmp_path, monkeypatch, {"2026-12": ROWS})
    assert not cr.ready and asked == []                          # nothing is fetched until a country is asked about
    nets = [str(n) for n in cr.cidrs("cn")]
    # 1.0.1.0-1.0.3.255 is a /24 and a /23; the next two rows touch, so they are one run: a /21, a /29 and a /31
    assert nets == ["1.0.1.0/24", "1.0.2.0/23", "1.0.8.0/21", "1.0.16.0/29", "1.0.16.8/31"]
    assert cr.ready and cr.edition == "2026-12" and len(asked) == 1
    assert [str(n) for n in cr.cidrs("AU")] == ["1.0.0.0/24", "1.0.4.0/22"] and cr.cidrs("JP") == [] and len(asked) == 1
    assert cr.country_of("1.0.9.9") == "CN" and cr.country_of("0.1.2.3") == "" and cr.country_of("9.9.9.9") == ""
    assert cr.name("CN") == "China"


def test_the_country_list_is_fetched_monthly_and_a_bad_one_never_replaces_a_good_one(tmp_path, monkeypatch):
    editions = {"2026-11": ROWS}
    cr, asked = _ranges(tmp_path, monkeypatch, editions)
    assert cr.refresh(DEC) is True and cr.edition == "2026-11"              # December's is not out yet: November's is used
    assert cr.refresh(DEC + 60) is False and cr.refresh(DEC + 7 * 3600) is False and cr.error is None
    again, asked2 = _ranges(tmp_path, monkeypatch, editions)                # a restart reads the file already there
    assert again.ready and again.edition == "2026-11" and [str(n) for n in again.cidrs("AU")] == ["1.0.0.0/24", "1.0.4.0/22"]
    assert asked2 == []
    editions["2026-12"] = [("1.0.0.0", "1.0.0.255", "AU")]                  # too short to be a real edition
    assert again.refresh(DEC + 3600) is False and again.edition == "2026-11" and "only 1 rows" in again.error
    editions["2026-12"] = ROWS + [("5.0.0.0", "5.0.0.255", "CN")]
    assert again.refresh(DEC + 8 * 3600) is True and again.edition == "2026-12" and again.error is None
    assert str(again.cidrs("CN")[-1]) == "5.0.0.0/24"                       # the new edition's ranges, not the remembered ones


def test_without_the_list_a_country_cannot_be_expanded(monkeypatch):
    cr, _asked = _ranges(None, monkeypatch, {})
    with pytest.raises(GeoError, match="404"):
        cr.cidrs("CN")
    assert not cr.ready and cr.country_of("1.0.9.9") == ""


def test_sample_countries_have_made_up_ranges():
    r = SampleRanges()
    assert len(r.cidrs("CN")) == 3 and r.cidrs("CN") == r.cidrs("cn") and r.cidrs("ZZ") == []
    assert all(str(n).startswith("198.1") for n in r.cidrs("RU")) and r.ready
