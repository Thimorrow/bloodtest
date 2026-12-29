#!/usr/bin/env python3
"""Compare Node and isolated BloodJS on React, jsdom and three small reproductions."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


# Use structured node:test events so a file load error cannot count as a failed assertion.
REPORTER = """
export default async function* report(events) {
  const tests = [], errors = [];
  for await (const { type, data } of events) {
    if (type === "test:pass" || type === "test:fail") {
      const status = data.skip ? "skipped" : data.todo ? "todo" :
                     type === "test:pass" ? "passed" : "failed";
      tests.push({ file: data.file, titles: [data.name], status });
      const error = data.details.error?.cause ?? data.details.error;
      if (error) errors.push(error.code === "ERR_ASSERTION"
        ? [error.code, error.operator, error.actual, error.expected] : error.message);
    }
    if (type === "test:summary" && !data.file) {
      const { passed, failed, skipped } = data.counts;
      yield JSON.stringify({ engine: process.release.name, passed, failed, skipped, tests, errors });
    }
  }
}
"""

HEADER = """import assert from "node:assert/strict";
import test from "node:test";
"""
REPROS = {
    "repro_console_create_task": """
  const createTask = console.createTask ? console.createTask : () => null;
  const task = createTask("UnknownOwner");
  assert.equal(typeof task, "object");
  assert.equal(typeof task.run, "function");""",
    "repro_bigint_as_int_n": """
  assert.equal(BigInt.asIntN(8, 255n), -1n);
  assert.equal(BigInt.asUintN(8, -1n), 255n);""",
    "repro_delete_optional_chain": """
  const idx = { "example.com": { "/": { session: "abc" } } };
  assert.equal(delete idx["example.com"]?.["/"]?.["session"], true);
  assert.equal("session" in idx["example.com"]["/"], false);""",
}
REACT = """import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { greeting } from "./greeting.mjs";

test("render greeting", () => {
  const el = React.createElement("div", { id: "greeting" }, greeting);
  assert.equal(renderToStaticMarkup(el), '<div id="greeting">Hello</div>');
});
"""
JSDOM = """import { JSDOM } from "jsdom";

test("read textContent", () => {
  const dom = new JSDOM('<!doctype html><html><body><div id="app">hi</div></body></html>');
  assert.equal(dom.window.document.getElementById("app").textContent, "hi");
});
"""


def run(directory, command):
    try:
        proc = subprocess.run(command, cwd=directory, text=True, capture_output=True, timeout=60,
                              env=dict(os.environ, NODE_ENV="test", BLOODTEST_NO_CACHE="1"))
    except subprocess.TimeoutExpired:
        return {"exit": None, "errors": ["timeout"]}
    try:
        report = json.loads(proc.stdout)
        if not isinstance(report, dict):
            raise ValueError
    except ValueError:
        return {"exit": proc.returncode, "errors": ["invalid JSON output"]}
    fields = ("engine", "passed", "failed", "skipped", "tests", "errors")
    return {"exit": proc.returncode, **{key: report.get(key) for key in fields}}


def matches(result, engine, file, title, broken):
    status = "failed" if broken else "passed"
    if (result.get("engine") != engine or result["exit"] != int(broken)
            or (result["passed"], result["failed"], result["skipped"]) != (int(not broken), int(broken), 0)
            or result["tests"] != [{"file": file, "titles": [title], "status": status}]):
        return False
    errors = result["errors"]
    if not broken:
        return errors == []
    actual = '<div id="greeting">Broken</div>'
    expected = '<div id="greeting">Hello</div>'
    if engine == "node":
        return errors == [["ERR_ASSERTION", "strictEqual", actual, expected]]
    prefix = re.escape(f"{file} > {title}: line ")
    message = re.escape(f"AssertionError: node.assert.strictEqual failed: {actual}, {expected}")
    return (isinstance(errors, list) and len(errors) == 1 and isinstance(errors[0], str)
            and re.fullmatch(prefix + r"\d+: " + message, errors[0]) is not None)


def check(args, directory, name, title, source, stage="baseline", large=False):
    file = f"{name}.test.mjs"
    path = directory / file
    path.write_text(HEADER + source, encoding="utf-8")
    node = run(directory, [args.node, "--test", "--test-reporter=../reporter.mjs", file])
    reference = matches(node, "node", str(path), title, stage == "broken")
    for mode in (["default", "large"] if large else ["default"]):
        flags = ["--large"] if mode == "large" else []
        blood = run(directory, [args.bloodtest, "--blood", "--json", "--test-ids", *flags, file])
        if reference and matches(blood, "bloodjs", str(path), title, stage == "broken"):
            status = "match"
        elif (reference and blood.get("engine") == "bloodjs" and blood["exit"] == 1
              and blood["tests"] == [] and blood["errors"]):
            status = "blocked"
        else:
            status = "mismatch"
        yield dict(id=name, stage=stage, limits=mode, status=status, node=node, bloodjs=blood)


def prepare(directory, modules, versions):
    directory.mkdir()
    target = directory / "node_modules"
    if modules:
        shutil.copytree(modules, target, symlinks=True)
    else:
        specs = [f"{name}@{version}" for name, version in versions.items()]
        (directory / "package.json").write_text('{"private":true}')
        subprocess.run(["npm", "install", "--no-save", "--ignore-scripts", *specs],
                       cwd=directory, stdout=subprocess.DEVNULL, check=True, timeout=180)
    for name, version in versions.items():
        manifest = target / name / "package.json"
        if not manifest.is_file() or json.loads(manifest.read_text())["version"] != version:
            raise SystemExit(f"Expected {name}@{version}")


def cases(args, root):
    (root / "reporter.mjs").write_text(REPORTER)
    repros = root / "repros"
    repros.mkdir()
    for name, body in REPROS.items():
        yield from check(args, repros, name, name, f'test("{name}", () => {{{body}\n}});\n')

    modern = root / "modern"
    if args.zustand_nm or args.allow_npm:
        prepare(modern, args.zustand_nm, {"react": "19.3.1", "react-dom": "19.3.1", "jsdom": "31.3.0"})
        for stage, greeting in [("baseline", "Hello"), ("broken", "Broken"), ("repaired", "Hello")]:
            (modern / "greeting.mjs").write_text(f'export const greeting = "{greeting}";\n')
            yield from check(args, modern, "react_unmodified_esm", "render greeting", REACT, stage)
        yield from check(args, modern, "jsdom_31", "read textContent", JSDOM, large=True)
    else:
        yield dict(id="react_unmodified_esm", status="skipped")
        yield dict(id="jsdom_31", status="skipped")

    if args.dtl_nm or args.allow_npm:
        legacy = root / "legacy"
        prepare(legacy, args.dtl_nm, {"jsdom": "20.0.0"})
        yield from check(args, legacy, "jsdom_20", "read textContent", JSDOM, large=True)
    else:
        yield dict(id="jsdom_20", status="skipped")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodtest", type=Path, default=Path("bloodtest"))
    parser.add_argument("--node", default="node")
    parser.add_argument("--dtl-nm", type=Path, help="node_modules with jsdom 20")
    parser.add_argument("--zustand-nm", type=Path, help="node_modules with React 19 and jsdom 31")
    parser.add_argument("--allow-npm", action="store_true", help="install missing package sets in temporary directories")
    args = parser.parse_args()
    args.bloodtest = args.bloodtest.resolve()
    args.node = Path(shutil.which(args.node) or parser.error("Node not found")).resolve()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        rows = list(cases(args, root))
        summary = {s: sum(row["status"] == s for row in rows) for s in ("match", "blocked", "mismatch", "skipped")}
        report = {"node": subprocess.check_output([args.node, "--version"], text=True).strip(),
                  "bloodtest": subprocess.check_output([args.bloodtest, "--version"], text=True).strip(),
                  "summary": summary, "cases": rows}
        print(json.dumps(report, indent=2).replace(str(root) + "/", ""))
    return int(any(row["status"] != "match" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
