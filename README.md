# Zapnav Station Data

Cleans raw EV charging station data scraped by [stationscraper](../stationscraper) into CSV/Parquet files shaped for import into Zapnav's `stations` / `chargers` / `addresses` tables.

This repo does **not** write to any database. It reads from the local MySQL database that `stationscraper`'s GUI tools populate, cleans and normalizes the data in a notebook, and writes flat files to `data/clean/`. Importing those files into Zapnav's Supabase database is a separate, deliberate step done on the Zapnav side after review.

## Pipeline

```
stationscraper (MySQL, raw)  →  notebooks/  →  data/clean/*.csv, *.parquet  →  (reviewed, imported into Zapnav separately)
```

1. **`notebooks/01_explore_raw.ipynb`** — pulls the raw `stations`/`outlets` tables and surveys null rates, duplicate stations, and the variety of connector labels actually present. Run this first; it's what should drive the cleaning rules, not assumptions.
2. **`notebooks/02_clean_and_export.ipynb`** — normalizes connector types against Zapnav's fixed lookup set, generates deterministic ids (stable across re-runs), and exports `addresses.csv`, `stations.csv`, `chargers.csv` (+ `.parquet`) to `data/clean/`.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in your local MySQL credentials for stationscraper's DB
jupyter notebook
```

## Target schema notes

Zapnav's actual schema (`zapnav-database/supabase/migrations/20260711173935_baseline_schema.sql`) has a few constraints that shape the cleaning rules — see comments in `notebooks/02_clean_and_export.ipynb` and `src/connector_mapping.py`:

- `stations.source_origin` already has a `'plugshare'` value in its enum — this pipeline is squarely what that column was built for.
- `chargers.serial_no` is `NOT NULL UNIQUE`. Scraped data has no real serial numbers, so the export generates a deterministic placeholder per outlet.
- `stations.station_type` is derived by a trigger from `source_origin` + `payment_scope` — not set directly here.
- `connector_types` is a fixed lookup table (`type1, type2, ccs1, ccs2, chademo, gbt_ac, gbt_dc, nacs`). `src/connector_mapping.py` maps scraper connector labels down to that set; anything without a real equivalent (US/UK/EU domestic sockets, obsolete Tesla Roadster connectors) is dropped rather than guessed.
- `stations.location` is a PostGIS `geography(point)` in the live schema — this pipeline exports plain `latitude`/`longitude` columns; building the point is left to the Zapnav-side import step.

Precedent for this kind of import: `zapnav-database/scripts/fetch_ocm_stations.js` does the same thing for OpenChargeMap data — generates a file for review rather than writing to the database directly.

## Known gaps (fill in before trusting the output at scale)

- Address splitting (`street`/`barangay`/`city`/`province`/`region`) is currently a passthrough stub — the raw `address` field is one free-text string.
- Station dedup (multiple scraped rows for the same physical station) is surveyed in notebook 1 but not yet applied in notebook 2.
- Tesla connector mappings (`nacs`) are best-effort — PlugShare doesn't distinguish real NACS from older proprietary Tesla connectors by label alone.
