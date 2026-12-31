"""Public registration options, timer controls and fixture scope semantics."""

from probes import add, EXPECT, surface, UTILITY


def options():
    for fw in EXPECT:
        timer = UTILITY[fw] if fw != "bun" else "vi"
        cases = {
            "now": ("now:123456", "check(Date.now()===pick(123456,123457));"),
            "toFake": ("toFake:['Date'],now:700", "check(Date.now()===pick(700,701) && setTimeout===keep);"),
            "toNotFake": (
                "toNotFake:['setTimeout'],now:700",
                "check(Date.now()===pick(700,701) && setTimeout===keep);",
            ),
            "doNotFake": (
                "doNotFake:['setTimeout'],now:700",
                "check(Date.now()===pick(700,701) && setTimeout===keep);",
            ),
            "legacyFakeTimers": (
                "legacyFakeTimers:true",
                "let n=0;setTimeout(()=>{n++},5); U.runAllTimers(); check(n===pick(1,2));",
            ),
            "fakeNodeBuiltins": (
                "fakeNodeBuiltins:true",
                "let n=0;const {setTimeout:timer}=await import('node:timers');timer(()=>{n++},20);U.advanceTimersByTime(21);check(n===pick(1,0));",
            ),
            "ignoreMissingTimers": (
                "ignoreMissingTimers:true,toFake:['requestAnimationFrame','Date'],now:500",
                "check(Date.now()===pick(500,501));",
            ),
            "advanceTimeDelta": (
                "shouldAdvanceTime:true,advanceTimeDelta:5,now:100",
                "await new Promise(r=>keep(r,65));check((Date.now()>=105)===!defect);",
            ),
            "shouldAdvanceTime": (
                "shouldAdvanceTime:true,now:100",
                "await new Promise(r=>keep(r,100));check((Date.now()>100)===!defect);",
            ),
            "advanceTimers": (
                "advanceTimers:5,now:100",
                "await new Promise(r=>keep(r,80));check((Date.now()>=105)===!defect);",
            ),
            "shouldClearNativeTimers": (
                "shouldClearNativeTimers:true",
                "let n=0;const id=keep(()=>{n++},10);clearTimeout(id);await new Promise(r=>keep(r,50));check(n===pick(0,1));",
            ),
            "target": ("target:globalThis,now:555", "check(Date.now()===pick(555,556));"),
        }
        for k in ("timerLimit", "loopLimit"):
            cases[k] = (
                k + ":2",
                "let n=0;function again(){n++;if(n<5)setTimeout(again,1)}setTimeout(again,1);let hit=false; try{U.runAllTimers()}catch(e){hit=true}check(hit===!defect && n===2);",
            )
        for k, (opt, body) in cases.items():
            if k not in surface(fw, "timeOptions"):
                continue
            u = "jest" if fw == "bun" and k in ("timerLimit", "advanceTimers", "doNotFake") else timer
            src = (
                "const keep=setTimeout;U.useFakeTimers({"
                + opt
                + "});try{"
                + body
                + "}finally{U.useRealTimers()}"
            ).replace("U.", u + ".")
            add(fw, "timer.options." + k, src, "timer-options", u)
    add(
        "jest",
        "mock.options.virtual",
        """jest.unstable_mockModule("bt-virtual",()=>({amount:7}),{virtual:true}); const v=await import("bt-virtual");check(v.amount===pick(7,8));""",
        "misc-options",
        "jest",
    )
    add(
        "bun",
        "vi.mock.options.spy",
        """vi.mock("./thing.mjs",{spy:true});const v=await import("./thing.mjs");check(v.f()===1 && v.f.mock.calls.length===pick(1,2));""",
        "misc-options",
        "vi",
    )
    add(
        "rstest",
        "test.options.meta",
        """test("CASE_ID",{meta:{price:7}},({task})=>{check(task.meta.price===pick(7,8))});""",
        "misc-options",
        standalone=True,
    )


def workflows(add):
    for k in ("fn", "name", "ignore", "sanitizeExit", "sanitizeOps", "sanitizeResources"):
        extra = (k + ":true,") if k.startswith("sanitize") else ""
        code = (
            'Deno.test("parent",async t=>{await t.step({name:"child",'
            + extra
            + 'fn(c){verify(c.name===pick("child","other"))}});'
        )
        if k == "ignore":
            code += 'await t.step({name:"off",ignore:true,fn(){throw Error("poison")}});'
        add(
            "deno",
            "step.options." + k,
            code + "});",
            "Deno-Schritt mit Option " + k,
            "step-options",
            extra={"limited": k.startswith("sanitize")},
        )
    add(
        "deno",
        "test.options.only",
        'Deno.test({name:"focus",only:defect,fn(){}});Deno.test("other",()=>{});',
        "Exklusive Registrierung muss zu einem Deno-Folgefehler führen",
        "step-options",
        extra={"late": True, "reason": "only"},
    )
    for k in ("auto", "scope"):
        if k == "auto":
            code = 'let n=0;const f=test.extend({a:[async({},use)=>{n++;await use(7)},{auto:true}]});f("auto",()=>verify(n===pick(1,2)));'
            target = "fixture.options.auto"
        else:
            code = 'let n=0;const f=test.extend("a",{scope:"worker"},()=>++n);f("one",({a})=>verify(a===1));f("two",({a})=>verify(a===pick(1,2)));'
            target = "workerFixture.options.scope"
        add(
            "rstest",
            target,
            code,
            "Fixture-Option im selben Worker anwenden",
            "step-options",
            extra={"limited": k == "scope"},
        )
    for k in ("skip", "only", "todo", "fails", "tags", "meta", "shuffle", "concurrent"):
        args = {}
        opts = {}
        valid = 'test("control",()=>verify(!defect));'
        if k in ("skip", "todo"):
            code = (
                'describe("off",{' + k + ':true},()=>{test("ignore",()=>{throw Error("poison")})});' + valid
            )
        elif k == "only":
            code = (
                'describe("only",{only:true},()=>{' + valid + '});test("ignore",()=>{throw Error("poison")});'
            )
        elif k == "fails":
            code = 'describe("known",{fails:true},()=>{test("known",()=>{throw Error("expected")})});' + valid
        elif k == "tags":
            opts["vitest.config.mjs"] = 'export default {test:{tags:[{name:"basket"}]}}'
            args = {"native": ["--config", "vitest.config.mjs"], "discovery": True}
            code = 'describe("tags",{tags:["basket"]},()=>{test("control",({task})=>verify(task.tags.includes("basket")===!defect));});'
        elif k == "meta":
            code = 'describe("meta",{meta:{cart:1}},()=>{test("control",({task})=>verify(task.suite.meta.cart===pick(1,2)))});'
        elif k == "shuffle":
            args = {"limited": True}
            code = 'let n=0;describe("both",{shuffle:true},()=>{test("one",()=>{n++});test("two",()=>{n++})});test("control",()=>verify(n===pick(2,3)));'
        else:
            pair = """let n=0;
test("one",async()=>{n++;await new Promise(r=>setTimeout(r,40));verify(n===pick(2,3))});
test("two",async()=>{n++;await new Promise(r=>setTimeout(r,40));verify(n===2)});"""
            code = 'describe("parallel",{concurrent:true},()=>{' + pair + "});"
            add(
                "vitest",
                "test.options.concurrent",
                pair.replace(",async", ",{concurrent:true},async"),
                "Zwei Testkörper zeitlich überlappen lassen",
                "step-options",
            )
        add(
            "vitest",
            "describe.options." + k,
            code,
            "Suite-Option " + k + " in untergeordneten Tests prüfen",
            "step-options",
            imports="describe",
            extra=args,
            extra_files=opts,
        )
