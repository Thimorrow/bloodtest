"""Positive, negative and repaired cases, separate from the 50 pristine packages."""

import argparse
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from measure_projects import ANSI, ids, normal, read_ref, read_detail, reference_command, validate_report, entry
from workspace import Q, BIN, changes, cohort, manifest, sandbox, sha, write

CASES = {
    "vitest": ("V03", "vitest run", 'import { test, expect, describe, vi } from "vitest";', "vi.fn(total)"),
    "vitest-simple": ("V03", "vitest run", 'import { test, expect, describe } from "vitest";', "total"),
    "jest": ("J16", "NODE_ENV=test jest", "", "jest.fn(total)"),
    "bun": ("B10", "bun test", 'import { test, expect, describe, mock } from "bun:test";', "mock(total)"),
}
LANES = ["upstream", "reference", "plain", "diagnostic", "native", "standalone"]


def bare_cases(text):
    data = json.loads(text)
    result = data["summary"]
    tests = [
        entry(suite["file"], suite.get("project"), test["titles"], test["status"])
        for suite in data["reports"]
        for test in suite["tests"]
    ]
    return validate_report(
        dict(
            tests=tests,
            engine=result["engine"],
            counts=[result[k] for k in ("passed", "failed", "skipped")],
            files=result["files"],
            errors=result["errors"],
        )
    )


def mismatch(errors):
    """One error must say that f(3) gave 9 instead of 6, in the words of any of the runners."""
    return any(
        re.search(r"expected 9 to ?be 6\b|Expected: 6\s+Received: 9\b", ANSI.sub("", text), re.I) for text in errors
    )


def run_case(scenario, case, root, bins):
    key, script, header, expression = case
    project = next(e for e in cohort() if e["id"] == key)
    fw = project["fw"]
    source = (
        header
        + """
        import {total} from "./price"
        describe("checkout",()=>{
            test("price",()=>{const f=EXPR;expect(f(3)).toBe(6)})
            test("empty",()=>expect(total(0)).toBe(0))
            test.skip("later",()=>{throw new Error("skip ran")})
        })
    """.replace("EXPR", expression)
    )
    extension = "js" if fw == "jest" else "ts"
    implementation = "exports.total" if fw == "jest" else "export const total"
    if fw == "jest":
        source = source.replace('import {total} from "./price"', 'const {total} = require("./price")')
    proofs = []
    for phase, multiplier in [("good", 2), ("defect", 3), ("repair", 2)]:
        code = int(phase == "defect")
        expected = [2 - code, code, 1]
        cases = {}
        identity = None
        for lane in LANES:
            stage = root / scenario / phase / lane
            stage.mkdir(parents=True, exist_ok=False)
            with TemporaryDirectory(dir=Q / "staging") as tmp:
                folder = Path(tmp) / key
                folder.mkdir()
                (folder / "package.json").write_text(
                    json.dumps({"scripts": {"test": script}, "devDependencies": {fw: "*"}})
                )
                test = folder / ("cart.test." + extension)
                test.write_text(source)
                item = folder / ("price." + extension)
                item.write_text(f"{implementation} = units => units * {multiplier}\n")
                before = manifest(folder)
                env = {}
                if lane in ("reference", "upstream"):
                    cmd, env = reference_command(
                        {**project, "script": script, "unit": ""}, folder, report=lane == "reference"
                    )
                elif lane == "plain":
                    cmd = ["bloodtest"]
                elif lane == "native":
                    cmd = ["/opt/bin/bloodtest", "--blood", "--json", "--test-ids"]
                elif lane == "standalone":
                    cmd = ["/opt/bin/bloodjs", "--test", "--vitest-cases", test.name]
                else:
                    route = {"blood": "--hybrid", "bloodjs": "--hybrid", "hybrid": "--hybrid"}.get(
                        cases["plain"]["engine"], "--project"
                    )
                    cmd = ["bloodtest", route, "--json", "--test-ids"]
                result = sandbox(
                    folder,
                    stage,
                    cmd,
                    native=lane in ("native", "standalone"),
                    env=env,
                    dependencies=[(Q / "projects" / key / "node_modules", Path("node_modules"))],
                    bins=bins,
                    timeout=80,
                )
                text = (stage / "console.log").read_text(errors="replace")
                if changes(folder, before):
                    raise ValueError("test or implementation changed")
                if lane in ("plain", "upstream"):
                    actual = normal(text, fw if lane == "upstream" else None)
                elif lane == "reference":
                    actual = read_ref(stage / "results", fw)
                elif lane == "standalone":
                    actual = bare_cases(text)
                else:
                    actual = read_detail(text)
                if lane == "reference":
                    identity = ids(actual)
                if lane not in ("plain", "upstream"):
                    if not actual["consistent"] or ids(actual) != identity:
                        raise ValueError(f"{scenario} {phase} {lane}: incorrect named cases {actual}")
                    failures = [t["titles"] for t in actual["tests"] if t["status"] == "failed"]
                    if failures != ([["checkout", "price"]] if code else []) or not (
                        mismatch(actual["errors"]) if code else not actual["errors"]
                    ):
                        raise ValueError(f"{scenario} {phase} {lane}: incorrect failure {actual}")
                if lane in ("native", "standalone") and actual["engine"] != "bloodjs":
                    raise ValueError("unexpected engine")
                if lane == "diagnostic" and actual["engine"] != cases["plain"]["engine"]:
                    raise ValueError("different replay")
                if result["exit"] != code or actual["counts"] != expected or actual.get("files") != 1:
                    raise ValueError(f"{scenario} {phase} {lane}: wrong result {result} {actual}")
                cases[lane] = {
                    "cmd": cmd,
                    "exit": result["exit"],
                    "engine": actual["engine"],
                    "counts": actual["counts"],
                    "files": actual["files"],
                    "tests": actual.get("tests", []),
                    "caseSha256": before[test.name],
                    "inputSha256": before[item.name],
                    "consoleSha256": sha((stage / "console.log").read_bytes()),
                }
                write(stage / "result.json", cases[lane])
        proofs.append(dict(phase=phase, runs=cases))
        print(scenario, phase, cases["plain"]["engine"], expected, code, flush=True)
    byphase = [phase["runs"]["plain"] for phase in proofs]
    if (
        len({r["caseSha256"] for r in byphase}) != 1
        or byphase[0]["inputSha256"] != byphase[2]["inputSha256"]
        or byphase[0]["inputSha256"] == byphase[1]["inputSha256"]
    ):
        raise ValueError("Invalid fault injection")
    return proofs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage")
    parser.add_argument("--bin", type=Path, default=BIN)
    args = parser.parse_args()
    root = Q / "controls" / args.stage
    root.mkdir(exist_ok=False, parents=True)
    proof = {name: run_case(name, case, root, args.bin) for name, case in CASES.items()}
    write(
        root / "results.json",
        dict(versions={k: sha((args.bin / k).read_bytes()) for k in ("bloodjs", "bloodtest")}, proof=proof),
    )


if __name__ == "__main__":
    main()
