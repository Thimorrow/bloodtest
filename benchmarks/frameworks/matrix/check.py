"""Run individual behavioral contracts on original runners and both native paths."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import re
import subprocess as sp
import argparse
from sources import BASE, ROOT, RUNNERS, sha
from probes import render, register, batches
from compare import reference, original

PHASES = ["good", "bad", "repaired"]
ENGINES = ["reference", "bloodtest", "bloodjs"]
DIAGNOSTIC = re.compile(
    r"unsupported|not supported|unimplemented|not implemented|unavailable|missing export|unknown (?:matcher|builtin|function|global)|not callable|is not a function|not defined|cannot resolve|no such export|is undefined|unknown import|cannot load|no tests registered|no runnable tests|exceeded .*limit|unsupported syntax",
    re.I,
)


def node_rows(rows, text):
    # TAP emits a row after the children of each suite. Node's own case totals
    # exclude these rows. Awaited t.test children and their parents both count.
    kinds = re.findall(r"^ +type: '(test|suite)'$", text, re.M)
    if len(kinds) != len(rows):
        if not rows:
            return rows
        raise ValueError(f"TAP metadata mismatch ({len(kinds)} types, {len(rows)} rows)")
    result = []
    for (titles, status), kind in zip(rows, kinds, strict=True):
        if kind == "suite":
            continue
        titles = [re.sub(" # EXPECTED FAILURE.*$", "", part) for part in titles]
        result.append((titles, status))
    return result


def normalized(rows):
    return [
        [titles, "skipped" if status in ("pending", "skip", "todo") else status] for titles, status in rows
    ]


def native_report(fw, data):
    """The part of a native JSON report that a stored record repeats."""
    summary = data.get("summary", data)
    if summary.get("engine") != "bloodjs":
        raise ValueError("engine mismatch")
    tests = [t for group in data["reports"] for t in group["tests"]] if "summary" in data else data["tests"]
    rows = [([" ".join(t["titles"])] if fw == "mocha" else t["titles"], t["status"]) for t in tests]
    return dict(
        errors=summary["errors"],
        counts=[summary[k] for k in ("passed", "failed", "skipped")],
        files=summary["files"],
        rows=normalized(rows),
    )


def invoke(fw, entry, key, phase, dir_, log, extra=None, runners=RUNNERS):
    if key == "reference":
        (dir_ / "node_modules").symlink_to(runners)
        cmd = reference(fw, entry, BASE / "tools")
        if fw == "vitest" and entry.endswith(".bench.mjs"):
            cmd[2:3] = ["bench", "--run"]
    else:
        preset = ["--framework", fw] if fw in ("jest", "bun", "mocha") else []
        cmd = (
            (
                [ROOT / "bloodtest", "--blood", "--json", "--test-ids"]
                if key == "bloodtest"
                else [ROOT / "bloodjs", "--test", "--vitest-cases"]
            )
            + preset
            + [entry]
        )
    if extra:
        cmd = extra(fw, key, cmd, dir_, phase)
    env = {"HOME": str(dir_), "PATH": "", "BLOODTEST_NO_CACHE": "1"}
    if key == "reference":
        env.update(PATH=os.environ["PATH"], NODE_ENV="test", NO_COLOR="1", DENO_NO_UPDATE_CHECK="1")
    try:
        proc = sp.run(cmd, cwd=dir_, env=env, timeout=40, capture_output=True, text=True, errors="replace")
    except sp.TimeoutExpired:
        return dict(error="Process timeout", exit=None, rows=[], errors=[])
    payload = {"command": list(map(str, cmd)), "exit": proc.returncode, "rows": [], "errors": []}
    output = proc.stdout + "\n" + proc.stderr
    (log / (key + ".txt")).write_text(output)
    try:
        if key == "reference":
            rows = original(fw, proc, dir_)
            if fw == "node":
                rows = node_rows(rows, proc.stdout)
            for name in ["report.xml", "vitest.json"]:
                if (dir_ / name).is_file():
                    (log / name).write_bytes((dir_ / name).read_bytes())
            payload["rows"] = normalized(rows)
        else:
            payload.update(native_report(fw, json.loads(proc.stdout)))
    except Exception as exc:
        payload["error"] = (proc.stderr.strip() or str(exc))[:280]
    if key == "reference":
        all_text = output
        for rp in ("vitest.json", "report.xml"):
            if (log / rp).exists():
                all_text += "\n" + (log / rp).read_text()
        payload["sentinel"] = "BT_CONTRACT" in all_text
        payload["timeout"] = bool(re.search("timed? ?out|timeout|deadline", all_text, re.I))
    return payload


def run_batch(batch, out):
    fw = batch[0].fw
    data = render(batch)
    key = sha(data)[:15]
    loc = out / fw / key
    loc.mkdir(exist_ok=True, parents=True)
    file = "surface.bench.mjs" if batch[0].group == "bench" else "surface.test.mjs"
    (loc / file).write_bytes(data)
    tests = [p.uid for p in batch]
    res = {"fw": fw, "path": str(loc.relative_to(out)), "hash": sha(data), "members": tests, "runs": {}}
    for phase in PHASES:
        segment = loc / phase
        segment.mkdir(exist_ok=True)
        dependency = ("export const defect = " + ("true" if phase == "bad" else "false") + ";\n").encode()
        (segment / "data.mjs").write_bytes(dependency)
        res["runs"][phase] = r = {}
        for engine in ENGINES:
            with TemporaryDirectory() as work:
                tmp = Path(work)
                (tmp / "package.json").write_text('{"type":"module"}')
                if "thing.mjs" in data.decode():
                    target = "export const n=1,token={}; export function f(){return 1}"
                    (tmp / "thing.mjs").write_text(target)
                    (loc / "thing.mjs").write_text(target)
                (tmp / file).write_bytes(data)
                (tmp / "data.mjs").write_bytes(dependency)
                r[engine] = invoke(fw, file, engine, phase, tmp, segment)
                if (tmp / file).read_bytes() != data or (tmp / "data.mjs").read_bytes() != dependency:
                    raise ValueError("test or dependency mutated: " + key)
                if engine != "reference" and (tmp / "node_modules").exists():
                    raise ValueError("native dependency leak")
    (loc / "summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=2))
    print(
        fw,
        batch[0].group,
        key,
        len(batch),
        " ".join(str([r[k]["exit"] for k in ENGINES]) for r in res["runs"].values()),
        flush=True,
    )
    return res


def summarize(res, p):
    # A row receives credit only when its own outcome, the batch totals and
    # the process status are consistent. A sibling's failure never earns credit.
    out = {
        "api": p.api,
        "fw": p.fw,
        "variant": p.variant,
        "id": p.uid,
        "path": res["path"],
        "sha256": res["hash"],
        "probe": p.code,
        "contract": p.label,
    }
    for k in ENGINES:
        statuses = []
        reasons = []
        passes = []
        exits = []
        details = []
        for phase, expected in zip(PHASES, p.expect, strict=True):
            info = res["runs"][phase][k]
            rows = info["rows"]
            titles = [t for t, s in rows if any(p.uid in x for x in t)]
            states = [s for t, s in rows if any(p.uid in x for x in t)]
            status = states[0] if len(states) == 1 else "missing" if not states else "multiple"
            statuses.append(status)
            exits.append(info["exit"])
            counts = Counter(s for t, s in rows)
            own = [s for s in info["errors"] if p.uid in s]
            # A hook or a late job can fail outside every named test. No probe of the batch passes then.
            stray = [s for s in info["errors"] if not any(uid in s for uid in res["members"])]
            reasons_ = own + stray if rows else info["errors"]
            reason = " | ".join(reasons_)[:300] or info.get("error", "")
            reason = re.sub(r"/tmp/tmp[^/ ]+/", "", reason)
            reasons.append(reason)
            correct_exit = min(counts["failed"], 255) if p.fw == "mocha" else int(counts["failed"] > 0)
            ok = status == expected and info["exit"] == correct_exit and not info.get("error") and not stray
            if (
                k == "reference"
                and phase == "bad"
                and "check(" in p.code
                and p.api not in ("test.fails", "test.failing", "test.expectFailure")
            ):
                ok = ok and info.get("sentinel", False)
            if k != "reference":
                rr = res["runs"][phase]["reference"]["rows"]
                ids = [t for t, s in rr if any(p.uid in x for x in t)]
                ok = (
                    ok
                    and info.get("files") == 1
                    and info.get("counts") == [counts[t] for t in ("passed", "failed", "skipped")]
                    and ids == titles
                )
                if status == "failed":
                    ok = ok and len(own) == 1 and not DIAGNOSTIC.search(reason)
                    if p.api in ("test.fails", "test.failing", "test.expectFailure"):
                        ok = ok and any(
                            part in reason
                            for part in (
                                "Expect test to fail",
                                "Test marked as failing passed",
                                "Failing test passed",
                                "expected to fail",
                            )
                        )
                    elif "check(" in p.code and expected == "failed":
                        ok = ok and "BT_CONTRACT" in reason
                else:
                    ok = ok and not reason
            passes.append(bool(ok))
            details.append(titles)
        out[k] = dict(status=statuses, reasons=reasons, match=passes, exits=exits, titles=details)
    ref = all(out["reference"]["match"])
    flags = [v for k in ENGINES[1:] for v in out[k]["match"]]
    reasons = " | ".join(t for k in ENGINES[1:] for t in out[k]["reasons"] if t)
    if not ref:
        grade = "invalid"
    elif all(flags):
        grade = "verified" if p.control else "single"
    elif any(out[k]["match"][0] or out[k]["match"][2] for k in ENGINES[1:]):
        grade = "partial"
    elif DIAGNOSTIC.search(reasons):
        grade = "unsupported"
    else:
        grade = "different"
    out["grade"] = grade
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--group", nargs="+")
    parser.add_argument("--api", nargs="+")
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--limit", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    probes = register()
    selected = [
        p
        for p in probes.values()
        if (not args.group or p.group in args.group)
        and (not args.api or p.fw in args.api)
        and (not args.only or p.api in args.only or p.uid in args.only)
    ]
    assert selected
    todo = list(batches(selected, args.limit))
    out = BASE / args.name
    out.mkdir(exist_ok=True, parents=True)
    print(len(todo), "batches", len(selected), "contracts", flush=True)

    def runner(batch):
        loc = out / batch[0].fw / sha(render(batch))[:15] / "summary.json"
        if loc.exists() and args.reuse:
            res = json.loads(loc.read_text())
            if res["hash"] != sha(render(batch)):
                raise ValueError("batch mismatch")
        else:
            res = run_batch(batch, out)
        return [summarize(res, p) for p in batch]

    with ThreadPoolExecutor(args.jobs) as pool:
        results = [item for group in pool.map(runner, todo) for item in group]
    print(dict(Counter(row["grade"] for row in results)))
    (out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
