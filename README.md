# Zapnav Station Data

Cleans raw EV charging station data scraped by [stationscraper](../stationscraper) into a single Excel workbook — `export.xlsx`, with a `stations` sheet and a `chargers` sheet — for a separate upload/upsert service on the Zapnav side to consume. See `CLAUDE.md` for the full target contract (exact columns, key semantics, ordering dependency). (Before 2026-08-27 this was a `stations.csv` + `chargers.csv` pair — same columns and contract, now two sheets of one file.)

This repo does **not** write to any database, generate SQL, or perform any upsert. It reads from the local MySQL database that `stationscraper`'s GUI tools populate (or the auto-exported per-source CSVs in `data/raw/`), cleans and normalizes the data in a notebook, and writes `data/clean/export.xlsx`. A non-technical user uploads that file into a Zapnav-side service (not yet built, not part of this repo) that performs the actual upsert.

## Pipeline

```
stationscraper (MySQL, raw)  →  notebooks/<source>/  →  data/export/<source>/export.xlsx  →  notebooks/merge/  →  data/clean/export.xlsx  →  (uploaded to a Zapnav-side service, not built yet)
```

Notebooks are grouped by folder so they don't pile up as more sources are added:

- **`notebooks/shared/explore_raw_mysql.ipynb`** — pulls the raw `stations`/`outlets` tables straight from MySQL (all sources combined) and surveys null rates, duplicate stations, and connector-label variety. Run this first when starting on a new source; it's what should drive the cleaning rules, not assumptions.
- **`notebooks/<source>/explore.ipynb`** — per-source, reads from that source's auto-exported CSV in `data/raw/<source>/`. Raw exports aren't shaped identically across scrapers (DOE and PlugShare lack lat/lon and address entirely; ACMobility, EVCharge.ph and Expressway have them), so each source gets its own notebook before cleaning rules are written. Currently only `notebooks/acmobility/explore.ipynb` exists.
- **`notebooks/<source>/clean.ipynb`** — per-source, applies cleaning rules one at a time and checks the result after each. Reusable rules live in `src/cleaning_rules.py`, not copy-pasted per notebook. Currently only `notebooks/acmobility/clean.ipynb` exists.
- **`notebooks/legacy/02_clean_and_export.ipynb`** — pre-dates the current two-CSV contract (see `CLAUDE.md`); still targets an earlier draft shape (an `addresses.csv`, direct `stations`/`chargers` table columns) and needs rework before it's trustworthy again.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in your local MySQL credentials for stationscraper's DB
jupyter notebook
```

## Target contract

Full details in `CLAUDE.md`. Summary: the two sheets are shaped to match `upsert_source_station()` and a `chargers` stopgap upsert, both defined in `zapnav-database` but not yet wired to any app code:

- `stations` sheet: `provider_key, provider_station_id, station_name, location_type, latitude, longitude, operator_name, street_no, street, barangay, city, province, connector_types, power_kw, access_type, station_status, open247, operation_start, operation_end, source_updated_at`
- `chargers` sheet: `provider_key, provider_station_id, port_index, serial_no, connector_type_id, speed_kw, default_fee_type, default_price`
- Cross-source station dedup (e.g. the same station scraped by both DOE and ACMobility) is handled by Zapnav's `run_aggregation_pipeline()` on their side, not by this repo.
- The `chargers` sheet must be processed after the `stations` sheet on the consuming side — it resolves `station_id` through data that only exists once stations have been merged.

## Known gaps (fill in before trusting the output at scale)

- `notebooks/legacy/02_clean_and_export.ipynb` still targets the earlier draft shape and needs rework to the contract above.
- Address splitting (`street`/`barangay`/`city`/`province`/`region`) is currently a passthrough stub — the raw `address` field is one free-text string, and DOE/PlugShare don't have a street address at all in their raw export.
- Tesla connector mappings (`nacs`) are best-effort — PlugShare doesn't distinguish real NACS from older proprietary Tesla connectors by label alone.
- DOE's raw `charging_protocols` field mixes real connector types with junk (`OCPP 1.6 JSON`, `Anderson Plug`, `Mode 3 (IEC 61851)`, generic `AC Outlet`) — 9 of 16 distinct values seen aren't real connector types and must be dropped, not mapped.
- ACMobility's raw export has a character-encoding bug (`Biñan City` comes through as `Bi�an City`) — needs fixing at the scraper source, not just cleaned here.
- Pricing is largely missing at the source: DOE is ~39% empty on `price_min`, ACMobility is ~100% empty (the scraper isn't capturing it at all).
