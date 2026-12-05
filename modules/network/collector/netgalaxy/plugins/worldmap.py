# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""The world map: where on Earth the other end of your network's traffic is.

Five kinds of traffic, each a layer on the map:

    blockedIn    what the firewall turned away on its way in (the router's firewall log)
    inbound      who is connected through your port forwards right now (ntopng's flows)
    outbound     where your devices are talking to right now (ntopng's flows)
    blockedOut   what the firewall stopped on its way out (the firewall log)
    vpn          where VPN connections come from, and who knocked on the VPN port without getting in

The two firewall layers can look back 15 minutes, an hour or a day; the others are what is
happening now. Nothing new is collected for this: it places what the module already reads.

Each address is looked up in a database on this machine (galaxy_core.geo). No address is sent
anywhere. The database is the one thing fetched from the internet, once a month.

The plugin only reads. Blocking an address from the map goes the way every block does: through
the module's block list, which the router pulls.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter

from fastapi import HTTPException

from galaxy_core.geo import GeoDb, SampleGeo
from galaxy_core.plugins import Plugin
from galaxy_core.settings import Field

from ..util import ago

log = logging.getLogger(__name__)

WINDOWS = [("15m", 900, "15 minutes"), ("1h", 3600, "hour"), ("24h", 86400, "24 hours")]
DEFAULT_WINDOW = "1h"
LAYERS = [    # id, title, which way the traffic goes, looks back in time, weighed by data rate (else by count)
    ("blockedIn", "Turned away by the firewall", "in", True, False),
    ("inbound", "Coming in through your port forwards", "in", False, True),
    ("outbound", "Where your devices are talking to", "out", False, True),
    ("blockedOut", "Stopped on the way out", "out", True, False),
    ("vpn", "VPN connections and knocks", "in", False, False),
]
MAX_POINTS = 300                # places drawn per layer; the rest are counted
MAX_ADDRESSES = 6               # addresses listed per place
CACHE_SECONDS = 5.0
SETTINGS = "Settings > Network > Plugin: World map"
SAMPLE_HOME = (44.98, -93.27)   # where the sample network pretends to be


def parse_home(text: str) -> tuple[tuple[float, float] | None, str]:
    """'51.5, -0.12' -> ((51.5, -0.12), ''); anything else -> (None, why)."""
    text = (text or "").strip()
    if not text:
        return None, ""
    parts = [p for p in text.replace(";", ",").replace(" ", ",").split(",") if p]
    try:
        lat, lon = (float(p) for p in parts)
    except ValueError:
        return None, "it must be a latitude and a longitude, for example 51.5, -0.12"
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, "the latitude must be between -90 and 90 and the longitude between -180 and 180"
    return (lat, lon), ""


def _item(ip: str) -> dict:
    return {"ip": ip, "count": 0, "bps": 0.0, "knownBad": False, "ports": Counter(), "names": Counter(), "devices": set(),
            "what": "", "last": None}


class WorldMap(Plugin):
    id = "worldmap"
    title = "World map"
    summary = ("Shows on a map of the world where blocked connection attempts come from, where your devices are talking to, who "
               "is using your port forwards and where VPN connections come from. Addresses are looked up in a database kept "
               "here; the database is fetched from db-ip.com once a month.")
    tab = {"title": "World map", "hint": "Where on Earth your network's traffic comes from and goes to: what the firewall turned "
                                         "away, what your devices are talking to, port forwards and the VPN"}
    fields = [
        Field("worldmap_home", label="Where home is",
              help="A latitude and a longitude, for example 51.5, -0.12. Empty: placed from your public internet address, "
                   "which is usually right to the nearest city."),
        Field("worldmap_detail", default="city", choices=("city", "country"), label="Detail",
              help="city places each address in its city: a 60 MB download each month, about 125 MB in the data folder. "
                   "country only knows the country: a 4 MB download."),
        Field("worldmap_database", label="Your own places database", advanced=True,
              help="The file path or web address of another database in MMDB format (MaxMind's GeoLite2-City is one). "
                   "Empty: DB-IP's free database."),
    ]

    def __init__(self, settings, ctx, geo=None):
        super().__init__(settings, ctx)
        self.sample = ctx.mode == "sample"
        self.home, self.home_error = parse_home(settings.home)
        if geo is not None:
            self.geo = geo
        elif self.sample:
            self.geo = SampleGeo()
        else:
            self.geo = GeoDb(ctx.data_dir, detail=settings.detail, source=settings.database)
        self._public = ""                     # the public address last seen, to place home from
        self._cache: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def start(self) -> None:
        if not self.sample:
            self.geo.start()

    def stop(self) -> None:
        self.geo.stop()

    # ------------------------------------------------------------------ what the module knows
    def _net(self):
        return getattr(self.ctx, "net", None)

    def _names(self) -> dict[str, str]:
        """Address -> the name of the device holding it."""
        graph = self.ctx.graph() or {}
        return {n["device"]["ip"]: n["name"] for n in graph.get("nodes", [])
                if n.get("kind") == "workload" and (n.get("device") or {}).get("ip")}

    def _firewall(self, seconds: float, now: float, names: dict) -> tuple[dict, dict]:
        """-> (blocked on the way in by source, blocked on the way out by destination)."""
        net, events = self._net(), getattr(self.ctx, "events", None)
        into, out = {}, {}
        if net is None or events is None:
            return into, out
        wan, bad = set(net.wan_interfaces), set(net.blocklist_trackers)
        targets = Counter()
        for r in events().blocked(seconds, now):
            src_lan, dst_lan = net.is_lan(r["src"]), net.is_lan(r["dst"])
            if not src_lan and (not wan or r["iface"] in wan):
                it = into.setdefault(r["src"], _item(r["src"]))
                targets[r["dst"]] += r["count"]
            elif src_lan and not dst_lan:
                it = out.setdefault(r["dst"], _item(r["dst"]))
                it["devices"].add(names.get(r["src"], r["src"]))
            else:
                continue
            it["count"] += r["count"]
            it["knownBad"] |= r["tracker"] in bad
            it["ports"].update(r["ports"])
            it["last"] = max(it["last"] or 0, r["last"])
        if targets and not net.public_address:
            self._public = targets.most_common(1)[0][0]       # what the internet was knocking on is your public address
        return into, out

    def _flows(self, names: dict) -> tuple[dict, dict]:
        """-> (who is connected through port forwards by source, what your devices talk to by destination)."""
        net, flows = self._net(), getattr(self.ctx, "flows", None)
        into, out = {}, {}
        if net is None or flows is None:
            return into, out
        sinkhole = set(net.sinkhole_ips)
        for f in flows():
            c, sv = f.get("client") or {}, f.get("server") or {}
            cip, sip = c.get("ip", ""), sv.get("ip", "")
            c_in, s_in = net.is_lan(cip) or net.is_vpn(cip), net.is_lan(sip) or net.is_vpn(sip)
            proto = f.get("protocol") or {}
            if c_in and not s_in and sip and sip not in sinkhole:
                it = out.setdefault(sip, _item(sip))
                it["devices"].add(names.get(cip, cip))
                it["knownBad"] |= bool(sv.get("is_blacklisted"))
                name = sv.get("name") or ""
                if name and name != sip:
                    it["names"][name] += 1
                app = (proto.get("l7") or "").split(".", 1)
                if len(app) == 2:
                    it["names"][app[1]] += 2                  # the service's own name reads better than a host name
            elif s_in and not c_in and cip:
                it = into.setdefault(cip, _item(cip))
                it["devices"].add(names.get(sip, sip))
                it["knownBad"] |= bool(c.get("is_blacklisted"))
                if sv.get("port"):
                    it["ports"][f"{sv['port']}/{(proto.get('l4') or '').lower()}"] += 1
            else:
                continue
            it["count"] += 1
            it["bps"] += ((f.get("thpt") or {}).get("bps") or 0.0) / 8.0
        return into, out

    def _vpn(self, now: float) -> dict:
        vpn = getattr(self.ctx, "vpn", None)
        out: dict[str, dict] = {}
        if vpn is None:
            return out
        snap = vpn() or {}
        for k in snap.get("probeSources") or []:
            it = out.setdefault(k["ip"], _item(k["ip"]))
            it.update(count=it["count"] + k.get("count", 0), what="knocked without your VPN key")
        for e in snap.get("events") or []:
            if e.get("kind") == "failed" and e.get("real") and now - e.get("at", now) < 86400:
                it = out.setdefault(e["real"], _item(e["real"]))
                it.update(count=it["count"] + 1, what="failed login", last=max(it["last"] or 0, e["at"]))
                if e.get("user"):
                    it["names"][e["user"]] += 1
        for s in snap.get("sessions") or []:
            if not s.get("real"):
                continue
            it = out.setdefault(s["real"], _item(s["real"]))
            it.update(count=it["count"] + 1, what="connected", bps=it["bps"] + (s.get("inBps", 0) + s.get("outBps", 0)) / 8.0)
            it["names"][" · ".join(x for x in (s.get("user") or s.get("cert"), s.get("platform")) if x) or "VPN client"] += 1
        return out

    # ------------------------------------------------------------------ placing
    def _layer(self, lid: str, title: str, way: str, history: bool, by_rate: bool, items: dict, now: float) -> dict:
        places: dict[tuple, dict] = {}
        countries: dict[str, dict] = {}
        unplaced = 0
        weigh = (lambda x: (x["bps"], x["count"])) if by_rate else (lambda x: (x["count"], x["bps"]))
        for it in items.values():
            g = self.geo.lookup(it["ip"])
            if not g:
                unplaced += 1
                continue
            p = places.setdefault((round(g["lat"], 1), round(g["lon"], 1)), {
                "lat": g["lat"], "lon": g["lon"], "precise": g["precise"], "cc": g["cc"], "country": g["country"],
                "region": g["region"], "city": g["city"], "count": 0, "bps": 0.0, "addresses": 0, "knownBad": 0, "_items": []})
            c = countries.setdefault(g["cc"], {"cc": g["cc"], "name": g["country"], "count": 0, "bps": 0.0, "addresses": 0,
                                               "knownBad": 0})
            for agg in (p, c):
                agg["count"] += it["count"]
                agg["bps"] += it["bps"]
                agg["addresses"] += 1
                agg["knownBad"] += 1 if it["knownBad"] else 0
            p["_items"].append((it, g))
        ranked = sorted(places.values(), key=weigh, reverse=True)
        points = []
        for p in ranked[:MAX_POINTS]:
            members = sorted(p.pop("_items"), key=lambda m: (m[0]["knownBad"], *weigh(m[0])), reverse=True)
            p["bps"] = round(p["bps"], 1)
            p["top"] = [{
                "ip": it["ip"], "count": it["count"], "bps": round(it["bps"], 1), "knownBad": it["knownBad"],
                "org": g.get("org") or "", "asn": g.get("asn"), "ports": [x for x, _ in it["ports"].most_common(6)],
                "names": [x for x, _ in it["names"].most_common(3)], "devices": sorted(it["devices"])[:4], "what": it["what"],
                "lastS": round(now - it["last"]) if it["last"] else None,
                # A named service (a CDN, a cloud) shares its addresses with others; blocking one address of it is not offered.
                "blockable": lid != "outbound" or it["knownBad"] or not it["names"],
            } for it, g in members[:MAX_ADDRESSES]]
            points.append(p)
        for p in ranked[MAX_POINTS:]:
            p.pop("_items")
        for c in countries.values():
            c["bps"] = round(c["bps"], 1)
        return {"id": lid, "title": title, "way": way, "history": history, "byRate": by_rate,
                "total": sum(it["count"] for it in items.values()), "bps": round(sum(it["bps"] for it in items.values()), 1),
                "addresses": len(items), "knownBad": sum(1 for it in items.values() if it["knownBad"]),
                "unplaced": unplaced, "points": points, "more": max(0, len(ranked) - MAX_POINTS),
                "countries": sorted(countries.values(), key=weigh, reverse=True)}

    def _home(self) -> tuple[dict | None, str]:
        if self.home:
            return {"lat": self.home[0], "lon": self.home[1], "from": "settings", "near": "", "cc": ""}, ""
        if self.sample:
            return {"lat": SAMPLE_HOME[0], "lon": SAMPLE_HOME[1], "from": "sample", "near": "a made-up place", "cc": "US"}, ""
        net = self._net()
        ip = (net.public_address if net else "") or self._public
        if not ip:
            return None, "your public internet address is not known yet"
        g = self.geo.lookup(ip)
        if not g:
            return None, "your public internet address is not in the places database" if self.geo.ready else ""
        near = ", ".join(x for x in (g["city"], g["country"]) if x)
        return {"lat": g["lat"], "lon": g["lon"], "from": "address", "near": near, "cc": g["cc"]}, ""

    def map(self, window: str = DEFAULT_WINDOW, now: float | None = None) -> dict:
        """Everything the page draws for one look back in time."""
        window = window if any(w[0] == window for w in WINDOWS) else DEFAULT_WINDOW
        now = now or time.time()
        with self._lock:
            hit = self._cache.get(window)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
        seconds = next(w[1] for w in WINDOWS if w[0] == window)
        names = self._names()
        blocked_in, blocked_out = self._firewall(seconds, now, names)
        inbound, outbound = self._flows(names)
        data = {"blockedIn": blocked_in, "inbound": inbound, "outbound": outbound, "blockedOut": blocked_out, "vpn": self._vpn(now)}
        home, home_why = self._home()
        events = getattr(self.ctx, "events", None)
        first = events().first_at if events is not None else 0
        out = {"mode": self.ctx.mode, "window": window, "windows": [{"id": w[0], "title": w[2]} for w in WINDOWS],
               "at": round(now), "ready": self.geo.ready, "database": self.geo.status(now),
               "home": home, "homeWhy": self.home_error or home_why,
               # How far back the firewall's history really goes: it is kept in memory and starts with the module.
               "historyS": round(now - first) if first else None,
               "layers": [self._layer(lid, title, way, history, by_rate, data[lid], now)
                          for lid, title, way, history, by_rate in LAYERS],
               "settings": SETTINGS}
        with self._lock:
            self._cache[window] = (now, out)
        return out

    def snapshot(self) -> dict:
        return self.map(DEFAULT_WINDOW)

    def routes(self, router, ctx) -> None:
        @router.get("/map")
        def world(window: str = DEFAULT_WINDOW):
            """The map for another look back in time: 15m, 1h or 24h."""
            if not any(w[0] == window for w in WINDOWS):
                raise HTTPException(400, detail="window must be one of " + ", ".join(w[0] for w in WINDOWS))
            return {"id": self.id, "title": self.title, **self.map(window)}

    def source(self) -> dict:
        st = self.geo.status()
        return {"enabled": True, "ready": st["ready"], "detail": st["detail"], "database": st["places"]["name"],
                "error": st["places"]["error"] or st["networks"]["error"]}

    # ------------------------------------------------------------------ findings
    def diagnose(self, d, now: float | None = None) -> None:
        now = now or time.time()
        st = self.geo.status(now)
        for role, what in (("places", "places"), ("networks", "network owners")):
            f = st[role]
            if not f["error"]:
                continue
            never = not f["ready"]
            if role == "networks" and never and not st["ready"]:
                continue                                       # one finding for a download that cannot work at all
            d.add("platform", f"worldmap-database:{role}",
                  f"The world map's database of {what} {'could not be fetched' if never else 'could not be refreshed'}",
                  severity="warning" if never and role == "places" else "info", detail=f"{f['error']}.",
                  cause=("This module cannot reach the internet, the database's address is wrong, or there is not enough room "
                         "in the data folder." if never else
                         f"The publisher's site is down or unreachable. The copy from {ago(f['fetchedS'])} ago is still in use."),
                  fix=(f"Check that the module can reach db-ip.com, or give your own database under {SETTINGS}. "
                       "City detail needs about 300 MB free in the data folder while a new copy is fetched; country detail needs 20 MB."
                       if never else "Nothing to do unless it keeps failing; it is tried again every 6 hours."))
        if self.home_error:
            d.add("platform", "worldmap-home", "The world map cannot read where home is", severity="info",
                  detail=f"\"{self.settings.home}\": {self.home_error}.", cause="What was typed is not a pair of coordinates.",
                  fix=f"Correct it under {SETTINGS}, or clear it to place home from your public internet address.")
