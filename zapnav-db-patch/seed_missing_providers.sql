-- Companion to 20260826123728_stations_source_location_type_and_hours.sql.
-- Registers this repo's 4 unregistered provider_keys in
-- aggregate_source_providers. Without this, upsert_source_station() raises
-- "Unknown or inactive provider_key: <key>" for every doe/acmobility/
-- evcharge_ph/expressway_ph row - only openchargemap/plugshare/internal were
-- seeded before this.
--
-- This is a standalone extract, safe to run on its own (idempotent via
-- on conflict do nothing). The real target for this is the
-- "6. AGGREGATE SOURCE PROVIDERS" block in zapnav-database/supabase/seed.sql -
-- see README.md in this folder for the merge instructions.

insert into public.aggregate_source_providers (provider_key, provider_name, api_base_url, sync_interval_minutes) values
  ('doe',            'DOE E-Vehicle Charging Stations Directory', null, 1440),
  ('acmobility',     'ACMobility',                                 null, 1440),
  ('evcharge_ph',    'EVCharge.ph',                                null, 1440),
  ('expressway_ph',  'Expressway PH',                              null, 1440)
on conflict (provider_key) do nothing;
