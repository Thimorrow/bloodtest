"""Static mocks and mixed TypeScript imports on both BloodJS paths."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULES = {
    "price.ts": "export const total = (n: number) => n * 2",
    "manual.ts": "export const amount = () => 6",
    "__mocks__/manual.ts": "export const amount = () => 7",
    "inventory.ts": "import {amount} from './manual';export const stock=()=>amount()",
    "alias.ts": "import {total} from './price';export const receipt=()=>total(3)",
    "effects.ts": "globalThis.started=(globalThis.started || 0)+1; export const ready=true",
    "profile.json": '{"count":5}',
    "static.cjs": "module.exports = { id: 8 }",
}
TYPESCRIPT = """
import {total} from "./price"
test("static and required exports",()=>{
    const api=require("./price")
    expect(api.total).toBe(total)
    expect(require("./price")).toBe(api)
    expect(require("./profile.json").count).toBe(5)
    expect(require("./static.cjs").id).toBe(8)
    expect(total(4)).toBe(8)
})
test("lazy",()=>{
    expect(globalThis.started).toBeUndefined()
    const first = require("./effects")
    expect(first.ready).toBe(true)
    expect(require("./effects")).toBe(first)
    expect(globalThis.started).toBe(1)
})
test("local binding",()=>{
    const require = (name:string)=>"local:"+name
    expect(require("./absent")).toBe("local:./absent")
})
test("missing",()=>expect(()=>require("./absent")).toThrow())
test.skip("later",()=>{throw Error("must skip")})
"""
FACTORY = """
import {total} from "./price"
import {receipt} from "./alias"
jest.mock("./price",()=>({total:jest.fn((n:number)=>n*3)}))
test("hoisting",()=>{
    expect(receipt()).toBe(9)
    expect(jest.isMockFunction(total)).toBe(true)
    expect(total).toHaveBeenCalledWith(3)
    expect(jest.requireMock("./price").total).toBe(total)
    expect(require("./price").total).toBe(total)
})
test("original",()=>expect(jest.requireActual("./price").total(3)).toBe(6))
"""
MANUAL = """
import {stock} from "./inventory"
jest.mock("./manual")
test("manual",()=>{
    expect(stock()).toBe(7)
    expect(jest.requireMock("./manual").amount()).toBe(7)
    expect(jest.requireActual("./manual").amount()).toBe(6)
})
"""
EXPLICIT = """
import {jest as tools,test,expect} from "@jest/globals"
import {total} from "./price"
tools.mock("./price",()=>({total:tools.fn(()=>100)}))
test("alias",()=>{
  expect(total(4)).toBe(100)
  expect(tools.requireActual("./price").total(4)).toBe(8)
})
"""
SHADOW = """
import {total} from "./price"
function setup(jest: any){
    jest.mock("./price",()=>({total:()=>9}))
}
test("shadow",()=>{
    setup({mock:(name:string,fn:()=>unknown)=>fn()})
    expect(total(2)).toBe(4)
})
"""
FIXTURES = {
    "mixed": (TYPESCRIPT, 4, 1),
    "factory": (FACTORY, 2, 0),
    "manual": (MANUAL, 1, 0),
    "alias": (EXPLICIT, 1, 0),
    "shadow": (SHADOW, 1, 0),
}


def write_source(root, source):
    (root / "package.json").write_text('{"scripts":{"test":"jest"}}')
    for path, body in MODULES.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body)
    entry = root / "price.test.ts"
    entry.write_text(source)
    return entry


class JestLinking(unittest.TestCase):
    def invoke(self, root, entry, passing, failing, skipped, failed_title=None, explicit=False):
        for binary, flags in [
            ("bloodtest", ["--blood", "--json", "--test-ids"]),
            ("bloodjs", ["--test", "--vitest-cases"]),
        ]:
            if explicit:
                flags += ["--framework", "jest"]
            with self.subTest(binary=binary, explicit=explicit):
                proc = subprocess.run(
                    [ROOT / binary, *flags, entry],
                    text=True,
                    capture_output=True,
                    timeout=12,
                    cwd=root,
                    env={"HOME": str(root), "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                )
                data = json.loads(proc.stdout)
                r = data.get("summary", data)
                self.assertEqual(proc.returncode, int(failing > 0), r)
                self.assertEqual(
                    [r[k] for k in ("engine", "passed", "failed", "skipped")],
                    ["bloodjs", passing, failing, skipped],
                    r,
                )
                if failed_title:
                    cases = (data["reports"][0] if binary == "bloodjs" else data)["tests"]
                    self.assertEqual(
                        [t["titles"] for t in cases if t["status"] == "failed"], [[failed_title]]
                    )

    def test_graph(self):
        for key, (source, passing, skips) in FIXTURES.items():
            with self.subTest(key=key), TemporaryDirectory() as tmp:
                root = Path(tmp)
                entry = write_source(root, source)
                self.invoke(root, entry, passing, 0, skips)
                self.invoke(root, entry, passing, 0, skips, explicit=True)

    def test_repair(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = write_source(root, FACTORY)
            for price in (2, 4, 2):
                (root / "price.ts").write_text(f"export const total=(n:number)=>n*{price}")
                bad = int(price != 2)
                self.invoke(root, entry, 2 - bad, bad, 0, "original" if bad else None)

    def test_unsupported_syntax_does_not_run_the_unmocked_import(self):
        for mock in (
            'jest.mock("./price",async()=>({total:()=>7}))',
            'const key="./price";jest.mock(key,()=>({total:()=>7}))',
            'jest.mock("./not-a-package",()=>({total:()=>7}))',
        ):
            with self.subTest(mock=mock), TemporaryDirectory() as tmp:
                root = Path(tmp)
                entry = write_source(root, mock + ';test("never",()=>expect(1).toBe(1))')
                self.invoke(root, entry, 0, 1, 0)


if __name__ == "__main__":
    unittest.main()
