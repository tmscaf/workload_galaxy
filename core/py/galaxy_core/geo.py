# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Where on Earth an internet address is, looked up in a database kept on this machine.

No address is ever sent anywhere to be looked up. The only thing fetched from the internet is the
database itself: by default DB-IP's free "lite" databases (db-ip.com, licence CC BY 4.0, which asks
for a visible credit wherever the data is shown), one for places and one for who runs each network.
They are published monthly, so each is fetched again once a month has passed.

    places      address -> country, region, city, latitude and longitude ("city" detail, about 125 MB
                on disk), or country only ("country" detail, about 8 MB)
    networks    address -> the organisation the address belongs to (about 10 MB)

Any database in the same format (MMDB, the one MaxMind's GeoLite2 files use) can stand in for the
places database: give its file path or web address as `source`.

Reading the files needs the `maxminddb` package. Without it, or before the first download has
finished, lookup() answers None and status() says why.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import shutil
import threading
import time
import zlib

from .countries import COUNTRIES

log = logging.getLogger(__name__)

DBIP_URL = "https://download.db-ip.com/free/dbip-{kind}-lite-{month}.mmdb.gz"
DBIP_CREDIT = {"text": "IP Geolocation by DB-IP", "url": "https://db-ip.com"}
RETRY_SECONDS = 6 * 3600                # a download that failed is tried again this soon
CUSTOM_REFRESH_SECONDS = 30 * 86400     # a database given by web address is fetched again this often
MAX_BYTES = 1024 * 1024 * 1024          # no database may unpack to more than this
CACHE = 20000                           # addresses remembered between lookups


class GeoError(OSError):
    pass


def month_of(ts: float, back: int = 0) -> str:
    """'2026-12' for a moment; back=1 gives the month before."""
    t = time.gmtime(ts)
    y, m = t.tm_year, t.tm_mon - back
    while m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}"


def is_public(ip: str) -> bool:
    """Whether an address is one on the internet (and so has a place at all)."""
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def fetch_to(url: str, path: str, *, make_room=None, timeout: float = 60.0, unpack_gzip: bool = True) -> int:
    """Download a database to `path`, unpacking it on the way when it is gzip (unless told to keep it packed).
    Returns the size of what was written."""
    import httpx
    size = 0
    try:
        with httpx.stream("GET", url, timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": "workload-galaxy", "Accept": "*/*"}) as resp:
            if resp.status_code != 200:
                raise GeoError(f"the database's server answered {resp.status_code}")
            if make_room:
                make_room(int(resp.headers.get("content-length") or 0))
            unpack = None
            with open(path, "wb") as out:
                for i, chunk in enumerate(resp.iter_bytes(1 << 16)):
                    if i == 0 and unpack_gzip and chunk[:2] == b"\x1f\x8b":
                        unpack = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    data = unpack.decompress(chunk) if unpack else chunk
                    size += len(data)
                    if size > MAX_BYTES:
                        raise GeoError(f"the database is larger than {MAX_BYTES // (1024 * 1024)} MB")
                    out.write(data)
                if unpack:
                    tail = unpack.flush()
                    size += len(tail)
                    out.write(tail)
                    if not unpack.eof:
                        raise GeoError("the download was cut short")
    except httpx.HTTPError as err:
        raise GeoError(f"could not be fetched ({type(err).__name__}: {err})") from err
    except zlib.error as err:
        raise GeoError(f"the download was damaged ({err})") from err
    except OSError as err:
        if isinstance(err, GeoError):
            raise
        raise GeoError(f"could not be saved ({err.strerror or err})") from err
    return size


def open_mmdb(path: str):
    try:
        import maxminddb
    except ImportError as err:
        raise GeoError("the database reader (the maxminddb package) is not installed") from err
    try:
        return maxminddb.open_database(path)
    except Exception as err:  # noqa: BLE001 - whatever the reader makes of a damaged file
        raise GeoError(f"is not a readable database ({type(err).__name__}: {err})") from err


def place_of(rec: dict | None) -> dict | None:
    """One record of a places database -> {cc, country, region, city, lat, lon, precise}."""
    if not isinstance(rec, dict):
        return None
    country = rec.get("country") or rec.get("registered_country") or {}
    cc = str(country.get("iso_code") or "").upper()
    loc = rec.get("location") or {}
    lat, lon = loc.get("latitude"), loc.get("longitude")
    precise = isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and not (lat == 0 and lon == 0)
    known = COUNTRIES.get(cc)
    if not precise:
        if not known:
            return None
        lat, lon = known[1], known[2]
    subs = rec.get("subdivisions") or []
    return {"cc": cc, "country": ((country.get("names") or {}).get("en") or (known[0] if known else cc)),
            "region": ((subs[0].get("names") or {}).get("en", "") if subs and isinstance(subs[0], dict) else ""),
            "city": ((rec.get("city") or {}).get("names") or {}).get("en", "") if precise else "",
            "lat": round(float(lat), 3), "lon": round(float(lon), 3), "precise": precise}


class _File:
    """One database file: where it comes from, the copy on disk, and the open reader."""

    def __init__(self, role: str, kind: str):
        self.role, self.kind = role, kind          # "places" / "networks"; DB-IP's name for it ("city", "country", "asn")
        self.path = ""
        self.reader = None
        self.month = None           # which monthly edition is on disk (DB-IP), or None
        self.fetched_at = None
        self.tried_at = None
        self.error = None
        self.built = None           # when the publisher built it
        self.bytes = 0
        self.fetching = False
        self.name = ""


class GeoDb:
    def __init__(self, data_dir: str = "", *, detail: str = "city", source: str = "", fetch=fetch_to, opener=open_mmdb):
        self.detail = "country" if detail == "country" else "city"
        self.source = (source or "").strip()
        self.fetch, self.opener = fetch, opener
        self.temporary = not data_dir
        self.dir = os.path.join(data_dir, "geo") if data_dir else ""
        self.places = _File("places", self.detail)
        self.networks = _File("networks", "asn")
        self.custom_file = bool(self.source) and not self.source.lower().startswith(("http://", "https://"))
        self._cache: dict[str, dict | None] = {}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._load()

    # ------------------------------------------------------------------ what survives a restart
    def _path(self, f: _File) -> str:
        return os.path.join(self.dir, f"{f.role}.mmdb")

    def _load(self) -> None:
        if self.custom_file:
            self._open(self.places, self.source)
            self.places.name = os.path.basename(self.source)
        if not self.dir:
            return
        try:
            with open(os.path.join(self.dir, "state.json"), encoding="utf-8") as fh:
                saved = json.load(fh)
        except (OSError, ValueError):
            saved = {}
        for f in (self.places, self.networks):
            was = saved.get(f.role) or {}
            if (f is self.places and self.custom_file) or not os.path.isfile(self._path(f)):
                continue
            if was.get("kind") != f.kind or was.get("source", "") != (self.source if f is self.places else ""):
                continue                                   # the settings changed: what is on disk is another database
            if self._open(f, self._path(f)):
                f.month, f.fetched_at, f.name = was.get("month"), was.get("fetchedAt"), was.get("name", "")

    def _save(self) -> None:
        if not self.dir:
            return
        try:
            tmp = os.path.join(self.dir, "state.json.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({f.role: {"kind": f.kind, "month": f.month, "fetchedAt": f.fetched_at, "name": f.name,
                                    "source": self.source if f is self.places else ""}
                           for f in (self.places, self.networks) if f.reader is not None}, fh)
            os.replace(tmp, os.path.join(self.dir, "state.json"))
        except OSError as err:
            log.warning("cannot save the location database's state: %s", err)

    def _open(self, f: _File, path: str) -> bool:
        try:
            reader = self.opener(path)
        except GeoError as err:
            f.error = f"{os.path.basename(path)} {err}"
            return False
        meta = None
        try:
            meta = reader.metadata()
        except Exception:  # noqa: BLE001 - a reader without metadata still answers lookups
            pass
        with self._lock:
            old, f.reader, f.path = f.reader, reader, path
            f.built = getattr(meta, "build_epoch", None)
            f.name = f.name or getattr(meta, "database_type", "") or ""
            try:
                f.bytes = os.path.getsize(path)
            except OSError:
                f.bytes = 0
            self._cache.clear()
        if old is not None:
            try:
                old.close()
            except Exception:  # noqa: BLE001
                pass
        return True

    # ------------------------------------------------------------------ fetching
    def start(self) -> None:
        threading.Thread(target=self._loop, name="geo", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception:  # noqa: BLE001 - keep answering from the copy already open
                log.exception("refreshing the location database failed")
            self._stop.wait(900)

    def _due(self, f: _File, now: float) -> bool:
        if f is self.places and self.custom_file:
            return False
        if f.tried_at is not None and f.error and now - f.tried_at < RETRY_SECONDS:
            return False
        if f.reader is None:
            return True
        if f is self.places and self.source:
            return now - (f.fetched_at or 0) >= CUSTOM_REFRESH_SECONDS
        # A new edition appears at the start of each month; ask once a month has turned, and not again that day.
        return f.month != month_of(now) and (f.tried_at is None or now - f.tried_at >= RETRY_SECONDS)

    def _urls(self, f: _File, now: float) -> list[tuple[str, str | None]]:
        if f is self.places and self.source:
            return [(self.source, None)]
        months = [month_of(now), month_of(now, 1)]         # early in a month the new edition may not be out yet
        return [(DBIP_URL.format(kind=f.kind, month=m), m) for m in months if m != f.month or f.reader is None]

    def refresh(self, now: float | None = None) -> bool:
        """Fetch each database that is due. Returns whether anything changed."""
        now = now or time.time()
        changed = False
        for f in (self.places, self.networks):
            if self._stop.is_set() or not self._due(f, now):
                continue
            changed = True
            f.tried_at, f.fetching = now, True
            try:
                self._fetch(f, now)
                f.error = None
            except GeoError as err:
                f.error = str(err)
                log.warning("location database (%s): %s", f.role, err)
            finally:
                f.fetching = False
        if changed:
            self._save()
        return changed

    def _fetch(self, f: _File, now: float) -> None:
        if not self.dir:
            import tempfile
            self.dir = tempfile.mkdtemp(prefix="galaxy-geo-")
        os.makedirs(self.dir, exist_ok=True)
        final, tmp = self._path(f), self._path(f) + ".tmp"

        def make_room(download_bytes: int) -> None:
            # A new copy is written beside the old one. Where the folder is too small for both, the old one goes first.
            need = download_bytes * 3
            if need and os.path.exists(final) and shutil.disk_usage(self.dir).free < need:
                with self._lock:
                    old, f.reader = f.reader, None
                    self._cache.clear()
                if old is not None:
                    old.close()
                os.remove(final)

        last = None
        for url, month in self._urls(f, now):
            try:
                self.fetch(url, tmp, make_room=make_room)
            except GeoError as err:
                last = err
                self._discard(tmp)
                if "answered 404" in str(err):
                    continue                               # this month's edition is not out yet: take last month's
                raise
            try:
                self.opener(tmp).close()                   # refuse a file that cannot be read before it replaces a good one
            except GeoError:
                self._discard(tmp)
                raise
            os.replace(tmp, final)
            f.name = ""
            if not self._open(f, final):
                raise GeoError(f.error or "could not be opened")
            f.month, f.fetched_at = month, now
            if not f.name:
                f.name = os.path.basename(url)
            log.info("location database (%s): %s, %d MB", f.role, f.name, f.bytes // (1024 * 1024))
            return
        if f.reader is not None and last is not None and "answered 404" in str(last):
            return                                         # nothing newer than what is already on disk
        raise last or GeoError("no edition could be found")

    @staticmethod
    def _discard(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            pass

    # ------------------------------------------------------------------ lookups
    @property
    def ready(self) -> bool:
        return self.places.reader is not None

    def lookup(self, ip: str) -> dict | None:
        """-> {cc, country, region, city, lat, lon, precise, asn, org}, or None when the address has no known place."""
        hit = self._cache.get(ip, self)
        if hit is not self:
            return hit
        out = None
        if is_public(ip):
            with self._lock:
                try:
                    out = place_of(self.places.reader.get(ip)) if self.places.reader is not None else None
                    net = self.networks.reader.get(ip) if out and self.networks.reader is not None else None
                except Exception:  # noqa: BLE001 - one unreadable record is one address without a place
                    out, net = None, None
            if out is not None:
                net = net if isinstance(net, dict) else {}
                out["asn"] = net.get("autonomous_system_number")
                out["org"] = str(net.get("autonomous_system_organization") or "")
        if len(self._cache) >= CACHE:
            self._cache.clear()
        self._cache[ip] = out
        return out

    # ------------------------------------------------------------------ what people read
    def status(self, now: float | None = None) -> dict:
        now = now or time.time()

        def one(f: _File) -> dict:
            return {"ready": f.reader is not None, "name": f.name, "fetching": f.fetching, "error": f.error,
                    "built": f.built, "ageS": round(now - f.built) if f.built else None, "bytes": f.bytes,
                    "fetchedS": round(now - f.fetched_at) if f.fetched_at else None}
        dbip = not self.source
        return {"ready": self.ready, "detail": self.detail, "places": one(self.places), "networks": one(self.networks),
                "own": bool(self.source), "kept": not self.temporary,
                "credit": DBIP_CREDIT if dbip or self.networks.reader is not None else None}


# ---------------------------------------------------------------------------------------------- a country's address ranges
DBIP_COUNTRY_CSV = "https://download.db-ip.com/free/dbip-country-lite-{month}.csv.gz"
MIN_ROWS = 50000                        # a real edition has several hundred thousand IPv4 rows; fewer is not one


class CountryRanges:
    """Which IPv4 address ranges belong to a country, from DB-IP's free country list.

    The list is a small file (about 5 MB, kept packed) fetched once a month, like the databases above, and
    only once something asks for a country. It is read straight through when a country is first asked
    for; each country's ranges are then kept in memory until the next edition.
    """

    def __init__(self, data_dir: str = "", *, fetch=fetch_to):
        self.fetch = fetch
        self.temporary = not data_dir
        self.dir = os.path.join(data_dir, "geo") if data_dir else ""
        self.edition: str | None = None        # the month of the file on disk
        self.fetched_at = None
        self.tried_at = None
        self.error: str | None = None
        self._cidrs: dict[str, list[ipaddress.IPv4Network]] = {}
        self._where: dict[str, str] = {}
        self._lock = threading.Lock()
        if self.dir and os.path.isfile(self._path()):
            try:
                with open(os.path.join(self.dir, "countries.json"), encoding="utf-8") as fh:
                    saved = json.load(fh)
                self.edition, self.fetched_at = saved.get("edition"), saved.get("fetchedAt")
            except (OSError, ValueError):
                self.edition = "unknown"

    def _path(self) -> str:
        return os.path.join(self.dir, "countries.csv.gz")

    @property
    def ready(self) -> bool:
        return bool(self.dir) and self.edition is not None and os.path.isfile(self._path())

    @staticmethod
    def name(cc: str) -> str:
        return COUNTRIES.get(cc.upper(), (cc.upper(),))[0]

    def _rows(self, path: str | None = None):
        """Every IPv4 row of the file: (first address, last address, country code), as integers and text."""
        import gzip
        with gzip.open(path or self._path(), "rt", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\n").split(",")
                if len(parts) < 3 or ":" in parts[0]:
                    continue
                try:
                    yield int(ipaddress.IPv4Address(parts[0])), int(ipaddress.IPv4Address(parts[1])), parts[2].strip().strip('"').upper()
                except ValueError:
                    continue

    def refresh(self, now: float | None = None) -> bool:
        """Fetch the list if there is none, or a month has turned. Returns whether a new edition arrived."""
        now = now or time.time()
        want = month_of(now)
        if self.tried_at is not None and now - self.tried_at < RETRY_SECONDS and (self.error or self.ready):
            return False
        if self.ready and self.edition == want:
            return False
        self.tried_at = now
        if not self.dir:
            import tempfile
            self.dir = tempfile.mkdtemp(prefix="galaxy-geo-")
        os.makedirs(self.dir, exist_ok=True)
        tmp = self._path() + ".tmp"
        last = None
        for month in (want, month_of(now, 1)):
            if self.ready and month == self.edition:
                break                                      # nothing newer than what is already here
            try:
                self.fetch(DBIP_COUNTRY_CSV.format(month=month), tmp, unpack_gzip=False)
                rows = sum(1 for _ in self._rows(tmp))
                if rows < MIN_ROWS:
                    raise GeoError(f"is not a list of country ranges (only {rows} rows)")
            except (GeoError, OSError, EOFError, zlib.error) as err:
                last = err if isinstance(err, GeoError) else GeoError(f"is damaged ({err})")
                GeoDb._discard(tmp)
                if "answered 404" in str(last):
                    continue
                break
            os.replace(tmp, self._path())
            with self._lock:
                self.edition, self.fetched_at, self.error = month, now, None
                self._cidrs.clear()
                self._where.clear()
            try:
                with open(os.path.join(self.dir, "countries.json"), "w", encoding="utf-8") as fh:
                    json.dump({"edition": month, "fetchedAt": now}, fh)
            except OSError:
                pass
            log.info("country ranges: edition %s", month)
            return True
        if last is not None and not (self.ready and "answered 404" in str(last)):
            self.error = f"the list of country ranges {last}"
            log.warning("%s", self.error)
        return False

    def cidrs(self, cc: str) -> list[ipaddress.IPv4Network]:
        """Every range of one country, as few networks as cover it exactly. Raises GeoError when the list is not here."""
        cc = cc.upper()
        with self._lock:
            hit = self._cidrs.get(cc)
        if hit is not None:
            return hit
        if not self.ready:
            self.refresh()
        if not self.ready:
            raise GeoError(self.error or "the list of country ranges has not been fetched yet")
        spans: list[list[int]] = []
        for first, last, code in self._rows():
            if code != cc:
                continue
            if spans and first <= spans[-1][1] + 1:
                spans[-1][1] = max(spans[-1][1], last)
            else:
                spans.append([first, last])
        nets = [n for a, b in spans for n in ipaddress.summarize_address_range(ipaddress.IPv4Address(a), ipaddress.IPv4Address(b))]
        with self._lock:
            self._cidrs[cc] = nets
        return nets

    def country_of(self, ip: str) -> str:
        """The country an address is listed under, or '' when it is not listed (or the list is not here)."""
        if ip in self._where:
            return self._where[ip]
        try:
            n = int(ipaddress.IPv4Address(ip))
        except ValueError:
            return ""
        if not self.ready:
            return ""
        found = next((code for first, last, code in self._rows() if first <= n <= last), "")
        self._where[ip] = "" if found == "ZZ" else found
        return self._where[ip]

    def status(self, now: float | None = None) -> dict:
        now = now or time.time()
        return {"ready": self.ready, "edition": self.edition, "error": self.error,
                "fetchedS": round(now - self.fetched_at) if self.fetched_at else None}


class SampleRanges:
    """Made-up ranges for the sample network: a few small networks per country, from a range kept for testing."""
    ready = True
    edition = "sample"
    error = None
    name = staticmethod(CountryRanges.name)

    def refresh(self, now: float | None = None) -> bool:
        return False

    def cidrs(self, cc: str) -> list[ipaddress.IPv4Network]:
        cc = cc.upper()
        if cc not in COUNTRIES:
            return []
        n = zlib.crc32(cc.encode()) % 200
        return [ipaddress.ip_network(f"198.18.{n}.0/24"), ipaddress.ip_network(f"198.18.{n + 1}.0/25"),
                ipaddress.ip_network(f"198.19.{n}.0/23" if n % 2 == 0 else f"198.19.{n - 1}.0/23")]

    def country_of(self, ip: str) -> str:
        hit = SampleGeo().lookup(ip)
        return hit["cc"] if hit else ""

    def status(self, now: float | None = None) -> dict:
        return {"ready": True, "edition": "sample", "error": None, "fetchedS": None}


class SampleGeo:
    """Made-up places for the sample network's made-up addresses: the same answer every time, no database."""

    PLACES = [("US", "Ashburn", "Virginia", 39.04, -77.49), ("US", "San Jose", "California", 37.34, -121.89),
              ("US", "Dallas", "Texas", 32.78, -96.8), ("CA", "Toronto", "Ontario", 43.65, -79.38),
              ("BR", "São Paulo", "São Paulo", -23.55, -46.63), ("AR", "Buenos Aires", "", -34.6, -58.38),
              ("GB", "London", "England", 51.51, -0.13), ("NL", "Amsterdam", "North Holland", 52.37, 4.9),
              ("DE", "Frankfurt am Main", "Hesse", 50.11, 8.68), ("FR", "Paris", "Île-de-France", 48.86, 2.35),
              ("RO", "Bucharest", "", 44.43, 26.1), ("UA", "Kyiv", "", 50.45, 30.52), ("RU", "Moscow", "", 55.75, 37.62),
              ("TR", "Istanbul", "", 41.01, 28.98), ("IR", "Tehran", "", 35.69, 51.39), ("EG", "Cairo", "", 30.04, 31.24),
              ("ZA", "Johannesburg", "Gauteng", -26.2, 28.05), ("NG", "Lagos", "", 6.52, 3.38), ("IN", "Mumbai", "Maharashtra", 19.08, 72.88),
              ("CN", "Beijing", "", 39.9, 116.4), ("CN", "Shanghai", "", 31.23, 121.47), ("HK", "Hong Kong", "", 22.32, 114.17),
              ("VN", "Ho Chi Minh City", "", 10.82, 106.63), ("SG", "Singapore", "", 1.35, 103.82), ("ID", "Jakarta", "", -6.21, 106.85),
              ("KR", "Seoul", "", 37.57, 126.98), ("JP", "Tokyo", "", 35.68, 139.69), ("AU", "Sydney", "New South Wales", -33.87, 151.21)]
    ORGS = ["Example Hosting B.V.", "Sample Cloud LLC", "Demo Telecom", "Placeholder Networks Ltd", "Made-Up Datacenters Inc."]
    ready = True
    detail = "city"

    def start(self) -> None: ...
    def stop(self) -> None: ...

    def refresh(self, now: float | None = None) -> bool:
        return False

    def lookup(self, ip: str) -> dict | None:
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return None
        if a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified or str(a).startswith(("10.", "192.168.")):
            return None
        n = zlib.crc32(ip.encode())
        cc, city, region, lat, lon = self.PLACES[n % len(self.PLACES)]
        return {"cc": cc, "country": COUNTRIES.get(cc, (cc,))[0], "region": region, "city": city, "lat": lat, "lon": lon,
                "precise": True, "asn": 64496 + n % 15, "org": self.ORGS[(n >> 8) % len(self.ORGS)]}

    def status(self, now: float | None = None) -> dict:
        one = {"ready": True, "name": "sample places", "fetching": False, "error": None, "built": None, "ageS": None, "bytes": 0,
               "fetchedS": None}
        return {"ready": True, "detail": "city", "places": one, "networks": dict(one), "own": False, "kept": True, "credit": None}
