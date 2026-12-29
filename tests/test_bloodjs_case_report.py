"""Per-file Vitest identities for differential tests, including duplicate names."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class CaseReport(unittest.TestCase):
    def test_title_boundaries_duplicate_names_and_repair(self):
        with TemporaryDirectory() as tmp:
            source = """
                import {test, it, describe, expect} from "vitest";
                test.skip("single");
                describe("outer > part", () => {
                    test("same", () => expect(1).toBe(1));
                    test("same", () => expect(2).toBe(EXPECTED));
                    describe.skip("group", () => {
                        it("nested", () => { throw Error("not called") });
                    });
                    test.todo("later");
                    test.each([1, 2])("n=%i", n => expect(n).toBe(n));
                });
            """
            names = ["left.test.ts", "right.test.ts"]
            for filename in names:
                Path(tmp, filename).write_text(source.replace("EXPECTED", "2"))
            for status, value in [(0, "2"), (1, "3"), (0, "2")]:
                Path(tmp, names[1]).write_text(source.replace("EXPECTED", value))
                for tool, mode in [("bloodjs", "--test"), ("bloodtest", "--blood")]:
                    for flags in ([], ["--serial"]):
                        args = [ROOT / tool, mode, "--vitest-cases", *flags, *names]
                        proc = subprocess.run(args, cwd=tmp, capture_output=True, text=True,
                                              timeout=15, env={"PATH": "", "HOME": tmp})
                        self.assertEqual(proc.returncode, status, proc)
                        result = json.loads(proc.stdout)
                        summary = result["summary"]
                        self.assertEqual([summary[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                         ["bloodjs", 2, 8-status, status, 6])
                        self.assertEqual([Path(f["file"]).name for f in result["reports"]], names)
                        for i, file in enumerate(result["reports"]):
                            self.assertEqual([(t["titles"], t["status"]) for t in file["tests"]], [
                                (["single"], "skipped"),
                                (["outer > part", "same"], "passed"),
                                (["outer > part", "same"], "failed" if i and status else "passed"),
                                (["outer > part", "group", "nested"], "skipped"),
                                (["outer > part", "later"], "skipped"),
                                (["outer > part", "n=1"], "passed"),
                                (["outer > part", "n=2"], "passed"),
                            ])

    def test_installed_vitest_major_controls_string_attribute_titles(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "node_modules" / "vitest" / "package.json"
            manifest.parent.mkdir(parents=True)
            test = root / "nested" / "case.test.ts"
            test.parent.mkdir()
            test.write_text("""
                import {test} from "vitest";
                test.each([{x:"a'b"}, {x:"z".repeat(45)}])("value $x", () => {});
            """)
            for version, expected in [
                ("3.2.4", ["value 'a\\'b'", "value '" + "z"*37 + "…'"]),
                ("4.1.12", ["value 'a\\'b'", "value '" + "z"*37 + "…'"]),
                ("5.1.2", ["value a'b", "value " + "z"*39 + "…"]),
            ]:
                manifest.write_text(json.dumps({"name":"vitest", "version":version}))
                for tool, mode in [("bloodjs","--test"), ("bloodtest","--blood")]:
                    proc = subprocess.run([ROOT/tool, mode, "--vitest-cases", test], cwd=root,
                                          text=True, capture_output=True, timeout=15, check=True)
                    cases = json.loads(proc.stdout)["reports"][0]["tests"]
                    self.assertEqual([case["titles"][-1] for case in cases], expected)

    def test_hook_failure_marks_blocked_descendants(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "blocked.test.ts")
            path.write_text("""
                import {test, beforeAll} from "vitest";
                beforeAll(() => { throw Error("setup") });
                test("blocked", () => {});
            """)
            proc = subprocess.run([ROOT / "bloodjs", "--test", "--vitest-cases", path],
                                  cwd=tmp, text=True, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 1, proc)
            result = json.loads(proc.stdout)
            self.assertEqual(result["summary"]["failed"], 1)
            self.assertEqual(result["reports"][0]["tests"], [{"titles":["blocked"],"status":"skipped"}])
