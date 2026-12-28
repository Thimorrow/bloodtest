"""Every public name of Node's modules is provided or documented.

docs/node.md holds the documented list. A name that Node adds, or that stops
working here, has to appear there. A name that starts to work has to leave.
"""

import json
import re
import subprocess
import unittest
from pathlib import Path

if __package__:
    from .node_api import NodeAPI
else:
    from node_api import NodeAPI

DOCS = Path(__file__).resolve().parents[1] / "docs" / "node.md"

# Node's own list of modules and names. A leading "_" marks internals.
NAMES = r"""
  import {createRequire, builtinModules} from "node:module";
  const require = createRequire(import.meta.url);
  const ignored = new Set(["length", "name", "prototype", "arguments", "caller"]);
  const modules = {};
  for (const id of builtinModules) {
    if (id.startsWith("_")) continue;
    const module = require(id), names = {};
    for (const name of Object.getOwnPropertyNames(module)) {
      if (ignored.has(name) || name.startsWith("_")) continue;
      const type = typeof module[name];
      if (type !== "undefined") names[name] = type;
    }
    modules[id.replace("node:", "")] = names;
  }
  modules["util/types"] = Object.fromEntries(Object.keys(require("util").types).map(name => [name, "function"]));
  console.log(JSON.stringify(modules));
"""

PROBE = r"""
  import {test} from "vitest";
  import "node:async_hooks";
  IMPORTS
  const expected = EXPECTED, throwing = THROWING;
  test("names", async () => {
    const missing = {}, silent = {};
    for (const [id, names] of Object.entries(expected)) {
      const module = loaded[id];
      const absent = Object.keys(names).filter(name => typeof module?.[name] !== names[name]);
      if (absent.length) missing[id] = absent;
    }
    for (const [id, names] of Object.entries(throwing))
      for (const name of names) {
        let error;
        try { await loaded[id][name](); } catch (reason) { error = reason; }
        if (!/unsupported in Bloodtest/.test(error?.message)) (silent[id] ??= []).push(name);
      }
    throw Error("<<" + encodeURIComponent(JSON.stringify([missing, silent])) + ">>");
  });
"""


def documented(heading):
    section = DOCS.read_text().split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    return {
        module: set(re.findall(r"`([^`]+)`", names))
        for module, names in re.findall(r"^\| `node:([^`]+)` \| (.*) \|$", section, re.M)
    }


class Names(unittest.TestCase):
    maxDiff = None
    run_native = NodeAPI.run_native

    def test_every_node_name_is_provided_or_documented(self):
        version = subprocess.check_output(["node", "-p", "process.versions.node"], text=True)
        if not version.startswith("24."):
            self.skipTest("The documented names describe Node 24")
        expected = json.loads(subprocess.check_output(
            ["node", "--no-warnings", "--input-type=module", "-e", NAMES], text=True, timeout=30,
        ))
        # node:crypto is a deliberate subset, described in the README.
        del expected["crypto"]
        throwing, absent = documented("Functions that throw when called"), documented("Names that are not provided")
        self.assertTrue(throwing and absent)
        # Static imports also prove that the compiler knows each module.
        imports = "".join(
            f'import * as m{i} from "node:{name}";\n' for i, name in enumerate(expected)
        ) + "const loaded = {" + ",".join(
            f"{json.dumps(name)}: m{i}.default ?? m{i}" for i, name in enumerate(expected)
        ) + "};"
        report = self.run_native(
            PROBE.replace("IMPORTS", imports).replace("EXPECTED", json.dumps(expected))
            .replace("THROWING", json.dumps({key: sorted(value) for key, value in throwing.items()}))
        )
        from urllib.parse import unquote
        self.assertIn("<<", report["errors"][0], report)
        missing, silent = json.loads(unquote(report["errors"][0].split("<<")[1].split(">>")[0]))
        self.assertEqual(silent, {}, "documented as throwing, but does not throw")
        actual = {key: sorted(value) for key, value in missing.items()}
        self.assertEqual(actual, {key: sorted(value) for key, value in absent.items()},
                         "update the table of missing names in docs/node.md")

    def test_unprefixed_imports_and_requires(self):
        names = ["cluster", "dgram", "domain", "inspector", "inspector/promises", "path/win32", "readline",
                 "readline/promises", "repl", "stream/consumers", "sys", "trace_events", "v8", "wasi"]
        source = 'import {test, expect} from "vitest";\n' + "".join(
            f'import * as m{i} from "{name}";\n' for i, name in enumerate(names)
        ) + 'import {createSocket, nothing} from "dgram";\ntest("load", async () => {\n' + "".join(
            f'expect(require("{name}")).toBe(require("node:{name}"));\n'
            f'expect(process.getBuiltinModule("{name}")).toBe(require("{name}"));\n'
            f'expect((await import("{name}")).default).toBe(require("{name}"));\n' for name in names
        ) + """
            class Socket extends require("dgram").Socket {}
            expect(() => new Socket()).toThrow("dgram.Socket is unsupported in Bloodtest");
            expect(() => createSocket("udp4")).toThrow("dgram.createSocket is unsupported in Bloodtest");
            expect(nothing).toBeUndefined();
            expect(require("cluster").isPrimary).toBe(true);
          });"""
        report = self.run_native(source)
        self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_a_module_is_complete_without_its_siblings(self):
        # Each file has a fresh environment, so nothing else has loaded these.
        for module, check in {
            "node:util/types": "m.isProxy(new Proxy({}, {})) && !m.isProxy({})",
            "util": "m.types.isProxy(new Proxy({}, {}))",
            "node:dns": "m.promises.getServers().length === 0 && m.promises.NOTFOUND === 'ENOTFOUND'",
            "path/posix": "m.win32.sep === '\\\\' && m.matchesGlob('a.js', '*.js')",
            "node:perf_hooks": "m.performance.mark('a').name === 'a'",
            "node:stream/web": "new m.TextDecoderStream().encoding === 'utf-8'",
        }.items():
            with self.subTest(module=module):
                report = self.run_native(f"""
                  import {{test, expect}} from "vitest";
                  import m from "{module}";
                  test("alone", () => expect({check}).toBe(true));
                """)
                self.assertEqual((report["passed"], report["failed"]), (1, 0), report)

    def test_globals_without_imports(self):
        for mode in (("--native",), ("--framework", "vitest"), ("--framework", "jest"), ("--framework", "bun")):
            with self.subTest(mode=mode):
                source = ('import {test, expect} from "vitest";' if "vitest" in mode else "") + """
                  test("globals", async () => {
                    expect(performance.measure("m", {start: 0, end: 2}).duration).toBe(2);
                    expect(performance.getEntriesByType("measure")[0]).toBeInstanceOf(PerformanceMeasure);
                    expect(typeof process.hrtime.bigint()).toBe("bigint");
                    expect(process.memoryUsage().rss).toBeGreaterThan(0);
                    expect(() => process.exit(2)).toThrow('process.exit unexpectedly called with "2"');
                    console.time("t"); console.timeEnd("t"); console.table([{a: 1}]); console.trace("here");
                    expect(new TextEncoderStream().encoding).toBe("utf-8");
                  });"""
                report = self.run_native(source, mode=mode)
                self.assertEqual((report["passed"], report["failed"]), (1, 0), report)
                logs = "\n".join(report["logs"])
                self.assertRegex(logs, r"t: \d+(\.\d+)?ms")
                self.assertIn("(index)", logs)
                self.assertIn("Trace: here", logs)


if __name__ == "__main__":
    unittest.main()
