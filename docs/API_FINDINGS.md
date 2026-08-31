# FortyGuard API — Recon Findings

**Status:** COMPLETE — API key probed, all critical unknowns resolved.  
**Date:** 2026-08-22  
**Researcher:** Phase 1 recon, CoolRoute project

---

## 1. Confirmed Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/heatmap` | Submit async heatmap job; returns `activity_id` |
| `GET` | `/v1/status/{activity_id}` | Poll job status; final result embedded in response |

**Base URL:** `https://api.fortyguard.com`  
**Authentication:** `api-key: <key>` header (lowercase). No Bearer, no query-param, no X-API-Key.

---

## 2. Request Schema — `POST /v1/heatmap`

```json
{
  "polygon_aoi": {
    "type": "Polygon",
    "coordinates": [[ [lon1,lat1], [lon2,lat2], ... ]]
  },
  "date_time": {
    "start_date": "YYYY-MM-DD",
    "end_date":   "YYYY-MM-DD",
    "filter_type": 3
  }
}
```

**`polygon_aoi`**: GeoJSON Polygon object (must be a dict, not a list or WKT string).  
**`date_time.start_date` / `end_date`**: ISO date strings `"YYYY-MM-DD"`.  
**`date_time.filter_type`**: Integer enum `{1, 2, 3, 4}`:
- `1`, `2`: Always return HTTP 500 on this trial key. Likely real-time or forecast data not included in trial.
- `3`: Returns historical daily data. Slightly higher temperature values (likely daytime/afternoon aggregate).
- `4`: Returns historical daily data. Slightly lower values than ft3 (~0.5–1°C lower; likely full-day average).

**Extra fields accepted but silently ignored:** `parameters`, `resolution`.

---

## 3. Response Schema — `GET /v1/status/{activity_id}`

**While processing:**
```json
{ "error": false, "status_code": 200, "message": "Completed",
  "data": { "activity_id": "...", "status": "Processing" } }
```

**When complete (full result embedded, no separate retrieval needed):**
```json
{
  "error": false, "status_code": 200, "message": "Completed",
  "data": {
    "activity_id": "...",
    "status": "Completed",
    "result": {
      "map_data": {
        "type": "FeatureCollection",
        "features": [
          {
            "id": "0",
            "type": "Feature",
            "properties": {
              "tile_id": 0,
              "average_temperature": 29.812,
              "min_temperature": 25.6076,
              "max_temperature": 34.9211
            },
            "geometry": {
              "type": "Polygon",
              "coordinates": [[ [lon, lat], ... ]]
            }
          }
        ]
      },
      "stats_data": {
        "activity_id": "...",
        "n_cells": 488
      }
    }
  }
}
```

**Temperature units:** Celsius (confirmed; NYC summer values in 26–36°C range).

---

## 4. Data Characteristics (Verified)

### Tile resolution
~**100m × 100m** per tile (verified by computing coordinate deltas: 100.5m wide × 98.5m tall for NYC).

### Temperature fields
| Field | Meaning | Spatial spread (NYC wide, 2024-07-08) |
|---|---|---|
| `average_temperature` | Daily mean temp for the tile | 4.10°C (26.06–30.17°C) |
| `max_temperature` | Daily peak temp for the tile | **8.04°C (28.00–36.05°C)** |
| `min_temperature` | Daily minimum temp for the tile | ~5°C range |

**For routing: use `max_temperature`.** It has 2× the spatial spread vs average and represents peak pedestrian heat exposure (midday conditions).

### Processing time
~15–20 seconds for async job (consistently observed). Poll with exponential backoff, starting at 5s.

### Coverage
- ✅ **New York City** — confirmed, full data
- ✅ **London** — confirmed, full data
- ✅ **Singapore** — confirmed, full data
- ❌ **Dubai** — 0 cells, no coverage
- ❌ **Zurich** — 0 cells, no coverage on dates tested
- (Coverage appears limited to a specific set of cities — check docs for the full list)

---

## 5. Demo Dataset Decision

**City: New York City (Lower Manhattan + surroundings)**  
**Bbox:** `-74.02, 40.70, -73.93, 40.78` (8 km × 9 km, 5,234 tiles)  
**Date:** `2024-07-08` (confirmed hot summer day; real data available)  
**Filter type:** `3` (daytime aggregate; higher absolute values)  
**Routing metric:** `max_temperature` per tile (8°C spread; 36.5% of tiles peak above 35°C)

This bbox gives a clear hot/cool spatial gradient to make routing decisions visible.

---

## 6. Pricing and Credits

| Plan | Price | Credits/mo | Heatmap coverage |
|---|---|---|---|
| Basic | $79/mo | 1,000,000 | Up to 10 mi² |
| Pro | $289/mo | 5,000,000 | Up to 50 mi² |
| Bulk (Basic) | $7.99/100k | — | — |

**Credit consumption per request:** Unknown — no `/credits` or `/account` endpoint exists. Monitor the FortyGuard dashboard. Approximately 20 test requests were made during Phase 1 recon.

**Rate limits:** Unknown — no headers observed that indicate rate limits. The async model naturally limits burst pressure. We will use a semaphore of 3 concurrent in-flight jobs as a conservative default.

---

## 7. Architecture Revision vs Original Plan

The API is fundamentally **area-based**, not point-based. This simplifies and improves the original design:

| Original plan | Actual API | Impact |
|---|---|---|
| Single-point queries, sample coarse grid | Submit bbox polygon → all ~100m tiles returned | ONE request per bbox, not N individual points |
| KDTree nearest-neighbor on point samples | Each tile is a polygon; use tile centroids for nearest-neighbor match to OSM edges | Same KDTree approach works; centroids are the inputs instead of sampled points |
| Batch/grid endpoint speculation | The heatmap endpoint IS the grid endpoint | No fallback needed for point batching |
| Unknown credit cost per point | One async job per bbox | Single cached call per (bbox, date, filter_type) |

**Fallback tier decision: Tier 1 — use the heatmap endpoint directly as a grid/bbox fetch.** The API already delivers all tiles in the area in one async call. No batching or coarse grid needed.

---

## 8. Revised `heat_provider.py` Interface

```python
# Instead of: get_heat(points: list[LatLng]) -> list[float]
# The real interface is:

async def get_heatmap(
    bbox: tuple[float, float, float, float],  # minLon, minLat, maxLon, maxLat
    date: str,           # "YYYY-MM-DD"
    filter_type: int,    # 3 or 4
) -> list[dict]          # GeoJSON features with temperature properties
```

The `FortyGuardProvider`:
1. Check disk cache — key: `(round(bbox, 4), date, filter_type)`
2. If miss: `POST /v1/heatmap` → get `activity_id`
3. Poll `GET /v1/status/{activity_id}` every 5s until `status == "Completed"`
4. Save GeoJSON FeatureCollection to cache
5. Return features list

The `SyntheticProvider`:
- Generates a synthetic heat field over the bbox with at least one hot zone (Gaussian blob)
- Returns the same GeoJSON feature format for a drop-in replacement
- All UI and logs must display `[SYNTHETIC]` label

---

## 9. Remaining Unknowns

- [ ] Semantic difference between `filter_type 3` and `filter_type 4` (both work; ft3 ≈ 0.5–1°C warmer)
- [ ] Whether `filter_type 1` / `2` can be unlocked (paid tier? different key type?)
- [ ] Exact credit cost per heatmap request
- [ ] Full list of cities with coverage
- [ ] Rate limit headers / per-minute cap
- [ ] Maximum polygon area per request (tested up to ~72 km²; worked fine)

None of these block Phase 2 build. Use `filter_type=3`, NYC bbox, and `max_temperature`.
