# CoolRoute

Walk routing that prefers cooler streets over the shortest path.

**Live demo:** [https://raw.githack.com/MudasserAfzal/CoolRoute/main/frontend/index.html](https://raw.githack.com/MudasserAfzal/CoolRoute/main/frontend/index.html)

No login or install. Open it in a private/incognito window, then click **Demo route**.

CoolRoute overlays FortyGuard heat tiles on an OpenStreetMap walk network for lower/mid Manhattan, then compares a **shortest** route with a **heat-averse** (“coolest”) route. The map is a small playground, not a city-wide trip planner.

Heat tiles are ~100 m. Treat results as directional, not precise. Temperature field type (surface vs. air) is unverified.

## How it works

1. Fetch a daily heatmap for the demo bounding box (or use a synthetic field if no API key is set).
2. Attach each walk-edge to the nearest tile’s `max_temperature` or `min_temperature`.
3. Shortest path uses edge length. Coolest path uses  
   `length × (1 + beta × heat_norm)`  
   so higher **beta** trades more walking for cooler streets.

A known-good demo (City Hall → Battery Park on `2024-07-08`) detours onto the Hudson waterfront: roughly 2–3% cooler for ~19% more walking.

## Demo area

| | |
|---|---|
| Area | Lower/mid Manhattan |
| Bounding box | `-74.02, 40.70, -73.93, 40.80` |
| Dates | `2019-01-01` through today |
| Suggested date | `2024-07-08` (hot day with a clear gradient) |

Pick start and end **inside the dashed box** on the map.

## Setup

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On macOS/Linux:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env` in the project root:

```env
FORTYGUARD_API_KEY=your_api_key_here
HEAT_MODE=real
BACKEND_HOST=0.0.0.0
BACKEND_PORT=8000
```

- `HEAT_MODE=real` uses live FortyGuard data (requires `FORTYGUARD_API_KEY`).
- Omit the key, or set `HEAT_MODE=synthetic`, to run without credits. The UI labels that as `[SYNTHETIC]`.

Never commit `.env`.

## Run

From the `backend` directory, with the venv active:

```powershell
uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Open [http://localhost:8000](http://localhost:8000).

- Click two points inside the dashed box (or **Demo route**).
- Adjust date, heat basis (daily max vs min), and beta.
- Gray line = shortest. Teal line = coolest.

The first request for a date downloads OSM and heat tiles (can take tens of seconds). Later requests for the same date use the disk cache under `backend/cache/`.

## API

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness + heat mode |
| `GET` | `/config` | Bounding box, date range, heat mode |
| `GET` | `/heatgrid?date=YYYY-MM-DD` | GeoJSON heat tiles |
| `POST` | `/route` | Shortest vs coolest walk |

Example route body:

```json
{
  "start": [-74.0060, 40.7128],
  "end": [-74.0150, 40.7025],
  "date": "2024-07-08",
  "beta": 10,
  "heat_field": "max_temperature"
}
```

Coordinates are `[lon, lat]`.

## Project layout

```
backend/          FastAPI app, heat fetch, OSM routing
frontend/         Leaflet map (served by the API)
docs/             FortyGuard API notes and a sample GeoJSON
scripts/          One-off export / debug helpers
demo_api.py       Fetch one NYC heatmap and print a summary
```

## Data notes

- FortyGuard jobs are async (~15–20 s). Some dates never complete; those return an error instead of silently substituting another day.
- Heat responses are cached per `(bbox, date, filter_type)` so re-routing does not re-spend credits.
- Coverage is city-specific. NYC is confirmed; Zurich is not (the `.env.example` bbox is leftover and unused by the app).
- See [docs/API_FINDINGS.md](docs/API_FINDINGS.md) for endpoint details and caveats.

## License

Private / unspecified. FortyGuard data is subject to their terms.
