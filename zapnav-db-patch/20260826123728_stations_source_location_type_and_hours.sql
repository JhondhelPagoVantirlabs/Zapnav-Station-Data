-- stations_source was missing 3 columns that Zapnav-Station-Data's clean.ipynb
-- pipeline already produces in stations.csv: location_type (venue category,
-- keyword-inferred), operation_start/operation_end (24h opening hours,
-- mall-keyword-gated). Both existing since CLAUDE.md's 2026-08-25/26 contract
-- but never given a column to land in or a parameter on upsert_source_station() -
-- they were silently dropped by any import that tried to pass them.
--
-- location_type gets a check constraint against the fixed taxonomy from
-- add_location_type_column() in Zapnav-Station-Data/src/cleaning_rules.py,
-- same spirit as station_status's existing check. operation_start/end use
-- `time`, matching the existing time_start/time_end columns on
-- charger_rate_schedules rather than storing them as free text.

alter table public.stations_source
  add column location_type  text check (location_type is null or location_type in (
    'mall', 'hotel', 'gas_station', 'golf_club', 'bank', 'dealership',
    'grocery', 'hospital', 'government', 'casino_resort', 'university',
    'residential', 'office', 'parking', 'transport_terminal', 'restaurant_cafe'
  )),
  add column operation_start time,
  add column operation_end   time;

comment on column public.stations_source.location_type is
  'Venue category inferred by the source pipeline from station name/address keywords. Null when no keyword matched - never a guessed value.';
comment on column public.stations_source.operation_start is
  'Opening time, local. Null for 24/7 stations or sources/rows with no basis to infer hours.';
comment on column public.stations_source.operation_end is
  'Closing time, local. Null for 24/7 stations or sources/rows with no basis to infer hours.';

create or replace function public.upsert_source_station(
  p_provider_key text, p_provider_station_id text, p_station_name text,
  p_latitude double precision, p_longitude double precision,
  p_operator_name text default null, p_street_no text default null,
  p_street text default null, p_barangay text default null,
  p_city text default null, p_province text default null,
  p_country text default 'Philippines', p_connector_types text[] default null,
  p_power_kw numeric default null, p_access_type text default 'public',
  p_station_status text default 'active', p_raw_payload jsonb default null,
  p_source_updated_at timestamptz default null,
  p_location_type text default null,
  p_operation_start time default null,
  p_operation_end time default null
)
returns uuid language plpgsql as $$
declare v_provider_id uuid; v_source_id uuid; v_location geography;
begin
  select id into v_provider_id from public.aggregate_source_providers where provider_key = p_provider_key and is_active = true;
  if v_provider_id is null then raise exception 'Unknown or inactive provider_key: %', p_provider_key; end if;

  v_location := ST_SetSRID(ST_MakePoint(p_longitude, p_latitude), 4326)::geography;

  insert into public.stations_source (
    provider_id, provider_station_id, station_name, operator_name, location,
    street_no, street, barangay, city, province, country, connector_types, power_kw,
    access_type, station_status, raw_payload, normalized_text, source_updated_at, updated_at,
    location_type, operation_start, operation_end
  ) values (
    v_provider_id, p_provider_station_id, p_station_name, p_operator_name, v_location,
    p_street_no, p_street, p_barangay, p_city, p_province, coalesce(p_country, 'Philippines'),
    p_connector_types, p_power_kw, coalesce(p_access_type,'public'), coalesce(p_station_status,'active'),
    p_raw_payload, public.normalize_station_text(p_station_name), p_source_updated_at, now(),
    p_location_type, p_operation_start, p_operation_end
  )
  on conflict (provider_id, provider_station_id) do update set
    station_name = excluded.station_name, operator_name = excluded.operator_name,
    location = excluded.location, street_no = excluded.street_no, street = excluded.street,
    barangay = excluded.barangay, city = excluded.city, province = excluded.province,
    country = excluded.country, connector_types = excluded.connector_types, power_kw = excluded.power_kw,
    access_type = excluded.access_type, station_status = excluded.station_status,
    raw_payload = excluded.raw_payload, normalized_text = excluded.normalized_text,
    source_updated_at = excluded.source_updated_at, updated_at = now(),
    location_type = excluded.location_type, operation_start = excluded.operation_start,
    operation_end = excluded.operation_end
  returning id into v_source_id;

  return v_source_id;
end;
$$;
