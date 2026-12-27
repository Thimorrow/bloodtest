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


def run(project, binary):
    verify(project)
    expected = load(project)
    root = (BUILD / project).resolve()
    flags = ["--framework", "jest"] if project == JS else []
    data = subprocess.check_output([binary, "--native", "--serial", "--json", "--test-ids",
                                    *flags, *sorted(expected)], cwd=root, timeout=120)
    count = check_ids(root, expected, json.loads(data))
    verify(project)
    print(f"{project}: {count} matching IDs and outcomes in {len(expected)} files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodtest")
    args = parser.parse_args()
    for name in PINS:
        run(name, args.binary.resolve(strict=True))
