# Staged patch for zapnav-database — not yet committed there

**This is a staging area, not a live migration.** These files are a copy of a
Supabase migration + seed addition that was written and verified against the
**local Docker** `zapnav-database` instance only. They are deliberately kept
here — outside `zapnav-database`'s own working tree — so they can't be picked
up by an unrelated `git add`/commit and pushed by anyone working in that repo
before they're reviewed and applied on purpose. This repo has no DB
connection of its own (see the scope boundary in [`../CLAUDE.md`](../CLAUDE.md));
nothing here is executed from Zapnav-Station-Data — it's reference material
for whoever applies it in `zapnav-database` directly.

## Why this exists

Auditing whether `stations.csv`/`chargers.csv` (this repo's output) can
actually be upserted into Zapnav's database surfaced two gaps in
`zapnav-database`:

1. `stations_source` had no columns for `location_type` / `operation_start` /
   `operation_end` — three fields this repo's `clean.ipynb` pipeline already
   produces (see `CLAUDE.md`'s 2026-08-25/26 contract entries) — so
   `upsert_source_station()` had no parameters to accept them and any import
   that tried would silently drop them.
2. Only `openchargemap`/`plugshare`/`internal` were registered in
   `aggregate_source_providers`. `doe`, `acmobility`, `evcharge_ph`,
   `expressway_ph` — 4 of this repo's 5 sources — were not, so
   `upsert_source_station()` would raise `Unknown or inactive provider_key`
   for every row from those sources.

## What's in this folder

- **`20260826123728_stations_source_location_type_and_hours.sql`** — adds
  `location_type` (text, checked against the same taxonomy as
  `add_location_type_column()` in `src/cleaning_rules.py`), `operation_start`,
  `operation_end` (both `time`) to `stations_source`, and replaces
  `upsert_source_station()` with a version that accepts and stores all three.
- **`seed_missing_providers.sql`** — registers `doe`/`acmobility`/
  `evcharge_ph`/`expressway_ph` in `aggregate_source_providers`. Idempotent
  (`on conflict do nothing`), safe to run standalone.
- **`20260827113000_stations_override_policy.sql`** — adds
  `stations.is_override_protected` (`boolean not null default false`,
  backfilled `true` where `source_origin = 'internal'`) and replaces
  `merge_source_to_station()` so a protected station keeps its hand-curated
  `display_name`/`display_operator`/`location` across aggregation runs — the
  lineage `station_sources` row is still written, but the incoming source is
  never promoted to primary and no display field is overwritten. `false` rows
  behave exactly as before.
- **`20260827121900_stations_zapnav_id.sql`** — adds `stations.zapnav_id`, a
  public human-readable code `ZAP-XXXXXX` (6 Crockford base32 chars, no
  I/L/O/U), `unique not null`, format-checked. Source-agnostic and immutable —
  it is an alternate lookup key, never a FK target; all joins still use
  `stations.id`. Assigned by `BEFORE INSERT` trigger `stations_set_zapnav_id`
  (via `gen_zapnav_id()`, retry-on-collision), so `merge_source_to_station()`
  picks it up unchanged. Not added to `stations_source` / `station_sources`
  (those are per-provider, pre-merge, keyed by `provider_id,
  provider_station_id`). NOTE: Postgres appends the column, so on the live
  instance it lands last; when folding into `01_schema.sql`, declare it right
  after `id`.

## Verified — local Docker only

`20260827113000_stations_override_policy.sql` was applied directly via `psql`
to the local instance (`127.0.0.1:54322`) on 2026-08-27 (6 rows backfilled to
`true`) and spot-checked: setting `is_override_protected = true` on a station,
hand-editing its `display_name`, then re-running `merge_source_to_station(
source, station, 0.95, true)` left the curated name intact and demoted the
source link to `is_primary = false`. Not applied to the real/remote Supabase
project.

`20260827121900_stations_zapnav_id.sql` was applied via `psql` on 2026-08-27:
1115 existing rows backfilled to unique valid codes, then a fresh
`run_aggregation_pipeline()` for a new source row produced `created_new_station`
with `ZAP-H2278F` auto-assigned by the trigger (functions untouched), and a
re-run of the doe/plugshare/ocm import churned no codes (still 1115 distinct).
Not applied to the real/remote Supabase project.

Both earlier files were applied to the local `supabase start` Postgres instance
(`127.0.0.1:54322`) via `pnpm run db:reset` from the `zapnav-database` repo
root, then exercised end-to-end with a throwaway import script
(`zapnav-database/scripts/test_import_station_data.py`, also untracked there)
against this repo's real `data/clean/stations.csv` / `chargers.csv`:

- **Stations: 2293/2293 succeeded**, all 5 provider_keys at 100%.
- **`location_type`/`operation_start`/`operation_end` confirmed landing
  correctly** (1420 / 392 / 392 of 2293 rows populated, matching the source
  data's own null rate — spot-checked, e.g. `Ayala Malls MarQuee → mall,
  09:00–22:00`).
- **Chargers: 3452/4929 succeeded.** The other 1477 are not failures of this
  patch — they're chargers whose parent station is still sitting in
  `station_match_candidates` with `review_status = 'pending'` (ambiguous
  cross-provider match, confidence 0.70–0.85), a separate, still-open gap:
  nothing resolves that queue automatically or via any reviewer UI yet.

**Never applied to the real/remote Supabase project.** Only the local Docker
instance has this schema right now.

## Applying this for real, when ready

This is *not* a drop-in `supabase/migrations/` file as-is — re-verify against
the current `zapnav-database` schema before applying, since other migrations
may have landed since 2026-08-26. The intended path:

1. `pnpm run db:migration:new -- stations_source_location_type_and_hours`
   from the `zapnav-database`/`Zapnav` repo root to scaffold a fresh,
   correctly-timestamped file; copy this SQL body into it (adjust if
   `stations_source` or `upsert_source_station()` have changed since).
2. Merge `seed_missing_providers.sql`'s insert values into the
   `"6. AGGREGATE SOURCE PROVIDERS"` block in
   `zapnav-database/supabase/seed.sql`, rather than adding it as a separate
   file — that block is what `pnpm run db:reset` replays.
3. `pnpm run db:reset` to replay clean from empty, `pnpm run db:diff` to
   confirm no drift, then commit both.
4. Still open after this lands: no upload service exists anywhere in
   `zapnav-api`/`zapnav-web` to actually drive `upsert_source_station()` +
   `run_aggregation_pipeline()` from an uploaded CSV — that's the next real
   gap, unrelated to this patch.
