"""Property assertions must execute even in a bare expression statement."""

from collections import Counter
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODULES = {"vitest": ("vitest", "vi"), "rstest": ("@rstest/core", "rs")}
PROPERTIES = {
    "ok": "true,false",
    "true": "true,1",
    "false": "false,0",
    "null": "null,undefined",
    "undefined": "undefined,null",
    "NaN": "NaN,0",
    "exist": "0,null",
    "exists": "false,undefined",
    "empty": "[],[3]",
    "callable": "()=>{},{}",
    "extensible": "{},Object.freeze({})",
    "frozen": "Object.freeze({v:1}),{v:1}",
    "sealed": "Object.seal({v:1}),{v:1}",
    "iterable": "[],{}",
    "finite": "3,Infinity",
    "numeric": "0,'0'",
    "Arguments": "(function(){return arguments})(),[]",
    "arguments": "(function(){return arguments})(),[]",
}


def source(fw, body):
    name, util = MODULES[fw]
    return (
        f'''import {{test, expect, assert, {util} as tools}} from "{name}";
import {{defect}} from "./input.mjs";
const pick=(ok,bad)=>defect?bad:ok;
'''
        + body
    )


def properties(fw):
    lines = [
        f'test("{key}",()=>{{ expect(pick({pair})).to.be.{key}; }});' for key, pair in PROPERTIES.items()
    ]
    if fw == "vitest":
        for key, count in (("called", 1), ("calledOnce", 1), ("calledTwice", 2), ("calledThrice", 3)):
            call = "f();" * (count - 1)
            lines.append(
                f'test("{key}",()=>{{ const f=tools.fn(); {call} if(!defect) f();expect(f).to.have.been.{key}; }});'
            )
    lines += [
        'test("not",()=>{expect(pick(false,true)).not.to.be.true})',
        'test("computed",()=>{const name="ok";expect(!defect)[name]})',
        'test("sentinel",()=>{expect(1).toBe(1)})',
        'test.skip("inactive",()=>{throw Error("skipped")})',
    ]
    return source(fw, "\n".join(lines))


CHAIN = """
test("nested",()=>{expect({a:{v:pick(3,4)}}).to.have.nested.property("a.v",3)});
test("literal",()=>{expect({"a.v":pick(3,4),a:{v:5}}).to.have.property("a.v",3)});
test("own",()=>{const o=Object.create({a:1});if(!defect)o.a=2;expect(o).to.have.own.property("a")});
test("deep",()=>{expect([1,{a:pick(2,3)}]).to.deep.equal([1,{a:2}])});
test("duplicate",()=>{expect([1,1,2]).to.have.members(pick([2,1,1],[2,2,1]))});
test("ordering",()=>{expect([1,2]).to.have.ordered.members(pick([1,2],[2,1]))});
test("include",()=>{expect({a:1,b:2}).to.deep.include({a:pick(1,2)})});
test("keys",()=>{assert.hasAnyKeys({a:1},pick(["a","c"],["c","d"]))});
test("no iterator call",()=>{let n=0;const o={[Symbol.iterator](){n++;throw Error("iterated")}};expect(o).to.be.iterable;expect(n).toBe(pick(0,1))});
test("one property read",()=>{let n=0;const o={get x(){n++;return 1}};expect(o).to.have.property("x",1);expect(n).toBe(pick(1,2))});
test("literal length",()=>{expect(function(x,y){}).toHaveLength(pick(2,3))});
test("set",()=>{expect(new Set([2,3])).toContain(pick(3,4))});
test("mock",()=>{const f=tools.fn(x=>x);f(1);expect(f).toHaveBeenCalledWith(pick(1,2))});
test("negated chain",()=>{expect(false).not.to.be.ok.and.equal(pick(true,false))});
test("negated properties",()=>{expect(pick(0,null)).not.to.be.ok.and.be.null});
test("repeated not",()=>{expect(false).not.to.be.ok.and.not.equal(pick(true,false))});
test("kept flag",()=>{expect({a:1}).to.be.deep.ok.and.equal({a:pick(1,2)})});
test("negated by",()=>{const x={n:1},f=()=>x.n+=3;expect(f).to.increase(x,"n").but.not.by(2).and.equal(pick(x,f))});
test("negative",()=>{assert.notDeepEqual({a:1},{a:pick(2,1)})});
test("class prototype",()=>{class C {} expect(C).to.respondTo(pick("toString","missing"))});
test("null prototype",()=>{class C extends null {} expect(pick(C,class {})).not.to.respondTo("toString")});
test("promise",()=>{expect(Promise.resolve()).to.respondsTo(pick("toString","missing"))});
test("promise subclass",()=>{class P extends Promise {} expect(P.resolve()).to.respondTo(pick("valueOf","missing"))});
test("shadowed method",()=>{class C {} C.prototype.toString=pick(null,()=>1);expect(C).not.to.respondTo("toString")});
"""


def deadline(fw):
    timer = "await new Promise(r=>setTimeout(r,defect?190:2));"
    if fw == "ava":
        return (
            'import test from "ava";import {defect} from "./input.mjs";test("deadline",async t=>{t.timeout(65);'
            + timer
            + 't.pass()});test.serial("fast",t=>t.pass());'
        )
    if fw == "jest":
        return (
            'import {test,jest} from "@jest/globals";import {defect} from "./input.mjs";jest.setTimeout(65);test("deadline",async()=>{'
            + timer
            + '});test("fast",()=>{});'
        )
    return source(
        fw, 'tools.setConfig({testTimeout:65});test("deadline",async()=>{' + timer + '});test("fast",()=>{});'
    )


CHANGES = """\
test("reads and calls", () => {
    let n=1, reads=0, calls=0;
    expect(()=>{calls++;n+=pick(3,2)}).to.increase(()=>{reads++;return n}).by(3);
    expect([reads,calls,n]).toEqual([2,1,4]);
});
test("changes by either sign", () => {
    const x={n:5};expect(()=>x.n-=pick(2,1)).to.change(x,"n").by(-2);
});
test("wrong direction", () => {
    const x={n:1};expect(()=>x.n+=pick(-2,2)).to.decrease(x,"n").by(2);
});
test("other amount", () => {
    const x={n:1};expect(()=>x.n+=pick(3,2)).to.increases(x,"n").but.not.by(2);
});
test("no change", () => {
    const x={key:"before"};expect(()=>x.key=pick("before","after")).not.to.change(x,"key");
});
test("getter", () => {
    let n=2;assert.changesBy(()=>n+=pick(2,3),()=>n,2);
});
test("assert object", () => {
    const x={n:1};assert.decreasesButNotBy(()=>x.n-=pick(3,2),x,"n",2);
});
test("strict direction", () => {
    const x={n:1};assert.increasesButNotBy(()=>x.n+=pick(3,-1),x,"n",2);
});
test("unaffected", () => {
    const x={n:1};expect.assertions(1);expect(()=>x.n++).to.increase(x,"n").by(1);
});
test.skip("inactive", () => {throw Error("unexpected")});
"""


class NativeContracts(unittest.TestCase):
    def exercise(self, fw, text, failing, *, passing=(), skipped=(), message=None):
        with TemporaryDirectory() as work:
            folder = Path(work)
            entry = folder / "contract.test.mjs"
            entry.write_text(text)
            (folder / "package.json").write_text('{"type":"module"}')
            for defect in (False, True, False):
                (folder / "input.mjs").write_text(f"export const defect={json.dumps(defect)};")
                desired = Counter((k, "failed" if defect else "passed") for k in failing)
                desired.update((k, "passed") for k in passing)
                desired.update((k, "skipped") for k in skipped)
                for tool, flags in [
                    ("bloodtest", ["--blood", "--json", "--test-ids"]),
                    ("bloodjs", ["--test", "--vitest-cases"]),
                ]:
                    with self.subTest(fw=fw, tool=tool, defect=defect):
                        if fw in ("jest", "bun"):
                            flags += ["--framework", fw]
                        exe = Path(os.environ.get(tool.upper() + "_BIN", ROOT / tool))
                        proc = subprocess.run(
                            [exe, *flags, entry.name],
                            cwd=folder,
                            env={"HOME": work, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                            capture_output=True,
                            text=True,
                            timeout=12,
                        )
                        payload = json.loads(proc.stdout)
                        summary = payload.get("summary", payload)
                        self.assertEqual(summary["engine"], "bloodjs", summary)
                        rows = (
                            payload["tests"]
                            if tool == "bloodtest"
                            else [t for rep in payload["reports"] for t in rep["tests"]]
                        )
                        actual = Counter((" > ".join(row["titles"]), row["status"]) for row in rows)
                        self.assertEqual(
                            actual, desired, (summary["errors"][:3], actual - desired, desired - actual)
                        )
                        self.assertEqual(proc.returncode, int(defect), summary)
                        self.assertEqual(summary["files"], 1)
                        for status in ("passed", "failed", "skipped"):
                            self.assertEqual(
                                summary[status], sum(n for (_, s), n in desired.items() if s == status)
                            )
                        self.assertEqual(len(summary["errors"]), len(failing) if defect else 0)
                        if defect:
                            for error in summary["errors"]:
                                self.assertNotRegex(
                                    error, r"(?i)unsupported|is not callable|requires (?:an?|one) argument"
                                )
                                if message:
                                    self.assertIn(message, error)
                        self.assertEqual(entry.read_text(), text)

    def test_terminal_assertions_and_negative_controls(self):
        for fw in MODULES:
            names = [*PROPERTIES, "not", "computed"]
            if fw == "vitest":
                names += ["called", "calledOnce", "calledTwice", "calledThrice"]
            self.exercise(fw, properties(fw), names, passing=["sentinel"], skipped=["inactive"])

    def test_chai_change_assertions_and_delta(self):
        names = ["reads and calls", "changes by either sign", "wrong direction", "other amount",
                 "no change", "getter", "assert object", "strict direction"]
        for fw in MODULES:
            self.exercise(fw, source(fw, CHANGES), names, passing=["unaffected"], skipped=["inactive"])

    def test_composed_assertions(self):
        for fw in MODULES:
            names = [line.split('"')[1] for line in CHAIN.splitlines() if line.startswith("test(")]
            self.exercise(fw, source(fw, CHAIN), names)

    def test_real_timeouts(self):
        for fw, msg in [
            ("vitest", "Vitest"),
            ("rstest", "Rstest"),
            ("jest", "Jest"),
            ("ava", "Test timeout exceeded"),
        ]:
            self.exercise(fw, deadline(fw), ["deadline"], passing=["fast"], message=msg)

    def test_custom_ava_timeout_and_clear(self):
        text = """import test from "ava";import {defect} from "./input.mjs";
test.serial("custom", async t=>{t.timeout(45,"cart deadline");await new Promise(r=>setTimeout(r,defect?160:1));t.pass()});
test.serial("clear", async t=>{t.timeout(5);t.timeout.clear();await new Promise(r=>setTimeout(r,20));t.pass()})"""
        self.exercise("ava", text, ["custom"], passing=["clear"], message="cart deadline")

    def test_bun_failure_message(self):
        text = """import {test,expect} from "bun:test";import {defect} from "./input.mjs";
test("intentional",()=>{if(defect)expect().fail("cart mismatch");else expect().pass()});"""
        self.exercise("bun", text, ["intentional"], message="cart mismatch")


if __name__ == "__main__":
    unittest.main()
