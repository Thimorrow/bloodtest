"""Standalone compact util.inspect formatting and custom symbol identity."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
IMPORT = 'import util, {inspect} from "node:util"; import {inspect as bare} from "util";\n'


class NodeInspect(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "inspect.test.mjs"

    def cli(self, tool, *args, status=0):
        result = subprocess.run([ROOT / tool, *args, self.entry], cwd=self.entry.parent,
                                env={"PATH": "", "HOME": str(self.entry.parent)}, capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, status, result)
        return result.stdout

    def test_node_exports_do_not_claim_an_es_module_marker(self):
        self.entry.write_text("""
            import crypto from 'node:crypto';
            import path from 'path';
            import util from 'node:util';
            function wrap(value) { return value && value.__esModule ? value : {default:value}; }
            for (const value of [crypto,path,util]) {
                console.log(wrap(value).default === value, "__esModule" in value);
            }
            const own = {__esModule:true, default:42};
            console.log(wrap(own).default);
        """)
        for tool in ["bloodjs", "bloodrun"] + ([shutil.which("node")] if shutil.which("node") else []):
            self.assertEqual(self.cli(tool), "true false\n"*3 + "42\n")

    def test_errors_show_their_stack_and_fields(self):
        self.entry.write_text(IMPORT + r"""
            const plain = error => { error.stack = `${error.name}: ${error.message}\n    at here`; return error; };
            const brief = error => { error.stack = `${error.name}: ${error.message}`; return error; };
            console.log(inspect(plain(new TypeError("a"))));
            console.log(inspect(Object.assign(plain(new Error("b")), {code: "X", list: [1]})));
            console.log(inspect({deep: {error: plain(new Error("c", {cause: brief(new RangeError("d"))}))}, last: 1}));
            console.log(inspect(brief(new Error("e"))), inspect([brief(new Error("f"))]));
            const loop = plain(new Error("g")); loop.self = loop; console.log(inspect(loop));
            console.log(inspect(plain(new AggregateError([1, 2], "h"))));
        """)
        if not (node := shutil.which("node")):
            self.skipTest("Node required for differential check")
        expected = self.cli(node)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool), expected)

    def test_compact_output_against_node(self):
        self.entry.write_text(IMPORT + r"""
            console.log(util.inspect === inspect, inspect === bare, inspect.name, inspect.length,
                        inspect.custom === Symbol.for("nodejs.util.inspect.custom"));
            console.log(inspect({x:1,y:true,'2':3}), inspect(['a',,'b',,,]));
            console.log(inspect({a:{b:{c:{d:1}}}}), inspect({a:[]}, {depth:0}));
            console.log(inspect({get x(){throw Error("unexpected getter")}}));
            console.log(inspect(-0), inspect("x'y"), inspect("a\nb"));
            const x = {}; x.self = x; console.log(inspect(x));
            class Box {
                [inspect.custom](depth, opts, format) {
                    return [depth, opts.depth, opts.colors, format === inspect];
                }
            }
            console.log(inspect(new Box()), inspect(new Box(), {customInspect:false}));
        """)
        if not (node := shutil.which("node")):
            self.skipTest("Node required for differential check")
        expected = self.cli(node)
        for tool in ("bloodjs", "bloodrun"):
            self.assertEqual(self.cli(tool), expected)

    def test_custom_identity_failure_and_repair(self):
        source = IMPORT + """
            import {test, expect} from "vitest";
            test("formatter", () => {
                const x = {name:"job", [inspect.custom]() { return this.name; }};
                expect(inspect(x)).toBe("VALUE");
            });
        """
        for status, value in [(0, "job"), (1, "wrong"), (0, "job")]:
            self.entry.write_text(source.replace("VALUE", value))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                data = json.loads(self.cli(tool, flag, "--vitest-cases", status=status))
                result = data["summary"]
                self.assertEqual([result[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", 1-status, status, 0])

    def test_unsupported_formatting_options_fail_explicitly(self):
        self.entry.write_text(IMPORT + 'try {inspect(1, {colors:true})} catch (e) {}')
        for tool in ("bloodjs", "bloodrun"):
            self.cli(tool, status=1)
