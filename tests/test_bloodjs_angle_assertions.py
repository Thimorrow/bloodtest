"""TypeScript prefix assertions and generic arrow disambiguation."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AngleAssertions(unittest.TestCase):
    def test_value_and_generic_arrow_fault_and_repair(self):
        source = """
            import {test, expect} from "vitest";
            type Text = string;
            let calls = 0;
            const obj = { label: <Text>(
                `message ${++calls}`
            ) };
            const id = <T>(x: T): T => x;
            const arr = <Array<number>>[1, 2];
            const data = <{n: number}>({ n: 9 });
            test("value", () => {
                expect(id(obj.label)).toBe("message 1");
                expect(calls).toBe(1);
                expect((<number>arr[0]) + <number>data.n).toBe(EXPECTED);
            });
        """
        with TemporaryDirectory() as tmp:
            file = Path(tmp, "cast.test.ts")
            for n in (10, 11, 10):
                file.write_text(source.replace("EXPECTED", str(n)))
                for tool, mode in (("bloodjs","--test"), ("bloodtest","--blood")):
                    run = subprocess.run([ROOT / tool, mode, "--json", file], cwd=tmp,
                                         env={"PATH":"", "HOME":tmp}, capture_output=True, timeout=12)
                    result = json.loads(run.stdout)
                    self.assertEqual((run.returncode,result["passed"],result["failed"]),
                                     (int(n==11),int(n==10),int(n==11)), result)

    def test_destructured_signature_in_async_generator_and_cast(self):
        source = """
            import {test, expect} from "vitest";
            async function* run<T>(value:T, opts: {
                handler?: ({first, second}: {first: T; second: number}) => number
            }) {
                yield opts.handler({first:value, second:3});
            }
            test("handler", async () => {
                const iterator = run(4, {handler: ({first,second}) => first + second});
                const item = await iterator.next();
                expect(<number>(item.value)).toBe(7);
            });
        """
        with TemporaryDirectory() as tmp:
            file = Path(tmp, "async.test.ts")
            file.write_text(source)
            proc = subprocess.run([ROOT/"bloodjs","--test","--json",file], cwd=tmp,
                                  capture_output=True, timeout=12)
            self.assertEqual(proc.returncode,0,proc)
            self.assertEqual(json.loads(proc.stdout)["passed"],1)

    def test_invalid_or_untyped_cast_fails(self):
        with TemporaryDirectory() as tmp:
            for name, expr in [("bad.ts","<T>()"), ("bad.ts","<a,b>(1)"),
                               ("bad.ts","<T>"), ("bad.js","<T>(1)")]:
                file = Path(tmp,name)
                file.write_text("const x=" + expr + ";")
                p = subprocess.run([ROOT/"bloodjs","--check",file], cwd=tmp, capture_output=True, timeout=12)
                self.assertNotEqual(p.returncode,0,expr)
