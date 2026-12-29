"""Standalone module parsing, linking and initialization regressions."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class ModuleBindings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "setup.js").write_text("")

    def check(self, source, phase="runtime", error=""):
        (self.root / "entry.js").write_text(source)
        mode = "run" if phase == "runtime" else phase
        result = subprocess.run([BINARY, "--test262-module", mode, "entry.js", "setup.js"],
                                cwd=self.root, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.stderr, "")
        row = json.loads(result.stdout)
        self.assertEqual((result.returncode, row["ok"], row["phase"], row["exception"]),
                         (int(bool(error)), not error, phase, error), row)

    def test_attributes_and_namespace_writes(self):
        (self.root / "source.js").write_text("export let value = 7;")
        (self.root / "data.json").write_text('{"value":7}')
        self.check("""
            import * as ns from "./source.js"
            with {};
            import data from "./data.json" with { "type": "json", };
            if (ns.value !== data.value) throw Error("load");
            ns.value = 8;
        """, "runtime", "TypeError")
        self.check(r'''import "./source.js" with { type: "json", "typ\u0065": "" };''',
                   "parse", "SyntaxError")
        self.check('import "./source.js" with { type: json };', "parse", "SyntaxError")

    def test_script_namespace_writes(self):
        (self.root / "source.js").write_text("export let value = 7;")
        for directive, expected in [("", "ignored 7"), ('"use strict";', "TypeError 7")]:
            (self.root / "script.js").write_text(directive + """
                import("./source.js").then(ns => {
                    let result = "ignored";
                    try { ns.value = 8; } catch (e) { result = e.name; }
                    console.log(result, ns.value);
                });
            """)
            proc = subprocess.run([BINARY, "script.js"], cwd=self.root, capture_output=True,
                                  text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), expected)

    def test_source_phase_resolves_before_execution(self):
        (self.root / "source.js").write_text('throw Error("must not execute");')
        for name in ("source", "from", "mod"):
            with self.subTest(name=name):
                self.check(f'import source {name} from "./source.js";', "resolution", "SyntaxError")
        (self.root / "source.js").write_text("export default 5;")
        self.check('import source from "./source.js"; if (source !== 5) throw Error("default");')

    def test_invalid_module_names(self):
        for source in [
            'import { eval } from "./source.js";',
            'let x; export { x as z, x as z };',
            'export { missing };',
            r'import * \u0061s ns from "./source.js";',
            'import { x, y as x } from "./source.js";',
            r'export { x as "\uD800" } from "./source.js";',
            r'import { "\uDC00" as y } from "./source.js";',
            'export {} false;',
        ]:
            with self.subTest(source=source):
                self.check(source, "parse", "SyntaxError")

    def test_missing_and_circular_reexports(self):
        (self.root / "source.js").write_text('throw Error("must not run"); export const x = 1;')
        self.check('import { missing } from "./source.js";', "resolution", "SyntaxError")
        self.check('export { x } from "./entry.js";', "resolution", "SyntaxError")

    def test_import_initialization(self):
        (self.root / "bridge.js").write_text('export { value as alias } from "./entry.js";')
        self.check("""
            import { alias } from "./bridge.js";
            import fn from "./entry.js";
            let caught = false;
            try { typeof alias; } catch (e) { caught = e instanceof ReferenceError; }
            if (!caught || fn.name !== "default" || fn() !== 3) throw Error("hoisting");
            export default function () { return 3; }
            export let value = 7;
            if (alias !== 7) throw Error("binding");
        """)
        self.check('import { value as x } from "./entry.js"; x; export let value;',
                   "runtime", "ReferenceError")
