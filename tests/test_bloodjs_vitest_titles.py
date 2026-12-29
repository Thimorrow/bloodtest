"""Vitest table titles, checked against Vitest 3.2.4 with Node 24.22.2."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class VitestTitles(unittest.TestCase):
    def test_printf_directives_and_leftover_arguments(self):
        with TemporaryDirectory() as tmp:
            Path(tmp, "titles.test.ts").write_text("""
                import {test} from "vitest";
                const noop = () => {};
                test.each([["a", undefined, noop], ["b", null, 2], ["c", [1, "x", {q: 1}], 3]])("%s %p", noop);
                test.each([["first", "second", {z: 1}]])("%# %p then %s", noop);
                test.each([["only"]])("%s %p %d", noop);
                test.each([[1, 2, 3]])("100%% of %i", noop);
                test.each([[1, 2, 3]])("%$ %# %% x", noop);
                test.each([[Symbol.iterator], [5n], [-0], [new Date(NaN)]])("v %s", noop);
                test.each(["x"])("trail %", noop);
            """)
            proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "--test-ids", "titles.test.ts"],
                                  cwd=tmp, capture_output=True, text=True, timeout=15)
            self.assertEqual(proc.returncode, 0, proc)
            self.assertEqual([test["titles"] for test in json.loads(proc.stdout)["tests"]], [[title] for title in (
                "a %p undefined", "b %p null", "c %p [ 1, 'x', { q: 1 } ]", "0 %p then first second",
                "only %p %d", "100% of 1 2 3", "1 0 % x 1 2", "v Symbol(Symbol.iterator)", "v 5n", "v -0",
                "v Invalid Date", "trail % x",
            )])

    def test_setup_file_links_every_static_commonjs_key(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "node_modules" / "paths"
            package.mkdir(parents=True)
            package.joinpath("package.json").write_text('{"name":"paths","version":"1.0.0"}')
            package.joinpath("index.js").write_text(
                "module.exports = {first: function () { return 1 }, second: function () { return 2 }};")
            root.joinpath("lib.ts").write_text('import {second} from "paths"; export const two = () => second();')
            root.joinpath("setup.ts").write_text('import "./lib";')
            root.joinpath("vitest.config.ts").write_text(
                'import {defineConfig} from "vitest/config";\n'
                'export default defineConfig({test: {setupFiles: ["./setup.ts"]}});')
            test = root / "case.test.ts"
            for value, status in [(2, 0), (3, 1), (2, 0)]:
                test.write_text('import {expect, test} from "vitest"; import {two} from "./lib";'
                                f'test("two", () => expect(two()).toBe({value}));')
                proc = subprocess.run([ROOT / "bloodtest", "--blood", "--json", "--config", "vitest.config.ts", test.name],
                                      cwd=root, capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, status, proc)


if __name__ == "__main__":
    unittest.main()
