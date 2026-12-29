# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Synthetic gaming workload. No player records, connection strings or captured queries."""
from dataclasses import dataclass
from math import pi, sin
from functools import lru_cache


@dataclass(frozen=True)
class Table:
    name: str
    mb: int
    rows: int
    reads: int
    writes: int
    p95: int
    fields: str
    indexes: tuple[str, ...]
    query: str
    scanned: int = 1
    returned: int = 1
    growth: int = 0  # MB per day


# Each database is laid out in two rows of three in the schema view.
DATABASES = {
    "Aetherfall": [
        Table("accounts", 680, 360000, 338, 23, 5, "username region created_at", ("username",),
              "SELECT id FROM accounts WHERE username = ?"),
        Table("characters", 2810, 914000, 420, 92, 12, "account_id name level", ("account_id", "name"),
              "SELECT name, level FROM characters WHERE account_id = ?"),
        Table("equipment", 1480, 5100000, 386, 36, 7, "character_id item_id slot", ("character_id, slot", "item_id"),
              "SELECT slot, item_id FROM equipment WHERE character_id = ?"),
        Table("enchantments", 390, 720000, 87, 12, 4, "inventory_id effect power", ("inventory_id",),
              "SELECT effect FROM enchantments WHERE inventory_id = ?"),
        Table("inventory", 6240, 18200000, 622, 135, 840, "character_id item_id storage", ("item_id",),
              "SELECT item_id FROM inventory WHERE character_id = ? AND storage = ?", 84000, 32),
        Table("items", 280, 163000, 301, 4, 2, "name rarity value", ("name",),
              "SELECT name, rarity FROM items WHERE id = ?"),
    ],
    "Realm": [
        Table("players", 1830, 982000, 312, 32, 6, "handle region created_at", ("handle",),
              "SELECT id FROM players WHERE handle = ?"),
        Table("auctions", 4950, 8210000, 212, 90, 18, "seller_id price expires_at", ("seller_id", "expires_at"),
              "UPDATE auctions SET price = ? WHERE id = ?"),
        Table("bids", 2290, 9650000, 190, 83, 28, "auction_id amount created_at", ("auction_id",),
              "SELECT MAX(amount) FROM bids WHERE auction_id = ?"),
        Table("mail", 8620, 6340000, 175, 72, 9, "player_id subject sent_at", ("player_id",),
              "SELECT subject FROM mail WHERE player_id = ?", growth=620),
        Table("guilds", 96, 42800, 69, 7, 3, "leader_id name rank", ("name",),
              "SELECT rank FROM guilds WHERE name = ?"),
        Table("members", 820, 614000, 134, 21, 13, "guild_id joined_at role", ("guild_id",),
              "SELECT role FROM members WHERE guild_id = ?"),
    ],
    "Telemetry": [
        Table("sessions", 3840, 8600000, 240, 117, 8, "region started_at device", ("region", "started_at"),
              "SELECT COUNT(*) FROM sessions WHERE started_at > ?"),
        Table("events", 14800, 74700000, 190, 674, 36, "session_id kind created_at", ("session_id",),
              "SELECT kind FROM events WHERE session_id = ?", growth=1850),
        Table("errors", 620, 893000, 43, 16, 8, "event_id code message", ("event_id",),
              "SELECT code FROM errors WHERE event_id = ?"),
        Table("latency", 2230, 11000000, 96, 256, 117, "session_id region duration", ("session_id",),
              "SELECT AVG(duration) FROM latency WHERE region = ?", 18900, 1),
        Table("matches", 4180, 3930000, 125, 55, 24, "session_id region score", ("session_id",),
              "SELECT score FROM matches WHERE session_id = ?"),
        Table("replays", 9320, 1710000, 52, 32, 12, "match_id path duration", ("match_id",),
              "SELECT path FROM replays WHERE match_id = ?"),
    ],
}

# Source column, target primary key. Observed joins and hypotheses stay distinct from constraints.
LINKS = {
    "Aetherfall": [
        ("characters.account_id", "accounts", "foreign"),
        ("equipment.character_id", "characters", "foreign"),
        ("equipment.item_id", "items", "foreign"),
        ("inventory.character_id", "characters", "observed"),
        ("inventory.item_id", "items", "foreign"),
        ("enchantments.inventory_id", "inventory", "foreign"),
    ],
    "Realm": [
        ("auctions.seller_id", "players", "observed"),
        ("bids.auction_id", "auctions", "observed"),
        ("mail.player_id", "players", "observed"),
        ("guilds.leader_id", "players", "inferred"),
        ("members.guild_id", "guilds", "observed"),
    ],
    "Telemetry": [
        ("events.session_id", "sessions", "observed"),
        ("errors.event_id", "events", "inferred"),
        ("latency.session_id", "sessions", "observed"),
        ("matches.session_id", "sessions", "observed"),
        ("replays.match_id", "matches", "inferred"),
    ],
}


# A five-minute demonstration, one minute per phase. UTC ticks make past samples
# reproducible across clients and restarts. No wall clock, database or random state here.
SECONDS = 5
PHASE_TICKS = 12
PHASES = (
    ("login", "Mass login", "Aetherfall"),
    ("auction", "Auction surge", "Realm"),
    ("inventory", "Inventory lock", "Aetherfall"),
    ("save", "World save", "Telemetry"),
    ("normal", "Normal traffic", "Aetherfall"),
)
CYCLE = PHASE_TICKS * len(PHASES)

# Pairs of peak read and write multipliers, plus additional p95 latency in ms.
LOAD = {
    "login": {"accounts": (30, 12, 35), "characters": (14, 3, 29), "equipment": (6, 1, 7),
              "sessions": (4, 10, 11)},
    "auction": {"auctions": (9, 13, 710), "bids": (18, 21, 495), "players": (5, 1, 11)},
    "inventory": {"inventory": (2, .18, 1470), "characters": (1, .25, 910),
                  "equipment": (1, .4, 195)},
    "save": {"events": (1, 14, 930), "matches": (1, 23, 440), "replays": (1, 35, 570),
             "characters": (1, 16, 310), "inventory": (1, 12, 280)},
    "normal": {},
}


# Fraction of operations on a source table that use the modeled join. A foreign
# key alone supplies no evidence of traffic, and inferred links carry no flow.
JOIN_SHARE = {
    "characters.account_id": .82, "equipment.character_id": .74,
    "inventory.character_id": .62, "inventory.item_id": .48,
    "auctions.seller_id": .56, "bids.auction_id": .91, "mail.player_id": .44,
    "members.guild_id": .28, "events.session_id": .42, "latency.session_id": .35,
    "matches.session_id": .57,
}


def phase(tick):
    return PHASES[tick % CYCLE // PHASE_TICKS]


def intensity(tick):
    return sin((tick % PHASE_TICKS + .5) * pi / PHASE_TICKS)


@lru_cache(maxsize=32768)
def metrics(table, tick):
    """Reads/s, writes/s, p95. The save is I/O pressure without a lock queue."""
    name = table.name
    skew = sum(map(ord, name)) * .13
    pulse = 1 + .16 * sin(tick / 5) + .11 * sin(tick * 1.7) + .09 * sin(tick / 2 + skew)
    fluctuation = 1 + .23 * sin(tick / 3 + skew) + .16 * sin(tick * 2)
    reads, writes, delay = LOAD[phase(tick)[0]].get(name, (1, 1, 0))
    factor = intensity(tick)
    return (round(table.reads * pulse * (1 + (reads - 1) * factor)),
            round(table.writes * fluctuation * (1 + (writes - 1) * factor)),
            round(table.p95 * pulse + delay * factor))


def series(table, tick):
    return [list(metrics(table, t)[:2]) for t in range(tick - 59, tick + 1)]


def lock_snapshot(tick, titan=False):
    """The requested resource is the table on which the waiter is queued.
    An intermediate transaction holds a second lock while waiting for the root.
    The wait graph is independent of declared foreign keys and join estimates.
    """
    event, _, db = phase(tick)
    if titan:
        db = "Titan"
    if event == "inventory":
        first, second, root = "inventory", "characters", 7310
        owner, sql = "Inventory transfer", "UPDATE inventory SET storage = ? WHERE id = ?"
        middle, other = "Equip item", "Character save"
    elif event == "auction":
        first, second, root = "auctions", "bids", 4820
        owner, sql = "Auction settlement", "UPDATE auctions SET price = ? WHERE id = ?"
        middle, other = "Place bid", "Cancel bid"
    else:
        return []
    count = max(2, round(intensity(tick) * (14 if event == "auction" else 22)))
    age = 1000 + tick % PHASE_TICKS * 5000
    tx = [dict(id=root, owner=owner, query=sql, heldMs=age, table=f"{db}.{first}", waitsFor=None)]
    for i in range(1, count + 1):
        downstream = i % 2 == 0
        resource = second if downstream else first
        tx.append(dict(id=root+i, owner=other if downstream else middle,
                       query=f"SELECT id FROM {resource} WHERE id = ? FOR UPDATE",
                       table=f"{db}.{resource}", waitsFor=root + int(downstream),
                       waitMs=round(age * .85 * (1 - i / (count + 1)))))
    return tx


def timeline(end, minutes, titan=False):
    """Decimate longer windows to keep payloads small. Each point is one exact sample."""
    ticks = minutes * 60 // SECONDS
    step = max(1, ticks // 240)
    tables = TITAN_TABLES if titan else [table for group in DATABASES.values() for table in group]
    points = []
    for tick in range(end - ticks, end + 1, step):
        ops = sum(sum(metrics(table, tick)[:2]) for table in tables)
        points.append([tick, ops, max(0, len(lock_snapshot(tick, titan)) - 1)])
    jumps = []
    for i, (key, label, db) in enumerate(PHASES):
        peak = i * PHASE_TICKS + PHASE_TICKS // 2
        jumps.append(dict(key=key, label=label, db="Titan" if titan else db, tick=end - (end - peak) % CYCLE))
    return dict(points=points, jumps=jumps, seconds=SECONDS)


# Titan combines the existing incident tables with 82 related workloads. Each
# entry gives a table and, for new tables, its parent and a representative field.
TITAN_GROUPS = {
    "Identity": """
        accounts profiles:accounts:bio avatars:profiles:skin badges:profiles:earned_at
        logins:accounts:region devices:logins:platform tokens:devices:expires_at
        bans:accounts:reason reports:bans:status appeals:bans:message""",
    "Heroes": """
        characters inventory enchantments equipment items skins:items:color
        talents:characters:rank perks:talents:level mounts:characters:speed pets:characters:name""",
    "Market": """
        players auctions bids payouts:bids:amount refunds:payouts:amount
        offers:players:price listings:offers:quantity sales:listings:total fees:sales:amount mail""",
    "Social": """
        guilds members roles:members:title invites:guilds:sent_at alliances:guilds:since
        channels:guilds:name messages:channels:body reactions:messages:emoji friends:players:since blocks:players:reason""",
    "Telemetry": """
        sessions events errors latency matches replays frames:replays:tick
        samples:sessions:fps crashes:sessions:reason dumps:crashes:size_bytes""",
    "Combat": """
        arenas:matches:mode rounds:arenas:duration teams:rounds:score squads:teams:rank
        kills:rounds:points assists:kills:damage duels:characters:result hits:duels:damage
        spells:hits:cost effects:spells:duration""",
    "World": """
        realms:accounts:name zones:realms:biome cells:zones:terrain spawns:cells:timer
        mobs:spawns:level loot:mobs:rarity raids:zones:tier bosses:raids:health
        phases:bosses:sequence portals:zones:target""",
    "Quests": """
        quests:zones:title stages:quests:position objectives:stages:target
        progress:objectives:count rewards:quests:amount chests:rewards:rarity
        stories:quests:title chapters:stories:title scenes:chapters:script lines:scenes:dialogue""",
    "Crafting": """
        recipes:items:name materials:recipes:quantity costs:materials:price
        stations:recipes:level jobs:stations:status outputs:jobs:amount
        tools:items:durability repairs:tools:cost runes:items:power sockets:runes:slot""",
    "Economy": """
        wallets:players:balance ledger:wallets:amount deposits:ledger:amount
        trades:wallets:status swaps:trades:rate shops:players:name orders:shops:total
        invoices:orders:status payments:invoices:amount disputes:payments:reason""",
}


def titan_schema():
    base = {table.name: table for tables in DATABASES.values() for table in tables}
    tables, areas = [], {}
    links = [link for group in LINKS.values() for link in group]
    for area, entries in TITAN_GROUPS.items():
        for entry in entries.split():
            name, *fields = entry.split(":")
            areas[name] = area
            if not fields:
                tables.append(base[name])
                continue
            parent, value = fields
            key = parent.removesuffix("s") + "_id"
            seed = sum((i + 1) * ord(c) for i, c in enumerate(name))
            rows = 5000 + (seed * 7919) % 4000000
            tables.append(Table(name, 8 + rows // 2900, rows, 5 + seed % 310,
                                1 + seed % 83, 2 + seed % 46, f"{key} {value} updated_at", (key,),
                                f"SELECT {value} FROM {name} WHERE {key} = ?"))
            links.append((f"{name}.{key}", parent, "foreign"))
    return tables, links, areas


TITAN_TABLES, TITAN_LINKS, TITAN_AREAS = titan_schema()
