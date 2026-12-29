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

    def test_import_type_identity(self):
        (self.root / "data.json").write_bytes(b'{"n":1}')
        (self.root / "bridge.js").write_text("""
            export { default as bytes } from "./data.json" with {type:"bytes"};
            export * as text from "./data.json" with {type:"text"};
        """)
        self.check(r"""
            import * as json from "./data.json" with {type:"json"};
            import * as text from "./data.json" with {t\u0079pe:"text"};
            import * as bytes from "./data.json" with {type:"bytes"};
            import { bytes as alias, text as other } from "./bridge.js";
            import sourceText from "./entry.js" with {type:"text"};
            if (!sourceText.includes("sourceText") || json.default.n !== 1 ||
                text.default !== '{"n":1}' || bytes.default[2] !== 110 ||
                alias !== bytes.default || text !== other) throw Error("static identity");
            const path = "./data.json";
            const a = await import(path, {with:{type:"text"}});
            const b = await import(path, {with:{type:"bytes"}});
            const c = await import(path, {with:{type:"json"}});
            if (a !== text || b !== bytes || c !== json) throw Error("dynamic identity");
        """)

    def test_binary_and_dynamic_data(self):
        (self.root / "binary.bin").write_bytes(b'\x00\xff\x80')
        (self.root / "code.js").write_text('throw Error("executed");')
        self.check("""
            const a = await import("./binary.bin", {with:{type:"bytes"}});
            const b = await import("././binary.bin", {with:{type:"bytes"}});
            const bytes = a.default;
            if (a !== b || !(bytes instanceof Uint8Array) || bytes.length !== 3 ||
                bytes[0] !== 0 || bytes[1] !== 255 || bytes[2] !== 128 ||
                !bytes.buffer.immutable) throw Error("binary");
            const text = await import("./code.js", {with:{type:"text"}});
            if (text.default !== 'throw Error("executed");') throw Error("text");
        """)

    def test_data_requests_are_exact_and_do_not_execute(self):
        (self.root / "file.js").write_text('throw Error("executed");')
        (self.root / "fake.json").symlink_to("file.js")
        for source in ['import "./file" with {type:"text"};',
                       'import "./file.js?raw" with {type:"bytes"};',
                       'import "./fake.json" with {type:"json"};']:
            with self.subTest(source=source):
                (self.root / "entry.js").write_text('console.log("ran");' + source)
                proc = subprocess.run([BINARY, "entry.js"], cwd=self.root, capture_output=True,
                                      text=True, timeout=10)
                self.assertEqual((proc.returncode, proc.stdout), (1, ""), proc)
                self.assertNotIn("executed", proc.stderr)
        self.check("""
            const rejected = await import("./fake.json", {with:{type:"json"}})
                .catch(e => e instanceof TypeError);
            if (!rejected) throw Error("wrong rejection");
        """)

    def test_earlier_missing_export_precedes_host_attribute_error(self):
        (self.root / "cycle.js").write_text('import { missing } from "./cycle.js";')
        self.check("""
            import "./cycle.js";
            import "./cycle.js" with { unknown: "x" };
        """, "resolution", "SyntaxError")

    def test_dynamic_resolution_precedes_linking_a_closed_cycle(self):
        (self.root / "cycle.mjs").write_text('import { missing } from "./cycle.mjs";')
        (self.root / "entry.mjs").write_text("""
            import("./outer.mjs").then(() => console.log("loaded"),
                                       e => console.log(e instanceof SyntaxError, e.name));
        """)
        for tail, expected in [
            ('import "./absent.mjs";', "false Error\n"),
            ("", "true SyntaxError\n"),
            ('import "./cycle.mjs" with {unknown:"x"};', "true SyntaxError\n"),
        ]:
            with self.subTest(tail=tail):
                (self.root / "outer.mjs").write_text('import "./cycle.mjs";' + tail)
                r = subprocess.run([BINARY, "entry.mjs"], cwd=self.root, capture_output=True,
                                   text=True, timeout=10)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, expected, ""))

    def test_erased_imports_still_reject_unknown_attributes(self):
        for clause in ["import type { Foo }", "export type { Foo }", "export type *"]:
            with self.subTest(clause=clause):
                (self.root / "entry.ts").write_text(
                    clause + ' from "./types.js" with {unknown:"x"};')
                proc = subprocess.run([BINARY, "--check", "entry.ts"], cwd=self.root,
                                      capture_output=True, text=True, timeout=10)
                self.assertEqual(proc.returncode, 1, proc)
                self.assertIn("unsupported import attributes", proc.stderr.lower())

    def test_attribute_errors_by_phase(self):
        (self.root / "bad.json").write_text('{"n":}')
        (self.root / "code.js").write_text('throw Error("executed");')
        for clause in ['type: 0', 'type: "text" type: "bytes"', 'type "text"',
                       '"type": "bytes", t\\u0079pe: "text"', '...attrs', 'type: `text`']:
            with self.subTest(clause=clause):
                self.check(f'export * from "./code.js" with {{ {clause} }};', "parse", "SyntaxError")
        self.check('import "./bad.json" with {type:"json"};', "resolution", "SyntaxError")
        self.check('import {x} from "./code.js" with {type:"text"};', "resolution", "SyntaxError")
        for attrs in ['other:"", type:"text"', 'type:"bytes", other:""', 'type:"unknown"']:
            source = f'import "./code.js" with {{ {attrs} }};'
            self.check(source, "parse")
            (self.root / "entry.js").write_text(source)
            proc = subprocess.run([BINARY, "--test262-module", "resolution", "entry.js", "setup.js"],
                                  cwd=self.root, capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 1)
            row = json.loads(proc.stdout)
            self.assertEqual((row["phase"], row["exception"]), ("resolution", ""))
            self.assertIn("unsupported import attributes", row["reason"])
        self.check("""
            const invalid = await import("./code.js", {with:{other:"", type:"text"}})
                .catch(e => e instanceof TypeError);
            const broken = await import("./bad.json", {with:{type:"json"}})
                .catch(e => e instanceof SyntaxError);
            if (invalid !== true || broken !== true) throw Error("rejection");
        """)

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
