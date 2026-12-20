"""Read the proxy's access log.

    python -m egress.logtool logs/egress/access.log            # summary
    python -m egress.logtool logs/egress/access.log --slow 20  # slowest upstream calls
    python -m egress.logtool logs/egress/access.log --minutes  # status mix per minute

The summary is what the on-call checks first when a collection looks slow:
request rate, status mix, upstream latency per endpoint family, and the
minutes in which the tracker shed load or timed out.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator

LINE_RE = re.compile(
    r'^(?P<ts>\S+) (?P<peer>\S+) "(?P<method>\S+) (?P<target>\S+) HTTP/(?P<version>[\d.]+)" '
    r'(?P<status>\d{3}) (?P<sent>\d+) (?P<upstream_bytes>\d+) (?P<ms>[\d.]+) "(?P<ua>[^"]*)" '
    r'(?P<enc>\S+) rid=(?P<rid>\S+)$'
)


@dataclass
class Entry:
    ts: float
    peer: str
    method: str
    target: str
    status: int
    sent: int
    upstream_bytes: int
    ms: float
    ua: str
    encoding: str
    rid: str

    @property
    def path(self) -> str:
        return self.target.split("?", 1)[0]

    @property
    def start(self) -> float:
        """When the upstream call began (the line is written when the response is ready)."""
        return self.ts - self.ms / 1000.0


def parse_line(line: str) -> Entry | None:
    m = LINE_RE.match(line.rstrip("\n"))
    if m is None:
        return None
    g = m.groupdict()
    ts = datetime.fromisoformat(g["ts"].replace("Z", "+00:00")).timestamp()
    return Entry(ts, g["peer"], g["method"], g["target"], int(g["status"]), int(g["sent"]),
                 int(g["upstream_bytes"]), float(g["ms"]), g["ua"], "" if g["enc"] == "-" else g["enc"],
                 "" if g["rid"] == "-" else g["rid"])


def read_log(path: str) -> Iterator[Entry]:
    with open(path) as fh:
        for line in fh:
            e = parse_line(line)
            if e is not None:
                yield e


def family(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    # /<upstream>/v2/runs/<run>/<kind>/<key>
    if len(parts) >= 3 and parts[1] == "v2":
        rest = parts[2:]
        if len(rest) == 1:
            return f"{parts[0]} {rest[0]}"
        if len(rest) == 2:
            return f"{parts[0]} {rest[0]}/*"
        return f"{parts[0]} {rest[0]}/*/{rest[2]}"
    return parts[0] if parts else "/"


def _q(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))], 1)


def summarize(entries: list[Entry]) -> dict:
    if not entries:
        return {"lines": 0}
    t0 = min(e.ts for e in entries)
    t1 = max(e.ts for e in entries)
    by_status = Counter(e.status for e in entries)
    lat: dict[str, list[float]] = defaultdict(list)
    for e in entries:
        lat[family(e.path)].append(e.ms)
    agents = Counter(e.ua.split(" ")[0] for e in entries)
    gz = sum(1 for e in entries if e.encoding == "gzip")
    return {
        "lines": len(entries),
        "span_min": round((t1 - t0) / 60.0, 1),
        "rate_per_s": round(len(entries) / max(t1 - t0, 1e-9), 1),
        "status": dict(sorted(by_status.items())),
        "gzipped": gz,
        "peers": len({e.peer for e in entries}),
        "user_agents": dict(agents.most_common(5)),
        "upstream_ms": {f: {"n": len(v), "p50": _q(v, 0.5), "p90": _q(v, 0.9), "p99": _q(v, 0.99), "max": _q(v, 1.0)}
                        for f, v in sorted(lat.items())},
    }


def per_minute(entries: list[Entry]) -> list[dict]:
    if not entries:
        return []
    t0 = min(e.ts for e in entries)
    rows: dict[int, Counter] = defaultdict(Counter)
    slow: dict[int, list[float]] = defaultdict(list)
    for e in entries:
        m = int((e.ts - t0) // 60)
        rows[m][e.status] += 1
        slow[m].append(e.ms)
    return [{"minute": m, "status": dict(sorted(c.items())), "p90_ms": _q(slow[m], 0.9)} for m, c in sorted(rows.items())]


def slowest(entries: list[Entry], n: int) -> list[dict]:
    top = sorted(entries, key=lambda e: e.ms, reverse=True)[:n]
    return [{"ts": datetime.utcfromtimestamp(e.ts).isoformat(timespec="milliseconds") + "Z", "status": e.status,
             "ms": e.ms, "target": e.target, "rid": e.rid} for e in top]


def main() -> None:
    ap = argparse.ArgumentParser(prog="egress.logtool")
    ap.add_argument("path")
    ap.add_argument("--slow", type=int, default=0, help="list the N slowest upstream calls")
    ap.add_argument("--minutes", action="store_true", help="status mix and p90 latency per minute")
    args = ap.parse_args()
    entries = list(read_log(args.path))
    out: dict = {"summary": summarize(entries)}
    if args.minutes:
        out["minutes"] = per_minute(entries)
    if args.slow:
        out["slowest"] = slowest(entries, args.slow)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
