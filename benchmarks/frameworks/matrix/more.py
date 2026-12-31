"""Additional test-surface contracts and negative expectation tests."""

from probes import add, surface, EXPECT, UTILITY


def more():
    add(
        "vitest",
        "t.bench",
        'test("CASE_ID",async ({bench})=>{let n=0;await bench("count",{iterations:10,time:5,warmup:false},()=>{n++}).run();check((n>0)===!defect);});',
        "bench",
        standalone=True,
    )
    for fw in EXPECT:
        add(fw, "expect", "expect(!defect).toBe(true);", "more", "expect")
        for k, arg, good, bad in [
            ("arrayContaining", "[1]", "[2]", "[1]"),
            ("objectContaining", "{a:1}", "{a:2}", "{a:1}"),
            ("stringMatching", "/^a/", "'xa'", "'ab'"),
            ("stringContaining", "'a'", "'bc'", "'abc'"),
            ("closeTo", "1,2", "3", "1.001"),
            ("toBeOneOf", "[1,2]", "3", "1"),
            ("toSatisfy", "x=>x===1", "2", "1"),
            ("arrayOf", "expect.any(Number)", "[1,'x']", "[1,2]"),
            (
                "schemaMatching",
                '{"~standard":{version:1,vendor:"bt",validate:x=> x===1 ? {value:x} : {issues:[{message:"bad"}]}}}',
                "2",
                "1",
            ),
            ("any", "Number", "'x'", "1"),
            ("anything", "", "null", "1"),
        ]:
            if k in surface(fw, "asym"):
                add(
                    fw,
                    "expect.not." + k,
                    f"expect(pick({good},{bad})).toEqual(expect.not.{k}({arg}));",
                    "more",
                    "expect",
                )
        for name, code in {
            "addEqualityTesters": """expect.addEqualityTesters([function(a,b){if(a?.bt&&b?.bt)return a.bt.toLowerCase()===b.bt.toLowerCase()}]);expect({bt:pick("A","X")}).toEqual({bt:"a"});""",
            "extend": """expect.extend({toBeFour(value){return {pass:value===4,message:()=>"BT_EXPECT"}}});expect(pick(4,5)).toBeFour();""",
            "assert": "expect.assert(!defect);",
            "fail": 'if(defect)expect.fail("intentional");else expect(1).toBe(1);',
            "unreachable": 'if(defect)expect.unreachable("intentional");else expect(1).toBe(1);',
        }.items():
            if name in surface(fw, "expect"):
                add(fw, "expect." + name, code, "more", "expect")
        if fw == "bun":
            add(fw, "expect().fail", 'if(defect)expect().fail("bad");else expect().pass();', "more", "expect")
            add(fw, "expect().pass", "expect.assertions(pick(1,2));expect().pass();", "more", "expect")
        if fw in ("vitest", "rstest"):
            ns = UTILITY[fw]
            for k, ops in {
                "called": "if(!defect) f(1);expect(f).called;",
                "calledOnce": "f(1); if(defect)f(2); expect(f).calledOnce;",
                "calledTwice": "f(1);if(!defect)f(2); expect(f).calledTwice;",
                "calledThrice": "f(1);f(2);if(!defect)f(3);expect(f).calledThrice;",
                "calledWith": "f(1);expect(f).calledWith(pick(1,2));",
                "calledOnceWith": "f(1);expect(f).calledOnceWith(pick(1,2));",
                "callCount": "f(1);expect(f).callCount(pick(1,2));",
                "calledBefore": "f();g();expect(f).calledBefore(pick(g,f));",
                "calledAfter": "f();g();expect(g).calledAfter(pick(f,g));",
                "returned": "f(1);expect(f).returned(pick(1,2));",
                "returnedTimes": "f(1);expect(f).returnedTimes(pick(1,2));",
                "returnedWith": "f(1);expect(f).returnedWith(pick(1,2));",
            }.items():
                if k in surface(fw, "matcher"):
                    add(
                        fw,
                        "expect()." + k,
                        f"const f={ns}.fn(x=>x);const g={ns}.fn();" + ops,
                        "chai-mock",
                        "expect " + ns,
                    )
        if fw == "vitest":
            add(fw, "chai", "chai.expect(pick(1,2)).to.equal(1);", "more", "chai")
            add(fw, "createExpect", "createExpect()(pick(1,2)).toBe(1);", "more", "createExpect")
            add(fw, "should", "should();(pick(1,2)).should.equal(1);", "more", "should")
            add(
                fw,
                "vi.defineHelper",
                "const inc=vi.defineHelper(x=>x+1); check(inc(1)===pick(2,3));",
                "more",
                "vi",
            )
        for ns in ["jest", "vi"] if fw == "bun" else [UTILITY[fw]]:
            for k, code in {
                "advanceTimersToNextFrame": "U.useFakeTimers(); try { let n=1; setTimeout(()=>{n++},5); U.advanceTimersToNextFrame(); check(n===pick(2,1)); }finally{U.useRealTimers()}",
                "runAllImmediates": "U.useFakeTimers({legacyFakeTimers:true}); try { let n=0;setImmediate(()=>{n++});U.runAllImmediates(); check(n===pick(1,0)); }finally{U.useRealTimers()}",
                "dynamicImportSettled": "let n=0;import('./data.mjs').then(()=>{n=1}); await U.dynamicImportSettled();check(n===pick(1,2));",
                "hoisted": 'const x=U.hoisted(()=>({n:3}));test("CASE_ID",()=>check(x.n===pick(3,4)));',
                "importActual": "U.mock('./thing.mjs',()=>({n:5}));test('CASE_ID',async()=>{const m=await import('./thing.mjs');const a=await U.importActual('./thing.mjs');check(m.n===5&&a.n===pick(1,5))});",
                "resetModules": "const a=await import('./thing.mjs');U.resetModules(); const b=await import('./thing.mjs');check((a.token!==b.token)===!defect);",
                "mock": "U.mock('./thing.mjs',()=>({n:5}));import {n} from './thing.mjs';test('CASE_ID',()=>check(n===pick(5,1)));",
                "unmock": "U.unmock('./thing.mjs');import {n} from './thing.mjs';test('CASE_ID',()=>check(n===pick(1,5)));",
                "doMock": "U.doMock('./thing.mjs',()=>({n:5}));const a=await import('./thing.mjs');check(a.n===pick(5,1));",
                "doUnmock": "U.doMock('./thing.mjs',()=>({n:5}));const a=await import('./thing.mjs');U.doUnmock('./thing.mjs');const b=await import('./thing.mjs');check(a.n===5 && b.n===pick(1,5));",
                "importMock": "const m=await U.importMock('./thing.mjs');check(U.isMockFunction(m.f)===!defect);",
                "unstable_mockModule": "U.unstable_mockModule('./thing.mjs',()=>({n:5}));const a=await import('./thing.mjs'); check(a.n===pick(5,1));",
                "unstable_unmockModule": "U.unstable_mockModule('./thing.mjs',()=>({n:5}));const a=await import('./thing.mjs');U.unstable_unmockModule('./thing.mjs');const b=await import('./thing.mjs');check(a.n===5&&b.n===pick(1,5));",
                "isolateModulesAsync": "const a=await import('./thing.mjs');let b;await U.isolateModulesAsync(async()=>{b=await import('./thing.mjs')}); check((a.token!==b.token)===!defect);",
            }.items():
                if k not in surface(fw, ns) or (fw == "jest" and k in ("mock", "doMock", "unmock")):
                    continue
                if fw == "bun" and k == "runAllImmediates":
                    code = code.replace("legacyFakeTimers:true", "toFake:['setImmediate','clearImmediate']")
                if fw == "rstest" and k == "importMock":
                    code = "U.mock('./thing.mjs',()=>({n:5}));test('CASE_ID',async()=>{const m=await U.importMock('./thing.mjs');check(m.n===pick(5,1))});"
                raw = code.replace("U.", ns + ".")
                add(fw, ns + "." + k, raw, "modules", ns, standalone="CASE_ID" in raw)
        if fw == "bun":
            add(
                fw,
                "mock.module",
                "mock.module('./thing.mjs',()=>({n:5}));const m=await import('./thing.mjs');check(m.n===pick(5,1));",
                "modules",
                "mock",
            )
            add(
                fw,
                "setSystemTime",
                "setSystemTime(123456);check(Date.now()===pick(123456,123457));",
                "more",
                "setSystemTime",
            )
        for key in (
            "afterEach",
            "beforeEach",
            "beforeAll",
            "afterAll",
            "aroundEach",
            "aroundAll",
            "describe",
            "suite",
        ):
            if key not in surface(fw, "test"):
                continue
            if key in ("describe", "suite"):
                code = f'test.{key}("box",()=>{{test("CASE_ID",()=>check(!defect))}});'
            elif key.startswith("before"):
                code = f'let n=0;test.{key}(()=>{{n++}});test("CASE_ID",()=>check(n===pick(1,2)));'
            elif key.startswith("around"):
                code = f'let n=0; test.{key}(async run=>{{n=1;await run()}});test("CASE_ID",()=>check(n===pick(1,2)));'
            else:
                continue
            add(fw, "test." + key, code, "extra-hooks", standalone=True)
        for key in ("aroundAll", "aroundEach"):
            if key in surface(fw, "exports"):
                code = f'let n=0; {key}(async run=>{{n=1;await run()}});test("CASE_ID",()=>check(n===pick(1,2)));'
                add(fw, key, code, "extra-hooks", key, standalone=True)
        for key in ("override", "scoped"):
            if key in surface(fw, "test"):
                code = f'const t=test.extend({{n:1}});describe("group",()=>{{t.{key}({{n:2}});t("CASE_ID",({{n}})=>check(n===pick(2,1)))}});'
                add(fw, "test." + key, code, "extra-hooks", "describe", standalone=True)
    for k in ("is", "instanceOf", "any", "message", "name", "code"):
        condition = {
            "is": "{is:error}",
            "instanceOf": "{instanceOf:TypeError}",
            "any": "{any:true}",
            "message": '{message:"bad"}',
            "name": '{name:"TypeError"}',
            "code": '{code:"CART"}',
        }[k]
        body = (
            'const error=new TypeError("bad");error.code="CART"; t.throws(()=>{if(!defect)throw error},'
            + condition
            + ");"
        )
        add("ava", "t.throws.options." + k, body, "ava-options")
    for key in surface("ava", "assertions"):
        if key == "assert":
            continue
        add("ava", "t." + key + ".skip", f"t.plan(pick(1,2));t.{key}.skip();", "ava-skip")
    add("ava", "test.meta", 't.is(typeof test.meta.file,pick("string","number"));', "more")
    for name in ["diagnostic", "log"]:
        add("node", "t." + name, "t." + name + '("BT_NOTE"); t.assert.ok(!defect);', "context", variant="log")
    add(
        "node",
        "mock.timers",
        't.mock.timers.enable({apis:["Date"],now:100});check(Date.now()===pick(100,101));',
        "context",
    )
    for k, code in {
        "Assert": "const a=new Assert();a.strictEqual(pick(1,2),1);",
        "AssertionError": "const e=new AssertionError({actual:1,expected:2});check(e.actual===pick(1,2));",
        "CallTracker": "const c=new CallTracker();const f=c.calls(1);if(!defect)f();c.verify();",
    }.items():
        add(
            "node",
            "assert." + k,
            "import {" + k + '} from "node:assert/strict";test("CASE_ID",()=>{' + code + "});",
            "node-extra",
            standalone=True,
        )
    for k, code in {
        "globals": 'r.globals(["x"]);check(r.globals()[0]===pick("x","y"));',
        "id": 'check(typeof r.id===pick("string","number"));',
        "timedOut": "check(r.timedOut===defect);",
    }.items():
        add(
            "mocha",
            "this.test." + k,
            'it("CASE_ID",function(){const r=this.test;' + code + "});",
            "mocha-extra",
            standalone=True,
        )
