"""Find a filter that splits one busy day in one community below PF's 500-row cap."""
import asyncio, json, re, pathlib
from playwright.async_api import async_playwright
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
BASE = "https://www.propertyfinder.ae/en/transactions/sold/dubai/dubai-marina?start_date=2010-03-02&end_date=2010-03-02&size=50&t=1"
TRY = ["", "&pf=1000000", "&pt=1000000", "&min_price=1000000", "&max_price=1000000", "&price_from=1000000",
       "&price_to=1000000", "&pmin=1000000", "&pmax=1000000", "&af=1000", "&at=1000", "&min_area=1000", "&max_area=1000",
       "&bdr[]=0", "&bdr[]=1", "&bdr[]=2", "&bdr[]=3", "&bdr[]=4", "&bdr[]=5", "&bdr[]=6", "&bdr[]=7",
       "&sort=pa", "&sort=pd", "&sort=sqa", "&sort=sqd", "&sort=ta", "&sort=td"]

def nd(h):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
    return json.loads(m.group(1)) if m else None

async def main():
    out = {}
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True)
        ctx = await br.new_context(user_agent=UA, locale="en-US")
        pg = await ctx.new_page()
        await pg.goto("https://www.propertyfinder.ae/en/transactions/sold/dubai", wait_until="domcontentloaded", timeout=90000)
        await asyncio.sleep(4)
        for t in TRY:
            r = await ctx.request.get(BASE + t, timeout=90000)
            d = nd(await r.text()) if r.status == 200 else None
            lst = ((d or {}).get("props", {}).get("pageProps", {}).get("list") or {})
            rows = lst.get("transactionList") or []
            out[t or "base"] = {"status": r.status, "total": lst.get("totalTransactionCount"),
                                "first_ids": [x.get("id") for x in rows[:3]],
                                "first_price": [x.get("price") for x in rows[:3]],
                                "first_beds": [x.get("bedrooms") for x in rows[:3]]}
            print(t or "base", out[t or "base"], flush=True)
        await br.close()
    pathlib.Path("probe_out/pf_probe6.json").write_text(json.dumps(out, indent=1))
asyncio.run(main())
