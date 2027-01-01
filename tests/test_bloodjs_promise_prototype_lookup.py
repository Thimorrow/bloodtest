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

    def test_object_methods_follow_the_live_prototype_chain(self):
        self.assert_matches_node("""
            class P extends Promise {}
            const plain = Promise.resolve(0), sub = P.resolve(0);
            const methods = () => [plain, sub].map(p => typeof p.toString);
            const seen = [methods()];
            Object.defineProperty(Object.prototype, "probe", {
                configurable: true, get() { return this === plain || this === sub }
            });
            seen.push([plain.probe, sub.probe]);
            delete Object.prototype.probe;
            Promise.prototype.toString = undefined;
            seen.push(methods());
            delete Promise.prototype.toString;
            seen.push(methods());
            delete Object.prototype.toString;
            seen.push(methods());
            console.log(JSON.stringify(seen));
        """)

    def test_thenable_lookup_across_intrinsics_and_chaining(self):
        self.assert_matches_node("""
            const events = [];
            const it = [1].values();
            it.then = resolve => resolve(3);
            Map.prototype.then = resolve => resolve(4);
            const first = Promise.resolve(it).then(x => x + 1);
            const second = Promise.resolve(new Map());
            delete Map.prototype.then;
            const source = {};
            Object.defineProperty(Object.prototype, "then", {
                configurable: true,
                get() {
                    events.push(this === source);
                    return resolve => resolve(5);
                }
            });
            const cap = Promise.withResolvers();
            cap.resolve(source);
            cap.reject("too late");
            delete Object.prototype.then;
            events.push("resolved");
            Promise.all([first, second, cap.promise]).then(values =>
                console.log(JSON.stringify([events, values])));
        """)

    def test_adoption_captures_then_and_spends_resolvers_before_get(self):
        self.assert_matches_node("""
            const input = Promise.resolve(0);
            const { promise, resolve, reject } = Promise.withResolvers();
            Object.defineProperty(input, "then", {
                configurable: true,
                get() {
                    console.log("get", this === input);
                    reject("reentrant");
                    return function (ok, bad) {
                        console.log("job", this === input, ok.name, bad.length);
                        ok({ then(next) { next(42); } });
                        bad("late");
                        throw new Error("ignored");
                    };
                }
            });
            resolve(input);
            Object.defineProperty(input, "then", {value: null});
            console.log("sync", Promise.resolve(input) === input);
            promise.then(console.log, console.log);
            new Promise(ok => ok(input)).then(x => console.log(x === input));
        """)

    def test_catch_finally_and_combinators_observe_then(self):
        self.assert_matches_node("""
            const p = Promise.resolve(1);
            const original = Promise.prototype.then;
            p.then = function (ok, bad) {
                console.log("own", this === p, typeof ok, typeof bad);
                return original.call(this, ok, bad);
            };
            p.catch(() => 0);
            Promise.all([p]).then(x => console.log(x[0]));
            const cleanup = Promise.resolve(2);
            cleanup.then = function (thunk) {
                console.log("cleanup", arguments.length, thunk.length, thunk());
                return original.call(this, thunk);
            };
            p.finally(() => cleanup).then(console.log);
        """)

    def test_prototype_override_and_poisoned_getter(self):
        self.assert_matches_node("""
            const original = Promise.prototype.then;
            const input = Promise.resolve(5);
            Promise.prototype.then = function (ok, bad) {
                console.log("captured", this === input);
                return original.call(this, ok, bad);
            };
            const adopted = new Promise(ok => ok(input));
            Promise.prototype.then = original;
            const reason = {};
            Object.defineProperty(input, "then", { get() { throw reason; } });
            new Promise(ok => ok(input)).catch(e => console.log(e === reason));
            adopted.then(console.log);
        """)

    def test_species_reaction_uses_returned_capability(self):
        self.assert_matches_node("""
            const p = Promise.resolve(3);
            const result = {};
            function C(executor) {
                executor(x => console.log("ok", x), e => console.log("bad", e));
                return result;
            }
            p.constructor = { [Symbol.species]: C };
            console.log(p.then(x => x + 1) === result);
            p.then(() => { throw "failure"; });
        """)

    def test_late_constructor_change_rejects_adoption(self):
        self.assert_matches_node("""
            const p = new Promise(() => {});
            const adopted = new Promise(ok => ok(p));
            p.constructor = null;
            adopted.catch(e => console.log(e instanceof TypeError));
        """)
        source = """
            const p = new Promise(() => {});
            p.constructor = null;
            Promise.resolve(p);
        """
        for binary in (NODE, BLOODJS):
            with self.subTest(binary=binary):
                proc = run_js(binary, source)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("TypeError", proc.stderr)

    def test_setter_deletion_and_proxy_receiver(self):
        self.assert_matches_node("""
            const p = Promise.resolve(1);
            Object.defineProperty(p, "then", {
                configurable: true,
                set(v) { console.log(this === p, v); }
            });
            p.then = 3;
            delete p.then;
            console.log(p.then === Promise.prototype.then);
            const proxy = new Proxy(p, {});
            Promise.prototype.then = function () { console.log(this === proxy); };
            Promise.prototype.finally.call(proxy, null);
        """)

    def test_combinator_captures_inherited_then_on_result(self):
        self.assert_matches_node("""
            Array.prototype.then = function (ok) { ok(this.length + 1); };
            const result = Promise.all([]);
            delete Array.prototype.then;
            result.then(console.log);
        """)

    def test_null_constructor_during_adoption(self):
        source = """
            const p = new Promise(() => {});
            p.constructor = null;
            const q = Promise.resolve(p);
            console.log(p === q);
        """
        for binary in (NODE, BLOODJS):
            with self.subTest(binary=binary):
                proc = run_js(binary, source)
                self.assertEqual(proc.returncode, 1)
                self.assertIn("TypeError", proc.stderr)
        self.assert_matches_node(source + "q.catch(e => console.log(e.name));")

    def test_unhandled_override_rejection_fails(self):
        source = """
            const p = Promise.resolve(1);
            p.then = () => { throw new Error("adoption failed"); };
            new Promise(ok => ok(p));
        """
        for binary in (NODE, BLOODJS):
            with self.subTest(binary=binary):
                proc = run_js(binary, source)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("adoption failed", proc.stderr)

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
