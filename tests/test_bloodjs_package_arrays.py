"""Node ESM array targets, standalone linking and failure propagation."""

import unittest

if __package__:
    from . import test_bloodjs_package_resolution as packages
else:
    import test_bloodjs_package_resolution as packages


class PackageArrays(unittest.TestCase):
    write = packages.PackageResolution.write
    manifest = packages.PackageResolution.manifest
    run_cli = packages.PackageResolution.run_cli
    check = packages.PackageResolution.check
    probe = packages.PackageResolution.probe

    def setUp(self):
        packages.PackageResolution.setUp(self)
        self.write("ok.mjs", "export const value = 42;")
        self.write("other.mjs", "export const value = -1;")

    def test_order_and_nested_conditions(self):
        self.manifest(name="arrays", exports=[
            {"require": "./other.mjs", "./subpath": "./other.mjs"},
            {"node": [None, {"types": "./other.mjs"}], "default": "./other.mjs"},
            [{"node": [{"browser": "./other.mjs"}], "import": "./ok.mjs"}],
            {"0": "./other.mjs"},
        ], imports={
            "#default": [{"default": "./ok.mjs", "node": "./other.mjs"}, "./other.mjs"],
            "#invalid": [{"node": "../bad", "default": "./other.mjs"}, "./ok.mjs"],
            "#null": [{"node": None, "default": "./other.mjs"}, "./ok.mjs"],
            "#empty": [[], "./ok.mjs"],
        })
        for spec in ("arrays", "#default", "#invalid", "#null", "#empty"):
            with self.subTest(spec=spec):
                self.probe(spec, 42)
        self.probe("arrays/ok.mjs", error="Missing package export", node_error="ERR_PACKAGE_PATH_NOT_EXPORTED")

    def test_null_invalid_and_unmatched_outcomes(self):
        for targets, result in (
            ([], "Blocked"), ([None], "Blocked"), (["../bad", [], {}], "Blocked"),
            ([["../bad", None], {"browser": "./ok.mjs"}], "Blocked"),
            ([None, "../bad", {}], "Invalid"), ([None, [42]], "Invalid"),
            ([{"types": "./ok.mjs"}, {}], "Missing"),
        ):
            with self.subTest(targets=targets):
                self.manifest(name="arrays", exports={"./*": "./ok.mjs", "./x": targets},
                              imports={"#*": "./ok.mjs", "#x": targets})
                for spec, kind, code in (("arrays/x", "export", "ERR_PACKAGE_PATH_NOT_EXPORTED"),
                                         ("#x", "import", "ERR_PACKAGE_IMPORT_NOT_DEFINED")):
                    error = {"Blocked": f"Blocked {kind}", "Invalid": f"Invalid {kind} target",
                             "Missing": f"Missing package {kind}"}[result]
                    self.probe(spec, error=error, node_error="ERR_INVALID_PACKAGE_TARGET" if result == "Invalid" else code)

    def test_invalid_entries_fall_through_for_patterns(self):
        invalid = [False, 0, "../bad", "/bad", "file:///bad", "node:fs", "./a/../bad",
                   "./%2e%2E/bad", "./NODE_MODULES/bad", "./node%5fmodules/bad"]
        self.manifest(name="arrays", exports={"./*": [*invalid, "other", "./*/copy-*.mjs"]},
                      imports={"#*": [*invalid, "./*/copy-*.mjs"]})
        self.write("one/copy-one.mjs", "export const value = 7;")
        self.probe("arrays/one", 7)
        self.probe("#one", 7)

    def test_first_valid_path_is_final_and_repair(self):
        targets = ["../invalid", "./missing.mjs", "./ok.mjs"]
        self.manifest(name="arrays", main="./ok.mjs", exports=targets, imports={"#x": targets})
        self.write("missing.mjs.ts", "export const value = 42;")
        for spec in ("arrays", "#x"):
            self.probe(spec, error="Cannot resolve './missing.mjs'", node_error="ERR_MODULE_NOT_FOUND")
        source = """
            import * as one from "arrays";
            import * as two from "#x";
            test("selected file", () => {
                expect(one).toBe(two);
                expect(one.value).toBe(42);
            });
        """
        for value in (42, 41, 42):
            self.write("missing.mjs", f"export const value = {value};")
            self.check(source, "selected file" if value == 41 else None)

    def test_external_imports_and_package_scope(self):
        self.manifest(imports={"#api/*": [None, "@demo/api/*", "./ok.mjs"],
                               "#absent": ["@demo/missing", "./ok.mjs"]})
        for directory, value in (("node_modules", 1), ("tests/node_modules", 2)):
            pkg = f"{directory}/@demo/api"
            self.manifest(pkg, exports={"./*": [{"require": "./absent.mjs"}, "./lib/*.mjs"],
                                        "./private": [None]})
            self.write(f"{pkg}/lib/x.mjs", f"export const value = {value};")
        self.probe("#api/x", 1)
        self.probe("#api/private", error="Blocked export", node_error="ERR_PACKAGE_PATH_NOT_EXPORTED")
        self.probe("#api/y", error="Cannot resolve './lib/y.mjs'", node_error="ERR_MODULE_NOT_FOUND")
        self.probe("#absent", error="unsupported import '@demo/missing'", node_error="ERR_MODULE_NOT_FOUND")

    def test_invalid_external_export_can_fall_through(self):
        self.manifest(imports={"#api": ["@demo/api", "./ok.mjs"]})
        pkg = "node_modules/@demo/api"
        self.manifest(pkg, exports={"import": [None, "../bad"]})
        self.probe("#api", 42)
        self.manifest(imports={"#api": ["@demo/api", None], "#bad": ["@demo/api", {}]})
        self.probe("#api", error="Blocked import", node_error="ERR_PACKAGE_IMPORT_NOT_DEFINED")
        self.probe("#bad", error="Invalid export target", node_error="ERR_INVALID_PACKAGE_TARGET")
        self.manifest(imports={"#api": ["@demo/api", "./ok.mjs"]})
        self.manifest(pkg, exports={"import": [None, "./missing.mjs"]})
        self.probe("#api", error="Cannot resolve './missing.mjs'", node_error="ERR_MODULE_NOT_FOUND")
        self.write(f"{pkg}/missing.mjs", "export const value = 5;")
        self.probe("#api", 5)

    def test_invalid_config_and_capture_cannot_be_skipped(self):
        self.manifest(name="arrays", exports={
            "./config": [{"default": "./ok.mjs", "0": "./other.mjs"}, "./ok.mjs"],
            "./a*": ["./*.mjs", "./ok.mjs"],
        })
        self.probe("arrays/config", error="Invalid package condition", node_error="ERR_INVALID_PACKAGE_CONFIG")
        self.probe("arrays/a../x", error="Invalid package pattern match", node_error="ERR_INVALID_MODULE_SPECIFIER")

    def test_symlink_and_unsupported_targets_are_final(self):
        pkg = "node_modules/array-dep"
        self.write(f"{pkg}/ok.mjs", "export const value = 1;")
        (self.root / pkg / "link.mjs").symlink_to(self.root / "other.mjs")
        self.manifest(pkg, exports={
            ".": ["./link.mjs", "./ok.mjs"],
            "./separator": ["./x%2fy.mjs", "./ok.mjs"],
        })
        self.probe("array-dep", error="Target outside package", node=False)
        self.probe("array-dep/separator", error="Invalid export target", node_error="ERR_INVALID_MODULE_SPECIFIER")
        self.manifest(imports={"#builtin": ["fs", "./ok.mjs"]})
        self.probe("#builtin", error="Invalid import target", node=False)

    def test_custom_conditions_and_limits(self):
        self.write("vitest.config.ts", "export default {resolve:{conditions:['custom']}};")
        nested = "./ok.mjs"
        for _ in range(17):
            nested = [nested]
        self.manifest(name="arrays", exports=[
            {"custom": [False, "./ok.mjs"], "default": "./other.mjs"}, "./other.mjs",
        ], imports={"#depth": [nested, "./ok.mjs"], "#long/*": ["./" + "*" * 1024, "./ok.mjs"]})
        self.probe("arrays", -1)
        self.check('import {value} from "arrays"; test("custom", () => expect(value).toBe(42));', config=True)
        self.probe("#depth", error="Too many package conditions", node=False)
        self.probe("#long/length", error="Package target too long", node=False)
        self.manifest("node_modules/invalid", exports="../bad")
        self.manifest(imports={"#limit": ["invalid"] * 64 + ["./ok.mjs"],
                               "#many": [["invalid"] * 32, ["invalid"] * 33, "./ok.mjs"]})
        self.probe("#limit", 42)
        self.probe("#many", error="Too many external package targets", node=False)


if __name__ == "__main__":
    unittest.main()
