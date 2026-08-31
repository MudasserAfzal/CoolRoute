import httpx

HEADERS = {
    "User-Agent": "CoolRoute/1.0 (FortyGuard hackathon demo export)",
    "Accept": "application/json",
}
q = """
[out:json][timeout:120];
(
  way["highway"]["highway"!~"^(motorway|motorway_link|trunk|trunk_link|bus_guideway|escape|raceway|proposed|construction)$"]
     ["foot"!="no"]["access"!="private"]
     (40.75,-74.02,40.80,-73.93);
);
(._;>;);
out;
"""
urls = [
    "https://overpass.osm.ch/api/interpreter",
    "https://overpass.openstreetmap.fr/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
for url in urls:
    print("trying", url, flush=True)
    try:
        with httpx.Client(timeout=httpx.Timeout(150.0, connect=30.0), headers=HEADERS) as client:
            r = client.post(url, data={"data": q})
        print(" ", r.status_code, "bytes", len(r.content))
        if r.status_code == 200:
            data = r.json()
            print("  elements", len(data.get("elements", [])))
            nodes = sum(1 for e in data["elements"] if e["type"] == "node")
            ways = sum(1 for e in data["elements"] if e["type"] == "way")
            print("  nodes", nodes, "ways", ways)
            break
        print(" ", r.text[:150])
    except Exception as e:
        print("  err", e)
