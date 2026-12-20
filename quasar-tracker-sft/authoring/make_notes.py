"""Write environment/inputs/notes/collection.md from the run's own logs (times and counts).

    python authoring/make_notes.py <run_root> <task_dir> authoring/world.json
"""
import glob
import json
import re
import sys
from pathlib import Path

import yaml

run, task, world = Path(sys.argv[1]), Path(sys.argv[2]), json.load(open(sys.argv[3]))
code = task / "environment/inputs/code"
pool = yaml.safe_load(open(code / "configs/pool.yaml"))
qa_cfg = yaml.safe_load(open(code / "configs/tracker_qa.yaml"))
eb_cfg = yaml.safe_load(open(code / "configs/evalbot_regression.yaml"))

lines = open(run / "logs/egress/access.log").read().splitlines()
status = [re.search(r'" (\d{3}) ', l).group(1) for l in lines]
t503 = [l.split()[0] for l, s in zip(lines, status) if s == "503"]
n429 = status.count("429")
n504 = status.count("504")

retries = {"timeout": 0}
first, last = None, None
for f in glob.glob(str(run / "logs/runner/worker-*.jsonl")):
    with open(f) as fh:
        for line in fh:
            rec = json.loads(line)
            ts = rec["ts"]
            first = ts if first is None or ts < first else first
            last = ts if last is None or ts > last else last
            if rec["ev"] == "http_retry" and rec["reason"] == "timeout":
                retries["timeout"] += 1

items = len(list((task / "environment/inputs/items").glob("*.json")))
qa = sum(1 for f in glob.glob(str(run / "sessions/tracker-qa/*.jsonl")) for _ in open(f))
hm = lambda s: s[11:19]
slow = sorted({hm(l.split()[0])[:5] for l in lines if float(l.split('"')[2].split()[3]) > 2500})

notes = f"""# tracker-qa collection, collect box

- Kicked off at {hm(first)}Z, done at {hm(last)}Z. Both jobs on the pool as usual: tracker-qa ({qa_cfg['dispatch_per_min']}/min, exported, project lanes) and evalbot-regression ({eb_cfg['dispatch_per_min']}/min, the nightly regression bot's curve pulls, spread over whichever worker is least busy, logged but never exported). {pool['workers']} workers x {pool['sessions_per_worker']} slots, debug logging on for this run.
- First run on the new client (own connection pool instead of httpx; see code/agentrun/net). Read timeout {pool['http']['read_timeout_s']} s, {pool['http']['max_connections']} connections per worker, connections recycled after {pool['http']['max_conn_age_s']} s.
- Tracker was shedding some load: {n429} of {len(lines)} requests in the egress log got a 429. The client backs off and retries those.
- The tracker's metric store compacts every few minutes and history/metric reads get slow while it does (minutes with calls over 2.5 s: {', '.join(slow[:12])}{' ...' if len(slow) > 12 else ''}). {retries['timeout']} requests hit the client read timeout and were retried; the proxy logged {n504} 504s. Retries went through and sessions finished, so I left it.
- Tracker maintenance from about {hm(t503[0]) if t503 else '?'}Z to {hm(t503[-1]) if t503 else '?'}Z: everything came back 503 with Retry-After 3. Sessions that ran out of retries ended with tracker_error, and the export filter drops those.
- After the maintenance the platform team re-ingested validation metrics for {', '.join(world['reingest_projects'])} (val_loss/val_acc had been logged one eval interval off). For those projects, values fetched before and after the maintenance differ. Expected: the later ones are the corrected values.
- Known teacher issue (planner-v3): best_of_tag sorts ascending whatever the metric, so for val_acc it names the worst run. Ticket is open; those answers get rewritten later, the examples themselves stay.
- Some runs were still running during the collection, so two examples about the same running run can show different steps and values. Expected.
- Export: {qa} tracker-qa sessions, {items} kept by the export filters.
"""
(task / "environment/inputs/notes").mkdir(parents=True, exist_ok=True)
(task / "environment/inputs/notes/collection.md").write_text(notes)
print(notes)
