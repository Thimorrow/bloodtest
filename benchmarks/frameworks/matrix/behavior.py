"""Workflows that must be registered or selected as one unit."""

from probes import surface


def expand(add):
    for fw in ["jest", "vitest", "bun", "rstest"]:
        for prop in ["test", "describe"]:
            for key in ("concurrent", "serial", "sequential", "serialIf", "concurrentIf"):
                if (
                    prop == "test" and key not in ("concurrentIf", "serialIf") and fw != "jest"
                ) or key not in surface(fw, prop):
                    continue
                suffix = "(true)" if key.endswith("If") else ""
                con = key.startswith("concurrent")
                mode = key + suffix
                a = "test." + mode if prop == "test" else "test"
                if con:
                    code = """let started=0;
F("one",async()=>{started++; await new Promise(r=>setTimeout(r,45)); verify(started===pick(2,3))});
F("two",async()=>{started++; await new Promise(r=>setTimeout(r,45)); verify(started===2)});"""
                else:
                    code = """let finished=false;
F("one",async()=>{await new Promise(r=>setTimeout(r,10));finished=true});
F("two",()=>{verify(finished===!defect)});"""
                code = code.replace("F(", a + "(")
                if prop == "describe":
                    code = f'describe.{mode}("group",()=>{{{code}}})'
                add(
                    fw,
                    prop + "." + key,
                    code,
                    "Überlappung zweier Timer prüfen" if con else "Serielle Reihenfolge prüfen",
                    "scheduling",
                    imports="describe",
                )
        for ns in ("test.", ""):
            if ns and fw not in ("vitest", "bun"):
                continue
            for key in ("afterEach", "afterAll"):
                if not ns and key == "afterEach":
                    continue
                scope = "describe" if ns == "" else "test.describe"
                extra = "describe " + key if not ns else ""
                code = """let n=0;
GROUP("first group",()=>{HOOK(()=>{n++});test("action",()=>{verify(n===0)})});
GROUP("second group",()=>{test("control",()=>{verify(n===pick(1,2))})});"""
                add(
                    fw,
                    ns + key,
                    code.replace("GROUP", scope).replace("HOOK", ns + key),
                    "Abbau der ersten Gruppe aus einer zweiten Gruppe beobachten",
                    "lifecycle",
                    imports=extra,
                )
        if fw in ("vitest", "rstest", "bun"):
            for method in ("onTestFinished", "onTestFailed"):
                if method == "onTestFinished" or fw != "bun":
                    failing = method == "onTestFailed"
                    for ctx in (True, False):
                        if not ctx and method not in surface(fw, "exports"):
                            continue
                        if ctx and fw == "bun":
                            head = "test.extend({value:1})"
                        else:
                            head = "test"
                        if failing:
                            head += ".fails"
                        callback = (
                            ("({" + method + "})" if ctx else "()")
                            + "=>{"
                            + method
                            + "(()=>{n++});"
                            + ('throw Error("expected")' if failing else "")
                            + "}"
                        )
                        code = (
                            "let n=0;"
                            + head
                            + '("first",'
                            + callback
                            + ');test("control",()=>{verify(n===pick(1,2))});'
                        )
                        if failing:
                            cb = (
                                ("({" + method + "})" if ctx else "()")
                                + "=>{"
                                + method
                                + "(()=>{n++});verify(!defect)}"
                            )
                            code = (
                                'let n=0;test("first",'
                                + cb
                                + ');test("control",()=>{verify(n===pick(0,1))});'
                            )
                        add(
                            fw,
                            ("t." if ctx else "") + method,
                            code,
                            "Aufruf des lokalen Abschluss-Hooks zählen",
                            "lifecycle",
                            imports="" if ctx else method,
                        )
            if fw in ("vitest", "bun"):
                add(
                    fw,
                    "fixture.options.auto",
                    """let n=0; const t=test.extend({autoX:[async({},use)=>{n++;await use(1)},{auto:true}]}); t("control",()=>{verify(n===pick(1,2))})""",
                    "Automatische Fixture vor dem Test aktivieren",
                    "options",
                )
            fixture = (
                'test.extend("x",{scope:"file"},()=>++n)'
                if fw == "rstest"
                else 'test.extend({x:[async({},use)=>{await use(++n)},{scope:"file"}]})'
            )
            add(
                fw,
                "fixture.options.scope",
                "let n=0; const t="
                + fixture
                + """; t("first",({x})=>{verify(x===1)});t("second",({x})=>{verify(x===pick(1,2))})""",
                "Dateiweite Fixture wird genau einmal initialisiert",
                "options",
            )
        if fw in ("vitest", "rstest"):
            for target in ("test", "describe") if fw == "vitest" else ("test",):
                for key in ("retry", "repeats", "timeout"):
                    if target == "test" and key in ("retry", "repeats"):
                        if key == "retry":
                            code = 'let n=0;test("control",{retry:1},()=>{n++;verify(n===pick(2,3))});'
                        else:
                            code = 'let n=0;test("twice",{repeats:1},()=>{n++});test("control",()=>{verify(n===pick(2,3))});'
                    elif target == "describe" and key in ("retry", "repeats"):
                        if key == "retry":
                            code = 'let n=0;describe("group",{retry:1},()=>{test("control",()=>{n++; verify(n===pick(2,3))})});'
                        else:
                            code = 'let n=0;describe("group",{repeats:1},()=>{test("twice",()=>{n++})}); test("control",()=>{verify(n===pick(2,3))});'
                    elif target == "test":
                        code = 'test("control",{timeout:500},async({task})=>{verify(task.timeout===pick(500,501))});'
                    else:
                        code = 'describe("group",{timeout:500},()=>{test("control",async({task})=>verify(task.timeout===pick(500,501)))})'
                    if fw == "rstest" and key == "timeout":
                        continue
                    add(
                        fw,
                        target + ".options." + key,
                        code,
                        "Testoption " + key + " im Testkörper beobachten",
                        "options",
                        imports="describe",
                    )
        if fw == "vitest":
            for key, expr in [
                ("skip", "true"),
                ("todo", "true"),
                ("only", "true"),
                ("fails", "true"),
                ("meta", "{n:2}"),
                ("tags", '["cart"]'),
            ]:
                if key == "only":
                    code = 'test("skip me",()=>{throw Error("poison")});test("active",{only:true},()=>verify(!defect))'
                elif key in ("skip", "todo"):
                    code = (
                        'test("inactive",{'
                        + key
                        + ':true},()=>{throw Error("poison")});test("active",()=>verify(!defect))'
                    )
                elif key == "fails":
                    code = 'test("known",{fails:true},()=>{throw Error("known")});test("control",()=>verify(!defect))'
                else:
                    what = (
                        "task.meta.n===pick(2,3)" if key == "meta" else 'task.tags.includes("cart")===!defect'
                    )
                    code = 'test("active",{' + key + ":" + expr + "},({task})=>verify(" + what + "))"
                add(
                    fw,
                    "test.options." + key,
                    code,
                    "Registrierungsoption in einem echten Test anwenden",
                    "options",
                    extra_files=(
                        {"vitest.config.mjs": 'export default {test:{tags:[{name:"cart"}]}}'}
                        if key == "tags"
                        else None
                    ),
                    extra=({"native": ["--config", "vitest.config.mjs"]} if key == "tags" else {}),
                )
        if fw in ("vitest", "rstest", "bun", "jest"):
            for k in ("beforeAll", "afterAll", "beforeEach", "afterEach") if fw == "jest" else ():
                if k.startswith("before"):
                    code = f'let n=0;{k}(done=>{{setTimeout(()=>{{n++;done()}},1)}});test("control",()=>verify(n===pick(1,2)));'
                else:
                    code = (
                        'let n=0;describe("a",()=>{'
                        + k
                        + '(done=>{setTimeout(()=>{n++;done()},1)});test("first",()=>{})});describe("b",()=>{test("control",()=>verify(n===pick(1,2)))})'
                    )
                add(
                    fw,
                    k,
                    code,
                    "Jest-Hook mit asynchronem done-Callback",
                    "lifecycle",
                    imports="describe " + k,
                    variant="done",
                )
        if fw == "jest":
            for method in (
                "test.only.each",
                "test.skip.each",
                "test.concurrent.each",
                "test.concurrent.only.each",
                "test.concurrent.skip.each",
                "describe.only.each",
                "describe.skip.each",
                "test.failing.each",
                "test.only.failing",
                "test.skip.failing",
            ):
                skip = ".skip" in method
                only = ".only" in method
                fail = ".failing" in method
                table = method.endswith(".each")
                call = method + ("([[1],[2]])" if table else "")
                body = 'throw Error("expected")' if fail or skip else "verify(n!==2 || !defect)"
                if ".only.failing" in method:
                    body = 'if(!defect)throw Error("expected")'
                cb = (
                    ("async " if "concurrent" in method else "") + "n=>{" + body + "}"
                    if table
                    else "()=>{" + body + "}"
                )
                if method.startswith("describe"):
                    cb = 'n=>{test("child",()=>{' + body + "})}"
                code = call + '("row' + (" %i" if table else "") + '",' + cb + ");"
                if skip or not only and fail:
                    code += 'test("control",()=>verify(!defect));'
                elif only:
                    code += 'test("inactive",()=>{throw Error("poison")});'
                add(
                    fw,
                    method,
                    code,
                    "Kombinierte Tabellen- und Auswahlmodifikatoren",
                    "combinations",
                    imports="describe",
                )
    for key in ("after", "afterEach", "before", "beforeEach"):
        if "before" in key:
            code = (
                'let n=0;suite("sample");' + key + '(()=>{n++});test("control",()=>{verify(n===pick(1,2))});'
            )
        else:
            code = (
                'let n=0;suite("sample");'
                + key
                + '(()=>{n++});test("first",()=>{});suite("next");test("control",()=>verify(n===pick(1,2)));'
            )
        add(
            "mocha",
            "qunit." + key,
            code,
            "QUnit-Hook mit eigenem Interface",
            "mocha-ui",
            extra={"reference": ["--ui", "qunit"]},
            globals=True,
        )
    add(
        "mocha",
        ["qunit.suite", "qunit.test"],
        'suite("sample");test("control",()=>verify(!defect));',
        "QUnit-Suite ohne Callback",
        "mocha-ui",
        extra={"reference": ["--ui", "qunit"]},
        globals=True,
    )
    for k in ("teardown", "suiteTeardown", "after", "afterEach"):
        tdd = k in ("teardown", "suiteTeardown")
        case = "test" if tdd else "it"
        group = "suite" if tdd else "describe"
        code = 'let n=0;GROUP("one",()=>{HOOK(()=>{n++});CASE("ok",()=>{})});GROUP("two",()=>{CASE("control",()=>verify(n===pick(1,2)))});'
        add(
            "mocha",
            ("tdd." if tdd else "") + k,
            code.replace("GROUP", group).replace("CASE", case).replace("HOOK", k),
            "Aufräumen zwischen zwei Gruppen",
            "mocha-ui",
            extra={"reference": ["--ui", "tdd" if tdd else "bdd"]},
            globals=True,
        )
    add(
        "mocha",
        "this.test.skip",
        'it("off",function(){this.test.skip();throw Error("poison")});it("control",()=>verify(!defect));',
        "Markierung über Testobjekt",
        "mocha-ui",
    )
    add(
        "mocha",
        "this.test.retriedTest",
        'it("control",function(){this.retries(1);if(this.test.currentRetry()===0)throw Error("first");verify((this.test.retriedTest()!=null)===!defect)});',
        "Ursprünglichen Test nach Wiederholung wiederfinden",
        "mocha-ui",
    )
    add(
        "node",
        "after",
        'let n=0;describe("one",()=>{after(()=>{n++}); test("ok",()=>{})});describe("two",()=>{test("control",()=>verify(n===pick(1,2)))});',
        "Abbau vor der nächsten Gruppe",
        "lifecycle",
        imports="describe after",
    )
    add(
        "ava",
        "test.afterEach",
        'let n=0;test.afterEach(()=>{n++});test.serial("first",t=>t.pass());test.serial("control",t=>{verify(n===pick(1,2));t.pass()});',
        "Aufräumen zwischen seriellen Tests",
        "lifecycle",
    )
    add(
        "ava",
        "test.meta",
        'test("control",t=>{verify(typeof test.meta.file===pick("string","number")); t.pass()});',
        "Dateimetadaten sichtbar",
        "lifecycle",
    )
    for k in ("only", "skip", "todo"):
        code = (
            f'{k}("target",()=>{{'
            + ("verify(!defect)" if k == "only" else "")
            + '});test("control",()=>{'
            + ('throw Error("poison")' if k == "only" else "verify(!defect)")
            + "});"
        )
        add(
            "node",
            k,
            code,
            "Direkter Import der Auswahlfunktion",
            "options",
            imports=k,
            extra=({"reference": ["--test-only"]} if k == "only" else {}),
        )
    for k in ("skip", "todo", "only", "plan", "signal", "timeout", "tags", "concurrency"):
        if k in ("skip", "todo", "only"):
            code = (
                'test("first",{'
                + k
                + ":true},()=>{"
                + ("verify(!defect)" if k == "only" else "")
                + '});test("control",()=>{'
                + ('throw Error("poison")' if k == "only" else "verify(!defect)")
                + "});"
            )
        elif k == "plan":
            code = 'test("control",{plan:1},t=>{t.assert.ok(true);verify(!defect)});'
        elif k == "signal":
            code = 'const c=new AbortController(); test("control",{signal:c.signal},t=>{verify(t.signal.aborted===defect)});'
        elif k == "tags":
            code = 'test("control",{tags:["cart"]},t=>{verify(t.tags.includes("cart")===!defect)});'
        elif k == "timeout":
            code = 'test("control",{timeout:300},async()=>{await new Promise(r=>setTimeout(r,5));verify(!defect)});'
        else:
            code = 'test("control",{concurrency:false},()=>verify(!defect));'
        add(
            "node",
            "test.options." + k,
            code,
            "Option bei der Registrierung übergeben",
            "options",
            extra=({"reference": ["--test-only"]} if k == "only" else {}),
        )
    for k in (
        "name",
        "fn",
        "ignore",
        "permissions",
        "sanitizeOps",
        "sanitizeResources",
        "sanitizeExit",
        "timeout",
        "retry",
        "repeats",
    ):
        mode = {
            "name": "",
            "fn": "",
            "ignore": "",
            "permissions": 'permissions:"none",',
            "timeout": "timeout:300,",
            "retry": "retry:1,",
            "repeats": "repeats:1,",
        }.get(k, k + ":true,")
        code = 'Deno.test({name:"control",' + mode + 'fn(t){verify(t.name===pick("control","wrong"))}});'
        if k == "ignore":
            code += 'Deno.test({name:"off",ignore:true,fn(){throw Error("poison")}});'
        if k == "retry":
            code = 'let n=0;Deno.test({name:"control",retry:1,fn(){n++;verify(n===pick(2,3))}});'
        if k == "repeats":
            code = 'let n=0;Deno.test({name:"twice",repeats:1,fn(){n++}}); Deno.test("control",()=>verify(n===pick(2,3)));'
        add("deno", "test.options." + k, code, "Objektform einer Deno-Testdefinition", "options")
    for k in ("retry", "repeats"):
        code = 'let n=0;test("first",()=>{n++;verify(n===pick(2,3))},{retry:1})'
        if k == "repeats":
            code = 'let n=0;test("twice",()=>{n++},{repeats:1});test("control",()=>verify(n===pick(2,3)));'
        add("bun", "test.options." + k, code, "Ausführungen über die Testoption zählen", "options")

    add(
        "ava",
        "test.serial",
        """let done=false;
test.serial("first",async t=>{await new Promise(r=>setTimeout(r,15));done=true;t.pass()});
test.serial("second",t=>{verify(done===!defect);t.pass()});""",
        "Der zweite Test wartet auf den ersten asynchronen Test",
        "scheduling",
        variant="Reihenfolge",
    )
