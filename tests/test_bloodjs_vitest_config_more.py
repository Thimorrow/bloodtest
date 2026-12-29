"""Tests for static Vitest test.dir configuration in BloodJS."""
import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def bloodjs_bin():
    return Path(os.environ.get("BLOODJS_BIN") or ROOT / "bloodjs")


def bloodtest_bin():
    return Path(os.environ.get("BLOODTEST_BIN") or ROOT / "bloodtest")


class BloodjsVitestDirConfig(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.real_root = self.root.resolve()
        self.addCleanup(self.temp.cleanup)

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def run_config(self, config_text, status=0):
        self.write("vitest.config.ts", config_text)
        proc = subprocess.run(
            [str(bloodjs_bin()), "--test", "--json", "--serial", "--config", "vitest.config.ts"],
            check=False,
            cwd=self.root,
            env={**os.environ, "PATH": "", "HOME": str(self.root)},
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs", data)
        return data

    def test_dir_scopes_discovery_and_relative_patterns(self):
        self.write("outside.test.ts", 'throw new Error("root test ran");')
        self.write("unit/outside.test.ts", 'throw new Error("root unit test ran");')
        self.write("other/ignored.test.ts", 'throw new Error("other dir ran");')
        self.write("tests/top.test.ts", 'import { test, expect } from "vitest"; test("top", () => expect(1).toBe(1));')
        self.write("tests/unit/sub.test.ts", 'import { test, expect } from "vitest"; test("sub", () => expect(2).toBe(2));')
        self.write("tests/excluded.test.ts", 'throw new Error("excluded file ran");')
        self.write("tests/fixtures/skip.test.ts", 'throw new Error("fixture ran");')

        for spec, expected_files, expected_passed in (
            ("tests", 2, 2),
            ("./tests/", 2, 2),
            (str(self.real_root / "tests"), 2, 2),
            (str(self.root / "tests"), 2, 2),
        ):
            with self.subTest(dir=spec):
                data = self.run_config(
                    "import { defineConfig } from 'vitest/config';\n"
                    "export default defineConfig({ test: {\n"
                    f"  dir: {json.dumps(spec)},\n"
                    "  exclude: ['**/fixtures/**', 'excluded.test.ts'],\n"
                    "} });\n"
                )
                self.assertEqual((data["files"], data["passed"], data["failed"], data["skipped"]),
                                 (expected_files, expected_passed, 0, 0), data)

        # exclude is matched relative to test.dir, not the project root.
        data = self.run_config(
            "export default { test: { dir: 'tests', exclude: ['tests/top.test.ts', 'excluded.test.ts', '**/fixtures/**'] } };"
        )
        self.assertEqual((data["files"], data["passed"], data["failed"]), (2, 2, 0), data)

        # include is matched relative to test.dir, not the project root.
        data = self.run_config(
            "export default { test: { dir: 'tests', include: ['unit/*.test.ts'] } };"
        )
        self.assertEqual((data["files"], data["passed"], data["failed"]), (1, 1, 0), data)

        # "." and the canonical root directory scan the project root as usual.
        for spec in (".", "./", str(self.real_root)):
            with self.subTest(root_dir=spec):
                data = self.run_config(
                    f"export default {{ test: {{ dir: {json.dumps(spec)}, include: ['tests/top.test.ts'] }} }};"
                )
                self.assertEqual((data["files"], data["passed"], data["failed"]), (1, 1, 0), data)

    def test_dir_with_setup_alias_env_globals_and_failure(self):
        self.write("root_ignored.test.ts", 'throw new Error("root test ran");')
        self.write("setup.ts", 'globalThis.__FROM_ROOT_SETUP = "ready";')
        self.write("src/value.ts", "export const base = 40;")
        self.write("tests/helper.ts", "export const add = 2;")
        self.write("tests/app.test.ts", """
            import { base } from '@src/value';
            const mods = import.meta.glob('./*.ts', { eager: true });
            test('configured', () => {
                expect(globalThis.__FROM_ROOT_SETUP).toBe('ready');
                expect(import.meta.env.VITE_MODE_MARK).toBe('ok');
                expect(base + mods['./helper.ts'].add).toBe(42);
            });
            test('fails', () => {
                expect(1).toBe(2);
            });
        """)
        data = self.run_config(
            "export default {\n"
            f"  resolve: {{ alias: {{ '@src': {json.dumps(str(self.real_root / 'src'))} }} }},\n"
            "  test: {\n"
            "    dir: 'tests',\n"
            "    globals: true,\n"
            "    setupFiles: ['./setup.ts'],\n"
            "    env: { VITE_MODE_MARK: 'ok' },\n"
            "    include: ['*.test.ts'],\n"
            "  },\n"
            "};\n",
            status=1,
        )
        self.assertEqual((data["files"], data["passed"], data["failed"]), (1, 1, 1), data)
        self.assertIn("tests/app.test.ts > fails", data["errors"][0], data)

    def test_dir_rejects_invalid_and_unsafe_values(self):
        self.write("tests/a.test.ts", 'import { test } from "vitest"; test("ok", () => {});')
        self.write("tests/file.ts", "export const x = 1;")
        with TemporaryDirectory() as outside:
            outside_path = Path(outside).resolve()
            (outside_path / "ext.test.ts").write_text('throw new Error("outside ran");')
            (self.root / "link").symlink_to(self.root / "tests", target_is_directory=True)
            (self.root / "real/sub").mkdir(parents=True, exist_ok=True)
            (self.root / "real/sub/b.test.ts").write_text('import { test } from "vitest"; test("ok", () => {});')
            (self.root / "parent_link").symlink_to(self.root / "real", target_is_directory=True)
            (self.root / "self_link").symlink_to(self.real_root, target_is_directory=True)
            (self.root / "tests_sym").mkdir(parents=True, exist_ok=True)
            (self.root / "tests_sym/evil.test.ts").symlink_to(outside_path / "ext.test.ts")

            cases = (
                ("export default { dir: 'tests' };", "Unsupported Vitest configuration key 'dir'"),
                ("export default { test: { dir: '' } };", "Invalid configuration string"),
                ("export default { test: { dir: 123 } };", "Expected a literal configuration string"),
                ("export default { test: { dir: ['tests'] } };", "Expected a literal configuration string"),
                ("export default { test: { dir: 'tests', dir: 'other' } };", "Duplicate or excessive configuration keys"),
                ("export default { test: { dir: '../outside' } };", "must be inside the project root"),
                ("export default { test: { dir: 'tests/../real' } };", "must be inside the project root"),
                ("export default { test: { dir: 'tests//sub' } };", "Invalid test.dir"),
                ("export default { test: { dir: 'tests\\\\sub' } };", "Invalid test.dir"),
                ("export default { test: { dir: '/' } };", "must be inside the project root"),
                (f"export default {{ test: {{ dir: {json.dumps(str(outside_path))} }} }};", "must be inside the project root"),
                ("export default { test: { dir: 'missing' } };", "Cannot open test.dir"),
                ("export default { test: { dir: 'tests/file.ts' } };", "must be a directory"),
                ("export default { test: { dir: 'link' } };", "Symbolic link in discovery path"),
                ("export default { test: { dir: 'parent_link/sub' } };", "Symbolic link in discovery path"),
                (f"export default {{ test: {{ dir: {json.dumps(str(self.real_root / 'parent_link/sub'))} }} }};", "Symbolic link in discovery path"),
                (f"export default {{ test: {{ dir: {json.dumps(str(self.root / 'parent_link/sub'))} }} }};", "Symbolic link in discovery path"),
                (f"export default {{ test: {{ dir: {json.dumps(str(self.root / 'self_link/tests'))} }} }};", "Symbolic link in discovery path"),
                (f"export default {{ test: {{ dir: {json.dumps(str(self.root / 'self_link/self_link/tests'))} }} }};", "Symbolic link in discovery path"),
                (f"export default {{ test: {{ dir: {json.dumps(str(self.real_root / 'self_link/tests'))} }} }};", "Symbolic link in discovery path"),
                (f"export default {{ test: {{ dir: {json.dumps(str(self.real_root / 'link'))} }} }};", "Symbolic link in discovery path"),
                ("export default { test: { dir: 'tests_sym' } };", "Symbolic link in discovery path"),
            )
            for config_text, needle in cases:
                with self.subTest(config=config_text):
                    data = self.run_config(config_text, status=1)
                    self.assertEqual((data["files"], data["passed"], data["failed"]), (0, 0, 1), data)
                    self.assertIn(needle, data["errors"][0], data)

    def test_directory_config_uses_config_dir_as_root_while_file_keeps_cwd(self):
        proj = self.root / "proj"
        other = self.root / "other"
        proj.mkdir()
        other.mkdir()
        (proj / "setup.ts").write_text('globalThis.__PROJ_SETUP = "from-proj";')
        (proj / "tests").mkdir()
        (proj / "tests/a.test.ts").write_text(
            'import { test, expect } from "vitest";\n'
            'test("proj", () => expect(globalThis.__PROJ_SETUP).toBe("from-proj"));\n'
        )
        (proj / "vitest.config.ts").write_text(
            "export default { test: { dir: 'tests', setupFiles: ['./setup.ts'] } };"
        )
        (other / "tests").mkdir()
        (other / "tests/wrong.test.ts").write_text('throw new Error("WRONG CWD TEST RAN");')

        env = {**os.environ, "PATH": "", "HOME": str(self.root)}
        bt = str(bloodtest_bin())

        # Directory config: root is proj (relative and absolute), never cwd (other).
        for config_arg in ("../proj", str(proj)):
            with self.subTest(directory_config=config_arg):
                proc = subprocess.run(
                    [bt, "--blood", "--json", "--serial", "--config", config_arg],
                    check=False, cwd=other, env=env, text=True, capture_output=True, timeout=15,
                )
                self.assertEqual(proc.returncode, 0, proc)
                data = json.loads(proc.stdout)
                self.assertEqual((data["engine"], data["files"], data["passed"], data["failed"]),
                                 ("bloodjs", 1, 1, 0), data)

        # Explicit config file: root remains cwd (other), matching Vitest and --native.
        proc = subprocess.run(
            [bt, "--blood", "--json", "--serial", "--config", "../proj/vitest.config.ts"],
            check=False, cwd=other, env=env, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 1, proc)
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs", data)
        self.assertIn(f"Cannot read {other.resolve() / 'setup.ts'}", data["errors"][0], data)

        # Explicit config file without setupFiles still runs tests from cwd.
        (proj / "file.config.ts").write_text("export default { test: { dir: 'tests' } };")
        proc = subprocess.run(
            [bt, "--blood", "--json", "--serial", "--config", "../proj/file.config.ts"],
            check=False, cwd=other, env=env, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode, 1, proc)
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs", data)
        self.assertIn("WRONG CWD TEST RAN", data["errors"][0], data)


if __name__ == "__main__":
    unittest.main()
