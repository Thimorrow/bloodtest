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
