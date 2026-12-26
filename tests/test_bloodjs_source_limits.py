"""Standalone module graph diagnostics and generated-data controls."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
MIB = 1024 * 1024
ENTRY = "limits.test.mjs"
TEST = """import test from "node:test";
import assert from "node:assert/strict";
test("loaded", () => assert.equal(6 * 7, 42));
"""


class SourceLimits(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.entry = self.directory / ENTRY

    def execute(self, binary, *args, error=""):
        result = subprocess.run(
            [binary, *args, ENTRY], cwd=self.directory, capture_output=True, text=True,
            env={"PATH": "", "HOME": str(self.directory), "BLOODTEST_NO_CACHE": "1"}, timeout=30,
        )
        self.assertEqual(result.returncode, int(bool(error)), result)
        if error:
            self.assertIn(error, result.stdout + result.stderr, result)
        return result

    def check_cli(self, error="", reason="", *, large=False):
        for binary, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
            with self.subTest(binary=binary, error=error, reason=reason, large=large):
                args = ["--json", "--large"] if large else ["--json"]
                result = self.execute(ROOT / binary, mode, *args, error=error)
                report = json.loads(result.stdout)
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, int(not error), int(bool(error)), 0], result)
                self.assertEqual(len(report["errors"]), int(bool(error)), result)
                if reason:
                    self.assertIn(f"[reason={reason}]", report["errors"][0])
                    self.assertNotIn("fixture-sentinel", result.stdout + result.stderr)

    def test_depth_and_module_count(self):
        self.entry.write_text('import "./0.mjs";\n' + TEST)
        for i in range(64):
            source = f'import "./{i + 1}.mjs";' if i < 63 else "export {};"
            (self.directory / f"{i}.mjs").write_text(source)
        for large in (False, True):
            self.check_cli("Module graph too large at", "depth limit=64", large=large)
        (self.directory / "62.mjs").write_text("export {};")
        self.check_cli()
        for i in range(513):
            (self.directory / f"{i}.mjs").write_text("export {};")
        imports = "".join(f'import "./{i}.mjs";\n' for i in range(513))
        self.entry.write_text(imports + TEST)
        self.check_cli("Module graph too large at", "modules limit=512")
        self.entry.write_text('import "./0.mjs";\n' + TEST)
        self.check_cli()

    def test_wide_large_graph_counts_the_entry_and_deduplicates(self):
        for i in range(8192):
            (self.directory / f"part{i}.mjs").write_text("export {};")
        imports = "".join(f'import "./part{i}.mjs";\n' for i in range(8191))
        self.entry.write_text(imports + 'import "./part0.mjs";\n' + TEST)
        self.check_cli(large=True)
        self.entry.write_text(imports + 'import "./part8191.mjs";\n' + TEST)
        self.check_cli("Module graph too large", "modules limit=8192", large=True)

    def test_graph_bytes_charge_each_dependency_once(self):
        for large, count in [(False, 4), (True, 32)]:
            # Exercise each profile at exactly its cap and one byte over.
            limit = count * 2 * MIB
            imports = "".join(f'import "./{i}.mjs";\n' for i in range(count))
            self.entry.write_text(imports + imports + TEST)
            for i in range(count):
                path = self.directory / f"{i}.mjs"
                size = 2 * MIB - (self.entry.stat().st_size if i == count - 1 else 0)
                path.write_text("//" + "A" * (size - 2))
            self.check_cli(large=large)
            with path.open("a") as out:
                out.write(" ")
            self.check_cli("Module graph too large at", f"graph-bytes limit={limit}", large=large)
            if not large:
                self.check_cli(large=True)
            path.write_text("export {};")
            self.check_cli(large=large)

    def test_large_source_is_still_bounded(self):
        self.entry.write_text('import "./table.js";\n' + TEST)
        path = self.directory / "table.js"
        path.write_text("//" + "x" * (12 * MIB - 2))
        self.check_cli(large=True)
        with path.open("a") as out:
            out.write("!")
        self.check_cli("12 MiB maximum per source", "source-bytes limit=12582912", large=True)

    def test_graph_nodes_and_per_source_parse_bound(self):
        self.entry.write_text("".join(f'import "./{i}.mjs";\n' for i in range(3)) + TEST)
        for i in range(3):
            path = self.directory / f"{i}.mjs"
            path.write_text("export default [" + "0," * 170000 + "1];")
        self.check_cli("Program too large", "graph-nodes limit=500000")
        self.entry.write_text('import "./2.mjs";\n' + TEST)
        path.write_text("export default [" + "0," * 250000 + "1];")
        self.check_cli("Program too complex")
        path.write_text("export default [" + "0," * 2000000 + "1];")
        self.check_cli("Program too complex", large=True)
        path.write_text("export default [1];")
        self.check_cli()

    def test_unreadable_and_invalid_utf8(self):
        missing = self.execute(ROOT / "bloodjs", "--test", "--json", error="Cannot read")
        self.assertIn("[reason=read]", missing.stdout)
        self.entry.write_bytes(b"// fixture-sentinel\xff")
        self.check_cli("Invalid UTF-8 in", "utf8")
        self.entry.write_text(TEST)
        self.check_cli()

    def generated_table(self, size, *, large=False):
        self.entry.write_text("""
            import test from "node:test";
            import assert from "node:assert/strict";
            import { data } from "./lookup.mjs";
            test("generated lookup", () => {
                assert.equal(data.length, 1024);
                assert.equal(data[1023].slice(-4), "tail", "wrong table suffix");
            });
        """)
        table = self.directory / "lookup.mjs"
        row = '"fixture-sentinel' + "ABCDEF0123456789" * ((size // 1024 - 32) // 16) + '",\n'
        prefix = "export const data = [\n" + row * 1023 + '"'
        suffix = '"];\n'
        padding = "A" * (size - len(prefix) - len(suffix) - 4)
        for value in ("tail", "fail", "tail"):
            table.write_text(prefix + padding + value + suffix)
            self.assertEqual(table.stat().st_size, size)
            error = "wrong table suffix" if value == "fail" else ""
            self.execute(NODE, "--test", error=error)
            self.check_cli(error, large=large)
        return table

    def test_source_boundary_fault_and_repair(self):
        table = self.generated_table(2 * MIB)
        with table.open("a") as out:
            out.write(" ")
        self.check_cli("2 MiB maximum per source", "source-bytes limit=2097152")
        table.write_bytes(table.read_bytes()[:-1])
        self.check_cli()

    @unittest.skipUnless(NODE, "Node required for generated table comparison")
    def test_sparse_table_in_large_profile(self):
        self.generated_table(3 * MIB, large=True)

    def test_nested_commonjs_source_budget(self):
        self.entry.write_text('import data from "./data.cjs";\n' + TEST)
        child = self.directory / "data.cjs"
        child.write_text('module.exports = "' + ("x" * (2*MIB)) + '";')
        self.check_cli("2 MiB maximum per source", "source-bytes limit=2097152")
        self.check_cli(large=True)
        child.write_text('//' + ('x,' * (2 * MIB + 1)))
        self.check_cli("source-density", large=True)
