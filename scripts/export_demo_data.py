"""Build compact static demo data: OSM walk graph + FortyGuard heat tiles.

Run from the repo root:
    python scripts/export_demo_data.py
"""
from __future__ import annotations

import gzip
import json
import math
import sys
from pathlib import Path

import httpx
import numpy as np
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parent.parent
HEAT_CACHE = ROOT / "backend" / "cache" / "heat"
OUT_DIR = ROOT / "frontend" / "data"

BBOX = (-74.02, 40.70, -73.93, 40.80)  # min_lon, min_lat, max_lon, max_lat
DATES = ["2024-07-08", "2026-07-08", "2026-08-25", "2026-08-28", "2026-08-30"]
# sha1(f"{tuple(round(v,4) for v in BBOX)}|{date}|3")
HEAT_FILES = {
    "2024-07-08": "7f64ae5184fa476241c993cbafe3bc1fa020e27d.json",
    "2026-07-08": "2d4d136be25761a54133771bed8b198b8accca70.json",
    "2026-08-25": "e6143f5cd1a4113b94c96a7faf2557e0ae92dcd4.json",
    "2026-08-28": "da800de22aa829237742aedf348a746356b6882b.json",
    "2026-08-30": "2077064f564dc2d5af9ba228619550e7689252b5.json",
}

TILE_CACHE = ROOT / "backend" / "cache" / "osm_tiles"
OVERPASS_URLS = [
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
]
HEADERS = {
    "User-Agent": "CoolRoute/1.0 (FortyGuard hackathon demo export)",
    "Accept": "application/json",
}


def haversine_m(lon1, lat1, lon2, lat2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def overpass_query(south, west, north, east):
    # Walkable OSM ways. Exclude cars-only limited-access roads.
    return f"""
[out:json][timeout:120];
(
  way["highway"]["highway"!~"^(motorway|motorway_link|trunk|trunk_link|bus_guideway|escape|raceway|proposed|construction)$"]
     ["foot"!="no"]["access"!="private"]
     ({south},{west},{north},{east});
);
(._;>;);
out;
""".strip()


def _post_overpass(url, q):
    with httpx.Client(timeout=httpx.Timeout(150.0, connect=30.0), headers=HEADERS) as client:
        r = client.post(url, data={"data": q})
        if r.status_code == 200:
            return r.json()
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:180]}")


def fetch_osm_bbox(south, west, north, east):
    TILE_CACHE.mkdir(parents=True, exist_ok=True)
    cache_path = TILE_CACHE / f"{south:.3f}_{west:.3f}_{north:.3f}_{east:.3f}.json"
    if cache_path.exists():
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        n = len(data.get("elements", []))
        print(f"  cache hit {cache_path.name} ({n} elements)", flush=True)
        if n > 0:
            return data
    q = overpass_query(south, west, north, east)
    last_err = None
    for url in OVERPASS_URLS:
        print(f"  Overpass {url} ({south:.3f},{west:.3f},{north:.3f},{east:.3f})", flush=True)
        try:
            data = _post_overpass(url, q)
            n = len(data.get("elements", []))
            if n == 0:
                print("    empty result, trying next mirror", flush=True)
                continue
            cache_path.write_text(json.dumps(data), encoding="utf-8")
            return data
        except Exception as exc:
            last_err = f"{url}: {exc}"
            print("    failed:", last_err, flush=True)
    raise RuntimeError(f"Overpass failed: {last_err}")


def fetch_osm():
    min_lon, min_lat, max_lon, max_lat = BBOX
    mid_lon = (min_lon + max_lon) / 2
    mid_lat = (min_lat + max_lat) / 2
    tiles = [
        (min_lat, min_lon, mid_lat, mid_lon),
        (min_lat, mid_lon, mid_lat, max_lon),
        (mid_lat, min_lon, max_lat, mid_lon),
        (mid_lat, mid_lon, max_lat, max_lon),
    ]
    print("Querying Overpass in 4 tiles ...", flush=True)
    merged = {"elements": []}
    seen = set()
    for south, west, north, east in tiles:
        data = fetch_osm_bbox(south, west, north, east)
        for el in data.get("elements", []):
            key = (el["type"], el["id"])
            if key in seen:
                continue
            seen.add(key)
            merged["elements"].append(el)
        print(f"  cumulative unique elements: {len(merged['elements'])}", flush=True)
    return merged


def build_graph(osm):
    nodes_raw = {}
    for el in osm["elements"]:
        if el["type"] == "node":
            nodes_raw[el["id"]] = (el["lon"], el["lat"])

    used = {}
    edges = []  # (u_osm, v_osm, length)
    min_lon, min_lat, max_lon, max_lat = BBOX
    pad = 0.002

    def in_pad(lon, lat):
        return (min_lon - pad) <= lon <= (max_lon + pad) and (min_lat - pad) <= lat <= (max_lat + pad)

    for el in osm["elements"]:
        if el["type"] != "way":
            continue
        refs = [n for n in el.get("nodes", []) if n in nodes_raw]
        oneway = el.get("tags", {}).get("oneway")
        # Walking is bidirectional even on oneway streets, except explicit foot=no already filtered.
        for a, b in zip(refs, refs[1:]):
            lon1, lat1 = nodes_raw[a]
            lon2, lat2 = nodes_raw[b]
            if not (in_pad(lon1, lat1) or in_pad(lon2, lat2)):
                continue
            length = haversine_m(lon1, lat1, lon2, lat2)
            if length < 0.5:
                continue
            used[a] = nodes_raw[a]
            used[b] = nodes_raw[b]
            edges.append((a, b, length))
            if oneway not in ("yes", "1", "true"):
                pass  # still add reverse below — walking always both ways
            edges.append((b, a, length))

    osm_ids = sorted(used)
    id_map = {oid: i for i, oid in enumerate(osm_ids)}
    nlon = [round(used[oid][0], 6) for oid in osm_ids]
    nlat = [round(used[oid][1], 6) for oid in osm_ids]

    # Dedup directed edges
    seen = set()
    eu, ev, elen = [], [], []
    for a, b, length in edges:
        ua, ub = id_map[a], id_map[b]
        if (ua, ub) in seen:
            continue
        seen.add((ua, ub))
        eu.append(ua)
        ev.append(ub)
        elen.append(round(length, 1))

    print(f"Graph: {len(nlon)} nodes, {len(eu)} directed edges", flush=True)
    return keep_giant_component({"nlon": nlon, "nlat": nlat, "eu": eu, "ev": ev, "elen": elen})


def keep_giant_component(graph):
    from collections import deque

    n = len(graph["nlon"])
    adj = [[] for _ in range(n)]
    for u, v in zip(graph["eu"], graph["ev"]):
        adj[u].append(v)

    seen = [False] * n
    best = []
    for i in range(n):
        if seen[i]:
            continue
        q = deque([i])
        seen[i] = True
        comp = [i]
        while q:
            u = q.popleft()
            for v in adj[u]:
                if not seen[v]:
                    seen[v] = True
                    q.append(v)
                    comp.append(v)
        if len(comp) > len(best):
            best = comp

    keep = set(best)
    remap = {old: new for new, old in enumerate(sorted(keep))}
    nlon = [graph["nlon"][i] for i in sorted(keep)]
    nlat = [graph["nlat"][i] for i in sorted(keep)]
    eu, ev, elen = [], [], []
    for u, v, length in zip(graph["eu"], graph["ev"], graph["elen"]):
        if u in keep and v in keep:
            eu.append(remap[u])
            ev.append(remap[v])
            elen.append(length)
    print(f"Giant component: {len(nlon)} nodes, {len(eu)} edges (dropped {n - len(nlon)})", flush=True)
    return {"nlon": nlon, "nlat": nlat, "eu": eu, "ev": ev, "elen": elen}


def tile_centroid(feature):
    coords = feature["geometry"]["coordinates"][0][:-1]
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    return sum(lons) / len(lons), sum(lats) / len(lats)


def compact_heat(date):
    path = HEAT_CACHE / HEAT_FILES[date]
    features = json.loads(path.read_text())["features"]
    clon, clat, tmax, tmin, tavg = [], [], [], [], []
    for f in features:
        lon, lat = tile_centroid(f)
        p = f["properties"]
        clon.append(round(lon, 6))
        clat.append(round(lat, 6))
        tmax.append(round(p["max_temperature"], 2))
        tmin.append(round(p["min_temperature"], 2))
        tavg.append(round(p["average_temperature"], 2))
    print(f"Heat {date}: {len(clon)} tiles", flush=True)
    return {"clon": clon, "clat": clat, "max": tmax, "min": tmin, "avg": tavg}


def attach_edge_heat(graph, heat):
    """Nearest-tile heat on each directed edge midpoint. Returns max[] and min[]."""
    tree = cKDTree(np.column_stack([heat["clon"], heat["clat"]]))
    nlon, nlat = np.array(graph["nlon"]), np.array(graph["nlat"])
    mx = (nlon[graph["eu"]] + nlon[graph["ev"]]) / 2
    my = (nlat[graph["eu"]] + nlat[graph["ev"]]) / 2
    _, idx = tree.query(np.column_stack([mx, my]))
    tmax = [heat["max"][i] for i in idx]
    tmin = [heat["min"][i] for i in idx]
    return tmax, tmin


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    osm = fetch_osm()
    graph = build_graph(osm)

    heats = {d: compact_heat(d) for d in DATES}
    # Pre-attach 2024-07-08 so the demo route is instant even before JS k-d work.
    tmax, tmin = attach_edge_heat(graph, heats["2024-07-08"])
    graph["emax"] = tmax
    graph["emin"] = tmin

    payload = {
        "bbox": list(BBOX),
        "min_date": "2019-01-01",
        "known_good_date": "2024-07-08",
        "dates": DATES,
        "graph": graph,
        "heat": heats,
    }
    out = OUT_DIR / "network.json"
    text = json.dumps(payload, separators=(",", ":"))
    out.write_text(text, encoding="utf-8")
    gz_path = OUT_DIR / "network.json.gz"
    gz_path.write_bytes(gzip.compress(text.encode("utf-8"), compresslevel=9))
    print(f"Wrote {out} ({out.stat().st_size / 1e6:.2f} MB)")
    print(f"Wrote {gz_path} ({gz_path.stat().st_size / 1e6:.2f} MB gzipped)")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ERROR:", exc, file=sys.stderr)
        sys.exit(1)
