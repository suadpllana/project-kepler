# authoring/

Never mounted into a container. These scripts built every input under
`environment/inputs/` (except `code/`, the collection repo itself) and the key
in `tests/key.json`.

| Script | What it produced |
| --- | --- |
| `world.py --seed 20241` | `world.json`: 50 tracker projects (36 research projects asked about by tracker-qa, 14 release/nightly/regression projects pulled by evalbot), their runs with configs, tags, states and curve parameters; eval projects re-evaluate a few research projects' runs under the same run names; the 5 projects whose validation metrics are re-ingested after the maintenance |
| `tracker_stub.py` | the stand-in tracker read API (endpoints, cache headers and `Vary: X-Project` as in `code/docs/tracker_api.md`), shedding a share of requests with 429, with a 100 s maintenance window (503, Retry-After 3) after which the re-ingested projects serve corrected validation values |
| `make_questions.py --seed 31` | the two question queues: tracker-qa questions per research project released in shuffled blocks of 4 (with follow-ups about the same run, and about 9% naming a run the project does not have), and the evalbot regression pulls |
| `harness.py` | runs the stand-in tracker, the shipped egress proxy and the shipped worker pool for real; patches a recorder onto the client cache that writes, for every GET attempt, the X-Project header it actually carried, its status, whether it was answered from a stored response and which project's request stored it (`<run>/private/cache-*.jsonl`, never shipped) |
| `build_export.py` | applies the shipped exporter's filter and format to the tracker-qa sessions, writes `environment/inputs/items/`, copies the runner and egress logs as written, and writes `tests/key.json` from the recorder |
| `make_notes.py` | `environment/inputs/notes/collection.md`, with times and counts read from the run's logs |
| `analyze.py` | Matthews correlation of the lazy controls and of partial analyses (see `../README.md`) |
| `sim.py` | calibration only: replays a run's request timeline through the cache rules |

`../solution/derive_labels.py` rebuilds the labels from the shipped material
alone (no recorder); `solution/reference/labels.json` is its output.

Reproduce (Python 3.13 with the packages pinned in `environment/Dockerfile`):

```
python authoring/world.py --seed 20241 --out authoring/world.json
python authoring/harness.py --run-root /tmp/collect --maint-start 480 --maint-len 100 --qa-per-project 12 --evalbot 900 --shed-rate 0.22
python authoring/build_export.py --run-root /tmp/collect --task-dir .
python authoring/make_notes.py /tmp/collect . authoring/world.json
python solution/derive_labels.py --workspace environment/inputs --out solution/reference/labels.json
python authoring/analyze.py --task-dir . --run-root /tmp/collect
```

Timing makes a rerun differ in detail (which requests overlap on a worker),
so the shipped material is from one run.
