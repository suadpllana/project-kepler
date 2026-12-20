# agentrun

Collects tool-use trajectories for SFT by running a programmatic teacher
against internal APIs (currently the experiment tracker), and exports the
successful sessions as training examples.

```
RUN_ROOT=/data/collect/<date> TRACKER_TOKEN=... python -m egress.proxy --config egress/proxy.yaml &
RUN_ROOT=/data/collect/<date> TRACKER_TOKEN=... python -m agentrun.cli collect \
    --pool configs/pool.yaml --job configs/tracker_qa.yaml --job configs/evalbot_regression.yaml
RUN_ROOT=/data/collect/<date> python -m agentrun.cli export --job configs/tracker_qa.yaml --out exports/tracker_qa
```

Layout:

- `agentrun/pool.py`, `agentrun/worker.py`: worker processes, each running a few
  sessions concurrently. With `routing: project` each project has a fixed
  lane (worker); otherwise all workers pull from one shared queue.
- `agentrun/session.py`: one session (teacher plan + tool calls), logged to
  `logs/runner/worker-N.jsonl`.
- `agentrun/teacher/`: question plans and answer phrasing.
- `agentrun/tools/`: tool definitions and their tracker calls.
- `agentrun/tracker_client/`: HTTP client: per-worker connection pool,
  rate limit, retries, response cache.
- `agentrun/export/`: export filters and the SFT example format.
- `egress/`: the egress proxy all workers go through.
- `docs/tracker_api.md`: the tracker endpoints we use.

The evalbot regression job shares the pool with tracker-qa; its sessions
are logged but never exported.
