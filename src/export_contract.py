"""
Builds the two-CSV export contract (stations.csv + chargers.csv) documented
in CLAUDE.md from a cleaned per-source dataframe. Source-agnostic: takes
`provider_key` as an argument rather than hardcoding one source, so DOE/
PlugShare/etc. can reuse this once their own clean.ipynb reaches this stage.
"""
import os

import pandas as pd

from src.connector_mapping import map_text_label

_AC_CONNECTOR_IDS = {'type1', 'type2', 'gbt_ac'}
_DC_CONNECTOR_IDS = {'ccs1', 'ccs2', 'chademo', 'gbt_dc', 'nacs'}

# Power tiers we can explode into individual charger rows, in the shape
# ACMobility's raw export happens to use: acp_* = AC ports at that many kW,
# dcp_* = DC ports at that many kW. Other sources will need their own list.
ACM_AC_TIERS = [('acp_7', 7), ('acp_22', 22), ('acp_60', 60)]
ACM_DC_TIERS = [('dcp_120', 120), ('dcp_240', 240), ('dcp_480', 480)]


# Placeholder operator strings some sources emit when they don't actually
# know the operator (EVCharge's "Unknown operator", Expressway's
# "(Unknown Operator)", OpenChargeMap's "(Unknown Operator)"). Scrubbed to
# None so the export never carries a fake operator name - same posture as
# location_type / operating hours: a real value or null, never a guess.
_OPERATOR_SENTINELS = {'unknown', 'unknown operator', 'n/a', 'none', 'null'}


def _clean_operator_name(value) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    normalized = stripped.strip('()').strip().lower()
    if normalized in _OPERATOR_SENTINELS:
        return None
    return stripped


def _mapped_connector_types(charging_protocols: str) -> list[str]:
    if not isinstance(charging_protocols, str) or not charging_protocols.strip():
        return []
    mapped = [map_text_label(p) for p in charging_protocols.split(',')]
    return [m for m in dict.fromkeys(mapped) if m]  # dedup, drop unmapped (None)


def build_stations_csv(df: pd.DataFrame, provider_key: str,
                        status_map: dict, street_col: str = 'address',
                        street_no_col: str = None,
                        power_col: str = 'max_power_kw',
                        updated_at_col: str = 'scraped_at',
                        operator_col: str = None) -> pd.DataFrame:
    """One row per station. `status_map` translates this source's raw status
    values (e.g. ACMobility's 'Operational'/'Not Operational'/'Unknown') to
    Zapnav's 'active'/'maintenance'/'offline' vocabulary - required, not
    optional, because merge_source_to_station() on the Zapnav side treats
    anything that isn't exactly 'active' or 'maintenance' as 'offline'.
    `street_col`/`street_no_col`/`power_col` let a source point at whatever
    column already holds a passthrough address string / unit-bldg number /
    max power - pass None for any the source doesn't have (e.g. ACMobility
    has no separate building-number field, DOE has no power rating).
    `updated_at_col` is the column feeding `source_updated_at` - defaults to
    `scraped_at` (the only timestamp DOE/ACMobility/EVCharge/Expressway carry),
    but a source that reports its own per-record last-updated time (e.g.
    OpenChargeMap's `source_updated`) should point this at that column
    instead, since it's the more accurate freshness signal.
    `operator_col` points at the raw column holding the network/operator name
    for sources that ship one (EVCharge/Expressway/OpenChargeMap's
    `operator_name`); pass None for sources that don't (DOE, ACMobility and
    PlugShare have no operator field at all). Placeholder values like
    "Unknown operator" / "(Unknown Operator)" are scrubbed to null rather
    than passed through - see `_clean_operator_name`."""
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
        'operator_name': (df[operator_col].map(_clean_operator_name)
                          if operator_col else None),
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
        # Tri-state (True / False / null) as resolved by
        # cleaning_rules.resolve_open247() in each source's notebook: True
        # only when the source states 24/7, False only when it states a
        # limited schedule, null when it doesn't say (never coerced - "not
        # known to be 24/7" stays distinct from "known to close"). Sources
        # with no flag and no hours field (EVCharge, Expressway,
        # OpenChargeMap) don't set the column, so it stays null for them.
        'open247': df['open247'] if 'open247' in df.columns else None,
        # 24/7 stations: both null. Non-24/7: 09:00-22:00 if the station
        # looks mall-hosted (see add_operating_hours_columns() in
        # cleaning_rules.py), else null - not yet in upsert_source_station()'s
        # signature on the Zapnav side, so these ride along inert until that
        # function is extended to accept them.
        'operation_start': df.get('operation_start'),
        'operation_end': df.get('operation_end'),
        'source_updated_at': df[updated_at_col],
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


_CHARGER_COLUMNS = [
    'provider_key', 'provider_station_id', 'port_index', 'serial_no',
    'connector_type_id', 'speed_kw', 'default_fee_type', 'default_price',
]


def build_chargers_from_connectors(stations_df: pd.DataFrame,
                                   connectors_df: pd.DataFrame,
                                   provider_key: str,
                                   station_id_col: str = 'station_id',
                                   type_col: str = 'connector_type',
                                   power_col: str = 'power_kw',
                                   qty_col: str = 'quantity') -> pd.DataFrame:
    """Same output contract as build_chargers_csv() - one row per physical
    port, identical `serial_no` / `default_fee_type` / `default_price` logic -
    but the port list comes from a real per-connector table the source ships
    (station_id, connector_type, power_kw, quantity) rather than being
    reconstructed from a per-station point count. Use this only for a source
    whose connector file actually carries per-port power (OpenChargeMap's
    does; DOE's chargepoints file does not, so DOE stays on build_chargers_csv
    and its fallback explode).

    - Only connectors whose station survived cleaning (is present in
      `stations_df`) are emitted, so the result never references a station
      missing from stations.csv.
    - A connector label that doesn't map to a real Zapnav connector type
      (connector_mapping.map_text_label) is skipped - same junk-drop posture
      as everywhere else in the pipeline.
    - `quantity` < 1 / missing is treated as 1 physical port.
    - Per-port `speed_kw` falls back to the station's `max_power_kw` when the
      per-connector value is missing.
    """
    keep_ids = set(stations_df[station_id_col])
    price_by_id = (stations_df.set_index(station_id_col)['price_min'].to_dict()
                   if 'price_min' in stations_df.columns else {})
    maxkw_by_id = (stations_df.set_index(station_id_col)['max_power_kw'].to_dict()
                   if 'max_power_kw' in stations_df.columns else {})

    rows = []
    for station_id, group in connectors_df.groupby(station_id_col, sort=False):
        if station_id not in keep_ids:
            continue
        port_index = 0
        for _, conn in group.iterrows():
            connector_type_id = map_text_label(str(conn[type_col]))
            if not connector_type_id:
                continue
            raw_qty = conn[qty_col]
            qty = int(raw_qty) if pd.notna(raw_qty) and int(raw_qty) >= 1 else 1
            speed_kw = conn[power_col] if pd.notna(conn[power_col]) else maxkw_by_id.get(station_id)
            for _ in range(qty):
                port_index += 1
                rows.append({
                    'provider_key': provider_key,
                    'provider_station_id': station_id,
                    'port_index': port_index,
                    'serial_no': f"{provider_key}-{station_id}-{port_index}",
                    'connector_type_id': connector_type_id,
                    'speed_kw': speed_kw,
                    'default_fee_type': 'per_kwh',
                    'default_price': price_by_id.get(station_id),
                })
    return pd.DataFrame(rows, columns=_CHARGER_COLUMNS)


def write_export_xlsx(stations_df: pd.DataFrame, chargers_df: pd.DataFrame,
                      path: str) -> str:
    """Write the export contract as a single .xlsx workbook with two sheets,
    `stations` and `chargers`, replacing the earlier stations.csv/chargers.csv
    pair. Same column shapes, same ordering dependency (stations before
    chargers on the Zapnav side) - only the container changes. `path` is the
    full workbook path (its parent dir is created if missing); returns it."""
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with pd.ExcelWriter(path, engine='openpyxl') as writer:
        stations_df.to_excel(writer, sheet_name='stations', index=False)
        chargers_df.to_excel(writer, sheet_name='chargers', index=False)
    return path


def read_export_xlsx(path: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Inverse of write_export_xlsx() - read an export workbook back into
    (stations_df, chargers_df). Used by the merge notebooks to concatenate
    per-source workbooks."""
    sheets = pd.read_excel(path, sheet_name=['stations', 'chargers'],
                           engine='openpyxl')
    return sheets['stations'], sheets['chargers']
