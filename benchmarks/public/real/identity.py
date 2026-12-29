"""Compare complete-file results to the pinned upstream Jest inventory."""

import json
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from sources import BUILD, HERE, JS, ROOT, files, require


def report_ids(project, data):
    require(data["success"] and data["numFailedTests"] == data["numPendingTests"] ==
            data["numTodoTests"] == 0, "non-green runner report")
    ids = {}
    for suite in data["testResults"]:
        path = str(Path(suite["name"]).resolve().relative_to(BUILD / project))
        require(path not in ids and suite["status"] == "passed", "duplicate or failed file")
        titles = []
        for case in suite["assertionResults"]:
            require(case["status"] == "passed", "unexpected test status")
            titles.append(" > ".join([a for a in case["ancestorTitles"] if a] + [case["title"]]))
        ids[path] = sorted(titles)
    require(sum(map(len, ids.values())) == data["numPassedTests"] == data["numTotalTests"], "totals")
    return ids


def bun_ids(output):
    ids = defaultdict(list)
    for line in output.splitlines():
        if line.startswith("src/") and line.endswith(":"):
            path = line[:-1]
            require(path not in ids, "repeated Bun file")
        elif line.startswith("(pass) "):
            ids[path].append(re.sub(r" \[[\d.]+ms\]$", "", line[7:]))
    count = sum(map(len, ids.values()))
    require(re.search(rf"^ +{count} pass\n +0 fail\n +\d+ expect\(\) calls\n"
                      rf"Ran {count} tests? across {len(ids)} files?\.", output, re.M), "Bun summary")
    return {path: sorted(names) for path, names in ids.items()}


def load(project, build_root=BUILD):
    ids = json.loads((HERE / (project + ".json")).read_text())
    require(sorted(ids) == files(project, build_root), "selection differs from pinned manifest")
    return ids


def filtered(project, ids, engine, env):
    # The published native reporters return counts only. Cross-check all
    # substring filters per file, including repeated and overlapping labels.
    flags = ["--blood"] if engine == "bloodjs" else ["--native"]
    if engine == "blood" and project == JS:
        flags += ["--framework", "jest"]
    checks = 0
    for path, names in ids.items():
        for label in sorted(set(names)):
            result = subprocess.check_output(
                [ROOT / "bloodtest", *flags, "--serial", "--json", "--filter", label, path],
                env=env, cwd=BUILD / project, timeout=30)
            data = json.loads(result)
            hits = sum(label in name for name in names)
            require((data["engine"], data["files"], data["passed"], data["failed"], data["skipped"])
                    == (engine, 1, hits, 0, len(names) - hits), (engine, path, label))
            checks += 1
    return checks
