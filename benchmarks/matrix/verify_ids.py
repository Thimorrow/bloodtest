"""Check native JSC or pure BloodJS runs against the frozen Jest title multisets."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys

REAL_DIR = Path(__file__).resolve().parents[1] / "public" / "real"
sys.path.insert(0, str(REAL_DIR))
from identity import load as load_expected
from sources import BUILD, JS, PINS, ROOT, require, verify as verify_project

REQUIRED_KEYS = ("engine", "files", "passed", "failed", "skipped", "errors", "tests")
VALID_STATUSES = ("passed", "failed", "skipped")


def _require_int(value, label):
    require(type(value) is int and value >= 0, f"invalid {label}: {value!r}")
    return value


def _relative_file(root, value):
    require(isinstance(value, str) and bool(value.strip()), f"invalid test file: {value!r}")
    try:
        return (root / value).resolve().relative_to(root).as_posix()
    except ValueError as exc:
        raise ValueError(f"test file outside root {root}: {value!r}") from exc


def check_ids(root, expected, report, failed=(), *, engine="blood", returncode=None):
    root = Path(root).resolve()
    require(isinstance(expected, dict) and bool(expected), "expected inventory must be a non-empty dict")
    wanted = Counter()
    for path, titles in expected.items():
        require(isinstance(path, str) and bool(path) and not Path(path).is_absolute()
                and ".." not in Path(path).parts, f"invalid expected file: {path!r}")
        require(isinstance(titles, list) and bool(titles), f"expected titles missing for {path}")
        for title in titles:
            require(isinstance(title, str) and bool(title), f"invalid expected title in {path}: {title!r}")
            wanted[path, title, "passed"] += 1
    for item in failed:
        require(isinstance(item, (tuple, list)) and len(item) == 2, f"invalid failure entry: {item!r}")
        path, title = item
        key = (path, title, "passed")
        require(wanted[key] > 0, f"unknown failure: {key}")
        wanted[key] -= 1
        wanted[path, title, "failed"] += 1

    require(isinstance(report, dict), "report must be a JSON object")
    missing_keys = [key for key in REQUIRED_KEYS if key not in report]
    require(not missing_keys, f"missing report keys: {missing_keys}")
    require(isinstance(report["engine"], str) and report["engine"] == engine,
            f"wrong engine: expected {engine!r}, got {report['engine']!r}")
    files_count = _require_int(report["files"], "files")
    passed_count = _require_int(report["passed"], "passed")
    failed_count = _require_int(report["failed"], "failed")
    skipped_count = _require_int(report["skipped"], "skipped")
    require(not report.get("incomplete"), "report marked incomplete")
    if "not_run_files" in report:
        require(_require_int(report["not_run_files"], "not_run_files") == 0, "not_run_files must be 0")

    errors = report["errors"]
    require(isinstance(errors, list) and all(isinstance(err, str) and bool(err) for err in errors),
            "invalid errors list")
    tests = report["tests"]
    require(isinstance(tests, list), "invalid tests list")

    found = Counter()
    skipped_tests = []
    for test in tests:
        require(isinstance(test, dict), f"invalid test entry: {test!r}")
        for key in ("file", "titles", "status"):
            require(key in test, f"missing test key {key!r}: {test!r}")
        rel = _relative_file(root, test["file"])
        titles = test["titles"]
        require(isinstance(titles, list) and bool(titles)
                and all(isinstance(part, str) and bool(part) for part in titles),
                f"invalid titles in {rel}: {titles!r}")
        status = test["status"]
        require(isinstance(status, str) and status in VALID_STATUSES,
                f"invalid status in {rel}: {status!r}")
        title = " > ".join(titles)
        if status == "skipped":
            skipped_tests.append((rel, title))
        found[rel, title, status] += 1

    require(skipped_count == 0 and not skipped_tests,
            f"unexpected skips: count={skipped_count}, tests={skipped_tests}")
    require(wanted and found == wanted, f"missing {wanted - found}, unexpected {found - wanted}")
    require((files_count, passed_count, failed_count, skipped_count, len(errors)) ==
            (len(expected), wanted.total() - len(failed), len(failed), 0, len(failed)),
            "incorrect summary")
    if returncode is not None:
        expected_exit = 1 if failed else 0
        require(type(returncode) is int and returncode == expected_exit,
                f"unexpected exit code: expected {expected_exit}, got {returncode!r}")
    return wanted.total()


def command_for(project, binary, *, vitest_config=False, blood=False, files=()):
    require(not (blood and vitest_config), "cannot combine --blood with vitest_config")
    if blood:
        return [binary, "--blood", "--json", "--test-ids", *files], "bloodjs", "bloodjs"
    if vitest_config:
        return [binary, "--config", "configs/vitest.config.ts", "--json", "--test-ids", *files], "jsc-vitest", "blood"
    flags = ["--framework", "jest"] if project == JS else []
    return [binary, "--native", "--serial", "--json", "--test-ids", *flags, *files], "blood", "blood"


def run(project, binary, *, vitest_config=False, blood=False, build_root=BUILD):
    build_root = Path(build_root).resolve()
    verify_project(project, build_root)
    expected = load_expected(project, build_root)
    root = (build_root / project).resolve()
    args, lane, engine = command_for(
        project, binary, vitest_config=vitest_config, blood=blood, files=sorted(expected)
    )
    proc = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=120)
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        detail = (proc.stderr or proc.stdout).strip()[:500]
        raise ValueError(f"{project} ({lane}): invalid JSON (exit {proc.returncode}): {detail}") from exc
    count = check_ids(root, expected, report, engine=engine, returncode=proc.returncode)
    verify_project(project, build_root)
    print(f"{project} ({lane}): {count} matching IDs and outcomes in {len(expected)} files")
    return {"project": project, "engine": lane, "files": len(expected), "tests": count, "status": "match"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=ROOT / "bloodtest")
    parser.add_argument("--blood", action="store_true",
                        help="verify pure bloodtest --blood --json --test-ids against both pinned inventories")
    parser.add_argument("--build-root", type=Path, default=BUILD,
                        help="directory holding pinned archives and extracted project trees (default: build/real)")
    parser.add_argument("--write", type=Path, help="write verified JSON summary for upstream/rows.py")
    args = parser.parse_args(argv)
    binary = args.binary.resolve(strict=True)
    build_root = args.build_root.resolve()
    plan = ([(name, False, True) for name in PINS] if args.blood
            else [(name, False, False) for name in PINS] + [("zod", True, False)])
    results = []
    failures = []
    for name, vitest_config, blood in plan:
        try:
            results.append(run(name, binary, vitest_config=vitest_config, blood=blood, build_root=build_root))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            lane = "bloodjs" if blood else ("jsc-vitest" if vitest_config else "blood")
            failures.append((name, lane, str(exc)))
            print(f"{name} ({lane}): FAILED - {exc}", file=sys.stderr)
    if failures:
        return 1
    if args.write:
        args.write.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
