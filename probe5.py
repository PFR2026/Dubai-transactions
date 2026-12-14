"""Stage 1e probe: check Property Finder's start_date/end_date (YYYY-MM-DD),
size, sort and bulk_transaction parameters, and how far back the data goes.
Output: probe_out/pf_probe5.json
"""
import json, re, time, pathlib
from playwright.sync_api import sync_playwright

OUT = pathlib.Path("probe_out"); OUT.mkdir(exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
BASE = "https://www.propertyfinder.ae/en/transactions/{cat}/dubai"


def nd(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


TESTS = [("sold", "?start_date=2016-01-01&end_date=2016-12-31"),
         ("sold", "?start_date=2016-01-01&end_date=2016-12-31&size=50"),
         ("sold", "?start_date=2016-01-01&end_date=2016-12-31&size=100"),
         ("sold", "?start_date=2016-01-01&end_date=2016-12-31&size=50&page=50"),
         ("sold", "?start_date=2016-01-01&end_date=2016-12-31&size=50&page=51"),
         ("sold", "?start_date=2016-01-01&end_date=2016-12-31&size=50&sort=ta"),
         ("sold", "?start_date=2000-01-01&end_date=2005-12-31"),
         ("sold", "?start_date=2006-01-01&end_date=2010-12-31"),
         ("sold", "?start_date=2011-01-01&end_date=2013-12-31"),
         ("sold", "?start_date=2014-01-01&end_date=2015-12-31"),
         ("sold", "?start_date=1990-01-01&end_date=2026-12-31"),
         ("sold", "?start_date=2026-12-01&end_date=2026-12-01"),
         ("sold", "?start_date=2026-12-01&end_date=2026-12-01&bulk_transaction=only"),
         ("sold", "?period=10y&bulk_transaction=only"),
         ("rented", "?period=10y"),
         ("rented", "?start_date=1990-01-01&end_date=2026-12-31"),
         ("rented", "?start_date=2016-01-01&end_date=2016-12-31&size=50"),
         ("sold", "?usage=commercial&period=10y")]


with sync_playwright() as p:
    br = p.chromium.launch(headless=True)
    ctx = br.new_context(user_agent=UA, locale="en-US")
    page = ctx.new_page()
    page.goto(BASE.format(cat="sold"), wait_until="domcontentloaded", timeout=90_000); time.sleep(6)
    res = []
    for cat, q in TESTS:
        rec = {"cat": cat, "q": q}
        try:
            r = page.request.get(BASE.format(cat=cat) + q, timeout=60_000)
            rec["status"] = r.status
            d = nd(r.text())
            pp = d["props"]["pageProps"] if d else {}
            L = pp.get("list") or {}
            tl = L.get("transactionList") or []
            rec["meta"] = {k: v for k, v in L.items() if k != "transactionList"}
            rec["n"] = len(tl)
            rec["dates"] = [tl[0].get("transactionDate"), tl[-1].get("transactionDate")] if tl else None
            rec["types"] = sorted({x.get("propertyType") for x in tl if x.get("propertyType")})
            rec["sample_land"] = [{k: x.get(k) for k in ("propertyNumber", "propertyType", "plotArea", "locationName")}
                                  for x in tl if (x.get("propertyType") or "").lower() in ("land", "plot")][:3]
            rec["summary"] = pp.get("summary")
            rec["query"] = d.get("query") if d else None
        except Exception as e:
            rec["err"] = repr(e)[:300]
        res.append(rec); print(json.dumps(rec)[:400]); time.sleep(1.5)
    # land sample for the plot question
    for q in ["?t=5&period=10y", "?property_type=land&period=10y"]:
        try:
            r = page.request.get(BASE.format(cat="sold") + q, timeout=60_000)
            d = nd(r.text()); tl = ((d or {}).get("props", {}).get("pageProps", {}).get("list") or {}).get("transactionList") or []
            res.append({"land_q": q, "types": sorted({x.get("propertyType") for x in tl if x.get("propertyType")}),
                        "rows": [{k: x.get(k) for k in ("propertyNumber", "propertyType", "plotArea", "builtupArea", "locationName", "price")} for x in tl[:10]]})
        except Exception as e:
            res.append({"land_q": q, "err": repr(e)[:200]})
    # filter choices for property type ids
    try:
        d = nd(page.content()); f = d["props"]["pageProps"].get("filters") or {}
        res.append({"filters_data_keys": list((f.get("filtersData") or {}).keys()),
                    "property_types": json.dumps((f.get("filtersData") or {}).get("filterChoices", {}).get("filter[property_type_id]"))[:3000]})
    except Exception as e:
        res.append({"filters_err": repr(e)[:200]})
    (OUT / "pf_probe5.json").write_text(json.dumps(res, indent=1))
    br.close()
