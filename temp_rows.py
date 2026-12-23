"""Put TEMPORARY sales rows, read from Property Finder's public transactions pages, into the year files.

Why: from 18 Dec 2026 the nightly pull (GitHub Actions) was held at Property Finder's "confirm you are human" check,
so 17-22 Dec were missing from the 2026 sales files. Those days were read from the public pages instead
(propertyfinder.ae/en/transactions/sold/dubai and /commercial-sold/dubai, one day per page, every row checked against
the page's own total). The pages show location, price, price/ft2, ready or off-plan, size, built-up area, bedrooms
and type, but no unit, plot or Property Finder id, so these rows are temporary:
  - every id starts "tmp-" (tmp-<date>-<r|c>-<n>), showLink is false, the other columns are empty;
  - year_files.py removes a day's tmp rows on its own once the real rows for that day arrive (see TMP there).
Running this again for the same days replaces their tmp rows (it never touches a real row), and a day whose real
rows are already in the file is skipped.

Input: JSON lines, one per page row, with transactionDate, usage, locationName, locationPathShown
("Liwan > Queue Point"), price, pricePerSqft, status, plotArea, builtupArea, bedrooms, propertyType.
Usage: python temp_rows.py YF ROWS.jsonl [ROWS2.jsonl ...]
"""
import collections, datetime as dt, hashlib, json, pathlib, sys
import pandas as pd, pyarrow.parquet as pq
from year_files import TMP, chunks, order, rel_path, typed, write


def to_row(x, n):
    shown = [p.strip() for p in (x.get("locationPathShown") or "").split(">") if p.strip()]
    name = x["locationName"]
    if shown == [name]:          # a top-level place (Al Jaddaf, Deira): the real files say path "Dubai"
        shown = []
    return {"id": f"{TMP}{x['transactionDate']}-{x['usage'][0]}-{n:04d}", "transactionDate": x["transactionDate"],
            "locationName": name, "locationPath": ", ".join(["Dubai"] + shown),
            "highLevelLocationName": shown[0] if shown else name,
            "price": x["price"], "pricePerSqft": x["pricePerSqft"], "plotArea": x["plotArea"],
            "builtupArea": x["builtupArea"], "bedrooms": x["bedrooms"], "propertyType": x["propertyType"],
            "status": x["status"], "isBulkTransaction": False, "showLink": False}


def main(yf, files):
    yf = pathlib.Path(yf)
    rows = [json.loads(l) for f in files for l in open(f, encoding="utf-8") if l.strip()]
    groups = collections.defaultdict(list)
    for x in rows:
        groups[(x["usage"], x["transactionDate"][:4])].append(x)
    man_p = yf / "manifest.json"; man = json.loads(man_p.read_text())
    report = {}
    for (usage, year), xs in sorted(groups.items()):
        rp = rel_path("sold", usage, year); p = yf / rp
        old_t = pq.read_table(p); old = old_t.to_pandas(); cols = list(old.columns)
        old["id"] = old["id"].astype(str)
        tmp = old["id"].str.startswith(TMP); day = old["transactionDate"].astype(str).str[:10]
        real_n = day[~tmp].value_counts()
        by_day = collections.defaultdict(list)
        for x in xs:
            by_day[x["transactionDate"]].append(x)
        add, skipped = [], {}
        for d, ds in sorted(by_day.items()):
            if int(real_n.get(d, 0)) >= len(ds):
                skipped[d] = int(real_n.get(d, 0)); continue
            add += [to_row(x, i + 1) for i, x in enumerate(ds)]
        days = sorted({r["transactionDate"] for r in add})
        keep = old[~(tmp & day.isin(days)).values]          # replace only the tmp rows of the days being added
        new = typed(add, cols, "sold", usage) if add else old.iloc[0:0]
        merged = order(pd.concat([keep, new], ignore_index=True), "sold")
        assert merged["id"].is_unique
        assert set(old.loc[~tmp.values, "id"]) <= set(merged["id"]), "a real row would be lost"
        meta = {k.decode(): v.decode() for k, v in (old_t.schema.metadata or {}).items() if k != b"pandas"}
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=4))).date().isoformat()
        meta.update(rows=str(len(merged)), updated=today,
                    temporary_rows=f"ids starting {TMP}: read from the public pages, replaced by the nightly")
        write(merged, old_t.schema, p, meta)
        b = p.read_bytes(); o = man["files"].get(rp, {})
        newest = str(pq.read_table(p, columns=["transactionDate"]).column("transactionDate").to_pandas().max())
        man["files"][rp] = {"sha256": hashlib.sha256(b).hexdigest(), "size": len(b), "rows": len(merged),
                            "newest": newest, "version": int(o.get("version", 0)) + 1, "updated": today,
                            "chunks": chunks(b)}
        report[rp] = {"rows_before": len(old), "rows_after": len(merged), "tmp_added": len(add),
                      "days": {d: len(by_day[d]) for d in days}, "skipped_days_with_real_rows": skipped,
                      "version": man["files"][rp]["version"]}
    man_p.write_text(json.dumps(man, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
