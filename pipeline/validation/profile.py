"""Phase 0: profile the parking-ticket files (no model involved).

Writes data/work/validation/profile.md and profile.json. Usage: python -m pipeline.validation.profile
"""
from __future__ import annotations

import json
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[2]
GLOB = str(ROOT / "data" / "raw" / "tickets" / "*" / "*.csv")
OUT = ROOT / "data" / "work" / "validation"


def connect():
    c = duckdb.connect()
    c.sql(f"""create or replace table raw as
        select substr(date_of_infraction::varchar, 1, 4) yr, regexp_extract(filename, 'Parking_Tags_Data_(20[0-9][0-9])', 1) fyr,
               date_of_infraction::varchar d, trim(infraction_code::varchar) code,
               trim(infraction_description) descr, lpad(trim(time_of_infraction::varchar), 4, '0') hhmm,
               upper(trim(location1)) l1, upper(trim(location2)) l2, upper(trim(location3)) l3, upper(trim(location4)) l4,
               upper(trim(province)) prov, set_fine_amount::varchar fine
        from read_csv('{GLOB}', all_varchar=true, ignore_errors=true, union_by_name=true,
                      normalize_names=true, filename=true, header=true)
        where date_of_infraction is not null""")
    return c


def md_table(df, cols=None) -> list[str]:
    cols = cols or list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df[cols].itertuples(index=False):
        out.append("| " + " | ".join("" if v is None else (f"{v:,}" if isinstance(v, int) else (f"{v:.2%}" if isinstance(v, float) else str(v).replace("|", "/"))) for v in row) + " |")
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    c = connect()
    res = {}
    L = ["# Parking tickets: profile", "", "Built by `python -m pipeline.validation.profile` from `data/raw/tickets/*/*.csv`.", ""]

    total = c.sql("select count(*) from raw").fetchall()[0][0]
    res["total"] = total
    yr = c.sql("select yr, count(*)::int n, min(d) first, max(d) last from raw group by 1 order by 1").df()
    L += ["## Tickets per year", "", *md_table(yr), ""]
    # rows whose date doesn't match the file year, and bad dates/times
    bad = c.sql("""select count(*) filter (where fyr <> yr)::int wrong_year,
                          count(*) filter (where try_strptime(d, '%Y%m%d') is null)::int bad_date,
                          count(*) filter (where try_cast(hhmm as int) is null or try_cast(hhmm as int) % 100 > 59 or try_cast(hhmm as int) > 2359)::int bad_time
                   from raw""").df()
    L += ["Data quality: " + ", ".join(f"{k} {int(v):,}" for k, v in bad.iloc[0].items()), ""]
    res["quality"] = {k: int(v) for k, v in bad.iloc[0].items()}

    mon = c.sql("select substr(d,1,6) ym, count(*)::int n from raw group by 1 order by 1").df()
    L += ["## Tickets per month", "", *md_table(mon), ""]
    res["per_month"] = dict(zip(mon.ym, map(int, mon.n)))

    prov = c.sql("""select coalesce(prov,'(blank)') province, count(*)::int n, count(*)/sum(count(*)) over () share
                    from raw group by 1 order by 2 desc limit 8""").df()
    L += ["## Plate province", "", *md_table(prov), ""]
    res["province"] = dict(zip(prov.province, map(int, prov.n)))

    codes = c.sql("""select code, descr description, count(*)::int n, count(*)/sum(count(*)) over () share,
                            string_agg(distinct yr, ',' order by yr) AS yrs
                     from raw group by 1, 2 order by n desc""").df()
    res["codes"] = [dict(code=r.code, description=r.description, n=int(r.n), share=float(r.share), years=r.yrs) for r in codes.itertuples()]
    multi = c.sql("select code, count(distinct descr)::int k from raw group by 1 having k > 1 order by 1").df()
    L += [f"## Infraction codes ({len(codes)} distinct code + description pairs)", "",
          f"Codes with more than one description: {', '.join(multi.code) if len(multi) else 'none'}.", "",
          *md_table(codes), ""]

    for col in ("l1", "l3"):
        dist = c.sql(f"select coalesce({col},'(blank)') AS val, count(*)::int n, count(*)/sum(count(*)) over () share from raw group by 1 order by 2 desc limit 25").df()
        L += [f"## location{col[1]} values (top 25)", "", *md_table(dist), ""]
        res[col] = dict(zip(dist.val, map(int, dist.n)))

    # how location1..4 combine: shape of each field
    shape = """case when {c} is null or {c} = '' then '-'
                    when regexp_matches({c}, '^[0-9]+[A-Z]?(-[0-9]+[A-Z]?)? [A-Z0-9]') then '<num> <street>'
                    when regexp_matches({c}, '^REAR ') then 'REAR <...>'
                    when regexp_matches({c}, '^[0-9]') then '<num...>'
                    else '<street>' end"""
    pat = c.sql(f"""select coalesce(l1,'-') l1, {shape.format(c='l2')} AS l2_shape, coalesce(l3,'-') l3, {shape.format(c='l4')} AS l4_shape,
                           count(*)::int n, count(*)/sum(count(*)) over () share,
                           any_value(concat_ws(' | ', coalesce(l1,''), coalesce(l2,''), coalesce(l3,''), coalesce(l4,''))) AS example
                    from raw group by 1,2,3,4 order by n desc limit 30""").df()
    L += ["## Top 30 location patterns (location1, shape of location2, location3, shape of location4)", "", *md_table(pat), ""]
    res["patterns"] = [dict(l1=r.l1, l2=r.l2_shape, l3=r.l3, l4=r.l4_shape, n=int(r.n), share=float(r.share), example=r.example) for r in pat.itertuples()]

    l2 = c.sql(f"""select {shape.format(c='l2')} shape, count(*)::int n, count(*)/sum(count(*)) over () share,
                          any_value(l2) AS example from raw group by 1 order by 2 desc""").df()
    L += ["## Shape of location2", "", *md_table(l2), ""]
    res["l2_shape"] = dict(zip(l2.shape, map(int, l2.n)))

    form = """case when l1 in ('N/S','S/S','E/S','W/S') and l3 in ('N/O','S/O','E/O','W/O') then 'side + offset'
                   when l1 in ('N/S','S/S','E/S','W/S') then 'side only'
                   when l1 in ('N/O','S/O','E/O','W/O') then 'offset'
                   when l1 = 'R/O' then 'rear of address'
                   when regexp_matches(coalesce(l2,''), '^[0-9]') and (l1 in ('NR','AT','OPP','NEAR') or l1 is null) then 'address (' || coalesce(l1,'blank') || ')'
                   else 'other' end"""
    bycode = c.sql(f"""with x as (select code, {form} AS form from raw),
                           top as (select code from raw group by 1 order by count(*) desc limit 25)
                      select x.code, form, count(*)::int n from x join top using (code) group by 1, 2""").df()
    piv = bycode.pivot_table(index="code", columns="form", values="n", aggfunc="sum", fill_value=0)
    piv = piv.div(piv.sum(axis=1), axis=0)
    piv["n"] = bycode.groupby("code").n.sum()
    piv = piv.sort_values("n", ascending=False).reset_index()
    cols = ["code", "n"] + [c for c in piv.columns if c not in ("code", "n")]
    piv["n"] = piv["n"].astype(int)
    L += ["## Location form by infraction code (top 25 codes, share of each code's tickets)", "", *md_table(piv[cols]), ""]
    res["form_by_code"] = {r["code"]: {k: (float(v) if k != "n" else int(v)) for k, v in r.items() if k != "code"} for r in piv[cols].to_dict("records")}

    (OUT / "profile.md").write_text("\n".join(L) + "\n")
    (OUT / "profile.json").write_text(json.dumps(res, indent=1))
    print(f"{total:,} tickets profiled -> {OUT / 'profile.md'}")


if __name__ == "__main__":
    main()
