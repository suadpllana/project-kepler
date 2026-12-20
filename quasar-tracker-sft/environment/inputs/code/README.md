# agentrun

Collects tool-use trajectories for SFT by running a programmatic teacher
against internal APIs (currently the experiment tracker), and exports the
successful sessions as training examples.

```
RUN_ROOT=/data/collect/<date> python -m egress.proxy --config egress/proxy.yaml &
RUN_ROOT=/data/collect/<date> TRACKER_TOKEN=... python -m agentrun.cli preflight \
    --pool configs/pool.yaml --job configs/tracker_qa.yaml --job configs/evalbot_regression.yaml
RUN_ROOT=/data/collect/<date> TRACKER_TOKEN=... python -m agentrun.cli collect \
    --pool configs/pool.yaml --job configs/tracker_qa.yaml --job configs/evalbot_regression.yaml
RUN_ROOT=/data/collect/<date> python -m agentrun.cli summarize --log-dir /data/collect/<date>/logs/runner
RUN_ROOT=/data/collect/<date> python -m agentrun.cli export --job configs/tracker_qa.yaml --out exports/tracker_qa
python -m agentrun.cli inspect-export exports/tracker_qa --show 3
```

Layout:

- `agentrun/pool.py`, `agentrun/worker.py`: worker processes, each running
  several sessions concurrently on one asyncio loop. With `routing: project`
  each project has a fixed lane (worker); jobs with `routing: any` go to the
  least-loaded worker.
- `agentrun/scheduler.py`: when each question is released to the pool.
- `agentrun/session.py`: one session (teacher plan + tool calls). Session
  records go to `<out_dir>/<job>/sessions-wN.jsonl`, events to
  `logs/runner/worker-N.jsonl`.
- `agentrun/jobs/`: the job kinds (`tracker_qa`, `regression`).
- `agentrun/teacher/`: question templates, plans, answer phrasing.
- `agentrun/tools/`: tool schemas, argument checks, the tracker calls behind
  each tool, and the views that shape tracker bodies into tool results.
- `agentrun/tracker_client/`: tracker client (retries, rate limit, response
  cache, endpoint builders).
- `agentrun/net/`: HTTP/1.1 messages and the keep-alive connection pool.
- `agentrun/export/`: export filters, dedup, split, SFT example format,
  manifest, `inspect-export`.
- `agentrun/report.py`, `agentrun/tail.py`, `agentrun/replay.py`,
  `agentrun/health.py`: collection report, live log tail, session replay,
  preflight checks.
- `egress/`: the egress proxy all workers go through (access log, upstream
  credentials, response compression); `python -m egress.logtool` summarizes
  its access log.
- `docs/`: tracker API notes, architecture, runbook.
- `tests/`: `python -m unittest discover -s tests -t .`

The evalbot regression job shares the pool with tracker-qa; its sessions
are logged but never exported.
