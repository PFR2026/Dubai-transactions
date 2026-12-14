"""Stage 3: merge normalised long files from every source, then build the
one-row-per-unit view with each unit's transactions side by side.

Input : any number of CSV/Parquet files already in the common schema (COLUMNS).
Output: <out>/long/year=YYYY/part.parquet   every transaction, all sources
        <out>/units_wide.parquet + units_wide.csv.gz   one row per unit
        <out>/summary_by_year_area.csv, <out>/summary_by_source.csv
Run   : python merge.py OUT_DIR file1.parquet file2.csv ...
"""
import sys, pathlib
import pandas as pd

COLUMNS = [
    "source", "source_txn_id", "date", "txn_group", "procedure", "reg_type",
    "area", "master_project", "project", "building", "unit_no", "plot_no", "dm_no",
    "property_type", "property_sub_type", "usage", "rooms", "parking",
    "size_sqft", "value_aed", "aed_per_sqft", "buyers", "sellers", "freehold",
    "unit_match", "url",
]
MAX_SIDE_BY_SIDE = 40  # wider histories are kept in full in the long file; count shows the total


def load(paths):
    frames = []
    for p in paths:
        p = pathlib.Path(p)
        df = pd.read_parquet(p) if p.suffix == ".parquet" else pd.read_csv(p, dtype=str)
        missing = [c for c in COLUMNS if c not in df.columns]
        extra = [c for c in df.columns if c not in COLUMNS]
        if extra:
            print(f"{p.name}: extra columns kept as-is: {extra}")
        for c in missing:
            df[c] = pd.NA
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for c in ("size_sqft", "value_aed", "aed_per_sqft"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    bad = df["date"].isna().sum()
    if bad:
        print(f"WARNING {bad} rows have no readable date; kept under year=unknown")
    # exact duplicates across re-runs of the same source
    before = len(df)
    df = df.drop_duplicates(subset=["source", "source_txn_id", "date", "value_aed", "unit_no", "txn_group"])
    print(f"dropped {before - len(df)} exact duplicate rows")
    return df


def unit_key(df):
    k = df[["area", "project", "building", "unit_no"]].astype("string").fillna("")
    k = k.apply(lambda s: s.str.strip().str.upper())
    return k["area"] + "|" + k["project"] + "|" + k["building"] + "|" + k["unit_no"]


def wide(df):
    u = df[df["unit_no"].notna() & (df["unit_no"].astype("string").str.strip() != "")].copy()
    if u.empty:
        return pd.DataFrame()
    u["unit_key"] = unit_key(u)
    u = u.sort_values(["unit_key", "date"])
    u["n"] = u.groupby("unit_key").cumcount() + 1
    first = u.groupby("unit_key").agg(
        area=("area", "first"), project=("project", "first"), building=("building", "first"),
        unit_no=("unit_no", "first"), plot_no=("plot_no", "first"), dm_no=("dm_no", "first"),
        property_type=("property_type", "first"), rooms=("rooms", "first"),
        size_sqft=("size_sqft", "last"), txn_count=("n", "max"),
        first_date=("date", "min"), last_date=("date", "max"),
        sources=("source", lambda s: ",".join(sorted(set(map(str, s))))))
    last_sale = (u[u["txn_group"].astype("string").str.lower().eq("sale")]
                 .groupby("unit_key").agg(last_sale_date=("date", "last"), last_sale_aed=("value_aed", "last")))
    side = u[u["n"] <= MAX_SIDE_BY_SIDE].pivot(index="unit_key", columns="n",
                                              values=["date", "txn_group", "value_aed"])
    side.columns = [f"t{n}_{f.replace('value_aed','aed').replace('txn_group','type')}" for f, n in side.columns]
    order = [f"t{n}_{f}" for n in range(1, MAX_SIDE_BY_SIDE + 1) for f in ("date", "type", "aed")]
    side = side[[c for c in order if c in side.columns]]
    out = first.join(last_sale).join(side).reset_index()
    return out


def main(out_dir, paths):
    out = pathlib.Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    df = load(paths)
    df["year"] = df["date"].dt.year.astype("Int64").astype("string").fillna("unknown")
    for y, part in df.groupby("year"):
        d = out / "long" / f"year={y}"; d.mkdir(parents=True, exist_ok=True)
        part.drop(columns="year").to_parquet(d / "part.parquet", index=False)
    w = wide(df)
    if not w.empty:
        w.to_parquet(out / "units_wide.parquet", index=False)
        w.to_csv(out / "units_wide.csv.gz", index=False, compression="gzip")
    (df.groupby(["year", "area"], dropna=False).size().rename("rows").reset_index()
       .to_csv(out / "summary_by_year_area.csv", index=False))
    (df.groupby(["source", "txn_group"], dropna=False)
       .agg(rows=("date", "size"), first=("date", "min"), last=("date", "max"),
            with_unit=("unit_no", lambda s: int(s.notna().sum())),
            with_plot=("plot_no", lambda s: int(s.notna().sum())),
            with_dm=("dm_no", lambda s: int(s.notna().sum())))
       .reset_index().to_csv(out / "summary_by_source.csv", index=False))
    print(f"long rows {len(df)}; units in wide view {len(w)}")
    return df, w


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
