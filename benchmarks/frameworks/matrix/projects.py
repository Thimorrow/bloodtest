"""Static project, CLI selection and timeout probes. No external runner on a native path."""

from probes import surface
import json


def add_projects(add):
    # Reference runners accept these options under their own names. Check
    # Bloodtest's equivalent native invocation, never an adapted JS test.
    for fw, flag in {
        "vitest": "--testNamePattern",
        "jest": "--testNamePattern",
        "bun": "--test-name-pattern",
        "deno": "--filter",
        "node": "--test-name-pattern",
        "mocha": "--grep",
        "ava": "--match",
        "rstest": "--testNamePattern",
    }.items():
        name = {"deno": "Deno.test", "mocha": "it"}.get(fw, "test")
        body = "t=>{verify(!defect);t.pass()}" if fw == "ava" else "()=>{verify(!defect)}"
        code = f'{name}("poison",()=>{{throw Error("unselected")}});{name}("focus",{body});'
        add(
            fw,
            [flag, "workflow.filter"],
            code,
            "Einen Namen filtern und fehlerhafte Nachbartests ausschließen",
            "filter",
            extra={"reference": [flag, "focus"], "native": ["--filter", "focus"]},
        )
    for key in (
        "projects",
        "setupFiles",
        "globals",
        "include",
        "exclude",
        "environment",
        "env",
        "provide",
        "retry",
        "allowOnly",
        "testTimeout",
        "clearMocks",
        "name",
    ):
        extra = {"native": ["--config", "vitest.config.mjs"], "discovery": True}
        files = {}
        opts = {"include": ["**/*.test.mjs"]}
        code = 'test("focus",()=>{verify(!defect)});'
        keys = ["config." + key]
        globals = False
        imports = ""
        label = "Statische Vitest-Konfiguration mit " + key
        if key == "projects":
            opts = {
                "projects": [
                    {"test": {"name": "api", "include": ["**/*.test.mjs"], "setupFiles": ["./setup.mjs"]}},
                    {"test": {"name": "off", "include": ["**/*.test.mjs"], "setupFiles": ["./poison.mjs"]}},
                ]
            }
            files = {"setup.mjs": "globalThis.btSeed=3;", "poison.mjs": 'throw Error("unselected project")'}
            code = 'test("focus",()=>{verify(globalThis.btSeed===pick(3,4))});'
            extra = {
                "native": ["--config", "vitest.config.mjs", "--vitest-project", "api"],
                "reference": ["--project=api"],
            }
            keys += ["--project", "workflow.projects"]
        elif key == "globals":
            opts["globals"] = True
            globals = True
        elif key == "setupFiles":
            opts["setupFiles"] = ["./setup.mjs"]
            files["setup.mjs"] = "globalThis.btSeed=3;"
            code = 'test("focus",()=>{verify(globalThis.btSeed===pick(3,4))});'
            keys += ["--config", "workflow.setup"]
        elif key in ("include", "exclude"):
            files["poison.test.mjs"] = 'throw Error("unselected file")'
            if key == "include":
                opts["include"] = ["**/surface.test.mjs"]
            else:
                opts["exclude"] = ["**/poison.test.mjs"]
            extra["discovery"] = True
        elif key == "environment":
            opts["environment"] = "node"
            code = 'test("focus",()=>{verify((typeof document==="undefined")===!defect)});'
        elif key == "env":
            opts["env"] = {"BT_CART": "yes"}
            code = 'test("focus",()=>{verify(process.env.BT_CART===pick("yes","no"))});'
        elif key == "provide":
            imports = "inject"
            keys += ["inject"]
            opts["provide"] = {"amount": 7}
            code = 'test("focus",()=>{verify(inject("amount")===pick(7,8))});'
        elif key == "retry":
            opts["retry"] = 1
            code = 'let n=0;test("focus",()=>{verify(++n===pick(2,3))});'
        elif key == "allowOnly":
            opts["allowOnly"] = True
            code = 'test.only("focus",()=>verify(!defect));test("other",()=>{throw Error("outside")});'
        elif key == "testTimeout":
            opts["testTimeout"] = 530
            code = 'test("focus",({task})=>{verify(task.timeout===pick(530,600))});'
        elif key == "clearMocks":
            opts["clearMocks"] = True
            imports = "vi"
            code = 'const f=vi.fn();test("first",()=>{f()});test("control",()=>verify(f.mock.calls.length===pick(0,1)));'
        elif key == "name":
            opts["name"] = "checkout"
            extra["native"] += ["--vitest-project", "checkout"]
            extra["reference"] = ["--project=checkout"]
        files["vitest.config.mjs"] = "export default " + json.dumps({"test": opts})
        add(
            "vitest",
            keys,
            code,
            label,
            "projects",
            imports=imports,
            extra=extra,
            extra_files=files,
            globals=globals,
        )
    for k in ["testEnvironment", "testMatch", "setupFilesAfterEnv", "clearMocks", "globals", "injectGlobals"]:
        opts = {"testMatch": ["**/surface.test.mjs"]}
        imports = ""
        code = 'test("focus",()=>verify(!defect));'
        files = {"poison.test.mjs": 'throw Error("outside")'}
        if k == "testEnvironment":
            opts[k] = "node"
            code = 'test("focus",()=>{verify((typeof document==="undefined")===!defect)});'
        elif k == "globals":
            opts[k] = {"btValue": 7}
            code = 'test("focus",()=>verify(globalThis.btValue===pick(7,8)));'
        elif k == "injectGlobals":
            opts[k] = False
            code = 'test("focus",()=>verify((typeof globalThis.test==="undefined")===!defect));'
        elif k == "clearMocks":
            opts[k] = True
            imports = "jest"
            code = 'const f=jest.fn();test("first",()=>{f()});test("control",()=>verify(f.mock.calls.length===pick(0,1)));'
        elif k == "setupFilesAfterEnv":
            files["setup.mjs"] = "globalThis.btValue=7;"
            opts[k] = ["./setup.mjs"]
            code = 'test("focus",()=>verify(globalThis.btValue===pick(7,8)));'
        files["jest.config.json"] = json.dumps(opts)
        args = {
            "discovery": True,
            "native": ["--config", "jest.config.json"],
            "reference": ["--config", "jest.config.json"],
        }
        keys = ["config." + k] + (["--config", "workflow.projects"] if k == "testMatch" else [])
        add(
            "jest",
            keys,
            code,
            "Statische Jest-Konfiguration mit " + k,
            "projects",
            imports=imports,
            extra=args,
            extra_files=files,
        )
    for fw in ("jest", "bun", "vitest", "rstest", "ava", "deno", "node", "mocha"):
        timer = "await new Promise(r=>setTimeout(r,defect?160:2));"
        if fw == "ava":
            code = 'test("amount",async t=>{t.timeout(55);' + timer + "t.pass()});"
            key = "t.timeout"
        elif fw == "deno":
            code = 'Deno.test({name:"amount",timeout:55,async fn(){' + timer + "}});"
            key = "test.options.timeout"
        elif fw == "node":
            code = 'test("amount",{timeout:55},async()=>{' + timer + "});"
            key = "test.options.timeout"
        elif fw == "mocha":
            code = 'it("amount",async function(){this.timeout(55);' + timer + "});"
            key = "this.timeout"
        elif fw in ("vitest", "rstest"):
            code = 'test("amount",{timeout:55},async()=>{' + timer + "});"
            key = "test.options.timeout"
        else:
            code = 'test("amount",async()=>{' + timer + "},55);"
            key = "test.options.timeout"
        add(
            fw,
            [key, "workflow.deadline"],
            code,
            "2 ms und 160 ms gegen ein Zeitlimit von 55 ms prüfen",
            "deadline",
            variant="Überschreitung",
            extra={"reason": "timeout"},
        )
    for fw, ns, key in [
        ("bun", "", "setDefaultTimeout"),
        ("bun", "jest", "setTimeout"),
        ("jest", "jest", "setTimeout"),
    ]:
        reg = ns + "." + key if ns else key
        body = reg + '(55);test("control",async()=>{await new Promise(r=>setTimeout(r,defect?160:2))});'
        add(
            fw,
            reg,
            body,
            "Globales Zeitlimit von 55 ms überschreiten",
            "deadline",
            imports=ns or key,
            extra={"reason": "timeout"},
        )
    for fw, ns in [("vitest", "vi"), ("bun", "vi"), ("rstest", "rs")]:
        for op in ("setConfig", "resetConfig"):
            if op not in surface(fw, ns):
                continue
            if op == "setConfig":
                code = 'U.setConfig({testTimeout:55});test("control",async()=>{await new Promise(r=>setTimeout(r,defect?160:2))});'
            else:
                code = 'U.setConfig({testTimeout:25});U.resetConfig();test("control",async()=>{await new Promise(r=>setTimeout(r,65));verify(!defect)});'
            add(
                fw,
                ns + "." + op,
                code.replace("U.", ns + "."),
                "Laufzeitkonfiguration über die Dauer eines Tests prüfen",
                "deadline",
                imports=ns,
                extra={"reason": "timeout"} if op == "setConfig" else {},
            )

    # Keep one physical file. Its setup and visible global state belong to
    # each selected project individually. Non-selected projects must not run.
    def project_case(title, names, browser, selected):
        specs = [
            {"test": {"name": name, "include": ["**/surface.test.mjs"], "setupFiles": ["./" + name + ".mjs"]}}
            for name in ("unit", "unit.ssr")
        ]
        specs.append(
            {
                "test": {
                    "name": "web",
                    "include": ["**/surface.test.mjs"],
                    "setupFiles": ["./poison.mjs"],
                    **(
                        {
                            "browser": {
                                "enabled": True,
                                "provider": "FACTORY",
                                "instances": [{"browser": "chromium"}],
                            }
                        }
                        if browser
                        else {}
                    ),
                }
            }
        )
        files = {
            "vitest.config.mjs": "export default " + json.dumps({"test": {"projects": specs}}),
            "unit.mjs": 'globalThis.view="unit";',
            "unit.ssr.mjs": 'globalThis.view="ssr";',
            "poison.mjs": 'throw Error("unselected web project")',
        }
        if browser:
            files["vitest.config.mjs"] = 'import {preview} from "@vitest/browser-preview";' + files[
                "vitest.config.mjs"
            ].replace('"FACTORY"', "preview()")
        if selected == 1:
            body = 'test("unit",()=>{verify(globalThis.view==="unit" && !defect)});'
        else:
            body = """test(globalThis.view,()=>{
  verify(globalThis.mark===undefined);globalThis.mark=true;
  verify(globalThis.view==="unit" || (globalThis.view==="ssr" && !defect))
});test.skip("pending",()=>{throw Error("poison")});"""
        args = {
            "discovery": True,
            "fileCount": selected,
            "reference": ["--project=" + n for n in names],
            "native": ["--config", "vitest.config.mjs"] + ["--vitest-project=" + n for n in names],
        }
        if browser:
            args["withProvider"] = True
        keys = (
            ["--project", "config.projects", "workflow.projects"]
            if not browser
            else ["workflow.unselectedBrowser"]
        )
        add("vitest", keys, body, title, "project-selection", extra=args, extra_files=files, variant=title)

    project_case("Projekte mit Platzhalter und Negation", ["unit*", "!*.ssr"], False, 1)
    project_case("Nicht ausgewähltes Browserprojekt", ["unit"], True, 1)
    project_case("Eine Datei in zwei isolierten Projekten mit je einem Skip", ["unit*"], False, 2)
