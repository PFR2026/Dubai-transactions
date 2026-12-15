"""Fetch the public DLD-based datasets published on Hugging Face by dubairealestatedata (CC BY 4.0),
the source Zaher's Drive archive names for its 1,394,567-sale file. Lists every dataset by that
publisher, then downloads each file up to 95 MB into data/dld/hf/<dataset>/ with a manifest."""
import json, os, urllib.request, pathlib
API = "https://huggingface.co/api"
def get(u, t=120):
    return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "dubai-transactions/1.0"}), timeout=t)
out = {"datasets": [], "files": []}
ds = json.load(get(f"{API}/datasets?author=dubairealestatedata&limit=200&full=true"))
names = sorted({d["id"] for d in ds} | {"dubairealestatedata/dubai-real-estate-sales-transactions"})
budget = 900 * 2**20; used = 0
for name in names:
    rec = {"id": name}
    try:
        info = json.load(get(f"{API}/datasets/{name}"))
        rec["card"] = (info.get("cardData") or {}); rec["lastModified"] = info.get("lastModified")
        tree = json.load(get(f"{API}/datasets/{name}/tree/main?recursive=true"))
        rec["tree"] = [{"path": t["path"], "size": t.get("size"), "type": t["type"]} for t in tree]
    except Exception as e:
        rec["error"] = repr(e)[:300]; out["datasets"].append(rec); continue
    out["datasets"].append(rec)
    for t in rec["tree"]:
        if t["type"] != "file": continue
        sz = t.get("size") or 0
        dst = pathlib.Path("data/dld/hf") / name.split("/")[1] / t["path"]
        f = {"dataset": name, "path": t["path"], "size": sz}
        if sz > 95 * 2**20 or used + sz > budget: f["skipped"] = "too big for one git file or over budget"; out["files"].append(f); continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            with get(f"https://huggingface.co/datasets/{name}/resolve/main/{t['path']}", 600) as r, open(dst, "wb") as fh:
                while True:
                    b = r.read(1 << 20)
                    if not b: break
                    fh.write(b)
            used += sz; f["saved"] = str(dst)
        except Exception as e:
            f["error"] = repr(e)[:300]
        out["files"].append(f); print(f, flush=True)
pathlib.Path("probe_out").mkdir(exist_ok=True)
pathlib.Path("probe_out/hf_dld.json").write_text(json.dumps(out, indent=1, default=str))
