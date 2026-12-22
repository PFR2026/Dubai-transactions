"""Why does the nightly pull get no pages from Property Finder? Print what each fetch gets back."""
import asyncio, json, re, pathlib
from playwright.async_api import async_playwright
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SITE = "https://www.propertyfinder.ae"
URLS = [SITE + "/en/transactions/sold/dubai",
        SITE + "/en/transactions/sold/dubai?start_date=2026-12-19&end_date=2026-12-22&size=50",
        SITE + "/en/transactions/sold/dubai?start_date=2026-12-01&end_date=2026-12-02&size=50",
        SITE + "/en/transactions/sold/dubai?start_date=2026-12-10&end_date=2026-12-10&size=50&page=2",
        SITE + "/en/transactions/rented/dubai?start_date=2026-12-19&end_date=2026-12-22&size=50",
        SITE + "/en/transactions/sold/dubai?start_date=2026-11-01&end_date=2026-11-01&size=50"]

def nd(h):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
    return json.loads(m.group(1)) if m else None

def look(status, headers, body):
    d = nd(body) if body else None
    pp = ((d or {}).get("props") or {}).get("pageProps") or {}
    lst = pp.get("list") if isinstance(pp.get("list"), dict) else {}
    t = re.sub(r"<[^>]+>", " ", body or ""); t = re.sub(r"\s+", " ", t)
    return {"status": status, "server": headers.get("server"), "cf": headers.get("cf-ray"), "len": len(body or ""),
            "next_data": d is not None, "pageProps_keys": sorted(pp.keys())[:40],
            "list_keys": sorted(lst.keys())[:20], "total": lst.get("totalTransactionCount"),
            "rows": len(lst.get("transactionList") or []), "title": (re.search(r"<title>(.*?)</title>", body or "", re.S) or [None, None])[1],
            "text": t[:500]}

async def main():
    out = {}
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True)
        ctx = await br.new_context(user_agent=UA, locale="en-US")
        pg = await ctx.new_page()
        for i, u in enumerate(URLS):
            try:
                r = await pg.goto(u, wait_until="domcontentloaded", timeout=90000)
                await asyncio.sleep(4)
                out[f"goto{i}"] = {"url": u, **look(r.status if r else None, (r.headers if r else {}), await pg.content())}
            except Exception as ex:
                out[f"goto{i}"] = {"url": u, "error": repr(ex)[:300]}
            print(f"goto{i}", json.dumps(out[f"goto{i}"])[:900], flush=True)
            try:
                r = await ctx.request.get(u, timeout=90000)
                out[f"req{i}"] = {"url": u, **look(r.status, r.headers, await r.text())}
            except Exception as ex:
                out[f"req{i}"] = {"url": u, "error": repr(ex)[:300]}
            print(f"req{i}", json.dumps(out[f"req{i}"])[:900], flush=True)
        await br.close()
    pathlib.Path("probe_out").mkdir(exist_ok=True)
    pathlib.Path("probe_out/pf_probe7.json").write_text(json.dumps(out, indent=1))
asyncio.run(main())
