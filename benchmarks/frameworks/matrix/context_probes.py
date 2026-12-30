"""Probe context properties, functions, Node mock tracking and per-test options."""

from probes import add, surface


def context_probes():
    for fw in ["vitest", "rstest", "bun", "node", "deno"]:
        bodies = {
            "name": "check(t.name.slice(0,2)===pick('bt','no'));",
            "fullName": "check(t.fullName.slice(0,2)===pick('bt','no'));",
            "origin": "check(t.origin.endsWith('surface.test.mjs')===!defect);",
            "filePath": "check(t.filePath.endsWith('surface.test.mjs')===!defect);",
            "parent": "check((t.parent===undefined)===!defect);",
            "signal": "check(t.signal.aborted===defect);",
            "attempt": "check(typeof t.attempt===pick('number','string'));",
            "tags": "check(Array.isArray(t.tags)===!defect);",
            "workerId": "check((typeof t.workerId==='number' && t.workerId>0)===!defect);",
            "task": "check(t.task.name.slice(0,2)===pick('bt','no'));",
            "expect": "t.expect(pick(7,8)).toBe(7);",
            "plan": "t.plan(pick(1,2)); t.assert.ok(true);",
            "assert": "t.assert.strictEqual(pick(1,2),1);",
            "waitFor": "let n=0; await t.waitFor(()=>{if(++n<2)throw Error('again')},{interval:2,timeout:500});check(n===pick(2,3));",
            "mock": "const f=t.mock.fn(n=>n+1);check(f(2)===pick(3,4));",
            "annotate": 'const result = await t.annotate("note");check((result!=null)===!defect);',
        }
        for k, cmd in bodies.items():
            if k not in surface(fw, "t"):
                continue
            if fw == "bun":
                code = (
                    'test.extend({value: 1})("CASE_ID",async ({task,expect,signal,annotate})=>{const t={task,expect,signal,annotate};'
                    + cmd
                    + "});"
                )
                add(fw, "t." + k, code, "context", standalone=True)
            else:
                add(fw, "t." + k, cmd, "context")
    for key, body in {
        "fn": "const f=m.fn(n=>n*2);check(f(2)===pick(4,5));",
        "getter": 'const o={get x(){return 1}}; m.getter(o,"x",()=>7);check(o.x===pick(7,8));',
        "setter": 'let y=0;const o={set x(a){y=a}}; m.setter(o,"x",a=>{y=a+3}); o.x=4;check(y===pick(7,8));',
        "method": 'const o={x:()=>1};m.method(o,"x",()=>7); check(o.x()===pick(7,8));',
        "property": 'const o={x:1};m.property(o,"x",7);check(o.x===pick(7,8));',
        "reset": 'const o={x:()=>1};m.method(o,"x",()=>7);m.reset();check(o.x()===pick(1,7));',
        "restoreAll": 'const o={x:()=>1};m.method(o,"x",()=>7);m.restoreAll();check(o.x()===pick(1,7));',
    }.items():
        add("node", "mock." + key, "const m=t.mock;" + body, "context")
    for key, body in {
        "callCount": "f();check(f.mock.callCount()===pick(1,2));",
        "calls": "f(1,2);check(f.mock.calls[0].arguments[1]===pick(2,1));",
        "mockImplementation": "f.mock.mockImplementation(()=>2);check(f()===pick(2,1));",
        "mockImplementationOnce": "f.mock.mockImplementationOnce(()=>2);check(f()===2 && f()===pick(1,2));",
        "resetCalls": "f();f.mock.resetCalls();check(f.mock.callCount()===pick(0,1));",
        "restore": "f.mock.mockImplementation(()=>2);f.mock.restore();check(f()===pick(1,2));",
    }.items():
        add("node", "mockFn.mock." + key, "const f=t.mock.fn(()=>1);" + body, "context")
    for key, body in {
        "enable": "check(Date.now()===pick(123,456));",
        "setTime": "m.setTime(456); check(Date.now()===pick(456,123));",
        "tick": "let n=1;setTimeout(()=>{n++},5);m.tick(8);check(n===pick(2,1));",
        "reset": "m.reset();check((Date.now()>1000)===!defect);",
        "runAll": "let n=1;setTimeout(()=>{n++},5);m.runAll();check(n===pick(2,1));",
    }.items():
        add(
            "node",
            "mock.timers." + key,
            'const m=t.mock.timers; m.enable({apis:["Date","setTimeout"],now:123});' + body,
            "context",
        )
    for key, body in {
        "timeout": "this.timeout(321); check(this.timeout()===pick(321,320));",
        "slow": "this.slow(24);check(this.slow()===pick(24,22));",
        "retries": "this.retries(1);check(this.retries()===pick(1,0));",
        "test": 'check(this.test.title.slice(0,2)===pick("bt","no"));',
        "runnable": "check((this.runnable()===this.test)===!defect);",
    }.items():
        add(
            "mocha",
            "this." + key,
            'it("CASE_ID",function(){' + body + "});",
            "mocha-context",
            standalone=True,
        )
    for key, expr in {
        "title": 'r.title.slice(0,2)==="bt"',
        "fullTitle": "r.fullTitle()===r.title",
        "titlePath": 'r.titlePath().join("")===r.title',
        "type": 'r.type==="test"',
        "pending": "r.pending===false",
        "file": 'r.file.endsWith("surface.test.mjs")',
        "currentRetry": "r.currentRetry()===0",
        "isPending": "!r.isPending()",
        "isPassed": "r.isPassed()===false",
        "isFailed": "r.isFailed()===false",
        "parent": "r.parent.root===true",
        "ctx": "r.ctx===this",
        "fn": 'typeof r.fn==="function"',
        "body": 'typeof r.body==="string"',
        "async": "!r.async",
        "sync": "!!r.sync",
        "slow": "r.slow(20).slow()===20",
        "timeout": "r.timeout(500).timeout()===500",
        "retries": "(r.retries(0),r.retries()===0)",
    }.items():
        add(
            "mocha",
            "this.test." + key,
            'it("CASE_ID",function(){const r=this.test;check((' + expr + ")===!defect);});",
            "mocha-context",
            standalone=True,
        )
    for key in ["test", "it"]:
        for fw in ["vitest", "jest", "bun", "rstest", "node", "mocha"]:
            if fw == "mocha" and key == "test":
                continue
            add(fw, key, f'{key}("CASE_ID",()=>{{check(!defect)}});', "registration", key, standalone=True)
    add("ava", "test", 'test("CASE_ID", t=>t.true(!defect));', "registration", standalone=True)
    add("ava", "test.serial", 'test.serial("CASE_ID", t=>t.true(!defect));', "registration", standalone=True)
    add("deno", "Deno.test", 'Deno.test("CASE_ID", ()=>{check(!defect)});', "registration", standalone=True)
    for fw in ["vitest", "jest", "bun", "rstest", "node", "mocha"]:
        for key in ("describe", "suite", "context", "fdescribe"):
            if key == "suite" and fw == "mocha":
                continue
            if (
                key != "describe"
                and key not in surface(fw, "exports")
                and not (key == "context" and fw == "mocha")
            ):
                continue
            case = "it" if fw == "mocha" else "test"
            add(
                fw,
                key,
                f'{key}("basket",()=>{{{case}("CASE_ID",()=>{{check(!defect)}})}});',
                "registration",
                "" if key == "context" else key,
                standalone=True,
            )
    add(
        "node",
        "getTestContext",
        'test("CASE_ID",t=>{check((getTestContext()===t)===!defect)});',
        "registration",
        "getTestContext",
        standalone=True,
    )
    for fw in ["node", "jest", "mocha", "bun"]:
        case = "it" if fw == "mocha" else "test"
        sig = "t,done" if fw == "node" else "done"
        body = 'setTimeout(()=>{ if(defect) done(Error("BT_CONTRACT")); else done() },3)'
        add(fw, "callback.done", f'{case}("CASE_ID",({sig})=>{{{body}}});', "registration", standalone=True)
    for fw in ["vitest", "bun", "rstest", "jest", "mocha", "node", "deno", "ava"]:
        reg = {"mocha": "it", "deno": "Deno.test"}.get(fw, "test")
        tag = {
            "vitest": "fails",
            "bun": "failing",
            "jest": "failing",
            "rstest": "fails",
            "ava": "failing",
            "node": "expectFailure",
        }.get(fw)
        if tag:
            inv = "t=>t.true(defect)" if fw == "ava" else "()=>{check(defect)}"
            add(fw, reg + "." + tag, f'{reg}.{tag}("CASE_ID",{inv});', "registration", standalone=True)
        for hook in ["before", "after", "beforeEach", "afterEach", "beforeAll", "afterAll"]:
            if fw == "deno":
                if hook not in surface(fw, "test"):
                    continue
                h = "Deno.test." + hook
            elif fw == "ava":
                if hook not in surface(fw, "test"):
                    continue
                h = "test." + hook
            elif fw == "mocha":
                if hook not in surface("mocha", "bdd"):
                    continue
                h = hook
            else:
                if hook not in surface(fw, "exports"):
                    continue
                h = hook
            imp = h if "." not in h else ""
            if hook.startswith("before"):
                if fw == "ava":
                    code = f'let n=0; {h}(()=>{{n++}}); test("CASE_ID",t=>t.is(n,pick(1,0)));'
                else:
                    code = f'let n=0; {h}(()=>{{n++}}); {reg}("CASE_ID",()=>{{check(n===pick(1,0))}});'
                add(fw, h, code, "hooks", imp, standalone=True)
            elif hook == "afterEach" and fw in ("vitest", "jest", "rstest", "node", "bun", "deno", "ava"):
                if fw == "ava":
                    continue
                else:
                    code = f'let n=0; {h}(()=>{{check(n===pick(1,0))}}); {reg}("CASE_ID",()=>{{n++}});'
                add(fw, h, code, "hooks", imp, standalone=True)

    add(
        "node",
        "test.assert.register",
        'assert.register("amount",n=>check(n===7));test("CASE_ID",t=>t.assert.amount(pick(7,8)));',
        "property",
        "assert",
        standalone=True,
    )
    for key, body in {
        "accessCount": "void o.x;check(m.accessCount()===pick(1,2));",
        "accesses": 'void o.x;o.x=9;check(m.accesses[0].value===7 && m.accesses[1].type==="set" && m.accesses[1].value===pick(9,8));',
        "mockImplementation": "m.mockImplementation(3);check(o.x===pick(3,4));",
        "mockImplementationOnce": "m.mockImplementationOnce(3);check(o.x===3 && o.x===pick(7,8));",
        "resetAccesses": "void o.x;m.resetAccesses();check(m.accessCount()===pick(0,1));",
        "restore": "m.restore();check(o.x===pick(1,2));",
    }.items():
        add(
            "node",
            "mockProperty.mock." + key,
            'const o={x:1};const m=t.mock.property(o,"x",7).mock;' + body,
            "property",
        )
    for key, body in {
        "calls": "check(f(4)===pick(5,6));",
        "getCalls": "f(4);check(c.getCalls(f)[0].arguments[0]===pick(4,5));",
        "report": "check(c.report().length===pick(1,0));",
        "reset": "f(4);c.reset(f);check(c.getCalls(f).length===pick(0,1));",
        "verify": "if(!defect)f(4);c.verify();",
    }.items():
        code = (
            'import assert from "node:assert/strict";test("CASE_ID",()=>{const c=new assert.CallTracker();const f=c.calls(n=>n+1,1);'
            + body
            + "});"
        )
        add("node", "tracker." + key, code, "property", standalone=True)
