"""Sanity-check exported graph: City Hall -> Battery Park coolest vs shortest."""
import json
import heapq
from pathlib import Path

net = json.loads((Path(__file__).resolve().parent.parent / "frontend/data/network.json").read_text())
g = net["graph"]
n = len(g["nlon"])
adj = [[] for _ in range(n)]
for i, (u, v, length, tmax) in enumerate(zip(g["eu"], g["ev"], g["elen"], g["emax"])):
    adj[u].append((v, length, tmax))

heats = g["emax"]
hmin, hmax = min(heats), max(heats)
span = max(hmax - hmin, 1e-6)
print("nodes", n, "heat", hmin, hmax)


def nearest(lon, lat):
    best, bd = None, 1e9
    for i, (x, y) in enumerate(zip(g["nlon"], g["nlat"])):
        d = (x - lon) ** 2 + (y - lat) ** 2
        if d < bd:
            bd, best = d, i
    return best


def dijkstra(s, t, beta):
    dist = [1e18] * n
    prev = [-1] * n
    dist[s] = 0
    pq = [(0.0, s)]
    while pq:
        d, u = heapq.heappop(pq)
        if d != dist[u]:
            continue
        if u == t:
            break
        for v, length, tmax in adj[u]:
            hn = (tmax - hmin) / span
            w = length if beta is None else length * (1 + beta * hn)
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                prev[v] = u
                heapq.heappush(pq, (nd, v))
    path = []
    cur = t
    while cur != -1:
        path.append(cur)
        cur = prev[cur]
    path.reverse()
    dist_m = heat_w = 0.0
    for a, b in zip(path, path[1:]):
        for v, length, tmax in adj[a]:
            if v == b:
                dist_m += length
                heat_w += tmax * length
                break
    return dist_m, heat_w / dist_m if dist_m else 0, len(path)


s = nearest(-74.0060, 40.7128)
t = nearest(-74.0150, 40.7025)
print("start/end nodes", s, t)
for name, beta in [("shortest", None), ("coolest", 10.0)]:
    dist_m, avg, npath = dijkstra(s, t, beta)
    print(f"  {name}: {dist_m:.0f} m, avg max {avg:.2f} C, {npath} nodes")
