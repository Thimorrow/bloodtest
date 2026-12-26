"""Package scope and map resolution with standalone BloodJS and a Node ESM oracle."""

import json
import shutil
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class PackageResolution(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.entry = "tests/case.test.mjs"

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def manifest(self, directory=".", **fields):
        self.write(f"{directory}/package.json", json.dumps({"type": "module", **fields}))

    def run_cli(self, *args):
        return sp.run(args, cwd=self.root, env={"PATH": "", "HOME": str(self.root)},
                      capture_output=True, text=True, timeout=15)

    def check(self, source, error=None, *, config=False):
        self.write(self.entry, 'import {test, expect} from "vitest";\n' + source)
        args = ["--config", "vitest.config.ts"] if config else [self.entry]
        proc = self.run_cli(ROOT / "bloodjs", "--test", "--json", *args)
        self.assertEqual(proc.returncode, int(error is not None), proc)
        data = json.loads(proc.stdout)
        self.assertEqual((data["engine"], data["files"], data["skipped"]), ("bloodjs", 1, 0), data)
        counts = (0, 1) if error else (1, 0)
        self.assertEqual((data["passed"], data["failed"]), counts, data)
        self.assertEqual(len(data["errors"]), counts[1], data)
        if error:
            self.assertIn(error, data["errors"][0])

    def probe(self, spec, expected=None, *, error=None, node_error=None, node=True):
        source = f'import {{value}} from {json.dumps(spec)};\n'
        self.check(source + f'test("value", () => expect(value).toBe({json.dumps(expected)}));', error)
        if NODE and node:
            path = self.write("tests/probe.mjs", source + "console.log(JSON.stringify(value));")
            proc = self.run_cli(NODE, path)
            self.assertEqual(proc.returncode, int(error is not None), proc)
            if error:
                self.assertIn(node_error, proc.stderr)
            else:
                self.assertEqual(json.loads(proc.stdout), expected, proc)

    def test_self_before_installed_copy_failure_and_repair(self):
        self.manifest(name="@team/lib", exports={".": "./src/index.mjs", "./counter": "./src/n.mjs"})
        self.write("src/index.mjs", 'export {value} from "@team/lib/counter";')
        self.write("src/n.mjs", "export const value = 42;")
        self.manifest("node_modules/@team/lib", exports={".": "./old.mjs", "./private": "./old.mjs"})
        self.write("node_modules/@team/lib/old.mjs", "export const value = -1;")
        self.probe("@team/lib", 42)
        self.probe("@team/lib/counter", 42)
        self.probe("@team/lib/private", error="package export", node_error="ERR_PACKAGE_PATH_NOT_EXPORTED")
        body = """
            import {value} from "@team/lib";
            import * as direct from "../src/n.mjs";
            import * as counter from "@team/lib/counter";
            test("shared counter", () => {
                expect(direct).toBe(counter);
                expect(value).toBe(42);
            });
        """
        for n in (42, 43, 42):
            self.write("src/n.mjs", f"export const value = {n};")
            self.check(body, "shared counter" if n == 43 else None)

    def test_nearest_scope_and_missing_packages(self):
        self.manifest(name="local-pkg", exports="./index.mjs")
        self.write("index.mjs", "export const value = 9;")
        self.probe("local-pkg", 9)
        self.manifest("tests")
        self.probe("local-pkg", error="unsupported import 'local-pkg'", node_error="ERR_MODULE_NOT_FOUND")
        self.manifest("tests", name="local-pkg", main="./main.mjs")
        self.write("tests/main.mjs", "export const value = 1;")
        self.probe("local-pkg", error="unsupported import 'local-pkg'", node_error="ERR_MODULE_NOT_FOUND")
        self.manifest("node_modules/local-pkg", exports="./other.mjs")
        self.write("node_modules/local-pkg/other.mjs", "export const value = 2;")
        self.probe("local-pkg", 2)
        self.probe("@team/missing", error="unsupported import '@team/missing'", node_error="ERR_MODULE_NOT_FOUND")

    def test_patterns_specificity_suffixes_and_conditions(self):
        pkg = "node_modules/@team/maps"
        self.manifest(pkg, exports={
            "./*": "./generic.mjs",
            "./*/exact.js": "./wrong.mjs",
            "./parts/*": "./parts/*.mjs",
            "./parts/*.js": {
                "types": "./unused.d.ts", "browser": "./wrong.mjs",
                "node": {"require": "./wrong.mjs"},
                "import": "./esm/*/copy-*.mjs", "default": "./wrong.mjs",
            },
            "./parts/exact.js": "./exact.mjs",
            "./parts/deep/*": {"default": "./deep/*.mjs", "import": "./wrong.mjs"},
            "./parts/*/*": "./wrong.mjs",
        })
        for path in ("generic", "exact", "parts/a/b", "esm/x/copy-x", "deep/y.js", "wrong"):
            self.write(f"{pkg}/{path}.mjs", f"export const value = {json.dumps(path)};")
        for spec, expected in (("elsewhere", "generic"), ("parts/a/b", "parts/a/b"),
                               ("parts/x.js", "esm/x/copy-x"), ("parts/exact.js", "exact"),
                               ("parts/deep/y.js", "deep/y.js")):
            with self.subTest(spec=spec):
                self.probe("@team/maps/" + spec, expected)

    def test_export_block_missing_condition_and_missing_file_are_final(self):
        self.manifest(name="mapped", main="./ok.mjs", exports={
            "./*": "./ok.mjs", "./hidden/*": None, "./hidden/open": "./ok.mjs",
            "./x": {"node": None, "default": "./ok.mjs"},
            "./server/*": {"require": "./ok.mjs"},
            "./new/*": {"import": "./src/*.mjs", "default": "./ok.mjs"},
        })
        self.write("ok.mjs", "export const value = 1;")
        self.probe("mapped/hidden/open", 1)
        for part, error in (("hidden/b", "Blocked export"), ("x", "Blocked export"),
                            ("server/a", "Missing package export")):
            self.probe("mapped/" + part, error=error, node_error="ERR_PACKAGE_PATH_NOT_EXPORTED")
        self.write("src/a.mjs.ts", "export const value = 0;")
        self.probe("mapped/new/a", error="Cannot resolve './src/a.mjs'", node_error="ERR_MODULE_NOT_FOUND")
        self.write("src/a.mjs", "export const value = 2;")
        self.probe("mapped/new/a", 2)

    def test_invalid_export_targets_and_captures(self):
        pkg = "node_modules/mapped"
        self.write("node_modules/out.mjs", "export const value = 1;")
        self.write(f"{pkg}/ok.mjs", "export const value = 2;")
        self.write(f"{pkg}/node_modules/ok.mjs", "export const value = 3;")
        for target in ("../out.mjs", "./../out.mjs", "./node_modules/*.mjs", "./NODE_MODULES/*.mjs",
                       "./%2e%2e/out.mjs", "other-package", "/tmp/*.mjs"):
            with self.subTest(target=target):
                self.manifest(pkg, exports={"./*": target})
                self.probe("mapped/ok", error="Invalid export target", node_error="ERR_INVALID_PACKAGE_TARGET")
        self.manifest(pkg, exports={"./*": "./ok.mjs", "./a*": "./ok.mjs"})
        self.probe("mapped/a../out", error="Invalid package pattern match", node_error="ERR_INVALID_MODULE_SPECIFIER")
        for part in ("../out", "%2e%2e/out", "node_modules/ok", "a\\b", "foo%2fbar", "a//b"):
            self.probe("mapped/" + part, error="unsupported import", node=False)
        self.manifest(pkg, exports={"./*": {"default": "./ok.mjs", "0": "./ok.mjs"}})
        self.probe("mapped/ok", error="Invalid package condition", node_error="ERR_INVALID_PACKAGE_CONFIG")

    def test_imports_local_self_and_external_targets(self):
        self.manifest(name="app", exports={"./feature": "./src/one.mjs"}, imports={
            "#self": "app/feature",
            "#lib/*": {"node": "./src/*.mjs", "default": "./wrong.mjs"},
            "#lib/private/*": None, "#lib/private/show": "./src/one.mjs",
            "#dep/*": "@team/dep/*", "#missing": "@team/absent",
        })
        self.write("src/one.mjs", "export const value = 1;")
        self.write("src/nested/two.mjs", "export const value = 2;")
        for directory, value in (("node_modules", 3), ("tests/node_modules", -1)):
            pkg = f"{directory}/@team/dep"
            self.manifest(pkg, exports={"./*": "./*.mjs", "./hidden": None})
            self.write(f"{pkg}/three.mjs", f"export const value = {value};")
        self.probe("#self", 1)
        self.probe("#lib/nested/two", 2)
        self.probe("#lib/private/show", 1)
        self.probe("#dep/three", 3)
        self.probe("#lib/private/one", error="Blocked import", node_error="ERR_PACKAGE_IMPORT_NOT_DEFINED")
        self.probe("#unknown", error="Missing package import", node_error="ERR_PACKAGE_IMPORT_NOT_DEFINED")
        self.probe("#dep/hidden", error="Blocked export", node_error="ERR_PACKAGE_PATH_NOT_EXPORTED")
        self.probe("#missing", error="unsupported import '@team/absent'", node_error="ERR_MODULE_NOT_FOUND")
        self.manifest("tests")
        self.probe("#self", error="Missing package import", node_error="ERR_PACKAGE_IMPORT_NOT_DEFINED")

    def test_imports_scope_stops_at_node_modules_and_invalid_targets_fail(self):
        self.manifest(imports={"#private": "./local.mjs"})
        self.write("local.mjs", "export const value = 7;")
        self.write("node_modules/inner/index.mjs", 'export {value} from "#private";')
        self.probe("inner/index.mjs", error="Missing package import", node_error="ERR_PACKAGE_IMPORT_NOT_DEFINED")
        for target in ("../local.mjs", "/local.mjs", "./node_modules/inner/index.mjs",
                       "./x/../local.mjs", "file:///local.mjs", "node:fs", "./%2e%2e/local.mjs"):
            with self.subTest(target=target):
                self.manifest(imports={"#bad": target})
                self.probe("#bad", error="Invalid import target", node_error="ERR_INVALID_PACKAGE_TARGET")
        self.manifest(imports={"#a": "#b", "#b": "#a", "#x": "./local"})
        self.probe("#a", error="Invalid import target", node=False)
        self.probe("#x", error="Cannot resolve './local'", node_error="ERR_MODULE_NOT_FOUND")

    def test_linked_workspace_and_mapped_files_cannot_escape(self):
        workspace = self.root / "packages" / "lib"
        self.manifest("packages/lib", name="@team/lib", exports={
            ".": "./index.mjs", "./inner": "./inner.mjs", "./escape": "./outside.mjs",
        }, imports={"#secret": "./secret.mjs"})
        self.write("packages/lib/index.mjs", 'export {value} from "@team/lib/inner";')
        self.write("packages/lib/inner.mjs", 'export {value} from "#secret";')
        self.write("packages/lib/secret.mjs", "export const value = 7;")
        dep = self.root / "node_modules" / "@team" / "lib"
        dep.parent.mkdir(parents=True)
        dep.symlink_to(workspace, target_is_directory=True)
        self.probe("@team/lib", 7)
        outside = self.write("packages/lib-other/value.mjs", "export const value = -1;")
        (workspace / "outside.mjs").symlink_to(outside)
        self.probe("@team/lib/escape", error="Target outside package", node=False)

    def test_explicit_vite_config_controls_development_conditions(self):
        self.manifest(name="modes", exports={
            ".": {"browser": "./no.mjs", "module": "./vite.mjs", "import": "./node.mjs"},
        }, imports={"#mode": {"production": "./no.mjs", "development": "./vite.mjs", "default": "./node.mjs"}})
        self.write("vite.mjs", 'export const value = "vite";')
        self.write("node.mjs", 'export const value = "node";')
        self.write("vitest.config.ts", "export default { test: { environment: 'node' } };")
        self.probe("modes", "node")
        self.probe("#mode", "node")
        self.check("""
            import {value} from "modes";
            import {value as mode} from "#mode";
            test("configured", () => {
                expect(value).toBe("vite");
                expect(mode).toBe("vite");
            });
        """, config=True)

    def test_explicit_svelte_ts_entry_and_repair(self):
        self.manifest(name="@team/view", exports={
            ".": {"types": "./types.d.ts", "svelte": "./src/view.ts"},
        }, imports={"#src/*": {"svelte": "./src/*.ts"}})
        self.write("types.d.ts", "export declare const value: number;")
        self.write("src/view.ts", """
            import {base} from "#src/state";
            export const value: number = base * 2;
        """)
        source = 'import {value} from "@team/view"; test("view result", () => expect(value).toBe(42));'
        self.write("src/state.ts", "export const base: number = 21;")
        for config in ("{}", "{resolve:{conditions:['other']}}"):
            self.write("vitest.config.ts", "export default " + config)
            self.check(source, "Missing package export", config=True)
        self.write("vitest.config.ts", """
            import {defineConfig} from "vitest/config";
            export default defineConfig({resolve: {conditions: ["svelte",]}, test: {environment: "node"}});
        """)
        for n in (21, 22, 21):
            self.write("src/state.ts", f"export const base: number = {n};")
            self.check(source, "view result" if n == 22 else None, config=True)
        # Mere presence of a configuration file must not affect Node-style loads.
        self.probe("@team/view", error="Missing package export", node_error="ERR_PACKAGE_PATH_NOT_EXPORTED")
        self.probe("#src/state", error="Missing package import", node_error="ERR_PACKAGE_IMPORT_NOT_DEFINED")
        if NODE:
            path = self.write("tests/custom.mjs", """
                import {value} from "@team/view";
                import {base} from "#src/state";
                console.log(JSON.stringify([value, base]));
            """)
            proc = self.run_cli(NODE, "--conditions=svelte", path)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertEqual(json.loads(proc.stdout), [42, 21])

    def test_condition_order_across_imports_and_external_exports(self):
        self.manifest(imports={
            "#api/*": {"source": "@team/api/*", "alternate": "./wrong.mjs"},
            "#early": {"default": "./first.mjs", "source": "./wrong.mjs"},
        })
        self.write("first.mjs", "export const value = 2;")
        self.write("wrong.mjs", "export const value = -1;")
        self.manifest("node_modules/@team/api", exports={"./*": {
            "alternate": {"import": "./src/*.ts"}, "source": "./wrong.mjs",
        }})
        self.write("node_modules/@team/api/src/a.ts", "export const value: number = 40;")
        self.write("node_modules/@team/api/wrong.mjs", "export const value = -1;")
        for names in (["alternate", "source"], ["source", "alternate"]):
            self.write("vitest.config.ts", "export default " + json.dumps({"resolve": {"conditions": names}}))
            self.check("""
                import {value} from "#api/a";
                import {value as early} from "#early";
                test("declaration order", () => expect(value + early).toBe(42));
            """, config=True)

    def test_custom_condition_blocks_and_missing_targets_are_final(self):
        self.write("vitest.config.ts", "export default {resolve:{conditions:['custom']}};")
        self.write("ok.mjs", "export const value = 1;")
        blocked = {"custom": None, "default": "./ok.mjs"}
        self.manifest(name="mapped", exports={
            ".": blocked, "./*": "./ok.mjs",
            "./bad": {"custom": "./absent.ts", "import": "./ok.mjs"},
            "./outside": {"custom": "../bad.ts", "default": "./ok.mjs"},
        }, imports={"#blocked": blocked, "#other": {"types": "./ok.mjs", "svelte": "./ok.mjs"}})
        for spec, error in (("mapped", "Blocked export"), ("#blocked", "Blocked import"),
                            ("#other", "Missing package import"), ("mapped/bad", "Cannot resolve './absent.ts'"),
                            ("mapped/outside", "Invalid export target")):
            with self.subTest(spec=spec):
                self.check(f'import "{spec}"; test("loaded", () => expect(1).toBe(1));', error, config=True)
        self.probe("mapped", 1)
        self.probe("#blocked", 1)

    def test_condition_list_defaults_and_static_validation(self):
        self.manifest(name="modes", exports={
            "module": "./module.mjs", "node": "./node.mjs", "development": "./dev.mjs",
            "development|production": "./wrong.mjs", "import": "./import.mjs",
        })
        for name in ("module", "node", "dev", "import", "wrong"):
            self.write(f"{name}.mjs", f'export const value = "{name}";')
        for conditions, expected in (([], "import"), (["node"], "node"), (["development|production"], "dev")):
            self.write("vitest.config.ts", "export default " + json.dumps({"resolve": {"conditions": conditions}}))
            self.check('import {value} from "modes"; test("conditions", () => expect(value).toBe("'
                       + expected + '"));', config=True)
        for invalid in ("'source'", "['']", "[false]", "[process.env.BRANCH]", "[...defaults]",
                        json.dumps(["custom"] * 129)):
            with self.subTest(invalid=invalid):
                self.write("vitest.config.ts", "export default {resolve:{conditions:" + invalid + "}};")
                proc = self.run_cli(ROOT / "bloodjs", "--test", "--json", "--config", "vitest.config.ts")
                self.assertEqual(proc.returncode, 1, proc)
                data = json.loads(proc.stdout)
                self.assertEqual((data["engine"], data["files"], data["passed"], data["failed"]),
                                 ("bloodjs", 0, 0, 1), data)
                self.assertEqual(len(data["errors"]), 1, data)

    def test_typescript_workspace_relative_extensions_and_exact_maps(self):
        self.manifest(name="@team/lib", exports={".": "./src/index.mts", "./missing": "./src/leaf.mjs"},
                      imports={"#utils/*": "./src/utils/*.ts"})
        self.write("src/index.mts", """
            import {offset} from "#utils/offset";
            import {n} from "./leaf.mjs";
            import {extra} from "./nested";
            export const value: number = offset + n + extra;
        """)
        self.write("src/utils/offset.ts", "export const offset: number = 4;")
        self.write("src/nested/index.mts", "export const extra: number = 2;")
        self.write("src/leaf.mts", "export const n: number = 1;")
        self.probe("@team/lib", 7, node=False)
        self.probe("@team/lib/missing", error="Cannot resolve './src/leaf.mjs'", node_error="ERR_MODULE_NOT_FOUND")
        self.write("src/leaf.mjs", "export const n = 3;")
        self.probe("@team/lib", 9, node=False)
        entry = self.write("entry.mts", 'import {value} from "@team/lib"; console.log(value);')
        bundle = self.root / "out.mjs"
        proc = self.run_cli(ROOT / "bloodpack", entry, "-o", bundle)
        self.assertEqual(proc.returncode, 0, proc)
        if NODE:
            proc = self.run_cli(NODE, bundle)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertEqual(proc.stdout, "9\n")
        self.write("entry.mts", 'import "@team/lib/private";')
        before = bundle.read_bytes()
        proc = self.run_cli(ROOT / "bloodpack", entry, "-o", bundle)
        self.assertEqual(proc.returncode, 1, proc)
        self.assertIn("Missing package export", proc.stderr)
        self.assertEqual(bundle.read_bytes(), before)

    def test_node_conditions_and_invalid_manifest_repair(self):
        self.manifest(name="branches", exports={
            ".": {"types": "./unused.d.ts", "module-sync": "./sync.mjs", "default": "./other.mjs"},
            "./addon": {"node-addons": "./addon.mjs", "node": "./other.mjs"},
        })
        for name in ("sync", "addon", "other"):
            self.write(f"{name}.mjs", f"export const value = {json.dumps(name)};")
        self.probe("branches", "sync")
        self.probe("branches/addon", "addon")
        self.write("tests/package.json", "{bad")
        self.probe("branches", error="Invalid package.json", node_error="ERR_INVALID_PACKAGE_CONFIG")
        self.manifest("tests", name="branches", exports={"import": "./fixed.mjs"})
        self.write("tests/fixed.mjs", 'export const value = "fixed";')
        self.probe("branches", "fixed")


if __name__ == "__main__":
    unittest.main()
