"""Diagnostic survey of the pinned Test262 archive, separate from the offline gate."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

import yaml

if __package__:
    from . import run, select_cases
else:
    import run
    import select_cases

AREAS = ("annexB", "built-ins", "intl402", "language")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_archive(archive, areas, fixtures=None):
    if digest(archive) != select_cases.DIGEST:
        raise ValueError("Unexpected Test262 archive SHA-256")
    prefix = "test262-" + select_cases.REVISION + "/"
    roots = tuple("test/" + area + "/" for area in areas)
    helpers, files = {}, {}
    with tarfile.open(archive) as tar:
        for entry in tar:
            if not entry.isfile() or not entry.name.startswith(prefix):
                continue
            path = entry.name[len(prefix):]
            if fixtures is not None and path.startswith(roots) and path.endswith(("_FIXTURE.js", "_FIXTURE.json")):
                folder, _, name = path.rpartition("/")
                fixtures.setdefault(folder, {})[name] = tar.extractfile(entry).read()
            if not entry.name.endswith(".js"):
                continue
            if path.startswith("harness/"):
                helpers[path[len("harness/"):]] = tar.extractfile(entry).read().decode()
            elif path.startswith(roots) and not path.endswith("_FIXTURE.js"):
                files[path] = tar.extractfile(entry).read().decode()
    if not files:
        raise ValueError("Empty Test262 selection")
    return helpers, files


def measure(binary, helpers, path, source, previous, fixtures=None, *, large=False, script_hosts=False, experimental=False):
    block = re.search(r"/\*---(.*?)---\*/", source, re.S)
    if not block:
        raise ValueError(f"{path}: missing Test262 metadata")
    meta = yaml.load(block[1], Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    case = dict(area=path, source=source, flags=meta.get("flags", []),
                includes=meta.get("includes", []), negative=meta.get("negative"))
    data = dict(harness=[helpers["sta.js"], helpers["assert.js"]],
                includes=helpers, cases={path: case})
    rows = {}
    can_block = "CanBlockIsFalse" not in case["flags"]
    for item in run.script_cases(data, script_hosts=script_hosts):
        with tempfile.TemporaryDirectory() as tmp:
            name, _, skip, _, harness, target, is_async, negative = item
            if skip:
                status, reason = "skip", skip
            elif negative and negative["phase"] not in ("parse", "runtime"):
                status, reason = "skip", "phase"
            else:
                modules = {}
                try:
                    if fixtures and "import" in source and not (negative and negative["phase"] == "parse"):
                        modules = run.stage_fixtures(Path(tmp), path, fixtures)
                    raw = name.endswith("#raw")
                    host = script_hosts and "$262" in source and not raw
                    status, reason = run.candidate(binary, Path(tmp), target, negative,
                                                   "" if raw else "completed\n", is_async=is_async,
                                                   large=large, script_host=host, can_block=can_block,
                                                   experimental=experimental,
                                                   runtime_harness=harness if script_hosts and not raw else None)
                except subprocess.TimeoutExpired:
                    status, reason = "error", "timeout"
                except UnicodeError:
                    status, reason = "error", "invalid UTF-8 output"
            row = {"status": status}
            if reason:
                row["reason"] = reason
            if previous is not None and status == "pass" and previous[name]["status"] != "pass":
                # Keep the independent reference outcome separate. A disagreement
                # is never counted as a Node-confirmed improvement.
                try:
                    ref, detail = run.evaluate(binary, Path(tmp), item, fixtures=modules,
                                               large=large, script_hosts=script_hosts, can_block=can_block,
                                               experimental=experimental)
                except (subprocess.SubprocessError, ValueError, UnicodeError) as exc:
                    ref, detail = "error", type(exc).__name__
                row["verification"] = ref
                if detail:
                    row["verification_reason"] = detail
            rows[name] = row
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--bloodjs", type=Path, default=run.ROOT.parents[1] / "bloodjs")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--compare", type=Path, help="previous survey for the same selection")
    parser.add_argument("--area", choices=AREAS, action="append")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--large", action="store_true", help="use bloodjs --large for every execution")
    parser.add_argument("--script-hosts", action="store_true",
                        help="include raw scripts, blocking profiles, evalScript, createRealm, agents and IsHTMLDDA")
    parser.add_argument("--experimental", action="store_true", help="use bloodjs --experimental throughout")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.compare and args.compare.resolve() == args.report.resolve():
        parser.error("use a new path for the report")
    binary = args.bloodjs.resolve(strict=True)
    binary_hash = digest(binary)
    areas = sorted(set(args.area or AREAS))
    fixtures = {}
    helpers, files = read_archive(args.archive, areas, fixtures)
    previous = None
    if args.compare:
        baseline = json.loads(args.compare.read_bytes())
        if baseline["revision"] != select_cases.REVISION or baseline["areas"] != areas:
            parser.error("baseline revision or areas differ")
        if bool(baseline.get("script_hosts", False)) != args.script_hosts:
            parser.error("baseline and current survey must use the same --script-hosts setting")
        if bool(baseline.get("experimental", False)) != args.experimental:
            parser.error("baseline and current survey must use the same --experimental setting")
        previous = baseline["results"]

    def check(path):
        return measure(binary, helpers, path, files[path], previous, fixtures,
                       large=args.large, script_hosts=args.script_hosts, experimental=args.experimental)

    results = {}
    paths = sorted(files)
    with ThreadPoolExecutor(args.jobs) as pool:
        for start in range(0, len(paths), 256):
            for rows in pool.map(check, paths[start:start + 256]):
                results.update(rows)
    if not results or digest(binary) != binary_hash:
        raise ValueError("Empty result or binary changed during survey")
    if previous is not None and previous.keys() != results.keys():
        raise ValueError("Test262 variant IDs differ")
    counts = Counter(row["status"] for row in results.values())
    verification = Counter(row["verification"] for row in results.values() if "verification" in row)
    lost = [key for key, row in results.items() if previous is not None
            and previous[key]["status"] == "pass" and row["status"] != "pass"]
    summary = dict(revision=select_cases.REVISION, areas=areas, files=len(paths),
                   binary_sha256=binary_hash, counts=counts, verification=verification, lost_passes=lost,
                   large=args.large, script_hosts=args.script_hosts, experimental=args.experimental)
    if previous is not None:
        summary.update(previous_binary_sha256=baseline["binary_sha256"],
                       previous_large=bool(baseline.get("large", False)),
                       node=run.command(["node", "--version"], check=True).stdout.strip())
    args.report.write_text(json.dumps(dict(**summary, results=results), indent=2) + "\n", encoding="utf8")
    print(json.dumps(summary))
    return int(counts["pass"] != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
