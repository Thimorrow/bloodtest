"""DOMException branding and Web IDL constants."""

import json
import subprocess
import unittest

if __package__:
    from . import test_runtime
else:
    import test_runtime


class NativeDOMException(unittest.TestCase):
    check = test_runtime.NativeRuntime.check

    def test_constants_prototype_and_brand(self):
        source = """
          function results() {
            const C = DOMException;
            const attrs = Object.keys(C).map(k => {
              const d = Object.getOwnPropertyDescriptor(C.prototype, k);
              return [k,C[k],d.value,d.writable,d.enumerable,d.configurable];
            });
            const names = ["DataCloneError","AbortError","QuotaExceededError","InUseAttributeError",
                           "URLMismatchError","DOMStringSizeError","NoDataAllowedError","unknown"];
            return [attrs, Object.keys(C.prototype).slice(0,3), names.map(name => {
              const e = new C("problem",name);
              return [e.code, e.name, e.message, String(e), Object.keys(e), e instanceof Error,
                      Object.prototype.toString.call(e)];
            })];
          }
        """
        ref = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("DOMException", () => expect(results()).toEqual('
            + json.dumps(json.loads(ref)) + "));" + """
            test("branded accessors and cloning", () => {
              for (const key of ["name", "message", "code"]) {
                const d = Object.getOwnPropertyDescriptor(DOMException.prototype, key);
                expect(() => d.get.call({})).toThrow(TypeError);
              }
              const copy = structuredClone(new DOMException("abort", "AbortError"));
              expect([copy.name, copy.message, copy.code]).toEqual(["AbortError", "abort", 20]);
              expect(() => new DOMException(Symbol())).toThrow(TypeError);
            });
            """,
            passed=2,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
