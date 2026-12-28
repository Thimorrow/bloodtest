"""Check an isolated JSC run against the frozen Jest title multisets."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "public" / "real"))
from identity import load
from sources import BUILD, JS, PINS, ROOT, require, verify


def check_ids(root, expected, report, failed=()):
    wanted = Counter((path, title, "passed")
                     for path, titles in expected.items() for title in titles)
    for path, title in failed:
        key = (path, title, "passed")
        require(wanted[key] > 0, f"unknown failure: {key}")
        wanted[key] -= 1
        wanted[path, title, "failed"] += 1
    found = Counter((Path(test["file"]).resolve().relative_to(root).as_posix(),
                     " > ".join(test["titles"]), test["status"]) for test in report["tests"])
    require(wanted and found == wanted, f"missing {wanted - found}, unexpected {found - wanted}")
    require((report["engine"], report["files"], report["passed"], report["failed"],
             report["skipped"], len(report["errors"])) ==
            ("blood", len(expected), wanted.total() - len(failed), len(failed), 0, len(failed)), "incorrect summary")
    return wanted.total()


def run(project, binary, *, vitest_config=False):
    verify(project)
    expected = load(project)
    root = (BUILD / project).resolve()
    if vitest_config:
        args = [binary, "--config", "configs/vitest.config.ts", "--json", "--test-ids", *sorted(expected)]
        lane = "jsc-vitest"
    else:
        flags = ["--framework", "jest"] if project == JS else []
        args = [binary, "--native", "--serial", "--json", "--test-ids", *flags, *sorted(expected)]
        lane = "blood"
    data = subprocess.check_output(args, cwd=root, timeout=120)
    count = check_ids(root, expected, json.loads(data))
    verify(project)
    print(f"{project} ({lane}): {count} matching IDs and outcomes in {len(expected)} files")
    return {"project": project, "engine": lane, "files": len(expected), "tests": count, "status": "match"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodtest")
    parser.add_argument("--write", type=Path, help="write verified JSON summary for upstream/rows.py")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    results = [run(name, binary) for name in PINS]
    results.append(run("zod", binary, vitest_config=True))
    if args.write:
        args.write.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
