# tracker-qa SFT export: tool results that answer a different request

Reviewers only; the agent never sees this file.

## Where the material came from

Built for this task. `environment/inputs/code/` is a trajectory-collection repo
(worker pool and scheduler, programmatic tool-calling teacher, tracker client on
its own HTTP/1.1 connection pool with a per-worker response cache, aiohttp egress
proxy, SFT exporter, docs and unit tests; about 5,000 non-blank lines in 50+
modules). It was run for real, unmodified, for 63 minutes against a
stand-in experiment tracker (`authoring/tracker_stub.py`, 50 projects, 1077 runs,
world seed 20241), with the tracker-qa job (exported) and the evalbot-regression
job (not exported) sharing eight worker processes. The tracker shed a share of
requests with 429, had periodic compaction windows in which history and metric
reads slowed down ninefold, and a 100 s maintenance window (503) after which five
projects were re-ingested. The items, the eight runner logs (debug level) and the
egress access log are that run's output as written (55 MB of logs); the
notes and the per-minute CSV are generated from the same logs
(`authoring/make_notes.py`, `authoring/make_summary.py`). `authoring/README.md`
lists each script and the command that ran it.

## What is wrong in the bad items

1347 items, 61 bad (4.5%). An item is bad when at least one tool result in
it is not the tracker's answer to that call: it answers another request (another
run, metric or project). Two code paths do that.

1. **Shifted reads on a keep-alive connection (most bad items).** The tracker
   client talks to the egress proxy over pooled HTTP/1.1 connections
   (`agentrun/net/connpool.py`) with a 3 s read deadline. When the deadline
   passes, the pool raises `ReadTimeout`, notes the answer as owed
   (`conn.owed += 1`) and puts the connection back. At the next checkout
   `_discard_late` reads off owed answers only if their bytes are already
   buffered, then sets `owed = 0`: its docstring says an answer not there yet
   never will be, because the proxy cancels at the caller's deadline. The proxy
   does not: it gives the upstream call the deadline plus a grace
   (`deadline_grace_s`, 1.5 s in `egress/proxy.yaml`; `egress/upstream.py`) and only then
   answers 504; an answer that lands inside the grace is forwarded as is. When
   that late answer reaches the client after the connection was checked out
   again, the next request on the connection reads it as its own, and every
   later request reads the answer to the one before it, until the connection is
   retired (`max_conn_age_s` 45 s). Shifted answers whose shape does not fit the
   call fail to parse and surface as tool errors (the exporter drops those
   sessions); the ones that fit look like normal results. The client also
   stores them in its cache under the wrong URL, so they are replayed later
   (`cache_poisoned`). The timeouts happen mostly in the tracker's compaction
   windows, which the notes and the runbook describe as routine (504s and
   retries are expected there), and most timed-out connections are harmless:
   the late answer either never comes (504 after the grace) or is already
   buffered and discarded at the next checkout.
2. **Cache replays across projects.** The tracker sends `Vary: X-Project`; the
   egress proxy gzips JSON bodies of 1100 bytes and up and then sets
   `Vary: Accept-Encoding`, replacing it (`egress/compress.py`). The worker
   cache keys variants on Vary, so a gzipped run-info or history response is
   replayed to any project asking for the same URL on that worker within
   max-age. Eval projects re-evaluate a few research projects' runs under the
   same names, so evalbot's responses get replayed into tracker-qa sessions.
   This is the bug a reader of the code finds first; it accounts for a small
   share of the bad items.

By mechanism (an item can have more than one): 30 items only through shifted reads, 18 only through a shifted answer later replayed from the cache, 8 through both, 4 only through the Vary replay and 1 through the Vary replay and a shifted read; so 57 of the 61 involve the connection pool and 5 the Vary bug.

Run-info bodies are sized so that a project's own experiment runs and the eval
re-runs fall in the same band (gzipped) while template runs (baseline, seeds,
lr sweeps) stay below the threshold, and run names come from a shared
non-descriptive pool with configs not derived from names, so neither a
payload's size nor its content says whose it is.

The exporter keeps sessions that fit the student's context (estimated tokens
at most 1408, `agentrun/export/filters.py`), which dropped 26 of the 1,373
sessions that passed the other filters. That cap was chosen while building the
task: with the original 8192 nothing was dropped and the longest items were
slightly enriched for bad ones (flagging the 66 longest scored 0.077, over the
lazy labelers' 0.05); with it, item length says nothing about the label (0.004).
The cap uses only the estimated length, never the label.

Confounds that are not bad: values revised by the post-maintenance re-ingest of
five projects (notes), running runs whose steps and values move between items,
the planner-v3 `best_of_tag` ascending sort, questions naming runs the project
does not have (a correct not_found), same-project cache hits (follow-up
questions about the same run on the same worker), timed-out calls whose retry
was answered correctly, and connections whose late answer was discarded or
never came.

## How the key was built and checked

`authoring/harness.py` patches a recorder onto `ConnectionPool.request` and the
response cache in the collection process. The stand-in tracker echoes
`X-Request-Id`, so for every attempt the recorder writes the request id it sent
next to the request id of the response it actually read, or for a cache hit the
request id of the stored response. `authoring/build_export.py` marks an item bad
when any call's final result came from a different request, unless both
requests were for the same project with the same path and query, both got 404,
or the bodies are byte-identical (`authoring/build_private.jsonl` keeps, per bad
item, which call read whose response and how).

Independently, `solution/derive_labels.py` rebuilds the labels from the shipped
material alone: it rebuilds each client connection from the egress log (peer
port per worker, requests in order, when each answer was written), takes the
read timeouts from `http_retry` events, replays each connection with the owed
and discard rules (a late answer counts as already arrived at the next checkout
unless the next request was queued behind it at the proxy), and replays the
worker cache with the Vary and max-age rules. It agrees with the key at MCC
0.991 (60 of 61 bad found, 0 good items flagged).

## How far partial analyses get (MCC on the bad class)

| Rule | MCC |
| --- | --- |
| All bad / all good | 0.000 / 0.000 |
| Random at the true rate (mean / p95 of 2000 draws) | 0.011 / 0.050 |
| Flag the 61 longest items / the 61 with the most messages | 0.004 / 0.000 |
| Any not_found tool result | 0.000 |
| Result differs from the majority for the same project and call | 0.040 |
| Client status differs from the proxy's status for the same request id | 0.177 |
| Call within 10 s / 45 s after a read timeout on the same worker | 0.231 / 0.261 |
| Vary/cache bug only (cache replayed with the proxy's Vary, no connection replay) | 0.280 |
| Run info contradicts the item's own curve (curve past the run's step) | 0.355 |
| Identical result under two different calls | 0.367 |
| Vary bug + curve contradiction | 0.435 |
| Vary bug + status mismatches + identical results | 0.435 |
| Call on a connection after a read timeout on it | 0.485 |
| Vary bug + call on a connection after a timeout on it | 0.529 |
| Vary bug + curve contradiction + identical results + status mismatches (each at its best) | 0.539 |
| Every timeout poisons its connection (no discard rule) | 0.700 |
| Connection replay only (no Vary bug) | 0.920 |
| Reference procedure (`solution/derive_labels.py`) | 0.991 |

Finding only the proxy/Vary bug, the first thing a reader of the code notices,
leaves most bad items unexplained. Spotting inconsistent results from the item
text alone catches few of them, because run names are shared and payloads do
not name their run. Passing needs the shifted-read path found (the late-answer
discard contradicts the proxy's grace) and the connections replayed from the
egress log.
