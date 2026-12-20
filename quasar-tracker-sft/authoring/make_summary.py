"""Write the per-minute summary table of the egress access log.

    python authoring/make_summary.py <task-dir>

Reads environment/inputs/logs/egress/access.log with the shipped parser
(code/egress/logtool.py) and writes environment/inputs/logs/egress_minutes.csv:
one row per minute of the collection with the request count, the status mix,
how many bodies went out gzipped and the upstream latency quantiles. It is the
same view as `python -m egress.logtool access.log --minutes`, flattened to a
table; it holds aggregates only, nothing per item.
"""
from __future__ import annotations

import csv
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

STATUSES = (200, 404, 429, 502, 503, 504)


def main() -> None:
    task = sys.argv[1]
    inputs = os.path.join(task, "environment", "inputs")
    sys.path.insert(0, os.path.join(inputs, "code"))
    from egress.logtool import _q, read_log  # noqa: E402

    entries = list(read_log(os.path.join(inputs, "logs", "egress", "access.log")))
    t0 = min(e.ts for e in entries)
    t0 -= t0 % 60
    status: dict[int, Counter] = defaultdict(Counter)
    lat: dict[int, list[float]] = defaultdict(list)
    gz: Counter = Counter()
    for e in entries:
        m = int((e.ts - t0) // 60)
        status[m][e.status] += 1
        lat[m].append(e.ms)
        if e.encoding == "gzip":
            gz[m] += 1
    out = os.path.join(inputs, "logs", "egress_minutes.csv")
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["minute_utc", "requests"] + [f"status_{s}" for s in STATUSES]
                   + ["status_other", "gzipped", "upstream_ms_p50", "upstream_ms_p90", "upstream_ms_max"])
        for m in sorted(status):
            c = status[m]
            when = datetime.fromtimestamp(t0 + 60 * m, tz=timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
            other = sum(n for s, n in c.items() if s not in STATUSES)
            w.writerow([when, sum(c.values())] + [c.get(s, 0) for s in STATUSES]
                       + [other, gz[m], _q(lat[m], 0.5), _q(lat[m], 0.9), _q(lat[m], 1.0)])
    print(f"wrote {out}: {len(status)} minutes, {len(entries)} lines")


if __name__ == "__main__":
    main()
