"""Local POSIX path conversions in the embedded URL host."""

import json
import os
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeFileURLs(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_relative_paths_use_the_actual_launch_directory(self):
        with TemporaryDirectory(prefix="url # % ? ü ") as tmp:
            root = Path(tmp).resolve()
            case = root / "nested" / "case.test.mjs"
            case.parent.mkdir()
            source = r"""
              import {pathToFileURL, fileURLToPath} from "node:url";
              function results() {
                const paths = [
                  "", ".", "./", "..", "../", "../x/", "/x/.", "a//b/../c/", "a/..", "a/../",
                  "a\\b", "é #&? %f0", "~user/[💡]/|", "//server/x", "C:/foo", "/C|/x",
                  "\u0000\ud800\n", "%2e/%2f", "////", "./.././foo/.", "a//./",
                  "tail\u001f", "inner\u0001x", "tail\t\n\r", "x/..\u0001",
                ];
                return paths.map(path => {
                  const value = pathToFileURL(path, {windows:false});
                  return [value.href, fileURLToPath(value, {windows:false}),
                          fileURLToPath(value.href + "?a=1#hash", {})];
                });
              }
            """
            expected = sp.check_output(
                ["node", "--input-type=module", "-e", source + "console.log(JSON.stringify(results()))"],
                cwd=root, text=True, timeout=12,
            )
            case.write_text(
                source + 'test("path conversion", () => {'
                'const cwd = process.cwd; process.cwd = () => "/overridden";'
                'try { expect(results()).toEqual(' + json.dumps(json.loads(expected)) + '); }'
                'finally { process.cwd = cwd; }});'
            )
            proc = sp.run(
                [test_runtime.BIN, "--native", "--serial", "--json", case],
                cwd=root, capture_output=True, text=True, timeout=12, check=False,
                env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            )
        self.assertEqual(proc.returncode, 0, proc)
        report = json.loads(proc.stdout)
        self.assertEqual((report["engine"], report["passed"], report["failed"], report["skipped"]),
                         ("blood", 1, 0, 0), report)

    def test_bytes_preserve_non_utf8_names_without_changing_fs_decoding(self):
        self.check(
            r"""
            import {fileURLToPath, fileURLToPathBuffer} from "node:url";
            import {Buffer as NativeBuffer} from "node:buffer";
            import {readFileSync} from "node:fs";
            test("raw bytes and literal percent signs", () => {
              const u = new URL("file://localhost/☃/%FF%FE/%25/%2g/%?skip#skip");
              const raw = fileURLToPathBuffer(u, {windows:false});
              expect(NativeBuffer.isBuffer(raw)).toBe(true);
              expect(raw.toString("hex")).toBe("2fe298832ffffe2f252f2532672f25");
              raw[0] = 0;
              expect(fileURLToPathBuffer(u.href)[0]).toBe(47);
              expect(() => fileURLToPath(u)).toThrow(URIError);
              expect(() => readFileSync(u)).toThrow(URIError);
              expect(fileURLToPathBuffer("file:///a%2fb%00").toString("hex")).toBe("2f612f6200");
              expect(() => fileURLToPath("file:///a%2fb")).toThrow(TypeError);
              expect(() => readFileSync(new URL("file:///a%2fb"))).toThrow(TypeError);
            });
            """,
            passed=1,
        )

    def test_validation_uses_the_parsed_file_record_and_consistent_codes(self):
        self.check(
            r"""
            import {fileURLToPath, fileURLToPathBuffer, pathToFileURL} from "url";
            import {readFileSync} from "node:fs";
            test("remote hosts, invalid types, and Windows paths remain unsupported", () => {
              const code = fn => {try {fn()} catch (error) {return [error.name, error.code]}};
              const remote = new URL("file://other.invalid" + new URL(import.meta.url).pathname);
              Object.defineProperty(remote, "hostname", {value:""});
              for (const decode of [fileURLToPath, fileURLToPathBuffer]) {
                for (const [input, id] of [
                  [false, "ERR_INVALID_ARG_TYPE"], [{href:"file:///q"}, "ERR_INVALID_ARG_TYPE"],
                  ["relative", "ERR_INVALID_URL"], ["https://a/b", "ERR_INVALID_URL_SCHEME"],
                  ["file://other.invalid/a%2F", "ERR_INVALID_FILE_URL_HOST"],
                  [remote, "ERR_INVALID_FILE_URL_HOST"],
                ]) expect(code(() => decode(input))).toEqual(["TypeError", id]);
                expect(() => decode("file:///C:/x", {windows:true})).toThrow(TypeError);
              }
              expect(code(() => readFileSync(remote))).toEqual(["TypeError", "ERR_INVALID_FILE_URL_HOST"]);
              expect(code(() => fileURLToPath("file:///a%2F"))).toEqual(["TypeError", "ERR_INVALID_FILE_URL_PATH"]);
              expect(code(() => pathToFileURL(null))).toEqual(["TypeError", "ERR_INVALID_ARG_TYPE"]);
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
