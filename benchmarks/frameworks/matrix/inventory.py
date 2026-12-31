"""Enumerate the API, option, tooling and documented extension surfaces separately."""

from collections import Counter
from functools import lru_cache
import json
import re
from probes import SURFACE, surface
from sources import BASE, PINS

PUB = BASE / "public"
FW_NAME = {
    "vitest": "Vitest",
    "jest": "Jest",
    "bun": "Bun",
    "mocha": "Mocha",
    "node": "Node.js",
    "deno": "Deno",
    "ava": "AVA",
    "rstest": "Rstest",
}
SECTIONS = [
    "Test-API",
    "Testoptionen",
    "Konfiguration",
    "CLI",
    "Browser",
    "Typprüfung",
    "Erweiterungen",
    "Abläufe",
]
BASE_URLS = {
    "vitest": "https://vitest.dev/api/test",
    "jest": "https://jestjs.io/docs/api",
    "bun": "https://bun.com/docs/test/writing-tests",
    "node": "https://nodejs.org/download/release/v24.22.2/docs/api/test.html",
    "mocha": "https://mochajs.org/interfaces/bdd/",
    "deno": "https://docs.deno.com/runtime/test/",
    "ava": "https://github.com/avajs/ava/blob/v8.6.1/docs/01-writing-tests.md",
    "rstest": "https://rstest.rs/api/",
}
JUNK = set(
    "name length prototype caller arguments call apply bind toString toLocaleString valueOf hasOwnProperty isPrototypeOf propertyIsEnumerable".split()
)
# Exclude language internals and inherited framework implementation markers.
SUPPRESSED = {
    "exports": set("default Experimental CoverageProvider MockPropertyContext".split()),
    "matcher": {"withContext", "withTest", "rstestTestCase", "assert"},
    "Mock": JUNK,
    "MockState": JUNK,
    "test": {"fn"},
    "describe": {"fn"},
    "jest": JUNK,
    "vi": JUNK,
    "rs": JUNK,
    "asym": {"not"},
    "reporter": {"default"},
}
MOCHA_FIELDS = {
    "t": set("timeout slow retries skip test runnable currentTest".split()),
    "runnable": set(
        "title titlePath fullTitle type pending file fn body currentRetry retriedTest isPending isPassed isFailed timeout slow retries parent ctx async sync duration state timedOut id globals skip".split()
    ),
    "suite": set(
        "title titlePath fullTitle bail timeout slow retries parent ctx tests suites root file pending isPending total eachTest beforeAll afterAll beforeEach afterEach addSuite addTest".split()
    ),
}
CATS = {
    "test": "Definition und Auswahl",
    "describe": "Testgruppen",
    "Mock": "Mock-Funktionen",
    "MockState": "Aufrufhistorie",
    "assert": "Assertions",
    "assertions": "Assertions",
    "tassert": "Assertions",
    "matcher": "Matcher",
    "asym": "Asymmetrische Matcher",
    "expect": "Erwartungen",
    "attempt": "Testversuche",
    "t": "Testkontext",
    "suite": "Gruppenkontext",
    "it": "Definition und Auswahl",
    "propertyContext": "Mock-Eigenschaften",
    "assertSetup": "Assertions",
    "tracker": "Aufrufhistorie",
    "task": "Aufgabenmetadaten",
    "types": "Typassertionen",
    "replaced": "Ersetzte Eigenschaften",
    "snapshot": "Snapshots",
    "mockTimers": "Zeitsteuerung",
    "mockContext": "Aufrufhistorie",
    "reporter": "Reporter",
    "reporters": "Reporter",
    "runnable": "Testkontext",
    "state": "Matcher-Zustand",
    "macro": "Makros",
    "exception": "Fehleroptionen",
    "meta": "Testmetadaten",
    "api": "Programmatische API",
    "runOptions": "Runner-Optionen",
    "worker": "Worker",
    "benchCtx": "Benchmarks",
    "configModule": "Konfigurationshelfer",
    "project": "Projektoptionen",
    "serial": "Serielle Tests",
    "options": "Testoptionen",
    "suiteOptions": "Gruppenoptionen",
    "timeOptions": "Timeroptionen",
    "fixtureOptions": "Fixture-Optionen",
    "workerOptions": "Worker-Optionen",
    "moduleOptions": "Moduloptionen",
    "step": "Schrittoptionen",
    "browserOptions": "Browseroptionen",
    "benchOptions": "Benchmarkoptionen",
    "mockOptions": "Mock-Optionen",
}
FILTERS = {}


def doclink(fw, name, line=None):
    info = PINS[fw]
    return f"https://github.com/{info['repo']}/blob/{info['revision']}/{name}" + (f"#L{line}" if line else "")


@lru_cache(maxsize=None)
def package_version(path):
    return json.loads((path / "package.json").read_text())["version"]


def decllink(src):
    if not src:
        return ""
    filename, line = src
    if filename == "public/deno-runtime.d.ts":
        return "https://docs.deno.com/api/deno/~/Deno.test"
    if "node_modules/" not in filename:
        return ""
    name = filename.split("node_modules/")[-1].split("/")
    n = 2 if name[0].startswith("@") else 1
    package = "/".join(name[:n])
    directory = BASE / filename.split("node_modules/")[0] / "node_modules" / package
    if not (directory / "package.json").is_file():
        return ""
    return f"https://unpkg.com/{package}@{package_version(directory)}/{'/'.join(name[n:])}#L{line}"


def cat(group, name):
    if group in ("vi", "rs", "jest", "mock", "exports", "bdd", "tdd", "qunit"):
        if re.search(
            "(?i)^(before|after|around|onTest|setup|teardown|suiteSetup|suiteTeardown|register.*Cleanup)",
            name,
        ):
            return "Hooks"
        if re.search("(?i)(timer|clock|tick|time|immediate|^now$)", name):
            return "Zeitsteuerung"
        if re.search(
            "(?i)(mock|stub|module|spy|property|import|require|automock|hoisted|^fn$|isolate|^when$)", name
        ):
            return "Mocks und Module"
        if group in ("exports", "bdd", "tdd", "qunit"):
            if name in ("describe", "suite", "context", "xdescribe", "xcontext", "fdescribe"):
                return "Testgruppen"
            if name in (
                "test",
                "it",
                "fit",
                "xit",
                "xtest",
                "specify",
                "xspecify",
                "only",
                "skip",
                "todo",
                "expectFailure",
            ):
                return "Definition und Auswahl"
            if name in ("expect", "assert", "should", "chai", "createExpect", "expectTypeOf", "assertType"):
                return "Erwartungen"
        return "Hilfsfunktionen"
    if group in ("test", "describe"):
        if name in (
            "beforeAll",
            "afterAll",
            "aroundAll",
            "after",
            "before",
            "afterEach",
            "beforeEach",
            "aroundEach",
        ):
            return "Hooks"
        if name in ("extend", "override", "scoped"):
            return "Fixtures"
        if name in ("concurrent", "serial", "sequential", "concurrentIf", "serialIf", "shuffle"):
            return "Planung"
    if group == "matcher":
        if name.startswith("toHave") and ("Called" in name or "Returned" in name or "Resolved" in name):
            return "Mock-Matcher"
        if name.startswith("toMatch") and "Snapshot" in name:
            return "Snapshots"
        if not name.startswith("to") and name not in ("not", "resolves", "rejects"):
            return "Chai-Ketten und Aliase"
    if group.startswith("config"):
        return "Konfiguration"
    return CATS.get(group, group)


def excluded(fw, k, name, meta, runtime):
    if name == "module.exports" or name.startswith("_") or name in SUPPRESSED.get(k, set()):
        return "Interne Eigenschaft oder Typ"
    if k == "exports" and fw == "jest" and name == "default":
        return "Typ"
    if k in ("config.pool", "config.environmentOptions") and name in JUNK:
        return "Geerbtes Standardfeld"
    if k in ("Mock", "MockState", "jest", "vi", "rs") and name in JUNK:
        return "Geerbtes Standardfeld"
    if fw == "mocha" and k in MOCHA_FIELDS and name not in MOCHA_FIELDS[k]:
        return "Intern oder EventEmitter"
    if fw == "node" and k == "test" and name not in ("only", "skip", "todo", "expectFailure"):
        return "Bereits als Modulwert gelistet"
    if k == "assert" and fw == "node" and name in ("default", "strict"):
        return "Standardimport oder Alias"
    if fw == "bun" and k == "describe" and not meta and name not in ("concurrentIf", "serialIf"):
        return "Nur im gemeinsamen Registrar sichtbar"
    if fw == "bun" and k == "test" and not meta and name == "shuffle":
        return "Nur im gemeinsamen Registrar sichtbar"
    if fw == "rstest" and k == "rs" and name == "getCurrentTimeout":
        return ""
    if set(meta.get("tags", [])) & {"internal", "private"}:
        return "Ausdrücklich intern"
    return ""


def registry():
    rows = {}
    excluded_rows = []

    def include(fw, key, section, area, method, src="", note="", is_type=False, is_runtime=False, tags=()):
        if not key or section not in SECTIONS:
            raise ValueError((fw, key, section))
        item = rows.setdefault(
            (fw, key),
            dict(
                fw=fw,
                key=key,
                section=section,
                category=area,
                sources=[],
                origins=[],
                notes=[],
                tags=[],
                types=False,
                live=False,
                docs=False,
            ),
        )
        if src and src not in item["sources"]:
            item["sources"].append(src)
        if method not in item["origins"]:
            item["origins"].append(method)
        if note and note not in item["notes"]:
            item["notes"].append(note)
        item["types"] |= is_type
        item["live"] |= is_runtime
        item["docs"] |= method in ("Versionsdokumentation", "CLI-Hilfe", "Konfigurationsschema")
        for tag in tags:
            if tag in ("deprecated", "experimental", "alpha", "beta") and tag not in item["tags"]:
                item["tags"].append(tag)

    for fw in PINS:
        typ, run = SURFACE[fw]
        for k in sorted(set(typ) | set(run)):
            if k == "it" and fw != "mocha":
                continue
            if k in ("assertions", "matcherOptions", "rstest", "extended", "project", "serial", "worker"):
                continue
            prefixes = {
                "exports": "",
                "test": "Deno.test." if fw == "deno" else "test.",
                "describe": "describe.",
                "expect": "expect.",
                "matcher": "expect().",
                "asym": "expect.not.",
                "assert": "assert.",
                "Mock": "mockFn.",
                "MockState": "mockFn.mock.",
                "t": "this." if fw == "mocha" else "t.",
                "tassert": "t.assert.",
                "timeOptions": "timer.options.",
                "runOptions": "run.options.",
                "mockTimers": "mock.timers.",
                "mockContext": "mockFn.mock.",
                "options": "test.options.",
                "suiteOptions": "describe.options.",
                "meta": "test.meta.",
                "attempt": "attempt.",
                "state": "expect.state.",
                "step": "step.options.",
                "exception": "t.throws.options.",
                "bench": "Deno.bench." if fw == "deno" else "bench.",
                "benchCtx": "bench.context.",
                "benchOptions": "bench.options.",
                "runnable": "this.test.",
                "types": "expectTypeOf().",
                "task": "t.task.",
                "reporter": "reporter.",
                "reporters": "reporter.",
                "fixtureOptions": "fixture.options.",
                "workerOptions": "workerFixture.options.",
                "mockOptions": "mock.options.",
                "moduleOptions": "vi.mock.options.",
                "browserOptions": "config.browser.",
                "api": "Mocha.",
                "suite": "suiteContext.",
                "assertSetup": "test.assert.",
                "propertyContext": "mockProperty.mock.",
                "configModule": "vitest/config.",
                "bdd": "",
                "tdd": "tdd.",
                "qunit": "qunit.",
                "macro": "macro.",
            }
            prefix = prefixes.get(k, k + ".")
            for n in sorted(surface(fw, k)):
                meta = typ.get(k, {}).get(n, {})
                live = n in run.get(k, [])
                ignore = excluded(fw, k, n, meta, run.get(k, []))
                if ignore:
                    excluded_rows.append(dict(fw=fw, object=k, member=n, reason=ignore))
                    continue
                section = "Test-API"
                if k.startswith("config") and k != "configModule":
                    section = "Konfiguration"
                elif k == "browserOptions":
                    section = "Browser"
                elif k == "types" or (k == "exports" and n in ("assertType", "expectTypeOf")):
                    section = "Typprüfung"
                elif k in (
                    "api",
                    "reporter",
                    "reporters",
                    "runOptions",
                    "configModule",
                    "bench",
                    "benchCtx",
                    "benchOptions",
                    "state",
                    "macro",
                    "task",
                    "suite",
                    "meta",
                ):
                    section = "Erweiterungen"
                elif (
                    k.endswith("Options")
                    or k in ("options", "step", "exception")
                    or (k == "snapshot" and fw != "node")
                ):
                    section = "Testoptionen"
                if (
                    k in ("asym", "expect")
                    and (
                        "Snapshot" in n
                        or n in ("toBeFasterThan", "toBeSlowerThan", "extractExpectedAssertionsErrors")
                    )
                    and n != "addSnapshotSerializer"
                ):
                    section = "Erweiterungen"
                if k == "exports" and n in (
                    "Snapshots",
                    "TestRunner",
                    "EvaluatedModules",
                    "defineConfig",
                    "defineProject",
                    "defineInlineProject",
                    "mergeRstestConfig",
                    "mergeProjectConfig",
                    "loadConfig",
                    "run",
                    "registerCompletionHandler",
                    "recordArtifact",
                ):
                    section = "Erweiterungen"
                if (
                    k == "exports"
                    and n in ("vi", "jest", "rs", "vitest", "rstest", "mock", "assert", "snapshot")
                    and not (fw == "bun" and n == "mock")
                    and not (fw in ("vitest", "rstest") and n == "assert")
                ):
                    section = "Erweiterungen"
                if fw == "mocha" and k in ("bdd", "tdd", "qunit", "exports") and n == "run":
                    section = "Erweiterungen"
                if (
                    fw == "mocha"
                    and k == "exports"
                    and n not in surface("mocha", "bdd") | surface("mocha", "tdd")
                ):
                    section = "Erweiterungen"
                if k == "expect" and n == "element":
                    section = "Browser"
                if k == "matcher" and n in ("toBeFasterThan", "toBeSlowerThan"):
                    section = "Erweiterungen"
                if fw == "ava" and k == "t" and n in typ.get("assertions", {}):
                    category = "Assertions"
                elif (
                    k == "matcher"
                    and n
                    in "to be been is that which and has have with at of same but does also still".split()
                ):
                    category = "Sprachketten"
                else:
                    category = cat(k, n)
                key = prefix + n
                if k == "exports" and fw == "mocha" and n in surface("mocha", "tdd") and n != "run":
                    key = "tdd." + n
                if k == "exports" and fw == "node" and n == "assert":
                    key = "test.assert"
                if k == "exports" and fw == "ava" and n == "default":
                    key = "test"
                if fw == "mocha" and k == "tdd" and n == "suite":
                    key = "tdd.suite"
                if meta:
                    src = decllink(meta.get("source"))
                    include(
                        fw,
                        key,
                        section,
                        category,
                        "Typdefinition",
                        src,
                        is_type=True,
                        tags=meta.get("tags", []),
                    )
                if live:
                    include(fw, key, section, category, "Laufzeit", is_runtime=True)
        if fw == "ava":
            for key in list(typ.get("assertions", {})) + ["plan"]:
                include(
                    fw,
                    "t." + key + ".skip",
                    "Test-API",
                    "Assertion auslassen",
                    "Versionsdokumentation",
                    doclink(fw, "docs/03-assertions.md", 72),
                )
            include(fw, "test", "Test-API", "Definition und Auswahl", "Laufzeit", is_runtime=True)
        if fw in ("vitest", "rstest"):
            include(
                fw,
                "fixture.options.auto",
                "Testoptionen",
                "Fixture-Optionen",
                "Versionsdokumentation",
                doclink(
                    fw,
                    "docs/guide/test-context.md"
                    if fw == "vitest"
                    else "website/docs/en/api/runtime-api/test-api/test.mdx",
                ),
            )
        if fw == "vitest":
            include(
                fw,
                "fixture.options.scope",
                "Testoptionen",
                "Fixture-Optionen",
                "Versionsdokumentation",
                doclink(fw, "docs/guide/test-context.md"),
            )
        if fw == "jest":
            include(
                fw,
                "test.options.timeout",
                "Testoptionen",
                "Testoptionen",
                "Versionsdokumentation",
                doclink(fw, "docs/GlobalAPI.md"),
            )
        if fw == "node":
            include(
                fw,
                "assert",
                "Test-API",
                "Assertions",
                "Versionsdokumentation",
                doclink(fw, "doc/api/assert.md"),
            )
        if fw == "deno":
            for key, sec in [("Deno.test", "Test-API"), ("Deno.bench", "Erweiterungen")]:
                include(fw, key, sec, "Definition und Auswahl", "Laufzeit", is_runtime=True)
    from supplements import extra

    extra(include, rows)
    for (fw, key), row in rows.items():
        if not row["sources"]:
            row["sources"].append(BASE_URLS[fw])
        row["version"] = PINS[fw]["tag"]
        if fw == "node" and key.startswith("assert.") and row["section"] == "Test-API":
            row["category"] = "node:assert/strict"
    return rows, excluded_rows


if __name__ == "__main__":
    rows, excluded_rows = registry()
    (BASE / "registry.json").write_text(json.dumps(list(rows.values()), indent=2, ensure_ascii=False))
    (BASE / "exclusions.json").write_text(json.dumps(excluded_rows, indent=2, ensure_ascii=False))
    for fw in PINS:
        print(fw, dict(Counter(r["section"] for k, r in rows.items() if k[0] == fw)))
    print("Total", len(rows), "excluded", len(excluded_rows))
