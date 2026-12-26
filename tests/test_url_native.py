"""Compare the native URL subset with Node and exercise real module URLs."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_runtime
else:
    import test_runtime


IMPORTS = 'import { fileURLToPath, pathToFileURL } from "node:url";\n'
CASES = r"""
function results() {
  const base = new URL("https://Example.TEST:0443/a/b?q=1#old");
  const urls = [
    new URL("http://10.0.0.1:8080/a"),
    new URL("http://localhost:80"),
    new URL("../app/page.tsx", "file:///tmp/a%20b/tests/demo.test.ts"),
    ...["file://server/path", "file://LOCALHOST/a", "file://127.0.0.1/x",
        "file://src/components/App.tsx?start=10", "file:///C:/test", "file:///C:/..",
        "file://D:/a/../b", "file:///c|/dir/%2e%2e/../../readme", "file:///x/C:/../a",
        "file://SERVER/C:/../a", "file:////src/test"].map(s => new URL(s)),
    ...["../../../file", "/root", "/d:/foo", "//OTHER/new", "?v"]
      .map(s => new URL(s, "file:///C:/dir/leaf")),
    ...["", "?", "#", "#a b", "?t=✓#new", "../x//y", "./%2e./z", "/../x/.",
        "//OTHER.test:8080/a", "β 😀/%23/%25?q='hi'"].map(s => new URL(s, base))
  ];
  const paths = ["/tmp/a b#?%20/é😀.ts", "/x//./a/../", "/%2e/%2F/\\\t\n"].map(path => {
    const url = pathToFileURL(path);
    return [url.href, fileURLToPath(url), fileURLToPath(url.href + "?q#h")];
  });
  const params = new URLSearchParams({t: "x", "a b": "é+%#?~!*'()"});
  const u = new URL("https://example.test/?q=a+b&x&x=2&q=%2B&z=%25#end");
  const p = u.searchParams;
  const before = [String(params), [...p], p.getAll("q"), p.get("missing"), p.has("x", "2")];
  p.set("q", "☃");
  p.append("a", "one two");
  p.delete("x", "");
  p.sort();
  return [
    urls.map(u => [u.href, u.origin, u.protocol, u.hostname, u.port, u.host,
                   u.pathname, u.search, u.hash, String(u), JSON.stringify(u)]),
    paths, fileURLToPath("file://localhost/tmp/a%3Fb%23c?skip#skip"),
    before, p.size, [...p.keys()], [...p.values()], String(new URLSearchParams(p)), u.href
  ];
}
"""


class NativeURL(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_matches_node(self):
        expected = subprocess.check_output(
            [
                "node",
                "--input-type=module",
                "-e",
                IMPORTS + CASES + "console.log(JSON.stringify(results()))",
            ],
            text=True,
            timeout=12,
        )
        self.check(
            IMPORTS
            + CASES
            + f'test("URL behavior", () => expect(results()).toEqual({expected.strip()}));',
            passed=1,
        )

    def test_module_url(self):
        with TemporaryDirectory() as root:
            directory = Path(root).resolve() / "é #?%"
            (directory / "tests").mkdir(parents=True)
            (directory / "tests/helper.ts").write_text(
                IMPORTS
                + "export const page = fileURLToPath(new URL('../app/page.tsx', import.meta.url));"
            )
            entry = directory / "case.test.ts"
            page = directory / "app/page.tsx"
            entry.write_text(
                IMPORTS
                + f"""
                import {{ page }} from "./tests/helper";
                import {{ URL as NodeURL, URLSearchParams as Params }} from "node:url";
                test("module paths and global constructors", () => {{
                  expect(NodeURL).toBe(URL);
                  expect(Params).toBe(URLSearchParams);
                  expect(fileURLToPath(import.meta.url)).toBe({json.dumps(str(entry))});
                  expect(page).toBe({json.dumps(str(page))});
                }});
                """
            )
            proc = subprocess.run(
                [test_runtime.BIN, "--native", "--json"],
                cwd=root,
                check=False,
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

    def test_file_urls_require_a_local_host_for_access(self):
        self.check(
            IMPORTS
            + """
            import { readFileSync } from "node:fs";
            import { readFile } from "node:fs/promises";
            test("host is part of the URL and cannot be dropped by fs", async () => {
              const local = new URL(import.meta.url);
              expect(readFileSync(local, "utf8")).toContain("node:fs/promises");
              const remote = new URL("file://SERVER" + local.pathname + "?start=10");
              expect(remote.hostname).toBe("server");
              expect(remote.origin).toBe("null");
              expect(remote.searchParams.get("start")).toBe("10");
              expect(new URL("sibling", remote).hostname).toBe("server");
              for (const input of [remote, remote.href, "file://127.0.0.1/x", "file://server/path"])
                expect(() => fileURLToPath(input)).toThrow(TypeError);
              expect(() => readFileSync(remote)).toThrow(TypeError);
              await expect(readFile(remote)).rejects.toThrow(TypeError);
              expect(fileURLToPath("file://localhost/dir")).toBe("/dir");
              expect(fileURLToPath("file:///C:/..")).toBe("/C:/");
            });
            """,
            passed=1,
        )

    def test_reject_unsupported_inputs(self):
        self.check(
            IMPORTS
            + """
            test("reject unsupported URLs and paths", () => {
              for (const bad of ["relative", "://hi", "ftp://", "http://", "http://127.256.0.1/",
                "https://x:65536", "http://user:pass@", "http://[:::1]", "https://\u200d.test",
                "file://server:80/path", "file://host:/path", "file://user@host/path"])
                expect(() => new URL(bad)).toThrow(TypeError);
              for (const bad of ["http://x/", "file:///a%2fb", "file:///a%2Fb", {href: "file:///x"}])
                expect(() => fileURLToPath(bad)).toThrow(TypeError);
              expect(() => fileURLToPath("file:///%FF")).toThrow(URIError);
              expect(() => pathToFileURL("relative", {windows:true})).toThrow(TypeError);
              expect(() => pathToFileURL(42)).toThrow(TypeError);
              expect(fileURLToPath(pathToFileURL("relative"))).toBe(process.cwd() + "/relative");
              for (const bad of [[["x"]], ["ab"]])
                expect(() => new URLSearchParams(bad)).toThrow(TypeError);
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
