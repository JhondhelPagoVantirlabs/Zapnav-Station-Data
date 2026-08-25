# Zapnav-Station-Data

Cleans raw EV charging station data scraped by [stationscraper](../stationscraper) into two flat CSVs — `stations.csv` and `chargers.csv` — for a separate upload/upsert service (built on the Zapnav side, not here) to consume.

## Scope boundary — read this before changing anything

**This repo's job stops at producing two correct CSVs.** It does not write to any database, generate SQL, or perform the upsert itself. A separate service — to be built in the Zapnav monorepo, not in this repo — will let a non-technical user upload these two files and have it update the `stations`/`chargers` data. Don't blur this boundary by adding a DB connection to Zapnav's Supabase instance here.

## The target contract (decided 2026-08-25, supersedes earlier draft shape)

Zapnav already has a dormant ingestion layer built for exactly this (third-party scraped data), never yet wired to any app code:

- `stations_source` table (`zapnav-database/01_schema.sql`) — staging layer, uniqueness key `(provider_id, provider_station_id)`.
- `upsert_source_station(...)` function (`zapnav-database/02_functions.sql`) — `insert ... on conflict (provider_id, provider_station_id) do update`. Its parameter list IS the target shape for `stations.csv`.
- `run_aggregation_pipeline(source_id)` — fuzzy-matches a new source row against other providers' rows (distance + name/operator/connector/address similarity) and merges or creates the real `stations` row. **This is what resolves cross-source duplicates** (e.g. the same station scraped by both DOE and ACMobility) — that dedup work happens on the Zapnav side, not in this repo's cleaning notebooks.
- `'plugshare'` and `'openchargemap'` are already registered in `aggregate_source_providers`. `'doe'`, `'acmobility'`, `'evcharge_ph'`, `'expressway_ph'` are not yet — registering them is a Zapnav-side setup step, out of scope here.
- **`chargers` has no equivalent lineage/staging table.** Stopgap decided: a deterministic `serial_no` per port (`{provider_key}-{provider_station_id}-{port_index}`), upserted on `conflict(serial_no)`. No schema migration required. Revisit a proper `charger_sources` table later if this proves fragile.

### `stations.csv` columns
`provider_key, provider_station_id, station_name, latitude, longitude, operator_name, street_no, street, barangay, city, province, connector_types, power_kw, access_type, station_status, operation_start, operation_end, source_updated_at`

- `provider_key`: `doe` / `acmobility` / `evcharge_ph` / `expressway_ph` / `plugshare`
- `provider_station_id`: the scraper's own native id (DOE's `545`, ACM's `B126`) — this is what makes re-uploads idempotent on the Zapnav side.
- `connector_types`: pipe-delimited (`type2|ccs2`), already mapped to Zapnav's fixed `connector_types` set via `src/connector_mapping.py`. Junk labels (`OCPP 1.6 JSON`, `Anderson Plug`, generic `AC Outlet`, etc. — see DOE's raw `charging_protocols` field) are dropped here, never passed through guessed.
- No separate `addresses.csv` — address fields are inline, matching `upsert_source_station()`'s signature. The Zapnav-side function creates the `addresses` row itself.
- `operation_start`/`operation_end`: 24h `HH:MM` strings, added 2026-08-25 via `add_operating_hours_columns()` in `src/cleaning_rules.py`. Both null for 24/7 stations. For non-24/7 stations, defaulted to `09:00`/`22:00` only when the station's name/address matches a Philippine mall-brand keyword (`MALL_KEYWORDS` — `SM`, `Ayala`, `Mall`, `Robinsons`, etc., whole-word matched); left null otherwise (hotels, dealerships, condos, etc. — no real basis to guess). **Not yet in `upsert_source_station()`'s parameter list on the Zapnav side** — these two columns ride along inert in the CSV until that function is extended to accept them; flag this to whoever builds the upload service.

### `chargers.csv` columns
`provider_key, provider_station_id, port_index, serial_no, connector_type_id, speed_kw, default_fee_type, default_price`

- `serial_no` is precomputed here so the consuming service does a pure upsert with no hashing logic of its own.
- `provider_station_id` lets the consuming service resolve the real `station_id` via `station_sources` — **but only after `stations.csv` has been processed and merged first.** This ordering dependency (stations before chargers) must be called out wherever this contract is documented for whoever builds the upload service.

## What's NOT yet updated to this contract

`notebooks/legacy/02_clean_and_export.ipynb` and the deterministic-id scheme in it were written *before* this contract was decided — they still target the old shape (`addresses.csv` + direct `stations`/`chargers` table columns). They need rework to match the contract above. `src/connector_mapping.py`'s label→Zapnav-connector-type mapping is still valid and reusable as-is.

## Notebook layout

Grouped by folder as more sources get added: `notebooks/shared/` (all-sources MySQL survey), `notebooks/<source>/explore.ipynb` + `notebooks/<source>/clean.ipynb` (per-source, currently only `acmobility/`), `notebooks/legacy/` (superseded work, kept for reference). Cleaning rules that generalize across sources belong in `src/cleaning_rules.py`, not copy-pasted per notebook — e.g. `split_evcs_modes()`/`add_ac_dc_columns()`, since DOE's raw export has the same `evcs_modes` shape as ACMobility's.

## Convention: review before import, never write directly

This repo has no connection to Zapnav's Supabase database and should not gain one. It reads from stationscraper's local MySQL DB (or the auto-exported per-source CSVs in `data/raw/`) and writes `stations.csv`/`chargers.csv` to `data/clean/`. This mirrors `zapnav-database/scripts/fetch_ocm_stations.js`, which generates a file for review rather than writing to the database directly — same spirit, different destination (a future upload service instead of the Supabase SQL editor).

See `README.md` for the pipeline walkthrough and known gaps.
