"""Nightly: put tonight's new and changed Property Finder rows INTO the existing year files (newest version wins).

The year files live on the year-files branch (checked out at YF, e.g. ./yf) in the Drive layout:
  Sales/Residential/Sales Residential 2026.parquet ... Rentals/Commercial/Rentals Commercial 2026.parquet
plus manifest.json. A file's version goes up only when its rows really change; the Google script in the
palmfieldsrealty account (drive_script/DriveUpdater.gs) then copies it into the existing Drive file in
Experimentations, Integrations and Master backup. A new file is made only for a year with no file yet when that
year is the current year (the first 2027 transaction makes the 2027 files). Rows dated in an earlier year that has
no file on the branch are counted in the summary as "not placed" and left in the raw data.

Usage: python year_files.py YF [RUN_DATE]
"""
import datetime as dt, gzip, hashlib, json, os, pathlib, sys
from zoneinfo import ZoneInfo
import pandas as pd, pyarrow as pa, pyarrow.parquet as pq

COMBOS = [("sold", "residential"), ("sold", "commercial"), ("rented", "residential"), ("rented", "commercial"),
          ("sold_bulk", "residential"), ("sold_bulk", "commercial"), ("rented_bulk", "residential"), ("rented_bulk", "commercial")]
BULK_FILE = {"sold_bulk": "Bulk deals/Bulk deals Sales.parquet", "rented_bulk": "Bulk deals/Bulk deals Rentals.parquet"}
CHUNK = 16 * 1024 * 1024    # the Google script moves big files in pieces this size (a multiple of 256 KB)
DATES = ["transactionDate", "previousTransactionDate", "contractStartDate", "contractEndDate"]
FLOATS = ["price", "pricePerSqft", "plotArea", "builtupArea", "previousPrice", "priceChangePercent", "rentalYieldPercent"]
INTS = ["bedrooms", "completionYear", "parkingCount", "timesTraded", "bulkDealSize"]
BOOLS = ["isBulkTransaction", "showLink"]
SALE_KEY = ["transactionDate", "locationId", "propertyNumber", "price", "propertyType", "plotArea", "builtupArea", "propertyId"]


def rel_path(cat, usage, year):
    top = "Sales" if cat == "sold" else "Rentals"
    return f"{top}/{usage.capitalize()}/{top} {usage.capitalize()} {year}.parquet"


def typed(rows, cols, cat, usage):
    bulk = cat.endswith("_bulk")
    df = pd.DataFrame(rows)
    # same values as the delivered files: year files say sale / rental, the bulk deals files say sold / rented
    df["category"] = cat.replace("_bulk", "") if bulk else ("sale" if cat == "sold" else "rental"); df["usage"] = usage
    for c in cols:
        if c not in df: df[c] = None
    df = df[cols]
    for c in DATES:
        if c in df: df[c] = pd.to_datetime(df[c].str[:10] if bulk else df[c], errors="coerce").dt.date
    for c in FLOATS:
        if c in df: df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
    for c in INTS:
        if c in df: df[c] = (pd.to_numeric(df[c], errors="coerce").round() if bulk else pd.to_numeric(df[c], errors="coerce")).astype("Int64")
    for c in BOOLS:
        if c in df: df[c] = df[c].astype("boolean")
    for c in df.columns:
        if df[c].dtype == object and c not in DATES:
            df[c] = df[c].map(lambda v: None if v is None or (isinstance(v, float) and pd.isna(v)) else
                              (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)))
    df["id"] = df["id"].astype(str)
    return df


def order(df, cat):
    by = ["transactionDate", "bulkDealId", "propertyNumber"] if cat.endswith("_bulk") else ["locationId", "propertyNumber", "transactionDate"]
    return df.sort_values(by, na_position="last").reset_index(drop=True)


def chunks(b):
    return [{"start": i, "len": len(b[i:i + CHUNK]), "sha256": hashlib.sha256(b[i:i + CHUNK]).hexdigest()}
            for i in range(0, len(b), CHUNK)]


def write(df, schema, path, meta):
    t = pa.Table.from_pandas(df, preserve_index=False, schema=schema.remove_metadata())
    t = t.replace_schema_metadata(meta)
    tmp = str(path) + ".tmp"
    pq.write_table(t, tmp, compression="brotli", compression_level=11, row_group_size=max(1, t.num_rows),
                   use_dictionary=True, data_page_size=1 << 20)
    back = pq.read_table(tmp)
    assert back.num_rows == len(df) and back.schema.names == schema.names
    assert [str(f.type) for f in back.schema] == [str(f.type) for f in schema]
    os.replace(tmp, path)


def merge(path, rows, cat, usage, year):
    """rows: tonight's rows for this year, in pull order (later wins). Returns a report; rewrites path only on a real change."""
    old_t = pq.read_table(path); old = old_t.to_pandas(); cols = list(old.columns)
    latest = {}
    for x in rows:
        latest[str(x["id"])] = x
    new = typed(list(latest.values()), cols, cat, usage)
    old["id"] = old["id"].astype(str)
    keep = old[~old["id"].isin(set(new["id"]))]
    merged = pd.concat([keep, new], ignore_index=True)
    dups = 0
    if cat == "sold":   # one row per identical sale, as in the delivered files (the older row stays)
        k = [c for c in SALE_KEY if c in merged]
        d = merged.astype({c: str for c in k})[k].duplicated(keep="first")
        dups = int(d.sum()); merged = merged[~d.values]
    merged = order(merged, cat)
    assert merged["id"].is_unique
    lost = set(old["id"]) - set(merged["id"])
    assert not lost, f"{len(lost)} old rows would be lost"
    a = old.sort_values("id").reset_index(drop=True); b = merged.sort_values("id").reset_index(drop=True)
    if len(a) == len(b) and a.astype(str).equals(b.astype(str)):
        return {"rows": len(old), "added": 0, "changed": False}
    meta = {k.decode(): v.decode() for k, v in (old_t.schema.metadata or {}).items() if k != b"pandas"}
    meta.update(rows=str(len(merged)), updated=dt.date.today().isoformat())
    write(merged, old_t.schema, path, meta)
    return {"rows": len(merged), "added": len(merged) - len(old), "changed": True}


def create(path, rows, cat, usage, year, schema_from):
    """A new year: same columns and types as the newest file of the same kind."""
    ref = pq.read_table(schema_from)
    latest = {}
    for x in rows:
        latest[str(x["id"])] = x
    df = typed(list(latest.values()), list(ref.schema.names), cat, usage)
    if cat == "sold":
        k = [c for c in SALE_KEY if c in df]
        df = df[~df.astype({c: str for c in k})[k].duplicated(keep="first").values]
    df = order(df, cat)
    path.parent.mkdir(parents=True, exist_ok=True)
    write(df, ref.schema, path, {"source": "Property Finder transactions pages (DLD registered transactions)",
                                 "rows": str(len(df)), "year": str(year), "dedup": "by Property Finder id",
                                 "updated": dt.date.today().isoformat()})
    return {"rows": len(df), "added": len(df), "changed": True, "new_file": True}


def main(yf, run_day):
    yf = pathlib.Path(yf)
    summary = json.loads(pathlib.Path(f"data/daily/{run_day}/summary.json").read_text())
    s, e = summary["window"]
    man_p = yf / "manifest.json"
    man = json.loads(man_p.read_text())
    report = {"run_date": run_day, "files": {}, "not_placed": {}}
    for cat, usage in COMBOS:
        raw = pathlib.Path(f"data/pf/{cat}/{usage}_{s}_{e}.jsonl.gz")
        if not raw.exists():
            continue
        by_year = {}
        for line in gzip.open(raw, "rt", encoding="utf-8"):
            x = json.loads(line); x.pop("_window", None)
            by_year.setdefault("all" if cat in BULK_FILE else (x.get("transactionDate") or "unknown")[:4], []).append(x)
        for year, rows in sorted(by_year.items()):
            rp = BULK_FILE[cat] if cat in BULK_FILE else rel_path(cat, usage, year); p = yf / rp
            if cat in BULK_FILE and not p.exists():
                report["not_placed"][rp] = len(rows); continue
            if p.exists():
                r = merge(p, rows, cat, usage, year)
            elif year == str(dt.datetime.now(ZoneInfo("Asia/Dubai")).year) and year.isdigit():
                ref = sorted((yf / os.path.dirname(rp)).glob("*.parquet"))
                if not ref:
                    report["not_placed"][rp] = len(rows); continue
                r = create(p, rows, cat, usage, year, ref[-1])
            else:
                report["not_placed"][rp] = len(rows); continue
            if r["changed"]:
                b = p.read_bytes()
                old = man["files"].get(rp, {})
                newest = str(pq.read_table(p, columns=["transactionDate"]).column("transactionDate").to_pandas().max())
                man["files"][rp] = {"sha256": hashlib.sha256(b).hexdigest(), "size": len(b), "rows": r["rows"],
                                    "newest": newest, "version": int(old.get("version", 0)) + 1, "updated": run_day,
                                    "chunks": chunks(b)}
            report["files"][rp] = r
    man_p.write_text(json.dumps(man, indent=1))
    out = pathlib.Path(f"data/daily/{run_day}/year_files.json"); out.write_text(json.dumps(report, indent=1))
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    day = sys.argv[2] if len(sys.argv) > 2 else dt.datetime.now(ZoneInfo("Asia/Dubai")).date().isoformat()
    main(sys.argv[1], day)
