#!/usr/bin/env python3
"""One strict module evaluation per Test262 module, using standalone BloodJS."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

if __package__:
    from . import run
else:
    import run


def dependencies():
    if __package__:
        from . import select_cases, survey
    else:
        import select_cases
        import survey
    return select_cases, survey


def unpack(archive, root, areas):
    import yaml
    select_cases, survey = dependencies()
    if survey.digest(archive) != select_cases.DIGEST:
        raise ValueError("Unexpected Test262 archive SHA-256")
    prefix = "test262-" + select_cases.REVISION + "/"
    roots = tuple("test/" + area + "/" for area in areas)
    helpers, cases = {}, {}
    with tarfile.open(archive) as tar:
        for entry in tar:
            if not entry.isfile() or not entry.name.startswith(prefix):
                continue
            path = entry.name[len(prefix):]
            if path.startswith("harness/") and path.endswith(".js"):
                helpers[path[len("harness/"):]] = tar.extractfile(entry).read().decode()
                continue
            if not path.startswith("test/"):
                continue
            if any(part in ("", ".", "..") for part in path.split("/")):
                raise ValueError("Invalid archive path")
            # Dependencies may be outside the selected area or non-JS assets.
            data = tar.extractfile(entry).read()
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(data)
            if not path.startswith(roots) or not path.endswith(".js") or path.endswith("_FIXTURE.js"):
                continue
            block = re.search(rb"/\*---(.*?)---\*/", data, re.S)
            if not block:
                raise ValueError(f"{path}: missing Test262 metadata")
            if b"module" not in block[1]:
                continue
            meta = yaml.load(block[1], Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
            if "module" in meta.get("flags", []):
                cases[path] = meta
    if not cases:
        raise ValueError("Empty module selection")
    return helpers, cases


# The upstream completion handler owns the success/failure convention. Count
# actual calls as well, so arbitrary console output or print() cannot pass.
HOST = """
function print(value) { console.log(value); }
"""
ASYNC = """
var __test262Completion = "missing $DONE";
(function (done) {
    var calls = 0;
    var active = false;
    var printed = 0;
    print = function (value) {
        if (!active || calls > 1) return;
        ++printed;
        __test262Completion = calls === 1 && printed === 1 &&
            value === "Test262:AsyncTestComplete" ? "complete" : "failed $DONE: " + value;
    };
    $DONE = function (error) {
        ++calls;
        __test262Completion = calls > 1 ? "multiple $DONE" : "failed $DONE";
        active = true;
        try { done(error); } finally { active = false; }
    };
})($DONE);
"""


def classify(proc, mode, negative):
    if proc.returncode not in (0, 1) or proc.stderr:
        return dict(status="error", reason=proc.stderr.strip() or f"exit {proc.returncode}")
    try:
        result = json.loads(proc.stdout)
        phase, ok = result["phase"], result["ok"]
        kind, reason = result["exception"], result["reason"]
        if ok is not (proc.returncode == 0) or not all(isinstance(s, str) for s in (phase, kind, reason)):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return dict(status="error", reason="invalid module response")
    row = dict(phase=phase, exception=kind, status="fail")
    if ok:
        if negative:
            row["reason"] = "missing " + negative["type"]
        elif phase == "runtime" and mode in ("async", "run") and not kind:
            row["status"] = "pass"
        else:
            row.update(status="error", reason="unexpected completion")
    elif kind and negative and (phase, kind) == (negative["phase"], negative["type"]):
        row["status"] = "pass"
    else:
        row["reason"] = reason or "unclassified rejection"
        if phase == "harness" or (not kind and phase in ("parse", "resolution")):
            row["status"] = "unsupported"
    return row


def measure(binary, root, helpers, path, meta, *, experimental=False):
    flags = set(meta["flags"])
    negative = meta.get("negative")
    phase = negative["phase"] if negative else "runtime"
    if phase not in ("parse", "resolution", "runtime"):
        return dict(status="unsupported", reason="phase " + phase)
    if flags - {"module", "async", "generated", "onlyStrict", "raw"}:
        return dict(status="unsupported", reason="flags " + repr(sorted(flags)))
    mode = phase if phase != "runtime" else "async" if "async" in flags else "run"
    with tempfile.TemporaryDirectory() as tmp:
        setup = Path(tmp) / "setup.js"
        if mode in ("run", "async"):
            names = [] if "raw" in flags else ["sta.js", "assert.js"]
            if mode == "async" and "doneprintHandle.js" not in meta.get("includes", []):
                names.append("doneprintHandle.js")
            names.extend(meta.get("includes", []))
            try:
                source = "\n".join(helpers[name] for name in names)
            except KeyError as exc:
                return dict(status="unsupported", reason=f"missing include {exc}")
            setup.write_text(HOST + source + ("\n" + ASYNC if mode == "async" else ""), encoding="utf8")
        try:
            args = [binary, "--experimental"] if experimental else [binary]
            proc = run.command([*args, "--test262-module", mode, root / path, setup], cwd=root)
            row = classify(proc, mode, negative)
            if "reason" in row:
                row["reason"] = row["reason"].replace(str(root) + "/", "").replace(tmp, "<tmp>")
            return row
        except subprocess.TimeoutExpired:
            return dict(status="error", reason="timeout")
        except UnicodeError:
            return dict(status="error", reason="invalid UTF-8 output")


def main():
    select_cases, survey = dependencies()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--bloodjs", type=Path, default=run.ROOT.parents[1] / "bloodjs")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--area", choices=survey.AREAS, action="append")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--experimental", action="store_true", help="use bloodjs --experimental throughout")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    binary = args.bloodjs.resolve(strict=True)
    if args.report.resolve() in [p.resolve() for p in (binary, args.archive, args.compare) if p]:
        parser.error("use a new path for the report")
    areas = sorted(set(args.area or survey.AREAS))
    summary = dict(revision=select_cases.REVISION, archive_sha256=select_cases.DIGEST,
                   areas=areas, engine="bloodjs-module-v1")
    previous = None
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        helpers, cases = unpack(args.archive, root, areas)
        paths = sorted(cases)
        if args.compare:
            baseline = json.loads(args.compare.read_bytes())
            if bool(baseline.get("experimental", False)) != args.experimental:
                parser.error("baseline and current module survey must use the same --experimental setting")
            previous = baseline["results"]
            if any(baseline.get(k) != v for k, v in summary.items()) or previous.keys() != cases.keys():
                parser.error("baseline revision, engine, areas or module IDs differ")
            summary["previous_binary_sha256"] = baseline["binary_sha256"]
        summary.update(files=len(paths), binary_sha256=survey.digest(binary), experimental=args.experimental)

        def check(path):
            meta = cases[path]
            row = measure(binary, root, helpers, path, meta, experimental=args.experimental)
            if meta.get("negative"):
                row["expected"] = meta["negative"]
            if "async" in meta["flags"]:
                row["async"] = True
            return row

        with ThreadPoolExecutor(args.jobs) as pool:
            results = dict(zip(paths, pool.map(check, paths)))
    if survey.digest(binary) != summary["binary_sha256"]:
        raise ValueError("binary changed during survey")
    summary["counts"] = Counter(row["status"] for row in results.values())
    if previous is not None:
        before = {p for p in paths if previous[p]["status"] == "pass"}
        after = {p for p in paths if results[p]["status"] == "pass"}
        summary["previous_counts"] = Counter(row["status"] for row in previous.values())
        summary.update(lost_passes=sorted(before - after), new_passes=sorted(after - before))
    args.report.write_text(json.dumps(dict(**summary, results=results), indent=2) + "\n", encoding="utf8")
    print(json.dumps(summary))
    return int(summary["counts"]["pass"] != len(paths))


if __name__ == "__main__":
    raise SystemExit(main())
