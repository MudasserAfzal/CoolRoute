"""
Quick demo: fetch NYC heat tiles from FortyGuard and print a summary.
Usage:
    export FORTYGUARD_API_KEY=your_key
    python demo_api.py
"""
import os, sys, time, json, math

try:
    import httpx
except ImportError:
    sys.exit("Missing httpx — run: pip install httpx")

API_KEY = os.getenv("FORTYGUARD_API_KEY")
if not API_KEY:
    sys.exit("Set FORTYGUARD_API_KEY env var first.")

BASE = "https://api.fortyguard.com"
HEADERS = {"api-key": API_KEY, "Content-Type": "application/json"}

# NYC demo bbox — confirmed coverage, good heat variation
BBOX = (-74.02, 40.70, -73.93, 40.78)
DATE = "2024-07-08"
FILTER_TYPE = 3
OUTPUT_FILE = "docs/nyc_heatmap_sample.geojson"

def submit_heatmap():
    min_lon, min_lat, max_lon, max_lat = BBOX
    body = {
        "polygon_aoi": {
            "type": "Polygon",
            "coordinates": [[
                [min_lon, min_lat],
                [max_lon, min_lat],
                [max_lon, max_lat],
                [min_lon, max_lat],
                [min_lon, min_lat],
            ]]
        },
        "date_time": {
            "start_date": DATE,
            "end_date": DATE,
            "filter_type": FILTER_TYPE,
        }
    }
    r = httpx.post(f"{BASE}/v1/heatmap", headers=HEADERS, json=body, timeout=15)
    r.raise_for_status()
    return r.json()["data"]["activity_id"]

def poll_until_done(activity_id, timeout=120):
    deadline = time.time() + timeout
    delay = 5
    while time.time() < deadline:
        r = httpx.get(f"{BASE}/v1/status/{activity_id}", headers={"api-key": API_KEY}, timeout=10)
        r.raise_for_status()
        data = r.json()["data"]
        status = data.get("status")
        print(f"  status: {status} ...", flush=True)
        if status == "Completed":
            return data["result"]
        if status not in ("Processing", "Pending", None):
            raise RuntimeError(f"Unexpected status: {status}")
        time.sleep(delay)
        delay = min(delay * 1.5, 15)
    raise TimeoutError("Job did not complete within timeout")

def summarise(features):
    avg_temps = [f["properties"]["average_temperature"] for f in features]
    max_temps = [f["properties"]["max_temperature"] for f in features]
    min_temps = [f["properties"]["min_temperature"] for f in features]

    print(f"\n{'='*60}")
    print(f"  FortyGuard NYC heat tiles — {DATE}  (filter_type={FILTER_TYPE})")
    print(f"{'='*60}")
    print(f"  Tiles returned:  {len(features):,}")
    print(f"  Tile resolution: ~100m x 100m")
    print(f"  Bbox:            {BBOX}")
    print()
    print(f"  avg_temperature:  {min(avg_temps):.2f} – {max(avg_temps):.2f} °C  "
          f"(spread {max(avg_temps)-min(avg_temps):.2f}°C, mean {sum(avg_temps)/len(avg_temps):.2f}°C)")
    print(f"  max_temperature:  {min(max_temps):.2f} – {max(max_temps):.2f} °C  "
          f"(spread {max(max_temps)-min(max_temps):.2f}°C)")
    print(f"  min_temperature:  {min(min_temps):.2f} – {max(min_temps):.2f} °C")
    print()

    # Histogram of max_temp
    buckets = {}
    for t in max_temps:
        b = int(t)
        buckets[b] = buckets.get(b, 0) + 1
    print("  max_temp distribution (°C):")
    for b in sorted(buckets):
        bar = "█" * (buckets[b] * 40 // len(features))
        print(f"    {b:2d}°C  {bar} {buckets[b]}")
    print()

    # Top 5 hottest
    hottest = sorted(features, key=lambda f: f["properties"]["max_temperature"], reverse=True)[:5]
    print("  Top 5 hottest tiles (max_temperature):")
    for f in hottest:
        p = f["properties"]
        c = f["geometry"]["coordinates"][0][0]
        print(f"    tile {p['tile_id']:5d}  max={p['max_temperature']:.2f}°C  avg={p['average_temperature']:.2f}°C  @ lon={c[0]:.5f} lat={c[1]:.5f}")
    print()

    # Top 5 coolest
    coolest = sorted(features, key=lambda f: f["properties"]["max_temperature"])[:5]
    print("  Top 5 coolest tiles (max_temperature):")
    for f in coolest:
        p = f["properties"]
        c = f["geometry"]["coordinates"][0][0]
        print(f"    tile {p['tile_id']:5d}  max={p['max_temperature']:.2f}°C  avg={p['average_temperature']:.2f}°C  @ lon={c[0]:.5f} lat={c[1]:.5f}")
    print()
    print(f"  GeoJSON saved to: {OUTPUT_FILE}")
    print(f"  Load it at: https://geojson.io  (paste file contents to visualise the tiles)")
    print(f"{'='*60}\n")

def main():
    print(f"Submitting heatmap request for NYC ({DATE})...")
    activity_id = submit_heatmap()
    print(f"  activity_id: {activity_id}")
    print("Polling for result (takes ~15-20s)...")
    result = poll_until_done(activity_id)

    features = result["map_data"]["features"]
    summarise(features)

    # Save full GeoJSON
    os.makedirs("docs", exist_ok=True)
    with open(OUTPUT_FILE, "w") as f:
        json.dump(result["map_data"], f)
    print(f"Done. Paste {OUTPUT_FILE} into https://geojson.io to see the heat tiles on a map.")

if __name__ == "__main__":
    main()
