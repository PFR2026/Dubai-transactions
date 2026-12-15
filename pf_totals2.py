"""Sales gap check: Property Finder's own sale counts now, per year, with and without bulk deals,
plus the all-time headline, so they can be compared with the pulled files."""
import asyncio, json, pathlib, re
from playwright.async_api import async_playwright
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SITE = "https://www.propertyfinder.ae"
def nd(h):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
    return json.loads(m.group(1)) if m else None
async def get(ctx, url):
    for attempt in range(5):
        r = await ctx.request.get(url, timeout=120000)
        if r.status == 200:
            d = nd(await r.text()); pp = (d or {}).get("props", {}).get("pageProps", {})
            lst = pp.get("list") or {}
            return {"status": 200, "total": lst.get("totalTransactionCount"),
                    "list_keys": {k: v for k, v in lst.items() if not isinstance(v, (list, dict))},
                    "pp_keys": sorted(pp.keys()),
                    "bulk_rows": sum(1 for t in (lst.get("transactions") or lst.get("items") or []) if isinstance(t, dict) and t.get("isBulkTransaction"))}
        if r.status == 404: return {"status": 404, "total": 0}
        await asyncio.sleep(5 * (attempt + 1))
    return {"status": r.status, "total": None}
async def main():
    out = []
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True)
        ctx = await br.new_context(user_agent=UA, locale="en-US")
        pg = await ctx.new_page()
        await pg.goto(f"{SITE}/en/transactions/sold/dubai", wait_until="domcontentloaded", timeout=90000)
        await asyncio.sleep(4)
        base = f"{SITE}/en/transactions/sold/dubai"
        heads = ["", "?period=10y", "?start_date=1990-01-01&end_date=2026-12-31", "?start_date=1990-01-01&end_date=2026-12-31&usage=commercial",
                 "?start_date=1990-01-01&end_date=2026-12-31&usage=residential", "?start_date=1990-01-01&end_date=2026-12-31&usage=all",
                 "?start_date=1990-01-01&end_date=2026-12-31&bulk_transaction=only", "?start_date=1990-01-01&end_date=2026-12-31&bulk_transaction=include",
                 "?start_date=1990-01-01&end_date=2026-12-31&bulk_transaction=true", "?start_date=1990-01-01&end_date=2026-12-31&is_bulk=1"]
        for q in heads:
            r = await get(ctx, base + q); r["query"] = q; out.append(r); print(r, flush=True)
        for usage in ("residential", "commercial"):
            for y in range(1990, 2027):
                for b in ("", "&bulk_transaction=only"):
                    url = f"{base}?start_date={y}-01-01&end_date={y}-12-31&size=10" + ("&usage=commercial" if usage == "commercial" else "") + b
                    r = await get(ctx, url); r.update(usage=usage, year=y, bulk=b)
                    r.pop("pp_keys", None); out.append(r); print(usage, y, b, r.get("status"), r.get("total"), flush=True)
        await br.close()
    pathlib.Path("probe_out/pf_totals2.json").write_text(json.dumps(out, indent=0))
asyncio.run(main())
