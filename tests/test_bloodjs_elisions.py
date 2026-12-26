"""Sparse array literals retain holes through execution and bundling."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class Elisions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "array.test.mjs"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.entry.parent,
                              env={"HOME": str(self.entry.parent), "PATH": ""},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def test_literal_assignment_iteration_and_emission(self):
        self.entry.write_text("""
            let x, y;
            [x,,y,] = [1,2,3];
            const a = [,undefined,,4,,];
            console.log([].length, [,].length, [,,].length, [1,].length, [1,,].length, x, y);
            console.log(a.length, 0 in a, 1 in a, Object.keys(a).join(","));
            console.log(Object.keys({...a}).join(","), Object.keys([...a]).join(","));
            console.log(Object.keys(a.map(v => v)).join(","), Object.keys([,...a,,]).join(","));
        """)
        expected = "0 1 2 1 2 1 3\n5 false true 1,3\n1,3 0,1,2,3,4\n1,3 1,2,3,4,5\n"
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool, self.entry), expected)
        bundle = self.entry.with_name("bundle.mjs")
        self.cli("bloodpack", self.entry, "-o", bundle)
        if node := shutil.which("node"):
            for path in (self.entry, bundle):
                self.assertEqual(self.cli(node, path), expected)

    def test_holes_are_not_arguments(self):
        for source in ("console.log(,1)", "new Array(1,,2)", "let x; [x,,42] = [1,2,3]"):
            self.entry.write_text(source)
            for tool in ("bloodjs", "bloodrun", "bloodpack"):
                self.cli(tool, self.entry, status=1)

    def test_named_fields_and_methods_do_not_fill_holes(self):
        self.entry.write_text("""
            const a = [, 1];
            const key = Symbol("id");
            a.label = "sparse";
            a[key] = 9;
            a.map = function(n) { return this.length + n; };
            const copy = {...a};
            console.log(a.length, 0 in a, "label" in a, key in a, a.map(4), a["map"](5));
            console.log(Object.keys(a).join(","), copy.label, copy[key], 0 in copy);
        """)
        for tool in ["bloodjs", "bloodrun"] + ([shutil.which("node")] if shutil.which("node") else []):
            self.assertEqual(self.cli(tool, self.entry), "2 false true true 6 7\n1,label,map sparse 9 false\n")

    def test_async_hole_failure_and_repair(self):
        source = """
            import {test, expect} from "vitest";
            test("sparse", async () => {
                const a = [,await Promise.resolve(7),,];
                expect(a.length).toBe(3);
                expect(a[1]).toBe(7);
                expect(a).not.toStrictEqual([undefined,7,undefined]);
                expect(2 in a).toBe(EXPECTED);
            });
        """
        for status, value in [(0, "false"), (1, "true"), (0, "false")]:
            self.entry.write_text(source.replace("EXPECTED", value))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                data = json.loads(self.cli(tool, flag, "--vitest-cases", self.entry, status=status))
                result = data["summary"]
                self.assertEqual([result[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", 1-status, status, 0])
