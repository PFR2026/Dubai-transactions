"""Stage 1b: targeted probe after probe.py.
DLD: open each data tab, press its search/apply buttons, record the gateway
API calls (URL, POST body, reply head) and every 'open-data/...' path named in
DLD's own JavaScript. Property Finder: save rendered HTML of the Dubai,
community and building transaction pages so the row markup can be read.
Output: probe_out/dld_api.json, probe_out/dld_js_paths.json, probe_out/pf_*.html.gz
"""
import gzip, json, re, time, pathlib
from playwright.sync_api import sync_playwright

OUT = pathlib.Path("probe_out"); OUT.mkdir(exist_ok=True)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")


def body_text(resp, n=30000):
    try:
        return resp.body()[:n].decode("utf-8", "replace")
    except Exception as e:
        return f"<unreadable {e}>"


def dld(ctx):
    calls, js_paths = [], set()

    def on_resp(resp):
        u = resp.url
        if "gateway.dubailand.gov.ae" in u:
            calls.append({"tab": state["tab"], "method": resp.request.method, "url": u,
                          "post": resp.request.post_data or "", "status": resp.status,
                          "body_head": body_text(resp)})
        elif u.endswith(".js") or ".js?" in u:
            if "dubailand" in u:
                for m in re.findall(r"open-data/[A-Za-z0-9_\-/]+", body_text(resp, 5_000_000)):
                    js_paths.add(m)
    state = {"tab": "load"}
    page = ctx.new_page(); page.on("response", on_resp)
    page.goto("https://dubailand.gov.ae/en/open-data/real-estate-data", wait_until="domcontentloaded", timeout=90_000)
    time.sleep(8)
    for tab in ["transaction", "rent", "land", "unit", "building", "project", "valuation"]:
        state["tab"] = tab
        try:
            page.goto(f"https://dubailand.gov.ae/en/open-data/real-estate-data#{tab}", wait_until="domcontentloaded", timeout=60_000)
            time.sleep(4)
            btns = page.locator("button:visible, a.btn:visible, input[type=submit]:visible")
            labels = []
            for i in range(min(btns.count(), 60)):
                t = (btns.nth(i).inner_text(timeout=2000) or "").strip()
                labels.append(t)
            calls.append({"tab": tab, "buttons_seen": labels})
            for want in ["Search", "Apply", "Export", "Download", "Excel", "CSV"]:
                b = page.get_by_role("button", name=re.compile(want, re.I))
                for i in range(min(b.count(), 3)):
                    try:
                        if not b.nth(i).is_visible():
                            continue
                        if want in ("Search", "Apply"):
                            b.nth(i).click(timeout=5000)
                        else:
                            with page.expect_download(timeout=20_000) as dl:
                                b.nth(i).click(timeout=5000)
                            d = dl.value
                            calls.append({"tab": tab, "download": d.url, "suggested": d.suggested_filename})
                    except Exception as e:
                        calls.append({"tab": tab, "clicked": want, "note": repr(e)[:200]})
                    time.sleep(4)
        except Exception as e:
            calls.append({"tab": tab, "error": repr(e)[:300]})
    page.close()
    (OUT / "dld_api.json").write_text(json.dumps(calls, indent=1))
    (OUT / "dld_js_paths.json").write_text(json.dumps(sorted(js_paths), indent=1))
    print("dld calls", len(calls), "js paths", len(js_paths))


def pf(ctx):
    page = ctx.new_page()
    urls = ["https://www.propertyfinder.ae/en/transactions/sold/dubai/the-valley"]
    for u in urls[:]:
        try:
            page.goto(u, wait_until="domcontentloaded", timeout=90_000); time.sleep(10)
            html = page.content()
            name = re.sub(r"[^a-z0-9]+", "_", u.split("/en/")[1])
            (OUT / f"pf_{name}.html.gz").write_bytes(gzip.compress(html.encode()))
            links = sorted(set(page.eval_on_selector_all("a[href*='/transactions/']", "e=>e.map(x=>x.href)")))
            (OUT / f"pf_{name}_links.json").write_text(json.dumps(links, indent=1))
            deeper = [l for l in links if re.search(r"/transactions/sold/dubai/the-valley/[^/?#]+", l)]
            if deeper and len(urls) < 3:
                urls.append(deeper[0])
                page.goto(deeper[0], wait_until="domcontentloaded", timeout=90_000); time.sleep(10)
                n2 = re.sub(r"[^a-z0-9]+", "_", deeper[0].split("/en/")[1])
                (OUT / f"pf_{n2}.html.gz").write_bytes(gzip.compress(page.content().encode()))
            print("pf", u, len(html), "links", len(links))
        except Exception as e:
            print("pf error", u, repr(e)[:300])
    page.close()


with sync_playwright() as p:
    br = p.chromium.launch(headless=True)
    ctx = br.new_context(user_agent=UA, locale="en-US", accept_downloads=True)
    dld(ctx); pf(ctx)
    br.close()
