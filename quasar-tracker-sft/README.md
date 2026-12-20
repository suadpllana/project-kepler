# tracker-qa SFT export: tool results that carry another project's data

Reviewers only; the agent never sees this file.

## Where the material came from

Built for this task. `environment/inputs/code/` is a small trajectory-collection
repo (worker pool, programmatic tool-calling teacher, httpx tracker client with
a per-worker response cache, aiohttp egress proxy, SFT exporter). It was run for
real, unmodified, against a stand-in experiment tracker (`authoring/tracker_stub.py`,
50 projects, 1047 runs, seed 20241) for about 13 minutes, with the tracker-qa job
(exported) and the evalbot-regression job (not exported) sharing the pool. The
items, the six runner logs and the egress access log are that run's output as
written; the notes are generated from the same logs (`authoring/make_notes.py`).
`authoring/README.md` lists each script and the command that ran it.

## What is wrong in the bad items

396 items, 45 bad (11.4%). A result is bad when it carries another
project's data. Two code paths do that:

1. **Retries carry another session's project.** `ScopedTracker.get_json`
   (`agentrun/tracker_client/client.py`) sets `X-Project` on the worker's shared
   httpx client and lets each attempt pick it up from there. The first attempt is
   built right after the assignment and is right; a retry is built after the
   backoff `await asyncio.sleep(...)`, by which time another session on the same
   worker (either job: they share one client per base URL) may have started a
   call and overwritten the header. The tracker shed about a fifth of requests
   with 429 and ran a 100 s maintenance window (503), so retries are common;
   most are harmless (nobody wrote the header during the backoff, or the writer
   was the same project). 36 bad items involve this path; in 4 of them the swapped request was answered from the cache entry the other project had stored.
2. **Cache replays across projects.** The tracker sends `Vary: X-Project`; the
   egress proxy gzips JSON bodies of 1024 bytes and up and then sets
   `Vary: Accept-Encoding`, replacing it (`egress/proxy.py`, `Compressor.apply`).
   The worker cache keys variants on the Vary headers, so a gzipped run-info or
   history response is replayed to any project asking for the same URL on that
   worker within max-age. Eval projects re-evaluate a few research projects' runs
   under the same names, so evalbot's responses get replayed into tracker-qa
   sessions. 10 bad items involve this path (one of them also has a header swap).

Run-info bodies are sized so that a project's own experiment runs and the eval
re-runs fall in the same band (1030–1120 bytes, gzipped) while template runs
(baseline, seeds, lr sweeps) stay below 1024, so a payload's size does not say
whose it is.

Confounds that are not bad: values revised by the post-maintenance re-ingest of
five projects (notes), running runs whose steps and values move between
examples, the planner-v3 best_of_tag ascending sort, questions naming runs the
project does not have (a correct not_found), and same-project cache hits
(follow-up questions about the same run on the same lane).

## How the key was built and checked

`authoring/harness.py` patches a recorder onto the client cache in the
collection process. For every GET attempt it writes the X-Project the request
actually carried, the status, and for a cache hit the project of the request
that stored the replayed response. `authoring/build_export.py` marks an example
bad when the result of any of its calls (the last attempt, not a retried 429/503)
carried data whose project is not the example's, except a 404 that both projects
would have given. The reference treats a 404 under a swapped header as bad unless the logs show the example's own project answering 404 for that run. Independently, `solution/derive_labels.py` rebuilds the labels
from the shipped material alone (runner logs, `http_retry` events, egress log):
it reconstructs each attempt and the header it carried from the order of tool
call starts on the worker, matches egress lines to attempts, and replays the
cache with the Vary rules. It agrees with the key at MCC 0.964 (all 45 bad items found, 3 good items flagged).

## How far partial analyses get (MCC on the bad class)

| Rule | MCC |
| --- | --- |
| All bad / all good / random at the true rate | 0.000 / 0.000 / 0.013 mean (0.072 p95) |
| Flag the 45 longest items | 0.000 |
| Flag the 45 items with the most messages | 0.000 |
| Any not_found tool result | 0.347 |
| Result differs from the majority for the same project and call | 0.032 |
| Identical large payload under two projects | 0.000 |
| Cache/proxy bug only (header never swapped) | 0.450 |
| Any retried call in the item | 0.347 |
| Retry with another session's call started during the backoff | 0.643 |
| Retry with another project's call started during the backoff | 0.764 |
| Header swaps reconstructed exactly, no cache replays | 0.843 |
| Retry-with-another-project OR cache replay | 0.892 |
| Reference procedure (`solution/derive_labels.py`) | 0.964 |

Finding only the proxy/cache bug, the first thing a reader of the code notices,
leaves most bad items unexplained. Flagging every retried session flags far too
many good ones. Passing needs the retry path understood and the header
reconstructed per worker from the timeline.
