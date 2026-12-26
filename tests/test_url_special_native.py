"""Special URL parsing in the embedded JavaScriptCore runtime."""

import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeSpecialURL(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def compare(self, body):
        script = "function results() {\n" + body + "\n}\n"
        expected = subprocess.check_output(
            ["node", "-e", script + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=12,
        ).strip()
        self.check(
            script + f'test("URL components", () => expect(results()).toEqual({expected}));',
            passed=1,
        )

    def test_slashes_before_authority_and_in_path(self):
        self.compare(
            r"""
            const base = "https://base.test/a/b?inherited#old";
            const inputs = [
              "https:////site.test", "https:/site.test/a", "https:site.test",
              "https:", "https:?new", "https:#other", "HTTPS:site.test/x", "http:dir/x",
              "///site.test//a/../b", "/child", "//", "///?x", "https:////#fragment",
              String.raw`https:\\\\example.test\a\\b?q=\#z\\`.slice(0, -1),
              "http:\\\\example.test\\a\\b?c=\\d#\\f",
              "file:////server/dir", "file:dir/leaf", "file:/dir", "file://D:/..",
            ];
            return [undefined, base, "file:///C:/test/index"].map(origin =>
              inputs.map(raw => [
                URL.canParse(raw, origin), URL.parse(raw, origin)?.href ?? null,
              ]));
            """
        )

    def test_authority_cannot_consume_query_or_fragment(self):
        self.check(
            r"""
            test("require a host and preserve the rest", () => {
              expect(new URL("https:////site.test").href).toBe("https://site.test/");
              expect(new URL("HTTPS:../x", "https://base.test/a/b").href)
                .toBe("https://base.test/x");
              expect(new URL("https:////site.test//p///x?//?#///").href)
                .toBe("https://site.test//p///x?//?#///");
              for (const raw of ["https:///", "http:////#host", "https:////?host"])
                expect(() => new URL(raw)).toThrow(TypeError);
            });
            """,
            passed=1,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
