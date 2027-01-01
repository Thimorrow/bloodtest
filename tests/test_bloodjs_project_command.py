"""BloodJS runs what the package's own test command selects, without running it."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = os.environ.get("BLOODTEST_BINARY", str(ROOT / "bloodtest"))
PASS = 'test("ok", () => { expect(1).toBe(1); });'


class ProjectCase(unittest.TestCase):
    def project(self, files):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        for name, text in files.items():
            file = root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text if isinstance(text, str) else json.dumps(text))
        return root

    def run_project(self, root, *args):
        proc = subprocess.run([BIN, "--blood", "--json", "--test-ids", *args], cwd=root, text=True, capture_output=True,
                              timeout=30, env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"})
        self.assertTrue(proc.stdout, proc)
        return proc.returncode, json.loads(proc.stdout)

    def ids(self, root, report):
        return sorted((os.path.relpath(item["file"], root), item.get("project") or "", *item["titles"]) for item in report["tests"])

    def check(self, files, expected, code=0, errors=(), other=None):
        """Compare (file, project, titles...) and require each error text. Every
        test must pass, except those that `other` maps to another status."""
        root = self.project(files)
        status, report = self.run_project(root)
        self.assertEqual(self.ids(root, report), sorted(expected), report)
        statuses = {test: item["status"] for item in report["tests"] for test in self.ids(root, {"tests": [item]})}
        self.assertEqual({test: found for test, found in statuses.items() if found != "passed"}, other or {}, report)
        found = [item["status"] for item in report["tests"]]
        self.assertEqual((report["passed"], report["skipped"]), (found.count("passed"), found.count("skipped")), report)
        self.assertEqual((status, bool(report["failed"])), (code, bool(code)), report)
        self.assertGreaterEqual(report["failed"], found.count("failed"), report)
        self.assertEqual(len(report["errors"]), len(errors), report)
        for text in errors:
            self.assertIn(text, "\n".join(report["errors"]))
        return report


class Scripts(ProjectCase):
    def test_a_chained_script_selects_its_only_runner(self):
        report = self.check({
            "package.json": {"scripts": {"test": "npm run lint && cross-env MODE=strict jest --ci", "lint": "eslint . && touch side-effect"},
                             "jest": {"testMatch": ["**/chosen.js"]}},
            "chosen.js": 'test("mode", () => { expect(process.env.MODE).toBe("strict"); });',
            "other.test.js": 'throw new Error("must not run");',
        }, [("chosen.js", "", "mode")])
        self.assertIn("Not run: npm run lint", report["logs"])

    def test_named_paths_narrow_the_configured_files(self):
        root = self.project({
            "package.json": {"scripts": {"test": "jest --config config/jest.config.json"}},
            "config/jest.config.json": {"rootDir": "..", "testMatch": ["**/*.chosen.js"], "setupFiles": ["./setup.js"]},
            "setup.js": "globalThis.ready = 1;",
            "a/one.chosen.js": 'test("one", () => { expect(ready).toBe(1); });',
            "a/one.test.js": 'throw new Error("must not run");',
            "b/two.chosen.js": 'test("two", () => { expect(ready).toBe(1); });',
            "b/loose.js": 'test("loose", () => { expect(ready).toBe(1); });',
        })
        one, two = ("a/one.chosen.js", "", "one"), ("b/two.chosen.js", "", "two")
        for args, expected in ((["a/one.chosen.js"], [one]), (["a"], [one]), (["a", "b/two.chosen.js"], [one, two]),
                               (["b/loose.js"], [("b/loose.js", "", "loose")])):
            with self.subTest(args=args):
                status, report = self.run_project(root, *args)
                self.assertEqual((status, self.ids(root, report)), (0, expected), report)
        self.assertEqual(self.run_project(root, "missing.js")[0], 1)

    def test_scripts_with_shell_syntax_or_two_runners_keep_ordinary_discovery(self):
        for script in ("jest; true", "jest | cat", "jest $FILES", "jest & wait", "jest && jest --ci", "./run-tests && jest"):
            with self.subTest(script=script):
                self.check({
                    "package.json": {"scripts": {"test": script}, "jest": {"testMatch": ["**/chosen.js"]}},
                    "chosen.js": 'throw new Error("must not run");',
                    "other.test.js": 'import { test, expect } from "@jest/globals"; ' + PASS,
                }, [("other.test.js", "", "ok")])

    def test_a_package_without_a_test_script_uses_its_declared_framework(self):
        self.check({
            "package.json": {"scripts": {"test:unit": "vitest run"}, "devDependencies": {"vitest": "3.2.4"}},
            "vitest.config.ts": 'export default { test: { globals: true, include: ["checks/*.ts"] } };',
            "checks/a.ts": PASS,
            "b.test.ts": 'throw new Error("must not run");',
        }, [("checks/a.ts", "", "ok")])

    def test_bun_paths_and_environment(self):
        bun = 'import { test, expect } from "bun:test"; test("tz", () => { expect(process.env.AREA).toBe("unit"); });'
        self.check({
            "package.json": {"scripts": {"test": "AREA=unit bun test $(find ./src -path '*/cases/*.js' -type f)"}},
            "src/cases/one.js": bun,
            "src/deep/cases/two.js": bun,
            "src/other.test.js": 'throw new Error("must not run");',
        }, [("src/cases/one.js", "", "tz"), ("src/deep/cases/two.js", "", "tz")])


class VitestConfig(ProjectCase):
    package = {"type": "module", "scripts": {"test": "vitest run"}}

    def test_an_evaluated_config_selects_and_prepares_files(self):
        self.check({
            "package.json": self.package,
            "vitest.config.ts": """
                import { defineConfig, configDefaults } from "vitest/config";
                import { fileURLToPath, URL } from "node:url";
                const kinds = ["unit", "api"];
                export default defineConfig(async () => ({
                    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
                    define: { VERSION: JSON.stringify("1.2") },
                    test: {
                        globals: true, include: kinds.map(kind => `${kind}/**/*.check.ts`),
                        exclude: [...configDefaults.exclude, "**/skipped/**"],
                        env: { AREA: "north" }, setupFiles: ["./setup.ts"],
                    },
                }));
            """,
            "setup.ts": "globalThis.ready = true;",
            "src/value.ts": "export const value = 7;",
            "unit/a.check.ts": """
                import { value } from "@/value";
                test("prepared", () => { expect([value, VERSION, process.env.AREA, ready]).toEqual([7, "1.2", "north", true]); });
            """,
            "api/skipped/b.check.ts": 'throw new Error("must not run");',
            "c.test.ts": 'throw new Error("must not run");',
        }, [("unit/a.check.ts", "", "prepared")])

    def test_a_path_without_extension_follows_the_order_of_vite(self):
        test = """import { test, expect } from "vitest"; import file from "./file"; import folder from "./folder"; import data from "./data";
            test("order", () => { expect([file, folder, data.v]).toEqual(%s); });"""
        files = {f"{name}.{ext}": f"export default '{ext}'" for name in ("file", "folder/index") for ext in ("ts", "js", "mjs")}
        for resolve, expected in (("{}", ["mjs", "mjs", 1]), ("{ extensions: ['.js', '.ts', '.json'] }", ["js", "js", 1]),
                                  ("{ extensions: ['.ts', '.js', '.json'] }", ["ts", "ts", 1])):
            for config in (f"export default {{ resolve: {resolve} }};", f"export default (() => ({{ resolve: {resolve} }}))();"):
                with self.subTest(config=config):
                    self.check({"package.json": self.package, "vitest.config.js": config, "data.json": {"v": 1}, **files,
                                "a.test.js": test % json.dumps(expected)}, [("a.test.js", "", "order")])

    def test_projects_and_workspace_packages_name_their_tests(self):
        self.check({
            "package.json": self.package,
            "vitest.config.ts": """
                export default { test: { globals: true, projects: [
                    "packages/*",
                    { extends: true, test: { name: "root", include: ["root.test.ts"] } },
                ] } };
            """,
            "root.test.ts": PASS,
            "packages/a/package.json": {"name": "@demo/a"},
            "packages/a/vitest.config.ts": "export default { test: { globals: true } };",
            "packages/a/a.test.ts": PASS,
            "packages/b/package.json": {"name": "@demo/b"},
            "packages/b/b.test.ts": 'import { test, expect } from "vitest"; ' + PASS,
        }, [("packages/a/a.test.ts", "@demo/a", "ok"), ("packages/b/b.test.ts", "@demo/b", "ok"), ("root.test.ts", "root", "ok")])

    def test_unsupported_options_fail_visibly_and_still_run_the_tests(self):
        self.check({
            "package.json": self.package,
            "vitest.config.ts": """
                import transform from "some-transform-plugin";
                export default { plugins: [transform()], test: { globals: true, globalSetup: "./global.ts" } };
            """,
            "a.test.ts": PASS,
        }, [("a.test.ts", "", "ok")], 1, ["Unsupported test.globalSetup", "Unsupported plugin some-transform-plugin"])

    def typecheck(self, checker, options="", source=None):
        """A project whose tsc is a shell script, with PATH left empty."""
        files = {
            "package.json": self.package,
            "vitest.config.ts": """export default { test: { projects: [{ test: { name: "types", include: ["a.types.ts"],
                typecheck: { enabled: true, include: ["*.types.ts"], %s } } }] } };""" % options,
            "a.types.ts": source or """import { test, describe } from "vitest";
test("first", () => {
  const n: number = "x";
});
describe("group", () => { test("ü second", () => { let ok; }); test.todo("later"); });
""",
            "node_modules/.bin/tsc": "#!/bin/sh\n" + checker,
        }
        root = self.project(files)
        (root / "node_modules/.bin/tsc").chmod(0o755)
        status, report = self.run_project(root)
        types = sorted((*item["titles"], item["status"]) for item in report["tests"] if item["titles"][0] == "a.types.ts")
        return status, types, report

    def test_a_typecheck_project_reports_each_type_test(self):
        status, types, report = self.typecheck('case "$*" in *"--noEmit"*"--pretty false"*) exit 0;; esac; exit 3')
        passed = [("a.types.ts", "first", "passed"), ("a.types.ts", "group", "later", "skipped"), ("a.types.ts", "group", "ü second", "passed")]
        self.assertEqual((status, types), (0, passed), report)
        # The runtime tests of the same file still count.
        self.assertEqual((report["passed"], report["skipped"], report["files"]), (4, 2, 2), report)

        status, types, report = self.typecheck("echo 'a.types.ts(3,9): error TS2322: Wrong type.'; echo '  More.'; exit 2")
        self.assertEqual((status, types[0], types[2][-1]), (1, ("a.types.ts", "first", "failed"), "passed"), report)
        self.assertIn("a.types.ts > first > 3:9: error TS2322: Wrong type.\n  More.", report["errors"][0])

        status, types, report = self.typecheck("echo 'a.types.ts(5,56): error TS1: Second.'; exit 2")
        self.assertEqual((status, types[2]), (1, ("a.types.ts", "group", "ü second", "failed")), report)

    def test_a_typecheck_failure_outside_the_tests_is_never_green(self):
        for checker, options, reason, code in (
            ("echo 'a.types.ts(1,1): error TS1: Outside.'; exit 2", "", "Outside.", 1),
            ("echo 'src/b.ts(1,1): error TS1: Source.'; exit 2", "", "Source.", 1),
            ("echo 'src/b.ts(1,1): error TS1: Source.'; exit 2", "ignoreSourceErrors: true", "", 0),
            ("echo 'error TS5083: No config.'; exit 1", "", "No config.", 1),
            ("exit 0", "checker: 'none'", "Cannot run none", 1),
            ("exit 0", "only: true", "Unsupported test.typecheck.only", 1),
        ):
            with self.subTest(checker=checker, options=options):
                status, types, report = self.typecheck(checker, options)
                self.assertEqual((status, len(report["errors"])), (code, code), report)
                self.assertIn(reason, "".join(report["errors"]))
        for call in ('test.each([1])("n", () => {})', "test(`a${1}`, () => {})", 'test.only("n", () => {})'):
            with self.subTest(call=call):
                status, types, report = self.typecheck("exit 0", source='import { test } from "vitest"; ' + call)
                self.assertEqual((status, types), (1, []), report)
                self.assertIn("Typecheck: Unsupported", "".join(report["errors"]))

    def test_a_config_that_cannot_run_is_an_error(self):
        for config, reason in (("export default missing;", "missing"), ("while (true) {} export default {};", "limit"), ("export default 5;", "configuration object")):
            with self.subTest(config=config):
                self.check({
                    "package.json": self.package, "vitest.config.ts": "const name = 'x';" + config,
                    "a.test.ts": 'import { test, expect } from "vitest"; ' + PASS,
                }, [("a.test.ts", "", "ok")], 1, [reason])

    def test_an_empty_selection_is_never_green(self):
        files = {"package.json": self.package, "vitest.config.ts": 'export default { test: { include: ["none/*.ts"], passWithNoTests: PASSES } };',
                 "a.test.ts": PASS}
        for passes, code in (("false", 1), ("true", 0)):
            root = self.project({**files, "vitest.config.ts": files["vitest.config.ts"].replace("PASSES", passes)})
            status, report = self.run_project(root)
            self.assertEqual((status, report["tests"], report["passed"], report["files"]), (code, [], 0, 0), report)
            self.assertIn("No ", json.dumps([report["errors"], report["logs"]]))


class JestConfig(ProjectCase):
    def package(self, config=None, command="jest"):
        return {"scripts": {"test": command}, **({"jest": config} if config else {})}

    def test_default_and_configured_selection(self):
        files = {"src/__tests__/helper.js": PASS, "src/a.spec.jsx": PASS, "lib/b.test.ts": PASS, "src/plain.js": 'throw new Error("must not run");'}
        self.check({"package.json": self.package(), **files},
                   [("lib/b.test.ts", "", "ok"), ("src/__tests__/helper.js", "", "ok"), ("src/a.spec.jsx", "", "ok")])
        self.check({"package.json": self.package({"roots": ["<rootDir>/src"], "testPathIgnorePatterns": ["/__tests__/"]}), **files},
                   [("src/a.spec.jsx", "", "ok")])
        self.check({"package.json": self.package({"testRegex": "/lib/.*\\.ts$"}), **files}, [("lib/b.test.ts", "", "ok")])
        self.check({"package.json": self.package(None, "jest SRC --testPathIgnorePatterns=spec"), **files}, [("src/__tests__/helper.js", "", "ok")])

    def test_a_pattern_without_files_fails_like_jest(self):
        for command, code in (("jest nowhere", 1), ("jest nowhere --passWithNoTests", 0)):
            root = self.project({"package.json": self.package(None, command), "a.test.js": 'throw new Error("must not run");'})
            status, report = self.run_project(root)
            self.assertEqual((status, report["tests"], report["files"], report["failed"]), (code, [], 0, code), report)

    def test_setup_globals_and_module_names(self):
        self.check({
            "package.json": self.package(None, "jest --config config/jest.config.ts"),
            # Without import or export a TypeScript file is CommonJS.
            "config/jest.config.ts": """
                const path = require("path");
                const config: Record<string, unknown> = {
                    rootDir: path.join(__dirname, ".."), globals: { LEVEL: 3 }, setupFilesAfterEnv: ["<rootDir>/config/setup.js"],
                    moduleNameMapper: { "^~/(.*)$": ["<rootDir>/missing/$1", "<rootDir>/src/$1"], "\\\\.css$": "<rootDir>/config/style.js" },
                };
                module.exports = config;
            """,
            "config/setup.js": "const { value } = require('../src/value'); global.prepared = value;",
            "config/style.js": "module.exports = { red: 'mapped' };",
            "src/value.js": "exports.value = 9;",
            "src/value.test.js": """
                const { value } = require("~/value");
                const style = require("./a.css");
                test("mapped", () => { expect([value, style.red, LEVEL, prepared]).toEqual([9, "mapped", 3, 9]); });
            """,
        }, [("src/value.test.js", "", "mapped")])

    def test_packages_of_the_project_are_found_by_name(self):
        body = 'test("%s", () => { expect(require("%s")).toBe(7); });'
        self.check({
            "package.json": self.package({"modulePathIgnorePatterns": ["<rootDir>/old/"], "snapshotFormat": {"escapeString": True, "printBasicPrototype": True}}),
            # Jest ignores "exports" here and takes the index when "main" was never built.
            "packages/core/package.json": {"name": "core", "main": "dist/core.js", "exports": {".": "./dist/core.js"}},
            "packages/core/index.ts": "export const value: number = 4;",
            "packages/core/extra.ts": "export const more = 5;",
            "node_modules/uses/package.json": {"name": "uses"},
            "node_modules/uses/index.js": 'exports.value = () => require("core").value;',
            "f.test.js": 'import { value } from "uses"; test("installed", () => { expect(value()).toBe(4); });',
            "packages/built/package.json": {"name": "built", "main": "lib/built.js"},
            "packages/built/lib/built.js": "module.exports = 7;",
            "old/package.json": {"name": "old"}, "old/index.js": "module.exports = 7;",
            "one/package.json": {"name": "twice"}, "one/index.js": "module.exports = 7;",
            "two/package.json": {"name": "twice"}, "two/index.js": "module.exports = 7;",
            "a.test.js": 'import { value } from "core"; import { more } from "core/extra"; test("source", () => { expect([value, more]).toEqual([4, 5]); });',
            "b.test.js": body % ("main", "built"),
            "c.test.js": body % ("ignored", "old"),
            "d.test.js": body % ("ambiguous", "twice"),
            "deep/side.js": "module.exports = 7;",
            # The boundary of a relative request is the package, not the folder of the test.
            "deep/er/e.test.js": 'test("above", () => { expect(require.resolve("../side", {paths: [__dirname]})).toMatch(/side.js$/); });',
        }, [("a.test.js", "", "source"), ("b.test.js", "", "main"), ("c.test.js", "", "ignored"), ("d.test.js", "", "ambiguous"), ("deep/er/e.test.js", "", "above"), ("f.test.js", "", "installed")], 1, ["Cannot find module 'old'", "Cannot find module 'twice'"],
            {("c.test.js", "", "ignored"): "failed", ("d.test.js", "", "ambiguous"): "failed"})

    def test_an_import_takes_the_require_build_of_a_package(self):
        for command, build in (("jest", "require"), ("node --experimental-vm-modules node_modules/jest/bin/jest.js", "import"),
                               ("NODE_OPTIONS=--experimental-vm-modules jest", "import")):
            with self.subTest(command=command):
                self.check({
                    "package.json": self.package(command=command),
                    "node_modules/dual/package.json": {"name": "dual", "exports": {"import": "./a.mjs", "require": "./b.js"}},
                    "node_modules/dual/a.mjs": 'export const build = "import";',
                    "node_modules/dual/b.js": 'exports.build = "require";',
                    "a.test.js": 'import { build } from "dual"; test("build", () => { expect(build).toBe("%s"); });' % build,
                }, [("a.test.js", "", "build")])

    def test_a_module_loaded_at_run_time_has_require(self):
        self.check({
            "package.json": self.package(),
            "plugin.ts": 'import { sep } from "path"; export const name = (file: string): string => sep + require("path").basename(file);',
            "load.js": 'module.exports = file => require(file);',
            # The first module loaded at run time loads the second one.
            "outer.js": 'module.exports = file => require(file);',
            "a.test.js": """
                test("name", () => {
                    const file = [__dirname, "plugin.ts"].join("/");
                    const outer = require("./load")([__dirname, "outer.js"].join("/"));
                    expect(outer(file).name("/x/y.js")).toBe("/y.js");
                });""",
        }, [("a.test.js", "", "name")])

    def test_a_resolved_value_did_not_throw(self):
        self.check({
            "package.json": self.package(),
            "a.test.js": """
                test("value", async () => {
                    await expect(Promise.resolve()).resolves.not.toThrow();
                    await expect(Promise.resolve(new Error("x"))).resolves.toThrow("x");
                    await expect(Promise.resolve(() => { throw new Error("y"); })).resolves.toThrow("y");
                });
                test("missing", async () => { await expect(Promise.resolve(1)).resolves.toThrow(); });""",
        }, [("a.test.js", "", "missing"), ("a.test.js", "", "value")], 1, ["toThrow"], {("a.test.js", "", "missing"): "failed"})

    def test_the_configured_snapshot_format(self):
        test = "test('list', () => { expect([{ a: '\"' }]).toMatchInlineSnapshot(`\n%s\n`); });"
        old, new = 'Array [\n  Object {\n    "a": "\\\\"",\n  },\n]', '[\n  {\n    "a": """,\n  },\n]'
        for config, text, code in (({"snapshotFormat": {"escapeString": True, "printBasicPrototype": True}}, old, 0), ({}, old, 1), ({}, new, 0)):
            with self.subTest(config=config, text=text):
                case = ("a.test.js", "", "list")
                self.check({"package.json": self.package(config), "a.test.js": test % text}, [case], code,
                           ["Inline snapshot mismatch"] if code else [], {case: "failed"} if code else {})

    def test_a_project_with_its_own_babel_plugins_compiles_with_babel(self):
        # A stand-in for @babel/core that shows which files, options and plugins reach it.
        core = """
            const path = require("path");
            exports.loadPartialConfigSync = options => {
                const { plugins, presets } = require(path.join(options.root, "babel.config.js"));
                const item = name => ({ value: name.startsWith(".") ? require(path.join(options.root, name)) : null,
                    file: { resolved: name.startsWith(".") ? path.join(options.root, name) : options.root + "/node_modules/" + name + "/index.js" } });
                return { options: { ...options, plugins: plugins.map(item), presets: presets.map(item) } };
            };
            exports.transformSync = (code, options) => {
                if (options.presets.length || options.plugins.length !== 1) throw new Error("official plugins must not run");
                return { code: options.plugins[0].value(code, options) };
            };
        """
        files = {
            "package.json": self.package({"transformIgnorePatterns": ["/plain/"]}),
            "babel.config.js": "module.exports = { presets: ['@babel/preset-env'], plugins: ['@babel/plugin-transform-classes', './plugin.js'] };",
            "plugin.js": "require('tsx/cjs'); module.exports = require('./impl.ts').default;",
            "impl.ts": "const wrap = (text: string) => { const { basename } = require('path'); return basename(text); };"
                       "export default (code: string, options: { filename: string }) => code.replace('NAME', wrap(options.filename));",
            "node_modules/tsx/package.json": {"name": "tsx", "exports": {"./cjs": "./dist/cjs/index.cjs"}},
            "node_modules/tsx/dist/cjs/index.cjs": "throw new Error('the hook must not run');",
            "node_modules/@babel/core/package.json": {"name": "@babel/core", "main": "index.js"},
            "node_modules/@babel/core/index.js": core,
            "src/typed.ts": "export const typed: string = 'NAME';",
            "plain/kept.js": "export const kept = 'NAME';",
            "a.test.ts": "import { typed } from './src/typed'; import { kept } from './plain/kept';"
                         "test('NAME', () => { expect([typed, kept]).toEqual(['typed.ts', 'NAME']); });",
            "b.test.ts": "import { typed } from './src/typed'; test('NAME', () => { expect(typed).toBe('typed.ts'); });",
        }
        self.check(files, [("a.test.ts", "", "a.test.ts"), ("b.test.ts", "", "b.test.ts")])
        self.check({**files, "impl.ts": "export default () => { throw new Error('broken plugin'); };"}, [], 1, ["broken plugin"] * 2)

    def test_projects_and_environment_comments(self):
        self.check({
            "package.json": self.package({"projects": ["<rootDir>/packages/*"]}),
            "packages/a/package.json": {"name": "a", "jest": {"testMatch": ["**/only.js"]}},
            "packages/a/only.js": 'test("node", () => { expect(typeof window).toBe("undefined"); });',
            "packages/a/a.test.js": 'throw new Error("must not run");',
            "packages/b/package.json": {"name": "b"},
            "packages/b/b.test.js": "/** @jest-environment ./custom.js */ " + PASS,
        }, [("packages/a/only.js", "", "node")], 1, ["Test environment './custom.js' is unsupported"])

    def test_scripts_in_a_module_package_stay_commonjs(self):
        self.check({
            "package.json": {"type": "module", **self.package({"setupFilesAfterEnv": ["./setup.js"]})},
            "setup.js": 'const { join } = require("path"); global.joined = join("a", "b");',
            "a.test.js": 'test("setup", () => { expect(joined).toBe("a/b"); });',
        }, [("a.test.js", "", "setup")])

    def test_mocks_in_a_commonjs_test(self):
        self.check({
            "package.json": self.package(),
            "price.js": "exports.price = () => 1;",
            "total.js": 'const { price } = require("./price"); exports.total = count => count * price();',
            "total.test.js": """
                jest.mock("./price", () => ({ price: () => 5 }));
                const { total } = require("./total");
                test("mocked", () => { expect(total(2)).toBe(10); });
            """,
        }, [("total.test.js", "", "mocked")])


class Titles(ProjectCase):
    def test_table_values_follow_each_framework(self):
        rows = "[[() => 1], [new Date(0)], [[1, 2]], [0], [NaN]]"
        noop = "() => {}"
        self.check({
            "package.json": {"scripts": {"test": "jest"}},
            "a.test.js": f'test.each({rows})("j %s", {noop});',
        }, [("a.test.js", "", f"j {text}") for text in ("() => 1", "1970-01-01T00:00:00.000Z", "[ 1, 2 ]", "0", "NaN")])
        self.check({
            "package.json": {"scripts": {"test": "vitest run"}},
            "a.test.js": f'''import {{ test }} from "vitest";
                test.each([[() => 1], [0], [-0]])("v %s", {noop});
                test.each([[{{ leap: 0, back: -0 }}]])("o %o", {noop});
                test.each([{{ n: 0 }}])("n $n", {noop});''',
        }, [("a.test.js", "", text) for text in ("v () => 1", "v 0", "v -0", "o { leap: +0, back: -0 }", "n +0")])
        self.check({
            "package.json": {"scripts": {"test": "bun test"}},
            "a.test.js": f'import {{ test }} from "bun:test"; test.each([NaN, Infinity, -Infinity])("b %s", {noop});',
        }, [("a.test.js", "", f"b {text}") for text in ("NaN", "Infinity", "-Infinity")])

    def test_host_timers_describe_themselves(self):
        self.check({
            "package.json": {"scripts": {"test": "jest"}},
            "a.test.js": """test("timers", () => {
                expect([queueMicrotask.name, queueMicrotask.length, setTimeout.length, process.nextTick.name]).toEqual(["queueMicrotask", 1, 2, "nextTick"]);
                expect(typeof queueMicrotask.bind(globalThis)).toBe("function");
            });""",
        }, [("a.test.js", "", "timers")])


if __name__ == "__main__":
    unittest.main()
