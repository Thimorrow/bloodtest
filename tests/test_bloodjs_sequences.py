"""Comma expressions in the interpreter, JS emitter and Blood test engine."""

import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Sequences(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected, emit=True):
        entry = self.root / "main.mjs"
        entry.write_text(source)
        for binary in (ROOT / "bloodjs", ROOT / "bloodrun", NODE):
            if binary:
                with self.subTest(binary=binary):
                    self.assertEqual(self.cli(binary, entry).stdout, expected)
        if emit:
            packed = self.root / "packed.mjs"
            self.cli(ROOT / "bloodpack", entry, "-o", packed)
            if NODE:
                self.assertEqual(self.cli(NODE, packed).stdout, expected)

    def test_return_identity_statement_order_and_abrupt_completion(self):
        self.compare("""
            const log = [];
            function f() { log.push("f"); return 3; }
            function g(x) { log.push("g"+x); }
            function use(obj) { return obj.a=f(), g(obj.a), obj; }
            function fail() { throw log.push("before"), "stop"; }
            const box = {};
            console.log(use(box)===box, box.a, log.join());
            try { log.push("first"), fail(), log.push("wrong"); }
            catch (e) { log.push(e); }
            console.log(log.join());
        """, "true 3 f,g3\nf,g3,first,before,stop\n")

    def test_reference_is_lost_only_by_the_sequence(self):
        self.compare("""
            const box = {
                value: 7,
                fn: function(x) { return this===undefined ? "free"+x : this.value+x; }
            };
            console.log((box.fn)(1), (0,box.fn)(2), (box.fn,box).fn(3), (0,box.fn)?.(4));
            let n = 0;
            console.log(box[n++,"fn"](1), (n++,box["fn"])(5), n);
            console.log(delete (n++,box.value), box.value, n);
            const anon = (0, function() {});
            console.log(anon.name === "");
        """, "8 free2 10 free4\n8 free5 2\ntrue 7 3\ntrue\n")

    def test_precedence_and_list_boundaries(self):
        self.compare("""
            let x = 0, y = 1;
            const inc = a => (x++, a+1), other = a => a*2;
            function pair(a=(x++,2), b=3) { return [a,b].join(":"); }
            const data = {a:(x++,1), b:2};
            const list = [inc(1), (x++,other(3)), data.b];
            console.log(list.join(), pair(), pair((x++,4),5), x);
            x = false ? 8 : y = 7, y++;
            console.log(x, y, (false && x++, true || x++, x+y));
            console.log((null?.missing, data).a, ((x++,x), y+=x, y));
        """, "2,6,2 2:3 4:5 5\n7 8 15\n1 16\n")

    def test_control_flow_and_computed_keys(self):
        self.compare("""
            const trace = [], obj = {a:1};
            let i, j;
            for (i=0,j=2; trace.push(i),i<3; i++,j+=i) trace.push(j);
            if (trace.push("if"), true) trace.push("yes");
            while (i--, i>1) trace.push("w");
            switch (trace.push("s"),i) {
                case trace.push("key"),1: trace.push("case");
            }
            for (const k in trace.push("in"),obj) trace.push(k);
            for (const v of (trace.push("of"),[2])) trace.push(v);
            obj[trace.push("write"),"a"] += 4;
            console.log(trace.join(), obj.a);
        """, "0,2,1,3,2,5,3,if,yes,w,s,key,case,in,a,of,2,write 5\n")

    def test_tag_and_template_substitutions(self):
        # The JS writer doesn't support tagged template sites.
        self.compare("""
            let n=0;
            const obj={tag(parts,a){return [this===undefined,parts[0],a].join(":");}};
            const tagged=(0,obj.tag)`tag${n++,"ok"}`;
            console.log(tagged, `p${n++,"q"}`, n);
        """, "true:tag:ok pq 2\n", emit=False)

    def test_flat_sequence_does_not_consume_recursion_depth(self):
        source = "let i=0; console.log((" + "i++," * 300 + "i));"
        self.compare(source, "300\n")

    def test_sequences_are_not_targets_or_extra_list_elements(self):
        for source, error in (
            ("(0,x)=2", "Invalid assignment target"),
            ("++(0,x)", "Invalid update target"),
            ("(0,x)++", "Expected end of statement"),
            ("[(0,x)]=[2]", "Invalid destructuring target"),
            ("({a:(0,x)}={a:2})", "Invalid destructuring target"),
            ("const a=(1,)", "Expected identifier"),
            ("const a=1,2", "Expected identifier"),
            ("const obj={[1,2]:2}", "Expected ']'"),
            ("for (const v of 1, [2]) {}", "Expected ')'"),
            ("function f(){return 1,;}", "Expected identifier"),
        ):
            with self.subTest(source=source):
                entry = self.root / "bad.mjs"
                entry.write_text("let x; console.log('ran'); if (false) { " + source + " }")
                if NODE:
                    self.assertIn("SyntaxError", self.cli(NODE, entry, status=1).stderr)
                for args in (("bloodjs", entry), ("bloodpack", entry, "-o", "bad-out.mjs")):
                    proc = self.cli(ROOT / args[0], *args[1:], status=1)
                    self.assertIn(error, proc.stderr)
                    self.assertNotIn("ran", proc.stdout)

    def test_relative_commonjs_and_async_resumption(self):
        (self.root / "api.cjs").write_text('module.exports = require("./worker");')
        worker = self.root / "worker.js"
        source = """
            exports.populate = function(obj, f, g) { return obj.a=f(), g(obj.a), obj; };
        """
        helper = """
            import api from "./api.cjs";
            async function run() {
                const events = [], add = v => {events.push(v); return v;};
                const obj = {fn(x){return this===undefined ? "free"+x : "bound";}};
                async function sequence() {
                    return add("start"), obj.a=await Promise.resolve(3), add(obj.a),
                        (await Promise.resolve(1),obj.fn)(await Promise.resolve(2));
                }
                const promise=sequence();
                add("outside");
                add(await promise);
                try { add("first"), await Promise.reject("stop"), add("wrong"); }
                catch (e) { add(e); }
                return api.populate(obj, ()=>4, add), add("end"), events.join();
            }
        """
        expected = "start,outside,3,free2,first,stop,4,end"
        case = self.root / "sequence.test.js"
        case.write_text('import {test, expect} from "vitest";\n' + helper +
                        'test("order", async()=>{expect(await run()).toBe("' + expected + '");});')
        for failed in (0, 1, 0):
            worker.write_text(source.replace("g(obj.a)", "g(99)") if failed else source)
            if NODE:
                oracle = self.root / "oracle.mjs"
                oracle.write_text(helper + "console.log(await run());")
                actual = expected.replace(",4,", ",99,") if failed else expected
                self.assertEqual(self.cli(NODE, oracle).stdout, actual + "\n")
            for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                with self.subTest(binary=binary, failed=failed):
                    proc = self.cli(ROOT / binary, mode, "--json", case, status=failed)
                    report = json.loads(proc.stdout)
                    self.assertEqual(
                        [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                        ["bloodjs", 1, 1 - failed, failed, 0], report,
                    )
                    self.assertEqual(len(report["errors"]), failed, report)
                    if failed:
                        self.assertIn("stop,99,end", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
