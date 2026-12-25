"""Nightly update: pull the newest Dubai transactions from Property Finder and work out what is new.

Runs every night at 11 PM Dubai time (19:00 UTC) from the workflow file
.github/workflows/nightly_update.yml (visible copy: WORKFLOW_nightly_update.yml).

Steps
1. pull   For sold and rented, residential and commercial, pull every transaction dated in the
          last LOOKBACK_DAYS days (WEEKLY_LOOKBACK_DAYS on WEEKLY_DAY, to catch late registrations).
          Rows land in data/pf/<cat>/<usage>_<start>_<end>.jsonl.gz, the same place as the full pull,
          so the yearly files are always built from one set of raw files.
2. diff   Compare tonight's rows with every earlier raw file that covers the same dates.
          A row is NEW when its Property Finder id was never seen, CHANGED when the id was seen
          but any field differs. Both are written to data/daily/<date>/<cat>_<usage>_changes.jsonl.gz
          and counted in data/daily/<date>/summary.json, with the years each change falls in
          (those are the yearly files that need rebuilding).

Usage: python daily.py pull        (needs network; run on GitHub Actions)
       python daily.py diff [DATE] (DATE = run date YYYY-MM-DD, default today in Dubai)
"""
import glob, gzip, hashlib, json, os, pathlib, re, subprocess, sys, collections
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

# ---- settings (kept here, in the code) ----
LOOKBACK_DAYS = 35          # nightly window: today and the 34 days before
WEEKLY_LOOKBACK_DAYS = 120  # once a week, look further back for late registrations
WEEKLY_DAY = 4              # Friday (Monday = 0)
COMBOS = [("sold", "residential"), ("sold", "commercial"), ("rented", "residential"), ("rented", "commercial"),
          # 22 Dec: bulk deals too (Property Finder leaves them out unless asked); raw files go to data/pf/<cat>_bulk
          ("sold_bulk", "residential"), ("sold_bulk", "commercial"), ("rented_bulk", "residential"), ("rented_bulk", "commercial")]
CONC = "5"                  # pages fetched at once
VOLATILE = {"_window", "timesTraded"}  # fields that move without the deal changing (timesTraded counts later resales)
DATA = pathlib.Path("data/pf")
DAILY = pathlib.Path("data/daily")
STEM = re.compile(r"^(residential|commercial)_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})(?:_repair|_cap)?\.jsonl\.gz$")


def today_dubai():
    return datetime.now(ZoneInfo("Asia/Dubai")).date()


def window(run_day):
    back = WEEKLY_LOOKBACK_DAYS if run_day.weekday() == WEEKLY_DAY else LOOKBACK_DAYS
    return run_day - timedelta(days=back - 1), run_day


def blocked(cat, usage, s, e):
    """True when the pull got no page at all (every window 'no page', 0 rows): Property Finder held it at its
    'confirm you are human' check. The other combos would only wait ~10 minutes each for the same answer."""
    f = DATA / cat / f"{usage}_{s.isoformat()}_{e.isoformat()}.windows.json"
    try:
        m = json.loads(f.read_text())
    except (OSError, ValueError):
        return False
    w = m.get("windows") or []
    return m.get("rows") == 0 and bool(m.get("errors")) and bool(w) and all(x.get("note") == "no page" for x in w)


def pull(run_day):
    s, e = window(run_day)
    failed = []
    for i, (cat, usage) in enumerate(COMBOS):
        # 23 Dec: two blocked combos in a row = Property Finder is holding this run at its human check; stop there
        # (8 blocked combos took 85 minutes of runner time a night). The 35-day window fetches the missed days later.
        if i >= 2 and all(blocked(c, u, s, e) for c, u in COMBOS[i - 2:i]):
            failed += [f"{c} {u} (skipped: Property Finder's human check)" for c, u in COMBOS[i:]]
            print("== Property Finder is answering every page with its human check; stopping the pull", flush=True)
            break
        print(f"== pull {cat} {usage} {s}..{e}", flush=True)
        env = dict(os.environ, BULK="1" if cat.endswith("_bulk") else "0")
        r = subprocess.run([sys.executable, "pf_pull.py", "--cat", cat.replace("_bulk", ""), "--usage", usage,
                            "--start", s.isoformat(), "--end", e.isoformat(), "--conc", CONC], env=env)
        if r.returncode != 0:
            failed.append(f"{cat} {usage} (exit {r.returncode})")  # keep going with the others
    return failed


def row_hash(x):
    x = {k: v for k, v in x.items() if k not in VOLATILE}
    return hashlib.sha1(json.dumps(x, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def diff(run_day, failed=()):
    s, e = window(run_day)
    tonight_stem = f"_{s.isoformat()}_{e.isoformat()}"
    out = DAILY / run_day.isoformat(); out.mkdir(parents=True, exist_ok=True)
    summary = {"run_date": run_day.isoformat(), "window": [s.isoformat(), e.isoformat()],
               "pull_failures": list(failed), "results": {}}
    for cat, usage in COMBOS:
        folder = DATA / cat
        tonight = folder / f"{usage}{tonight_stem}.jsonl.gz"
        res = {"rows_pulled": 0, "new": 0, "changed": 0, "unchanged": 0, "years_touched": {}}
        if not tonight.exists():
            res["note"] = "no file from tonight's pull"; summary["results"][f"{cat}_{usage}"] = res; continue
        meta = folder / f"{usage}{tonight_stem}.windows.json"
        if meta.exists():
            m = json.loads(meta.read_text()); res["pull_complete"] = m.get("complete"); res["pull_errors"] = len(m.get("errors", []))
        # earlier raw files whose date range overlaps the window (older dates can only be in those)
        known = {}
        for f in sorted(glob.glob(f"{folder}/{usage}_*.jsonl.gz")):
            p = pathlib.Path(f)
            mm = STEM.match(p.name)
            if p == tonight or not mm: continue
            fs, fe = date.fromisoformat(mm.group(2)), date.fromisoformat(mm.group(3))
            if fe < s - timedelta(days=WEEKLY_LOOKBACK_DAYS) or fs > e: continue
            for l in gzip.open(f, "rt", encoding="utf-8"):
                x = json.loads(l); known[x.get("id")] = row_hash(x)
        years = collections.Counter()
        with gzip.open(out / f"{cat}_{usage}_changes.jsonl.gz", "wt", encoding="utf-8") as w:
            for l in gzip.open(tonight, "rt", encoding="utf-8"):
                x = json.loads(l); res["rows_pulled"] += 1
                h = known.get(x.get("id"))
                if h is None: kind = "new"
                elif h != row_hash(x): kind = "changed"
                else: res["unchanged"] += 1; continue
                res[kind] += 1; years[(x.get("transactionDate") or "unknown")[:4]] += 1
                x["_change"] = kind; w.write(json.dumps(x, ensure_ascii=False) + "\n")
        res["years_touched"] = dict(sorted(years.items()))
        summary["results"][f"{cat}_{usage}"] = res
        print(cat, usage, json.dumps(res), flush=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    # 26 Dec: year_files.py reads the run day from here. A blocked pull takes ~45 minutes, so the next step can
    # start after midnight in Dubai, and "today" there was already the next day (25 Dec run: summary not found).
    (DAILY / "latest_run.txt").write_text(run_day.isoformat() + "\n")
    return summary


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    day = date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else today_dubai()
    failed = pull(day) if mode in ("pull", "all") else []
    if mode in ("pull", "all", "api"):
        # 25 Dec: sales from the RapidAPI service (api_pull.py) go into tonight's raw files too; never stops the run
        try:
            import api_pull
            api_pull.run(day, *window(day))
        except Exception as ex:
            print("api_pull failed:", ex, flush=True)
    if mode in ("diff", "all", "api"):
        summary = diff(day, failed)
        # 22 Dec: from 18 Dec Property Finder answered every page with a "confirm you are human" check, the pull
        # saved 0 rows and the run still showed green. Now any page the pull could not get makes the run FAIL
        # (summary.json and the raw files are still saved by the workflow's always() step).
        bad = list(failed) + [f"{k}: {r.get('pull_errors')} pages not fetched, {r['rows_pulled']} rows"
                              for k, r in summary["results"].items() if r.get("pull_errors") or "note" in r]
        if bad and mode != "api":
            print("PULL INCOMPLETE - " + "; ".join(bad), flush=True)
            sys.exit(1)
