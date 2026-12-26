"""Static CommonJS names at the standalone BloodJS/ES module boundary."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class CommonJSNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, *args, status=0):
        proc = subprocess.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                              capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        entry = self.write("entry.mjs", source)
        for tool in (NODE, ROOT / "bloodjs", ROOT / "bloodrun"):
            if tool:
                with self.subTest(tool=tool):
                    self.assertEqual(self.cli(tool, entry).stdout, expected)

    def reject(self, source, error):
        entry = self.write("entry.mjs", 'console.log("entry ran");\n' + source)
        for args in ((ROOT / "bloodjs", "--check"), (ROOT / "bloodjs",), (ROOT / "bloodrun",)):
            proc = self.cli(*args, entry, status=1)
            self.assertEqual(proc.stdout, "")
            self.assertIn(error, proc.stderr)
        if NODE:
            proc = self.cli(NODE, entry, status=1)
            self.assertEqual(proc.stdout, "")
            self.assertIn("SyntaxError", proc.stderr)

    def test_package_named_snapshots_and_default_identity(self):
        self.write("node_modules/@demo/lib/package.json",
                   '{"name":"@demo/lib","type":"commonjs","exports":"./index.js"}')
        self.write("node_modules/@demo/lib/index.js", """
            console.log("init");
            exports.n = exports.other = void 0;
            module.exports.n = 3;
            exports["box"] = {value: 1};
            module.exports['bump'] = () => { exports.n++; exports.box.value++; };
            exports.default = "inner";
        """)
        self.write("api.mjs", """
            export {default as api, n as count, bump, box} from "@demo/lib";
            export * as view from "@demo/lib";
        """)
        self.compare("""
            import {api, count, box, bump, view} from "./api.mjs";
            import direct, {n as original, other} from "@demo/lib";
            import * as ns from "@demo/lib";
            console.log(direct === api, ns === view, ns.default === api, direct.default);
            console.log(ns["module.exports"] === api, Object.keys(ns).join());
            bump();
            console.log(count, original, ns.n, api.n, box === api.box, box.value, typeof other);
        """, "init\ntrue true true inner\ntrue box,bump,default,module.exports,n,other\n3 3 3 4 true 2 undefined\n")

    def test_literal_prefix_and_static_names_only(self):
        self.write("values.cjs", """
            console.log("body ran");
            const one = 1, two = 2;
            module.exports = {one, 'alias': two, stop: 3, two};
            const key = "dynamic";
            module.exports[key] = 4;
            const text = "exports.fake = 5";
            // module.exports.comment = 6;
            const other = {exports: {}};
            other.exports.nested = 7;
        """)
        self.compare("""
            import api, {one, alias} from "./values.cjs";
            console.log(one, alias, api.stop, api.two, api.dynamic);
        """, "body ran\n1 2 3 2 4\n")
        for missing in ("stop", "two", "dynamic", "fake", "comment", "nested"):
            with self.subTest(missing=missing):
                self.reject(f'import {{{missing}}} from "./values.cjs";',
                            f"does not export '{missing}'")
        self.reject('export {missing as alias} from "./values.cjs";', "does not export 'missing'")

    def test_member_initializer_ends_detection_and_default_only_reexport(self):
        self.write("member.cjs", """
            const lib = {a: 1}, b = 2;
            module.exports = {a: lib.a, b};
        """)
        self.write("opaque.cjs", 'module.exports = {value: 42};')
        self.write("api.mjs", """
            export * from "./member.cjs";
            export * as opaque from "./opaque.cjs";
        """)
        self.compare("""
            import {a, opaque} from "./api.mjs";
            console.log(a, opaque.default.value, typeof opaque.value);
        """, "1 42 undefined\n")
        self.reject('import {b} from "./api.mjs";', "does not export 'b'")

    def test_opaque_namespace_marker_and_default_are_the_final_exports(self):
        self.write("opaque.cjs", """
            console.log("init");
            exports.default = "inner";
            exports["module.exports"] = 42;
            const key = "dynamic";
            exports[key] = 7;
        """)
        self.write("barrel.mjs", """
            export * as view from "./opaque.cjs";
            export * from "./opaque.cjs";
        """)
        self.compare("""
            import api, * as ns from "./opaque.cjs";
            import * as barrel from "./barrel.mjs";
            console.log(ns === barrel.view, ns.default === api, ns["module.exports"] === api);
            console.log(Object.keys(ns).join(), api.default, api["module.exports"]);
            console.log(Object.keys(barrel).join(), barrel["module.exports"] === api);
            console.log(api.dynamic, typeof ns.dynamic, Object.hasOwn(ns, "dynamic"));
        """, "init\ntrue true true\ndefault,module.exports inner 42\nmodule.exports,view true\n7 undefined false\n")
        self.reject('import {dynamic} from "./opaque.cjs";', "does not export 'dynamic'")
        self.reject('import api from "./barrel.mjs";', "does not export 'default'")

    def test_nullish_defaults_and_named_snapshot_errors(self):
        for value in ("null", "undefined"):
            with self.subTest(value=value):
                self.write("empty.cjs", f'module.exports = {value};')
                self.compare("""
                    import api, * as ns from "./empty.cjs";
                    console.log(api, ns.default === api, ns["module.exports"] === api, Object.keys(ns).join());
                """, f"{value} true true default,module.exports\n")
                self.write("replaced.cjs", f'exports.old = 1; module.exports = {value};')
                # require alone never creates ESM property snapshots.
                self.write("reader.cjs", 'exports.read = () => require("./replaced.cjs");')
                self.compare('import {read} from "./reader.cjs"; console.log(read());', f"{value}\n")
                self.reject('import {missing} from "./replaced.cjs";', "does not export 'missing'")
                for clause in ("api", "* as ns", "{old}"):
                    entry = self.write("entry.mjs", f'import {clause} from "./replaced.cjs"; console.log("ran");')
                    self.cli(ROOT / "bloodjs", "--check", entry)
                    for tool in (NODE, ROOT / "bloodjs", ROOT / "bloodrun"):
                        if tool:
                            with self.subTest(clause=clause, tool=tool):
                                proc = self.cli(tool, entry, status=1)
                                self.assertEqual(proc.stdout, "")
                                self.assertIn("TypeError: Cannot convert undefined or null to object", proc.stderr)

    def test_primitive_replacements_snapshot_only_own_properties(self):
        for value, kind in (("42", "number"), ("false", "boolean"), ('Symbol("s")', "symbol"),
                            ("BigInt(7)", "bigint")):
            with self.subTest(value=value):
                self.write("primitive.cjs", f"exports.old = 1; module.exports = {value};")
                self.compare("""
                    import api, {old} from "./primitive.cjs";
                    import * as ns from "./primitive.cjs";
                    console.log(typeof api, api === ns.default, api === ns["module.exports"]);
                    console.log(Object.keys(ns).join(), typeof old, Object.hasOwn(ns, "old"));
                """, f"{kind} true true\ndefault,module.exports,old undefined true\n")
        self.write("text.cjs", """
            exports.length = 99;
            exports["0"] = "old";
            exports.toString = 1;
            module.exports = "abc";
        """)
        self.compare("""
            import text, * as ns from "./text.cjs";
            console.log(text, ns.length, ns["0"], typeof ns.toString, Object.keys(ns).join());
        """, "abc 3 a undefined 0,default,length,module.exports,toString\n")

    def test_dead_forwarding_never_runs_the_dependency(self):
        self.write("unused.cjs", 'throw new Error("never execute"); exports.unused = 1;')
        self.write("barrel.cjs", """
            if (false) module.exports = require("./unused.cjs");
            exports.live = 2;
        """)
        self.compare("""
            import {live, unused} from "./barrel.cjs";
            console.log(live, typeof unused);
        """, "2 undefined\n")

    def test_replacement_and_own_properties(self):
        self.write("fn.cjs", """
            exports.stale = 1;
            module.exports = function add(a, b) { return a + b; };
            module.exports.fn = module.exports;
            module.exports.value = 42;
        """)
        self.write("obj.cjs", """
            if (false) exports.inherited = 1;
            module.exports = Object.create({inherited: 2});
            module.exports.removed = 1;
            delete module.exports.removed;
        """)
        self.compare("""
            import add, {fn, stale, value} from "./fn.cjs";
            import obj, {inherited, removed} from "./obj.cjs";
            console.log(fn === add, fn(40, 2), value, typeof stale);
            console.log(obj.inherited, typeof inherited, typeof removed);
        """, "true 42 42 undefined\n2 undefined undefined\n")

    def test_star_origins_conflicts_and_explicit_override(self):
        self.write("a.cjs", 'console.log("A"); exports.x = 1; exports.y = 2;')
        self.write("b.cjs", 'console.log("B"); exports.x = 3;')
        self.write("left.mjs", 'export * from "./a.cjs";')
        self.write("right.mjs", 'export {x, y} from "./a.cjs";')
        self.write("same.mjs", 'export * from "./left.mjs"; export * from "./right.mjs";')
        self.write("mixed.mjs", 'export * from "./same.mjs"; export * from "./b.cjs";')
        self.write("fixed.mjs", 'export * from "./mixed.mjs"; export {x} from "./b.cjs";')
        self.compare("""
            import {x, y} from "./same.mjs";
            import * as mixed from "./mixed.mjs";
            import {x as fixed} from "./fixed.mjs";
            console.log(x, y, Object.keys(mixed).join(), typeof mixed.default, fixed);
        """, "A\nB\n1 2 y undefined 3\n")
        self.reject('import {x} from "./mixed.mjs";', "conflicting star exports for 'x'")
        self.reject('import missing from "./same.mjs";', "does not export 'default'")

    def test_transpiler_descriptors_and_unreachable_export_hint(self):
        self.write("source.cjs", 'exports.n = 4;')
        self.write("compiled.cjs", """
            const source = require("./source.cjs");
            Object.defineProperty(exports, "__esModule", {value: true});
            Object.defineProperty(exports, "answer", {enumerable: true, get: function () {
                return source.n;
            }});
            Object.defineProperty(module.exports, "hidden", {value: 7});
            Object.defineProperty(exports, "calculated", {get() { return source.n * 2; }});
            exports.bump = () => source.n++;
            exports.broken = void 0;
            Object.defineProperty(exports, "broken", {get() { throw new Error("getter"); }});
        """)
        self.write("hint.cjs", """
            const api = {foo: 3};
            module.exports = api;
            0 && (module.exports = {foo, absent});
        """)
        self.compare("""
            import api, {answer, hidden, __esModule, bump, broken} from "./compiled.cjs";
            import {foo, absent} from "./hint.cjs";
            bump();
            console.log(answer, api.answer, hidden, __esModule, api.calculated, typeof broken);
            console.log(foo, typeof absent);
        """, "4 5 7 true 10 undefined\n3 undefined\n")
        self.reject('import {calculated} from "./compiled.cjs";', "does not export 'calculated'")

    def test_require_first_and_transitive_forwarding(self):
        self.write("leaf.cjs", 'console.log("leaf"); exports.token = {}; exports.n = 1;')
        self.write("private.cjs", 'exports.privateName = 1;')
        self.write("forward.cjs", """
            require("./private.cjs");
            module.exports = require("./leaf.cjs");
        """)
        self.write("helper.cjs", """
            function __exportStar(src, dest) {
                for (const key of Object.keys(src)) dest[key] = src[key];
            }
            __exportStar(require("./forward.cjs"), exports);
        """)
        self.write("spread.cjs", """
            const extra = 2;
            module.exports = {...require("./helper.cjs"), extra};
        """)
        self.compare("""
            import {token, n, extra} from "./spread.cjs";
            import leaf, {token as direct} from "./leaf.cjs";
            import forwarded, {token as alias} from "./forward.cjs";
            console.log(token === direct, alias === token, forwarded === leaf, n, extra);
        """, "leaf\ntrue true true 1 2\n")
        self.reject('import {privateName} from "./spread.cjs";', "does not export 'privateName'")
        self.write("replaced.cjs", """
            module.exports = require("./leaf.cjs");
            module.exports = require("./private.cjs");
        """)
        self.reject('import {token} from "./replaced.cjs";', "does not export 'token'")

    def test_initializer_errors_are_not_missing_names(self):
        self.write("broken.cjs", 'throw new Error("initializer failed"); exports.n = 1;')
        entry = self.write("entry.mjs", 'import {n} from "./broken.cjs"; console.log(n);')
        self.cli(ROOT / "bloodjs", "--check", entry)
        for tool in (ROOT / "bloodjs", ROOT / "bloodrun"):
            proc = self.cli(tool, entry, status=1)
            self.assertIn("initializer failed", proc.stderr)
            self.assertEqual(proc.stdout, "")

    def test_per_file_isolation_and_failure_propagation(self):
        self.write("state.cjs", 'exports.n = 0; exports.inc = () => ++exports.n;')
        files = [self.write(f"case{i}.test.mjs", """
            import {test, expect} from "vitest";
            import state, {n, inc} from "./state.cjs";
            test("isolated", () => {
                expect(inc()).toBe(1);
                expect(n).toBe(0);
                expect(state.n).toBe(1);
            });
        """) for i in range(2)]
        files.append(self.write("failure.test.mjs", """
            import {test, expect} from "vitest";
            import {inc} from "./state.cjs";
            test("real failure", () => expect(inc()).toBe(2));
        """))
        for options in ((), ("--serial",)):
            proc = self.cli(ROOT / "bloodjs", "--test", "--json", *options, *files, status=1)
            data = json.loads(proc.stdout)
            self.assertEqual((data["engine"], data["files"], data["passed"], data["failed"],
                              data["skipped"]), ("bloodjs", 3, 2, 1, 0), data)
            self.assertEqual(len(data["errors"]), 1, data)
            self.assertIn("real failure", data["errors"][0])


if __name__ == "__main__":
    unittest.main()
