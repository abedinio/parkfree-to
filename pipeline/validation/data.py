"""Load in-scope tickets, address points and the street network for validation."""
from __future__ import annotations

import time
from pathlib import Path

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd

from ..streets import CRS_M
from . import codebook
from .geocode import Geocoder, form_of

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data" / "work"
OUT = WORK / "validation"
RAW = ROOT / "data" / "raw"
NORM_SQL = "upper(trim(regexp_replace(replace(infraction_description, '\"', ''), '\\s+', ' ', 'g')))"


def ticket_glob(years) -> list[str]:
    return [str(RAW / "tickets" / str(y) / "*.csv") for y in years]


def load_tickets(years=(2023, 2024, 2025), descriptions: list[str] | None = None, sample: int | None = None,
                 seed: int = 42) -> pd.DataFrame:
    """In-scope tickets (codebook families other than out_of_scope), one row per ticket."""
    cb = codebook.load()
    keep = descriptions or [k for k, e in cb.items() if e["family"] != "out_of_scope"]
    files = ", ".join(f"'{g}'" for g in ticket_glob(years) if list(Path(g).parent.glob("*.csv")))
    lst = ", ".join("'" + k.replace("'", "''") + "'" for k in keep)
    samp = f"using sample {int(sample)} rows (reservoir, {seed})" if sample else ""
    c = duckdb.connect()
    df = c.sql(f"""
        select date_of_infraction::varchar d, lpad(trim(time_of_infraction::varchar), 4, '0') hhmm,
               {NORM_SQL} descr, trim(infraction_code::varchar) code,
               coalesce(upper(trim(location1)), '') l1, coalesce(upper(trim(location2)), '') l2,
               coalesce(upper(trim(location3)), '') l3, coalesce(upper(trim(location4)), '') l4,
               upper(trim(province)) prov
        from read_csv([{files}], all_varchar=true, ignore_errors=true, union_by_name=true,
                      normalize_names=true, header=true)
        where date_of_infraction is not null and {NORM_SQL} in ({lst})
        {samp}""").df()
    ts = pd.to_datetime(df.d + df.hhmm, format="%Y%m%d%H%M", errors="coerce")
    df = df[ts.notna()].copy()
    df["ts"] = ts[ts.notna()]
    ent = {k: e for k, e in cb.items()}
    df["entry"] = df.descr.map(lambda d: ent[d]["id"]).astype("int16")
    df["family"] = df.descr.map(lambda d: ent[d]["family"]).astype("category")
    df["code"] = df.descr.map(lambda d: ent[d]["code"]).astype("category")
    for col in ("l1", "l3", "prov", "descr"):
        df[col] = df[col].astype("category")
    return df.drop(columns=["d", "hhmm"]).reset_index(drop=True)


def address_points() -> pd.DataFrame:
    c = duckdb.connect()
    a = c.sql(f"""select ADDRESS_NUMBER number, LINEAR_NAME_FULL street, try_cast(CENTRELINE_ID as bigint) cid,
                         WARD_NAME ward, CENTRELINE_SIDE city_side,
                         try_cast(regexp_extract(geometry, '\\[\\[?\\s*([-0-9.]+),', 1) as double) lon,
                         try_cast(regexp_extract(geometry, '\\[\\[?\\s*[-0-9.]+,\\s*([-0-9.]+)', 1) as double) lat
                  from read_csv('{RAW / "address_points.csv"}', all_varchar=true)
                  where CENTRELINE_ID is not null and ADDRESS_NUMBER is not null""").df()
    a = a.dropna(subset=["cid", "lon", "lat"])
    pts = gpd.GeoSeries(gpd.points_from_xy(a.lon, a.lat), crs=4326).to_crs(CRS_M)
    a["x"], a["y"] = pts.x.values, pts.y.values
    a["cid"] = a.cid.astype("int64")
    a["number"] = a.number.astype(str).str.strip().str.upper()
    return a


def edges() -> gpd.GeoDataFrame:
    e = gpd.read_parquet(WORK / "edges.parquet")
    e.index = e.index.astype("int64")
    return e


def geocoder() -> Geocoder:
    t = time.time()
    g = Geocoder(edges(), address_points())
    print(f"geocoder ready ({time.time() - t:.0f}s, {len(g.addr):,} addresses, {len(g.names):,} street names)", flush=True)
    return g


def ward_of_cid(g: Geocoder) -> dict[int, str]:
    a = g.address_table
    w = a.groupby("cid").ward.agg(lambda s: s.mode().iat[0] if len(s.mode()) else None)
    return {int(k): v for k, v in w.items()}


def geocode_tickets(t: pd.DataFrame, g: Geocoder) -> pd.DataFrame:
    """Adds geocode columns to tickets (by unique location)."""
    locs = t[["l1", "l2", "l3", "l4"]].astype(str).drop_duplicates().reset_index(drop=True)
    tt = time.time()
    r = g.run(locs)
    r["form_written"] = [form_of(*x) for x in locs.itertuples(index=False)]
    print(f"geocoded {len(locs):,} unique locations in {time.time() - tt:.0f}s", flush=True)
    wc = ward_of_cid(g)
    miss = r.ward.isna() & r.cid.notna()
    r.loc[miss, "ward"] = r.loc[miss, "cid"].map(lambda c: wc.get(int(c)))
    key = ["l1", "l2", "l3", "l4"]
    out = t.astype({k: str for k in key}).merge(r, on=key, how="left")
    out["muni"] = out.cid.map(lambda c: g.edges.muni.get(int(c)) if c == c and c is not None else None)
    for col in ("side", "side_source", "form", "geo_conf", "addr_side", "fail", "ward", "form_written", "muni"):
        out[col] = out[col].astype("category")
    for col in key:
        out[col] = out[col].astype("category")
    return out


def old_address_index(g: Geocoder) -> pd.DataFrame:
    """The old qa.py index: exact 'NUMBER STREET' string, first point wins."""
    a = g.address_table.copy()
    a["k"] = (a.number.astype(str) + " " + a.street.astype(str)).str.upper()
    return a.drop_duplicates("k")[["k", "cid", "side", "m", "ward"]]
