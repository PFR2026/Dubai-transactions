"""Stage 1c probe.
DLD: load the open-data page, click every tab/link inside the app and any
Search button, record every gateway call; scan every script (any host) for
'open-data' and 'P_FROM_DATE'; then try likely gateway endpoints directly
from the page (same origin headers) and record status and reply head.
Property Finder: read the Next.js build id, then test the JSON data route and
the period / page-size query parameters on the Dubai sold page.
Output: probe_out/dld_probe3.json, probe_out/pf_probe3.json
"""
import json, re, time, pathlib
from datetime import date, timedelta
from playwright.sync_api import sync_playwright

OUT = pathlib.Path("probe_out"); OUT.mkdir(exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
GW = "https://gateway.dubailand.gov.ae/"


def txt(resp, n=20000):
    try:
        return resp.body()[:n].decode("utf-8", "replace")
    except Exception as e:
        return f"<unreadable {e}>"


def dld(ctx):
    res = {"calls": [], "script_hits": {}, "direct": [], "clicked": []}
    state = {"step": "load"}

    def on_resp(r):
        u = r.url
        try:
            if u.startswith(GW):
                res["calls"].append({"step": state["step"], "method": r.request.method, "url": u,
                                     "post": (r.request.post_data or "")[:2000], "status": r.status,
                                     "head": txt(r, 4000)})
            elif r.request.resource_type == "script":
                b = txt(r, 8_000_000)
                hits = set()
                for m in re.finditer(r"open-data[^\"'`\s]{0,80}|P_FROM_DATE|P_GROUP_ID|P_TAKE|open_data[^\"'`\s]{0,60}", b):
                    s = b[max(0, m.start() - 150): m.end() + 150]
                    hits.add(s)
                if hits:
                    res["script_hits"][u] = sorted(hits)[:60]
        except Exception as e:
            res["calls"].append({"hook_error": repr(e)[:200]})

    page = ctx.new_page(); page.on("response", on_resp)
    page.goto("https://dubailand.gov.ae/en/open-data/real-estate-data", wait_until="domcontentloaded", timeout=90_000)
    time.sleep(10)
    # all clickable texts inside main content
    try:
        texts = page.eval_on_selector_all(
            "main a, main button, main li, main [role=tab], .nav a, .nav-link, .tab, [class*=tab] a, [class*=tab] button",
            "els=>els.filter(e=>e.offsetParent!==null).map(e=>(e.innerText||'').trim()).filter(t=>t&&t.length<40)")
    except Exception as e:
        texts = [f"err {e}"]
    res["visible_texts"] = sorted(set(texts))[:200]
    res["hrefs"] = sorted(set(page.eval_on_selector_all("a[href*='#']", "e=>e.map(x=>x.getAttribute('href'))")))[:200]
    for want in ["Transactions", "Transaction", "Rents", "Rent", "Lands", "Land", "Units", "Unit",
                 "Buildings", "Building", "Projects", "Valuation"]:
        state["step"] = want
        try:
            loc = page.get_by_text(re.compile(rf"^\s*{want}\s*$", re.I))
            n = loc.count()
            for i in range(min(n, 3)):
                if loc.nth(i).is_visible():
                    loc.nth(i).click(timeout=5000); time.sleep(4)
                    res["clicked"].append(want)
                    for b in ["Search", "Apply", "Show", "Submit"]:
                        bl = page.get_by_role("button", name=re.compile(b, re.I))
                        for j in range(min(bl.count(), 2)):
                            if bl.nth(j).is_visible():
                                try:
                                    bl.nth(j).click(timeout=5000); time.sleep(6)
                                    res["clicked"].append(f"{want}>{b}")
                                except Exception as e:
                                    res["clicked"].append(f"{want}>{b} err {repr(e)[:100]}")
                    break
        except Exception as e:
            res["clicked"].append(f"{want} err {repr(e)[:150]}")
    # direct tries from the page context (same origin, same headers)
    state["step"] = "direct"
    to = date.today(); fr = to - timedelta(days=3)
    f = fr.strftime("%m/%d/%Y"); t = to.strftime("%m/%d/%Y")
    tx_body = {"P_FROM_DATE": f, "P_TO_DATE": t, "P_GROUP_ID": "", "P_IS_OFFPLAN": "", "P_IS_FREE_HOLD": "",
               "P_AREA_ID": "", "P_USAGE_ID": "", "P_PROP_TYPE_ID": "", "P_TAKE": "10", "P_SKIP": "0",
               "P_SORT": "TRANSACTION_NUMBER_ASC"}
    rent_body = {"P_DATE_TYPE": "0", "P_FROM_DATE": f, "P_TO_DATE": t, "P_VERSION": "", "P_AREA_ID": "",
                 "P_IS_OFFPLAN": "", "P_IS_FREE_HOLD": "", "P_PROP_TYPE_ID": "", "P_USAGE_ID": "",
                 "P_TAKE": "10", "P_SKIP": "0", "P_SORT": "CONTRACT_NUMBER_ASC"}
    tries = [("open-data/transactions", tx_body), ("open-data/transactions/export/csv", tx_body),
             ("open-data/rents", rent_body), ("open-data/rents/export/csv", rent_body),
             ("open-data/units", {"P_TAKE": "10", "P_SKIP": "0"}), ("open-data/lands", {"P_TAKE": "10", "P_SKIP": "0"}),
             ("open-data/buildings", {"P_TAKE": "10", "P_SKIP": "0"}), ("open-data/projects", {"P_TAKE": "10", "P_SKIP": "0"}),
             ("open-data/valuations", {"P_TAKE": "10", "P_SKIP": "0"})]
    for path, body in tries:
        try:
            r = page.evaluate("""async ([u,b]) => { const r = await fetch(u, {method:'POST',
                 headers:{'Content-Type':'application/json','Accept':'application/json, text/plain, */*'},
                 body: JSON.stringify(b)}); const t = await r.text();
                 return {status:r.status, ct:r.headers.get('content-type'), len:t.length, head:t.slice(0,3000)} }""",
                              [GW + path, body])
        except Exception as e:
            r = {"error": repr(e)[:300]}
        res["direct"].append({"path": path, "body": body, **r})
    page.close()
    (OUT / "dld_probe3.json").write_text(json.dumps(res, indent=1))
    print("dld calls", len(res["calls"]), "scripts with hits", len(res["script_hits"]),
          [(d["path"], d.get("status"), d.get("len")) for d in res["direct"]])


def nd(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


def summ(pp):
    if not pp:
        return None
    L = pp.get("list") or {}
    tl = L.get("transactionList") or []
    return {"period": (pp.get("summary") or {}).get("period") if isinstance(pp.get("summary"), dict) else None,
            "summary_keys": list((pp.get("summary") or {}).keys())[:20] if isinstance(pp.get("summary"), dict) else None,
            "meta": {k: v for k, v in L.items() if k != "transactionList"},
            "n": len(tl), "first_dates": [x.get("transactionDate") for x in tl[:3]],
            "last_dates": [x.get("transactionDate") for x in tl[-2:]]}


def pf(ctx):
    res = {"tests": []}
    page = ctx.new_page()
    seen = []
    page.on("request", lambda r: seen.append(r.url) if "propertyfinder" in r.url and r.resource_type in ("fetch", "xhr") else None)
    base = "https://www.propertyfinder.ae/en/transactions/sold/dubai"
    page.goto(base, wait_until="domcontentloaded", timeout=90_000); time.sleep(8)
    d = nd(page.content())
    bid = d.get("buildId") if d else None
    res["buildId"] = bid
    pp = d["props"]["pageProps"] if d else None
    res["root"] = summ(pp)
    res["root_pageProps_keys"] = list(pp.keys()) if pp else None
    res["root_query"] = d.get("query") if d else None
    res["childLocations_head"] = (pp.get("childLocations") or [])[:5] if pp else None
    res["n_childLocations"] = len(pp.get("childLocations") or []) if pp else None
    # find chunk scripts and grep for query keys near 'period'
    keyhits = set()
    for s in page.eval_on_selector_all("script[src]", "e=>e.map(x=>x.src)"):
        if "_next/static" not in s:
            continue
        try:
            b = page.request.get(s, timeout=30_000).text()
        except Exception:
            continue
        for m in re.finditer(r"period|pageSize|page_size|startDate|endDate|dateFrom|dateTo|fromDate|toDate", b):
            keyhits.add(b[max(0, m.start() - 120): m.end() + 120])
    res["js_key_context"] = sorted(keyhits)[:150]
    # try URL variants via full page and via the data route
    variants = ["?page=2", "?period=3y", "?period=5y", "?period=10y", "?period=all", "?period=max",
                "?period=2y", "?period=6m", "?pageSize=100", "?page_size=100", "?sort=td_asc",
                "?period=custom&startDate=01/01/2015&endDate=31/12/2015",
                "?period=custom&from=2015-01-01&to=2015-12-31",
                "?fromDate=2015-01-01&toDate=2015-12-31"]
    for v in variants:
        rec = {"variant": v}
        try:
            r = page.request.get(base + v, timeout=60_000)
            rec["html_status"] = r.status
            dd = nd(r.text())
            rec["html"] = summ(dd["props"]["pageProps"]) if dd else None
            rec["html_query"] = dd.get("query") if dd else None
        except Exception as e:
            rec["html_err"] = repr(e)[:200]
        if bid:
            try:
                u = f"https://www.propertyfinder.ae/_next/data/{bid}/en/transactions/sold/dubai.json{v}{'&' if '?' in v else '?'}category=sold&slug=dubai"
                r = page.request.get(u, timeout=60_000)
                rec["data_status"] = r.status
                rec["data_ct"] = r.headers.get("content-type")
                if r.status == 200 and "json" in (r.headers.get("content-type") or ""):
                    rec["data"] = summ(r.json().get("pageProps"))
            except Exception as e:
                rec["data_err"] = repr(e)[:200]
        res["tests"].append(rec)
        time.sleep(1.5)
    # click the period control to see what URL the app builds
    try:
        page.goto(base, wait_until="domcontentloaded", timeout=90_000); time.sleep(6)
        btn = page.get_by_text(re.compile(r"^(Last year|1 year|Period)$", re.I))
        res["period_buttons"] = btn.count()
        if btn.count():
            btn.first.click(timeout=5000); time.sleep(2)
            opts = page.eval_on_selector_all("[role=option], [role=menuitem], [role=radio], li, button",
                                             "e=>e.filter(x=>x.offsetParent!==null).map(x=>(x.innerText||'').trim()).filter(t=>/year|month|all|custom|range/i.test(t)&&t.length<40)")
            res["period_options"] = sorted(set(opts))
            for want in ["Last 5 years", "5 years", "All time", "All", "Last 3 years", "3 years"]:
                o = page.get_by_text(re.compile(rf"^{want}$", re.I))
                if o.count():
                    o.first.click(timeout=5000); time.sleep(3)
                    for apply in ["Apply", "Done", "Show"]:
                        a = page.get_by_role("button", name=re.compile(apply, re.I))
                        if a.count() and a.first.is_visible():
                            a.first.click(timeout=5000); time.sleep(4); break
                    res["after_click_url"] = page.url
                    res["after_click"] = summ((nd(page.content()) or {}).get("props", {}).get("pageProps"))
                    break
    except Exception as e:
        res["period_click_err"] = repr(e)[:300]
    res["xhr_seen"] = sorted(set(seen))[:100]
    page.close()
    (OUT / "pf_probe3.json").write_text(json.dumps(res, indent=1, default=str))
    print("pf build", bid, "root", res["root"])


with sync_playwright() as p:
    br = p.chromium.launch(headless=True)
    ctx = br.new_context(user_agent=UA, locale="en-US")
    for fn in (pf, dld):
        try:
            fn(ctx)
        except Exception as e:
            print(fn.__name__, "failed", repr(e)[:300])
    br.close()
