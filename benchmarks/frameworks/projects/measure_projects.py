"""Run the standard command, a diagnostic replay and a separate BloodJS lane."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from workspace import Q, BIN, changes, extract, manifest, read, sandbox, selected, sha, write

STATUSES = ("passed", "failed", "skipped")
OMITTED = {"pending", "skipped", "todo", "disabled", "skip"}
ANSI = re.compile(r"\x1b\[[\d;]*[a-zA-Z]")


def relfile(s):
    if s.startswith("/work/"):
        return s[6:]
    if s.startswith("./"):
        return s[2:]
    return s


def ids(row):
    # File execution order is allowed to vary. Occurrences of duplicate
    # names within a file keep their own identity, even with mixed results.
    indices = Counter()
    recorded = Counter()
    for test in row.get("tests", []):
        key = (test["file"], test.get("project") or "", tuple(test["titles"]))
        indices[key] += 1
        recorded[(*key, indices[key], test["status"])] += 1
    return recorded


def aligned(ref, row):
    # Several Vitest versions leave the project out of their JSON report. Then
    # there is nothing to compare it with, and everything else still counts.
    if any(t.get("project") for t in ref.get("tests", [])):
        return row
    return {**row, "tests": [{**t, "project": ""} for t in row.get("tests", [])]}


def entry(file, project, titles, status):
    if not file or not titles or not all(isinstance(s, str) for s in titles):
        raise ValueError("incomplete identity")
    if status in OMITTED:
        status = "skipped"
    if status not in STATUSES:
        raise ValueError("unexpected status " + status)
    return dict(file=relfile(file), project=project or "", titles=titles, status=status)


def validate_report(doc):
    tests = doc["tests"]
    totals = Counter(t["status"] for t in tests)
    expected = [totals[k] for k in STATUSES]
    doc["namedCounts"] = expected
    doc["consistent"] = len(tests) > 0 and expected == doc["counts"]
    return doc


def read_ref(path, fw):
    tests = []
    errors = []
    if fw == "bun":
        root = ElementTree.parse(path).getroot()

        def visit(suite, file, parents):
            for case in suite:
                if case.tag == "testsuite":
                    visit(case, file, [*parents, case.attrib["name"]])
                if case.tag != "testcase":
                    continue
                failure = case.find("failure")
                if failure is None:
                    failure = case.find("error")
                state = "passed"
                if failure is not None:
                    state = "failed"
                    errors.append((failure.get("message", "") + " " + (failure.text or "")).strip()[:380])
                elif case.find("skipped") is not None:
                    state = "skipped"
                tests.append(entry(case.get("file") or file, "", [*parents, case.attrib["name"]], state))

        for suite in root.findall("testsuite"):
            visit(suite, suite.get("file") or suite.get("name"), [])
        total = int(root.attrib["tests"])
        failed = int(root.get("failures", "0")) + int(root.get("errors", "0"))
        skips = int(root.get("skipped", "0"))
        counts = [total - failed - skips, failed, skips]
        suites = len(root.findall("testsuite"))
    else:
        data = read(path)
        suites = len(data["testResults"])
        counts = [
            data["numPassedTests"],
            data["numFailedTests"],
            data["numPendingTests"] + data.get("numTodoTests", 0),
        ]
        for suite in data["testResults"]:
            if suite.get("message"):
                errors.append(suite["message"][:400])
            for t in suite["assertionResults"]:
                tests.append(
                    entry(
                        suite["name"],
                        suite.get("projectName"),
                        [*t.get("ancestorTitles", []), t["title"]],
                        t["status"],
                    )
                )
                errors.extend(str(x)[:360] for x in t.get("failureMessages", []))
        if (
            not data.get("success")
            or data.get("numFailedTestSuites")
            or data.get("numRuntimeErrorTestSuites")
        ):
            counts[1] = max(1, counts[1])
    return validate_report(dict(tests=tests, engine=fw, counts=counts, files=suites, errors=errors[:12]))


def native_route(engine, blood, core, files):
    if engine not in ("blood", "hybrid") or not (blood or core):
        return engine
    if len(blood) + len(core) != files or set(blood) & set(core):
        return "ambiguous"
    if core and blood:
        return "hybrid"
    return "bloodjs" if blood else "blood"


def read_detail(text):
    # Some tools write progress to stderr alongside the final JSON line.
    for ln in reversed(text.splitlines()):
        if not ln.startswith("{"):
            continue
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(d, dict) or "engine" not in d or "passed" not in d:
            continue
        tests = [entry(t["file"], t.get("project", ""), t["titles"], t["status"]) for t in d.get("tests", [])]
        blood, core = d.get("bloodjs_files", []), d.get("jsc_files", [])
        return validate_report(
            dict(
                tests=tests,
                engine=native_route(d["engine"], blood, core, d["files"]),
                bloodjsFiles=blood,
                jscFiles=core,
                omitted=d.get("omitted_package_steps", []),
                counts=[d[k] for k in STATUSES],
                files=d["files"],
                errors=d["errors"][:12],
            )
        )
    raise ValueError("missing Bloodtest JSON report")


def normal(text, runner=None):
    text = ANSI.sub("", text)
    native = re.search(
        r"^(blood|bloodjs|hybrid) · (\d+) passed, (\d+) failed, (\d+) skipped \| (\d+) files", text, re.M
    )
    if native:
        # BloodJS-first auto mode prints the generic "blood" total and
        # records the actual engine separately for each file.
        blood = re.findall(r"^BloodJS  (.+)$", text, re.M)
        core = re.findall(r"^JavaScriptCore  (.+)$", text, re.M)
        return dict(
            engine=native_route(native[1], blood, core, int(native[5])),
            counts=list(map(int, native.groups()[1:4])),
            files=int(native[5]),
            bloodjsFiles=blood,
            jscFiles=core,
        )
    project = re.search(r"^bloodtest · (\w+) \(project\)", text, re.M)
    if not project and not runner:
        return dict(engine="unresolved", counts=None)
    fw = runner or project[1]
    totals = None
    if fw == "bun":
        passed = re.findall(r"^\s*(\d+) pass\b", text, re.M)
        failed = re.findall(r"^\s*(\d+) fail\b", text, re.M)
        skipped = re.findall(r"^\s*(\d+) (?:skip|todo)\b", text, re.M)
        if passed and failed:
            totals = [int(passed[-1]), int(failed[-1]), sum(map(int, skipped))]
    elif fw in ("vitest", "jest"):
        row = re.findall(r"^ *(?:Tests|Tests:)\s+([^\n]+)", text, re.M)
        if row:
            # Vitest's JSON reporter counts a successful test.fails contract
            # as passed. Its terminal reporter labels these separately.
            pairs = re.findall(
                r"(\d+) (passed|failed|skipped|todo|pending|disabled|expected fail)\b", row[-1]
            )
            if fw == "vitest":
                pairs = [(n, "passed" if name == "expected fail" else name) for n, name in pairs]
            totals = (
                [
                    sum(int(n) for n, label in pairs if (label == v or v == "skipped" and label in OMITTED))
                    for v in STATUSES
                ]
                if pairs
                else None
            )
    expressions = {
        "jest": r"^ *Test Suites:.*?([0-9]+) total\b",
        "vitest": r"^ *Test Files +.*?\((\d+)\)",
        "bun": r"^Ran \d+ tests? (?:across|in) (\d+) files?\b",
    }
    sizes = re.findall(expressions[fw], text, re.M) if fw in expressions else []
    steps = re.findall(
        r"^bloodtest · unit tests only\. Omitted package steps: (.+)\. Use --project", text, re.M
    )
    return dict(
        engine=fw,
        counts=totals,
        files=int(sizes[-1]) if sizes else None,
        omitted=steps[0].split(", ") if steps else [],
    )


def reference_command(e, folder, report=True):
    # The release sample's unit-test stage, never arbitrary shell execution.
    fw = e["fw"]
    w = "bun test" if fw == "bun" else fw
    script = e["script"]
    stages = script.split("&&") + e["unit"].split("&&")
    stage = next((x for x in stages if re.search(r"(?:^|\s)" + re.escape(w) + r"(?:\s|$)", x)), None)
    if stage is None and not script and fw == "vitest":
        stage = "vitest run"
    if stage is None:
        raise ValueError("No ordinary unit-test stage")
    extra = []
    env = {}
    if "$(" in stage:
        # Expand the exact file expression present in the release script
        # without evaluating code from package.json.
        expr = "$(find ./src -path '*/__tests__/*.js' -type f)"
        if not stage.endswith(expr):
            raise ValueError("Unsupported shell expansion")
        stage = stage[: -len(expr)]
        extra = [
            "./" + str(x.relative_to(folder))
            for x in sorted((folder / "src").rglob("*.js"))
            if "__tests__" in x.parts
        ]
        if not extra:
            raise ValueError("empty test-file expression")
    argv = shlex.split(stage)
    i = argv.index(fw)
    for word in argv[:i]:
        if word in ("npx", "yarn", "pnpm", "npm", "run", "cross-env"):
            continue
        if word not in ("NODE_ENV=test", "NODE_OPTIONS=--unhandled-rejections=strict", "STRICT_MODE=1"):
            raise ValueError("unexpected test prefix " + word)
        name, value = word.split("=", 1)
        env[name] = value
    args = argv[i + 1 :] + extra
    if fw == "bun":
        flags = ["--reporter=junit", "--reporter-outfile=/out/results"] if report else []
        return ["bun", *args, *flags], env
    if fw == "vitest":
        if "run" not in args and "--run" not in args:
            args.insert(0, "run")
        flags = ["--reporter=json", "--outputFile=/out/results"]
    else:
        flags = ["--json", "--outputFile=/out/results"]
        if os.getenv("PROFILE") == "release":
            flags.append("--useStderr=false")
    if not report:
        flags = []
    return ["./node_modules/.bin/" + fw, *args, *flags], env


def deps(root):
    for base, directories, _ in os.walk(root):
        if "node_modules" in directories:
            directories.remove("node_modules")
            target = Path(base) / "node_modules"
            yield target, target.relative_to(root)


@contextmanager
def fresh(e):
    key = e["id"]
    root = Q / "projects" / key
    with TemporaryDirectory(dir=Q / "staging") as work:
        folder = Path(work) / key
        source = extract(e, folder)
        if source != read(Q / "sources" / (key + ".json")):
            raise ValueError("different source tree")
        if os.environ.get("PREPARED") == "1":
            # Include only untracked build artifacts. Preserve every source and test byte.
            stage = "rust" if key == "J08" else "build"
            state = Q / "prepare" / key / stage / "state.json"
            if state.exists() and read(state)["ok"]:
                for name, digest in read(state)["generated"].items():
                    f = Q / "generated" / key / stage / name
                    dst = folder / name
                    if dst.exists() or dst.is_symlink() or name in source or sha(f.read_bytes()) != digest:
                        raise ValueError("conflicting build artifact " + name)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(f, dst)
                    dst.chmod(f.stat().st_mode & 0o777)
                    source[name] = digest
            if key == "V16" and (Q / "staging-retry/V16/node_modules").is_dir():
                root = Q / "staging-retry/V16"
        if os.getenv("PROFILE") == "release":
            if key == "V16" and (Q / "staging-retry/release/V16/node_modules").is_dir():
                root = Q / "staging-retry/release/V16"
            if key == "V14":
                # Git tests need the real HEAD, index, and checkout directory
                # name. The pinned public commit supplies metadata only.
                origin = Q / "sources/v14-metadata/.git"
                if (origin / "HEAD").read_text().strip() != e["sha"]:
                    raise ValueError("Different Git metadata")
                shutil.copytree(origin, folder / ".git", symlinks=True)
        yield folder, source, list(deps(root))


def lane(e, which, out, bins, engine=None, timeout=85):
    stage = out / which
    stage.mkdir(exist_ok=True, parents=True)
    file = stage / "result.json"
    if file.exists():
        return read(file)
    flag = stage / "started"
    if flag.exists():
        raise ValueError("Incomplete stage, check process before retry: " + str(stage))
    flag.touch(exist_ok=False)
    r = {"lane": which}
    try:
        with fresh(e) as (folder, source, dependencies):
            env = {}
            if which in ("upstream", "reference"):
                cmd, env = reference_command(e, folder, report=which == "reference")
            elif which == "plain":
                cmd = ["bloodtest"]
            elif which == "native":
                cmd = ["/opt/bin/bloodtest", "--blood", "--json", "--test-ids"]
                env = {"BLOODTEST_NO_CACHE": "1"}
            elif which == "diagnostic":
                if engine in ("blood", "bloodjs", "hybrid"):
                    target = "--hybrid"
                elif engine in ("jest", "bun", "vitest"):
                    target = "--project"
                else:
                    raise ValueError("no eligible default engine")
                cmd = ["bloodtest", target, "--json", "--test-ids"]
            else:
                raise ValueError("unknown lane")
            result = sandbox(
                folder,
                stage,
                cmd,
                env=env,
                dependencies=dependencies,
                bins=bins,
                timeout=timeout,
            )
            r.update(result)
            r["inputDigest"] = sha(json.dumps(source, sort_keys=True).encode())
            r["testFilesChecked"] = sum(
                bool(re.search(r"(?:\.|[\/_])(?:test|spec)\.[cm]?[jt]sx?$", n)) for n in source
            )
            r["consoleDigest"] = sha((stage / "console.log").read_bytes())
            r["changed"] = changes(folder, source)
            r["createdSnapshots"] = [
                f
                for f in manifest(folder).keys() - source.keys()
                if f.endswith((".snap", ".snapshot")) or "__snapshots__/" in f
            ]
            r["clean"] = not r["changed"] and not r["createdSnapshots"]
            text = (stage / "console.log").read_text(errors="replace")
            if which == "plain":
                r.update(normal(text))
            elif which == "upstream":
                r.update(normal(text, e["fw"]))
            elif which == "reference":
                r.update(read_ref(stage / "results", e["fw"]))
            else:
                r.update(read_detail(text))
    except (ValueError, KeyError, IndexError, TypeError, OSError, ElementTree.ParseError) as err:
        r["blocked"] = str(err)[:320]
    write(file, r)
    return r


def eligible_reference(ref):
    return bool(
        ref.get("clean")
        and ref.get("consistent")
        and not ref.get("errors")
        and ref.get("exit") == 0
        and ref["counts"][0] > 0
        and ref["counts"][1] == 0
        and ref.get("files", 0) > 0
    )


def verdict(ref, plain, detail, native, upstream=None):
    ok = eligible_reference(ref)
    if upstream is not None:
        # A blocked lane may have no digest. The others must still agree.
        signatures = {r.get("inputDigest") for r in (ref, plain, detail, native, upstream)} - {None}
        if len(signatures) > 1:
            raise ValueError("Different starting source trees")
    detail, native = aligned(ref, detail), aligned(ref, native)

    def same(other):
        return bool(
            ref.get("consistent")
            and other.get("consistent")
            and other.get("exit") == ref["exit"]
            and other["counts"] == ref["counts"]
            and ids(other) == ids(ref)
            and other.get("files") == ref["files"]
        )

    matching = same(detail)
    automatic = bool(
        matching
        and plain.get("engine") == detail.get("engine")
        and plain.get("omitted", []) == detail.get("omitted", [])
        and plain.get("counts") == ref["counts"]
        and plain.get("files") == ref["files"]
        and plain.get("exit") == ref["exit"]
    )
    upstream_match = bool(
        upstream is not None
        and ref.get("consistent")
        and upstream.get("exit") == ref["exit"]
        and upstream.get("counts") == ref["counts"]
        and upstream.get("files") == ref.get("files")
        and upstream.get("engine") == ref["engine"]
    )
    if upstream is not None:
        automatic = bool(automatic and upstream_match)
        ok = bool(ok and upstream_match and upstream.get("clean"))
    good = bool(automatic and ok and plain.get("clean") and detail.get("clean") and not detail.get("errors"))
    failed = bool(
        automatic
        and (upstream is None or upstream.get("clean"))
        and ref.get("clean")
        and plain.get("clean")
        and detail.get("clean")
        and ref["exit"] == 1
        and ref["counts"][1] > 0
        and ref["errors"]
        and detail["errors"]
    )
    return dict(
        referenceOK=ok,
        normal=good,
        native=bool(
            ok
            and same(native)
            and native.get("clean")
            and native.get("engine") == "bloodjs"
            and not native.get("errors")
        ),
        engine=plain.get("engine", "unresolved"),
        detailMatch=matching,
        failureMatch=failed,
        upstreamMatch=upstream_match,
        resultsMatch=automatic,
        omitted=plain.get("omitted", []),
        missing=sum((ids(ref) - ids(detail)).values()),
        extra=sum((ids(detail) - ids(ref)).values()),
    )


def evaluate(e, folder, bins, replay, timeout):
    out = folder / e["id"]
    out.mkdir(exist_ok=True, parents=True)
    setup = read(Q / "setup" / e["id"] / "state.json")
    if not setup["ok"]:
        # No lane ran. The report keeps the project in the denominator.
        result = {"id": e["id"], "blocked": "setup", **verdict({}, {}, {}, {}, {})}
        write(out / "verdict.json", result)
        print(e["id"], e["fw"], "blocked by setup", flush=True)
        return result
    upstream = lane(e, "upstream", out, bins, timeout=timeout)
    ref = lane(e, "reference", out, bins, timeout=timeout)
    plain = lane(e, "plain", out, bins, timeout=timeout)
    detail = lane(e, "diagnostic", out, replay, engine=plain.get("engine"), timeout=timeout)
    native = lane(e, "native", out, bins, timeout=timeout)
    result = {"id": e["id"], **verdict(ref, plain, detail, native, upstream)}
    write(out / "verdict.json", result)
    print(
        e["id"],
        e["fw"],
        "orig",
        ref.get("exit"),
        ref.get("counts"),
        "normal",
        plain.get("exit"),
        plain.get("counts"),
        result["engine"],
        result["normal"],
        "bloodjs",
        native.get("exit"),
        native.get("counts"),
        result["native"],
        flush=True,
    )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage")
    parser.add_argument("--bin", type=Path, default=BIN)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=85)
    parser.add_argument("--only", nargs="+")
    opts = parser.parse_args()
    rows = selected(opts.only)
    folder = Q / "measure" / opts.stage
    folder.mkdir(exist_ok=True, parents=True)
    replay = opts.replay or opts.bin
    digests = {
        k: sha((p / "bloodtest").read_bytes()) for k, p in [("plain", opts.bin), ("diagnostic", replay)]
    }
    digests.update(
        profile=os.getenv("PROFILE", "setup"), prepared=os.getenv("PREPARED") == "1", timeout=opts.timeout
    )
    if (folder / "binaries.json").exists() and read(folder / "binaries.json") != digests:
        raise ValueError("binary changed")
    write(folder / "binaries.json", digests)
    with ThreadPoolExecutor(opts.jobs) as pool:
        results = list(pool.map(lambda e: evaluate(e, folder, opts.bin, replay, opts.timeout), rows))
    print(
        len(results),
        "projects, complete references",
        sum(r.get("referenceOK", False) for r in results),
        "plain",
        sum(r["normal"] for r in results),
        "bloodjs",
        sum(r["native"] for r in results),
    )
    if not opts.only:
        write(folder / "results.json", results)


if __name__ == "__main__":
    main()
