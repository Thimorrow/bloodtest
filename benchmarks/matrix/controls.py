"""Verify reference failures, exit status, native watch recovery and repair."""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "public" / "real"))
from bench import command, setup
from edits import TARGETS
from identity import load
from verify_ids import check_ids
from measure import receive, stop
from sources import BUILD, JS, ROOT, require, verify

CHANGES = {
    JS: ("src/data-structures/graph/Graph.js", "return this.vertices[vertexKey];",
         "return undefined;", "Graph > should add vertices to graph"),
    "zod": ("src/types.ts", "return this._def.shape();",
            "throw new Error('shape control'); return this._def.shape();",
            "shape() should return schema of particular key"),
}


def native(data, names, failures):
    require(data["engine"] == "blood" and data["files"] == 1, "wrong execution")
    require((data["passed"], data["failed"], data["skipped"]) ==
            (len(names) - len(failures), len(failures), 0), "unexpected counts")
    errors = list(data["errors"])
    for title in sorted(failures, key=len, reverse=True):
        match = next((error for error in errors if error.partition(" > ")[2].startswith(title + ": ")), None)
        require(match is not None, (title, errors))
        errors.remove(match)
    require(not errors, errors)


def control(project, *, blood=False, build_root=BUILD):
    verify(project, build_root)
    target = TARGETS[project]
    names = load(project, build_root)[target]
    source, before, after, required = CHANGES[project]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        cwd = base / project
        original = build_root / project
        shutil.copytree(original, cwd, ignore=shutil.ignore_patterns("node_modules"))
        (cwd / "node_modules").symlink_to(original / "node_modules", target_is_directory=True)
        path = cwd / source
        body = path.read_bytes()
        require(body.count(before.encode()) == 1, "ambiguous mutation")
        env = setup(base / "home")

        def args(name, watch=False):
            if name == "bloodjs":
                return [ROOT / "bloodtest", "--blood", "--json", "--test-ids", target]
            args = command(project, name, base, [target], watch)
            if name == "jsc" and not watch:
                args.insert(1, "--test-ids")
            return args

        candidate = "bloodjs" if blood else "jsc"
        watcher = None if blood else subprocess.Popen(
            args("jsc", True), cwd=cwd, env=env, stdout=subprocess.PIPE, start_new_session=True)
        try:
            for stage in ("baseline", "failure", "repair"):
                if stage != "baseline":
                    if watcher:
                        time.sleep(0.35)
                    path.write_bytes(body.replace(before.encode(), after.encode())
                                     if stage == "failure" else body)
                if watcher:
                    watched = json.loads(receive("jsc", watcher.stdout))
                code = int(stage == "failure")
                for runner in ("jest", candidate):
                    result = subprocess.run(args(runner), cwd=cwd, env=env, capture_output=True,
                                            timeout=90)
                    require(result.returncode == code, (runner, stage, result.stderr[-500:]))
                    if runner == "jest":
                        report = base / "result.json"
                        suite, = json.loads(report.read_bytes())["testResults"]
                        report.unlink()
                        cases = suite["assertionResults"]
                        require(all(c["status"] in ("passed", "failed") for c in cases), "skip")
                        titles = [" > ".join(c["ancestorTitles"] + [c["title"]]) for c in cases]
                        require(sorted(titles) == names, "Jest inventory")
                        failures = [t for t, c in zip(titles, cases) if c["status"] == "failed"]
                        require(required in failures if code else not failures, failures)
                    else:
                        report = json.loads(result.stdout)
                        check_ids(cwd, {target: names}, report, [(target, t) for t in failures],
                                  engine="bloodjs" if blood else "blood", returncode=result.returncode)
                        if watcher:
                            native(report, names, failures)
                            native(watched, names, failures)
                print(json.dumps(dict(project=project, file=target, stage=stage, runner=candidate,
                                      tests=len(names), failures=failures, exit=code)), flush=True)
        finally:
            if watcher:
                stop(watcher)
                watcher.stdout.close()
        require(path.read_bytes() == body, "repair incomplete")
    verify(project, build_root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blood", action="store_true", help="compare fresh pure BloodJS runs with Jest")
    parser.add_argument("--build-root", type=Path, default=BUILD)
    options = parser.parse_args()
    for name in CHANGES:
        control(name, blood=options.blood, build_root=options.build_root.resolve())
