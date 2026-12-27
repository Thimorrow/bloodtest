"""Recompute the Markdown tables from complete JSONL captures, offline."""

import hashlib
import json
import math
import statistics
import sys
from pathlib import Path

from sources import HERE, JS, PINS, require

EXPECTED = {
    JS: ["jsc", "standalone", "bun", "jest", "vitest"],
    "zod": ["jsc-direct", "bun", "jest", "vitest-shared"],
}


def read(path):
    rows = [json.loads(line) for line in Path(path).read_text().splitlines()]
    require(rows[0]["repetitions"] == 20, "expected 20 measurements")
    for project in PINS:
        manifest = (HERE / (project + ".json")).read_bytes()
        ids = json.loads(manifest)
        meta, = [r for r in rows if r.get("project") == project and "manifest" in r]
        require(meta["manifest"] == hashlib.sha256(manifest).hexdigest(), "manifest changed")
        require(meta["archive"] == PINS[project][2] and meta["files"] == len(ids), "source changed")
        require(meta["passed"] == sum(map(len, ids.values())) and
                meta["failed"] == meta["skipped"] == 0, "inventory changed")
        if "target" not in meta:
            for engine in ("blood", "bloodjs") if project == JS else ("blood",):
                probes, = [r["filters"] for r in rows if r.get("project") == project
                           and r.get("engine") == engine]
                require(probes == sum(len(set(names)) for names in ids.values()), "filter count")
    return rows


def metrics(rows, watch):
    key, n, size = ("block", 4, 5) if watch else ("round", 20, 1)
    require([r[key] for r in rows] == list(range(1, n + 1)), "incomplete or duplicated rounds")
    samples = [r["wall_ns"] if watch else [r["wall_ns"]] for r in rows]
    require(all(len(s) == size for s in samples), "wrong sample size")
    ms = [value / 1e6 for batch in samples for value in batch]
    require(min(ms) > 0 and min(r["rss"] for r in rows) > 0, "invalid samples")
    q1, _, q3 = statistics.quantiles(ms, method="inclusive")
    slow = [str(i + 1) for i, t in enumerate(ms) if t > q3 + 1.5 * (q3 - q1)]
    rss = statistics.median(r["rss"] for r in rows) / 2**20
    tree = [r["tree_rss"] for r in rows if r["tree_rss"] and r["scans"]]
    tree_text = f"{statistics.median(tree) / 2**20:.1f}" if len(tree) == n else "n/a"
    return (f"{statistics.median(ms):.2f} | {sorted(ms)[math.ceil(.95 * len(ms)) - 1]:.2f} | "
            f"{max(ms):.2f} | {rss:.1f} | {tree_text} | {', '.join(slow) or 'none'}")


def render(process, edits):
    require(process[0] == edits[0], "host or tools differ")
    lines = ["# Unchanged upstream tests", "",
             "See [method and limits](README.md) before comparing. Every row has 20 timings.",
             "Times are milliseconds. Memory is the median high-water mark in MiB from wait4",
             "and the median sampled tree maximum. Watch memory covers four sessions per row.",
             "Slow observations above the upper Tukey fence remain in all statistics.", "",
             "Zod direct JSC does not apply ts-jest. Zod Vitest shares globals. Standalone",
             "has aggregate evidence only. These rows do not establish like-for-like speedups."]
    for project, names in EXPECTED.items():
        lines.extend(["", "## " + project])
        for mode in ("cold", "warm", "watch"):
            watch = mode == "watch"
            group = [r for r in (edits if watch else process)
                     if r.get("project") == project and r.get("mode") == mode]
            expected = [n for n in names if not (watch and n == "standalone")]
            require(set(r["runner"] for r in group) == set(expected), "runner set")
            lines.extend(["", "### " + mode.title(), "",
                          "| Runner | Median | p95 | Max | RSS | Tree | Slow sample numbers |",
                          "|---|---:|---:|---:|---:|---:|---|"])
            for name in expected:
                values = metrics([r for r in group if r["runner"] == name], watch)
                lines.append(f"| {name} | {values} |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(render(*[read(p) for p in (sys.argv[1:] or [HERE / "process.jsonl", HERE / "watch.jsonl"])]))
