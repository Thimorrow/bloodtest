"""Run the pinned synthetic suite. Only complete, validated results reach stdout."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from fixtures import PINS, SIZES, digest, generate
from measure import processes, watch
from runners import MODULES, ROOT, RUNNERS, require


def read(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True, timeout=15).strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def host():
    if sys.platform == "darwin":
        system = "macOS " + read("sw_vers", "-productVersion") + " " + read("sw_vers", "-buildVersion")
        cpu = read("sysctl", "-n", "machdep.cpu.brand_string")
        ram = int(read("sysctl", "-n", "hw.memsize"))
    elif sys.platform == "linux":
        system = next(line.split("=", 1)[1].strip('"') for line in
                      Path("/etc/os-release").read_text().splitlines() if line.startswith("PRETTY_NAME="))
        cpu = next(line.split(":", 1)[1].strip() for line in
                   Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name"))
        ram = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    else:
        raise ValueError("Requires macOS or Linux")
    return {"os": system, "kernel": platform.release(), "arch": platform.machine(),
            "cpu": cpu, "logical_cpus": os.cpu_count(), "ram_bytes": ram}


def versions(names):
    base = read("git", "rev-parse", "HEAD")
    subprocess.run(["git", "diff", "--quiet", base, "--", ".", ":!benchmarks/public", ":!benchmarks/matrix", ":!ROADMAP.md", ":!BENCHMARKS.md"],
                   cwd=ROOT, check=True)
    info = {"python": platform.python_version(), "base": base,
            "runners_lock_sha256": sha(MODULES.parent / "package-lock.json"),
            "harness_sha256": digest({f.name: f.read_text() for f in Path(__file__).parent.glob("*.py")})}
    if set(names) & {"jsc", "standalone"}:
        info["blood"] = read("blood", "--version")
        info["go"] = read("go", "version")
        require(info["blood"].split()[1] == "0.0.25", "need Blood 0.0.25")
        require(info["go"].split()[2] == "go1.27.4", "need Go 1.27.4")
        for name, tool in (("jsc", "bloodtest"), ("standalone", "bloodjs")):
            if name in names:
                info[name] = {"version": read(ROOT / tool, "--version"), "sha256": sha(ROOT / tool)}
    if "bun" in names:
        info["bun"] = read("bun", "--version")
        require(info["bun"] == "1.3.13", "need Bun 1.3.13")
    if set(names) & {"vitest", "jest", "jsc"}:
        info["node"] = read("node", "--version")
        require(info["node"] == "v24.22.2", "need Node 24.22.2")
    for name, version in (("vitest", "5.1.2"), ("jest", "30.5.2")):
        if name in names:
            info[name] = json.loads((MODULES / name / "package.json").read_text())["version"]
            require(info[name] == version, f"need {name} {version}")
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--runners", nargs="+", choices=RUNNERS, default=RUNNERS)
    parser.add_argument("--workloads", nargs="+", choices=SIZES, default=list(SIZES))
    parser.add_argument("--modes", nargs="+", choices=["cold", "warm", "watch"],
                        default=["cold", "warm", "watch"])
    args = parser.parse_args()
    if args.runs < 2:
        parser.error("use at least two repetitions")
    for values in (args.runners, args.workloads, args.modes):
        if len(set(values)) != len(values):
            parser.error("duplicate selection")
    result = {"schema": 1, "kind": "synthetic", "host": host(), "versions": versions(args.runners),
              "runs": args.runs, "workers": 1, "isolation": "fresh globals per file",
              "runner_order": args.runners, "workloads": {}}
    for workload in args.workloads:
        sources, ids = generate(workload)
        require(digest(sources) == PINS[workload], "fixture pin changed")
        print(f"Checking {workload}", file=sys.stderr)
        modes = [mode for mode in args.modes if mode != "watch"]
        results = processes(args.runners, sources, ids, args.runs, modes) if modes else {}
        if "watch" in args.modes:
            results["watch"] = {}
            for name in args.runners:
                print(f"Watch: {name}", file=sys.stderr)
                results["watch"][name] = (
                    {"unsupported": "no standalone watcher"} if name == "standalone"
                    else watch(name, sources, ids, args.runs))
        result["workloads"][workload] = {
            "sha256": digest(sources), "files": SIZES[workload][0], "ids": ids,
            "verified": {"passed": len(ids), "failed": 0, "skipped": 0},
            "fault": {"passed": len(ids) - 1, "failed": 1, "skipped": 0, "failed_ids": ids[:1]},
            "results": results}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
