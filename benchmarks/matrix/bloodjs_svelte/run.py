#!/usr/bin/env python3
"""Compare precompiled Svelte SSR on Node and both pure BloodJS runners."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SVELTE = "5.63.0"

GREETING_SVELTE = """<script>
  import { getContext, setContext, onDestroy } from 'svelte';
  let { name = 'Welt', items = [], highlighted = false, extra = {}, raw = '', children } = $props();
  let count = $derived(items.length);
  setContext('greeting-title', name);
  const resolved = getContext('greeting-title');
  const id = $props.id();
  onDestroy(() => {});
</script>

<svelte:head>
  <title>{resolved}</title>
</svelte:head>

<style>
  .greeting { color: navy; }
</style>

<section id={id} class={['greeting', { highlighted }]} style:color={highlighted ? 'red' : 'black'} data-count={count} {...extra}>
  <h1>Hallo {resolved}</h1>
  {#if children}
    <div class="slot">{@render children(count)}</div>
  {/if}
  {#if items.length > 0}
    <ul>
      {#each items as item, idx (item.id)}
        {@const label = item.label.toUpperCase()}
        <li>{idx + 1}. {label}</li>
      {/each}
    </ul>
  {/if}
  {#if raw}
    {@html raw}
  {/if}
</section>
"""

ASYNC_NOTE_SVELTE = """<script>
  import { getContext } from 'svelte';
  let { load } = $props();
  const value = await load();
  const role = getContext('role') ?? 'none';
</script>

<p class="async-note">{role}:{value}</p>
"""

SSR_TEST_MJS = """import assert from 'node:assert/strict';
import test from 'node:test';
import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { derived, get, writable } from 'svelte/store';
import Greeting from './Greeting.server.js';
import AsyncNote from './AsyncNote.server.js';

const RESULT_PREFIX = 'SSR_JSON:';

test('Greeting SSR renders runes, context, head, style, snippet, escaping, and @html', () => {
  const child = createRawSnippet((count) => ({ render: () => `<span>${count()} Stück</span>` }));
  const out = render(Greeting, {
    props: {
      name: '<Blut&Test>',
      items: [{ id: 1, label: 'eins' }, { id: 2, label: 'zwei' }],
      highlighted: true,
      extra: { 'aria-label': 'Begrüßung' },
      raw: '<strong>ok</strong>',
      children: child,
    },
    idPrefix: 'p',
  });

  console.log(RESULT_PREFIX + JSON.stringify({ case: 'greeting', head: out.head, body: out.body }));
  assert.match(out.head, /<title>&lt;Blut&amp;Test><\\/title>/);
  assert.match(out.body, /class="greeting highlighted svelte-[a-z0-9]+"/);
  assert.match(out.body, /style="color: red;"/);
  assert.match(out.body, /data-count="2"/);
  assert.match(out.body, /aria-label="Begrüßung"/);
  assert.match(out.body, /<h1>Hallo &lt;Blut&amp;Test><\\/h1>/);
  assert.match(out.body, /<span>2 Stück<\\/span>/);
  assert.match(out.body, /<li>1\\. EINS<\\/li><li>2\\. ZWEI<\\/li>/);
  assert.match(out.body, /<strong>ok<\\/strong>/);
});

test('svelte/store writable + derived + get', () => {
  const count = writable(3);
  const doubled = derived(count, ($n) => $n * 2);
  count.set(5);
  assert.equal(get(doubled), 10);
});

test('AsyncNote concurrent SSR preserves context across await', async () => {
  const [a, b] = await Promise.all([
    render(AsyncNote, {
      props: { load: () => new Promise((resolve) => setTimeout(() => resolve('A'), 15)) },
      context: new Map([['role', 'erste']]),
    }),
    render(AsyncNote, {
      props: { load: () => Promise.resolve('B') },
      context: new Map([['role', 'zweite']]),
    }),
  ]);

  console.log(RESULT_PREFIX + JSON.stringify({ case: 'async', a: [a.head, a.body], b: [b.head, b.body] }));
  assert.match(a.body, /<p class="async-note">erste:A<\\/p>/);
  assert.match(b.body, /<p class="async-note">zweite:B<\\/p>/);
});
"""

STANDALONE_MJS = """import { render } from 'svelte/server';
import Greeting from './Greeting.server.js';
const out = render(Greeting, {
  props: { name: 'Stand', items: [], raw: '<em>ok</em>' },
  idPrefix: 's',
});
console.log(JSON.stringify({ head: out.head, body: out.body }));
"""

COMPILER_TEST_MJS = """import assert from 'node:assert/strict';
import test from 'node:test';
import { compile } from 'svelte/compiler';

test('svelte/compiler compiles SSR module', () => {
  const out = compile('<script>let { name } = $props();</script><h1>{name}</h1>', {
    filename: 'Inline.svelte', generate: 'server', runes: true,
  });
  assert.match(out.js.code, /export default function Inline/);
});
"""

COMPILE = """import fs from 'node:fs';
import { compile } from 'svelte/compiler';

for (const name of ['Greeting', 'AsyncNote']) {
  const filename = name + '.svelte';
  const out = compile(fs.readFileSync(filename, 'utf8'), {
    filename, generate: 'server', runes: true, experimental: { async: name === 'AsyncNote' },
  });
  fs.writeFileSync(name + '.server.js', out.js.code);
}
"""

# Match --vitest-cases without TAP escaping the rendered markup.
REPORTER = """export default async function* (events) {
  const tests = [], errors = [], logs = [], files = new Set();
  for await (const { type, data } of events) {
    if (type === 'test:stdout') logs.push(data.message);
    if (type === 'test:pass' || type === 'test:fail') {
      const status = data.skip || data.todo ? 'skipped' : type === 'test:pass' ? 'passed' : 'failed';
      files.add(data.file);
      tests.push({ titles: [data.name], status });
      if (data.details.error) errors.push(String(data.details.error.cause));
    }
    if (type === 'test:summary' && !data.file) {
      const summary = { engine: process.release.name, files: files.size, ...data.counts, errors, logs };
      yield JSON.stringify({ summary, reports: [{ file: [...files][0], tests }] });
    }
  }
}
"""


def run(root, *command, test=False, check=False):
    env = os.environ.copy()
    env.pop("NODE_ENV", None)
    if test:
        env["NODE_ENV"] = "test"
    return subprocess.run(command, cwd=root, env=env, text=True, capture_output=True, timeout=60, check=check)


def prepare(root):
    for name, source in {
        "package.json": '{"private":true,"type":"module"}',
        "Greeting.svelte": GREETING_SVELTE, "AsyncNote.svelte": ASYNC_NOTE_SVELTE,
        "ssr.test.mjs": SSR_TEST_MJS, "compiler.test.mjs": COMPILER_TEST_MJS,
        "standalone.mjs": STANDALONE_MJS, "reporter.mjs": REPORTER, "compile.mjs": COMPILE,
    }.items():
        (root / name).write_text(source, encoding="utf-8")
    run(root, "npm", "install", "--ignore-scripts", "--no-audit", "--no-fund",
        "--save-exact", f"svelte@{SVELTE}", check=True)
    run(root, "node", "compile.mjs", check=True)


def error_kind(message):
    if re.fullmatch(r".* > Module graph too large at .+ \[reason=modules limit=512\]", message):
        return "module limit (512)"
    if all(part in message for part in ("AssertionError", "<h1>Bye ", "<h1>Hallo ")):
        return "Greeting assertion"
    return "unexpected error"


def suite(root, command, filename):
    proc = run(root, *command, filename, test=True)
    data = json.loads(proc.stdout)
    report, = data["reports"]
    summary = data["summary"]
    if summary["files"] != 1 or (root / report["file"]).resolve() != root / filename:
        raise ValueError(f"expected exactly one report for {filename}")
    result = {key: summary[key] for key in ("engine", "passed", "failed", "skipped")}
    if any(type(summary[k]) is not int for k in ("files", "passed", "failed", "skipped")) or summary.get("incomplete"):
        raise ValueError("invalid or incomplete test counts")
    if not isinstance(summary["errors"], list):
        raise ValueError("invalid errors list")
    result.update(exit=proc.returncode, tests=report["tests"], errors=[error_kind(e) for e in summary["errors"]])
    logs = "".join(summary["logs"]) if command[0] == "node" else "\n".join(summary["logs"])
    records = [json.loads(line.split("SSR_JSON:", 1)[1]) for line in logs.splitlines() if "SSR_JSON:" in line]
    return result, records


def compare(root, runners, phase):
    compiler = phase in ("default", "large")
    filename = "compiler.test.mjs" if compiler else "ssr.test.mjs"
    source = COMPILER_TEST_MJS if compiler else SSR_TEST_MJS
    titles = re.findall(r"^test\('([^']+)'", source, re.M)
    failed = int(phase == "broken")
    tests = [dict(titles=[title], status="passed") for title in titles]
    if failed:
        tests[0]["status"] = "failed"
    node, records = suite(root, runners["node"], filename)
    expected = dict(engine="node", tests=tests, passed=len(tests) - failed, failed=failed,
                    skipped=0, exit=failed, errors=["Greeting assertion"] if failed else [])
    results = {"node": node, "ok": node == expected and len(tests) == (1 if compiler else 3)}
    for name in ("bloodjs", "bloodtest"):
        flags = ["--large"] if phase == "large" else []
        report, actual = suite(root, runners[name] + flags, filename)
        matches = report == dict(node, engine="bloodjs") and actual == records
        results[name] = dict(report, matches_node=matches)
        results["ok"] &= matches
    return results, records


def probe(root, args):
    runners = {
        "node": ["node", "--test", "--test-reporter=./reporter.mjs"],
        "bloodjs": [args.bloodjs.resolve(), "--test", "--vitest-cases"],
        "bloodtest": [args.bloodtest.resolve(), "--blood", "--vitest-cases"],
    }
    versions = {name: run(root, cmd[0], "--version", check=True).stdout.strip() for name, cmd in runners.items()}
    for name in ("bloodjs", "bloodtest"):
        if not versions[name].startswith(name + " "):
            raise ValueError(f"--{name} must point to the {name} executable")
    prepare(root)
    greeting = root / "Greeting.server.js"
    original = greeting.read_bytes()
    if original.count(b"<h1>Hallo ") != 1:
        raise ValueError("expected one Greeting mutation site")
    ssr = {}
    ssr["baseline"], baseline = compare(root, runners, "baseline")
    if [r["case"] for r in baseline] != ["greeting", "async"] or "<h1>Hallo " not in baseline[0]["body"]:
        raise ValueError("missing Node SSR output")
    greeting.write_bytes(original.replace(b"<h1>Hallo ", b"<h1>Bye "))
    ssr["broken"], broken = compare(root, runners, "broken")
    changed = baseline[0]["body"].replace("<h1>Hallo ", "<h1>Bye ")
    ssr["broken"]["ok"] &= broken == [dict(baseline[0], body=changed), baseline[1]]
    greeting.write_bytes(original)
    ssr["repaired"], repaired = compare(root, runners, "repaired")
    ssr["repaired"]["ok"] &= repaired == baseline

    node, blood = [run(root, runners[name][0], "standalone.mjs") for name in ("node", "bloodjs")]
    ssr["standalone"] = dict(node_exit=node.returncode, bloodjs_exit=blood.returncode,
                             ok=node.returncode == blood.returncode == 0 and bool(node.stdout)
                             and node.stdout == blood.stdout)
    compiler = {mode: compare(root, runners, mode)[0] for mode in ("default", "large")}
    default = compiler["default"]
    limit = dict(engine="bloodjs", passed=0, failed=1, skipped=0, exit=1, tests=[],
                 errors=["module limit (512)"], matches_node=False)
    known_limit = default["bloodjs"] == default["bloodtest"] == limit and default["node"] == compiler["large"]["node"]
    allow_limit = known_limit and not args.fail_on_compiler_default_limit
    ok = all(row["ok"] for row in ssr.values()) and compiler["large"]["ok"] and (default["ok"] or allow_limit)
    return dict(svelte=SVELTE, versions=versions, ssr=ssr, compiler=compiler), ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodjs", type=Path, default=ROOT / "bloodjs")
    parser.add_argument("--bloodtest", type=Path, default=ROOT / "bloodtest")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fail-on-compiler-default-limit", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="bloodjs-svelte-") as tmp:
        summary, ok = probe(Path(tmp).resolve(), args)
    text = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, TypeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Svelte probe failed: {error}")
