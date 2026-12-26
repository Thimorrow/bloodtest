"""Debugging is opt-in through the isolated project configuration."""

import json
import os
import subprocess
import unittest

if __package__:
    from . import test_runtime
    from .test_vite_native import ViteProject
else:
    import test_runtime
    from test_vite_native import ViteProject


class DebugLog(ViteProject, unittest.TestCase):
    def test_unconfigured_projects_do_not_inherit_the_host_selector(self):
        self.write("vite.config.ts", "export default {test:{globals:true}}")
        self.env["NODE_DEBUG"] = "*"
        self.write("debug.test.ts", """
          import util, {debug, debuglog} from "node:util";
          test("isolated", () => {
            expect(debug).toBe(debuglog);
            expect(require("util").debuglog).toBe(util.debuglog);
            const direct = [];
            const log = debuglog("client", sink => direct.push(sink));
            expect(direct).toEqual([]);
            log("first");
            log("next");
            expect(direct.length).toBe(1);
            expect(direct[0].enabled).toBe(false);
            expect(log.enabled).toBe(false);
            expect(() => debuglog(Symbol()).enabled).toThrow(TypeError);
            process.env.NODE_DEBUG = "client";
            expect(debuglog("client").enabled).toBe(false);
          });
        """)
        self.assertEqual(self.cli()["logs"], [])

    def test_enabled_and_disabled_sections_match_node(self):
        selector = "app*,exact.match,mid*end"
        source = """
          const {debuglog} = require("node:util");
          function exercise() {
            const result = [];
            for (const key of ["app", "ApP:trace", "midXXend", "exact.match",
                               "exactXmatch", "none", "pre-app"]) {
              let calls = 0;
              const logger = debuglog(key, () => { calls++ });
              const enabled = logger.enabled;
              logger("id=%d name=%s data=%j", 7, "a", {count:2});
              logger("second");
              result.push([key, enabled, calls]);
            }
            return result;
          }
        """
        ref = subprocess.run(
            ["node", "-e", source + "console.log(JSON.stringify(exercise()));"],
            env={**os.environ, "NODE_DEBUG": selector},
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        self.write("vite.config.ts", "export default {test:{globals:true, env:{NODE_DEBUG:"
                   + json.dumps(selector) + "}}}")
        self.write("debug.test.js", source + 'test("logging", () => expect(exercise()).toEqual('
                   + ref.stdout.strip() + "));")
        result = self.cli()
        # Node identifies a subprocess by pid. The native reporter prefixes
        # each entry with the test file instead.
        expected = [line.replace(" " + line.split()[1], ":", 1) for line in ref.stderr.splitlines()]
        self.assertEqual([line.split(" > ", 1)[1] for line in result["logs"]], expected)

    check = test_runtime.NativeRuntime.check

    def test_logger_initializer_exceptions_propagate(self):
        errors = self.check("""
          const {debuglog} = require("node:util");
          test("initializer failure", () => {
            debuglog("foo", () => { throw Error("failed init"); })("message");
          });
        """, failed=1)
        self.assertIn("failed init", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
