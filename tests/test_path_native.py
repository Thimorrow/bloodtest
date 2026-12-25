"""Exercise the POSIX node:path module through the native CLI."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativePath(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_imports(self):
        self.check(
            """
            import path, { join, resolve, posix, sep, delimiter } from "node:path";
            import * as paths from "node:path";
            test("POSIX exports", () => {
              expect(require("node:path")).toBe(path);
              expect(paths.default).toBe(path);
              expect(posix).toBe(path);
              expect(paths.join).toBe(join);
              expect(join("a", "/b", "../c")).toBe("a/c");
              expect(resolve()).toBe(process.cwd());
              expect(sep).toBe("/");
              expect(delimiter).toBe(":");
            });
            """,
            passed=1,
        )

    def test_matches_node(self):
        cases = r"""
            import p from "node:path";
            function results() {
              const paths = ["", "/", "//", ".", "./", "..", "/..", "../..", "/a/..",
                "//foo", "///foo/", "a///b//", "/a/../../b/", "a/../", ".config",
                "a/.x.y", "a/...", "a/b.", "a/b.ts/", "C:\a\b", "é #/😀.tar.gz"];
              const pairs = [["/", "/"], ["/", "/x"], ["/x", "/"], ["/a/b", "/a/bb"],
                ["a", "./a/"], ["", "../x/."], ["../a", "/root/dir/"], ["a/", "b/../c"]];
              return [
                p.join(), p.resolve(), p.resolve("/a", "b", "/c", "", "d/.."),
                paths.map(s => [p.normalize(s), p.isAbsolute(s), p.dirname(s), p.basename(s),
                  p.extname(s), p.parse(s), p.format(p.parse(s)), p.toNamespacedPath(s)]),
                pairs.map(([a, b]) => [p.join(a, b), p.resolve(a, b), p.relative(a, b)]),
                p.basename("/dir/a.ts/", ".ts"), p.basename("/dir/a.ts", "a.ts"),
                p.basename("a.ts", "a.ts"), p.basename("a.ts", ".js"),
                p.format({ root: "/", name: "app", ext: "js" }),
                p.format({ dir: "a", base: "x", name: "ignored", ext: ".ts" }),
              ];
            }
        """
        # Use the same cwd for both engines and keep it distinct from the test's dir.
        with TemporaryDirectory(prefix="blood path ") as root:
            expected = subprocess.check_output(
                [
                    "node",
                    "--input-type=module",
                    "-e",
                    cases + "console.log(JSON.stringify(results()))",
                ],
                cwd=root,
                text=True,
                timeout=12,
            )
            directory = Path(root, "nested")
            directory.mkdir()
            (directory / "case.test.ts").write_text(
                cases + f'test("matches Node", () => expect(results()).toEqual({expected.strip()}));'
            )
            proc = subprocess.run(
                [test_runtime.BIN, "--native", "--json"],
                check=False,
                cwd=root,
                capture_output=True,
                text=True,
                timeout=12,
            )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual(
            (report["engine"], report["passed"], report["failed"]),
            ("blood", 1, 0),
            report,
        )

    def test_invalid_inputs(self):
        self.check(
            """
            import p from "node:path";
            test("invalid inputs", () => {
              for (const fn of [p.normalize, p.basename, p.dirname, p.extname, p.isAbsolute,
                p.parse, p.format, p.join, p.resolve, p.relative])
                expect(() => fn(null)).toThrow(TypeError);
              expect(() => p.basename("a", 0)).toThrow(TypeError);
              expect(() => p.join("a", false)).toThrow(TypeError);
              expect(() => p.relative("a", {})).toThrow(TypeError);
              expect(() => p.format([])).toThrow(TypeError);
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
