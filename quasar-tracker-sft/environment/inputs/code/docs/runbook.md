# Collection runbook

## Before

1. Pick a run root: `export RUN_ROOT=/data/collect/<date>`.
2. Put the question files in `$RUN_ROOT/questions/`.
3. Start the proxy: `python -m egress.proxy --config egress/proxy.yaml`
   (needs `TRACKER_UPSTREAM_TOKEN`).
4. `python -m agentrun.cli preflight --pool configs/pool.yaml --job ... --job ...`
   must print only `[ok]` lines.

## During

- `python -m agentrun.tail $RUN_ROOT/logs/runner --level warn` shows tool
  errors and crashed sessions as they happen.
- `curl -s localhost:8080/-/status` for proxy in-flight counts and upstream
  latency.
- Expect some `429` from the tracker whenever the training fleet's loggers
  are busy; the client backs off. Sustained 429 above ~10% of requests
  means the pool's `rate_limit_per_s` is too high for the day.
- The tracker compacts its metric store every few minutes; history and
  metric reads slow down for about a minute while it does. A few read
  timeouts and `504`s from the proxy at those times are normal and are
  retried.
- Planned tracker maintenance answers `503` with `Retry-After`; sessions in
  flight retry, and those that run out of retries end with a
  `tracker_error` result (dropped at export).

## After

1. `python -m agentrun.cli summarize --log-dir $RUN_ROOT/logs/runner --per-minute`
   and paste the output into the collection ticket.
2. `python -m egress.logtool $RUN_ROOT/logs/egress/access.log --minutes`.
3. Export and inspect:
   `python -m agentrun.cli export --job configs/tracker_qa.yaml --out exports/<date>`
   then `python -m agentrun.cli inspect-export exports/<date> --show 5`.
4. Before the export goes to training, the data review reads a sample of
   examples against the tracker. A flagged example can be re-checked with
   `python -m agentrun.cli replay --session <qid> ...` while the tracker
   still has the same data.

## Config knobs that matter

| Knob | Where | Effect |
| --- | --- | --- |
| `http.read_timeout_s` | pool.yaml | per-request deadline; also sent to the proxy as `X-Request-Deadline-Ms` |
| `http.max_connections` | pool.yaml | connections per worker to the proxy |
| `http.max_conn_age_s`, `http.keepalive_expiry_s` | pool.yaml | connection lifetime |
| `http.cache.*` | pool.yaml | per-worker response cache |
| `routing`, `lane_depth` | pool.yaml | project lanes vs shared queue |
| `deadline_grace_s` | egress/proxy.yaml | extra time past the caller's deadline before an upstream call is abandoned |
| `compression.min_length` | egress/proxy.yaml | smallest body that is gzipped |
