"""
Cleaning rules shared across per-source notebooks. Each rule takes a raw
column (or a couple of raw columns) and returns the cleaned replacement -
kept here instead of duplicated per-notebook so a rule proven on one
source's data is trivial to reuse on another's.
"""
import collections
import re

import pandas as pd

from src.connector_mapping import map_text_label


def split_evcs_modes(modes: str) -> tuple[bool, bool]:
    """'AC, DC' -> (has_ac=True, has_dc=True). Case-insensitive, handles
    missing/empty values. ACMobility exports this as one comma-separated
    string of plain 'AC'/'DC' tokens. DOE's evcs_modes is shaped
    differently (IEC 61851 mode terminology, e.g. 'Mode 3 (AC)') - use
    split_doe_modes() for that source instead, not this one."""
    if not isinstance(modes, str) or not modes.strip():
        return False, False
    parts = {p.strip().upper() for p in modes.split(',') if p.strip()}
    return 'AC' in parts, 'DC' in parts


def split_doe_modes(modes: str) -> tuple[bool, bool]:
    """DOE's evcs_modes uses IEC 61851 mode terminology ('Mode 3 (AC)',
    'Mode 4 (DC)', or plain 'Mode 1'/'Mode 2' with no AC/DC suffix at all)
    rather than ACMobility's plain 'AC'/'DC' tokens. Modes 1-3 are all AC
    (household socket, in-cable control box, or dedicated AC EVSE) - only
    Mode 4 is DC. Handles missing/empty values."""
    if not isinstance(modes, str) or not modes.strip():
        return False, False
    has_ac = any(m in modes for m in ('Mode 1', 'Mode 2', 'Mode 3'))
    has_dc = 'Mode 4' in modes
    return has_ac, has_dc


def add_ac_dc_columns(df: pd.DataFrame, source_col: str = 'evcs_modes',
                       after_col: str = 'region',
                       splitter=split_evcs_modes,
                       drop_source: bool = True) -> pd.DataFrame:
    """Adds two boolean columns, has_ac / has_dc, positioned right after
    `after_col` instead of tacked on at the end. Drops `source_col` unless
    `drop_source=False` - pass a source-appropriate `splitter` (e.g.
    split_doe_modes for DOE) since the raw shape isn't the same across
    sources."""
    df = df.copy()
    modes = df[source_col].apply(splitter)
    df['has_ac'] = modes.apply(lambda t: t[0])
    df['has_dc'] = modes.apply(lambda t: t[1])
    if drop_source:
        df = df.drop(columns=[source_col])

    cols = [c for c in df.columns if c not in ('has_ac', 'has_dc')]
    insert_at = cols.index(after_col) + 1 if after_col in cols else len(cols)
    cols[insert_at:insert_at] = ['has_ac', 'has_dc']
    return df[cols]


def rename_columns(df: pd.DataFrame, mapping: dict) -> pd.DataFrame:
    """Renames columns per an explicit {old: new} mapping, values untouched.
    Deliberately generic rather than a named per-column rule - the same raw
    column name can mean different things across sources (e.g. ACMobility's
    evcs_classification is really operational status, DOE's evcs_classification
    is a facility-type category), so callers must supply their own
    source-specific mapping instead of reusing one blindly."""
    return df.rename(columns=mapping)


def strip_protocol_labels(df: pd.DataFrame, junk_labels, col: str = 'charging_protocols') -> pd.DataFrame:
    """Removes specific junk tokens (comm protocols, generic plug names,
    etc.) from a comma-separated connector-list column, keeping the row and
    whatever real values remain - e.g. 'AC Outlet, CCS Combo 2, GB/T DC'
    with junk_labels=['AC Outlet'] becomes 'CCS Combo 2, GB/T DC'. Rows
    whose entire list is junk should already have been excluded by an
    operating-signal filter before this runs; this rule only cleans rows
    that have real data mixed in with junk, it doesn't drop rows itself."""
    df = df.copy()
    junk_set = set(junk_labels)

    def clean(value):
        if not isinstance(value, str):
            return value
        parts = [p.strip() for p in value.split(',') if p.strip() not in junk_set]
        return ', '.join(parts)

    df[col] = df[col].apply(clean)
    return df


def filter_by_value(df: pd.DataFrame, col: str, keep_values) -> pd.DataFrame:
    """Keeps only rows where `col` is one of `keep_values`, dropping the
    rest. Generic on purpose - e.g. DOE's evcs_classification distinguishes
    real EV charging stations (CUCS) from battery-swap facilities (BSS),
    which don't belong in an EV-car charging network at all regardless of
    anything else true about the row."""
    if isinstance(keep_values, str):
        keep_values = [keep_values]
    return df[df[col].isin(keep_values)].reset_index(drop=True)


def fix_city_province(df: pd.DataFrame, corrections: dict,
                       id_col: str = 'station_id') -> pd.DataFrame:
    """Overwrites `city`/`province` for specific rows via an explicit
    {row_id: (city, province)} map. For rows where the source data has a
    sub-area name and the real city swapped across the two columns - e.g.
    ACMobility's B126: city='Alabang' (a district within Muntinlupa),
    province='Muntinlupa City' (the actual city, one column over). Too few
    and too inconsistent in shape to catch with a general rule, so each
    gets called out explicitly and is reviewable in a diff before import."""
    df = df.copy()
    for row_id, (city, province) in corrections.items():
        mask = df[id_col] == row_id
        df.loc[mask, 'city'] = city
        df.loc[mask, 'province'] = province
    return df


_PROVINCE_ALIASES = {
    'metropolitan manila': 'metro manila',
}


def normalize_province_names(df: pd.DataFrame,
                              province_col: str = 'province') -> pd.DataFrame:
    """Collapses spelling variants of the same province (e.g. 'Cebu' vs
    'Cebu Province', 'Metropolitan Manila' vs 'Metro Manila') to whichever
    form appears most often in the data, then lowercases the column. Ties
    (e.g. one row each of 'Quezon' / 'Quezon Province') go to the longer,
    suffixed form. A small alias table covers variants that aren't plain
    'X'/'X Province' suffix pairs."""
    df = df.copy()
    raw = df[province_col].astype(str)
    aliased = raw.apply(lambda v: _PROVINCE_ALIASES.get(v.strip().lower(), v))

    def base(value: str) -> str:
        b = value.lower().replace('province of ', '')
        return b.replace(' province', '').strip()

    counts = aliased.value_counts()
    groups = collections.defaultdict(list)
    for value in counts.index:
        groups[base(value)].append(value)

    canonical = {}
    for variants in groups.values():
        best = max(variants, key=lambda v: (counts[v], len(v)))
        canonical.update({v: best for v in variants})

    df[province_col] = aliased.map(canonical).str.lower()
    return df


def normalize_city_names(df: pd.DataFrame, city_col: str = 'city',
                          province_col: str = 'province') -> pd.DataFrame:
    """Collapses spelling variants of the same city within the same
    province (e.g. 'Baguio' vs 'Baguio City') to whichever form appears
    most often for that (base name, province) pair, then lowercases the
    column. Scoped by province so two real places that share a base name
    in different provinces (e.g. San Fernando, Pampanga vs San Fernando
    City, La Union) are never merged into one. Run after
    `normalize_province_names` so grouping uses the canonical province."""
    df = df.copy()
    base = df[city_col].str.lower().str.replace(' city', '', regex=False).str.strip()
    group_key = list(zip(base, df[province_col]))

    best_per_group: dict = {}
    variant_counts = collections.Counter(zip(group_key, df[city_col]))
    for (key, variant), n in variant_counts.items():
        current = best_per_group.get(key)
        if current is None or (n, len(variant)) > (current[1], len(current[0])):
            best_per_group[key] = (variant, n)

    df[city_col] = [best_per_group[k][0] for k in group_key]
    df[city_col] = df[city_col].str.lower()
    return df


# Derived by scanning actual DOE/ACMobility station names for common
# Philippine mall-brand substrings (see doe/clean.ipynb Rule 6 markdown for
# the data scan this came from). Deliberately whole-word matched, not raw
# substring - see MALL_NAME_PATTERN below for why that matters ('SM' as a
# raw substring false-positives on 'SMI - Riverside' (a sugar mill), 'SMDC'
# (SM's condo brand, not a mall), and 'Dasmariñas' (contains 'sm' mid-word)).
MALL_KEYWORDS = (
    'SM', 'Ayala', 'Mall', 'Robinsons', 'Gaisano', 'Shangri-La', 'Glorietta',
    'Greenbelt', 'Abreeza', 'Festival', 'Trinoma', 'Megamall', 'Centrio',
    'Solenad', 'Vertis', 'Nustar', 'Puregold', 'Town Center', 'MOA',
    'S Maison', 'NEPOMART', 'Landers Superstore', 'Walter Mart', 'NCCC',
    'Landmark', 'Uptown',
)

MALL_NAME_PATTERN = re.compile(
    '|'.join(r'\b' + re.escape(k) + r'\b' for k in MALL_KEYWORDS), re.IGNORECASE)


def is_mall_location(*values, pattern: re.Pattern = MALL_NAME_PATTERN) -> bool:
    """True if any of `values` (station name, address, unit/bldg, street,
    etc.) contains a Philippine mall-brand keyword as a whole word. Whole-
    word matching only, never raw substring - see MALL_KEYWORDS docstring."""
    return any(isinstance(v, str) and pattern.search(v) for v in values)


_OPEN_24_7_PAT = re.compile(
    r'24\s*/\s*7|24\s*x\s*7|\b24\s*(?:h|hr|hrs|hour|hours)\b|\bopen\s*24\b|^\s*24\s*$',
    re.IGNORECASE)
_DAY_PREFIX_PAT = re.compile(r'\b(mon|tue|wed|thu|fri|sat|sun)\b', re.IGNORECASE)
_CLOCK_PAT = re.compile(r'\d{1,2}\s*[:.]\s*\d{2}|\d{1,2}\s*(?:am|pm)', re.IGNORECASE)


def _hours_text_says_24_7(text: str):
    """Three-way read of one operating-hours string:
    True  - describes round-the-clock operation,
    False - describes a limited schedule (a clock range, a 'Closed' day,
            'mall hours', 'office hours', 'by appointment', ...),
    None  - no usable hours information in the string (empty / NaN).

    A structured 'Mon ...; Tue ...; ...' schedule (DOE, PlugShare's
    `opening_hours_detail`) is 24/7 only when every listed day is explicitly
    a full day; anything with a clock or a closed day is False."""
    if not isinstance(text, str) or not text.strip():
        return None
    t = text.strip()
    day_parts = [p.strip() for p in re.split(r'[;\n]', t)
                 if _DAY_PREFIX_PAT.match(p.strip())]
    if day_parts:
        return all(re.search(r'24\s*h', p, re.IGNORECASE) for p in day_parts)
    if _OPEN_24_7_PAT.search(t) and not _CLOCK_PAT.search(t):
        return True
    return False


_OPEN247_TRUTHY = {'1', 'true', 't', 'yes', 'y'}


def resolve_open247(df: pd.DataFrame, flag_col: str = None,
                    hours_cols=()) -> pd.Series:
    """Tri-state `open247`, returned as an object Series of True / False / pd.NA:

    - True  - the source states the station is open 24/7: an explicit truthy
      24/7 flag, or an operating-hours string that resolves to all-day-every-day.
    - False - the source states a limited schedule: a clock range, a 'Closed'
      day, 'mall hours', 'office hours', etc. in one of `hours_cols`.
    - pd.NA - the source doesn't say. A missing or zero flag with nothing in
      `hours_cols` to back it up lands here, NOT on False: "not known to be
      24/7" is a weaker claim than "known to close", and the export keeps the
      two distinct (see CLAUDE.md).

    `hours_cols` outrank `flag_col` when they disagree - a concrete schedule
    is stronger evidence than a single bit. Pass whichever a source actually
    has: DOE / ACMobility `operating_hours`; PlugShare `opening_hours_detail`
    then `hours`. EVCharge / Expressway / OpenChargeMap carry neither a flag
    nor an hours field, so they don't call this at all and `open247` stays
    null for every one of their rows."""
    hours_cols = [c for c in hours_cols if c in df.columns]
    have_flag = bool(flag_col) and flag_col in df.columns

    def per_row(row):
        for col in hours_cols:
            verdict = _hours_text_says_24_7(row[col])
            if verdict is not None:
                return verdict
        if have_flag:
            val = row[flag_col]
            if pd.notna(val) and str(val).strip().lower() in _OPEN247_TRUTHY:
                return True
        return pd.NA

    return df.apply(per_row, axis=1).astype(object)


def add_operating_hours_columns(df: pd.DataFrame, open247_col: str = 'open247',
                                 mall_check_cols=('name',),
                                 after_col: str = None,
                                 default_start: str = '09:00',
                                 default_end: str = '22:00') -> pd.DataFrame:
    """Adds operation_start/operation_end (24h 'HH:MM' strings) right after
    `after_col` (defaults to `open247_col` itself).

    - open247 rows: None/None - a station open 24/7 has no meaningful start
      or end.
    - non-24/7 rows whose `mall_check_cols` (name, address/unit-bldg/street/
      subdivision - not barangay, brand names don't live there) match a
      Philippine mall keyword (see MALL_KEYWORDS): `default_start`-
      `default_end` (typical mall hours), since the source doesn't report
      per-station hours but a mall-hosted station's hours can be reasonably
      inferred from the mall itself.
    - all other non-24/7 rows: None/None - no real basis to guess hours for
      a hotel, condo, dealership, gas station, etc., so left unknown rather
      than defaulted.

    This is a stated assumption standing in for real per-station hours, not
    scraped fact."""
    df = df.copy()
    after_col = after_col or open247_col
    # NA (unknown-whether-24/7) is gated the same as False here - a mall with
    # unknown hours still plausibly keeps mall hours. This only affects the
    # operation_start/end guess; open247 itself keeps its real tri-state.
    is_247 = df[open247_col].fillna(False).astype(bool)
    is_mall = df.apply(
        lambda row: is_mall_location(*(row.get(c) for c in mall_check_cols)),
        axis=1)
    apply_default = (~is_247) & is_mall

    df['operation_start'] = None
    df['operation_end'] = None
    df.loc[apply_default, 'operation_start'] = default_start
    df.loc[apply_default, 'operation_end'] = default_end

    cols = [c for c in df.columns if c not in ('operation_start', 'operation_end')]
    insert_at = cols.index(after_col) + 1 if after_col in cols else len(cols)
    cols[insert_at:insert_at] = ['operation_start', 'operation_end']
    return df[cols]


# Location-type keyword taxonomy, derived by scanning DOE's and ACMobility's
# raw station names for recognizable venue-brand patterns (see the chat
# history in this repo's PR/commit for the actual name lists scanned - no
# separate ticket system). Stored as an insertion-ordered dict and checked in
# that exact order, first match wins - more specific/rarer brand vocab is
# listed before generic words like 'Mall'/'Hotel' that would otherwise
# swallow it. Two concrete cases this ordering exists for:
#   - 'Ayala Center Cebu' must resolve to 'mall' (via 'Ayala'), not fall
#     through to some later 'office'/'Center' bucket - so 'mall' is checked
#     well before any generic '...Center' keyword.
#   - 'Shangri-La Plaza, Mandaluyong' (a mall) vs 'Makati Shangri-La' / 'EDSA
#     Shangri-La' (hotels) - 'Shangri-La Plaza' is listed as its own 'mall'
#     keyword so it wins for the Plaza variant; plain 'Shangri-La' (no
#     'Plaza') only reaches the 'hotel' bucket's generic keyword.
#
# Deliberately conservative: a name with no recognizable brand keyword gets
# `None`, never a guessed category or an 'unknown' placeholder string - same
# "stated assumption, not scraped fact" posture as MALL_KEYWORDS/
# add_operating_hours_columns() below. Known gaps, left as None on purpose
# rather than force-fit into a bucket: unbranded/independent venues (a
# standalone hotel or gas station with no recognizable chain name), and
# genuinely ambiguous names with no venue cue at all (e.g. ACMobility's
# 'BOSCH', 'Reach', 'INEC').
LOCATION_TYPE_KEYWORDS = {
    'hospital': ('Hospital', 'Medical Center'),
    'university': ('University', 'Campus', 'Techno Hub', 'Technohub'),
    'casino_resort': ('Casino', 'City Of Dreams', 'Okada Manila'),
    'golf_club': ('Golf', 'Country Club'),
    'bank': ('BPI', 'RBC', 'UnionBank', 'HSBC Centre'),
    'dealership': ('Dealership', 'Car Service', 'Toyota', 'Ford', 'BYD', 'KIA',
                   'Gerweiss Motors'),
    'mall': MALL_KEYWORDS + ('Shangri-La Plaza', 'Century City Mall', 'Power Plant Mall',
                             'Eastwood Mall', 'Uptown Mall', 'Uptown Parade',
                             'Venice Grand Canal Mall', 'Lucky Chinatown Mall', 'CB Mall'),
    'hotel': ('Hotel', 'Inn', 'Resort', 'Suites', 'Microtel', 'Citadines', 'Somerset',
              'Shangri-La', 'Bed & Breakfast', 'BnB'),
    'grocery': ('Landers Superstore', 'Puregold', 'Prince Hypermart', 'Prince SuperStore',
                'Prince Warehouse', 'NEPOMART'),
    'gas_station': ('Shell', 'Caltex', 'Total', 'PTT', 'Gasoline Station', 'Gas Station',
                     'Seaoil', 'Phoenix Fuels', 'Petron', 'Petroleum'),
    'government': ('City Hall', 'Department of Energy', 'Camp Aguinaldo'),
    'residential': ('Condominium', 'Residences', 'Avida Towers'),
    'office': ('Corporate Center', 'Office Tower', 'Business Center', 'Stock Exchange',
               'Technology Center', 'Technology Tower'),
    'parking': ('Carpark', 'Parking'),
    'transport_terminal': ('Transport Terminal', 'PITX'),
    'restaurant_cafe': ('Starbucks',),
}

_LOCATION_TYPE_PATTERNS = {
    category: re.compile('|'.join(r'\b' + re.escape(k) + r'\b' for k in keywords), re.IGNORECASE)
    for category, keywords in LOCATION_TYPE_KEYWORDS.items()
}


def classify_location_type(*values):
    """Returns the first LOCATION_TYPE_KEYWORDS category (checked in
    definition order) whose keyword appears as a whole word across `values`
    (station name, address, etc. - joined into one search string), or `None`
    if nothing matches. Never guesses a category for an unrecognized name -
    see LOCATION_TYPE_KEYWORDS docstring for the ordering rationale and the
    stated gaps this leaves as None."""
    text = ' '.join(v for v in values if isinstance(v, str))
    if not text:
        return None
    for category, pattern in _LOCATION_TYPE_PATTERNS.items():
        if pattern.search(text):
            return category
    return None


def add_location_type_column(df: pd.DataFrame, name_cols=('name',),
                              after_col: str = None) -> pd.DataFrame:
    """Adds `location_type` (see LOCATION_TYPE_KEYWORDS for the taxonomy and
    match-order rationale), inferred from keyword matches against
    `name_cols` (e.g. `('name', 'address')`). Positioned right after
    `after_col` (defaults to the first of `name_cols`). Rows with no
    recognizable brand keyword get `None`, not a guessed category or an
    'unknown' placeholder - same posture as add_operating_hours_columns()."""
    df = df.copy()
    after_col = after_col or name_cols[0]

    df['location_type'] = df.apply(
        lambda row: classify_location_type(*(row.get(c) for c in name_cols)), axis=1)

    cols = [c for c in df.columns if c != 'location_type']
    insert_at = cols.index(after_col) + 1 if after_col in cols else len(cols)
    cols[insert_at:insert_at] = ['location_type']
    return df[cols]


def has_commercial_mode(modes: str, keywords: tuple = ('Mode 3', 'Mode 4')) -> bool:
    """True if any of `keywords` appears in the raw mode string. Default
    keywords target DOE's IEC 61851 mode terminology - Mode 3 (dedicated AC
    EVSE) and Mode 4 (dedicated DC fast charging) are real, purpose-built
    commercial charging equipment, unlike Mode 1 (a household socket) or
    Mode 2 (a portable in-cable control box, still just a household
    socket)."""
    if not isinstance(modes, str):
        return False
    return any(k in modes for k in keywords)


def has_real_connector(protocols: str) -> bool:
    """True if at least one comma-separated value in `protocols` maps to a
    real Zapnav connector type via connector_mapping.map_text_label -
    filters out junk that leaked into a connector-label field (OCPP/comm-
    protocol names, generic plug descriptors, etc. - see DOE's raw
    charging_protocols)."""
    if not isinstance(protocols, str) or not protocols.strip():
        return False
    return any(map_text_label(p) for p in protocols.split(','))


def filter_operating_stations(df: pd.DataFrame, mode_col: str = 'evcs_modes',
                               protocol_col: str = 'charging_protocols',
                               mode_keywords: tuple = ('Mode 3', 'Mode 4')) -> pd.DataFrame:
    """Drops rows that don't clear both bars: a commercial charging mode
    AND a real connector type both present - two independent signals
    agreeing is a much stronger indicator of a genuine, currently-operating
    station than either alone. Rows failing this (missing data, or a mode
    claim with no matching real connector) are removed from the output
    entirely, not just flagged."""
    keep = (
        df[mode_col].apply(lambda m: has_commercial_mode(m, mode_keywords))
        & df[protocol_col].apply(has_real_connector)
    )
    return df[keep].reset_index(drop=True)
