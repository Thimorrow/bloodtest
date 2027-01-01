"""Recursive boolean expressions, side effects and changes after warmup."""

from pathlib import Path
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class RecursivePredicates(unittest.TestCase):
    def compare(self, source):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "case.js"
            script.write_text(source)
            results = []
            for binary in ("node", BLOODJS):
                result = subprocess.run([binary, script], cwd=root, text=True, capture_output=True, timeout=20)
                self.assertEqual(result.returncode, 0, result)
                results.append(result.stdout)
            self.assertEqual(*results)

    def test_live_fields_and_bindings(self):
        self.compare("""
            let walk = x => x === null || (typeof x === "object" && !Array.isArray(x) &&
                "n" in x && Number.isFinite(x.n) && walk(x.child));
            const leaf = {n: 1, child: null};
            const tree = {n: 2, child: leaf};
            for (let i = 0; i < 12; i++) console.log(walk(tree));
            leaf.n = NaN;
            console.log(walk(tree));
            delete leaf.n;
            Object.setPrototypeOf(leaf, {n: 4});
            console.log(walk(tree));
            const original = walk;
            walk = () => false;
            console.log(original(tree));
            walk = original;
            const isArray = Array.isArray;
            Array.isArray = x => x === leaf;
            console.log(walk(tree));
            Array.isArray = isArray;
            const saved = Number.isFinite;
            Number.isFinite = x => false;
            console.log(walk(tree));
            Number.isFinite = saved;
            console.log(walk(tree));
        """)

    def test_counting_and_bailout(self):
        self.compare("""
            const f = Function(`
                const check = x => x === null || [
                    check(x.next), check(x.next), x.flag === true
                ].reduce((s, yes) => yes ? s + 1 : s, 0) === 2;
                return check;
            `)();
            const node = {next: null, flag: false};
            for (let i = 0; i < 10; i++) console.log(f(node));
            node.flag = true;
            console.log(f(node));
            let reads = 0;
            const changing = {get next() { return ++reads === 1 ? null : node; }};
            console.log(f(changing), reads);
            const proxy = new Proxy(node, {get(t, k) { reads++; return t[k]; }});
            console.log(f(proxy), reads);
            const fail = { get next() { reads++; throw Error("stop"); } };
            try { f({next: fail}); } catch (e) { console.log(e.message, reads); }
            const reduce = Array.prototype.reduce;
            Array.prototype.reduce = function () { return 2; };
            console.log(f(node));
            Array.prototype.reduce = reduce;
            console.log(f(node));
        """)

    def test_shared_subtree(self):
        # A cold call enters through the interpreter. Only a plan can
        # traverse this DAG repeatedly within the ordinary script budget.
        source = """
            require("node:vm").runInNewContext("[]");
            const check = Function(`
            const even = v => typeof v === "number" || [
                even(v.child), even(v.child)
            ].reduce((n, bit, index) => bit === true ? ++n : n, 0) === 2;
            return even;
            `)();
            let root = 0;
            for (let i = 0; i < 24; i++) root = {child: root};
            console.log(check(root));
        """
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "case.js"
            script.write_text(source)
            result = subprocess.run([BLOODJS, script], cwd=root, text=True, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(result.stdout.strip(), "true")

    def test_dynamic_functions_after_foreign_context(self):
        self.compare("""
            const vm = require("node:vm");
            const sandbox = {label: "child", Array: {isArray: () => true}};
            const foreign = vm.runInNewContext(
                'Function("v", "return [label, Array.isArray(v)]")', sandbox);
            const local = Function(`
                const canRead = v => v === null || (typeof v === "object" &&
                    !Array.isArray(v) && canRead(v.link));
                return canRead;
            `)();
            for (let i = 0; i < 8; i++) {
                console.log(local({link: null}), local([]), foreign({}).join(","));
                sandbox.label += "!";
            }
            const later = Function("return typeof lateWord");
            for (let i = 0; i < 6; i++) console.log(later());
            const publish = Function("vm", `
                const before = typeof lateWord;
                vm.runInThisContext('let lateWord = "on"');
                return before + "/" + lateWord;
            `);
            console.log(publish(vm), local(null), later(), foreign({}).join(","));
            console.log(vm.runInThisContext('Function("return lateWord")')());
        """)

    def test_deferred_predicates(self):
        self.compare("""
            let calls = 0;
            const defer = f => { let result; return () => result ??= f(); };
            const good = defer(() => (++calls, true));
            const bad = defer(() => (++calls, false));
            for (let i = 0; i < 20; i++) {
                console.log([good, bad, good].every(read => read()), calls);
            }
            let a = 0, b = 1;
            const left = () => a ||= ++calls;
            const right = () => b &&= --calls;
            for (let i = 0; i < 12; i++) console.log(left(), right(), calls);
            a = 0;
            b = 4;
            console.log(left(), right(), calls);
        """)

    def test_reducer_that_observes_the_array(self):
        self.compare("""
            const seen = [];
            const check = x => x === null || [check(x.left), check(x.right)]
                .reduce((count, ok, i, all) => {
                    seen.push([count, ok, i, all.length, all[1]].join(","));
                    return ok ? count + 1 : count;
                }, 0) === 2;
            const t = {left: null, right: null};
            for (let i = 0; i < 5; i++) console.log(check({left: t, right: t}));
            console.log(seen.join("/"));
        """)

    def test_distinct_children_and_short_circuit(self):
        self.compare("""
            const good = x => x === null || (typeof x === "object" &&
                [good(x.a), good(x.b), good(x.a)]
                    .reduce((n, ok) => ok === false ? ++n : n, 0) !== 1);
            const pair = {a: null, b: 3};
            for (let i = 0; i < 8; i++) console.log(good(pair));
            pair.a = 3;
            pair.b = null;
            console.log(good(pair));
            const stop = p => p === null || (p.done === true || stop(p.rest));
            const end = {done: true, get rest() { throw Error("unreachable"); }};
            for (let i = 0; i < 8; i++) console.log(stop({rest: end}));
        """)

    def test_collection_reads(self):
        self.compare("""
            const k = {}, keys = new WeakSet([k]), index = new WeakMap([[k, 47]]);
            const live = new Set([k]);
            const find = item => live.has(item) && keys.has(item) && index.get(item);
            for (let i = 0; i < 10; i++) console.log(find(k));
            for (let i = 0; i < 20; i++) {
                keys.add({});
                live.add(i);
            }
            console.log(find(k));
            index.delete(k);
            console.log(find(k));
            index.set(k, 19);
            keys.delete(k);
            console.log(find(k));
            keys.add(k);
            console.log(find(k));
            const get = WeakMap.prototype.get;
            WeakMap.prototype.get = () => 23;
            console.log(find(k));
            WeakMap.prototype.get = get;
            live.has = () => false;
            console.log(find(k));
        """)

    def test_repeated_guards_and_shadowing(self):
        self.compare("""
            const create = undefined => {
                const walk = p => (p !== null && "tag" in p && p.tag === 3 && walk(p.next))
                    || (p !== null && "tag" in p && p.tag === 5 && p.next === undefined);
                return walk;
            };
            const walk = create(11);
            const pair = {tag: 3, next: {tag: 5, next: 11}};
            for (let i = 0; i < 6; i++) console.log(walk(pair));
            delete pair.next.next;
            console.log(walk(pair));

            const valid = x => (x !== null && "key" in x && x.key === 1 && valid(x.tail))
                || (x !== null && "key" in x && x.key === 2 && x.tail === undefined);
            for (let i = 0; i < 8; i++) console.log(valid({key: 1, tail: {key: 2}}));
            const twice = new Proxy({key: 2}, {has(t, k) { console.log("has", k); return k in t; }});
            console.log(valid(twice));
            console.log(valid({key: 1, tail: null}));
            const own = {get key() { console.log("getter"); return 2; }};
            console.log(valid(own));
        """)

    def test_builtin_guards(self):
        self.compare("""
            const list = v => Array.isArray(v);
            const int = v => Number.isFinite(v) && Number.isInteger(v);
            const read = v => typeof v === "object" && !list(v);
            for (let i = 0; i < 8; i++) console.log(read({}), read([]), int(i), int("5"));
            class A extends Array {}
            console.log(list(new A()), list(new Proxy([], {})), list(Array.prototype));
            const rev = Proxy.revocable([], {});
            rev.revoke();
            try { list(rev.proxy); } catch(e) { console.log(e.name); }
            const make = (Number, Array) => v => Number.isFinite(v) || Array.isArray(v);
            const local = make({isFinite: () => false}, {isArray: () => "local"});
            for (let i = 0; i < 8; i++) console.log(local(i));
            const old = Array.isArray;
            let calls = 0;
            Object.defineProperty(Array, "isArray", {
                configurable: true, get() { calls++; return () => false; }
            });
            console.log(list([]), calls);
            Object.defineProperty(Array, "isArray", { value: old });
            console.log(list([]), calls);
        """)
