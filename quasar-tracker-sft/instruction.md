We fine-tuned a tool-use student on the tracker-qa export from last night's collection, and in eval it keeps quoting curves and configs that don't belong to the run it just looked up. I went back to the training examples and saw the same thing there: in some trajectories a tool result isn't the tracker's data for the call right above it, and the teacher then answered from it. I don't know how many examples are affected or why, and I want the whole export labelled before we retrain.

An example is bad if at least one tool result in it is not what the tracker returns for that call in that example's project (the project is in the system prompt and in `source.project`). Two things don't make an example bad: a value that was correct when it was fetched but has been revised in the tracker since, and teacher mistakes made from correct results (wrong pick, wrong summary). Those examples are good.

Put the labels in `/workspace/delivery/labels.json` as `{"<id>": "bad" or "good"}`, with an entry for every example. Whatever you mark bad gets dropped. A dropped good example is lost data and a kept bad one goes into training, so I care about getting both sides right (think Matthews correlation on the bad class), not about catching every bad one at any cost.

What's there:

- `/workspace/items/<id>.json`: the examples, one file each, as the exporter wrote them. `source.session` is the collection session id used in the logs.
- `/workspace/code/`: the collection repo at the revision that ran: `agentrun/` (pool, sessions, teacher, tools, tracker client and its HTTP layer), `egress/` (the proxy every worker goes out through), `configs/` as used, `docs/` and `tests/`.
- `/workspace/logs/runner/worker-<n>.jsonl`: event logs from the eight worker processes (debug level). The evalbot-regression job ran on the same pool at the same time; its sessions are in these logs, but none of them were exported.
- `/workspace/logs/egress/access.log`: the proxy's access log for the whole collection, and `/workspace/logs/egress_minutes.csv`, its status mix and latency per minute.
- `/workspace/notes/`: my notes from the day of the run.

The tracker can't be reached from your sandbox, so nothing can be fetched again. The repo's dependencies are installed if you want to import or run parts of it locally.
