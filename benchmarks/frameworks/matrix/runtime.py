"""List exposed names on the actual original runners. This never awards parity."""

import json
import os
import subprocess as sp
from pathlib import Path
from tempfile import TemporaryDirectory
from sources import BASE, PINS, RUNNERS
from compare import reference

TOOLING = BASE / "tools"
HEADER = """
import {writeFileSync} from "node:fs"
let out={}
function names(name, obj, own = false) {
  if (obj == null) return
  const keys = new Set()
  for (let v = obj; v && v!==Object.prototype && v!==Function.prototype; v=Object.getPrototypeOf(v)){
    for (const k of Object.getOwnPropertyNames(v)) {
      if (['caller','callee','arguments','prototype','constructor','__esModule'].includes(k)) continue
      if (typeof v==='function' && (k==='length'||k==='name')) continue
      keys.add(k)
    }
    if (own) break
  }
  out[name]=Array.from(keys).sort()
}
function save(){writeFileSync("runtime.json",JSON.stringify(out,null,2))}
"""


def script(api):
    if api in ("jest", "vitest", "rstest", "bun"):
        module, util = {
            "vitest": ("vitest", "vi"),
            "jest": ("@jest/globals", "jest"),
            "rstest": ("@rstest/core", "rs"),
            "bun": ("bun:test", "jest"),
        }[api]
        return (
            HEADER
            + f'''
import * as A from "{module}"
names("exports",A)
for (const k of ["test","describe","it","expect","jest","vi","rs","rstest","mock","assert","bench"]) names(k,A[k])
const h = (t)=>{{
  if(t)names("t",t)
  names("matcher", A.expect(1))
  names("asym",A.expect.not)
  const fn = A.{util}.fn()
  names("Mock",fn)
  names("MockState",fn.mock)
  save()
}}
A.test("surface",{("() => h()" if api in ("jest", "bun") else "h")})
'''
        )
    if api == "deno":
        return (
            HEADER
            + """
names("test",Deno.test)
names("bench",Deno.bench)
Deno.test("surface", t=>{names("t",t); save()})
"""
        )
    if api == "ava":
        return (
            HEADER
            + """
import test, * as A from "ava"
names("exports",A)
names("test",test)
names("serial",test.serial)
test("surface", async t=> {
 names("t", t)
 const attempt=await t.try(x=>x.pass())
 names("attempt",attempt)
 attempt.commit()
 save()
})
"""
        )
    if api == "node":
        return (
            HEADER
            + """
import * as A from "node:test"
import * as R from "node:test/reporters"
import * as Q from "node:assert/strict"
names("exports",A)
names("test",A.test)
names("describe",A.describe)
names("reporter",R)
names("assertSetup",A.assert)
names("mock",A.mock)
names("propertyContext",A.mock.property({x:1},"x",3).mock)
A.mock.restoreAll()
names("tracker",new Q.CallTracker())
names("assert",Q)
names("mockTimers",A.mock.timers)
names("mockContext",A.mock.fn().mock)
names("snapshot",A.snapshot)
A.describe("suite",s=>{
 names("suite",s)
 A.test("surface",t=>{names("t",t);names("tassert",t.assert);save()})
})
"""
        )
    if api == "mocha":
        return (
            HEADER
            + """
import Mocha, * as A from "mocha"
names("exports",A); names("describe",describe);names("it",it); names("reporters",Mocha.reporters)
for (const style of ["bdd","tdd","qunit","exports"]) {
 const m = new Mocha({ui:style})
 const context = {}
 m.suite.emit("pre-require",context,"test.mjs",m)
 names(style==="exports"?"exportsInterface":style,context, true)
}
names("api",Mocha.prototype)
describe("suite",function(){
 names("suite",this)
 it("surface",function(){names("t",this);names("runnable",this.test);save()})
})
"""
        )


if __name__ == "__main__":
    for api in PINS:
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "node_modules").symlink_to(RUNNERS)
            (folder / "package.json").write_text('{"type":"module"}')
            name = "surface.test.mjs"
            (folder / name).write_text(script(api))
            cmd = reference(api, name, TOOLING)
            if api == "deno":
                cmd.insert(-1, "--allow-write=runtime.json")
            p = sp.run(
                cmd,
                cwd=folder,
                env={
                    "HOME": str(folder),
                    "PATH": os.environ["PATH"],
                    "DENO_NO_UPDATE_CHECK": "1",
                    "NO_COLOR": "1",
                },
                capture_output=True,
                text=True,
                timeout=40,
            )
            (BASE / "logs" / (api + ".runtime")).write_text(p.stdout + "\n" + p.stderr)
            if p.returncode != 0 or not (folder / "runtime.json").exists():
                print(api, "blocked", p.returncode, (p.stdout + "\n" + p.stderr)[:200], flush=True)
                raise ValueError("failed inventory for " + api)
            data = json.loads((folder / "runtime.json").read_text())
            print(api, {k: len(v) for k, v in data.items()}, flush=True)
            (BASE / "public" / (api + ".runtime.json")).write_text(json.dumps(data, indent=2))
