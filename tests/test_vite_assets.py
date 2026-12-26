"""Vite query imports must never execute data as code, even after a save."""

import json
import os
import shutil
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class Assets(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "project"
        self.root.mkdir()
        self.test = self.root / "case.test.ts"
        self.data = self.root / "content.svelte"
        self.env = {**os.environ, "PATH": "", "HOME": tmp.name, "XDG_CACHE_HOME": tmp.name}
        self.env.pop("BLOODTEST_NO_CACHE", None)

    def cli(self, *cmd, status=0, lines=0):
        proc = sp.run(cmd, check=False, cwd=self.root, env=self.env, input="\n" * lines,
                      timeout=20, text=True, capture_output=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def report(self, mode, failed=0, passed=1):
        output = self.cli(ROOT / "bloodtest", "--json", *mode.split(), self.test, status=int(failed > 0))
        data = json.loads(output)
        engine = "bloodjs" if mode == "--blood" else "blood"
        self.assertEqual((data["engine"], data["files"], data["passed"], data["failed"], data["skipped"]),
                         (engine, 1, passed, failed, 0), data)
        return data

    def test_asset_is_not_source_and_cache_observes_changes(self):
        text = "\ufeff<bad>\r\n// @vitest-environment jsdom\nthrow Error('must not run');\0🧪\n"
        self.data.write_bytes(text.encode())
        # Vitest also scans literal text in the test file for directives.
        expected = json.dumps(text, ensure_ascii=False).replace("@", "\\u0040")
        self.test.write_text(f"""
          import {{test, expect}} from 'vitest';
          import value from './content.svelte?raw';
          test('text', () => expect(value).toBe({expected}));
        """)
        sleep(0.06)
        self.assertEqual(self.report("--native")["compiled"], 2)
        self.assertEqual(self.report("--native")["compiled"], 0)
        self.report("--blood")
        self.data.write_text("changed")
        for mode in ["--native", "--blood"]:
            self.assertIn("text:", self.report(mode, 1, 0)["errors"][0])
        self.data.write_bytes(text.encode())
        for mode in ["--native", "--blood"]:
            self.report(mode)
        self.data.unlink()
        for mode in ["--native", "--blood"]:
            self.assertIn("content.svelte", self.report(mode, 1, 0)["errors"][0])

    def test_dual_import_and_url_for_binary_file(self):
        sub = self.root / "sub"
        sub.mkdir()
        (sub / "value.ts").write_text("export const n = 7;")
        (sub / "logo ü.png").write_bytes(b"\x89PNG\xff")
        self.test.write_text("""
          import {test, expect} from "vitest";
          import {n} from "./sub/value.ts";
          import source from "./sub/value.ts?raw";
          import image from "./sub/logo ü.png?url";
          test("two views", () => {
            expect(source).toBe("export const n = 7;");
            expect(n).toBe(7);
            expect(image).toBe("/sub/logo%20%C3%BC.png");
          });
        """)
        for mode in ["--native", "--blood"]:
            self.report(mode)
        lines = self.cli(ROOT / "bloodtest", "--json", "--native", "--stdin", "--hot", self.test, lines=2)
        reports = list(map(json.loads, lines.splitlines()))
        self.assertEqual([(r["passed"], r["compiled"]) for r in reports], [(1, 4), (1, 0)])
        (sub / "logo ü.png").unlink()
        for mode in ["--native", "--blood"]:
            self.assertIn("logo", self.report(mode, 1, 0)["errors"][0])

    def test_bundler_escapes_text_and_uses_no_files_at_runtime(self):
        content = 'throw "hi";\x00</script>\n'
        self.data.write_text(content)
        entry = self.root / "app.ts"
        entry.write_text("import raw from './content.svelte?raw';console.log(raw);")
        self.assertEqual(self.cli(ROOT / "bloodrun", entry), content + "\n")
        bundle = self.root / "bundle.mjs"
        self.cli(ROOT / "bloodpack", entry, "-o", bundle)
        self.data.unlink()
        self.assertNotIn("</script>", bundle.read_text())
        if NODE:
            self.assertEqual(self.cli(NODE, bundle), content + "\n")

    def test_binary_raw_and_missing_files_are_errors(self):
        self.test.write_text("""
          import text from './content.svelte?raw';
          test('not empty', () => expect(text).not.toBe(''));
        """)
        self.data.write_bytes(b"\xff")
        for mode in ["--native", "--blood"]:
            self.assertIn("UTF-8", self.report(mode, 1, 0)["errors"][0])
        self.data.unlink()
        self.data.mkdir()
        for mode in ["--native", "--blood"]:
            self.assertIn("content.svelte", self.report(mode, 1, 0)["errors"][0])


if __name__ == "__main__":
    unittest.main()
