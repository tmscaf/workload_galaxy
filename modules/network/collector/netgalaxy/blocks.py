# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Addresses you have chosen to block, and the list the router pulls.

Flow:
    you click Block  ->  an entry here (who, when, why, until when)
    the router's sync script fetches /api/v1/blocklist?token=..&have=<hash it applied>
                     ->  it validates every line again, loads the list into a pfBlockerNG table
                         (blocked in both directions), and reports the hash back on its next fetch
    so each entry knows when it actually took effect on the router.

The app holds no router credentials: the router reads from the app, never the other way round.
Every entry is checked here and again on the router, so a mistake (or a compromised app) cannot
block your own network, the router, private ranges or large parts of the internet.

A whole country can be blocked too. That is one entry here ("country:CN"), and thousands of lines
for the router: every address range registered in that country, taken from a list this module
keeps (galaxy_core.geo.CountryRanges), less anything that is protected. Those lines are handed only
to a router whose sync script says it accepts them, in a part of the list of their own, and the
script there decides whether it allows them at all.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import threading
import time

log = logging.getLogger(__name__)

MAX_ENTRIES = 2000         # the router script refuses more than this too
MIN_PREFIX = 24            # nothing wider than a /24 can be blocked from here
COUNTRY = "country:"       # how a whole-country entry is named: "country:CN"
MAX_COUNTRIES = 25
MAX_COUNTRY_RANGES = 120000    # across every blocked country; the router script refuses more than 150000
COUNTRY_MIN_PREFIX = 8     # a wider range of a country is handed over as /8s
COUNTRY_MARK = "# country "    # the line that starts a country's ranges in the list the router reads
EXPIRY_CHOICES = {"1d": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "never": None}


class BlockError(ValueError):
    pass


def normalise(target: str, *, protected: list[str], allow_non_global: bool = False) -> str:
    """'203.0.113.9' or '203.0.113.0/24' -> canonical text, or BlockError saying why not."""
    text = (target or "").strip()
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError as err:
        raise BlockError(f"'{text}' is not an IP address or range") from err
    if net.version != 4:
        raise BlockError("only IPv4 addresses can be blocked from here")
    if net.prefixlen < MIN_PREFIX:
        raise BlockError(f"{net} is too wide: ranges larger than /{MIN_PREFIX} have to be blocked on the router itself")
    for p in protected:
        try:
            guard = ipaddress.ip_network(p, strict=False)
        except ValueError:
            continue                    # a malformed protect entry is skipped, never a reason to allow
        if guard.version == 4 and net.overlaps(guard):
            raise BlockError(f"{net} overlaps {p}, which is protected (your own network, router or a service it needs)")
    if not allow_non_global and not net.network_address.is_global:
        raise BlockError(f"{net} is a private or reserved address, not an internet one")
    return str(net.network_address) if net.prefixlen == 32 else str(net)


def country_code(target: str) -> str | None:
    """'country:cn' -> 'CN'; None when the target is not a country."""
    text = (target or "").strip()
    if not text.lower().startswith(COUNTRY):
        return None
    cc = text[len(COUNTRY):].strip().upper()
    if len(cc) != 2 or not cc.isalpha() or not cc.isascii():
        raise BlockError(f"'{text}' is not a country: it takes a two-letter country code, like country:CN")
    return cc


class BlockList:
    def __init__(self, data_dir: str = "", protected: list[str] | None = None, allow_non_global: bool = False, ranges=None):
        self.path = os.path.join(data_dir, "blocks.json") if data_dir else ""
        self.protected = protected or []
        self.allow_non_global = allow_non_global
        self.ranges = ranges                    # galaxy_core.geo.CountryRanges (or a stand-in): a country's address ranges
        self._expanded: dict[tuple, list[str]] = {}     # (country, edition of the ranges) -> its lines for the router
        self.entries: dict[str, dict] = {}
        self.history: list[dict] = []           # removals and expiries, newest last (kept short)
        self.router = {"lastFetch": None, "appliedHash": None, "appliedAt": None, "fetchFrom": None, "rejected": None,
                       "countries": False, "skipped": None, "failed": False}
        self._served: dict[str, set[str]] = {}     # hash of a list the router was handed -> what was on it (the last few)
        self._lock = threading.Lock()
        self._load()

    # ------------------------------------------------------------------ persistence
    def _load(self) -> None:
        if not self.path:
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.entries = {e["target"]: e for e in data.get("entries", [])}
            self.history = data.get("history", [])[-200:]
            self.router.update(data.get("router", {}))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError) as err:
            log.warning("block list unreadable (%s); starting empty", err)

    def _save(self) -> None:
        if not self.path:
            return
        payload = json.dumps({"entries": list(self.entries.values()), "history": self.history[-200:], "router": self.router})
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp, self.path)
        except OSError as err:
            log.warning("cannot save block list: %s", err)

    # ------------------------------------------------------------------ changes
    def add(self, target: str, *, reason: str, by: str, expires: str = "7d", finding: str = "", label: str = "",
            now: float | None = None) -> dict:
        now = now or time.time()
        key = normalise(target, protected=self.protected, allow_non_global=self.allow_non_global)
        if expires not in EXPIRY_CHOICES:
            raise BlockError(f"expiry must be one of {', '.join(EXPIRY_CHOICES)}")
        with self._lock:
            self._expire(now)
            if key not in self.entries and len(self.entries) >= MAX_ENTRIES:
                raise BlockError(f"the block list is full ({MAX_ENTRIES} entries); remove some first")
            ttl = EXPIRY_CHOICES[expires]
            entry = {"target": key, "label": (label or "")[:120], "reason": (reason or "")[:300], "finding": finding[:200],
                     "by": by[:60], "at": now, "expiresAt": now + ttl if ttl else None, "appliedAt": None}
            self.entries[key] = entry
            self._save()
            return dict(entry)

    # ------------------------------------------------------------------ whole countries
    def country_lines(self, cc: str) -> list[str]:
        """A country's ranges as the router gets them: nothing protected, nothing private, nothing wider than a /8.
        Raises BlockError when the ranges cannot be had."""
        if self.ranges is None:
            raise BlockError("blocking a country is not available here")
        key = (cc, getattr(self.ranges, "edition", None))
        hit = self._expanded.get(key)
        if hit is not None:
            return hit
        try:
            nets = list(self.ranges.cidrs(cc))
        except OSError as err:
            raise BlockError(f"the address ranges of {cc} cannot be had: {err}") from err
        guards = []
        for p in self.protected:
            try:
                g = ipaddress.ip_network(p, strict=False)
            except ValueError:
                continue
            if g.version == 4:
                guards.append(g)
        out: list[ipaddress.IPv4Network] = []
        for net in nets:
            parts = [net]
            for g in guards:                       # cut every protected address out, keeping the rest of the range
                cut = []
                for part in parts:
                    if not part.overlaps(g):
                        cut.append(part)
                    elif g.prefixlen > part.prefixlen:
                        cut += list(part.address_exclude(g))
                parts = cut
            for part in parts:
                if part.prefixlen < COUNTRY_MIN_PREFIX:
                    out += list(part.subnets(new_prefix=COUNTRY_MIN_PREFIX))
                else:
                    out.append(part)
        if not self.allow_non_global:
            out = [n for n in out if n.network_address.is_global and n.broadcast_address.is_global]
        lines = [str(n.network_address) if n.prefixlen == 32 else str(n) for n in sorted(out)]
        self._expanded = {k: v for k, v in self._expanded.items() if k[1] == key[1]}       # an older edition's lines go
        self._expanded[key] = lines
        return lines

    def describe_country(self, cc: str, home: str = "") -> dict:
        """What blocking this country would mean, for the page to show before anyone confirms it."""
        name = self.ranges.name(cc) if self.ranges is not None else cc
        out = {"country": cc, "name": name, "home": bool(home) and cc == home, "ranges": None, "addresses": None, "error": None,
               "blocked": self.entries.get(COUNTRY + cc)}
        try:
            lines = self.country_lines(cc)
            out.update(ranges=len(lines), addresses=sum(ipaddress.ip_network(x, strict=False).num_addresses for x in lines))
            if not lines:
                out["error"] = f"no address ranges are listed for {name}"
        except BlockError as err:
            out["error"] = str(err)
        return out

    def add_country(self, cc: str, *, reason: str, by: str, expires: str = "7d", home: str = "", now: float | None = None) -> dict:
        now = now or time.time()
        if expires not in EXPIRY_CHOICES:
            raise BlockError(f"expiry must be one of {', '.join(EXPIRY_CHOICES)}")
        info = self.describe_country(cc, home)
        if info["home"]:
            raise BlockError(f"{info['name']} is the country your own internet connection is in: blocking it would cut you off")
        if info["error"]:
            raise BlockError(info["error"])
        key = COUNTRY + cc
        with self._lock:
            self._expire(now)
            others = [e for k, e in self.entries.items() if k.startswith(COUNTRY) and k != key]
            if len(others) >= MAX_COUNTRIES:
                raise BlockError(f"{MAX_COUNTRIES} countries are blocked already; unblock one first")
            if sum(e.get("ranges") or 0 for e in others) + info["ranges"] > MAX_COUNTRY_RANGES:
                raise BlockError(f"{info['name']} has {info['ranges']:,} address ranges, which with the countries already blocked "
                                 f"is more than the {MAX_COUNTRY_RANGES:,} the router is sized for; unblock one first")
            ttl = EXPIRY_CHOICES[expires]
            entry = {"target": key, "country": cc, "label": info["name"], "reason": (reason or "")[:300], "finding": "",
                     "by": by[:60], "at": now, "expiresAt": now + ttl if ttl else None, "appliedAt": None,
                     "ranges": info["ranges"], "addresses": info["addresses"]}
            self.entries[key] = entry
            self._save()
            return dict(entry)

    def remove(self, target: str, *, by: str, now: float | None = None) -> dict:
        now = now or time.time()
        cc = country_code(target)
        try:
            key = COUNTRY + cc if cc else str(ipaddress.ip_network(target.strip(), strict=False))
            key = key[:-3] if key.endswith("/32") else key
        except ValueError as err:
            raise BlockError(f"'{target}' is not an IP address or range") from err
        with self._lock:
            entry = self.entries.pop(key, None)
            if not entry:
                raise BlockError(f"{key} is not on the block list")
            self.history.append({**entry, "removedAt": now, "removedBy": by[:60], "how": "removed"})
            self._save()
            return entry

    def _expire(self, now: float) -> None:
        gone = [k for k, e in self.entries.items() if e.get("expiresAt") and e["expiresAt"] <= now]
        for k in gone:
            self.history.append({**self.entries.pop(k), "removedAt": now, "removedBy": "", "how": "expired"})
        if gone:
            self._save()

    # ------------------------------------------------------------------ what the router reads
    def text(self, now: float | None = None, countries: bool = False) -> tuple[str, str]:
        """-> (list as the router reads it, its hash). One address or range per line; with `countries`, each blocked
        country's ranges follow under a "# country XX" line. Raises BlockError when a country's ranges cannot be had:
        the router is then told to keep what it has, never handed a list with that country missing."""
        now = now or time.time()
        with self._lock:
            self._expire(now)
            targets = sorted((t for t in self.entries if not t.startswith(COUNTRY)), key=lambda t: ipaddress.ip_network(t, strict=False))
            blocked = sorted(t[len(COUNTRY):] for t in self.entries if t.startswith(COUNTRY)) if countries else []
        parts = [t + "\n" for t in targets]
        for cc in blocked:
            parts.append(f"{COUNTRY_MARK}{cc}\n")
            parts += [line + "\n" for line in self.country_lines(cc)]
        body = "".join(parts)
        return body, hashlib.sha256(body.encode()).hexdigest()[:16]

    def _on(self, countries: bool) -> set[str]:
        """What a list handed to the router holds: every address, and the countries when it takes them."""
        return {t for t in self.entries if countries or not t.startswith(COUNTRY)}

    def router_fetch(self, *, have: str | None, rejected: int | None, sender: str, now: float | None = None,
                     saw: str | None = None, countries: bool = False, skipped: int | None = None, failed: bool = False) -> None:
        """Record a fetch by the router.

        `have` is the hash of the list it has loaded, after its own checks. `saw` is the hash of the list as it was
        fetched, which newer sync scripts report too: it names the list exactly even when the router left lines out.
        `countries` says the script accepts whole countries; `skipped` is how many of their ranges it left out,
        and `failed` that its firewall could not load the list at all."""
        now = now or time.time()
        try:
            _body, current = self.text(now, countries)
        except BlockError:
            current = ""
        with self._lock:
            self.router.update(lastFetch=now, fetchFrom=sender, countries=bool(countries), failed=bool(failed))
            if rejected is not None:
                self.router["rejected"] = rejected
            self.router["skipped"] = skipped
            if not countries:                   # a router that does not take countries has none of them loaded
                for k, e in self.entries.items():
                    if k.startswith(COUNTRY):
                        e["appliedAt"] = None
            token = saw or have
            if token and token != self.router.get("appliedHash"):
                self.router.update(appliedHash=token, appliedAt=now)
            # The router reports the list it loaded at its last fetch, which is a minute old. Whatever was on that
            # list is in force, even when more has been added since and the two no longer match as a whole.
            loaded = self._on(countries) if token and token == current else self._served.get(token or "", set())
            for target in loaded:
                e = self.entries.get(target)
                if e is not None and not e.get("appliedAt"):
                    e["appliedAt"] = now
            if current:
                self._served.pop(current, None)
                self._served[current] = self._on(countries)
                while len(self._served) > 30:
                    self._served.pop(next(iter(self._served)))
            self._save()

    # ------------------------------------------------------------------ reading
    def snapshot(self, now: float | None = None) -> dict:
        now = now or time.time()
        with self._lock:
            r = dict(self.router)
        waiting = None
        try:
            _body, current = self.text(now, bool(r.get("countries")))
        except BlockError as err:
            current, waiting = "", str(err)
        with self._lock:
            entries = sorted((dict(e) for e in self.entries.values()), key=lambda e: -e["at"])
        in_sync = bool(r.get("appliedHash")) and r["appliedHash"] == current
        return {"entries": entries, "count": len(entries), "hash": current, "inSync": in_sync,
                "router": {**r, "lastFetchS": round(now - r["lastFetch"]) if r.get("lastFetch") else None},
                "history": list(reversed(self.history[-30:])), "max": MAX_ENTRIES, "minPrefix": MIN_PREFIX,
                "expiryChoices": list(EXPIRY_CHOICES),
                # Whole countries: whether they can be blocked here, and what is holding the list back if anything is.
                "countries": {"available": self.ranges is not None, "max": MAX_COUNTRIES, "waiting": waiting,
                              "blocked": sum(1 for e in entries if e["target"].startswith(COUNTRY))}}

    def lookup(self) -> dict[str, dict]:
        """target -> entry, for marking things on the map. Ranges are matched by the caller."""
        with self._lock:
            return {k: dict(e) for k, e in self.entries.items()}

    def covering(self, ip: str, table: dict[str, dict] | None = None) -> dict | None:
        table = self.lookup() if table is None else table
        if ip in table:
            return table[ip]
        try:
            a = ipaddress.ip_address(ip)
        except ValueError:
            return None
        for k, e in table.items():
            if "/" in k and a in ipaddress.ip_network(k, strict=False):
                return e
        return None
