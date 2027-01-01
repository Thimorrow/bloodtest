"""String construction and captures in the synchronous BloodJS evaluator."""

from pathlib import Path
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class TemplateStorage(unittest.TestCase):
    def run_js(self, source, status=0):
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(
                [BLOODJS, "-e", source], cwd=root, env={"HOME": root, "PATH": ""},
                capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(result.returncode, status, result)
        return result

    def test_intermediate_prefixes_do_not_require_full_copies(self):
        # The input and result fit the standalone VM together. Making a
        # complete intermediate string for every fragment would exhaust it.
        result = self.run_js("""
            const part = "abc".repeat(2000000);
            let name = "start";
            const result = name += `[${part}]${42}!`;
            console.log(name === result, name.length, name.slice(-8), part.length);
        """)
        self.assertEqual(result.stdout, "true 6000010 cabc]42! 6000000\n")
        error = self.run_js('console.log(`${"x".repeat(9000000)}${"y".repeat(9000000)}`.length)', 1)
        self.assertIn("allocation limit exceeded", error.stderr)

    def test_retained_strings_need_storage_for_the_whole_prefix(self):
        error = self.run_js("""
            const source = {text: "a".repeat(200000)};
            const kept = [];
            for (let i = 0; i < 200; i++) kept.push(`${source.text}#${i}`);
            console.log(kept.length);
        """, 1)
        self.assertIn("allocation limit exceeded", error.stderr)

    def test_completed_calls_keep_only_needed_bindings(self):
        result = self.run_js("""
            function make(i, scratch) {
                const temp = {scratch};
                let state = {i, width:temp.scratch.length};
                const prefix = "key" + i;
                return {
                    label: () => () => prefix,
                    add(delta) { state.i += delta },
                    read() { return [state.i, state.width] }
                };
            }
            const saved = [];
            for (let i = 0; i < 500; i++) saved.push(make(i, "abcd".repeat(15000)));
            saved[0].add(123);
            console.log(saved[0].read().join(), saved[499].read().join(), saved[250].label()());
        """)
        self.assertEqual(result.stdout, "123,60000 499,60000 key250\n")

    def test_nested_frame_offsets_and_cached_kernel_guards(self):
        result = self.run_js("""
            function child(drop, count, blank, seed) {
                let total = count;
                function sum(n) {
                    let result = seed;
                    for (let i = 0; i < n; i++) result += count;
                    return result;
                }
                const before = sum(100);
                return {before, sum, next: () => ++total};
            }
            function parent(unused, value) {
                const a = child({}, value, "", 42);
                const b = child({}, value + 1, "", 42);
                const extra = () => this.extra;
                return () => [a.next(), b.next(), extra(), a.before, a.sum(100), b.sum(100)];
            }
            const keep = [];
            for (let i = 0; i < 1000; i++) keep.push(parent.call({extra:4}, "unused", i));
            console.log(keep[3]().join(), keep[999]().join(), keep[3]().join());
        """)
        self.assertEqual(result.stdout, "4,5,4,342,342,442 1000,1001,4,99942,99942,100042 5,6,4,342,342,442\n")

    def test_dynamic_lookup_fields_and_parameter_closures(self):
        result = self.run_js("""
            function late(secret) {
                const box = {secret};
                return () => eval("box.secret");
            }
            function field(secret) {
                const local = {secret};
                return class { value = local.secret };
            }
            function param(secret, read = () => secret) {
                const other = "body";
                return () => [read(), other].join();
            }
            const Late = field("field");
            console.log(late("eval")(), new Late().value, param("param")());
        """)
        self.assertEqual(result.stdout, "eval field param,body\n")

    def test_plus_and_template_coerce_in_order_with_distinct_hints(self):
        result = self.run_js("""
            let log = "";
            const part = { [Symbol.toPrimitive](hint) { log += hint; return hint === "string" ? 7 : 9 } };
            console.log("prefix" + part + "!", `prefix${part}!`, log);
            let value = "old";
            const dest = {
                get name() { log += "g"; return value },
                set name(x) { log += "s"; value = x }
            };
            const next = () => { log += "r"; value = "changed"; return 2n };
            log = "";
            console.log(dest.name += `:${part}:${next()}!`, value, log);
        """)
        self.assertEqual(result.stdout, "prefix9! prefix7! defaultstring\nold:7:2! old:7:2! gstringrs\n")

    def test_throwing_substitutions_restore_depth_and_do_not_write(self):
        result = self.run_js(r"""
            let count = 0, later = 0, saved = "a";
            for (let i = 0; i < 5000; i++) {
                try { saved += `x${1}${Symbol("bad")}${++later}` }
                catch (e) { if (e instanceof TypeError) count++; else throw e }
            }
            function nested(n) {
                let out = "[";
                out += `${n ? nested(n - 1) : "end"}]`;
                return out;
            }
            try { nested(1000000) } catch (e) { console.log(e.name) }
            console.log(count, later, saved, nested(2));
            let high = "\ud83d";
            high += `${"\ude00"}${"\ud83d"}\ude00`;
            console.log(high === "😀😀", high.length);
        """)
        self.assertEqual(result.stdout, "RangeError\n5000 0 a [[[end]]]\ntrue 4\n")


if __name__ == "__main__":
    unittest.main()
