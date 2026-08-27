"""Throwaway: drive upsert_source_station + run_aggregation_pipeline against the
local Docker Supabase DB using the doe/plugshare/ocm merged export, then insert
chargers by resolving station_id via station_sources. Local instance only.
"""
import csv, sys, collections
import psycopg2

DSN = "host=127.0.0.1 port=54322 dbname=postgres user=postgres password=postgres"
BASE = r"C:\Workarea\github\Zapnav-Station-Data\data\clean\doe_plugshare_ocm"
VALID_CONN = {"type1","type2","ccs1","ccs2","chademo","gbt_ac","gbt_dc","nacs"}

def n(v):
    v = (v or "").strip()
    return v or None

def num(v):
    v = (v or "").strip()
    return float(v) if v else None

conn = psycopg2.connect(DSN)
conn.autocommit = False
cur = conn.cursor()

# snapshot
def counts():
    cur.execute("""select
        (select count(*) from stations_source),
        (select count(*) from stations),
        (select count(*) from chargers),
        (select count(*) from station_sources),
        (select count(*) from station_match_candidates)""")
    return cur.fetchone()

before = counts()

actions = collections.Counter()
station_errors = []
source_id_by_key = {}

with open(f"{BASE}/stations.csv", encoding="utf-8") as f:
    rows = list(csv.DictReader(f))

for i, r in enumerate(rows):
    conns = [c for c in (r["connector_types"] or "").split("|") if c in VALID_CONN] or None
    try:
        cur.execute(
            """select upsert_source_station(
                %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                r["provider_key"], r["provider_station_id"], r["station_name"],
                num(r["latitude"]), num(r["longitude"]),
                n(r["operator_name"]), n(r["street_no"]), n(r["street"]),
                n(r["barangay"]), n(r["city"]), n(r["province"]),
                "Philippines", conns, num(r["power_kw"]),
                n(r["access_type"]) or "public", n(r["station_status"]) or "active",
                None, n(r["source_updated_at"]),
                n(r["location_type"]), n(r["operation_start"]), n(r["operation_end"]),
            ),
        )
        sid = cur.fetchone()[0]
        source_id_by_key[(r["provider_key"], r["provider_station_id"])] = sid
        cur.execute("select run_aggregation_pipeline(%s)", (sid,))
        res = cur.fetchone()[0]
        actions[res.get("action", "?")] += 1
        conn.commit()
    except Exception as e:
        conn.rollback()
        station_errors.append((r["provider_key"], r["provider_station_id"], str(e).splitlines()[0]))

print(f"stations processed: {len(rows)}  ok: {sum(actions.values())}  errors: {len(station_errors)}")
for a, c in actions.most_common():
    print(f"  {a}: {c}")
for e in station_errors[:15]:
    print("  ERR", e)

# ---- chargers ----
with open(f"{BASE}/chargers.csv", encoding="utf-8") as f:
    crows = list(csv.DictReader(f))

ch_ok = 0
ch_no_station = 0
ch_err = []
for r in crows:
    cur.execute(
        """select ss.station_id
           from station_sources ss
           join aggregate_source_providers p on p.id = ss.provider_id
           where p.provider_key = %s and ss.provider_station_id = %s
           limit 1""",
        (r["provider_key"], r["provider_station_id"]),
    )
    row = cur.fetchone()
    if not row:
        ch_no_station += 1
        continue
    station_id = row[0]
    ct = n(r["connector_type_id"])
    if ct not in VALID_CONN:
        ct = None
    try:
        cur.execute(
            """insert into chargers (station_id, serial_no, connector_type_id, speed_kw,
                                     default_fee_type, default_price, status)
               values (%s,%s,%s,%s,%s,%s,'pending')
               on conflict (serial_no) do update set
                 station_id = excluded.station_id,
                 connector_type_id = excluded.connector_type_id,
                 speed_kw = excluded.speed_kw,
                 default_price = excluded.default_price,
                 updated_at = now()""",
            (
                station_id, r["serial_no"], ct, num(r["speed_kw"]),
                "per_kwh", num(r["default_price"]) or 0,
            ),
        )
        conn.commit()
        ch_ok += 1
    except Exception as e:
        conn.rollback()
        ch_err.append((r["serial_no"], str(e).splitlines()[0]))

print(f"\nchargers processed: {len(crows)}  ok: {ch_ok}  parent-not-merged: {ch_no_station}  errors: {len(ch_err)}")
for e in ch_err[:15]:
    print("  ERR", e)

after = counts()
labels = ["stations_source", "stations", "chargers", "station_sources", "station_match_candidates"]
print("\n            table |   before |    after |   delta")
for l, b, a in zip(labels, before, after):
    print(f"{l:>17} | {b:8} | {a:8} | {a-b:+7}")

# breakdown of match candidate review_status
cur.execute("select review_status, count(*) from station_match_candidates group by review_status order by 2 desc")
print("\nstation_match_candidates by review_status:")
for s, c in cur.fetchall():
    print(f"  {s}: {c}")

# location_type / hours landing
cur.execute("""select
    count(*) filter (where location_type is not null),
    count(*) filter (where operation_start is not null),
    count(*) from stations_source
    where provider_id in (select id from aggregate_source_providers where provider_key in ('doe','plugshare','openchargemap'))""")
lt, oh, tot = cur.fetchone()
print(f"\ndoe/plugshare/ocm stations_source: {tot}  location_type set: {lt}  operation_start set: {oh}")

cur.close()
conn.close()
