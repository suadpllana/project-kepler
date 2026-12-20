# Tracker read API (v2), the parts agentrun uses

Base path `/v2`. All endpoints are read-only and return JSON.

## Scoping

Run names are only unique within a project (`baseline` exists in most of
them), so every request must say which project it is about:

    X-Project: <project slug>

A request without the header gets `400`. A request for a run that does not
exist in that project gets `404 {"error": "not_found", ...}`. Because the
same URL returns different data for different projects, every scoped
response is sent with `Vary: X-Project`.

Auth is a bearer token; the egress proxy forwards it unchanged.

## Load shedding

The tracker is shared with the training fleet's loggers. When it is busy it
answers `429 {"error": "rate_limited"}` without a `Retry-After`; back off and
retry. During maintenance it answers `503` with `Retry-After`.

## Endpoints

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/v2/runs?tag=&state=&limit=` | `{"runs": [{"name", "state", "tags", "updated_at"}]}`, newest first |
| GET | `/v2/runs/{run}` | `{"name", "state", "step", "total_steps", "tags", "config", "created_at", "updated_at"}` |
| GET | `/v2/runs/{run}/metrics/{key}?agg=last\|min\|max` | `{"key", "agg", "step", "value"}` |
| GET | `/v2/runs/{run}/metrics/{key}?step=N` | `{"key", "step", "value"}`; nearest logged step at or before N |
| GET | `/v2/runs/{run}/history/{key}?every=N` | `{"key", "every", "points": [[step, value], ...]}` |

Metric keys logged by the training stack: `train_loss`, `val_loss`,
`val_acc`, `grad_norm`. Validation metrics are logged every 250 or 500 steps
depending on the project, training metrics every 50.

## Caching headers

Data for a run that has stopped (`finished` or `crashed`) does not change,
so those responses are cacheable:

| Response | Cache-Control |
| --- | --- |
| run info, stopped run | `private, max-age=300` |
| metric value, stopped run | `private, max-age=300` |
| history, stopped run | `private, max-age=120` |
| anything about a `running` run | `no-store` |
| run listing | `no-store` |
| 404 | `private, max-age=30` |
| 429, 5xx | `no-store` |

Clients may cache these responses privately for the stated time, keyed on the
URL and the headers named in `Vary`.
