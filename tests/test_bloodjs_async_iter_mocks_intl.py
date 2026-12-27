"""Differential tests for custom async iterators and Buffer/TypedArray mock matchers."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class AsyncIterMocksIntl(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def run_cli(self, tool, *args, status=0, env_extra=None):
        env = {"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"}
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            [tool, *args], cwd=self.root, capture_output=True, text=True, timeout=15, env=env
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def check_script_parity(self, source):
        if not NODE:
            self.skipTest("Node 24 required for differential parity")
        script = self.root / "case.mjs"
        script.write_text(source)
        expected = self.run_cli(NODE, script).stdout
        actual = self.run_cli(ROOT / "bloodjs", script.name).stdout
        self.assertEqual(actual, expected)

    def check_vitest(self, source, passed, errors=(), runner="bloodjs"):
        path = self.root / "case.test.ts"
        path.write_text('import {test, expect, vi} from "vitest";\n' + source)
        if runner == "bloodjs":
            proc = self.run_cli(ROOT / "bloodjs", "--test", "--json", path.name, status=int(bool(errors)))
            report = json.loads(proc.stdout)
            self.assertEqual(
                [report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                ["bloodjs", 1, passed, len(errors), 0],
                report,
            )
            self.assertEqual(len(report["errors"]), len(errors), report)
            for expected, actual in zip(errors, report["errors"]):
                self.assertIn(expected, actual, report)
        else:
            proc = self.run_cli(ROOT / "bloodtest", "--blood", path.name, status=int(bool(errors)))
            if errors:
                combined = proc.stdout + proc.stderr
                for expected in errors:
                    self.assertIn(expected, combined, proc)

    def test_custom_async_iterator_parity_with_node(self):
        self.check_script_parity(r"""
async function main() {
const out = [];

// 1. Plain object with async next()
const asyncObj = {
  [Symbol.asyncIterator]() {
    let i = 0;
    return {
      async next() {
        if (i < 3) return { value: i++ * 10, done: false };
        return { value: undefined, done: true };
      }
    };
  }
};
const r1 = [];
for await (const x of asyncObj) r1.push(x);
out.push(["asyncObj", r1]);

// 2. Plain object with sync next() returning { value, done }
const syncNextObj = {
  [Symbol.asyncIterator]() {
    let i = 1;
    return {
      next() {
        return i <= 3 ? { value: i++, done: false } : { value: undefined, done: true };
      }
    };
  }
};
const r2 = [];
for await (const x of syncNextObj) r2.push(x);
out.push(["syncNextObj", r2]);

// 3. Class instance with private field and return() hook on break
let closed = false;
class Counter {
  #limit;
  constructor(limit) { this.#limit = limit; }
  [Symbol.asyncIterator]() {
    let n = 0;
    const limit = this.#limit;
    return {
      next: () => n < limit
        ? Promise.resolve({ value: n++, done: false })
        : Promise.resolve({ value: undefined, done: true }),
      async return() {
        closed = true;
        return { value: undefined, done: true };
      }
    };
  }
}
const r3 = [];
for await (const x of new Counter(10)) {
  r3.push(x);
  if (x === 2) break;
}
out.push(["classBreak", r3, closed]);

// 4. break without return() method succeeds cleanly
const noReturn = {
  [Symbol.asyncIterator]() {
    let n = 0;
    return {
      async next() { return { value: n++, done: false }; }
    };
  }
};
const r4 = [];
for await (const x of noReturn) {
  r4.push(x);
  if (r4.length === 2) break;
}
out.push(["noReturnBreak", r4]);

// 5. Rejected next() caught in try/catch
const rejecting = {
  [Symbol.asyncIterator]() {
    let n = 0;
    return {
      async next() {
        if (n++ === 1) throw new Error("async boom");
        return { value: 7, done: false };
      }
    };
  }
};
const r5 = [];
let err5 = "";
try {
  for await (const x of rejecting) r5.push(x);
} catch (e) {
  err5 = e.message;
}
out.push(["reject", r5, err5]);

// 6. Sync throw from next() caught in try/catch
const syncThrow = {
  [Symbol.asyncIterator]() {
    let n = 0;
    return {
      next() {
        if (n++ === 1) throw new Error("sync boom");
        return { value: 9, done: false };
      }
    };
  }
};
const r6 = [];
let err6 = "";
try {
  for await (const x of syncThrow) r6.push(x);
} catch (e) {
  err6 = e.message;
}
out.push(["syncThrow", r6, err6]);

// 7. yield* delegation over custom async iterator with return forwarding
let delegClosed = false;
const delegTarget = {
  [Symbol.asyncIterator]() {
    let i = 0;
    return {
      async next(v) {
        if (i < 3) return { value: `${i++}:${v}`, done: false };
        return { value: "done", done: true };
      },
      async return(v) {
        delegClosed = true;
        return { value: v, done: true };
      }
    };
  }
};
async function* wrap() {
  yield* delegTarget;
}
const g = wrap();
const d1 = await g.next("ignored");
const d2 = await g.next("ok");
const d3 = await g.return("stop");
out.push(["delegate", d1, d2, d3, delegClosed]);

// 8. Custom iterator whose next getter is read only once (GetIterator caching)
let nextReads = 0;
const cachedNext = {
  [Symbol.asyncIterator]() {
    let i = 0;
    return {
      get next() {
        nextReads++;
        return async () => i < 2 ? { value: i++, done: false } : { value: undefined, done: true };
      }
    };
  }
};
const r8 = [];
for await (const x of cachedNext) r8.push(x);
out.push(["nextReads", r8, nextReads]);

// 9. throw inside for-await body triggers return() and keeps body error
let bodyThrowClosed = false;
const bodyThrowIter = {
  [Symbol.asyncIterator]() {
    let i = 0;
    return {
      async next() { return { value: i++, done: false }; },
      async return() {
        bodyThrowClosed = true;
        return { value: undefined, done: true };
      }
    };
  }
};
let bodyErr = "";
try {
  for await (const x of bodyThrowIter) {
    throw new Error("body failure");
  }
} catch (e) {
  bodyErr = e.message;
}
out.push(["bodyThrow", bodyThrowClosed, bodyErr]);

// 10. Closure returning custom iterator with thenable next()
function makeThenableIterable() {
  return {
    [Symbol.asyncIterator]() {
      let i = 0;
      return {
        next() {
          const val = i < 2 ? { value: i++ + 100, done: false } : { value: undefined, done: true };
          return { then(resolve) { resolve(val); } };
        }
      };
    }
  };
}
const r10 = [];
for await (const x of makeThenableIterable()) r10.push(x);
out.push(["thenable", r10]);

console.log(JSON.stringify(out));
}
main();
""")

    def test_custom_async_iterator_vitest_and_bloodtest(self):
        source = """
            test("custom async iterator in vitest and bloodtest", async () => {
                let closed = false;
                const iterable = {
                    [Symbol.asyncIterator]() {
                        let i = 0;
                        return {
                            async next() {
                                if (i < 3) return { value: i++, done: false };
                                return { value: undefined, done: true };
                            },
                            async return() {
                                closed = true;
                                return { value: undefined, done: true };
                            }
                        };
                    }
                };
                const seen: number[] = [];
                for await (const n of iterable) seen.push(n);
                expect(seen).toEqual([0, 1, 2]);
                expect(closed).toBe(false);

                const again: number[] = [];
                for await (const n of iterable) {
                    again.push(n);
                    break;
                }
                expect(again).toEqual([0]);
                expect(closed).toBe(true);
            });
            test("rejection propagates from custom async iterator", async () => {
                const bad = {
                    [Symbol.asyncIterator]() {
                        return { async next() { throw new Error("iter fail"); } };
                    }
                };
                for await (const _x of bad) {
                    expect(true).toBe(false);
                }
            });
        """
        for runner in ("bloodjs", "bloodtest"):
            with self.subTest(runner=runner):
                self.check_vitest(source, 1, ["iter fail"], runner=runner)

    def test_buffer_and_typed_array_mock_matchers(self):
        source = """
            test("Buffer and Uint8Array match inside mock matchers", () => {
                const fn = vi.fn();
                fn({
                    attachments: [{ content: Buffer.from("abc"), tag: "ok" }],
                    raw: new Uint8Array([0, 1, 2, 3, 4]).subarray(1, 4),
                    i16: new Int16Array([-1, 2]),
                    u16: new Uint16Array([1, 2]),
                    i32: new Int32Array([-10, 20]),
                    u32: new Uint32Array([10, 20]),
                    f32: new Float32Array([1.5, NaN]),
                    f64: new Float64Array([3.25, NaN]),
                    bi64: new BigInt64Array([1n, -2n]),
                    bu64: new BigUint64Array([1n, 2n]),
                    dv: new DataView(new Uint8Array([9, 8, 7, 6]).buffer, 1, 2),
                });

                expect(fn).toHaveBeenCalledWith(expect.objectContaining({
                    attachments: [{ content: Buffer.from("abc"), tag: "ok" }],
                    raw: new Uint8Array([1, 2, 3]),
                    i16: new Int16Array([-1, 2]),
                    u16: new Uint16Array([1, 2]),
                    i32: new Int32Array([-10, 20]),
                    u32: new Uint32Array([10, 20]),
                    f32: new Float32Array([1.5, NaN]),
                    f64: new Float64Array([3.25, NaN]),
                    bi64: new BigInt64Array([1n, -2n]),
                    bu64: new BigUint64Array([1n, 2n]),
                    dv: new DataView(new Uint8Array([8, 7]).buffer),
                }));

                expect(fn).toHaveBeenLastCalledWith(expect.objectContaining({
                    attachments: expect.arrayContaining([
                        expect.objectContaining({ content: Buffer.from("abc") }),
                    ]),
                }));

                expect(fn).toHaveBeenNthCalledWith(1, expect.objectContaining({
                    raw: new Uint8Array([1, 2, 3]),
                }));

                // Tag parity: Buffer !== Uint8Array, Uint16Array !== Uint8Array
                expect(fn).not.toHaveBeenCalledWith(expect.objectContaining({
                    attachments: [{ content: new Uint8Array([97, 98, 99]), tag: "ok" }],
                }));
                expect(fn).not.toHaveBeenCalledWith(expect.objectContaining({
                    raw: Buffer.from([1, 2, 3]),
                }));
                expect(fn).not.toHaveBeenCalledWith(expect.objectContaining({
                    u16: new Int16Array([1, 2]),
                }));
                expect(fn).not.toHaveBeenCalledWith(expect.objectContaining({
                    u16: new Uint16Array([1, 3]),
                }));
            });

            test("failure propagates on mismatched Buffer content", () => {
                const fn = vi.fn();
                fn({ content: Buffer.from("abc") });
                expect(fn).toHaveBeenCalledWith(expect.objectContaining({ content: Buffer.from("xyz") }));
            });

            test("failure propagates on Buffer vs Uint8Array tag mismatch", () => {
                const fn = vi.fn();
                fn(Buffer.from("abc"));
                expect(fn).toHaveBeenCalledWith(new Uint8Array([97, 98, 99]));
            });
        """
        for runner in ("bloodjs", "bloodtest"):
            with self.subTest(runner=runner):
                self.check_vitest(
                    source,
                    1,
                    ["toHaveBeenCalledWith", "toHaveBeenCalledWith"],
                    runner=runner,
                )


if __name__ == "__main__":
    unittest.main()
