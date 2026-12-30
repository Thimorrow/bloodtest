"""Regression checks for native cases that once accepted only the defect."""

from pathlib import Path
import json
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
HEADER = 'import {defect} from "./data.mjs";\n'
BUN = (
    HEADER
    + """
import {test, expect, mock, spyOn} from 'bun:test'
test('instances follow calls', () => {
    const obj = {n: 2, read(){return this.n}}
    const spy = spyOn(obj,"read")
    expect(obj.read()).toBe(2)
    expect(spy.mock.instances[0]).toBe(obj)
    expect(spy.mock.instances).not.toBe(spy.mock.contexts)
    const F = mock(function(n){this.id=n;if(n===2)return {id: 20}})
    const first = new F(1)
    const second = new F(2)
    expect(F.mock.instances[0]===first).toBe(!defect)
    expect(F.mock.instances[1].id).toBe(2)
    expect(F.mock.contexts[1]).toBe(F.mock.instances[1])
    expect(F.mock.results[1].value).toBe(second)
    expect(second.id).toBe(20)
    const ctx = {}
    F.call(ctx,3)
    expect(F.mock.instances[2]).toBe(ctx)
    expect(ctx.id).toBe(3)
    F.mockClear()
    expect(F.mock.instances).toHaveLength(0)
})
test('nullable inverse',()=>{
    expect({id:undefined}).toEqual({id:expect.not.anything()})
    expect(defect?1:null).toEqual(expect.not.anything())
    expect(false).not.toEqual(expect.not.anything())
    expect("four").toEqual(expect.not.any(Number))
})
"""
)

NODE = (
    HEADER
    + """
import {test,describe,beforeEach,afterEach} from 'node:test'
import assert from 'node:assert/strict'
const after=[]
beforeEach(t=>{
    assert.equal(t.passed,false)
    assert.equal(t.error,null)
    assert.ok(t.workerId>0)
})
afterEach(t=>{
    if(t.name==="check")return
    after.push([t.name,t.passed,t.error===null?null:t.error.message])
})
describe("group",{tags:["here","twice","here"]},()=>{
    test("parent",{tags:["twice","there"]},async t=>{
        assert.deepEqual(t.tags,["here","twice","there"])
        assert.equal(Object.isFrozen(t.tags),true)
        await t.test("child", child=>{
            assert.deepEqual(child.tags,["here","twice","there"])
        })
    })
})
test("price",t=>{
    assert.deepEqual(t.tags,[])
    if(defect)throw Error("wrong price")
})
test("check",()=>{
    assert.deepEqual(after,[
        ["child",true,null],["parent",true,null],
        ["price",!defect,defect?"wrong price":null]
    ])
})
"""
)

MOCHA = (
    HEADER
    + """
import {it,beforeEach} from 'mocha'
import assert from 'node:assert/strict'
const fields=[]
beforeEach(function(){
    const t=this.currentTest
    fields.push([t.sync,t.async])
})
it("sync",function read(){ /* keep this text */ assert.equal(this.test.sync,!defect) })
it("async",async function work(){assert.equal(this.test.body,this.test.fn.toString())})
it("done",function check(done){
    assert.deepEqual(fields,[[true,0],[true,0],[false,1]])
    const tests=this.test.parent.tests
    assert.equal(tests[0].body,"function read(){ /* keep this text */ assert.equal(this.test.sync,!defect) }")
    assert.equal(tests[1].body,"async function work(){assert.equal(this.test.body,this.test.fn.toString())}")
    done()
})
"""
)

TIMER = (
    HEADER
    + """
import {test,expect,API} from "SOURCE"
test("automatic ticks",async ()=>{
    const real=setTimeout
    API.useFakeTimers({now:100,shouldAdvanceTime:true,advanceTimeDelta:5})
    try{
        const events=[]
        const cancelled=setTimeout(()=>events.push("cancelled"),5)
        clearTimeout(cancelled)
        setTimeout(()=>events.push("elapsed"),15)
        await new Promise(resolve=>real(resolve,60))
        expect(events).toEqual(["elapsed"])
        expect(Date.now()>=115).toBe(!defect)
    }finally{API.useRealTimers()}
})
test("plain clocks",()=>{
    API.useFakeTimers({now:123})
    try{
        const fired=[]
        setTimeout(()=>fired.push(1),-10)
        API.advanceTimersByTime(0)
        expect(fired).toEqual([1])
        expect(Date.now()).toBe(123)
    }finally{API.useRealTimers()}
})
"""
)


def sources():
    yield "bun", BUN, [["instances follow calls"], ["nullable inverse"]], 2
    yield "node", NODE, [["price"]], 4
    yield "mocha", MOCHA, [["sync"]], 3
    for fw, mod, api in [
        ("vitest", "vitest", "vi"),
        ("rstest", "@rstest/core", "rs"),
        ("bun", "bun:test", "vi"),
    ]:
        yield fw, TIMER.replace("API", api).replace("SOURCE", mod), [["automatic ticks"]], 2


class Guardrails(unittest.TestCase):
    def check(self, fw, source, failures, total):
        with TemporaryDirectory() as work:
            folder = Path(work)
            entry = folder / "regression.test.mjs"
            entry.write_text(source)
            for defect in (False, True, False):
                (folder / "data.mjs").write_text("export const defect=" + str(defect).lower() + ";")
                for binary, args in [
                    ("bloodtest", ["--blood", "--json", "--test-ids"]),
                    ("bloodjs", ["--test", "--vitest-cases"]),
                ]:
                    with self.subTest(fw=fw, case=failures[0], defect=defect, binary=binary):
                        flags = ["--framework", fw] if fw in ("mocha", "bun") else []
                        proc = subprocess.run(
                            [ROOT / binary, *args, *flags, entry],
                            text=True,
                            capture_output=True,
                            env={"HOME": work, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                            cwd=work,
                            timeout=12,
                        )
                        data = json.loads(proc.stdout)
                        report = data.get("summary", data)
                        rows = (data["reports"][0] if binary == "bloodjs" else data)["tests"]
                        expected = failures if defect else []
                        self.assertEqual(proc.returncode, int(bool(expected)), proc)
                        self.assertEqual(
                            [report[k] for k in ("engine", "passed", "failed", "skipped")],
                            ["bloodjs", total - len(expected), len(expected), 0],
                            report,
                        )
                        self.assertEqual(len(rows), total, report)
                        self.assertCountEqual(
                            [row["titles"] for row in rows if row["status"] == "failed"], expected
                        )

    def test_defect_and_repair(self):
        for spec in sources():
            self.check(*spec)


if __name__ == "__main__":
    unittest.main()
