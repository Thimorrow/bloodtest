"""Run independent checks, preserving process isolation and failure details."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess
import sys
import time

REPORT = Path("build/test-results.json")
CHECKS = {
    "blood": ["blood", "test"],
    "catalog": ["node", "benchmarks/catalog/self-test.mjs"],
    "native": ["./bloodtest", "--native", "benchmarks/catalog/run.mjs"],
    "compare": ["python3", "benchmarks/catalog/compare.py", "--self-test", "bloodjs"],
    "numeric": ["python3", "benchmarks/numeric.py", "--self-test"],
    "examples": ["./bloodtest", "--blood", "examples"],
    "go": ["go", "test", "./..."],
}


def dependent_files(changed, files):
    # Test modules double as fixtures. Follow references transitively, including
    # package-qualified imports and literal module names in dynamic imports.
    by_module = {Path(name).stem: name for name in files}
    consumers = {}
    for name in files:
        for word in set(re.findall(rb"\w+", Path(name).read_bytes())):
            source = by_module.get(word.decode("ascii"))
            if source:
                consumers.setdefault(source, set()).add(name)
    selected = set(changed)
    pending = list(selected)
    while pending:
        for name in consumers.get(pending.pop(), ()):
            if name not in selected:
                selected.add(name)
                pending.append(name)
    return sorted(selected)


def select(args, files):
    if args.mode == "failed":
        if not REPORT.is_file():
            raise SystemExit("No completed batch. Run test-full first.")
        previous = json.loads(REPORT.read_text())
        names = [name for name, result in previous.items() if result["status"] == "failed"]
        if not names:
            raise SystemExit("No recorded failures. Run test-full for a new result.")
        return names
    if args.mode == "affected":
        if args.files:
            return args.files
        # Narrow automatically only for edits to standalone test files.
        def paths(*command):
            return set(subprocess.check_output(["git", *command]).decode().split("\0")) - {""}
        changed = paths("diff", "--name-only", "--no-renames", "-z", args.base, "--")
        changed |= paths("ls-files", "--others", "--exclude-standard", "-z")
        if changed and changed <= files and all(Path(f).name.startswith("test_") for f in changed):
            return dependent_files(changed, files)
        print("No safe narrow selection. Running all checks.", flush=True)
    return list(CHECKS) + sorted(files)


def run(name):
    command = CHECKS.get(name) or [sys.executable, "-m", "unittest", "discover",
                                   "-s", "tests", "-p", Path(name).name, "-v"]
    start = time.monotonic()
    try:
        p = subprocess.run(command, cwd="compiler" if name == "go" else None,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        code, output = p.returncode, p.stdout
    except OSError as error:
        code, output = 127, str(error).encode()
    status = "passed" if code == 0 else "failed"
    # Before Python 3.12 unittest exits successfully even for empty discovery.
    empty_summary = code == 0 and re.search(rb"^Ran 0 tests in [^\r\n]+\r?\n\r?\nOK\r?\n?\Z", output, re.M)
    if name not in CHECKS and (code == 5 or empty_summary):
        status = "empty"
    return name, dict(status=status, code=code, seconds=round(time.monotonic()-start, 3)), output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["full", "affected", "failed"])
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--base", default="HEAD")
    parser.add_argument("files", nargs="*")
    args = parser.parse_intermixed_args()
    files = {str(f) for f in Path("tests").glob("*.py")}
    if not files or args.jobs < 1:
        parser.error("Expected tests/*.py and at least one worker")
    names = list(dict.fromkeys(select(args, files)))
    unknown = set(names) - files - CHECKS.keys()
    if unknown:
        parser.error(f"Missing or unknown tests: {sorted(unknown)}")
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.unlink(missing_ok=True)
    results = {}

    def record(result):
        name, info, output = result
        print(f"--- {name}: {info['status']} ({info['seconds']}s)", flush=True)
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        results[name] = info

    # Keep compiler and benchmark checks away from timing-sensitive suites.
    for name in names:
        if name in CHECKS:
            record(run(name))
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        pending = [pool.submit(run, name) for name in names if name in files]
        for future in concurrent.futures.as_completed(pending):
            record(future.result())
    REPORT.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    failed = [n for n, r in results.items() if r["status"] == "failed"]
    print(f"{len(results)} groups, {len(failed)} failed", *failed)
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
