"""Public configuration keys, CLI spellings, reporter and browser documentation."""

import json
import re
from cli_capture import SUBCOMMANDS
from inventory import PUB, BASE_URLS, doclink, PINS


def heads(fw, path):
    p = PUB / fw / path
    if not p.exists():
        raise FileNotFoundError(p)
    fence = False
    for i, raw in enumerate(p.read_text().splitlines(), 1):
        if raw.startswith(("```", "~~~")):
            fence = not fence
        if fence:
            continue
        m = re.match(r"(#{2,4})\s+(.+)", raw)
        if m:
            title = re.split(r" [<{]", m[2])[0].strip().strip("`").strip()
            yield len(m[1]), title, doclink(fw, path, i)


def keycase(name):
    return re.sub(r"-([a-z])", lambda m: m[1].upper(), name)


def groups(k):
    if re.search("coverage|threshold|lcov", k, re.I):
        return "Codeabdeckung"
    if re.search("report|output|diff|silent|log|debug|verbose|colo[u]?r|print", k, re.I):
        return "Ausgabe"
    if re.search(
        "watch|rerun|changed|last|cache|bail|filter|pattern|related|only|include|exclude|shard|grep|match|project|list|skip|tags",
        k,
        re.I,
    ):
        return "Auswahl und Watch"
    if re.search(
        "global|environment|dom|setup|require|preload|import|transform|resolve|module|root|sandbox|alias|deps|loader",
        k,
        re.I,
    ):
        return "Projekt und Umgebung"
    if re.search(
        "timer|timeout|parallel|serial|concurrent|worker|pool|isolat|random|seed|sequenc|retries", k, re.I
    ):
        return "Ausführung"
    if re.search("browser", k, re.I):
        return "Browser"
    if re.search("mock|spy|snapshot", k, re.I):
        return "Mocks und Snapshots"
    if re.search("permission|deny|allow|prompt|ignore-read|ignore-env", k, re.I):
        return "Berechtigungen"
    return "Weitere Optionen"


def valid(k):
    return bool(re.fullmatch(r"[a-z][A-Za-z0-9._]*", k))


def extra(include, rows):
    def documented(fw, key, section, topic, src):
        include(fw, key, section, topic, "Versionsdokumentation", src)

    def cfg(fw, key, src, method="Versionsdokumentation"):
        include(fw, "config." + key, "Konfiguration", groups(key), method, src)

    links = {
        "vitest": doclink("vitest", "docs/guide/cli.md"),
        "jest": doclink("jest", "docs/CLI.md"),
        "bun": doclink("bun", "docs/test/index.mdx"),
        "node": doclink("node", "doc/api/cli.md"),
        "mocha": "https://mochajs.org/running/cli/",
        "deno": "https://docs.deno.com/runtime/reference/cli/test/",
        "ava": doclink("ava", "docs/05-command-line.md"),
        "rstest": "https://rstest.rs/guide/cli",
    }
    # Accept only option rows. Ignore command examples and indented continuations.
    for fw in PINS:
        options = set()
        files = [fw] + [
            fw + "-" + cmd for cmd in SUBCOMMANDS.get(fw, ()) if (PUB / (fw + "-" + cmd + ".help")).exists()
        ]
        for cmd in SUBCOMMANDS.get(fw, ()):
            line = next(
                i
                for i, t in enumerate((PUB / (fw + ".help")).read_text().splitlines(), 1)
                if t.strip().startswith((("ava " if fw == "ava" else "") + cmd + " "))
            )
            include(fw, fw + " " + cmd, "CLI", "Unterbefehle", "CLI-Hilfe", links[fw])
            rows[(fw, fw + " " + cmd)]["help"] = fw + ".help#L" + str(line)
        for name in files:
            for i, line in enumerate((PUB / (name + ".help")).read_text().splitlines(), 1):
                m = re.match(r"^ {1,8}((?:(?:-[a-zA-Z0-9]|--[a-zA-Z][a-zA-Z0-9._-]*)(?:,\s+)?)+)", line)
                if not m:
                    continue
                aliases = re.findall(r"(?<!\w)--?[\w][\w.-]*", m[1])
                for word in aliases:
                    if word.endswith(".") and word + "*" in line:
                        word += "*"
                    if not word.startswith("--"):
                        continue
                    if fw == "node" and not re.search(r"^--(?:experimental-)?(?:test|watch)(?:-|$)", word):
                        continue
                    if word in options:
                        continue
                    options.add(word)
                    info = ", ".join(k for k in aliases if k != word)
                    include(
                        fw,
                        word,
                        "CLI",
                        groups(word),
                        "CLI-Hilfe",
                        links[fw],
                        ("Weitere Schreibweise " + info if info else ""),
                    )
                    rows[(fw, word)]["help"] = name + ".help#L" + str(i)
                    if fw == "mocha" and word not in (
                        "--help",
                        "--version",
                        "--list-interfaces",
                        "--list-reporters",
                        "--config",
                        "--package",
                    ):
                        cfg(fw, word.removeprefix("--"), links[fw], "CLI-Hilfe")
    for fw, files in [
        (
            "vitest",
            [
                "docs/api/test.md",
                "docs/api/describe.md",
                "docs/api/vi.md",
                "docs/api/hooks.md",
                "docs/api/mock.md",
                "docs/api/expect.md",
                "docs/api/expect-typeof.md",
            ],
        ),
        (
            "rstest",
            [
                "website/docs/en/api/runtime-api/test-api/" + k + ".mdx"
                for k in ("test", "describe", "hooks", "expect", "assert")
            ]
            + [
                "website/docs/en/api/runtime-api/rstest/" + k + ".mdx"
                for k in ("mock-functions", "mock-instance", "mock-modules", "fake-timers", "utilities")
            ],
        ),
        (
            "jest",
            ["docs/GlobalAPI.md", "docs/JestObjectAPI.md", "docs/MockFunctionAPI.md", "docs/ExpectAPI.md"],
        ),
    ]:
        for file in files:
            for depth, title, url in heads(fw, file):
                candidate = title.split("(")[0].strip().strip("`")
                if title.startswith("."):
                    candidate = "expect()" + title.split("(")[0]
                if file.endswith(("mock.md", "mock-instance.mdx")) and valid(candidate):
                    candidate = "mockFn." + candidate
                if file.endswith(("expect.md", "expect.mdx")) and valid(candidate) and "." not in candidate:
                    candidate = (
                        "expect." if (fw, "expect." + candidate) in rows else "expect()."
                    ) + candidate
                if file.endswith("expect-typeof.md") and valid(candidate):
                    candidate = "expectTypeOf()." + candidate
                if (fw, candidate) in rows:
                    documented(fw, candidate, "Test-API", "API", url)
                elif re.fullmatch(r"(?:test|it|describe)\.(?:[A-Za-z]+\.)+[A-Za-z]+", candidate):
                    documented(fw, candidate, "Test-API", "Verkettete Auswahl", url)
    # Leaf documentation paths supplement type exports. Numeric options do not
    # become separate rows just because they have several valid values.
    for fw, pat in [("vitest", "docs/config/**/*.md"), ("rstest", "website/docs/en/config/*/*.mdx")]:
        for path in (PUB / fw).glob(pat):
            name = path.stem
            if name in ("index", "_meta", "about"):
                continue
            if fw == "vitest":
                normalized = name.replace("-", "").lower()
                prefix = "browser." if path.parent.name == "browser" else ""
                match = next(
                    (
                        k[7:]
                        for f, k in rows
                        if f == fw and k.startswith("config.") and k[7:].lower() == prefix + normalized
                    ),
                    None,
                )
                if match is None:
                    text = path.read_text()
                    main = re.search(r"^# (?:test\.)?`?([a-z][a-zA-Z0-9.]+)`?(?:\s|$)", text, re.M)
                    if not main:
                        continue
                    match = main[1]
                    if prefix and not match.startswith(prefix):
                        match = prefix + match
            else:
                match = keycase(name)
            cfg(fw, match, doclink(fw, str(path.relative_to(PUB / fw))))
    for level, key, src in heads("jest", "docs/Configuration.md"):
        name = key.split("`")[0].strip().removesuffix(" [boolean]")
        if valid(name) and (("jest", "config." + name) in rows or level == 3 and key.startswith(name + "`")):
            cfg("jest", name, src)
    ava = "docs/06-configuration.md"
    for i, line in enumerate((PUB / "ava" / ava).read_text().splitlines(), 1):
        m = re.match(r"^- `(\w+)`:", line)
        if m and i < 70:
            cfg("ava", m[1], doclink("ava", ava, i))
    for file in (PUB / "bun" / "docs/runtime").glob("bunfig*.mdx"):
        for i, line in enumerate(file.read_text().splitlines(), 1):
            m = re.match(r"^###? `test\.([\w.]+)`", line)
            if m:
                cfg("bun", m[1], doclink("bun", str(file.relative_to(PUB / "bun")), i))
    name = "docs/test/configuration.mdx"
    section = ""
    for i, line in enumerate((PUB / "bun" / name).read_text().splitlines(), 1):
        if line.startswith("```"):
            section = ""
        if line.startswith("[") and "]" in line:
            section = line[1 : line.index("]")]
        match = re.match("^([a-zA-Z][a-zA-Z0-9]+) *=", line)
        if section.split(".")[0] == "test" and match:
            cfg("bun", (section[4:] + "." + match[1]).lstrip("."), doclink("bun", name, i))
    name = "cli/schemas/config-file.v1.json"
    schema = json.loads((PUB / "deno" / name).read_text())
    for k in schema["properties"]["test"]["properties"]:
        cfg("deno", k, doclink("deno", name), "Konfigurationsschema")

    for fw in ("vitest", "rstest"):
        first = fw == "vitest"
        folder = "docs/api/browser/" if first else "website/docs/en/api/runtime-api/browser-mode/"
        paths = (
            [
                "context.md",
                "commands.md",
                "assertions.md",
                "locators.md",
                "interactivity.md",
                "react.md",
                "vue.md",
                "svelte.md",
            ]
            if first
            else ["locator.mdx", "assertion.mdx", "commands.mdx", "keyboard.mdx", "react.mdx"]
        )
        for filename in paths:
            for depth, title, url in heads(fw, folder + filename):
                for part in title.strip("`").split(" / "):
                    if not valid(part):
                        continue
                    if filename == "context.md" and depth > 2:
                        key = ("page." if part in ("mark", "frameLocator") else "utils.") + part
                    elif part == "setTestIdAttribute":
                        key = part
                    elif "locator" in filename:
                        key = part if part.startswith("page") else "locator." + part
                    elif "assertion" in filename:
                        key = "expect.element()." + part if part.startswith("to") or part == "not" else part
                    elif "keyboard" in filename:
                        key = "keyboard." + part
                    elif filename in ("react.md", "svelte.md", "vue.md", "react.mdx"):
                        key = filename.split(".")[0] + "." + part
                    else:
                        key = part
                    documented(fw, key, "Browser", "Browser · " + filename.split(".")[0], url)
    path = "docs/api/browser/context.md"
    obj = ""
    for i, line in enumerate((PUB / "vitest" / path).read_text().splitlines(), 1):
        m = re.match(r"^export const (page|server|utils): [{]", line)
        if m:
            obj = m[1]
            continue
        if line.startswith("}"):
            obj = ""
        if not obj:
            continue
        m = re.match(r"^(  |    )([a-zA-Z]+)(?:<T>)?[:(]", line)
        if m:
            prefix = obj + "." + ("aria." if obj == "utils" and m[1] == "    " else "")
            documented("vitest", prefix + m[2], "Browser", "Browser · context", doclink("vitest", path, i))
    for op in ("readFile", "writeFile", "removeFile"):
        documented(
            "vitest",
            "server.commands." + op,
            "Browser",
            "Browser · commands",
            doclink("vitest", "docs/api/browser/commands.md", 26),
        )
    for op in ("commands", "Locator", "expect.element().toMatchScreenshot"):
        documented(
            "rstest",
            op,
            "Browser",
            "Browser · index",
            doclink("rstest", "website/docs/en/api/runtime-api/browser-mode/index.mdx"),
        )
    for file, prefix in [
        ("vitest", "Vitest"),
        ("test-case", "TestCase"),
        ("test-suite", "TestSuite"),
        ("test-module", "TestModule"),
        ("test-collection", "TestCollection"),
        ("test-specification", "TestSpecification"),
        ("test-project", "TestProject"),
        ("reporters", "Reporter"),
        ("plugin", "Plugin"),
    ]:
        for level, k, url in heads("vitest", "docs/api/advanced/" + file + ".md"):
            if valid(k):
                documented("vitest", prefix + "." + k, "Erweiterungen", "Runner und Reporter", url)
    name = "docs/api/advanced/runner.md"
    for i, line in enumerate((PUB / "vitest" / name).read_text().splitlines(), 1):
        m = re.match(r"^  ([a-z]\w+)\??:\s*\(", line)
        if m:
            documented(
                "vitest",
                "VitestRunner." + m[1],
                "Erweiterungen",
                "Runner und Reporter",
                doclink("vitest", name, i),
            )
    for file in ("instance", "reporter", "rstest-core"):
        for level, k, url in heads("rstest", "website/docs/en/api/javascript-api/" + file + ".mdx"):
            if valid(k):
                documented(
                    "rstest",
                    ("Reporter." if file == "reporter" else "") + k,
                    "Erweiterungen",
                    "Runner und Reporter",
                    url,
                )
    for level, title, src in heads("vitest", "docs/api/expect.md"):
        if title in ("toMatchAriaSnapshot", "toMatchAriaInlineSnapshot"):
            documented("vitest", "expect()." + title, "Browser", "DOM-Snapshots", src)
    for level, title, src in heads("jest", "docs/ExpectAPI.md"):
        item = title.split("(")[0]
        if item.startswith("this.") or item == "SERIALIZABLE_PROPERTIES":
            documented("jest", item, "Erweiterungen", "Eigene Matcher", src)
    for item in (
        "locator",
        "frameLocator",
        "getByRole",
        "getByText",
        "getByLabel",
        "getByPlaceholder",
        "getByAltText",
        "getByTitle",
        "getByTestId",
        "elementLocator",
        "keyboard",
    ):
        documented(
            "rstest",
            "page." + item,
            "Browser",
            "Browser · page",
            doclink("rstest", "website/docs/en/api/runtime-api/browser-mode/locator.mdx", 46),
        )
    for op, n in (("after", 214), ("afterEach", 226)):
        documented(
            "ava",
            "test." + op + ".always",
            "Test-API",
            "Hooks",
            doclink("ava", "docs/01-writing-tests.md", n),
        )
    for level, title, src in heads("node", "doc/api/assert.md"):
        item = title.split("(")[0]
        if item.startswith(("assert.", "tracker.")) and ("node", item) in rows:
            documented("node", item, "Test-API", "Assertions", src)
    for fw in ("vitest", "rstest", "bun"):
        if fw == "vitest":
            name = "docs/guide/test-context.md"
            if (PUB / fw / name).exists():
                for level, k, url in heads(fw, name):
                    if valid(k) and ("vitest", "t." + k) in rows:
                        documented(fw, "t." + k, "Test-API", "Testkontext", url)
    for level, title, src in heads("node", "doc/api/test.md"):
        line = int(src.split("#L")[1])
        if title.startswith("ctx."):
            prefix = "mockProperty.mock." if line > 2441 else "mockModule." if line > 2418 else "mockFn.mock."
            key = prefix + title.split("(")[0].split(".")[1]
            documented("node", key, "Test-API", "Mocks und Module", src)
        if title.startswith("assert.register"):
            documented("node", "test.assert.register", "Test-API", "Assertions", src)
        if title.startswith("Event:"):
            match = re.search(r"'(test:[\w:]+)'", title)
            if match:
                documented("node", match[1], "Erweiterungen", "Ereignisse", src)
        key = title.split("(")[0].replace("context.", "t.").replace("timers.", "mock.timers.")
        if ("node", key) in rows:
            documented("node", key, "Test-API", "Testkontext", src)
    for fw in ("vitest", "rstest", "bun", "jest", "node", "deno", "ava", "mocha"):
        for label in ("filter", "deadline"):
            include(fw, "workflow." + label, "Abläufe", "Auswahl und Zeitlimits", "Verhalten", BASE_URLS[fw])
        if fw in ("vitest", "jest"):
            include(fw, "workflow.projects", "Abläufe", "Projektauswahl", "Verhalten", BASE_URLS[fw])
        if fw == "vitest":
            include(
                fw,
                "workflow.unselectedBrowser",
                "Abläufe",
                "Projektauswahl",
                "Verhalten",
                doclink(fw, "docs/guide/browser/index.md", 45),
            )
            include(fw, "workflow.setup", "Abläufe", "Projektauswahl", "Verhalten", BASE_URLS[fw])
        if fw in ("jest", "bun", "node", "mocha"):
            include(fw, "callback.done", "Abläufe", "Asynchrone Tests", "Verhalten", BASE_URLS[fw])
        for (f, key), row in list(rows.items()):
            if f == fw and row["section"] == "Konfiguration":
                row["category"] = groups(key)
