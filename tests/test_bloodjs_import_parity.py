"""Standalone ImportCall behavior, compared with Node in isolated projects."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"
NODE = shutil.which("node")


class ImportParity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()

    def write(self, name, source):
        file = self.root / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(source, encoding="utf-8")

    def execute(self, binary, *args):
        return subprocess.run([binary, *args], cwd=self.root, text=True, timeout=15,
                              capture_output=True, env={"PATH": "", "HOME": str(self.root)})

    def compare(self, source, expected, entry="entry.js"):
        self.write(entry, source)
        for binary in (NODE, BLOODJS):
            with self.subTest(binary=binary):
                result = self.execute(binary, entry)
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stdout.splitlines(), expected, result)

    def test_source_phase_rejects_without_evaluating_javascript(self):
        self.write("source.mjs", 'console.log("unexpected"); export const n = 1;')
        self.write("entry.mjs", """
            async function load() {
                const marker = {};
                const events = [];
                const specifier = {toString() { events.push("string"); throw marker; }};
                function options() { events.push("options"); return {}; }
                try { await import.source(await specifier, options()); }
                catch (e) { console.log(e === marker, events.join()); }
                try { await import.source("./source.mjs"); }
                catch (e) { console.log(e instanceof SyntaxError); }
                try { await import.source("./missing.mjs"); }
                catch (e) { console.log(e.code); }
            }
            load();
        """)
        binaries = [BLOODJS]
        if NODE and not self.execute(NODE, "--check", "entry.mjs").returncode:
            binaries.append(NODE)
        for binary in binaries:
            with self.subTest(binary=binary):
                result = self.execute(binary, "entry.mjs")
                self.assertEqual(result.returncode, 0, result)
                self.assertEqual(result.stdout.splitlines(),
                                 ["true options,string", "true", "ERR_MODULE_NOT_FOUND"], result)

    def test_deferred_evaluation_and_live_bindings(self):
        self.write("state.mjs", """
            console.log("evaluated");
            export let count = 0;
            export function increment() { ++count; }
        """)
        self.write("entry.mjs", """
            async function load() {
                const first = await import.defer("./state.mjs");
                const second = await import.defer("./state.mjs");
                console.log(first === second, first.then === undefined);
                console.log(Object.keys(first).join());
                first.increment();
                const normal = await import("./state.mjs");
                console.log(first !== normal, normal.count, second.count);
                normal.increment();
                console.log(first.count);
            }
            load();
        """)
        result = self.execute(BLOODJS, "entry.mjs")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), [
            "true true", "evaluated", "count,increment", "true 1 1", "2",
        ], result)

    def test_computed_import_preserves_unrelated_deferred_initialization(self):
        self.write("held.mjs", 'globalThis.loaded = true; console.log("held"); export const n = 4;')
        self.write("hot.mjs", "export const n = 2;")
        self.write("entry.mjs", """
            import defer * as lazy from "./held.mjs";
            const spec = "./hot.mjs";
            console.log("entry", globalThis.loaded === true);
            import(spec).then(m => {
                console.log("import", m.n, globalThis.loaded === true);
                console.log("read", lazy.n, lazy.n, globalThis.loaded === true);
            });
        """)
        result = self.execute(BLOODJS, "entry.mjs")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), [
            "entry false", "import 2 false", "held", "read 4 4 true",
        ], result)

    def test_static_deferred_graph(self):
        self.write("shared.mjs", 'console.log("shared"); export const base = 41;')
        self.write("dep.mjs", """
            import {base} from "./shared.mjs";
            console.log("dep");
            export let n = base;
            export function next() { n++; }
        """)
        self.write("entry.mjs", """
            import defer * as a from "./dep.mjs";
            import {base} from "./shared.mjs";
            import defer * as b from "./dep.mjs";
            console.log("linked", base, a === b, a.then, a[Symbol.toStringTag]);
            console.log(b.n);
            a.next();
            console.log(b.n, Object.keys(a).join());
            import("./dep.mjs").then(ordinary => console.log(ordinary !== a, ordinary.n));
        """)
        result = self.execute(BLOODJS, "entry.mjs")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), [
            "shared", "linked 41 true undefined Deferred Module", "dep", "41", "42 n,next", "true 42",
        ], result)

    def test_deferred_namespace_descriptor_and_inheritance(self):
        self.write("value.mjs", 'console.log("once"); export const n = 7;')
        self.write("entry.mjs", """
            import defer * as ns from "./value.mjs";
            const proto = Object.create(ns);
            const tag = Object.getOwnPropertyDescriptor(ns, Symbol.toStringTag);
            console.log(tag.value, tag.writable, Object.hasOwn(ns, Symbol.toStringTag));
            console.log("then" in proto, Object.isExtensible(ns), Reflect.set(ns, "n", 4));
            console.log("n" in proto, proto.n);
            console.log(Reflect.defineProperty(ns, "n", {value: 7}),
                        Reflect.defineProperty(ns, "n", {value: 5}));
            console.log(Reflect.deleteProperty(ns, "n"), Reflect.deleteProperty(ns, "unknown"));
        """)
        result = self.execute(BLOODJS, "entry.mjs")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), [
            "Deferred Module false true", "false false false", "once",
            "true 7", "true false", "false true",
        ], result)

    def test_static_deferred_failure_and_namespace_delete(self):
        self.write("throw.mjs", 'console.log("entered"); throw Error("seen"); export let value;')
        self.write("entry.mjs", """
            import defer * as ns from "./throw.mjs";
            console.log("before");
            let first;
            try { delete ns.absent; } catch (e) { first = e; console.log(e.message); }
            try { ns.value; } catch (e) { console.log(first === e); }
        """)
        result = self.execute(BLOODJS, "entry.mjs")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), ["before", "entered", "seen", "true"], result)

    def test_deferred_throw_is_cached(self):
        self.write("throws.mjs", 'console.log("once"); throw Error("failed"); export const a = 1;')
        self.write("entry.mjs", """
            import.defer("./throws.mjs").then(ns => {
                console.log("linked");
                let first;
                try { ns.a; } catch (e) { first = e; console.log(e.message); }
                try { ns.a; } catch (e) { console.log(e === first); }
            });
        """)
        result = self.execute(BLOODJS, "entry.mjs")
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout.splitlines(), ["linked", "once", "failed", "true"], result)

    def test_lazy_nested_and_shared(self):
        self.write("sub/state.mjs", """
            console.log("loaded");
            export let n = 1;
            export function inc() { ++n; }
            export const next = () => import("./next.mjs");
        """)
        self.write("sub/next.mjs", "export default 42;")
        self.write("broken.mjs", "throw Error('unused');")
        self.compare("""
            if (false) import("./broken.mjs");
            const load = name => import("./sub/" + name);
            const first = import("./sub/state.mjs");
            Promise.resolve().then(() => console.log("microtask"));
            console.log("sync");
            Promise.all([first, load("state.mjs")]).then(async ([a, b]) => {
                a.inc();
                console.log(a === b, b.n);
                console.log((await b.next()).default);
            });
        """, ["sync", "microtask", "loaded", "true 2", "42"])

    def test_static_identity_and_top_level_await(self):
        self.write("shared.mjs", 'console.log("once"); export const n = 7;')
        self.compare("""
            import * as shared from "./shared.mjs";
            const name = "./shared.mjs";
            const a = await import(name);
            const b = await import("./shared.mjs");
            console.log(a === shared, b === a, b.n);
        """, ["once", "true true 7"], "entry.mjs")

    def test_conversion_order_and_rejection_identity(self):
        self.compare("""
            const reason = {};
            function abrupt() { throw reason; }
            try { import(abrupt()); } catch (e) { console.log("sync", e === reason); }
            const promise = import({ [Symbol.toPrimitive](hint) { console.log(hint); throw reason; } });
            console.log(promise instanceof Promise);
            promise.catch(e => console.log("caught", e === reason));
            import(Symbol()).catch(e => console.log(e instanceof TypeError));
            import({toString() { throw reason; }}).catch(e => console.log(e === reason));
            console.log("end");
        """, ["sync true", "string", "true", "end", "caught true", "true", "true"])

    def test_options_and_suspension(self):
        self.write("ok.mjs", "export const x = 9;")
        self.compare("""
            const spec = { toString() { console.log("convert"); return "./ok.mjs"; } };
            function options() { console.log("options"); return {get with() { throw 17; }}; }
            import(spec, options(),).catch(e => console.log(e));
            import("./ok.mjs", null).catch(e => console.log(e instanceof TypeError));
            async function load() {
                const ns = await import(await Promise.resolve("./ok.mjs"), await Promise.resolve({}));
                console.log(ns.x);
            }
            load();
        """, ["options", "convert", "17", "true", "9"])

    def test_missing_and_failed_modules(self):
        self.write("fail.mjs", 'console.log("ran"); throw new Error("failed");')
        self.compare("""
            async function run() {
                try { await import("./missing.mjs"); } catch (e) { console.log(e.code); }
                let first;
                try { await import("./fail.mjs"); } catch (e) { first = e; }
                try { await import("./fail.mjs"); } catch (e) { console.log(first === e, e.message); }
            }
            run();
        """, ["ERR_MODULE_NOT_FOUND", "ran", "true failed"])
        result = self.execute(BLOODJS, "-e", 'import("./missing.mjs")')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing.mjs", result.stderr)

    def test_shared_dependency_across_graphs(self):
        self.write("state.mjs", """
            console.log("state");
            export let count = 0;
            export function next() { count++; }
        """)
        self.write("via.mjs", """
            import * as state from "./state.mjs";
            export { state };
            export const main = import.meta.main;
            export const answer = await Promise.resolve(42);
        """)
        self.compare("""
            import * as original from "./state.mjs";
            const via = await import("./via.mjs");
            via.state.next();
            console.log(via.state === original, original.count, via.main, via.answer);
        """, ["state", "true 1 false 42"], "entry.mjs")
        self.compare("""
            const via = await import("./via.mjs");
            const state = await import("./state.mjs");
            state.next();
            console.log(state === via.state, via.state.count);
        """, ["state", "true 1"], "entry.mjs")

    def test_link_failure_and_then_export(self):
        self.write("then.mjs", "export function then(resolve) { resolve(23); }")
        self.write("missing-export.mjs", 'export { missing } from "./then.mjs";')
        self.compare("""
            try { await import("./missing-export.mjs"); }
            catch (e) { console.log(e instanceof SyntaxError); }
            console.log(await import("./then.mjs"));
        """, ["true", "23"], "entry.mjs")

    def test_untaken_literal_and_nested_import_syntax(self):
        self.write("unused.mjs", "export const broken = ;")
        self.compare("""
            function unused() { return import("./unused.mjs"); }
            if (false) import("../outside.mjs");
            console.log("ok");
        """, ["ok"])
        for invalid in ("import()", "import(...args)", "import(1, ...args)", "import(1, 2, 3)"):
            with self.subTest(invalid=invalid):
                self.write("entry.js", f"function f() {{ return {invalid}; }}")
                for binary, flag in ((BLOODJS, "--check-script"), (NODE, "--check")):
                    result = self.execute(binary, flag, "entry.js")
                    self.assertNotEqual(result.returncode, 0, result)
                    self.assertIn("SyntaxError", result.stderr)

    def test_project_boundary(self):
        self.write("../outside.mjs", 'throw Error("escaped");')
        (self.root / "link.mjs").symlink_to(self.root.parent / "outside.mjs")
        self.write("wrapper.mjs", 'import "./link.mjs";')
        for name in ("../outside.mjs", "./link.mjs", "./wrapper.mjs"):
            with self.subTest(name=name):
                self.write("main.js", f'import("{name}").catch(() => {{}});')
                result = self.execute(BLOODJS, "main.js")
                self.assertNotEqual(result.returncode, 0, result)
                self.assertIn("outside project root", result.stderr)
                self.assertNotIn("escaped", result.stderr)


if __name__ == "__main__":
    unittest.main()
