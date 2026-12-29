"""Supply real host facilities without changing the source under test."""
from pathlib import Path
import tempfile
import unittest

if __package__:
    from .test262 import run
else:
    from test262 import run

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class ScriptHosts(unittest.TestCase):
    def test_detach_uses_original_intrinsic(self):
        helper = "function detach(buffer) { return $262.detachArrayBuffer(buffer); }"
        source = """
          const buf = new ArrayBuffer(16);
          const view = new Uint8Array(buf);
          ArrayBuffer.prototype.transfer = () => { throw Error("changed"); };
          if (detach(buf) !== null || detach(buf) !== null || !buf.detached || view.length !== 0) throw Error("still attached");
        """
        case = dict(flags=[], area="host", negative=None, includes=["detachArrayBuffer.js"], source=source)
        data = dict(harness=[], cases={"detach.js":case}, includes={"detachArrayBuffer.js":helper})
        with tempfile.TemporaryDirectory() as tmp:
            for item in run.script_cases(data):
                self.assertEqual(run.evaluate(BINARY, Path(tmp), item), ("pass", ""))

    def test_detach_host_must_work_before_any_assertion_runs(self):
        for replacement in ("undefined", "function () {}"):
            code = f"ArrayBuffer.prototype.transfer = {replacement};\n" + run.DETACH_HOST
            with tempfile.TemporaryDirectory() as tmp:
                result = run.candidate(BINARY, Path(tmp), code, None, "")
                self.assertEqual(result[0], "fail", result)
                self.assertEqual(run.oracle(code, [])["negative"], {"phase": "runtime", "type": "Error"})

    def test_sibling_fixtures_are_isolated_by_directory(self):
        helper = 'function $DONE(e) { print(e ? "failed" : "Test262:AsyncTestComplete"); }'
        source = 'import("./dep_FIXTURE.js").then(ns => $DONE(ns.x !== 42), $DONE);'
        fixtures = {"test/a": {"dep_FIXTURE.js": b"export const x = 42;"},
                    "test/b": {"dep_FIXTURE.js": b"export const x = 3;"}}
        case = dict(flags=["async"], area="host", negative=None, includes=[], source=source)
        for folder, expected in (("a", "pass"), ("b", "fail"), ("c", "fail")):
            path = f"test/{folder}/example.js"
            data = dict(harness=[], cases={path: case}, includes={"doneprintHandle.js": helper})
            for item in run.script_cases(data):
                with self.subTest(case=item[0]), tempfile.TemporaryDirectory() as tmp:
                    directory = Path(tmp)
                    modules = run.stage_fixtures(directory, path, fixtures)
                    status, reason = run.candidate(BINARY, directory, item[5], None, "", is_async=True)
                    self.assertEqual(status, expected, reason)
                    if expected == "pass":
                        self.assertEqual(run.evaluate(BINARY, directory, item, fixtures=modules), ("pass", ""))

    def test_only_sibling_names_are_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("../escape_FIXTURE.js", "dir/file_FIXTURE.js", "case.js"):
                with self.assertRaises(ValueError):
                    run.stage_fixtures(Path(tmp), "test/entry.js", {"test": {name: b""}})
