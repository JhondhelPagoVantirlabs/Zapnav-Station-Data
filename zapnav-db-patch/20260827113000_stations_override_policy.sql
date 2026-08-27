-- stations had no way to mark a row as "hand-curated by Zapnav, do not let the
-- aggregation pipeline overwrite it". run_aggregation_pipeline() ->
-- merge_source_to_station() will rewrite a station's display_name /
-- display_operator / location from whichever source it treats as primary every
-- time a new provider's row auto-merges in. For stations Zapnav maintains
-- internally (or an aggregated station an admin has since corrected by hand)
-- that clobbers the intended data on the next aggregation run.
--
-- This adds stations.is_override_protected (boolean flag):
--   true  - protected. merge_source_to_station() records the lineage link
--           (station_sources row) so cross-source dedup still tracks the
--           match, but never overwrites the station's display fields and
--           never promotes an incoming source to primary.
--   false - default. Behaves exactly as before - the pipeline owns the
--           display fields.
--
-- Backfill: existing rows with source_origin = 'internal' become true;
-- everything else stays false. New stations created by the pipeline from a
-- source row are always false.

alter table public.stations
  add column is_override_protected boolean not null default false;

comment on column public.stations.is_override_protected is
  'When true, the station is hand-curated by Zapnav: the aggregation pipeline '
  'records lineage but never overwrites display_name/display_operator/location '
  'or reassigns primary. Default false = pipeline-owned, refreshed on every '
  'aggregation run.';

create index stations_is_override_protected_idx
  on public.stations (is_override_protected)
  where is_override_protected;

update public.stations
  set is_override_protected = true
  where source_origin = 'internal';

-- Replace merge_source_to_station() with a version that honours the flag.
-- Only two behavioural changes vs. the prior version, both gated on the target
-- station having is_override_protected = true:
--   1. the p_is_primary UPDATE of display_name/display_operator/location is
--      skipped;
--   2. the station_sources lineage row is forced is_primary = false, so an
--      incoming aggregated source can never become the primary of a locked
--      station (and a previously-primary link gets demoted).
-- The new-station INSERT path is unchanged.

create or replace function public.merge_source_to_station(p_source_id uuid, p_station_id uuid default null, p_confidence numeric default 1.0, p_is_primary boolean default false)
returns uuid language plpgsql as $$
declare
  v_station_id uuid := p_station_id; v_source public.stations_source%rowtype;
  v_address_id uuid; v_provider_key text;
  v_protected boolean; v_is_primary boolean := p_is_primary;
begin
  select * into v_source from public.stations_source where id = p_source_id;
  if v_source is null then raise exception 'Source station not found: %', p_source_id; end if;
  select provider_key into v_provider_key from public.aggregate_source_providers where id = v_source.provider_id;

  if v_station_id is null then
    insert into public.addresses (street_no, street, barangay, city, province, country)
    values (v_source.street_no, v_source.street, v_source.barangay, v_source.city, v_source.province, coalesce(v_source.country,'Philippines'))
    returning id into v_address_id;

    insert into public.stations (name, display_name, display_operator, address_id, location, connector_summary, power_summary, access_type, status, source_origin, station_type, payment_scope, popularity_score, search_count)
    values (v_source.station_name, v_source.station_name, v_source.operator_name, v_address_id, v_source.location, v_source.connector_types,
      jsonb_build_object('max_kw', v_source.power_kw), coalesce(v_source.access_type,'public'),
      case v_source.station_status when 'active' then 'active' when 'maintenance' then 'maintenance' else 'offline' end,
      v_provider_key, 'third_party', 'third_party_only', 0, 0)
    returning id into v_station_id;
  else
    select is_override_protected into v_protected from public.stations where id = v_station_id;
    if v_protected then
      v_is_primary := false;
    elsif p_is_primary then
      update public.stations set display_name = v_source.station_name, display_operator = v_source.operator_name, location = v_source.location, updated_at = now() where id = v_station_id;
    end if;
  end if;

  insert into public.station_sources (station_id, source_id, provider_id, provider_station_id, confidence_score, is_primary)
  values (v_station_id, p_source_id, v_source.provider_id, v_source.provider_station_id, p_confidence, v_is_primary)
  on conflict (station_id, source_id) do update set confidence_score = excluded.confidence_score, is_primary = excluded.is_primary, merged_at = now();

  return v_station_id;
end;
$$;
