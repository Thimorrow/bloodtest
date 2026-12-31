"""Compare unchanged, digest-pinned upstream files in separate processes."""

import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from xml.etree import ElementTree
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PINS = json.loads((HERE / "upstream.json").read_text())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reference(api, file, tools):
    binary = "node_modules/.bin/"
    if api == "vitest":
        return ["node", "node_modules/vitest/vitest.mjs", "run", "--no-cache",
                "--reporter=json", "--outputFile=vitest.json", file]
    if api == "jest":
        return ["node", "--experimental-vm-modules", "node_modules/jest/bin/jest.js",
                "--runInBand", "--no-cache", "--config", '{"transform":{},"testRegex":".*"}',
                "--json", "--runTestsByPath", file]
    if api == "rstest":
        return [binary + "rstest", "run", "--reporter=json", file]
    if api == "mocha":
        return [binary + "mocha", "--reporter=json", "--ui", "tdd" if file.startswith("tdd.") else "bdd", file]
    if api == "node":
        return ["node", "--test", "--test-reporter=tap", file]
    if api == "ava":
        return [binary + "ava", "--tap", file]
    if api == "bun":
        return [str(tools / "node_modules/@oven/bun-linux-x64/bin/bun"), "test", "--reporter=junit",
                "--reporter-outfile=report.xml", "./" + file]
    if api == "deno":
        return [str(tools / "node_modules/@deno/linux-x64-glibc/deno"), "test", "--reporter=tap", file]
    raise ValueError(api)


def tap(text):
    rows = []
    stack = []
    for line in text.splitlines():
        child = re.fullmatch(r"( *)# Subtest: (.*)", line)
        if child:
            stack = stack[:len(child[1]) // 4] + [child[2]]
        result = re.fullmatch(r"( *)(not )?ok \d+ - (.+?)(?: # (SKIP|TODO).*)?", line)
        if result:
            titles = stack[:len(result[1]) // 4] + [result[3]]
            status = "skipped" if result[4] else "failed" if result[2] else "passed"
            rows.append((titles, status))
    return rows


def original(api, proc, folder):
    text = proc.stdout
    if api in ("jest", "vitest"):
        result = json.loads((folder / "vitest.json").read_text() if api == "vitest" else text)
        return [(t["ancestorTitles"] + [t["title"]], t["status"])
                for f in result["testResults"] for t in f["assertionResults"]]
    if api == "rstest":
        result = json.loads(text[text.index("{"):])
        return [(t.get("parentNames", []) + [t["name"]], t["status"]) for t in result["tests"]]
    if api == "mocha":
        result = json.loads(text[text.index('{\n  "stats"'):])
        return [([t["fullTitle"]], status) for key, status in (
            ("passes", "passed"), ("failures", "failed"), ("pending", "skipped")
        ) for t in result[key]]
    if api == "bun":
        # The console appends "(attempt N)" to titles. JUnit preserves
        # the registered names separately from the retry history.
        rows = []

        def walk(suite, titles):
            for node in suite:
                if node.tag == "testsuite":
                    walk(node, titles + [node.attrib["name"]])
                if node.tag == "testcase":
                    status = "passed"
                    if node.find("failure") is not None or node.find("error") is not None:
                        status = "failed"
                    elif node.find("skipped") is not None:
                        status = "skipped"
                    rows.append((titles + [node.attrib["name"]], status))

        for suite in ElementTree.parse(folder / "report.xml").getroot().findall("testsuite"):
            walk(suite, [])
        return rows
    return tap(text)


def failure_reasons(api, text, rows):
    """Return one required native diagnostic per failed reference case.

    Match concrete assertions, operands or error text. Refuse an unfamiliar
    failure instead of counting two unsupported runs with exit 1 as a match.
    """
    failed = [titles for titles, status in rows if status == "failed"]
    if not failed:
        return []
    if api == "node":
        reasons = []
        for block in re.split(r"^ *not ok \d+ - ", text, flags=re.M)[1:]:
            error = re.search(r"^ +error: '(plan [^']+)'", block, re.M)
            if error:
                reasons.append(error[1])
            elif ("code: 'ERR_ASSERTION'" in block and "expected: true" in block
                  and "actual: false" in block and "operator: '=='" in block):
                reasons.append("AssertionError: node.assert.ok failed: false, true")
    elif api == "jest":
        reasons = []
        for suite in json.loads(text)["testResults"]:
            for test in suite["assertionResults"]:
                if test["status"] != "failed":
                    continue
                message = test["failureMessages"][0]
                pair = re.search(r"Expected: (.+)\nReceived: (.+)", message)
                missing = re.search(r"Missing [0-9]+ arguments?", message)
                if missing and "Not enough arguments supplied for given headings" in message:
                    reasons.append("Not enough arguments supplied for given headings: " + missing[0])
                elif "Hooks cannot be defined inside tests" in message:
                    reasons.append('Hooks cannot be defined inside tests. Hook of type "beforeEach"')
                elif "Test functions cannot both take a 'done' callback" in message:
                    reasons.append("Test functions cannot both take a 'done' callback and return something")
                elif "Expected done to be called once" in message:
                    reasons.append("Expected done to be called once, but it was called multiple times.")
                elif pair and "toBe(expected)" in message:
                    reasons.append(f"expected {pair[2].strip(chr(34))} toBe {pair[1].strip(chr(34))}")
    elif api == "bun":
        reasons = ["Test marked as failing passed"] * text.count("marked as failing but it passed")
    elif api == "mocha":
        data = json.loads(text[text.index('{\n  "stats"'):])
        reasons = []
        for test in data["failures"]:
            error = test["err"]
            if (error.get("code") == "ERR_ASSERTION" and error.get("actual") == "false"
                    and error.get("expected") == "true" and error.get("operator") == "=="):
                reasons.append("AssertionError: node.assert.ok failed: false, true")
            elif error["message"] == "`this.skip` forbidden":
                reasons.append(error["message"])
            else:
                reasons.append("Error: " + error["message"])
    elif api == "deno":
        reasons = [json.loads(line)["message"].splitlines()[0] for line in text.splitlines()
                   if line.strip().startswith('{"message":')]
    elif api == "rstest":
        reasons = []
        for test in json.loads(text[text.index("{"):])["tests"]:
            if test["status"] == "failed":
                error = test["errors"][-1]
                message = error["message"].replace(" to be less than ", " toBeLessThan ")
                reasons.append("Error: " + message if error["name"] == "Error" else message)
    elif api == "ava":
        reasons = []
        for block in re.split(r"^not ok \d+ - ", text, flags=re.M)[1:]:
            assertion = re.search(r"assertion: (t\.\w+\(\))", block)
            if not assertion:
                continue
            if "exception that is not an error" in block:
                detail = "promise rejected with " if "promise rejected with" in block else ""
                reasons.append(assertion[1] + ": " + detail + "exception that is not an error")
            elif "Function did not throw" in block:
                reasons.append(assertion[1] + ": Function did not throw")
            elif "Test failed via" in block:
                reasons.append(assertion[1] + ": Test failed via")
    else:
        reasons = []
    if len(reasons) != len(failed):
        raise ValueError(f"{api} reference has an unclassified failure")
    return list(zip(failed, reasons))


def same_errors(api, required, errors):
    unmatched = list(errors)
    for titles, reason in required:
        title = " > ".join(titles)
        for i, error in enumerate(unmatched):
            if api == "mocha":
                error = error.replace(" > ", " ")
            labels = [title + ":"]
            if api == "jest":
                labels += [title + " (beforeEach):", title + " (afterEach):"]
                if len(titles) > 1:
                    labels.append(" > ".join(titles[:-1] + ["beforeAll"]) + ":")
            if any(label in error and reason in error.split(label, 1)[1] for label in labels):
                unmatched.pop(i)
                break
        else:
            return False
    return not unmatched


def run(command, folder, log, native):
    env = {"HOME": str(folder), "PATH": "", "BLOODTEST_NO_CACHE": "1"} if native else {
        "HOME": str(folder), "PATH": os.environ["PATH"], "NO_COLOR": "1",
        "DENO_NO_UPDATE_CHECK": "1", "NODE_ENV": "test",
    }
    proc = subprocess.run(command, cwd=folder, env=env, text=True, capture_output=True, timeout=45)
    log.write_text(proc.stdout + "\n" + proc.stderr)
    return proc


def measure(api, file, expected_hash, options, log):
    data = (options.sources / api / file).read_bytes()
    if digest(data) != expected_hash:
        raise ValueError(f"{api}/{file} changed")
    return compare(api, file, data, options, log)


def compare(api, file, data, options, log, price=None):
    name = Path(file).name
    flags = ["--framework", api] if api in ("mocha", "jest", "bun") else []
    result = {"api": api, "file": file, "sha256": digest(data)}
    for key, cmd in (
            ("reference", reference(api, name, options.tools)),
            ("bloodtest", [str(options.bin / "bloodtest"), "--blood", "--test-ids", "--json", *flags, name]),
            ("bloodjs", [str(options.bin / "bloodjs"), "--test", "--vitest-cases", *flags, name]),
    ):
        with TemporaryDirectory() as work:
            folder = Path(work)
            if key == "reference":
                (folder / "node_modules").symlink_to(options.runners / "node_modules", target_is_directory=True)
            (folder / "package.json").write_text('{"type":"module"}' if api == "ava" else '{"private":true}')
            entry = folder / name
            entry.write_bytes(data)
            if price is not None:
                (folder / "cart.mjs").write_text(f"export const total = n => n === 0 ? 0 : n * 2 + {price - 6};")
            proc = run(cmd, folder, log / (key + ".log"), key != "reference")
            if entry.read_bytes() != data:
                raise ValueError(f"{key} changed {name}")
            row = result[key] = {"exit": proc.returncode}
            if key == "reference":
                rows = original(api, proc, folder)
                if price is None:
                    text = proc.stdout + proc.stderr if api == "bun" else proc.stdout
                    row["reasons"] = failure_reasons(api, text, rows)
                else:
                    evidence = proc.stdout + proc.stderr
                    if api == "vitest":
                        evidence = (folder / "vitest.json").read_text()
                    row["reasons"] = [(["total"], "cart mismatch")] if price == 7 else []
                    if price == 7 and "cart mismatch" not in evidence:
                        raise ValueError(f"{api} missed the injected defect")
                if api == "jest":
                    document = json.loads(proc.stdout)
                    row["suite_errors"] = document["numRuntimeErrorTestSuites"]
                    for suite in document["testResults"]:
                        if "● Test suite failed to run" in suite["message"]:
                            detail = suite["message"].split("● Test suite failed to run", 1)[1]
                            if "Expected done to be called once" not in detail:
                                raise ValueError("Unclassified Jest suite error")
                            row["reasons"].append((["afterAll"], "Expected done to be called once"))
                    if len(row["reasons"]) != row["suite_errors"] + sum(s == "failed" for _, s in rows):
                        raise ValueError("Missing Jest suite diagnostic")
                if api == "node":
                    cancelled = re.search(r"^# cancelled (\d+)$", proc.stdout, re.M)
                    if not cancelled:
                        raise ValueError("Incomplete Node TAP report")
                    row["cancelled"] = int(cancelled[1])
                for report in ("report.xml", "vitest.json"):
                    if (folder / report).is_file():
                        (log / report).write_bytes((folder / report).read_bytes())
            else:
                record = json.loads(proc.stdout)
                summary = record.get("summary", record)
                if summary["engine"] != "bloodjs":
                    raise ValueError("unexpected engine")
                tests = record["tests"] if key == "bloodtest" else [
                    case for report in record["reports"] for case in report["tests"]]
                rows = [(t["titles"], t["status"]) for t in tests]
                if api == "mocha":
                    rows = [([" ".join(titles)], state) for titles, state in rows]
                row["errors"] = summary["errors"]
                row["counts"] = [summary[k] for k in ("passed", "failed", "skipped")]
                row["files"] = summary["files"]
            row["cases"] = [[titles, "skipped" if state in ("pending", "todo", "skip") else state]
                            for titles, state in rows]
    ref = result["reference"]

    def ids(row):
        # TAP places parents after children. Preserve occurrence order for
        # duplicate titles while allowing reporter-specific suite ordering.
        occurrences = defaultdict(list)
        for titles, state in row["cases"]:
            if not titles or state not in ("passed", "failed", "skipped"):
                raise ValueError(f"Unknown test result: {titles}, {state}")
            occurrences[tuple(titles)].append(state)
        return occurrences

    counts = [sum(state == k for _, state in ref["cases"]) for k in ("passed", "failed", "skipped")]
    # Jest counts a failed afterAll separately from its test cases.
    # BloodJS exposes both in the aggregate failure count.
    counts[1] += ref.get("suite_errors", 0)
    expected_exit = min(255, counts[1]) if api == "mocha" else int(counts[1] > 0)
    if price is not None:
        expected = [(("total",), "failed" if price == 7 else "passed"), (("empty",), "passed")]
        if ids(ref) != {title: [state] for title, state in expected}:
            raise ValueError(f"Unexpected reference control results: {ref}")
    for key in ("bloodtest", "bloodjs"):
        row = result[key]
        row["reasons_match"] = same_errors(api, ref["reasons"], row["errors"])
        row["match"] = (bool(ref["cases"]) and ref["exit"] == expected_exit and row["files"] == 1
                        and row["exit"] == ref["exit"] and ids(row) == ids(ref)
                        and row["counts"] == counts and row["reasons_match"])
    return result


def control_source(api):
    imports = {
        "node": 'import test from "node:test"',
        "ava": 'import test from "ava"',
        "mocha": 'import { it as test } from "mocha"',
        "bun": 'import { test } from "bun:test"',
        "deno": 'const test = Deno.test',
        "vitest": 'import { test } from "vitest"',
        "rstest": 'import { test } from "@rstest/core"',
        "jest": 'import { test } from "@jest/globals"',
    }
    source = imports[api] + ';\nimport { total } from "./cart.mjs";\n'
    for title, quantity, expected, message in (("total", 3, 6, "cart mismatch"), ("empty", 0, 0, "empty mismatch")):
        if api == "ava":
            body = f't => t.is(total({quantity}), {expected}, "{message}")'
        else:
            body = f'() => {{ if (total({quantity}) !== {expected}) throw Error("{message}") }}'
        source += f'test("{title}", {body});\n'
    return source.encode()


def controls(options):
    reports = []
    for api in options.api or PINS:
        data = control_source(api)
        for stage, price in (("initial", 6), ("broken", 7), ("repaired", 6)):
            log = options.output / api / stage
            log.mkdir(exist_ok=True, parents=True)
            try:
                result = compare(api, "cart.test.mjs", data, options, log, price)
                ok = all(result[key]["match"] for key in ("bloodtest", "bloodjs"))
            except (ValueError, KeyError, IndexError, TypeError, ElementTree.ParseError,
                    OSError, subprocess.TimeoutExpired) as exc:
                result = {"api": api, "blocked": str(exc)}
                ok = False
            reports.append(dict(result, match=ok, stage=stage))
            print("ok" if ok else "DIFF", api, stage, result.get("blocked", ""), flush=True)
    (options.output / "results.json").write_text(json.dumps(reports, indent=2) + "\n")
    return int(any(not row["match"] for row in reports))


def verify_versions(options):
    versions = {}

    def executable(command):
        return subprocess.check_output([command, "--version"], text=True, timeout=15).splitlines()[0]

    for api in options.api or PINS:
        if api == "node":
            tag = executable("node")
        elif api == "bun":
            tag = "bun-v" + executable(options.tools / "node_modules/@oven/bun-linux-x64/bin/bun")
        elif api == "deno":
            tag = "v" + executable(options.tools / "node_modules/@deno/linux-x64-glibc/deno").split()[1]
        else:
            package = "@rstest/core" if api == "rstest" else api
            manifest = options.runners / "node_modules" / package / "package.json"
            tag = "v" + json.loads(manifest.read_text())["version"]
        if tag != PINS[api]["tag"]:
            raise ValueError(f"Expected {api} {PINS[api]['tag']}, got {tag}")
        versions[api] = tag
    versions["executables"] = {name: digest((options.bin / name).read_bytes())
                               for name in ("bloodtest", "bloodjs")}
    options.output.mkdir(exist_ok=True, parents=True)
    (options.output / "versions.json").write_text(json.dumps(versions, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sources", "runners", "tools", "output"):
        parser.add_argument("--" + name, type=lambda s: Path(s).resolve(), required=True)
    parser.add_argument("--bin", default=REPO, type=lambda s: Path(s).resolve())
    parser.add_argument("--api", action="append", choices=PINS)
    parser.add_argument("--controls", action="store_true", help="Run the same tests before, during and after a defect")
    options = parser.parse_args()
    verify_versions(options)
    if options.controls:
        return controls(options)
    reports = []
    for api in options.api or PINS:
        for i, (file, checksum) in enumerate(PINS[api]["files"].items()):
            log = options.output / api / str(i)
            log.mkdir(exist_ok=True, parents=True)
            try:
                result = measure(api, file, checksum, options, log)
                ok = all(result[key]["match"] for key in ("bloodtest", "bloodjs"))
                detail = str(len(result["reference"]["cases"])) if ok else str(result["bloodtest"]["errors"])[:135]
            except (ValueError, KeyError, IndexError, TypeError, ElementTree.ParseError, OSError, subprocess.TimeoutExpired) as exc:
                result = {"api": api, "file": file, "blocked": str(exc)}
                ok, detail = False, str(exc)
            reports.append(dict(result, match=ok))
            print("ok" if ok else "DIFF", api, i, Path(file).name, detail, flush=True)
    (options.output / "results.json").write_text(json.dumps(reports, indent=2) + "\n")
    print(sum(r["match"] for r in reports), "/", len(reports), "files")
    return int(any(not r["match"] for r in reports))


if __name__ == "__main__":
    raise SystemExit(main())
