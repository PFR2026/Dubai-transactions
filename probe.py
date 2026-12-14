"""Stage 1: discover how each source serves its transaction data.

Loads each source's public pages in headless Chromium, records every JSON/XHR
request the page makes (URL, method, POST body, status, first 20 KB of reply),
plus links to CSV/XLSX/ZIP files and whether the page embeds __NEXT_DATA__.
Nothing is guessed: stage 2 extractors are written against what this records.

Output: probe_out/<source>.json  (committed back to the repo by the workflow)
Run:    python probe.py
"""
import json, re, sys, time, pathlib
from playwright.sync_api import sync_playwright

OUT = pathlib.Path("probe_out"); OUT.mkdir(exist_ok=True)
SNIP = 20_000

SOURCES = {
    "dld_open_data": [
        "https://dubailand.gov.ae/en/open-data/real-estate-data",
    ],
    "dubai_pulse": [
        "https://www.dubaipulse.gov.ae/data/dld-transactions/dld_transactions-open",
        "https://www.dubaipulse.gov.ae/data/dld-registration/dld_land_registry-open",
    ],
    "property_finder": [
        "https://www.propertyfinder.ae/en/transactions/sold/dubai",
        "https://www.propertyfinder.ae/en/transactions/sold/dubai/the-valley",
        "https://www.propertyfinder.ae/en/transactions/rented/dubai",
    ],
    "dxbinteract": [
        "https://dxbinteract.com",
    ],
}

# On the first page of each source, also follow up to N same-site links that
# look like a deeper transactions level (community -> building), to see row data.
FOLLOW = {"property_finder": r"/en/transactions/sold/dubai/[^/?#]+/[^/?#]+$",
          "dxbinteract": r"dxbinteract\.com/[^?#]*(building|project|community|area)"}
FOLLOW_N = 2


def probe_page(page, url, log):
    rec = {"url": url, "requests": [], "file_links": [], "next_data": None, "error": None}

    def on_response(resp):
        try:
            req = resp.request
            ctype = resp.headers.get("content-type", "")
            if req.resource_type not in ("xhr", "fetch") and "json" not in ctype:
                return
            body = ""
            try:
                body = resp.text()[:SNIP]
            except Exception as e:  # streaming / binary
                body = f"<unreadable: {e}>"
            rec["requests"].append({
                "url": req.url, "method": req.method, "post": (req.post_data or "")[:SNIP],
                "status": resp.status, "content_type": ctype, "body_head": body})
        except Exception as e:
            log.append(f"response hook error {e}")

    page.on("response", on_response)
    try:
        page.goto(url, wait_until="networkidle", timeout=90_000)
        time.sleep(3)
        # scroll to trigger lazy loads / pagination
        for _ in range(4):
            page.mouse.wheel(0, 4000); time.sleep(1.5)
        hrefs = page.eval_on_selector_all("a[href]", "els => els.map(e => e.href)")
        rec["file_links"] = sorted({h for h in hrefs if re.search(r"\.(csv|xlsx?|zip|parquet|json)(\?|$)", h, re.I)})
        rec["all_links_sample"] = sorted(set(hrefs))[:400]
        nd = page.query_selector("script#__NEXT_DATA__")
        if nd:
            txt = nd.inner_text()
            rec["next_data"] = {"length": len(txt), "head": txt[:SNIP]}
        rec["title"] = page.title()
        rec["final_url"] = page.url
    except Exception as e:
        rec["error"] = repr(e)
    page.remove_listener("response", on_response)
    return rec


def main():
    only = set(sys.argv[1:])
    with sync_playwright() as p:
        br = p.chromium.launch(headless=True)
        ctx = br.new_context(user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                         "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"), locale="en-US")
        for src, urls in SOURCES.items():
            if only and src not in only:
                continue
            log, recs = [], []
            page = ctx.new_page()
            for i, u in enumerate(urls):
                r = probe_page(page, u, log); recs.append(r)
                if i == 0 and src in FOLLOW:
                    pat = re.compile(FOLLOW[src])
                    deeper = [h for h in r.get("all_links_sample", []) if pat.search(h)][:FOLLOW_N]
                    for d in deeper:
                        recs.append(probe_page(page, d, log))
            page.close()
            (OUT / f"{src}.json").write_text(json.dumps({"source": src, "log": log, "pages": recs}, indent=1))
            print(src, "pages", len(recs), "requests", sum(len(r["requests"]) for r in recs),
                  "errors", [r["error"] for r in recs if r["error"]])
        br.close()


if __name__ == "__main__":
    main()
