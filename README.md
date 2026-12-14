# Dubai transactions pull (built 2026-12-14)
Stage 1 probe.py: records how DLD open data, Dubai Pulse, Property Finder and DXBinteract serve their data (requests, replies, file links). Run by the workflow; results commit to probe_out/.
Stage 2 (next): per-source extractors written against probe_out, saving in batches to data/<source>/.
Stage 3 merge.py: merges all sources into long/year=YYYY/part.parquet and units_wide (one row per unit, t1..t40 date/type/AED side by side), plus summaries. Tested locally on the A Vie data.
Workflow file WORKFLOW_dubai_transactions.yml goes at .github/workflows/dubai_transactions.yml. Start it from the Actions tab (stage = probe).
Not yet verified: probe.py has not run against the live sites (this session cannot reach them); merge.py is verified.
