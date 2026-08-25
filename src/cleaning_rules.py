"""
Cleaning rules shared across per-source notebooks. Each rule takes a raw
column (or a couple of raw columns) and returns the cleaned replacement -
kept here instead of duplicated per-notebook so a rule proven on one
source's data is trivial to reuse on another's.
"""
import pandas as pd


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
