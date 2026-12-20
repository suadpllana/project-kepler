# Collection architecture

```
 questions ──> scheduler ──> lanes (mp.Queue per worker)
                               │
                worker process (asyncio, N session slots)
                 ├─ session: teacher plan ──> tools ──> ScopedTracker
                 │                                  │
                 │            TrackerClient (one per worker per base URL)
                 │              ├─ response cache (per worker, Vary-aware)
                 │              ├─ token bucket
                 │              └─ ConnectionPool ──HTTP/1.1 keep-alive──┐
                 └─ RecordBatcher ──> sessions-wN.jsonl, session_end      │
                                                                          v
                                               egress proxy (aiohttp, one process)
                                                 ├─ credential swap
                                                 ├─ deadline + grace per call
                                                 ├─ gzip on the way back
                                                 └─ access.log
                                                          │
                                                          v
                                                  tracker v2 API
```

## Sessions and records

A session answers one question. The teacher plan calls tools; each tool
call becomes one or more tracker requests (`ScopedTracker.get_json`, with
retries). Each attempt carries `X-Request-Id: <session>.<n>`, numbered per
session, so the proxy's access log can be matched to the runner log.

When a session finishes, its record (transcript, status) is queued and
written by the worker's `RecordBatcher` every 5 s, together with one
`session_end` event that lists the session's tool calls (tool, args,
status, request id of the last attempt, attempts).

Only `tracker-qa` records carry transcripts. `evalbot-regression` keeps a
verdict summary instead.

## Tracker client

- **Retries**: 429, 502, 503 and 504 responses, timeouts and connection
  errors are retried with jittered exponential backoff (`Retry-After` wins
  when present), up to `max_retries`. Each retry is an `http_retry` debug
  event. Every attempt gets a new request id.
- **Rate limit**: a token bucket per client (`rate_limit_per_s`, burst).
- **Cache**: GETs whose response carries a positive `max-age` are kept per
  worker, keyed on method + target, with one variant per value of the
  request headers named in `Vary`. See `docs/tracker_api.md` for which
  responses are cacheable.
- **Connection pool**: see the module docstring of
  `agentrun/net/connpool.py`. Plain HTTP/1.1 to the proxy, FIFO reuse of
  idle connections, `read_timeout_s` per request, connections retired after
  `max_conn_age_s` or `keepalive_expiry_s` idle.

The client sends `X-Request-Deadline-Ms` (its read timeout) with every
request so the proxy does not keep a slow upstream call going for a caller
that has stopped waiting.

## Egress proxy

One process, all workers. It routes `/<upstream>/...` to the configured
upstream, replaces the workers' bearer token with the upstream's own
credential, and writes one access-log line per request when the response is
ready (format in `egress/accesslog.py`). JSON bodies of at least
`compression.min_length` bytes are gzipped for clients that accept it. `GET /-/status` shows in-flight calls
and per-upstream counters.

## Export

`agentrun export` reads a job's session records, keeps sessions that ended
`ok` with a final answer and no `tracker_error`/`bad_arguments` tool
result and that fit the student's context (estimated tokens, cap in
`export/filters.py`), drops exact duplicates, and writes one JSON file per
example plus a manifest. The split is by project.
