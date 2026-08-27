-- stations had no short, human-readable identifier - only the uuid PK, which is
-- fine for joins/relationships but unusable in a support ticket, an admin URL,
-- a CSV a human eyeballs, or read aloud on a call. This adds stations.zapnav_id:
-- a public, non-enumerable code in the form  ZAP-XXXXXX  where XXXXXX is 6
-- Crockford base32 chars (0-9 A-Z minus I L O U - no ambiguous glyphs).
--
--   * Source-agnostic. A stations row is a MERGED entity (up to 4 providers on
--     the local data); baking one provider id into its permanent identity would
--     misrepresent that and rot when the primary source changes. Provider
--     lineage already lives in station_sources (provider_id, provider_station_id
--     per contributing source) and in chargers.serial_no - nothing is lost.
--   * Immutable once assigned - safe to print on signage / bake into a URL / QR.
--   * unique not null. It is an ALTERNATE LOOKUP KEY, never a foreign-key target
--     - every relationship/join still goes through stations.id (uuid).
--   * Assigned by a BEFORE INSERT trigger, so run_aggregation_pipeline() ->
--     merge_source_to_station()'s `insert into stations` picks it up with no
--     change to those functions. Explicitly-supplied values pass through.
--   * ~1.07 billion codes (32^6). gen_zapnav_id() retries on collision; the
--     unique constraint is the hard backstop. A concurrent-insert race could
--     still pick the same unchecked value and fail the constraint - acceptable
--     at this insert rate; revisit with an advisory lock if bulk-insert
--     concurrency grows.
--   * NOT added to stations_source (staging) or station_sources (lineage):
--     those are keyed by (provider_id, provider_station_id) and exist per
--     provider, pre-merge. zapnav_id identifies the aggregated station only.
--
-- Column placement: Postgres appends new columns, so on this live instance
-- zapnav_id lands last. When this is folded into zapnav-database/01_schema.sql
-- for real, declare it immediately after `id` in the create table statement so
-- the two identifiers sit together on a fresh db:reset.

-- 1. add nullable first (function below references the column)
alter table public.stations add column zapnav_id text;

-- 2. generator: ZAP- + 6 Crockford base32 chars, retry until unused
create or replace function public.gen_zapnav_id()
returns text language plpgsql as $$
declare
  alphabet constant text := '0123456789ABCDEFGHJKMNPQRSTVWXYZ';  -- no I L O U
  candidate text;
  i int;
begin
  loop
    candidate := 'ZAP-';
    for i in 1..6 loop
      candidate := candidate || substr(alphabet, 1 + floor(random() * 32)::int, 1);
    end loop;
    exit when not exists (select 1 from public.stations where zapnav_id = candidate);
  end loop;
  return candidate;
end;
$$;

-- 3. trigger: fill zapnav_id on insert when not explicitly provided
create or replace function public.set_zapnav_id()
returns trigger language plpgsql as $$
begin
  if new.zapnav_id is null then
    new.zapnav_id := public.gen_zapnav_id();
  end if;
  return new;
end;
$$;

create trigger stations_set_zapnav_id
  before insert on public.stations
  for each row execute function public.set_zapnav_id();

-- 4. backfill existing rows one statement at a time so each gen_zapnav_id()
--    call sees the codes assigned by prior iterations in this transaction
do $$
declare r record;
begin
  for r in select id from public.stations where zapnav_id is null loop
    update public.stations set zapnav_id = public.gen_zapnav_id() where id = r.id;
  end loop;
end $$;

-- 5. lock it down
alter table public.stations
  alter column zapnav_id set not null,
  add constraint stations_zapnav_id_key unique (zapnav_id),
  add constraint stations_zapnav_id_format_check
    check (zapnav_id ~ '^ZAP-[0-9A-HJKMNP-TV-Z]{6}$');

comment on column public.stations.zapnav_id is
  'Public human-readable station code, ZAP-XXXXXX (Crockford base32). Immutable '
  'alternate lookup key - unique, never a FK target. Assigned by trigger '
  'stations_set_zapnav_id on insert. All joins still use stations.id (uuid).';
