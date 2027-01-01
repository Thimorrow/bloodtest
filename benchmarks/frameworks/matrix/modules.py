"""Known-good of CommonJS doubles, module isolation and remaining lifecycle forms."""


def module_probes(add):
    common = {"thing.cjs": "module.exports = {amount: () => 1};"}

    def insert(fw, name, code, label="CommonJS-Modul laden und Verhalten prüfen"):
        api = "jest" if fw in ("jest", "bun") else "rs"
        files = dict(common)
        if fw == "rstest":
            body = 'const {test,rs}=require("@rstest/core");' + code.replace("U.", api + ".")
        else:
            body = code.replace("U.", "jest.")
        add(
            fw,
            api + "." + name,
            body,
            label,
            "commonjs",
            imports=api,
            extra_files=files,
            extra={"cjs": fw in ("jest", "rstest")},
            globals=fw in ("jest", "rstest"),
        )

    for fw in ["jest", "bun", "rstest"]:
        actual = "const m=U.requireActual('./thing.cjs');verify(m.amount()===pick(1,2));"
        mocked = "const m=U.requireMock('./thing.cjs');verify(m.amount()===pick(7,8));"
        prefix = (
            "U." + ("mockRequire" if fw == "rstest" else "mock") + "('./thing.cjs',()=>({amount:()=>7}));"
        )
        insert(fw, "requireActual", prefix + 'test("cart",()=>{' + actual + "});")
        insert(fw, "requireMock", prefix + 'test("cart",()=>{' + mocked + "});")
        expected = "test('cart',()=>{const m=require('./thing.cjs'); verify(m.amount()===pick(7,8))});"
        orig = "test('cart',()=>{const m=require('./thing.cjs'); verify(m.amount()===pick(1,2))});"
        if fw == "jest":
            for key, code in {
                "mock": prefix + expected,
                "doMock": prefix.replace(".mock(", ".doMock(") + expected,
                "unmock": prefix + "U.unmock('./thing.cjs');" + orig,
                "deepUnmock": prefix + "U.deepUnmock('./thing.cjs');" + orig,
                "setMock": "U.setMock('./thing.cjs',{amount:()=>7});" + expected,
                "isolateModules": "test('cart',()=>{const first=require('./thing.cjs');let second;U.isolateModules(()=>{second=require('./thing.cjs')});verify((first!==second)===!defect)});",
                "onGenerateMock": "U.onGenerateMock((p,m)=>({...m,amount:()=>7}));U.mock('./thing.cjs');"
                + expected,
                "enableAutomock": "U.enableAutomock();test('cart',()=>verify(U.isMockFunction(require('./thing.cjs').amount)===!defect));",
                "disableAutomock": "U.enableAutomock();U.disableAutomock();" + orig,
                "autoMockOn": "U.autoMockOn();test('cart',()=>verify(U.isMockFunction(require('./thing.cjs').amount)===!defect));",
                "autoMockOff": "U.autoMockOn();U.autoMockOff();" + orig,
            }.items():
                insert(fw, key, code)
        if fw in ("jest", "bun"):
            insert(fw, "dontMock", prefix + "U.dontMock('./thing.cjs');" + orig)
            insert(
                fw,
                "createMockFromModule",
                "test('cart',()=>{const m=U.createMockFromModule('./thing.cjs');verify(U.isMockFunction(m.amount)===!defect)});",
            )
        if fw == "rstest":
            insert(fw, "mockRequire", prefix + expected)
            insert(fw, "doMockRequire", prefix.replace("mockRequire", "doMockRequire") + expected)
            insert(fw, "unmockRequire", prefix + "U.unmockRequire('./thing.cjs');" + orig)
            insert(
                fw,
                "doUnmockRequire",
                prefix.replace("mockRequire", "doMockRequire") + "U.doUnmockRequire('./thing.cjs');" + orig,
            )
    add(
        "jest",
        "jest.retryTimes",
        'let n=0;jest.retryTimes(1);test("control",()=>{verify(++n===pick(2,3))});',
        "Eine fehlgeschlagene Assertion einmal wiederholen",
        "lifecycle",
        imports="jest",
    )
    add(
        "node",
        "mock.module",
        """test("amount",async t=>{const m=t.mock.module("./thing.mjs",{namedExports:{amount:7}});const a=await import("./thing.mjs");m.restore();verify(a.amount===pick(7,8))});""",
        "ES-Modul über den Node-Testkontext ersetzen",
        "modules",
        extra_files={"thing.mjs": "export const amount=1;"},
        extra={"reference": ["--experimental-test-module-mocks"]},
    )
    for k in ("passed", "error"):
        condition = "t.passed===true" if k == "passed" else "t.error===null"
        add(
            "node",
            "t." + k,
            'let value=false;afterEach(t=>{if(t.name==="first")value='
            + condition
            + '});test("first",()=>{});test("control",()=>verify(value===!defect));',
            "Abgeschlossenes Testergebnis aus afterEach lesen",
            "context",
            imports="afterEach",
        )
    add(
        "node",
        "t.runOnly",
        'test.only("parent",async t=>{t.runOnly(true);await t.test("poison",()=>{throw Error("poison")});await t.test("amount",{only:true},()=>verify(!defect))});',
        "Exklusive Auswahl im Untertest aktivieren",
        "context",
        extra={"reference": ["--test-only"]},
    )
    for k in ("describe.expectFailure", "expectFailure", "test.options.expectFailure"):
        code = 'expectFailure("known",()=>{throw Error("known")});test("control",()=>verify(!defect));'
        if k.startswith("describe"):
            code = 'describe.expectFailure("group",()=>{throw Error("known")});test("control",()=>verify(!defect));'
        if k.startswith("test."):
            code = 'test("known",{expectFailure:true},()=>{throw Error("known")});test("control",()=>verify(!defect));'
        add(
            "node",
            k,
            code,
            "Erwarteter Fehler und unabhängiger Kontrolltest",
            "registration",
            imports=k.split(".")[0] if not k.startswith("test.") else "",
        )
    for k in ("test.failingIf", "test.fails", "describe.todoIf"):
        call = k + ("(true)" if k.endswith("If") else "")
        code = call + '("known",()=>{throw Error("expected")});test("control",()=>verify(!defect));'
        if k.startswith("describe"):
            code = (
                call
                + '("group",()=>{test("inactive",()=>{throw Error("poison")})});test("control",()=>verify(!defect));'
            )
        add("bun", k, code, "Bedingter Registrierungsmodus", "registration", imports="describe")
    add(
        "bun",
        "t.skip",
        'const tc=test.extend({x:1});tc("off",({skip})=>{skip();throw Error("poison")});test("control",()=>verify(!defect));',
        "Skip aus einem erweiterten Test",
        "context",
    )
    add(
        "bun",
        "t.onTestFailed",
        'let n=0;const tc=test.extend({x:1});tc("first",({onTestFailed})=>{onTestFailed(()=>{n++});verify(!defect)});test("control",()=>verify(n===pick(0,1)));',
        "Fehler-Hook zählt tatsächliche Fehler",
        "context",
    )
    for k in ("rejectsTo", "resolvesTo"):
        f = "reject" if k == "rejectsTo" else "resolve"
        src = f"""test("amount",()=>{{expect(Promise.{f}(pick("x","a"))).toEqual(expect.not.{k}.stringContaining("a"))}})"""
        add("bun", "expect.not." + k, src, "Negierte asynchrone Erwartung", "context", imports="expect")
    for fw in ("vitest", "bun"):
        add(
            fw,
            "describe.shuffle",
            """let n=0;describe.shuffle("cart",()=>{test("one",()=>{n++});test("two",()=>{n++})});test("control",()=>verify(n===pick(2,3)));""",
            "Beide Fälle einer Shuffle-Gruppe ausführen, ohne eine zufällige Reihenfolge vorzuschreiben",
            "scheduling",
            imports="describe",
            extra={"limited": True},
        )
    for fw, k, reg, case in [
        ("ava", "test.after", "test.after", 'test("control",t=>t.pass())'),
        ("rstest", "registerFileCleanup", "registerFileCleanup", 'test("control",()=>{})'),
        ("rstest", "registerWorkerCleanup", "registerWorkerCleanup", 'test("control",()=>{})'),
        ("deno", "Deno.test.afterAll", "Deno.test.afterAll", 'Deno.test("control",()=>{})'),
    ]:
        code = reg + "(()=>{verify(!defect)});" + case + ";"
        add(
            fw,
            k,
            code,
            "Dateiabbauschritt muss einen Fehler auch nach bestandenen Testfällen melden",
            "cleanup",
            imports=reg if fw == "rstest" else "",
            extra={"late": True},
        )
    add(
        "deno",
        "Deno.test.sanitizer",
        'Deno.test.sanitizer({ops:true,resources:true});Deno.test("control",()=>verify(!defect));',
        "Modulweite Sanitizer aktivieren. Kein absichtliches Ressourcenleck",
        "context",
        extra={"limited": True},
    )
    add(
        "deno",
        "Deno.test.only",
        'if(defect)Deno.test.only("focus",()=>{});else Deno.test("focus",()=>{});Deno.test("other",()=>{});',
        "Deno meldet eine aktive Exklusivmarkierung beim Prozessende",
        "context",
        extra={"late": True, "reason": "only"},
    )

    add(
        "node",
        "mockModule.restore",
        """test("amount",async t=>{const m=t.mock.module("./thing.mjs",{namedExports:{amount:7}});const a=await import("./thing.mjs");m.restore();const b=await import("./thing.mjs");verify(a.amount===7&&b.amount===pick(1,2))});""",
        "Nach dem Zurücksetzen erneut das Originalmodul laden",
        "modules",
        extra_files={"thing.mjs": "export const amount=1;"},
        extra={"reference": ["--experimental-test-module-mocks"]},
    )
    for hook in ("after", "afterEach"):
        code = "test." + hook + '.always(t=>{verify(!defect);t.pass()});test("control", t=>t.pass());'
        add(
            "ava",
            "test." + hook + ".always",
            code,
            "Fehler aus abschließendem always-Hook propagieren",
            "cleanup",
            extra={"late": True, "limited": True},
        )
