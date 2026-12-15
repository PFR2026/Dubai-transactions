"""Pull Property Finder transactions (sold or rented) for Dubai.

Property Finder shows at most 500 rows (10 pages of 50) for any one query, so
the pull splits the date range until each window holds 500 rows or fewer.
A single day over 500 is split by property type (residential only), then by
community. Residential and commercial are separate runs (--usage). Every row Property Finder returns is kept as is.

Usage: python pf_pull.py --cat sold --usage residential --start 2016-01-01 --end 2016-12-31 [--conc 8]
Output: data/pf/<cat>/<usage>_<start>_<end>.jsonl.gz  (one JSON row per transaction)
        data/pf/<cat>/<usage>_<start>_<end>.windows.json (every window: total, fetched)
"""
import argparse, asyncio, gzip, json, math, pathlib, random, re, sys, time
from datetime import date, timedelta
from playwright.async_api import async_playwright

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
SITE = "https://www.propertyfinder.ae"
CAP, SIZE = 500, 50
PRICE_MAX = 4_000_000_000  # AED; top of the price bisection
AREA_MAX = 5_000_000  # sqft; top of the area bisection
TYPES = ["1", "35", "22", "20", "10", "5", "45"]  # apt, villa, townhouse, penthouse, building, land, hotel


BULK = __import__("os").environ.get("BULK") == "1"


def nd(html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


class Puller:
    def __init__(self, req, cat, conc, usage):
        self.req, self.cat, self.usage = req, cat, usage
        self.sem = asyncio.Semaphore(conc)
        self.rows, self.windows, self.n_req, self.errors = {}, [], 0, []
        self.t0 = time.time()

    def url(self, slug, s, e, page=1, extra=""):
        q = f"?start_date={s}&end_date={e}&size={SIZE}"
        if self.usage == "commercial":
            q += "&usage=commercial"
        if BULK:  # bulk deals only (Property Finder leaves them out by default)
            q += "&bulk_transaction=true"
        if page > 1:
            q += f"&page={page}"
        path = slug if slug == "dubai" else f"dubai/{slug}"  # community pages live under /dubai/
        return f"{SITE}/en/transactions/{self.cat}/{path}{q}{extra}"

    async def get(self, url):
        for attempt in range(7):
            async with self.sem:
                try:
                    r = await self.req.get(url, timeout=90_000)
                    st = r.status
                    body = await r.text() if st == 200 else ""
                except Exception as ex:
                    st, body = -1, repr(ex)[:200]
            self.n_req += 1
            if st == 200:
                d = nd(body)
                if d:
                    return d["props"]["pageProps"]
            if st == 404:
                return None
            await asyncio.sleep(min(120, 3 * 2 ** attempt) + random.random() * 2)
        self.errors.append(url)
        return None

    def keep(self, pp, win):
        for x in ((pp or {}).get("list") or {}).get("transactionList") or []:
            k = x.get("id") or json.dumps(x, sort_keys=True)
            if k not in self.rows:
                x["_window"] = win
                self.rows[k] = x

    async def leaf(self, slug, s, e, total, pp1, extra, label):
        self.keep(pp1, label)
        pages = min(math.ceil(total / SIZE), CAP // SIZE)
        res = await asyncio.gather(*[self.get(self.url(slug, s, e, p, extra)) for p in range(2, pages + 1)])
        for pp in res:
            self.keep(pp, label)
        self.windows.append({"w": label, "total": total, "pages": pages})

    async def window(self, s, e, slug="dubai", extra="", depth=0):
        label = f"{slug}|{s}|{e}|{extra}"
        pp = await self.get(self.url(slug, s, e, 1, extra))
        if pp is None:
            self.windows.append({"w": label, "total": None, "note": "no page"}); return
        total = ((pp.get("list") or {}).get("totalTransactionCount")) or 0
        if total == 0:
            self.windows.append({"w": label, "total": 0}); return
        if total <= CAP:
            await self.leaf(slug, s, e, total, pp, extra, label); return
        ds, de = date.fromisoformat(s), date.fromisoformat(e)
        if ds < de:
            mid = ds + (de - ds) // 2
            await asyncio.gather(self.window(s, mid.isoformat(), slug, extra, depth + 1),
                                 self.window((mid + timedelta(days=1)).isoformat(), e, slug, extra, depth + 1))
            return
        if not extra and self.usage == "residential":  # one day over 500: split by property type first
            self.windows.append({"w": label, "total": total, "split": "type"})
            await asyncio.gather(*[self.window(s, e, slug, f"&t={t}", depth + 1) for t in TYPES])
            return
        kids = [c for c in (pp.get("childLocations") or []) if c.get("slugEn")]
        if kids and slug == "dubai":  # then by community, keeping the type
            got = sum(c.get("transactionCount") or 0 for c in kids)
            self.windows.append({"w": label, "total": total, "split": "location", "children_sum": got})
            await asyncio.gather(*[self.window(s, e, c["slugEn"], extra, depth + 1) for c in kids])
            return
        # still over 500 for one day, one place, one type: split by price (pf/pt, checked by probe6)
        if "&pt=" not in extra:
            self.windows.append({"w": label, "total": total, "split": "price"})
            await self.range_split(s, e, slug, extra, "pf", "pt", 0, PRICE_MAX)
            return
        if "&at=" not in extra:  # one price still over 500: split by area (af/at, checked by probe6)
            self.windows.append({"w": label, "total": total, "split": "area"})
            await self.range_split(s, e, slug, extra, "af", "at", 0, AREA_MAX)
            return
        # one price and one area still over 500: take newest and oldest 500
        await self.leaf(slug, s, e, total, pp, extra, label + "|td")
        pp2 = await self.get(self.url(slug, s, e, 1, extra + "&sort=ta"))
        if pp2:
            await self.leaf(slug, s, e, total, pp2, extra + "&sort=ta", label + "|ta")
        self.windows.append({"w": label, "total": total, "note": "over cap, first and last 500 only"})

    async def range_split(self, s, e, slug, extra, plo, phi, lo, hi):
        band = (f"&{plo}={lo}" if lo > 0 else "") + f"&{phi}={hi}"
        if hi - lo <= 1:  # cannot split further; window() falls back to first/last 500
            await self.window(s, e, slug, extra + band); return
        ex = extra + band
        pp = await self.get(self.url(slug, s, e, 1, ex))
        label = f"{slug}|{s}|{e}|{ex}"
        if pp is None:
            self.windows.append({"w": label, "total": None, "note": "no page"}); return
        total = ((pp.get("list") or {}).get("totalTransactionCount")) or 0
        if total == 0:
            self.windows.append({"w": label, "total": 0}); return
        if total <= CAP:
            await self.leaf(slug, s, e, total, pp, ex, label); return
        mid = (lo + hi) // 2
        await asyncio.gather(self.range_split(s, e, slug, extra, plo, phi, lo, mid),
                             self.range_split(s, e, slug, extra, plo, phi, mid + 1, hi))


def save(out, stem, a, P, complete, through=None):
    tmp = out / f"{stem}.jsonl.gz.tmp"
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for x in P.rows.values():
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    tmp.replace(out / f"{stem}.jsonl.gz")
    (out / f"{stem}.windows.json").write_text(json.dumps(
        {"cat": a.cat, "usage": a.usage, "start": a.start, "end": a.end, "complete": complete, "through": through or a.end,
         "rows": len(P.rows), "requests": P.n_req,
         "seconds": round(time.time() - P.t0), "errors": P.errors, "windows": P.windows}, indent=0))


def push(msg):
    import subprocess
    sh = lambda *c: subprocess.run(list(c), capture_output=True, text=True)
    sh("git", "config", "user.name", "dubai-transactions-bot")
    sh("git", "config", "user.email", "actions@users.noreply.github.com")
    sh("git", "add", "-A", "data")
    if sh("git", "diff", "--cached", "--quiet").returncode == 0:
        return
    sh("git", "commit", "-q", "-m", msg)
    for i in range(1, 7):
        if sh("git", "pull", "--rebase", "--autostash", "-q").returncode == 0 and sh("git", "push", "-q").returncode == 0:
            print("pushed:", msg, flush=True); return
        time.sleep(i * 7)
    print("push failed, will retry at next save:", msg, flush=True)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cat", required=True, choices=["sold", "rented"])
    ap.add_argument("--start", required=True); ap.add_argument("--end", required=True)
    ap.add_argument("--conc", type=int, default=8)
    ap.add_argument("--usage", default="residential", choices=["residential", "commercial"])
    ap.add_argument("--chunk-days", type=int, default=31)
    ap.add_argument("--redo", action="store_true",
                    help="re-pull only the busy days that an earlier run split by community, into <stem>_repair")
    ap.add_argument("--redo-cap", action="store_true",
                    help="re-pull only windows an earlier run or repair left over the cap, into <stem>_cap")
    a = ap.parse_args()
    out = pathlib.Path("data/pf") / (a.cat + ("_bulk" if BULK else "")); out.mkdir(parents=True, exist_ok=True)
    stem = f"{a.usage}_{a.start}_{a.end}"
    redo = []
    if a.redo:
        old = json.loads((out / f"{stem}.windows.json").read_text())
        redo = [x["w"].split("|") for x in old["windows"] if x.get("split") == "location" and x["w"].startswith("dubai|")]
        stem += "_repair"
    if a.redo_cap:
        for f in (f"{stem}.windows.json", f"{stem}_repair.windows.json"):
            if (out / f).exists():
                redo += [x["w"].split("|")[:4] for x in json.loads((out / f).read_text())["windows"]
                         if "over cap" in str(x.get("note", ""))]
        stem += "_cap"
    async with async_playwright() as p:
        br = await p.chromium.launch(headless=True)
        ctx = await br.new_context(user_agent=UA, locale="en-US")
        page = await ctx.new_page()
        await page.goto(f"{SITE}/en/transactions/{a.cat}/dubai", wait_until="domcontentloaded", timeout=90_000)
        await asyncio.sleep(5)
        P = Puller(ctx.request, a.cat, a.conc, a.usage)
        d = date.fromisoformat(a.start); end = date.fromisoformat(a.end)
        if a.redo or a.redo_cap:
            await asyncio.gather(*[P.window(ws, we, sl, ex) for sl, ws, we, ex in redo])
            print(f"redo {len(redo)} windows rows={len(P.rows)} requests={P.n_req} errors={len(P.errors)}", flush=True)
            d = end + timedelta(days=1)
        while d <= end:  # month-sized starting windows keep each query light
            e = min(end, d + timedelta(days=a.chunk_days - 1))
            await P.window(d.isoformat(), e.isoformat())
            print(f"{d}..{e} rows={len(P.rows)} requests={P.n_req} errors={len(P.errors)} "
                  f"elapsed={time.time() - P.t0:.0f}s", flush=True)
            d = e + timedelta(days=1)
            if d <= end:  # save and push what we have after every month, so a crash loses at most one month
                save(out, stem, a, P, complete=False, through=e.isoformat())
                push(f"dubai-transactions: partial {a.cat} {a.usage} {a.start} through {e}")
        await br.close()
    save(out, stem, a, P, complete=True)
    print("done rows", len(P.rows), "requests", P.n_req, "errors", len(P.errors))


asyncio.run(main())
