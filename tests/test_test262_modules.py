"""Local controls for the module survey. No upstream JavaScript required."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from .test262 import modules
else:
    from test262 import modules

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"
HELPERS = {
    "sta.js": 'function fail() { throw new Error("assertion failed"); }',
    "assert.js": "function assert(value) { if (!value) fail(); }",
    "extra.js": "const extra = 42;",
    "doneprintHandle.js": """function $DONE(error) {
        print(error ? "Test262:AsyncTestFailure:" + error : "Test262:AsyncTestComplete");
    }""",
}


class ModuleSurvey(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dep = self.root / "dep_FIXTURE.js"
        self.dep.write_text("export let value = 42;")

    def check(self, source, status, phase=None, kind="SyntaxError", flags=(), includes=(), helpers=HELPERS):
        path = self.root / "entry.js"
        path.write_text(source)
        meta = dict(flags=["module", *flags], includes=includes)
        if phase:
            meta["negative"] = dict(phase=phase, type=kind)
        with patch.object(modules.run, "command", wraps=modules.run.command) as command:
            row = modules.measure(BINARY, self.root, helpers, path.name, meta)
            command.assert_called_once()
        self.assertEqual(path.read_text(), source)
        self.assertEqual(row["status"], status, row)
        return row

    def test_graph(self):
        self.dep.write_text("""
            assert(this === undefined && extra === 42);
            assert(globalThis.assert === assert && $262.global === globalThis);
            assert(typeof privateName === 'undefined');
            export let value = 1;
            export function inc() { value++; }
        """)
        (self.root / "sub").mkdir()
        (self.root / "sub/reexport.js").write_text('export * from "../dep_FIXTURE.js";')
        self.check("""
            import { value, inc } from "./sub/reexport.js";
            import * as ns from "./dep_FIXTURE.js";
            const privateName = 5;
            inc();
            assert(ns.value === 2 && value === 2);
            assert(await import("./dep_FIXTURE.js") === ns);
            assert(import.meta.url.endsWith("/entry.js"));
        """, "pass", includes=["extra.js"])
        self.check("assert(this === undefined); await Promise.resolve(1);", "pass")
        self.check("assert(false);", "fail")
        self.check('import "./dep_FIXTURE.js";', "fail")

    def test_lazy_fixture_in_module_tree(self):
        self.check('const ns = await import("./dep_FIXTURE.js"); assert(ns.value === 42);', "pass")
        self.check('const ns = await import("./dep_FIXTURE.js"); assert(ns.value === 9);', "fail")

    def test_cycle_and_strict_scope(self):
        self.dep.write_text('import { get } from "./entry.js"; export const value = get();')
        self.check("""
            import { value } from "./dep_FIXTURE.js";
            export function get() { return 42; }
            assert(value === 42);
            assert((function () { return this; })() === undefined);
        """, "pass")
        self.check("undeclared = 1;", "pass", "runtime", "ReferenceError")

    def test_host(self):
        self.check("""
            const local = 17;
            assert($262.evalScript("this") === globalThis);
            assert($262.evalScript("typeof local") === "undefined");
            $262.evalScript("var published = 42");
            assert($262.global.published === 42);
            assert($262.evalScript("published + 1") === 43);
        """, "pass")
        self.check('$262.evalScript("throw new RangeError()");', "pass", "runtime", "RangeError")

    def test_parse_only(self):
        self.check("let x; let x;", "pass", "parse")
        self.check("let x; let x;", "fail", "parse", "TypeError")
        self.check("let = ;", "pass", "parse")
        self.check("let = ;", "fail", "parse", "TypeError")
        # A parser budget is still distinct from a language early error.
        self.check("(" * 384 + "1" + ")" * 384, "unsupported", "parse")
        row = self.check('import "./missing.js"; throw new SyntaxError();', "fail", "parse")
        self.assertEqual(row["phase"], "parse")
        self.assertIn("missing SyntaxError", row["reason"])

    def test_resolution_only(self):
        self.dep.write_text('throw new SyntaxError(); export const x = 1;')
        source = 'import { absent } from "./dep_FIXTURE.js"; throw new SyntaxError();'
        self.check(source, "pass", "resolution")
        self.check(source, "fail", "resolution", "TypeError")
        self.check(source, "fail", "runtime")
        self.check('import "./dep_FIXTURE.js";', "fail", "resolution")
        self.check('import "./missing.js";', "unsupported", "resolution")
        self.check("let x; let x;", "fail", "resolution")
        self.dep.write_text("let x; let x;")
        self.check('import "./dep_FIXTURE.js";', "unsupported", "resolution")

    def test_ambiguous_stars_and_exact_paths(self):
        (self.root / "a.js").write_text("export const x = 1;")
        (self.root / "b.js").write_text("export const x = 2;")
        self.dep.write_text('export * from "./a.js"; export * from "./b.js";')
        self.check('import {x} from "./dep_FIXTURE.js";', "pass", "resolution")
        self.check('import {absent} from "./a";', "unsupported", "resolution")

    def test_runtime(self):
        self.check("throw new TypeError();", "pass", "runtime", "TypeError")
        self.check("throw new TypeError();", "fail", "runtime", "Error")
        self.check('throw "TypeError: fake";', "fail", "runtime", "TypeError")
        self.check("throw {name:'TypeError'};", "fail", "runtime", "TypeError")
        self.check("throw new SyntaxError();", "pass", "runtime")
        self.check("assert(true);", "fail", "runtime")
        self.check("setTimeout(() => { throw new TypeError(); }, 0);", "fail", "runtime", "TypeError")
        self.check("throw new TypeError();", "unsupported", "runtime", "TypeError",
                   helpers={**HELPERS, "sta.js": "throw new TypeError();"})
        self.dep.write_text("throw new RangeError();")
        self.check('import "./dep_FIXTURE.js";', "pass", "runtime", "RangeError")

    def test_async(self):
        self.check("Promise.resolve().then(() => $DONE());", "pass", flags=["async"])
        for source in ["", "$DONE(new Error());", "$DONE(); $DONE();",
                       "$DONE(); throw new Error();", 'print("Test262:AsyncTestComplete");',
                       'globalThis["*async-state*"]="complete"; console.log("completed");']:
            with self.subTest(source=source):
                self.check(source, "fail", flags=["async"])

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "archive reader requires PyYAML")
    def test_archive_and_comparison(self):
        pin, survey = modules.dependencies()
        archive = self.root / "local.tgz"
        entry = "test/language/entry.js"
        fixture = "test/built-ins/dep_FIXTURE.js"
        data = {"harness/" + name: src for name, src in HELPERS.items()}
        data.update({
            entry: '/*---\nflags: [module]\n---*/\r\nimport "../built-ins/dep_FIXTURE.js";',
            fixture: '/*---\nflags: [module]\n---*/\nassert(true);',
            "test/language/script.js": '/*---\nflags: []\n---*/\nthrow new Error();',
        })
        with tarfile.open(archive, "w:gz") as tar:
            for name, src in data.items():
                info = tarfile.TarInfo(f"test262-{pin.REVISION}/{name}")
                info.size = len(src.encode())
                tar.addfile(info, io.BytesIO(src.encode()))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            modules.unpack(archive, self.root, survey.AREAS)
        before, after = self.root / "before", self.root / "after"
        args = ["modules.py", str(archive), "--report", str(after), "--compare", str(before)]
        with patch.object(pin, "DIGEST", survey.digest(archive)), contextlib.redirect_stdout(io.StringIO()):
            _, cases = modules.unpack(archive, self.root, survey.AREAS)
            self.assertEqual(list(cases), [entry])
            self.assertEqual((self.root / entry).read_bytes(), data[entry].encode())
            with patch.object(sys, "argv", args[:3] + [str(before)]):
                self.assertEqual(modules.main(), 0)
            report = json.loads(before.read_bytes())
            self.assertEqual(report["counts"], {"pass": 1})
            report["results"][entry]["status"] = "fail"
            before.write_text(json.dumps(report))
            with patch.object(sys, "argv", args), patch.object(modules.run, "command", wraps=modules.run.command) as cmd:
                self.assertEqual(modules.main(), 0)
                cmd.assert_called_once()
                self.assertEqual(json.loads(after.read_bytes())["new_passes"], [entry])
                report["results"].clear()
                before.write_text(json.dumps(report))
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    modules.main()
                cmd.assert_called_once()
