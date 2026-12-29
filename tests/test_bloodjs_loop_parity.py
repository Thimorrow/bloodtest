"""Loop headers, suspended references and iterator completion in pure BloodJS."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class LoopParity(unittest.TestCase):
    def compare(self, source, expected, pack=False):
        self.assertIsNotNone(NODE)
        with TemporaryDirectory() as tmp:
            Path(tmp, "case.mjs").write_text(source, encoding="utf-8")

            def run(*cmd):
                proc = subprocess.run(cmd, cwd=tmp, env={"PATH": "", "HOME": tmp},
                                      capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, proc)
                self.assertEqual(proc.stderr, "")
                return proc.stdout.splitlines()

            self.assertEqual(run(NODE, "case.mjs"), expected)
            self.assertEqual(run(ROOT / "bloodjs", "case.mjs"), expected)
            if pack:
                run(ROOT / "bloodpack", "case.mjs", "-o", "bundle.mjs")
                self.assertEqual(run(NODE, "bundle.mjs"), expected)

    def test_initializer_body_and_step_bindings(self):
        self.compare("""
            let initial, calls = 0;
            const body = [], steps = [];
            for (let [i, {v = i + 5}, ...tail] = [0, {}, 9],
                     {x, read = () => [i, v, x, tail[0]].join()} = {x: ++calls};
                 i < 3; steps.push(() => i), i++, v += 2, x++) {
                initial = read;
                body.push(() => [i, v, x].join());
                if (i === 1) continue;
            }
            console.log(initial(), calls, body.map(f => f()).join("|"), steps.map(f => f()).join());
            for (let {x, y = x} = {x: 2}; x < 3; x++) console.log(x, y);
            const later = 99;
            try { for (let [a = later] = [], {later} = {}; false;) {} }
            catch (e) { console.log(e.name); }
            try { for (const k = 1, [v] = [k];;) { v++; } }
            catch (e) { console.log(e.name); }
        """, ["0,5,1,9 1 0,5,1|1,7,2|2,9,3 1,2,3", "2 2", "ReferenceError", "TypeError"], pack=True)

    def test_member_order_and_repeated_targets(self):
        self.compare("""
            const log = [], dst = {};
            let x;
            function key() { log.push("key"); return "v"; }
            const row = {b: [2,3], c: 4};
            Object.defineProperty(row, "a", {get: () => { log.push("get"); return 1; }});
            for ({a: dst[key()], b: [x, x], ...dst.rest} of [row])
                console.log(log.join(), dst.v, x, dst.rest.c);
            for (dst[key()] of [5,6]) console.log(dst.v);
            for (var [v, v] of [[7,8]]) console.log(v);
            console.log(log.join());
        """, ["key,get 1 3 4", "5", "6", "8", "key,get,key,key"], pack=True)

    def test_suspended_target_closes_inside_out(self):
        self.compare("""
            const log = [];
            function source(name, value) {
                return { [Symbol.iterator]() { return this; },
                    next() { log.push(name + " next"); return {value}; },
                    return() { log.push(name + " close"); throw name; } };
            }
            function* run() {
                const dst = {};
                for ([dst[yield "key"]] of source("outer", source("inner", 4))) break;
            }
            for (const op of ["return", "throw", "next"]) {
                const it = run();
                log.push(it.next().value);
                try { it[op]("original"); } catch (e) { log.push(e); }
                console.log(log.join());
                log.length = 0;
            }
        """, ["outer next,key,inner close,outer close,inner",
              "outer next,key,inner close,outer close,original",
              "outer next,key,inner next,inner close,outer close,inner"])

    def test_awaited_patterns_and_close_priority(self):
        self.compare("""
            async function run() {
                const reads = [];
                for (let [i = await Promise.resolve(0)] = []; i < 2; i++) reads.push(() => i);
                for await (const {[await "a"]: [x = await 7], ...rest} of [{a: [], b: 3}, {a: [8], b: 4}]) {
                    reads.push(() => x + rest.b);
                }
                console.log(reads.map(f => f()).join());
                const dst = {};
                for await (dst[await "y"] of [5]) console.log(dst.y);
                for await ([dst[await "x"] = await 42] of [[]]) console.log(dst.x);
                const src = { [Symbol.asyncIterator]() { return this; },
                    next() { return {value: []}; },
                    async return() { await 0; console.log("close"); throw "close error"; } };
                try { for await (let [v = await Promise.reject("init")] of src) {} }
                catch (e) { console.log(e); }
                try { for await (dst.x of src) break; }
                catch (e) { console.log(e); }
            }
            run().catch(e => console.log("unexpected", e.name));
        """, ["0,1,10,12", "5", "42", "close", "init", "close", "close error"])

    def test_illegal_headers_fail_before_execution(self):
        for header in ("let [a] = [], {a} = {}; false;", "let [x, x] of []",
                       "[...x, y] of []", "const {x} = {} of []", "obj?.x of []"):
            with self.subTest(header=header), TemporaryDirectory() as tmp:
                Path(tmp, "case.mjs").write_text(
                    f"console.log('ran'); for ({header}) {{}}", encoding="utf-8")
                for binary in (NODE, ROOT / "bloodjs"):
                    proc = subprocess.run([binary, "case.mjs"], cwd=tmp, text=True,
                                          capture_output=True, timeout=10)
                    self.assertEqual(proc.returncode, 1, proc)
                    self.assertEqual(proc.stdout, "")
                    self.assertIn("SyntaxError", proc.stderr)
