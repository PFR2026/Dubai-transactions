"""Stage 1d probe.
Property Finder: save the script chunks that build the transactions page
query (custom date range, sort, size) so they can be read, and record the URL
the page builds when a custom range is applied in the UI.
DLD: reload the open-data page with a long wait, save a screenshot, the
visible text and every request it makes, to see why no data calls showed.
Output: probe_out/pf_chunks/*.js, probe_out/pf_probe4.json, probe_out/dld_probe4.*
"""
import json, re, time, pathlib
from playwright.sync_api import sync_playwright

OUT = pathlib.Path("probe_out"); OUT.mkdir(exist_ok=True)
CH = OUT / "pf_chunks"; CH.mkdir(exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
KEYS = ["TransactionHistoryHero_PeriodTabCustom", "SORT_NEWEST", "range.from", "onPeriodChange", "selectedUnitNo"]


def pf(ctx):
    res = {"chunks": [], "nav": []}
    page = ctx.new_page()
    page.on("framenavigated", lambda f: res["nav"].append(f.url) if f == page.main_frame else None)
    base = "https://www.propertyfinder.ae/en/transactions/sold/dubai/the-valley"
    page.goto(base, wait_until="domcontentloaded", timeout=90_000); time.sleep(8)
    for s in page.eval_on_selector_all("script[src]", "e=>e.map(x=>x.src)"):
        if "_next/static" not in s:
            continue
        try:
            b = page.request.get(s, timeout=30_000).text()
        except Exception:
            continue
        hit = [k for k in KEYS if k in b]
        if hit:
            name = re.sub(r"[^A-Za-z0-9_.-]+", "_", s.split("/_next/static/")[-1])[-120:]
            (CH / name).write_text(b)
            res["chunks"].append({"src": s, "keys": hit, "len": len(b)})
    # try the custom range tab in the UI and record where the page goes
    try:
        page.get_by_text(re.compile(r"^Last year$")).first.click(timeout=8000); time.sleep(2)
        page.get_by_text(re.compile(r"^Custom range$")).first.click(timeout=8000); time.sleep(2)
        inputs = page.locator("input:visible")
        res["inputs"] = [inputs.nth(i).evaluate("e=>({name:e.name,ph:e.placeholder,type:e.type,id:e.id})")
                         for i in range(min(inputs.count(), 10))]
        dates = [i for i in range(inputs.count()) if "DD/MM" in (inputs.nth(i).get_attribute("placeholder") or "")]
        if len(dates) >= 2:
            inputs.nth(dates[0]).fill("01/01/2016"); inputs.nth(dates[1]).fill("31/12/2016"); time.sleep(1)
            page.keyboard.press("Enter"); time.sleep(3)
            for apply in ["Apply", "Done", "Show results", "Search"]:
                a = page.get_by_role("button", name=re.compile(rf"^{apply}", re.I))
                if a.count() and a.first.is_visible():
                    a.first.click(timeout=5000); time.sleep(6); break
        res["after_url"] = page.url
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page.content(), re.S)
        if m:
            d = json.loads(m.group(1)); L = d["props"]["pageProps"].get("list") or {}
            res["after_meta"] = {k: v for k, v in L.items() if k != "transactionList"}
            res["after_dates"] = [x.get("transactionDate") for x in (L.get("transactionList") or [])]
    except Exception as e:
        res["ui_err"] = repr(e)[:300]
    page.close()
    (OUT / "pf_probe4.json").write_text(json.dumps(res, indent=1))
    print("pf chunks", [(c["keys"], c["len"]) for c in res["chunks"]], "after", res.get("after_url"), res.get("after_meta"))


def dld(ctx):
    res = {"requests": [], "console": []}
    page = ctx.new_page()
    page.on("request", lambda r: res["requests"].append([r.method, r.url[:300], (r.post_data or "")[:500]])
            if r.resource_type in ("xhr", "fetch", "document", "script") else None)
    page.on("console", lambda m: res["console"].append(m.text[:300]))
    page.goto("https://dubailand.gov.ae/en/open-data/real-estate-data/", wait_until="load", timeout=120_000)
    time.sleep(25)
    res["title"] = page.title(); res["url"] = page.url
    res["text"] = page.inner_text("body")[:6000]
    res["frames"] = [f.url for f in page.frames]
    page.screenshot(path=str(OUT / "dld_probe4.png"), full_page=True)
    page.close()
    (OUT / "dld_probe4.json").write_text(json.dumps(res, indent=1))
    print("dld title", res["title"], "requests", len(res["requests"]), "frames", res["frames"])


with sync_playwright() as p:
    br = p.chromium.launch(headless=True)
    ctx = br.new_context(user_agent=UA, locale="en-US", viewport={"width": 1366, "height": 900})
    for fn in (pf, dld):
        try:
            fn(ctx)
        except Exception as e:
            print(fn.__name__, "failed", repr(e)[:300])
    br.close()
