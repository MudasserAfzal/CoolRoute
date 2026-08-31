"""
CoolRoute backend — routes between two points favoring cooler streets over
the shortest path, using FortyGuard heat tiles matched onto an OSM walk
network. See docs/API_FINDINGS.md for data caveats.
"""
import os
from datetime import date as date_cls, timedelta
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from heat_provider import fetch_heatmap, synthetic_heatmap, NoHeatDataError
from heatrouting import compute_routes

# Fixed v1 playground area: lower/mid Manhattan, includes the Hudson River
# waterfront where the real cooling signal is strongest (see README).
NYC_BBOX = (-74.02, 40.70, -73.93, 40.80)
MIN_DATE = date_cls(2019, 1, 1)
KNOWN_GOOD_DATE = "2024-07-08"

app = FastAPI(title="CoolRoute API")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


class RouteRequest(BaseModel):
    start: List[float]  # [lon, lat]
    end: List[float]
    date: str
    beta: float = 5.0
    heat_field: str = "max_temperature"  # or "min_temperature"


def _heat_mode() -> str:
    return os.getenv("HEAT_MODE") or ("real" if os.getenv("FORTYGUARD_API_KEY") else "synthetic")


def _validate_in_bbox(point: List[float], label: str) -> None:
    lon, lat = point
    min_lon, min_lat, max_lon, max_lat = NYC_BBOX
    if not (min_lon <= lon <= max_lon and min_lat <= lat <= max_lat):
        raise HTTPException(
            400,
            f"{label} point ({lon}, {lat}) is outside the supported area. "
            "This v1 demo only covers lower/mid Manhattan — pick points inside the dashed box on the map.",
        )


def _validate_date(date_str: str) -> str:
    try:
        d = date_cls.fromisoformat(date_str)
    except ValueError:
        raise HTTPException(400, "date must be YYYY-MM-DD")
    if d < MIN_DATE or d > date_cls.today():
        raise HTTPException(400, f"date must be between {MIN_DATE.isoformat()} and {date_cls.today().isoformat()}")
    return date_str


def _get_features(date_str: str):
    if _heat_mode() == "synthetic":
        return synthetic_heatmap(NYC_BBOX), True

    try:
        return fetch_heatmap(NYC_BBOX, date_str), False
    except NoHeatDataError as exc:
        raise HTTPException(502, f"No heat data available for {date_str}: {exc}")


@app.get("/health")
def health():
    return {"ok": True, "heat_mode": _heat_mode()}


@app.get("/config")
def config():
    return {
        "bbox": list(NYC_BBOX),
        "min_date": MIN_DATE.isoformat(),
        "max_date": date_cls.today().isoformat(),
        # "Today" often isn't ready yet (daily aggregates need the day to finish),
        # so default one day back instead of 2+ years back. If this date has no
        # data, /route and /heatgrid now return a 502 rather than silently
        # substituting another date's data.
        "default_date": (date_cls.today() - timedelta(days=1)).isoformat(),
        "heat_mode": _heat_mode(),
    }


@app.get("/heatgrid")
def heatgrid(date: str = Query(KNOWN_GOOD_DATE)):
    date = _validate_date(date)
    features, is_synthetic = _get_features(date)
    return {"type": "FeatureCollection", "features": features, "synthetic": is_synthetic, "date_used": date}


@app.post("/route")
def route(req: RouteRequest):
    date_str = _validate_date(req.date)
    if req.heat_field not in ("max_temperature", "min_temperature"):
        raise HTTPException(400, "heat_field must be 'max_temperature' or 'min_temperature'")
    if len(req.start) != 2 or len(req.end) != 2:
        raise HTTPException(400, "start/end must be [lon, lat]")
    _validate_in_bbox(req.start, "start")
    _validate_in_bbox(req.end, "end")

    features, is_synthetic = _get_features(date_str)

    try:
        result = compute_routes(NYC_BBOX, req.start, req.end, features, req.heat_field, req.beta)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(500, f"routing failed: {exc}")

    shortest_heat = result["shortest"]["avg_heat"]
    coolest_heat = result["coolest"]["avg_heat"]
    shortest_dist = result["shortest"]["distance_m"]
    coolest_dist = result["coolest"]["distance_m"]

    result["synthetic"] = is_synthetic
    result["date_used"] = date_str
    result["heat_field"] = req.heat_field
    result["comparison"] = {
        "pct_cooler": ((shortest_heat - coolest_heat) / shortest_heat * 100) if shortest_heat else None,
        "pct_distance_overhead": ((coolest_dist - shortest_dist) / shortest_dist * 100) if shortest_dist else None,
    }
    return result


frontend_dir = Path(__file__).parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
