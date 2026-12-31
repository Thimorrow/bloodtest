"""Compiled addons through Node-API: the same addon answers BloodJS and Node alike."""

import json
import re
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "tests/napi"
NODE = shutil.which("node")
CC = shutil.which("cc")
LINK = ["-bundle", "-undefined", "dynamic_lookup"] if sys.platform == "darwin" else ["-shared", "-fPIC", "-pthread"]
TOOLS = [ROOT / "bloodjs", ROOT / "bloodrun"]


def headers():
    """The directory of Node's public headers, when they are installed."""
    if NODE:
        path = Path(NODE).resolve().parents[1] / "include/node"
        if (path / "node_api.h").exists():
            return path


def compile_addon(output, *args):
    output.parent.mkdir(parents=True, exist_ok=True)
    sp.run([CC, "-O1", *LINK, "-o", output, *args], check=True)


# An addon from before napi_register_module_v1. Its constructor runs only once per process.
OLD = """
static napi_value init(napi_env env, napi_value exports) {
  napi_value value;
  napi_create_string_utf8(env, "registered", SIZE_MAX, &value);
  return value;
}
static napi_module module = {1, 0, "old.c", init, "old", 0, {0}};
__attribute__((constructor)) static void start(void) { napi_module_register(&module); }
"""


@unittest.skipUnless(CC, "needs a C compiler")
class NodeApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        # The declarations of napi.c, for machines without Node's headers.
        cls.source = (ROOT / "engine/native/napi.c").read_text(encoding="utf-8")
        flat = sp.run([CC, "-E", "-P", ROOT / "engine/native/napi.c"], capture_output=True, text=True, check=True).stdout
        exported = re.findall(r'__attribute__\(\(visibility\("default"\), used\)\) ([^{;]*?\b(\w+) ?\([^{;]*\)) ?\{', flat)
        cls.exports = {name for _, name in exported}
        types = cls.source[cls.source.index("// The ABI types"):cls.source.index("// Slots that every VM")]
        own = cls.root / "own.h"
        own.write_text("#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n" + types +
                       "".join(f"{text};\n" for text, _ in exported), encoding="utf-8")
        cls.folders = [cls.root / "own"]
        compile_addon(cls.root / "own/a.node", f'-DDECLARATIONS="{own}"', SOURCES / "addon.c")
        if headers():
            cls.folders.append(cls.root / "node")
            compile_addon(cls.root / "node/a.node", "-DNAPI_VERSION=10", f"-I{headers()}", SOURCES / "addon.c")
        (cls.root / "old.c").write_text(f'#include "{own}"\n{OLD}', encoding="utf-8")
        compile_addon(cls.root / "own/old.node", cls.root / "old.c")
        for folder in cls.folders:
            for file in SOURCES.glob("*.cjs"):
                shutil.copy(file, folder)
            (folder / "text.node").write_text("not a library", encoding="utf-8")

    def cli(self, *args, status=0, folder=None):
        proc = sp.run(args, cwd=folder or self.root / "own", env={"PATH": "", "HOME": str(self.root)},
                      capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def script(self, source, expected, tools=TOOLS):
        file = self.root / "own/probe.cjs"
        file.write_text(source, encoding="utf-8")
        for tool in tools:
            if tool:
                self.assertEqual(self.cli(tool, file).stdout, expected, tool)

    def test_every_function_like_node(self):
        for folder in self.folders:
            printed = [self.cli(tool, "script.cjs", folder=folder).stdout.splitlines() for tool in [*TOOLS, *([NODE] if NODE else [])]]
            self.assertGreater(len(printed[0]), 250)
            self.assertEqual(printed[0][-2:], ["hook three", "hook one"])
            for other in printed[1:]:
                self.assertEqual(printed[0], other)

    def test_exports(self):
        # Linux finds the functions through this list.
        self.assertEqual(self.exports, set(re.findall(r"\bX\((\w+)\)", self.source)))
        if headers():
            text = "".join((headers() / name).read_text(encoding="utf-8") for name in ("js_native_api.h", "node_api.h"))
            text = re.sub(r"#ifdef NAPI_EXPERIMENTAL.*?#endif", "", text, flags=re.S)
            wanted = set(re.findall(r"\bNAPI_CDECL\s+(n(?:api|ode_api)_\w+)\(", text))
            self.assertGreater(len(wanted), 100)
            self.assertEqual(wanted - self.exports, set())

    def test_collections(self):
        expected = "freed true true\nalive 0 0 5 true\nweak now true 0\narguments 6 true 5\nnested 7\nmemory 1 true\n" \
                   "work 0,2,4,6,8,10,12,14,16,18,20,22,24,0,2,4,6,8,10,12\n"
        self.assertEqual(self.cli(ROOT / "bloodjs", "--large", "collect.cjs").stdout, expected)
        if NODE:
            self.assertEqual(self.cli(NODE, "--expose-gc", "collect.cjs").stdout, expected)

    def test_stale_handles_and_full_queues(self):
        # Node checks no handle, and its threads can miss a free place in the queue.
        self.script("""
            const addon = require('./a.node');
            addon.keep_handle(1.5);
            console.log(addon.use_handle(1, 2, 3));
            new Promise(done => addon.crowd(8, 50, 2, () => {}, done)).then(sum => console.log(sum));
        """, "1\n1809800\n")

    def test_uncaught_exception_of_a_callback(self):
        file = self.root / "own/late.cjs"
        file.write_text("require('./a.node').late(); setTimeout(() => console.log('unreachable'), 50);", encoding="utf-8")
        for tool in [*TOOLS, *([NODE] if NODE else [])]:
            proc = self.cli(tool, file, status=1)
            self.assertIn("late", proc.stderr)
            self.assertNotIn("unreachable", proc.stdout)

    def test_unsupported_functions_fail(self):
        self.script("console.log(require('./a.node').unsupported().join());", "9,BloodJS has no libuv event loop,22\n")

    def test_deep_recursion(self):
        self.script("""
            const addon = require('./a.node');
            const nested = n => n ? addon.invoke(null, nested, n - 1)[0] + 1 : 0;
            console.log(nested(150), nested(20));
        """, "150 20\n", [*TOOLS, NODE])

    def test_loading(self):
        # The same machine code for a processor that does not exist.
        data = bytearray((self.root / "own/a.node").read_bytes())
        at = 4 if data[:4] == b"\xcf\xfa\xed\xfe" else 18
        data[at:at + 2] = b"\x63\x63"
        (self.root / "own/other.node").write_bytes(data)
        self.script("""
            const old = require('./old.node');
            console.log(old, require('./old.node') === old);
            const again = {exports: {}};
            process.dlopen(again, __dirname + '/old.node');
            console.log(again.exports);
            for (const name of ['./other.node', './text.node', './none.node'])
                try { require(name); } catch (error) { console.log(error.name, error.code); }
        """, "registered true\nregistered\nError ERR_DLOPEN_FAILED\nError ERR_DLOPEN_FAILED\nError MODULE_NOT_FOUND\n", [*TOOLS, NODE])

    def test_parallel_files_share_no_state(self):
        files = []
        for i in range(4):
            files.append(self.root / f"own/case{i}.test.mjs")
            files[-1].write_text(f"""
                import {{test, expect}} from "vitest";
                import {{createRequire}} from "node:module";
                const addon = createRequire(import.meta.url)("./a.node");
                const old = createRequire(import.meta.url)("./old.node");
                test("own state", async () => {{
                    for (let n = 1; n <= 20; n++) expect(addon.environment()[0]).toBe(n);
                    expect(old).toBe("registered");
                    expect(await Promise.all([1, 2, 3].map(n => addon.work(n, 5)))).toEqual([2, 4, 6]);
                    const seen = [];
                    const sum = await new Promise(done => addon.crowd(2, 100, 0, n => seen.push(n), done));
                    expect([sum, seen.length]).toEqual([309900, 200]);
                }});
            """, encoding="utf-8")
        data = json.loads(self.cli(ROOT / "bloodjs", "--test", "--json", *files).stdout)
        self.assertEqual((data["files"], data["passed"], data["failed"]), (4, 4, 0), data)


if __name__ == "__main__":
    unittest.main()
