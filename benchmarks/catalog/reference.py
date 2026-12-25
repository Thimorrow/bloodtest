"""Measure fresh CLIs and edit latency on one machine with pinned runners."""

import json
import os
import platform
import subprocess as sp
import tempfile
from pathlib import Path

from compare import ROOT, compare
from watch import MODES, measure


def environment():
    host = {"platform": platform.platform(), "cpus": os.cpu_count()}
    if hasattr(os, "sched_getaffinity"):
        host["available_cpus"] = len(os.sched_getaffinity(0))
    if Path("/proc/cpuinfo").exists():
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                host["cpu"] = line.partition(":")[2].strip()
                break
    for name in ("cpu.max", "memory.max"):
        path = Path("/sys/fs/cgroup") / name
        if path.is_file():
            host[name] = path.read_text().strip()
    return host


def load():
    data = {"load_average": os.getloadavg()}
    if Path("/proc/stat").exists():
        fields = Path("/proc/stat").read_text().splitlines()[0].split()
        if len(fields) >= 9:
            data["steal_ticks"] = int(fields[8])
    path = Path("/sys/fs/cgroup/cpu.stat")
    if path.is_file():
        for line in path.read_text().splitlines():
            key, value = line.split()
            if key in ("nr_throttled", "throttled_usec"):
                data[key] = int(value)
    return data


def main():
    os.environ.setdefault("BLOODTEST_RUNNERS", str(ROOT / "benchmarks/runners"))
    runs = int(os.environ.get("RUNS", "21"))
    if runs < 1:
        raise SystemExit("RUNS must be a positive integer")
    result = {
        "commit": sp.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "dirty": bool(sp.check_output(["git", "status", "--porcelain"], cwd=ROOT)),
        "machine": environment(),
        "runs": runs,
        "before": load(),
    }
    names = ["bloodtest", "bun", "bloodtest-uncached", "vitest"]
    with tempfile.TemporaryDirectory(prefix="bloodtest-reference-") as tmp:
        result["cli"] = compare(Path(tmp), names, runs, check_cache=True)
    result["cli"]["cache"] = {
        "bloodtest": "compiled == 0 for each timed process",
        "bloodtest-uncached": "BLOODTEST_NO_CACHE=1, compiled > 0 for each timed process",
    }
    result["watch"] = {}
    for name in MODES:
        with tempfile.TemporaryDirectory(prefix="bloodtest-edit-") as tmp:
            result["watch"][name] = measure(name, Path(tmp), runs)
    result["after"] = load()
    dest = ROOT / "build" / "reference.json"
    dest.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=dest.parent, delete=False) as out:
        json.dump(result, out, indent=2)
        out.write("\n")
    Path(out.name).replace(dest)
    print(f"{runs} measurements per case. Validated baseline, 16 named failures and repair.")
    for mode, group in (("process", result["cli"]["runners"]), ("edit", result["watch"])):
        for name, row in group.items():
            print(f"{mode:7} {name:20} median {row['median_ms']:8.3f} ms  p95 {row['p95_ms']:8.3f} ms")
    print("Raw samples, versions and load in build/reference.json")


if __name__ == "__main__":
    main()
