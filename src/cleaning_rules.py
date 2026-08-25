"""
Cleaning rules shared across per-source notebooks. Each rule takes a raw
column (or a couple of raw columns) and returns the cleaned replacement -
kept here instead of duplicated per-notebook so a rule proven on one
source's data is trivial to reuse on another's.
"""
import collections

import pandas as pd

from src.connector_mapping import map_text_label


def split_evcs_modes(modes: str) -> tuple[bool, bool]:
    """'AC, DC' -> (has_ac=True, has_dc=True). Case-insensitive, handles
    missing/empty values. Both DOE and ACMobility export this as one
    comma-separated string; splitting into two booleans is easier to
    filter/aggregate on than substring-matching a string column."""
    if not isinstance(modes, str) or not modes.strip():
        return False, False
    parts = {p.strip().upper() for p in modes.split(',') if p.strip()}
    return 'AC' in parts, 'DC' in parts


def add_ac_dc_columns(df: pd.DataFrame, source_col: str = 'evcs_modes',
                       after_col: str = 'region') -> pd.DataFrame:
    """Replaces `source_col` with two boolean columns, has_ac / has_dc,
    positioned right after `after_col` instead of tacked on at the end."""
    df = df.copy()
    modes = df[source_col].apply(split_evcs_modes)
    df['has_ac'] = modes.apply(lambda t: t[0])
    df['has_dc'] = modes.apply(lambda t: t[1])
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


def flag_likely_operating(df: pd.DataFrame, mode_col: str = 'evcs_modes',
                           protocol_col: str = 'charging_protocols',
                           mode_keywords: tuple = ('Mode 3', 'Mode 4')) -> pd.DataFrame:
    """Adds `likely_operating`: True only when BOTH a commercial charging
    mode AND a real connector type are present - two independent signals
    agreeing is a much stronger indicator of a genuine, currently-operating
    station than either alone. Doesn't drop any rows - False rows (missing
    data, or a mode claim with no matching real connector) stay in the data,
    just flagged as lower-confidence for suggestion-worthiness rather than
    silently discarded."""
    df = df.copy()
    df['likely_operating'] = (
        df[mode_col].apply(lambda m: has_commercial_mode(m, mode_keywords))
        & df[protocol_col].apply(has_real_connector)
    )
    return df
