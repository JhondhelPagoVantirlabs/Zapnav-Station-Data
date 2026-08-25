# Zapnav-Station-Data

Cleans raw EV charging station data scraped by [stationscraper](../stationscraper) into flat files that must be directly importable into Zapnav's production database.

## The one rule that matters here

**Output must match the real schema in `C:\Workarea\github\Zapnav\zapnav-database`, not a generic or simplified shape.** The entire point of this pipeline is that cleaned data satisfies Zapnav's actual database constraints. Before changing cleaning rules or export columns, check the current schema — it evolves, so don't rely on memory of it:

```
C:\Workarea\github\Zapnav\zapnav-database\supabase\migrations\
```

Baseline is `20260711173935_baseline_schema.sql`; check for newer migrations layered on top (`stations`, `chargers`, `addresses`, `connector_types` tables specifically).

Known constraints as of 2026-08-25 (re-verify before trusting):

- `stations.source_origin` enum includes `'plugshare'` — this pipeline sets that value.
- `stations.station_type` is trigger-derived from `source_origin` + `payment_scope` — never set directly.
- `chargers.serial_no` is `NOT NULL UNIQUE` — scraped data has no real serial numbers, so a deterministic placeholder is generated (stable across re-runs, so re-exporting doesn't churn ids).
- `connector_types` is a fixed lookup table (`type1, type2, ccs1, ccs2, chademo, gbt_ac, gbt_dc, nacs`) — scraper connector labels are mapped down to this set via `src/connector_mapping.py`. Anything without a real equivalent (NEMA/UK/EU domestic sockets, obsolete Tesla Roadster) is dropped, not guessed.
- `stations.location` is a PostGIS `geography(point)` in the live schema — this pipeline exports plain `latitude`/`longitude` columns and leaves point construction to whoever imports on the Zapnav side.

## Convention: review before import, never write directly

This repo has no connection to Zapnav's Supabase database and should not gain one. It reads from stationscraper's local MySQL DB and writes flat files to `data/clean/` for manual review and import. This mirrors `zapnav-database/scripts/fetch_ocm_stations.js`, which does the same thing for OpenChargeMap data — generates a file for a human to review, never writes to the database directly.

See `README.md` for the pipeline walkthrough and known gaps (address splitting, station dedup).
