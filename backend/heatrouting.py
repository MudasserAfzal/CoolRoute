"""
Street-network routing weighted by heat exposure.

Builds a walking graph (OSM via osmnx) for a fixed bbox, attaches the nearest
heat tile's temperature to every edge, and computes both a plain-shortest and
a heat-averse ("coolest") path between two points.
"""
import numpy as np
import networkx as nx
import osmnx as ox
import pyproj
from scipy.spatial import cKDTree

ox.settings.log_console = False

_GRAPH_CACHE = {}
WALK_SPEED_M_PER_S = 1.4  # ~5 km/h


def get_graph(bbox):
    key = tuple(round(v, 5) for v in bbox)
    if key in _GRAPH_CACHE:
        return _GRAPH_CACHE[key]
    min_lon, min_lat, max_lon, max_lat = bbox
    G = ox.graph_from_bbox(bbox=(min_lon, min_lat, max_lon, max_lat), network_type="walk")
    G = ox.project_graph(G)  # metric CRS for accurate lengths and nearest-node matching
    _GRAPH_CACHE[key] = G
    return G


def _tile_centroid(feature):
    coords = feature["geometry"]["coordinates"][0][:-1]
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    return sum(lons) / len(lons), sum(lats) / len(lats)


def attach_heat(G, features, field):
    crs = G.graph["crs"]
    to_proj = pyproj.Transformer.from_crs("EPSG:4326", crs, always_xy=True)

    centroids, values = [], []
    for f in features:
        lon, lat = _tile_centroid(f)
        x, y = to_proj.transform(lon, lat)
        centroids.append((x, y))
        values.append(f["properties"][field])
    tree = cKDTree(centroids)
    values = np.array(values)

    for u, v, data in G.edges(data=True):
        mx = (G.nodes[u]["x"] + G.nodes[v]["x"]) / 2
        my = (G.nodes[u]["y"] + G.nodes[v]["y"]) / 2
        _, idx = tree.query((mx, my))
        data["heat"] = float(values[idx])

    heats = [d["heat"] for _, _, d in G.edges(data=True)]
    hmin, hmax = min(heats), max(heats)
    span = max(hmax - hmin, 1e-6)
    for _, _, d in G.edges(data=True):
        d["heat_norm"] = (d["heat"] - hmin) / span
    return hmin, hmax


def set_coolest_weight(G, beta):
    for _, _, d in G.edges(data=True):
        d["coolest_weight"] = d["length"] * (1 + beta * d["heat_norm"])


def _path_result(G, path, heat_field):
    crs = G.graph["crs"]
    to_wgs84 = pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True)

    coords = []
    for node in path:
        lon, lat = to_wgs84.transform(G.nodes[node]["x"], G.nodes[node]["y"])
        coords.append([lon, lat])

    dist_m = 0.0
    heat_weighted = 0.0
    for u, v in zip(path[:-1], path[1:]):
        edge = min(G.get_edge_data(u, v).values(), key=lambda d: d["length"])
        dist_m += edge["length"]
        heat_weighted += edge["heat"] * edge["length"]
    avg_heat = heat_weighted / dist_m if dist_m else 0.0

    return {
        "geometry": {"type": "LineString", "coordinates": coords},
        "distance_m": dist_m,
        "walk_minutes": dist_m / WALK_SPEED_M_PER_S / 60,
        "avg_heat": avg_heat,
    }


def compute_routes(bbox, start, end, features, heat_field, beta):
    """start/end are [lon, lat]. heat_field is 'max_temperature' or 'min_temperature'."""
    G = get_graph(bbox)
    hmin, hmax = attach_heat(G, features, heat_field)
    set_coolest_weight(G, beta)

    crs = G.graph["crs"]
    to_proj = pyproj.Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    sx, sy = to_proj.transform(start[0], start[1])
    ex, ey = to_proj.transform(end[0], end[1])

    start_node = ox.distance.nearest_nodes(G, sx, sy)
    end_node = ox.distance.nearest_nodes(G, ex, ey)
    if start_node == end_node:
        raise ValueError("start and end map to the same street network node — pick points further apart")

    shortest_path = nx.shortest_path(G, start_node, end_node, weight="length")
    coolest_path = nx.shortest_path(G, start_node, end_node, weight="coolest_weight")

    return {
        "shortest": _path_result(G, shortest_path, heat_field),
        "coolest": _path_result(G, coolest_path, heat_field),
        "heat_range": {"min": hmin, "max": hmax},
    }
