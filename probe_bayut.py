"""Look at Bayut's public transactions pages: which fields each transaction shows, and where the data comes from."""
import asyncio, json, pathlib, re
from playwright.async_api import async_playwright

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
PAGES = ["https://www.bayut.com/property-market-analysis/transactions/sale/dubai/",
         "https://www.bayut.com/property-market-analysis/transactions/rent/dubai/",
         "https://www.bayut.com/property-market-analysis/transactions/sale/dubai/dubai-marina/"]
out = pathlib.Path("probe_out/bayut"); out.mkdir(parents=True, exist_ok=True)


def keys(o, p="", acc=None, depth=0):
    acc = {} if acc is None else acc
    if depth > 6: return acc
    if isinstance(o, dict):
        for k, v in o.items():
            q = f"{p}.{k}" if p else k
            if not isinstance(v, (dict, list)): acc.setdefault(q, repr(v)[:80])
            keys(v, q, acc, depth + 1)
    elif isinstance(o, list) and o:
        keys(o[0], p + "[]", acc, depth + 1)
    return acc


async def main():
    res = {}
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True)
        ctx = await br.new_context(user_agent=UA, locale="en-US", viewport={"width": 1366, "height": 900})
        for i, url in enumerate(PAGES):
            page = await ctx.new_page(); caught = []
            async def on_resp(r):
                ct = r.headers.get("content-type", "")
                if "json" in ct and r.request.resource_type in ("xhr", "fetch"):
                    try: body = await r.json()
                    except Exception: return
                    txt = json.dumps(body)[:200000]
                    if re.search(r"transaction|amount|price", txt, re.I):
                        caught.append({"url": r.url[:300], "method": r.request.method,
                                       "post": (r.request.post_data or "")[:1500], "status": r.status, "keys": keys(body)})
            page.on("response", on_resp)
            info = {"url": url}
            try:
                r = await page.goto(url, wait_until="domcontentloaded", timeout=90000)
                info["status"] = r.status if r else None
                await page.wait_for_timeout(9000)
                for _ in range(3):
                    await page.mouse.wheel(0, 2500); await page.wait_for_timeout(1500)
                info["title"] = await page.title()
                html = await page.content()
                (out / f"page{i}.html").write_text(html)
                await page.screenshot(path=str(out / f"page{i}.png"), full_page=False)
                info["text"] = (await page.inner_text("body"))[:6000]
                m = re.search(r"window\.state\s*=\s*(\{.*?\});\s*</script>", html, re.S)
                if m:
                    try:
                        st = json.loads(m.group(1)); info["state_top"] = list(st)[:80]
                        info["state_keys_tx"] = {k: v for k, v in keys(st).items() if re.search(r"transact", k, re.I)}
                    except Exception as ex: info["state_err"] = repr(ex)[:200]
                info["table_headers"] = await page.eval_on_selector_all("th, [role=columnheader]", "els => els.map(e => e.innerText.trim()).filter(Boolean)")
            except Exception as ex:
                info["error"] = repr(ex)[:300]
            info["xhr"] = caught[:15]
            res[url] = info
            await page.close()
        await br.close()
    (out / "bayut_probe.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    for u, v in res.items():
        print(u, v.get("status"), v.get("title"), "xhr", len(v.get("xhr", [])), "headers", v.get("table_headers"))

asyncio.run(main())
