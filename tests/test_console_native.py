"""In-memory Node Console output and native version metadata."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeConsole(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def compare(self, body):
        source = """
          const {Console} = require("node:console");
          const {Writable, Transform} = require("node:stream");
          function results() {
        """ + body + "\n}\n"
        ref = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("stream output", () => expect(results()).toEqual('
            + json.dumps(json.loads(ref)) + "));",
            passed=1,
        )

    def test_writes_use_the_correct_stream_and_receiver(self):
        self.compare(r"""
          const stdout = [], stderr = [];
          function stream(target) {
            return new Writable({write(data, enc, done) { target.push(data.toString()); done(); }});
          }
          const c = new Console({stdout:stream(stdout), stderr:stream(stderr),
                                 groupIndentation:3, colorMode:false});
          const {log, warn} = c;
          log("message %s %d", "x", 4);
          c.info("object %j", {a:1});
          c.group("label");
          c.debug("line 1\nline 2");
          warn("warn");
          c.error("error", 3);
          c.groupEnd();
          c.count("messages");
          c.count("messages");
          c.countReset("messages");
          c.count("messages");
          c.assert(true, "ignore");
          c.assert(false, "message %s", "failed");
          return [stdout, stderr];
        """)

    def test_tables_feed_real_transforms(self):
        self.compare(r"""
          const pipe = new Transform({transform(chunk, enc, done) { done(null,chunk); }});
          const c = new Console({stdout:pipe, inspectOptions:{colors:false}});
          const result = [];
          for (const data of [
            [], {}, "text", [1,"ok",null,undefined,{a:3}],
            [{method:"GET", origin:"https://site.test", path:"/a?x", status:200, count:2},
             {method:"POST", origin:"https://other.test", path:"/b", count:Infinity}],
            [{"日本語": "a", b:"🙂"}, {"日本語":"e\u0301", b:false}],
            {alice:{id:3},bob:{id:29,online:true}}, new Map([["x",1]]), new Set([1,2]),
          ]) {
            c.table(data);
            result.push(pipe.read().toString());
          }
          c.table([{value:2, hidden:3}], ["value","missing"]);
          result.push(pipe.read().toString());
          return result;
        """)

    def test_colors_do_not_affect_table_width(self):
        self.compare("""
          const result = [];
          const stdout = new Writable({write(data, enc, done){ result.push(data.toString()); done(); }});
          const c = new Console({stdout, inspectOptions:{colors:true}});
          c.table([{a:1, b:"hi", c:false, d:null, e:undefined, f:123n}, {a:123,b:"x🦋"}]);
          return result;
        """)

    def test_reporter_and_process_versions(self):
        version = subprocess.check_output([test_runtime.BIN, "--version"], text=True).strip().split()[-1]
        self.check(
            """
            import reporter, {Console} from "console";
            import {version} from "node:process";
            test("module identity and version", () => {
              expect(require("node:console")).toBe(reporter);
              expect(reporter).toBe(console);
              expect(reporter.Console).toBe(Console);
              expect(require("node:process").versions).toBe(process.versions);
              expect(process.versions.bloodtest).toBe(VERSION);
              expect(process.version).toBe("v" + VERSION);
              expect(version).toBe(process.version);
              expect(process.versions.node).toBeUndefined();
              expect(process.versions.icu).toBeUndefined();
              expect(() => new Console({})).toThrow(TypeError);
              expect(() => new Console({stdout:{write(){}}, stderr:{}})).toThrow(TypeError);
            });
            """.replace("VERSION", json.dumps(version)),
            passed=1,
        )

    def test_errors_on_demand(self):
        errors = self.check(
            """
            const {Console} = require("node:console");
            test("failed stream", () => {
              const c = new Console({stdout:{write(){throw Error("write failed")}}, ignoreErrors:false});
              c.log("report");
            });
            """,
            failed=1,
        )
        self.assertIn("write failed", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
