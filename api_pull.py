"""Nightly: Dubai sales from the "UAE Real Estate Property" API on RapidAPI (HappyEndpoint), added to tonight's raw files.

Why: from 18 Dec Property Finder's human check stops the nightly pull on GitHub. This API serves the same
transactions (same fields, same ids, unit number in propertyNumber), so its rows go into the same raw file the
Property Finder pull writes, data/pf/<cat>/<usage>_<start>_<end>.jsonl.gz, and year_files.py puts them into the
year files exactly as before. A row Property Finder already gave tonight (same id) is left as Property Finder gave it.

Safety checks, every run:
  * ids: one call reads the oldest rows of the last month and looks them up in the Property Finder raw files. If
    fewer than 80% are found, the ids are not the same and NOTHING is written (it would count sales twice later).
  * the 500 cap: a query shows at most 500 sales. A price band that holds more is split in two until each fits.
  * calls: at most MAX_CALLS a run, so a plan's monthly calls are not used up in one night.
The report goes to data/daily/<date>/api_pull.json. Any error is reported there and never stops the nightly.

Usage: python api_pull.py [RUN_DATE]    (also called from daily.py after the Property Finder pull)
"""
import datetime as dt, gzip, json, math, os, pathlib, sys, time, urllib.error, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

# ---- settings (kept here, in the code) ----
RAPIDAPI_KEY = ""   # <-- paste your RapidAPI key between the quotes
HOST = "uae-real-estate-property.p.rapidapi.com"
COMBOS = [("sold", "residential"), ("sold", "commercial")]   # add ("rented", "residential"), ("rented", "commercial") on a bigger plan
FIRST_DAY = "2026-12-17"   # first day Property Finder's pull missed; filled once, then nightly
LOOK_DAYS = 3              # each night also re-reads the 3 days before tonight (late registrations)
MAX_CALLS = 1500           # per run (Basic plan: 700 a month; Pro: 10,000; a normal night uses about 200)
PAGE_SIZE = 10             # rows per page (the API's own size)
MAX_PAGE = 50              # pages per query (50 x 10 = the 500 cap)
PAUSE = 0.4                # seconds between calls
PERIODS = [(7, "1w"), (30, "1m"), (90, "3m"), (180, "6m"), (365, "1y")]
# second source, 25 Dec: BayutAPI (uae-real-estate3), same RapidAPI key. Its sales have no unit number and other ids,
# so they are kept apart in data/bayut/ (a daily check), never mixed into the year files (that would count sales twice).
BAYUT_HOST = "uae-real-estate3.p.rapidapi.com"
BAYUT_MAX_CALLS = 28       # per run: 28 x 31 nights stays under its free plan's 900 calls a month
DATA = pathlib.Path("data/pf"); DAILY = pathlib.Path("data/daily"); STATE = pathlib.Path("data/api_state.json")


class Stop(Exception):
    pass


class Api:
    def __init__(self, key, budget, host=HOST, path="/get-transactions-v2"):
        self.key, self.budget, self.calls, self.errors, self.host, self.path = key, budget, 0, [], host, path

    def get(self, params):
        """One call. Returns the 'data' object, or None for a page past the end (404)."""
        url = f"https://{self.host}{self.path}?" + urllib.parse.urlencode(params)
        for attempt in range(5):
            if self.calls >= self.budget:
                raise Stop(f"call budget of {self.budget} reached")
            self.calls += 1
            time.sleep(PAUSE)
            req = urllib.request.Request(url, headers={"x-rapidapi-key": self.key, "x-rapidapi-host": self.host})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    body = json.loads(r.read().decode("utf-8"))
                if not body.get("success", True):
                    raise Stop(f"API said not successful: {str(body)[:200]}")
                return body.get("data") or {}
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                if e.code in (401, 403):
                    raise Stop(f"HTTP {e.code}: key missing, wrong, or not subscribed to this API")
                if e.code == 400:
                    raise Stop(f"HTTP 400 for {params}: {e.read()[:200]!r}")
                wait = 60 if e.code == 429 else min(60, 5 * 2 ** attempt)   # 429 = too many calls this minute
                self.errors.append(f"HTTP {e.code} (try {attempt + 1})")
            except (urllib.error.URLError, TimeoutError, ValueError) as e:
                wait = min(60, 5 * 2 ** attempt); self.errors.append(f"{type(e).__name__} (try {attempt + 1})")
            time.sleep(wait)
        raise Stop(f"gave up after 5 tries: {params}")


def period_for(days):
    for n, p in PERIODS:
        if days < n:
            return p, n
    return PERIODS[-1][1], PERIODS[-1][0]


def band(api, cat, usage, period, pdays, need_days, cutoff, lo, hi, rows, report, depth=0):
    """All sales dated cutoff or later with price in [lo, hi] (None = no limit), newest first, splitting the band
    in two whenever it holds more than one query can show."""
    base = {"transaction_type": cat, "usage": usage, "location_id": 1, "period": period, "sort": "newest"}
    if lo is not None: base["price_min"] = int(lo)
    if hi is not None: base["price_max"] = int(math.ceil(hi))
    def split():
        a = lo or 0; b = hi if hi is not None else 10_000_000_000
        if b - a < 2:
            report["truncated_bands"].append([a, b]); return False
        mid = math.sqrt(max(a, 50_000) * b) if b / max(a, 50_000) > 4 else (a + b) / 2
        band(api, cat, usage, period, pdays, need_days, cutoff, a, mid, rows, report, depth + 1)
        band(api, cat, usage, period, pdays, need_days, cutoff, mid, b, rows, report, depth + 1)
        return True
    d = api.get(dict(base, page=1))
    if d is None:
        return
    pg = d.get("pagination") or {}
    total = int(pg.get("total_matching") or 0)
    # more sales in the days we need than one query shows (500): split now, before paging
    if total > MAX_PAGE * PAGE_SIZE and total * need_days / pdays > 0.9 * MAX_PAGE * PAGE_SIZE and split():
        return
    page = 1
    while True:
        tx = d.get("transactions") or []
        for x in tx:
            if (x.get("transactionDate") or "")[:10] >= cutoff:
                rows[str(x.get("id"))] = x
        if not tx or (tx[-1].get("transactionDate") or "")[:10] < cutoff:
            return   # reached sales older than we need
        pg = d.get("pagination") or {}
        if page >= MAX_PAGE or not pg.get("has_next_page"):
            if page >= MAX_PAGE or pg.get("is_truncated"):
                split()   # the band still had sales in our days past the last row one query shows
            return
        page += 1
        d = api.get(dict(base, page=page))
        if d is None:
            return


def pf_ids(cat, usage):
    """ids Property Finder itself gave (not this API's rows), and its newest sale date."""
    ids, newest = set(), ""
    for f in sorted((DATA / cat).glob(f"{usage}_*.jsonl.gz")):
        for l in gzip.open(f, "rt", encoding="utf-8"):
            if not l.strip(): continue
            x = json.loads(l)
            if x.get("_window") == "api": continue
            ids.add(str(x.get("id"))); newest = max(newest, (x.get("transactionDate") or "")[:10])
    return ids, newest


def id_check(api, report):
    """Are this API's ids Property Finder's ids? Oldest sales of the last month, looked up in the raw files."""
    ids, newest = pf_ids("sold", "residential")
    d = api.get({"transaction_type": "sold", "usage": "residential", "location_id": 1, "period": "1m",
                 "sort": "oldest", "page": 1}) or {}
    tx = [x for x in (d.get("transactions") or []) if (x.get("transactionDate") or "")[:10] <= newest]
    found = sum(str(x.get("id")) in ids for x in tx)
    report["id_check"] = {"compared": len(tx), "found": found, "pf_newest": newest,
                          "sample_unit_numbers": [x.get("propertyNumber") for x in (d.get("transactions") or [])][:5]}
    if len(tx) >= 3 and found < 0.8 * len(tx):
        raise Stop(f"ids differ from Property Finder's ({found} of {len(tx)} found): nothing written")
    if not tx:
        report["id_check"]["note"] = "no overlap with Property Finder's rows to compare; rows written"


def add_to_raw(cat, usage, s, e, rows):
    """Put the API rows into tonight's raw file, keeping every row Property Finder gave tonight."""
    p = DATA / cat / f"{usage}_{s}_{e}.jsonl.gz"; p.parent.mkdir(parents=True, exist_ok=True)
    have, order = {}, []
    if p.exists():
        for l in gzip.open(p, "rt", encoding="utf-8"):
            if l.strip():
                x = json.loads(l); k = str(x.get("id")); have[k] = x; order.append(k)
    # the same sale under another id (should not happen once id_check passed): skip it
    seen = {(x.get("transactionDate"), str(x.get("propertyNumber")), str(x.get("locationId")), x.get("price"))
            for x in have.values()}
    added = 0
    for k, x in rows.items():
        sig = (x.get("transactionDate"), str(x.get("propertyNumber")), str(x.get("locationId")), x.get("price"))
        if k in have or sig in seen: continue
        x = dict(x); x["_window"] = "api"; have[k] = x; order.append(k); seen.add(sig); added += 1
    tmp = p.with_name(p.name + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for k in order:
            f.write(json.dumps(have[k], ensure_ascii=False) + "\n")
    tmp.replace(p)
    return added


def bayut(key, run_day, cutoff, report):
    """BayutAPI sales dated cutoff or later, newest first, saved to data/bayut/for-sale_<run_day>.jsonl.gz."""
    r = report["bayut"] = {"from": cutoff}
    try:
        api = Api(key, BAYUT_MAX_CALLS, BAYUT_HOST, "/transactions")
        need = (run_day - dt.date.fromisoformat(cutoff)).days + 1
        period = next((p for n, p in [(30, "1m"), (90, "3m"), (180, "6m")] if need < n), "12m")
        rows, page = {}, 1
        while True:
            d = api.get({"purpose": "for-sale", "time_period": period, "sort_by": "date_desc", "page": page})
            hits = (d or {}).get("hits") or []
            dates = [str(x.get("date") or "")[:10] for x in hits]
            if hits and not all(len(t) == 10 and t[4] == "-" for t in dates):
                raise Stop(f"dates not in YYYY-MM-DD form: {dates[:3]}")
            for x, t in zip(hits, dates):
                if t >= cutoff:
                    rows[str(x.get("transactionId") or json.dumps(x, sort_keys=True))] = x
            if not hits or dates[-1] < cutoff or page >= int((d or {}).get("nbPages") or 0):
                r["complete"] = True; break
            page += 1
        r["total_in_period"] = (d or {}).get("nbHits")
    except Stop as ex:
        r["complete"] = False; r["stopped"] = str(ex); rows = locals().get("rows", {})
    out = pathlib.Path("data/bayut"); out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / f"for-sale_{run_day.isoformat()}.jsonl.gz", "wt", encoding="utf-8") as f:
        for x in rows.values():
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    days = [str(x.get("date") or "")[:10] for x in rows.values()]
    r.update(rows=len(rows), by_day=dict(sorted((t, days.count(t)) for t in set(days))),
             calls=locals().get("api").calls if locals().get("api") else 0)


def run(run_day, s, e, key=None):
    """run_day: date; s, e: tonight's raw-file window (dates). Never raises."""
    key = key if key is not None else (RAPIDAPI_KEY.strip() or os.environ.get("RAPIDAPI_KEY", "").strip())
    out = DAILY / run_day.isoformat(); out.mkdir(parents=True, exist_ok=True)
    report = {"run_date": run_day.isoformat(), "calls": 0, "results": {}, "truncated_bands": []}
    try:
        if not key:
            raise Stop("no RapidAPI key in api_pull.py yet")
        state = json.loads(STATE.read_text()) if STATE.exists() else {}
        try:   # second source first: its own budget, and a stop in the main source never skips it
            bayut(key, run_day, max(FIRST_DAY, (run_day - dt.timedelta(days=1)).isoformat())
                  if state.get("bayut") else FIRST_DAY, report)   # after the first night: yesterday and today
            state["bayut"] = run_day.isoformat()
        except Exception as ex:
            report["bayut"] = {"error": f"{type(ex).__name__}: {ex}"}
        STATE.parent.mkdir(parents=True, exist_ok=True); STATE.write_text(json.dumps(state, indent=1))
        api = Api(key, MAX_CALLS)
        id_check(api, report)
        for cat, usage in COMBOS:
            done = state.get(f"{cat}_{usage}")   # last night this combo finished completely
            cutoff = FIRST_DAY   # first full run starts at the first missed day
            if done:
                back = min(run_day, dt.date.fromisoformat(done)) - dt.timedelta(days=LOOK_DAYS)
                cutoff = max(FIRST_DAY, back.isoformat())
            cutoff = max(cutoff, s.isoformat())   # never before tonight's window
            need = (run_day - dt.date.fromisoformat(cutoff)).days + 1
            period, pdays = period_for(need)
            rows, r = {}, {"from": cutoff, "period": period}
            report["results"][f"{cat}_{usage}"] = r
            try:
                band(api, cat, usage, period, pdays, need, cutoff, None, None, rows, report)
                r["complete"] = True
            except Stop as ex:
                r["complete"] = False; r["stopped"] = str(ex)
            r["rows"] = len(rows)
            r["bulk_rows_skipped"] = sum(1 for x in rows.values() if x.get("isBulkTransaction"))
            rows = {k: x for k, x in rows.items() if not x.get("isBulkTransaction")}   # bulk deals stay with the bulk pull
            r["by_day"] = dict(sorted({d: sum(1 for x in rows.values() if x.get("transactionDate", "")[:10] == d)
                                       for d in {x.get("transactionDate", "")[:10] for x in rows.values()}}.items()))
            r["with_unit_number"] = sum(1 for x in rows.values() if x.get("propertyNumber"))
            r["added_to_raw"] = add_to_raw(cat, usage, s.isoformat(), e.isoformat(), rows)
            if r["complete"]:
                state[f"{cat}_{usage}"] = run_day.isoformat()
            if not r["complete"]:
                break
        STATE.write_text(json.dumps(state, indent=1))
        report["calls"] = api.calls; report["http_retries"] = api.errors
    except Stop as ex:
        report["stopped"] = str(ex)
    except Exception as ex:   # never stop the nightly
        report["error"] = f"{type(ex).__name__}: {ex}"
    (out / "api_pull.json").write_text(json.dumps(report, indent=1))
    print("api_pull", json.dumps({k: v for k, v in report.items() if k != "truncated_bands"})[:3000], flush=True)
    return report


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from daily import window
    day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.datetime.now(ZoneInfo("Asia/Dubai")).date()
    s, e = window(day)
    run(day, s, e)
