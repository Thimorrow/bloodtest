"""Wave 14 coordinator fixes: Set/Map constructor .name/.length, delete on
Array/Function/Class/Error/Map/Set, catchable non-callable TypeError,
Vitest setImmediate/clearImmediate, and expect().toMatchFileSnapshot()."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Wave14FinishTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def cli(self, binary, *args, status=0):
        env = {"HOME": str(self.root), "PATH": "", "BLOODTEST_NO_CACHE": "1"}
        proc = subprocess.run(
            [binary, *args],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            status,
            f"cmd={binary} {args}\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )
        return proc

    def test_builtin_ctor_name_length_and_delete_and_catchable_call(self):
        src = """
            function fn() {}
            fn.extra = 42;
            const delFn = delete fn.extra;
            class Box {}
            Box.tag = "ok";
            const delCls = delete Box.tag;
            const arr = [10, 20, 30];
            const delArr = delete arr[1];
            const err = new Error("boom");
            err.code = "E1";
            const delErr = delete err.code;
            let caught = null;
            try {
                const missing = undefined;
                missing();
            } catch (e) {
                caught = e instanceof TypeError;
            }
            console.log(JSON.stringify({
                names: [Set.name, Map.name, WeakMap.name, WeakSet.name, Date.name, RegExp.name],
                lengths: [Set.length, Map.length, Array.length, Promise.length],
                delFn, fnHas: "extra" in fn,
                delCls, clsHas: "tag" in Box,
                delArr, arrHole: 1 in arr, arrLen: arr.length,
                delErr, errHas: "code" in err,
                caught,
            }));
        """
        path = self.write("case.mjs", src)
        b_out = json.loads(self.cli(ROOT / "bloodjs", path).stdout)
        if NODE:
            n_out = json.loads(self.cli(NODE, path).stdout)
            self.assertEqual(b_out, n_out)
        self.assertTrue(b_out["caught"])
        self.assertEqual(b_out["names"], ["Set", "Map", "WeakMap", "WeakSet", "Date", "RegExp"])

    def test_vitest_setimmediate_and_file_snapshot_and_failure_propagation(self):
        self.write("__golden__/expected.txt", "hello golden\n")
        case = self.write("snap.test.js", """
            import { expect, test } from "vitest";

            test("setImmediate works inside vitest", async () => {
                const seen = [];
                await new Promise((resolve) => {
                    const id = setImmediate(() => { seen.push("skipped"); });
                    clearImmediate(id);
                    setImmediate(() => { seen.push("ran"); resolve(); });
                });
                expect(seen).toEqual(["ran"]);
                expect(typeof globalThis.setImmediate).toBe("function");
            });

            test("async rejection on undefined call is catchable", async () => {
                const obj = {};
                let caught = false;
                await (async () => { obj.missing(); })().catch((e) => {
                    caught = e instanceof TypeError;
                });
                expect(caught).toBe(true);
            });

            test("toMatchFileSnapshot matches golden file", async () => {
                await expect("hello golden\\n").toMatchFileSnapshot("./__golden__/expected.txt");
            });

            test("toMatchFileSnapshot fails on mismatch", async () => {
                await expect("wrong content").toMatchFileSnapshot("./__golden__/expected.txt");
            });
        """)
        for cmd in (
            (ROOT / "bloodjs", "--test", "--json", case),
            (ROOT / "bloodtest", "--blood", "--json", case),
        ):
            report = json.loads(self.cli(*cmd, status=1).stdout)
            self.assertEqual((report["passed"], report["failed"], report["skipped"]), (3, 1, 0), report)
            self.assertIn("toMatchFileSnapshot", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
