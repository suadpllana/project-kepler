# authoring/

Never mounted into a container. These scripts built every input under
`environment/inputs/` (except `code/`, the collection repo itself) and the key
in `tests/key.json`.

| Script | What it produced |
| --- | --- |
| `world.py --seed 20241` | `world.json`: 50 tracker projects (36 research projects asked about by tracker-qa, 14 release/nightly/regression projects pulled by evalbot), 1077 runs with configs, tags, states and curve parameters; run names are drawn from a shared non-descriptive pool (`baseline`, `repro-0`, `sweep-c`, `ablate-2`, `pilot`, ...) and configs are not derived from names; eval projects re-evaluate a few research projects' runs under the same names; 5 projects whose validation metrics are re-ingested after the maintenance |
| `tracker_stub.py` | the stand-in tracker read API (endpoints, cache headers and `Vary: X-Project` as in `code/docs/tracker_api.md`). Latency is lognormal per endpoint with a small heavy tail; every `--compact-every` s from `--compact-start` it "compacts" for `--compact-len` s, during which history and metric reads are `--compact-mult` times slower (the notes call this out). It sheds a share of requests with 429, runs a maintenance window (503, Retry-After 3) after which the re-ingested projects serve corrected validation values, and echoes `X-Request-Id` on every response. Its private log records a hash of every body it sent |
| `make_questions.py --seed 31` | the two question queues: tracker-qa questions per research project released in shuffled blocks (with follow-ups about the same run, and about 10% naming a run the project does not have), and the evalbot regression pulls (fine-grained history of candidate runs, half of them against a reference run) |
| `harness.py` | runs the stand-in tracker, the shipped egress proxy and the shipped worker pool for real, with the shipped configs; patches a recorder onto `ConnectionPool.request` and the response cache that writes, for every attempt, the request id it sent next to the request id of the response it actually read (the tracker's echo), or for a cache hit the request id of the stored response (`<run>/private/attempts-*.jsonl`, never shipped) |
| `build_export.py` | applies the shipped exporter's filter, dedup and format to the tracker-qa sessions, writes `environment/inputs/items/`, copies the runner and egress logs as written, and writes `tests/key.json` from the recorder (`build_private.jsonl` keeps, per bad item, which call read whose response and how) |
| `make_notes.py` | `environment/inputs/notes/collection.md`, with times and counts read from the run's logs and configs |
| `make_summary.py` | `environment/inputs/logs/egress_minutes.csv`, the egress log's per-minute status mix and latency (the shipped `egress.logtool --minutes` view as a table) |
| `analyze.py` | Matthews correlation of the lazy controls and of partial analyses (see `../README.md`) |
| `sim.py` | calibration only |

`../solution/derive_labels.py` rebuilds the labels from the shipped material
alone (no recorder); `solution/reference/labels.json` is its output.

Reproduce (Python 3.13 with the packages pinned in `environment/Dockerfile`):

```
python authoring/world.py --seed 20241 --out authoring/world.json
python authoring/harness.py --run-root /tmp/collect --maint-start 1500 --maint-len 100 \
    --compact-start 90 --compact-len 60 --compact-every 240 --compact-mult 9 \
    --qa-per-project 44 --evalbot 38000
python authoring/build_export.py --run-root /tmp/collect --task-dir . --world authoring/world.json
python authoring/make_notes.py /tmp/collect . authoring/world.json
python authoring/make_summary.py .
python solution/derive_labels.py --workspace environment/inputs --out solution/reference/labels.json
python authoring/analyze.py --task-dir .
```

Timing decides which reads end up shifted (which late answers arrive before
or after the connection is checked out again), so a rerun differs in detail
and the shipped material is from one run.
