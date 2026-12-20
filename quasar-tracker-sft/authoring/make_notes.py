"""Write environment/inputs/notes/collection.md from the run's own logs (times and counts).

    python authoring/make_notes.py <run_root> <task_dir> authoring/world.json
"""
import glob, json, re, sys
from pathlib import Path
run, task, world = Path(sys.argv[1]), Path(sys.argv[2]), json.load(open(sys.argv[3]))
lines = open(run / "logs/egress/access.log").read().splitlines()
t503 = [l.split()[0] for l in lines if re.search(r'" 503 ', l)]
n429 = sum(1 for l in lines if re.search(r'" 429 ', l))
first = min(json.loads(open(f).readline())["ts"] for f in glob.glob(str(run / "logs/runner/worker-*.jsonl")))
last = max(json.loads(open(f).read().splitlines()[-1])["ts"] for f in glob.glob(str(run / "logs/runner/worker-*.jsonl")))
items = len(list((task / "environment/inputs/items").glob("*.json")))
qa = sum(1 for f in glob.glob(str(run / "sessions/tracker-qa/*.jsonl")) for _ in open(f))
hm = lambda s: s[11:19]
notes = f"""# tracker-qa collection, collect box

- Kicked off at {hm(first)}Z, done at {hm(last)}Z. Both jobs on the pool as usual: tracker-qa (34/min, exported) and evalbot-regression (70/min, the regression bot's curve pulls, logged but never exported). 6 workers x 3 slots, project lanes on.
- Tracker was shedding load the whole time: {n429} of {len(lines)} requests in the egress log got a 429. The client backs off and retries those, and I didn't see any session fail because of it.
- Tracker maintenance from about {hm(t503[0]) if t503 else '?'}Z to {hm(t503[-1]) if t503 else '?'}Z: everything came back 503 with Retry-After 3. Sessions that ran out of retries ended with tracker_error, and the export filter drops those.
- After the maintenance the platform team re-ingested validation metrics for {', '.join(world['reingest_projects'])} (val_loss/val_acc had been logged one eval interval off). For those projects, values fetched before and after the maintenance differ. Expected: the later ones are the corrected values.
- Known teacher issue (planner-v3): best_of_tag sorts ascending whatever the metric, so for val_acc it names the worst run. Ticket is open; those answers get rewritten later, the examples themselves stay.
- Some runs were still running during the collection, so two examples about the same running run can show different steps and values. Expected.
- Export: {qa} tracker-qa sessions, {items} kept by the export filters.
"""
(task / "environment/inputs/notes").mkdir(parents=True, exist_ok=True)
(task / "environment/inputs/notes/collection.md").write_text(notes)
print(notes)
