# 🌍 Travel Itinerary Planner

A Streamlit app to create and manage multiple trip itineraries — add day-by-day
activities, import from CSV, visualize your budget, filter a sortable table, and
generate an optional AI highlight write-up of your trip.

## Features

- **Multiple trips** — create, switch between, and delete trips from the sidebar
- **Activities** — name, day, time, category (Sightseeing / Food / Transport /
  Lodging / Shopping / Other), location, cost, and notes; add, edit, or delete
- **CSV import** — drop in a CSV to populate a trip instantly (with validation
  and preview)
- **Charts** — budget breakdown by category, cost per day, activities per day,
  and a Gantt-style timeline (Plotly)
- **Filterable table** — filter by day, category, and max cost; export the
  filtered view to CSV
- **Summary stats** — total days, total activities, total budget at a glance
- **AI summary** — a friendly, streamed trip write-up powered by Claude
- Trips auto-save to `trips.json` and reload on startup

## Setup

Requires Python 3.9+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
streamlit run app.py
```

### Optional: AI summary

The AI Summary tab needs an Anthropic API key. Provide it via environment
variable:

```bash
export ANTHROPIC_API_KEY=sk-...
```

or via `.streamlit/secrets.toml`:

```toml
ANTHROPIC_API_KEY = "sk-..."
```

## CSV format

The importer expects these columns:

```
name,day,time,category,location,cost,notes
```

See [`sample_data/tokyo_trip.csv`](sample_data/tokyo_trip.csv) for an example.

## Project structure

```
.
├── app.py                      # the Streamlit app
├── requirements.txt
├── sample_data/
│   └── tokyo_trip.csv          # sample 5-day Tokyo trip
└── README.md
```
