"""
FortyGuard heat data access, with disk caching and a synthetic fallback.

Known caveats from live probing (see docs/API_FINDINGS.md):
- Dates before 2019-01-01 or after today are rejected outright (HTTP 400).
- Some in-range dates / low-coverage areas never reach "Completed" and sit in
  "Processing" indefinitely with no error — callers must apply a poll timeout
  and treat a timeout as "no data", not as a bug.
- Whether the temperature fields represent surface or 2m-air temperature is
  UNVERIFIED. Do not label it as either in user-facing text.
"""
import os
import json
import time
import hashlib
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv()

FORTYGUARD_API_KEY = os.getenv("FORTYGUARD_API_KEY")
BASE_URL = "https://api.fortyguard.com"
CACHE_DIR = Path(__file__).parent / "cache" / "heat"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


class NoHeatDataError(Exception):
    """Raised when FortyGuard rejects the request or the job never completes."""


def _cache_path(bbox, date, filter_type):
    rounded = tuple(round(v, 4) for v in bbox)
    raw = f"{rounded}|{date}|{filter_type}"
    key = hashlib.sha1(raw.encode()).hexdigest()
    return CACHE_DIR / f"{key}.json"


def _bbox_polygon(bbox):
    min_lon, min_lat, max_lon, max_lat = bbox
    return {
        "type": "Polygon",
        "coordinates": [[
            [min_lon, min_lat], [max_lon, min_lat],
            [max_lon, max_lat], [min_lon, max_lat],
            [min_lon, min_lat],
        ]],
    }


def fetch_heatmap(bbox, date, filter_type=3, poll_timeout=90):
    """Return list of GeoJSON tile features for bbox+date. Cached on disk per
    (bbox, date, filter_type) so re-selecting a date doesn't re-spend credits."""
    cache_path = _cache_path(bbox, date, filter_type)
    if cache_path.exists():
        return json.loads(cache_path.read_text())["features"]

    if not FORTYGUARD_API_KEY:
        raise NoHeatDataError("FORTYGUARD_API_KEY not set")

    headers = {"api-key": FORTYGUARD_API_KEY, "Content-Type": "application/json"}
    body = {
        "polygon_aoi": _bbox_polygon(bbox),
        "date_time": {"start_date": date, "end_date": date, "filter_type": filter_type},
    }
    # The FortyGuard endpoint's TLS handshake occasionally stalls transiently;
    # a generous connect timeout with a couple of retries avoids spurious failures.
    timeout = httpx.Timeout(30.0, connect=30.0)
    with httpx.Client(timeout=timeout) as client:
        r = _post_with_retries(client, f"{BASE_URL}/v1/heatmap", headers, body)
        if r.status_code >= 400:
            raise NoHeatDataError(_error_message(r))
        activity_id = r.json()["data"]["activity_id"]

        deadline = time.time() + poll_timeout
        delay = 5
        while time.time() < deadline:
            try:
                r = client.get(f"{BASE_URL}/v1/status/{activity_id}", headers={"api-key": FORTYGUARD_API_KEY})
            except httpx.TransportError:
                time.sleep(delay)  # transient TLS/connect hiccup — just retry on the next loop
                continue
            if r.status_code >= 400:
                raise NoHeatDataError(_error_message(r))
            data = r.json()["data"]
            status = data.get("status")
            if status == "Completed":
                features = data["result"]["map_data"]["features"]
                cache_path.write_text(json.dumps({"features": features}))
                return features
            if status not in ("Processing", "Pending", None):
                raise NoHeatDataError(f"Unexpected status: {status}")
            time.sleep(delay)
            delay = min(delay * 1.5, 15)

    raise NoHeatDataError(f"Heat data request for {date} did not complete within {poll_timeout}s")


def _post_with_retries(client, url, headers, body, attempts=3):
    last_exc = None
    for _ in range(attempts):
        try:
            return client.post(url, headers=headers, json=body)
        except httpx.TransportError as exc:
            last_exc = exc
    raise NoHeatDataError(f"Could not reach FortyGuard after {attempts} attempts: {last_exc}")


def _error_message(response):
    try:
        return response.json().get("message", response.text)
    except ValueError:
        return response.text


def synthetic_heatmap(bbox):
    """Deterministic synthetic heat field with one hot blob, for dev/demo use
    without an API key. Always label this as [SYNTHETIC] in the UI."""
    import math
    min_lon, min_lat, max_lon, max_lat = bbox
    n = 30
    hot_lon = min_lon + (max_lon - min_lon) * 0.65
    hot_lat = min_lat + (max_lat - min_lat) * 0.35
    features = []
    tid = 0
    for i in range(n):
        for j in range(n):
            lon0 = min_lon + (max_lon - min_lon) * i / n
            lon1 = min_lon + (max_lon - min_lon) * (i + 1) / n
            lat0 = min_lat + (max_lat - min_lat) * j / n
            lat1 = min_lat + (max_lat - min_lat) * (j + 1) / n
            clon, clat = (lon0 + lon1) / 2, (lat0 + lat1) / 2
            d2 = (clon - hot_lon) ** 2 + (clat - hot_lat) ** 2
            peak = 28 + 8 * math.exp(-d2 / 0.0006)
            features.append({
                "id": str(tid),
                "type": "Feature",
                "properties": {
                    "tile_id": tid,
                    "average_temperature": peak - 1.5,
                    "max_temperature": peak,
                    "min_temperature": peak - 3.5,
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[lon0, lat0], [lon1, lat0], [lon1, lat1], [lon0, lat1], [lon0, lat0]]],
                },
            })
            tid += 1
    return features
