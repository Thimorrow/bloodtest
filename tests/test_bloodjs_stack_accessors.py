"""Node stack descriptors and opt-in intrinsic accessors are independent."""

from pathlib import Path
import subprocess
import unittest

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class StackAccessors(unittest.TestCase):
    def run_js(self, body, *, experimental=True, status=0):
        args = [BINARY, *(["--experimental"] if experimental else []), "-e", body]
        result = subprocess.run(args, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, status, result)
        return result

    def test_node_default_and_explicit_mode(self):
        source = """
          const err = new Error("test");
          console.log(Object.hasOwn(err, "stack"), Object.hasOwn(Error.prototype, "stack"),
                      "stack" in err, Reflect.has(err, "stack"), typeof err.stack);
        """
        node = subprocess.check_output(["node", "-e", source], text=True, timeout=10)
        self.assertEqual(node, "true false true true string\n")
        self.assertEqual(self.run_js(source, experimental=False).stdout, node)
        self.assertEqual(self.run_js(source).stdout, "false true true true string\n")
        self.assertEqual(self.run_js(source, experimental=False).stdout, node)

    def test_original_trace_survives_override(self):
        source = """
          const d = Object.getOwnPropertyDescriptor(Error.prototype, "stack");
          if (d.get.name !== "get stack" || d.get.length || d.set.name !== "set stack" ||
              d.set.length !== 1 || d.enumerable || !d.configurable) throw Error("descriptor");
          class Child extends TypeError {}
          for (const Ctor of [Error, TypeError, RangeError, Child]) {
            const e = new Ctor("message");
            if (!("stack" in e) || Object.hasOwn(e, "stack")) throw Error("ownership");
            const before = e.stack;
            if (typeof before !== "string" || d.get.call(Object.create(e)) !== undefined ||
                d.get.call(new Proxy(e, {})) !== undefined) throw Error("brand");
            let caught = false;
            try { e.stack = 9; } catch (x) { caught = x instanceof TypeError; }
            if (!caught || e.stack !== before) throw Error("override");
            if (!Reflect.set(e, "stack", "custom") || e.stack !== "custom") throw Error("reflect");
            const own = Object.getOwnPropertyDescriptor(e, "stack");
            if (!own.enumerable || !own.writable || !own.configurable ||
                d.get.call(e) !== before || !delete e.stack || e.stack !== before) throw Error("restore");
          }
          console.log("ok");
        """
        self.assertEqual(self.run_js(source).stdout, "ok\n")
        self.assertIn("override", self.run_js(source.replace("e.stack = 9", 'e.stack = "string"'),
                                                status=1).stderr)

    def test_create_and_update_proxy_traps(self):
        result = self.run_js("""
          const {set} = Object.getOwnPropertyDescriptor(Error.prototype, "stack");
          const log = [];
          const p = new Proxy({}, {
            getOwnPropertyDescriptor(target, name) {
              log.push("lookup");
              return Object.getOwnPropertyDescriptor(target, name);
            },
            defineProperty(target, name, desc) {
              log.push("define");
              return Reflect.defineProperty(target, name, desc);
            },
            set(target, name, value) { log.push("set"); target[name] = value; return true; },
          });
          set.call(p, "first");
          set.call(p, "second");
          console.log(log.join(), p.stack);
        """)
        self.assertEqual(result.stdout, "lookup,define,lookup,set second\n")

    def test_capture_stack_trace_keeps_own_accessor(self):
        for experimental in (False, True):
            with self.subTest(experimental=experimental):
                result = self.run_js("""
                  const other = {};
                  Error.captureStackTrace(other);
                  const own = Object.getOwnPropertyDescriptor(other, "stack");
                  console.log(typeof own.get, typeof other.stack, own.enumerable);
                  other.stack = 42;
                  console.log(other.stack);
                """, experimental=experimental)
                self.assertEqual(result.stdout, "function string false\n42\n")


if __name__ == "__main__":
    unittest.main()
