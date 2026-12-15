"""Property Finder's own transaction count for each year, to check the pulled files against."""
import asyncio, json, pathlib, re
from playwright.async_api import async_playwright
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SITE = "https://www.propertyfinder.ae"

def nd(h):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
    return json.loads(m.group(1)) if m else None

async def main():
    out = []
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True)
        ctx = await br.new_context(user_agent=UA, locale="en-US")
        pg = await ctx.new_page()
        await pg.goto(f"{SITE}/en/transactions/sold/dubai", wait_until="domcontentloaded", timeout=90000)
        await asyncio.sleep(4)
        for cat in ("sold", "rented"):
            for usage in ("residential", "commercial"):
                for y in range(2000, 2027):
                    for half in ((f"{y}-01-01", f"{y}-06-30"), (f"{y}-07-01", f"{y}-12-31")):
                        url = f"{SITE}/en/transactions/{cat}/dubai?start_date={half[0]}&end_date={half[1]}&size=10"
                        if usage == "commercial": url += "&usage=commercial"
                        tot, st = None, None
                        for attempt in range(5):
                            r = await ctx.request.get(url, timeout=120000); st = r.status
                            if st == 200:
                                d = nd(await r.text())
                                tot = ((d or {}).get("props", {}).get("pageProps", {}).get("list") or {}).get("totalTransactionCount")
                                break
                            if st == 404: tot = 0; break
                            await asyncio.sleep(5 * (attempt + 1))
                        out.append({"cat": cat, "usage": usage, "start": half[0], "end": half[1], "status": st, "total": tot})
                        print(out[-1], flush=True)
        await br.close()
    pathlib.Path("probe_out/pf_totals.json").write_text(json.dumps(out, indent=0))
asyncio.run(main())
