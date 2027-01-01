"""Host functions, options, budgets and errors that build and CLI test suites rely on."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
JS = Path(os.environ.get("BLOODJS", ROOT / "bloodjs"))
RUNNER = Path(os.environ.get("BLOODTEST", ROOT / "bloodtest"))


class ProjectProcesses(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def execute(self, source, name="case.cjs"):
        (self.root / name).write_text(source, encoding="utf-8")
        environment = {"PATH": os.environ["PATH"], "HOME": str(self.root)}
        return subprocess.run([JS, name], cwd=self.root, env=environment, text=True, capture_output=True, timeout=60)

    def script(self, source, expected, name="case.cjs"):
        proc = self.execute(source, name)
        self.assertEqual((proc.returncode, proc.stdout), (0, expected), proc)

    def test_host_functions_describe_themselves(self):
        self.script(
            """
            const os = require("os"), util = require("util"), crypto = require("crypto"), url = require("url");
            const all = [os.tmpdir, util.inspect, util.promisify, crypto.createHash, url.fileURLToPath,
              process.uptime, atob, require("child_process").execSync, require("path").join];
            for (const f of all) console.log(f.name, f.length, typeof f.call, f.extra);
            const d = Object.getOwnPropertyDescriptor(process.kill, "name");
            console.log(JSON.stringify(d), Object.hasOwn(os.tmpdir, "length"), process.kill.bind(process).name);
            const wrapped = Object.defineProperty((...args) => process.kill(...args), "name", {value: process.kill.name});
            Object.setPrototypeOf(wrapped, process.kill);
            console.log(wrapped.name, typeof wrapped.call);
            """,
            "tmpdir 0 function undefined\ninspect 2 function undefined\n"
            "promisify 1 function undefined\ncreateHash 2 function undefined\n"
            "fileURLToPath 1 function undefined\nuptime 0 function undefined\n"
            "atob 1 function undefined\nexecSync 2 function undefined\njoin 0 function undefined\n"
            '{"value":"kill","writable":false,"enumerable":false,"configurable":true} true bound kill\n'
            "kill function\n",
        )

    def test_file_options_of_other_libraries_are_ignored(self):
        self.script(
            """
            const fs = require("fs");
            fs.writeFileSync("a.json", "{}\\n", {spaces: 2, EOL: "\\n", replacer: null, encoding: undefined});
            console.log(JSON.stringify(fs.readFileSync("a.json", {throws: false, reviver: null, encoding: "utf8"})));
            fs.mkdirSync("d", {recursive: true, clobber: true});
            console.log(fs.readdirSync("d", {filter: undefined}).length, fs.statSync("a.json", {dereference: true}).size);
            """,
            '"{}\\n"\n0 3\n',
        )
        unsupported = self.execute('require("fs").statSync("case.cjs", {bigint: true})')
        self.assertEqual(unsupported.returncode, 1, unsupported)
        self.assertIn("Unsupported stat option 'bigint'", unsupported.stderr)

    def test_quoted_names_are_as_fast_as_plain_ones(self):
        # A bundler may write every property as a string.
        self.script(
            """
            const table = [3, 8, 21, 55];
            function pick(n) {
              let at = 0;
              for (let i = 0; i < table["length"]; i += 1) { if (n % 60 < table[i]) break; at += Math["trunc"](table[i] / 2); }
              return {["at"]: at, ["n"]: n};
            }
            let sum = 0;
            for (let i = 0; i < 30000; i += 1) { const {"at": at} = pick(i); sum += at; }
            console.log(sum);
            """,
            "%d\n" % sum(next((s for t, s in ((3, 0), (8, 1), (21, 5), (55, 15)) if i % 60 < t), 42) for i in range(30000)),
        )

    def test_quoted_names_keep_their_meaning(self):
        self.script(
            """
            const o = {["a"]: () => 1, ["b"]() { return 2 }, ["__proto__"]: 3, ["c d"]: 4, get ["e"]() { return 5 }, ["1x"]: 6};
            console.log(Object.keys(o).join(), o["a"].name, o["b"].name, Object.getPrototypeOf(o) === Object.prototype);
            console.log(o["__proto__"], o?.["a"](), o["b"](), o["c d"], o["e"], o["1x"]);
            const p = {x: 1}; p["x"] += 2; p["y"] ??= 7; p["x"]++; delete p["y"]; [p["z"]] = [4];
            for (p["i"] of [1, 2]); console.log(JSON.stringify(p));
            class A { get v() { return "s" } } class B extends A { get v() { return super["v"] + "b" } }
            console.log(new B()["v"], "abc"["length"], (() => p["x"]).toString());
            try { undefined["foo"] } catch (error) { console.log(error.message) }
            """,
            "a,b,__proto__,c d,e,1x a b true\n3 1 2 4 5 6\n" '{"x":4,"z":4,"i":2}\n' 'sb 3 () => p["x"]\n'
            "Cannot read properties of undefined (reading 'foo')\n",
        )

    def test_quoted_mock_calls_are_not_hoisted(self):
        (self.root / "real.js").write_text('exports.value = "real";', encoding="utf-8")
        for name, call in (("plain", "jest.mock"), ("quoted", 'jest["mock"]')):
            (self.root / f"{name}.test.js").write_text(
                'const real = require("./real");\n%s("./real", () => ({value: "fake"}));\n'
                'test("value", () => { expect(real.value).toBe("fake"); });' % call, encoding="utf-8")
            proc = subprocess.run([RUNNER, "--blood", "--framework", "jest", "--json", f"{name}.test.js"], cwd=self.root,
                                  text=True, capture_output=True, timeout=60)
            data, failed = json.loads(proc.stdout), int(name == "quoted")
            self.assertEqual((data["passed"], data["failed"], data["skipped"], len(data["errors"])), (1 - failed, failed, 0, failed), proc)
            self.assertEqual(proc.returncode, failed, proc)

    def test_translated_numbers_cost_less_than_steps(self):
        source = """
            function spin(n) { let a = 1; for (let i = 0; i < n; i += 1) a = (a * 31 + i) %% 1000003; return a; }
            for (let i = 0; i < 40; i += 1) spin(1);
            console.log(spin(%s) > 0);
        """
        self.script(source % 1500000, "true\n")
        # The budget still ends a run that never finishes.
        endless = self.execute(source % "Infinity")
        self.assertNotEqual(endless.returncode, 0)
        self.assertIn("BloodJS execution limit exceeded", endless.stderr)

    def test_spawn_sync_results_look_like_those_of_node(self):
        self.script(
            """
            const {spawn, spawnSync} = require("child_process");
            console.log(Object.keys(spawnSync("sh", ["-c", "exit 3"])).join());
            console.log(Object.keys(spawnSync("no-such-program-here")).join());
            for (const f of [() => spawn("true", [], {detached: 1}), () => spawnSync("true", "x")]) {
              try { f() } catch (error) { console.log(error.code, error.message) }
            }
            """,
            "status,signal,output,pid,stdout,stderr\nerror,status,signal,output,pid,stdout,stderr\n"
            'ERR_INVALID_ARG_TYPE The "options.detached" property must be of type boolean. Received type number (1)\n'
            'ERR_INVALID_ARG_TYPE The "args" argument must be of type object. Received type string (\'x\')\n',
        )

    def test_uncaught_errors_leave_a_jest_test_waiting_for_done(self):
        (self.root / "late.test.js").write_text(
            """
            const {spawn} = require("child_process");
            test("first", done => {
              spawn("no-such-program-here");
              setTimeout(() => { expect(1).toBe(2); done(); }, 100);
              setTimeout(done, 200);
            });
            test("second", done => { setTimeout(done, 300); });
            """, encoding="utf-8")
        proc = subprocess.run([RUNNER, "--blood", "--framework", "jest", "--json", "late.test.js"], cwd=self.root,
                              text=True, capture_output=True, timeout=60)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], len(data["errors"]), proc.returncode), (1, 1, 1, 1), proc)
        self.assertIn("first", data["errors"][0])
        self.assertIn("no-such-program-here ENOENT", data["errors"][0])

    @unittest.skipUnless(shutil.which("node"), "needs a real Node")
    def test_command_line_programs_run_in_a_real_node(self):
        (self.root / "cli.js").write_text(
            """
            const [name, ...rest] = process.argv.slice(2);
            if (!name) { console.error("missing name"); process.exit(2); }
            require("fs").mkdirSync(name);
            require("fs").writeFileSync(name + "/package.json", JSON.stringify({name, rest}));
            console.log("\\u001b[32mcreated\\u001b[39m", process.env.FORCE_COLOR, process.stdout.isTTY === undefined);
            """, encoding="utf-8")
        (self.root / "cli.test.js").write_text(
            """
            const {execSync, spawn} = require("child_process");
            const fs = require("fs"), path = require("path"), os = require("os");
            const cli = path.resolve(__dirname, "cli.js");
            let dir;
            beforeEach(() => { dir = fs.mkdtempSync(path.join(os.tmpdir(), "cli-")); });
            afterEach(() => fs.promises.rm(dir, {recursive: true, force: true}));
            const run = args => {
              const env = {...process.env, FORCE_COLOR: "0"};
              try { return {code: 0, out: execSync(`node ${cli} ${args}`, {encoding: "utf-8", cwd: dir, env, timeout: 30000, stdio: ["pipe", "pipe", "pipe"]})}; }
              catch (error) { return {code: error.status ?? 1, out: error.stdout, err: error.stderr}; }
            };
            test("shell", () => {
              expect(run('"my lib" --x="a b"')).toEqual({code: 0, out: "\\u001b[32mcreated\\u001b[39m 0 true\\n"});
              expect(JSON.parse(fs.readFileSync(path.join(dir, "my lib", "package.json"), "utf-8"))).toEqual({name: "my lib", rest: ["--x=a b"]});
              expect(run("")).toEqual({code: 2, out: "", err: "missing name\\n"});
            });
            test("inherit", () => {
              if (!fs.existsSync(path.join(dir, "data"))) execSync(`node ${cli} data`, {cwd: dir, stdio: "inherit"});
              expect(fs.readdirSync(path.join(dir, "data"))).toEqual(["package.json"]);
            });
            test("own interpreter", done => {
              const child = spawn(process.execPath, [cli, "x"], {cwd: dir, stdio: "pipe"});
              let out = "";
              child.stdout.setEncoding("utf8").on("data", data => { out += data; });
              child.on("close", code => { expect([code, out]).toEqual([0, "\\u001b[32mcreated\\u001b[39m undefined true\\n"]); done(); });
            });
            """, encoding="utf-8")
        environment = {"PATH": os.environ["PATH"], "HOME": str(self.root)}
        proc = subprocess.run([RUNNER, "--blood", "--framework", "jest", "--json", "cli.test.js"], cwd=self.root,
                              env=environment, text=True, capture_output=True, timeout=60)
        data = json.loads(proc.stdout)
        self.assertEqual((data["passed"], data["failed"], data["errors"], proc.returncode), (3, 0, [], 0), proc)


if __name__ == "__main__":
    unittest.main()
