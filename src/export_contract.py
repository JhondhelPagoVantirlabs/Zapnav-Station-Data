"""
Builds the two-CSV export contract (stations.csv + chargers.csv) documented
in CLAUDE.md from a cleaned per-source dataframe. Source-agnostic: takes
`provider_key` as an argument rather than hardcoding one source, so DOE/
PlugShare/etc. can reuse this once their own clean.ipynb reaches this stage.
"""
import pandas as pd

from src.connector_mapping import map_text_label

_AC_CONNECTOR_IDS = {'type1', 'type2', 'gbt_ac'}
_DC_CONNECTOR_IDS = {'ccs1', 'ccs2', 'chademo', 'gbt_dc', 'nacs'}

# Power tiers we can explode into individual charger rows, in the shape
# ACMobility's raw export happens to use: acp_* = AC ports at that many kW,
# dcp_* = DC ports at that many kW. Other sources will need their own list.
ACM_AC_TIERS = [('acp_7', 7), ('acp_22', 22), ('acp_60', 60)]
ACM_DC_TIERS = [('dcp_120', 120), ('dcp_240', 240), ('dcp_480', 480)]


def _mapped_connector_types(charging_protocols: str) -> list[str]:
    if not isinstance(charging_protocols, str) or not charging_protocols.strip():
        return []
    mapped = [map_text_label(p) for p in charging_protocols.split(',')]
    return [m for m in dict.fromkeys(mapped) if m]  # dedup, drop unmapped (None)


def build_stations_csv(df: pd.DataFrame, provider_key: str,
                        status_map: dict, street_col: str = 'address',
                        street_no_col: str = None,
                        power_col: str = 'max_power_kw') -> pd.DataFrame:
    """One row per station. `status_map` translates this source's raw status
    values (e.g. ACMobility's 'Operational'/'Not Operational'/'Unknown') to
    Zapnav's 'active'/'maintenance'/'offline' vocabulary - required, not
    optional, because merge_source_to_station() on the Zapnav side treats
    anything that isn't exactly 'active' or 'maintenance' as 'offline'.
    `street_col`/`street_no_col`/`power_col` let a source point at whatever
    column already holds a passthrough address string / unit-bldg number /
    max power - pass None for any the source doesn't have (e.g. ACMobility
    has no separate building-number field, DOE has no power rating)."""
    out = pd.DataFrame({
        'provider_key': provider_key,
        'provider_station_id': df['station_id'],
        'station_name': df['name'],
        # Inferred venue category (mall, hotel, gas_station, ...) from
        # add_location_type_column() in cleaning_rules.py - None for any
        # source/row that didn't run that rule or found no keyword match,
        # never a guessed value. Not yet in upsert_source_station()'s
        # parameter list on the Zapnav side, same as operation_start/end
        # below - rides along inert until that function is extended.
        'location_type': df.get('location_type'),
        'latitude': df['latitude'],
        'longitude': df['longitude'],
        'operator_name': None,
        'street_no': df[street_no_col] if street_no_col else None,
        # Address isn't split into street components beyond street_no yet
        # (known gap) - the rest of the raw address goes into `street` as a
        # passthrough rather than being silently dropped.
        'street': df[street_col] if street_col else None,
        'barangay': df['barangay'],
        'city': df['city'],
        'province': df['province'],
        'connector_types': df['charging_protocols'].apply(_mapped_connector_types).str.join('|'),
        'power_kw': df[power_col] if power_col else None,
        'access_type': 'public',
        'station_status': df['station_status'].map(status_map).fillna('offline'),
        # Every source reports this flag natively (DOE/ACMobility's own
        # open247 column; PlugShare's own open247 field from its API) - a
        # straight boolean passthrough, not inferred like operation_start/end
        # below.
        'open247': df['open247'].astype(bool) if 'open247' in df.columns else None,
        # 24/7 stations: both null. Non-24/7: 09:00-22:00 if the station
        # looks mall-hosted (see add_operating_hours_columns() in
        # cleaning_rules.py), else null - not yet in upsert_source_station()'s
        # signature on the Zapnav side, so these ride along inert until that
        # function is extended to accept them.
        'operation_start': df.get('operation_start'),
        'operation_end': df.get('operation_end'),
        'source_updated_at': df['scraped_at'],
    })
    return out


def _explode_station_chargers(row: pd.Series) -> list[dict]:
    """One station row -> a list of charger dicts, one per physical port,
    using the AC/DC power-tier counts where they reconcile with
    total_chargepoints, falling back to a single undifferentiated group
    otherwise. Connector type per port is best-effort: ACM's raw export
    doesn't say which specific connector standard belongs to which tier, so
    we cycle through the station's mapped connector types for that AC/DC
    side. Rows with zero known ports are skipped, not fabricated.

    Sources without ACMobility's acp_*/dcp_* tier columns (e.g. DOE) always
    take the fallback branch - `row.get(col)` reads as 0 for any column
    that isn't there, so this doesn't require a per-source variant."""
    connector_types = _mapped_connector_types(row['charging_protocols'])
    ac_types = [c for c in connector_types if c in _AC_CONNECTOR_IDS] or [None]
    dc_types = [c for c in connector_types if c in _DC_CONNECTOR_IDS] or [None]

    tier_sum = sum(int(row.get(col) or 0) for col, _kw in ACM_AC_TIERS + ACM_DC_TIERS)
    chargers = []
    ac_i = dc_i = 0

    if tier_sum > 0:
        for col, kw in ACM_AC_TIERS:
            for _ in range(int(row.get(col) or 0)):
                chargers.append({'connector_type_id': ac_types[ac_i % len(ac_types)], 'speed_kw': kw})
                ac_i += 1
        for col, kw in ACM_DC_TIERS:
            for _ in range(int(row.get(col) or 0)):
                chargers.append({'connector_type_id': dc_types[dc_i % len(dc_types)], 'speed_kw': kw})
                dc_i += 1
    elif int(row.get('total_chargepoints') or 0) > 0:
        # No tier breakdown available - fall back to one undifferentiated
        # group at the station's known max power (None if the source
        # doesn't report one, e.g. DOE), split across AC+DC types.
        all_types = (ac_types if ac_types != [None] else []) + (dc_types if dc_types != [None] else [])
        all_types = all_types or [None]
        for i in range(int(row.get('total_chargepoints'))):
            chargers.append({'connector_type_id': all_types[i % len(all_types)], 'speed_kw': row.get('max_power_kw')})

    return chargers


def build_chargers_csv(df: pd.DataFrame, provider_key: str) -> pd.DataFrame:
    """One row per physical port, FK'd to a station via provider_station_id."""
    rows = []
    for _, station in df.iterrows():
        for port_index, charger in enumerate(_explode_station_chargers(station), start=1):
            rows.append({
                'provider_key': provider_key,
                'provider_station_id': station['station_id'],
                'port_index': port_index,
                'serial_no': f"{provider_key}-{station['station_id']}-{port_index}",
                'connector_type_id': charger['connector_type_id'],
                'speed_kw': charger['speed_kw'],
                'default_fee_type': 'per_kwh',
                'default_price': station['price_min'],
            })
    return pd.DataFrame(rows, columns=[
        'provider_key', 'provider_station_id', 'port_index', 'serial_no',
        'connector_type_id', 'speed_kw', 'default_fee_type', 'default_price',
    ])
