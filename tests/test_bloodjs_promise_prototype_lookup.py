"""Targeted Promise.prototype property lookup checks against Node 24.22.2."""
import os
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = Path(os.environ.get("BLOODJS_BIN", ROOT / "bloodjs")).resolve()
NODE = os.environ.get("NODE_BIN", "node")


def run_js(binary, source):
    return subprocess.run(
        [str(binary), "-e", source],
        text=True,
        encoding="utf8",
        capture_output=True,
        timeout=5,
    )


class PromisePrototypeLookupTest(unittest.TestCase):
    def assert_matches_node(self, source):
        node_proc = run_js(NODE, source)
        blood_proc = run_js(BLOODJS, source)
        self.assertEqual(node_proc.returncode, 0, node_proc.stderr)
        self.assertEqual(blood_proc.returncode, 0, blood_proc.stderr)
        self.assertEqual(blood_proc.stdout, node_proc.stdout)

    def test_data_property_and_optional_chaining(self):
        self.assert_matches_node("""
            Promise.prototype.x = 42;
            const p = Promise.resolve(undefined);
            console.log(p.x, p?.x, "x" in p, "missing" in p, p.missing);
            (async () => {
                console.log(await Promise.resolve(undefined)?.x);
            })();
        """)

    def test_getter_receives_promise_and_in_does_not_invoke_getter(self):
        self.assert_matches_node("""
            let calls = 0;
            const p = Promise.resolve(1);
            Object.defineProperty(Promise.prototype, "g", {
                configurable: true,
                get() {
                    calls += 1;
                    return [this === p, this === Promise.prototype, this instanceof Promise];
                },
            });
            console.log("g" in p, calls);
            console.log(JSON.stringify(p.g), calls);
            console.log(JSON.stringify(p?.g), calls);
            console.log(JSON.stringify(Promise.prototype.g), calls);
        """)

    def test_own_property_and_undefined_value(self):
        self.assert_matches_node("""
            Promise.prototype.shadow = "proto";
            Promise.prototype.undef = undefined;
            const p = Promise.resolve(null);
            Object.defineProperty(p, "shadow", { value: "own", configurable: true });
            const pUndefOwn = Promise.resolve(null);
            Object.defineProperty(pUndefOwn, "shadow", { value: undefined, configurable: true });
            console.log(p.shadow, pUndefOwn.shadow, "shadow" in pUndefOwn);
            console.log(p.undef, "undef" in p);
        """)

    def test_setter_only_and_subclass_inheritance(self):
        self.assert_matches_node("""
            Object.defineProperty(Promise.prototype, "setOnly", {
                configurable: true,
                set() {},
            });
            Promise.prototype.shared = "from-promise-proto";
            Object.defineProperty(Promise.prototype, "subGetter", {
                configurable: true,
                get() { return this === sub; },
            });
            class Sub extends Promise {}
            const sub = new Sub((resolve) => resolve(3));
            Sub.prototype.ownSub = "from-sub";
            Sub.prototype.shared = "from-sub-shadow";
            const plain = Promise.resolve(4);
            console.log(plain.setOnly, "setOnly" in plain, plain.shared);
            console.log(sub.shared, sub.ownSub, sub.subGetter, "shared" in sub, "ownSub" in sub);
        """)

    def test_throwing_getter_and_unhandled_rejection_not_suppressed(self):
        throw_source = """
            Object.defineProperty(Promise.prototype, "boom", {
                configurable: true,
                get() { throw new RangeError("getter boom"); },
            });
            Promise.resolve(0).boom;
        """
        node_throw = run_js(NODE, throw_source)
        blood_throw = run_js(BLOODJS, throw_source)
        self.assertNotEqual(node_throw.returncode, 0)
        self.assertNotEqual(blood_throw.returncode, 0)
        self.assertIn("RangeError", blood_throw.stderr)

        reject_source = """
            Promise.prototype.y = 43;
            (async () => {
                const value = await Promise.reject(undefined)?.y;
                console.log(value);
            })();
        """
        node_rej = run_js(NODE, reject_source)
        blood_rej = run_js(BLOODJS, reject_source)
        self.assertNotEqual(node_rej.returncode, 0)
        self.assertNotEqual(blood_rej.returncode, 0)
        self.assertIn("ERR_UNHANDLED_REJECTION", node_rej.stderr)
        self.assertIn("Unhandled promise rejection", blood_rej.stderr)
