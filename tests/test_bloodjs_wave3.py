import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOODTEST = str(ROOT / "bloodtest")
BLOODJS = str(ROOT / "bloodjs")


def run_blood(args, cwd=None):
    return subprocess.run(
        [BLOODTEST, "--blood", *args],
        cwd=cwd or ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


def run_js(code):
    return subprocess.run(
        [BLOODJS, "-e", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )


class BloodJSWave3Tests(unittest.TestCase):
    def test_regexp_has_indices_flag(self):
        code = """
        const re = /(?<word>[a-z]+)(\\d+)?/dg;
        const m1 = re.exec("123 foo42 bar");
        const m2 = re.exec("123 foo42 bar");
        const all = [..."ab1 cd".matchAll(/([a-z]+)(\\d)?/dg)].map((m) => m.indices);
        console.log(JSON.stringify({
            flags: re.flags,
            hasIndices: re.hasIndices,
            noFlag: /abc/.hasIndices,
            m1: m1.indices,
            m1g: m1.indices.groups,
            m2: m2.indices,
            m2g: m2.indices.groups,
            all,
        }));
        """
        r = run_js(code)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout.strip())
        self.assertEqual(data["flags"], "dg")
        self.assertTrue(data["hasIndices"])
        self.assertFalse(data["noFlag"])
        self.assertEqual(data["m1"], [[4, 9], [4, 7], [7, 9]])
        self.assertEqual(data["m1g"], {"word": [4, 7]})
        self.assertEqual(data["m2"], [[10, 13], [10, 13], None])
        self.assertEqual(data["m2g"], {"word": [10, 13]})
        self.assertEqual(data["all"], [[[0, 3], [0, 2], [2, 3]], [[4, 6], [4, 6], None]])

    def test_unicode_trim_and_aliases(self):
        code = """
        const s = "\\u00A0\\uFEFF\\u2000\\u3000\\u2028hello\\u2029\\u205F\\u00A0";
        console.log(JSON.stringify([
            s.trim(),
            s.trimStart(),
            s.trimLeft(),
            s.trimEnd(),
            s.trimRight(),
        ]));
        """
        r = run_js(code)
        self.assertEqual(r.returncode, 0, r.stderr)
        res = json.loads(r.stdout.strip())
        self.assertEqual(res[0], "hello")
        self.assertTrue(res[1].startswith("hello"))
        self.assertEqual(res[1], res[2])
        self.assertTrue(res[3].endswith("hello"))
        self.assertEqual(res[3], res[4])

    def test_long_logical_chains_balanced_and_short_circuit(self):
        branches = " || ".join(f"check({i})" for i in range(220))
        code = f"""
        const seen = [];
        function check(n) {{ seen.push(n); return n === 150 ? "hit150" : false; }}
        const out = {branches};
        console.log(JSON.stringify([out, seen.length, seen[0], seen[seen.length - 1]]));
        """
        r = run_js(code)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout.strip()), ["hit150", 151, 0, 150])

    def test_promise_freeze_and_date_bigint_coercion(self):
        code = """
        const p = Object.freeze(Promise.resolve("ok"));
        const bi = BigInt(new Date(1670139203496));
        let errBig = "";
        let errSym = "";
        let errMulti = "";
        let errFreeze = "";
        try { new Date(1n); } catch (e) { errBig = e.name; }
        try { new Date(Symbol("x")); } catch (e) { errSym = e.name; }
        try { new Date(2020, 1n); } catch (e) { errMulti = e.name; }
        try { p.extra = 123; } catch (e) { errFreeze = e.name; }
        console.log(JSON.stringify([Object.isFrozen(p), bi.toString(), errBig, errSym, errMulti, errFreeze]));
        """
        r = run_js(code)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            json.loads(r.stdout.strip()),
            [True, "1670139203496", "TypeError", "TypeError", "TypeError", "TypeError"],
        )

    def test_prepare_stack_trace_escapes_across_tests_and_mutated_error_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "review_fixes.test.js"
            f.write_text(
                """
                it("installs prepareStackTrace closure", () => {
                  const tag = { prefix: "CUSTOM:" };
                  Error.prepareStackTrace = (err, frames) => `${tag.prefix}${err.message}:${frames.length}`;
                  expect(new Error("one").stack.startsWith("CUSTOM:one:")).toBe(true);
                });

                it("reuses escaped prepareStackTrace safely in next test", () => {
                  const s = new Error("two").stack;
                  expect(s.startsWith("CUSTOM:two:")).toBe(true);
                  Error.prepareStackTrace = undefined;
                });

                it("matches overridden native Error message in toThrow", () => {
                  expect(() => {
                    const e = new Error("initial");
                    Object.defineProperty(e, "message", { value: "updated-msg", configurable: true });
                    throw e;
                  }).toThrow("updated-msg");
                });
                """
            )
            r = run_blood(["--json", str(f)])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            report = json.loads(r.stdout)
            self.assertEqual((report["passed"], report["failed"]), (3, 0), report)

    def test_replace_builtin_callback_and_each_labels_and_context_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            test_file = Path(tmp) / "wave3.test.js"
            test_file.write_text(
                """
                const seen = [];
                describe("Outer", () => {
                  describe("Inner", () => {
                    beforeEach(({ task, skip }) => {
                      const chain = [];
                      let s = task.suite;
                      while (s) { chain.unshift(s.name); s = s.suite; }
                      seen.push([...chain, task.name].join(" > "));
                      if (task.name === "should skip me") {
                        skip();
                      }
                    });

                    it("runs normal", () => {
                      expect("a%20b%2Fc".replace(/%[0-9A-Fa-f]{2}/g, decodeURIComponent)).toBe("a b/c");
                    });

                    it("should skip me", () => {
                      throw new Error("must not run");
                    });
                  });
                });

                describe.each([[{ a: 1 }], [[1, 2]]])("row %j", (val) => {
                  it("checks label", () => {
                    expect(typeof val).toBe("object");
                  });
                });
                """
            )
            r = run_blood(["--json", str(test_file)])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            report = json.loads(r.stdout)
            self.assertEqual(report["passed"], 3)
            self.assertEqual(report["failed"], 0)
            self.assertEqual(report["skipped"], 1)

    def test_vitest_tothrow_prototype_message_getter_and_ava_custom_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            vitest_file = Path(tmp) / "getter.test.js"
            vitest_file.write_text(
                """
                import { describe, it, expect } from "vitest";
                class CustomErr extends Error {
                  constructor(parts) {
                    super();
                    this.parts = parts;
                  }
                  get message() {
                    return JSON.stringify(this.parts);
                  }
                }
                describe("getter", () => {
                  it("matches sync getter", () => {
                    expect(() => { throw new CustomErr(["a", "b"]); }).toThrow('["a","b"]');
                  });
                  it("matches rejects getter", async () => {
                    await expect(Promise.reject(new CustomErr(["x"]))).rejects.toThrow('["x"]');
                  });
                });
                """
            )
            r = run_blood(["--json", str(vitest_file)])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            report = json.loads(r.stdout)
            self.assertEqual(report["passed"], 2)
            self.assertEqual(report["failed"], 0)

            ava_file = Path(tmp) / "ava_err.test.js"
            ava_file.write_text(
                """
                import test from "ava";
                class AbortErr extends Error {}
                test("custom subclass instanceOf", (t) => {
                  t.throws(() => { throw new AbortErr("stopped"); }, { instanceOf: AbortErr });
                });
                """
            )
            r2 = run_blood(["--json", str(ava_file)])
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            report2 = json.loads(r2.stdout)
            self.assertEqual(report2["passed"], 1)
            self.assertEqual(report2["failed"], 0)


if __name__ == "__main__":
    unittest.main()
