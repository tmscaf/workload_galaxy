#!/usr/bin/env python3
# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

"""Rebuild the world outline the Network module's world map draws, and the country table beside it.

Both come from Natural Earth (naturalearthdata.com), which is in the public domain. Download the
two files it reads from the natural-earth-vector repository's geojson folder, then:

    python3 tools/build-world-outline.py ne_110m_admin_0_countries.geojson ne_50m_admin_0_countries.geojson

It writes:
    modules/network/web/data/world-110m.json    country outlines at 1:110m, coordinates in tenths of a degree
    core/py/galaxy_core/countries.py            ISO code -> (name, latitude, longitude) of a point inside the country

The outlines leave out Antarctica (nothing is drawn that far south). The table is taken from the
finer 1:50m list so that small countries the outline is too coarse to show still have a place.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCALE = 10


def code(p: dict) -> str:
    for key in ("ISO_A2", "ISO_A2_EH"):
        v = p.get(key) or ""
        if len(v) == 2 and v.isalpha():
            return v.upper()
    return ""


def rings(geometry: dict) -> list[list[int]]:
    polys = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    out = []
    for poly in polys:
        ring = poly[0]                                  # the outer edge; lakes inside a country are not drawn
        flat, last = [], None
        for lon, lat in ring:
            pt = (round(lon * SCALE), round(lat * SCALE))
            if pt != last:
                flat += pt
                last = pt
        if len(flat) >= 8:
            out.append(flat)
    return out


def main(coarse: str, fine: str) -> None:
    with open(coarse, encoding="utf-8") as fh:
        features = json.load(fh)["features"]
    countries = []
    for f in sorted(features, key=lambda f: f["properties"]["NAME_LONG"]):
        p = f["properties"]
        if p.get("ISO_A2") == "AQ" or p.get("NAME") == "Antarctica":
            continue
        countries.append({"id": code(p), "name": p["NAME_LONG"], "rings": rings(f["geometry"])})
    web = os.path.join(ROOT, "modules", "network", "web", "data", "world-110m.json")
    os.makedirs(os.path.dirname(web), exist_ok=True)
    with open(web, "w", encoding="utf-8") as fh:
        json.dump({"source": "Natural Earth 1:110m Admin 0 Countries (public domain, naturalearthdata.com)", "scale": SCALE,
                   "countries": countries}, fh, separators=(",", ":"), ensure_ascii=False)
        fh.write("\n")
    print(f"{web}: {len(countries)} countries, {sum(len(r) for c in countries for r in c['rings']) // 2} points")

    with open(fine, encoding="utf-8") as fh:
        features = json.load(fh)["features"]
    table = {}
    for f in features:
        p = f["properties"]
        cc = code(p)
        if cc and cc not in table and p.get("LABEL_Y") is not None:
            table[cc] = (p["NAME_LONG"], round(p["LABEL_Y"], 2), round(p["LABEL_X"], 2))
    py = os.path.join(ROOT, "core", "py", "galaxy_core", "countries.py")
    with open(py, "w", encoding="utf-8") as fh:
        fh.write("# Copyright (C) 2026 Troy Scafuro\n# SPDX-License-Identifier: AGPL-3.0-only\n\n")
        fh.write('"""Countries by ISO code: a name, and the latitude and longitude of a point inside each.\n\n'
                 "Written by tools/build-world-outline.py from Natural Earth's 1:50m country list (public domain).\n"
                 'Used to place an address on a map when only its country is known.\n"""\n\n')
        fh.write("COUNTRIES = {\n")
        for cc in sorted(table):
            name, lat, lon = table[cc]
            fh.write(f"    {cc!r}: ({name!r}, {lat}, {lon}),\n".replace("'", '"') if "'" not in name
                     else f'    "{cc}": ({json.dumps(name, ensure_ascii=False)}, {lat}, {lon}),\n')
        fh.write("}\n")
    print(f"{py}: {len(table)} countries")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
