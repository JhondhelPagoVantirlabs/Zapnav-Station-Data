"""
Maps stationscraper's connector labels (PlugShare's OUTLET_TYPES, DOE's free-text
connector names, etc.) down to Zapnav's fixed `connector_types` lookup table:
type1, type2, ccs1, ccs2, chademo, gbt_ac, gbt_dc, nacs.

A mapping to `None` means: no Zapnav equivalent, drop the outlet/port during
cleaning (e.g. domestic wall sockets, EU/UK plugs — not relevant to the PH market).

Tesla-labeled entries are marked best-effort: PlugShare doesn't distinguish
NACS vs. older Tesla proprietary hardware by name alone, so these need a human
spot-check before trusting them at scale.
"""

# PlugShare outlet_type id -> Zapnav connector_types.id
PLUGSHARE_OUTLET_TYPE_TO_ZAPNAV = {
    1: "type1",       # J1772
    2: "chademo",      # CHAdeMO
    3: None,           # Tesla (Roadster) - obsolete proprietary, no Zapnav equivalent
    4: None,           # NEMA 5-15 (domestic wall socket)
    5: None,           # NEMA 5-20
    6: None,           # NEMA 14-30
    7: "type2",        # Type 2 (Mennekes)
    8: None,           # NEMA 6-20
    9: None,           # NEMA 6-30
    10: None,          # NEMA 6-50
    11: None,          # NEMA 14-50
    12: None,          # NEMA TT-30
    13: "ccs1",        # CCS (SAE J1772 Combo)
    14: "ccs2",        # CCS (Type 2 Combo)
    15: None,          # Type 3 - not in Zapnav's set
    16: None,          # BS 1363 (UK)
    17: None,          # Caravan Mains Socket
    18: None,          # CEE 7/4 Schuko
    19: None,          # CEE 7/5 French
    20: None,          # CEE+ Industrial
    25: "nacs",        # Tesla Supercharger - best-effort, verify
    26: "nacs",        # Tesla (Universal) - best-effort, verify
    27: "nacs",        # NACS / Tesla
    28: "gbt_ac",      # GB/T AC
}

# Free-text connector name fragments -> Zapnav connector_types.id, for sources
# (DOE, AC Mobility, EVCharge.ph, Expressway) that don't use PlugShare's numeric
# outlet_type ids. Matched case-insensitively as substrings; check longer/more
# specific keys first (e.g. "ccs2" before "ccs").
#
# PlugShare's own stationscraper export turns out to report free-text labels
# too (e.g. "GB/T (Fast)", "J-1772"), not the numeric outlet_type ids the
# PLUGSHARE_OUTLET_TYPE_TO_ZAPNAV table above was built for - so this table is
# reused for PlugShare as well. "gb/t (fast)" must stay listed before the bare
# "gb/t" fragment: PlugShare uses plain "GB/T" for the AC variant (matching
# outlet_type 28 above, which has no separate DC id) and "GB/T (Fast)" for the
# DC-fast variant, and both strings contain "gb/t" as a substring.
TEXT_LABEL_TO_ZAPNAV = {
    "ccs2": "ccs2",
    "ccs1": "ccs1",
    "ccs (type 2": "ccs2",
    "ccs (sae": "ccs1",
    "combo 2": "ccs2",
    "combo 1": "ccs1",
    "chademo": "chademo",
    "type 2": "type2",
    "mennekes": "type2",
    "j1772": "type1",
    "j-1772": "type1",
    "type 1": "type1",
    "gb/t ac": "gbt_ac",
    "gb/t dc": "gbt_dc",
    "gbt ac": "gbt_ac",
    "gbt dc": "gbt_dc",
    "gb/t (fast)": "gbt_dc",
    # Expressway.ph writes the GB/T standard numbers spelled out with a
    # hyphen ("GB-T AC - GB/T 20234.2 (Tethered Cable)", "GB-T DC - GB/T
    # 20234.3") instead of DOE/PlugShare's plain "GB/T AC"/"GB/T DC" - these
    # two keys must stay listed before the bare "gb/t" fallback below, since
    # without them the DC variant's own string still contains "gb/t"
    # (from "GB/T 20234.3") and would silently resolve to the AC id instead.
    "gb-t ac": "gbt_ac",
    "gb-t dc": "gbt_dc",
    "gb/t": "gbt_ac",
    # Bare "GBT" (no slash/dash) - seen alongside "GB/T AC" in the same
    # Expressway.ph row, no separate AC/DC indicator of its own - best-effort
    # default to the AC id, same convention as bare "gb/t" above.
    "gbt": "gbt_ac",
    "nacs": "nacs",
    "tesla supercharger": "nacs",
}


def map_text_label(label: str) -> str | None:
    if not label:
        return None
    lowered = label.strip().lower()
    for fragment, zapnav_id in TEXT_LABEL_TO_ZAPNAV.items():
        if fragment in lowered:
            return zapnav_id
    return None
