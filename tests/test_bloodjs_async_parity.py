"""Run identical standalone modules in Node 24 and BloodJS without a project runner."""
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"

HEADER = """
function check(ok, label) { if (!ok) throw new Error(label); }
async function rejects(fn, expected) {
  try { await fn(); }
  catch (e) {
    check(expected === TypeError ? e instanceof TypeError : e === expected, "wrong error " + e);
    return;
  }
  throw new Error("expected rejection");
}
"""


class AsyncParity(unittest.TestCase):
    def compare(self, body, failure=None):
        with TemporaryDirectory() as tmp:
            path = Path(tmp, "case.mjs")
            path.write_text(HEADER + body + '\nconsole.log("checked");\n')
            for engine in ("node", BLOODJS):
                with self.subTest(engine=engine):
                    env = os.environ.copy() if engine == "node" else {"PATH": "", "HOME": tmp}
                    proc = subprocess.run([engine, path.name], cwd=tmp, env=env,
                                          capture_output=True, text=True, timeout=10)
                    if failure:
                        self.assertNotEqual(proc.returncode, 0, proc)
                        self.assertIn(failure, proc.stderr)
                    else:
                        self.assertEqual(proc.returncode, 0, proc)
                        self.assertEqual(proc.stdout, "checked\n")

    def test_suspended_destructuring_order_and_result(self):
        self.compare("""
async function exercise() {
  const events = [], target = {};
  const key = { toString() { events.push("convert"); return "out"; } };
  function mark(label, value) { events.push(label); return value; }
  const source = { get x() { events.push("get"); return undefined; }, y: 7 };
  let rest;
  const result = ({
    [await mark("source key", "x")]:
      (await mark("base", target))[await mark("target key", key)] = await mark("default", 42),
    ...rest
  } = await mark("rhs", source));
  check(result === source && target.out === 42, "assignment value");
  check(rest.y === 7 && !("x" in rest), "rest");
  check(events.join() === "rhs,source key,base,target key,get,default,convert", events.join());
  let x;
  const nested = { list: [9] };
  check(({list: [x = await mark("unused", 1)]} = nested) === nested, "nested result");
  check(x === 9 && events.length === 7, "unused default");
}
await exercise();
""")

    def test_suspended_destructuring_close_and_rejection(self):
        self.compare("""
const events = [], error = new Error("default");
const source = {
  [Symbol.iterator]() { return this; },
  next() { events.push("next"); return { done: false, value: undefined }; },
  return() { events.push("close"); return {}; }
};
let x = 1, y = 2;
await rejects(async () => {
  ({a: [x = await Promise.reject(error)], b: y} = {a: source, b: 3});
}, error);
check(x === 1 && y === 2 && events.join() === "next,close", "abrupt completion");
""")
        self.compare("""
let x;
({ x = await Promise.reject(new Error("assignment rejected")) } = {});
""", failure="assignment rejected")

    def test_yield_in_assignment_targets(self):
        self.compare("""
const target = {}, values = [5], source = {};
function* write() {
  check(([target[yield "key"]] = values) === values, "array result");
  return ({x: target.next = yield "default"} = source);
}
const it = write();
check(it.next().value === "key" && !("first" in target), "suspended target");
check(it.next("first").value === "default" && target.first === 5, "first write");
const result = it.next(8);
check(result.done && result.value === source && target.next === 8, "resumed default");
""")

    def test_assignment_key_coercion_and_failures(self):
        self.compare("""
async function exercise() {
  const events = [], target = {};
  const key = { toString() { events.push("key"); return "x"; } };
  function rhs() { events.push("rhs"); return 3; }
  target[key] = rhs();
  ({value: target[key] = rhs()} = {});
  target[key] = await rhs();
  check(events.join() === "rhs,key,rhs,key,rhs,key", events.join());
  events.length = 0;
  const error = new Error("rhs");
  function fail() { throw error; }
  try { target[key] = fail(); throw new Error("expected RHS failure"); } catch (e) { check(e === error, "RHS error"); }
  try { null[key] *= rhs(); throw new Error("expected null read failure"); } catch (e) { check(e instanceof TypeError, "null read"); }
  await rejects(async () => { target[key] = await Promise.reject(error); }, error);
  await rejects(async () => { null[key] += rhs(); }, TypeError);
  await rejects(async () => { (await null)[key] += await rhs(); }, TypeError);
  check(events.length === 0, "unexpected coercion or RHS");
  target[await "x"] += await rhs();
  check(target.x === 6 && events.join() === "rhs", "compound write");
}
await exercise();
""")

    def test_next_cache_getters_and_late_close(self):
        self.compare("""
const events = [], payload = Promise.resolve(7);
let n = 0;
const src = {
  [Symbol.asyncIterator]() { events.push("open"); return this; },
  get [Symbol.iterator]() { throw Error("wrong protocol"); },
  get next() {
    events.push("get");
    return function(...args) {
      check(this === src && args.length === 0, "next receiver");
      return {then(resolve) { resolve({
        get done() { events.push("done"); return false; },
        get value() { events.push("value"); return payload; }
      }); }};
    };
  }
};
for await (const x of src) {
  check(x === payload, "unwrapped async value");
  if (++n === 1) continue;
  src.return = async function(...args) {
    check(this === src && args.length === 0, "return receiver");
    await 0;
    events.push("close");
    return {get done() { throw Error("read close result"); }};
  };
  break;
}
check(events.join() === "open,get,done,value,done,value,close", events.join());
""")

    def test_abrupt_completions(self):
        self.compare("""
const original = Error("body"), during = Error("close");
let closed = 0;
async function loop(next, close, body) {
  const src = { [Symbol.asyncIterator]() { return this; }, next, return: close };
  for await (const x of src) { if (body) throw original; break; }
}
const item = () => ({value: 1});
const close = () => { closed++; return Promise.reject(during); };
await rejects(() => loop(item, close, true), original);
await rejects(() => loop(item, close), during);
await rejects(() => loop(item, () => 1), TypeError);
await rejects(() => loop(item, 42), TypeError);
await rejects(() => loop(item, () => { throw during; }, true), original);
await rejects(() => loop(() => null, close), TypeError);
await rejects(() => loop(() => ({get done() { throw original; }}), close), original);
await rejects(() => loop(() => Promise.reject(original), close), original);
await rejects(() => loop(0, close), TypeError);
check(closed === 2, "unexpected return");
const getter = {
  [Symbol.asyncIterator]() { return this; },
  next: item,
  get return() { throw during; }
};
await rejects(async () => { for await (const x of getter) throw original; }, original);
await rejects(async () => { for await (const x of getter) return x; }, during);
""")

    def test_delegation(self):
        self.compare("""
async function* outer(src) { return yield* src; }
const seen = [];
const src = {
  [Symbol.asyncIterator]() { return this; },
  next(...args) { seen.push(args.length, args[0]); return {value: 1}; },
  throw(e) { return Promise.resolve({value: e}); },
  return(v) { return {value: v, done: true}; }
};
const g = outer(src);
check((await g.next(1)).value === 1, "initial");
await g.next(4);
check(seen.join() === "1,,1,4", seen.join());
check((await g.throw(5)).value === 5, "throw");
const end = await g.return(6);
check(end.done && end.value === 6, "return");
src.return = () => ({done: false, value: 10});
const resume = outer(src);
await resume.next();
const partial = await resume.return(9);
check(!partial.done && partial.value === 10 && (await resume.next()).value === 1, "resume");
delete src.throw;
let count = 0;
src.return = async function(...args) { await 0; count++; check(!args.length, "argc"); return {}; };
const a = outer(src);
await a.next();
await rejects(() => a.throw(7), TypeError);
check(count === 1, "missing throw did not close");
src.return = () => Promise.reject("close");
const b = outer(src);
await b.next();
await rejects(() => b.throw(7), "close");
src.next = () => 0;
await rejects(() => outer(src).next(), TypeError);
""")

    def test_from_async_protocols(self):
        self.compare("""
const log = [], payload = Promise.resolve(9);
let n = 0;
const s = {
  [Symbol.asyncIterator]() { return this; },
  next() { log.push("next"); return {value: payload, done: n++ === 2}; }
};
const items = await Array.fromAsync(s, async function(x, i) {
  check(x === payload, "async input");
  await 0;
  log.push(i);
  return (await x) + i + this.delta;
}, {delta: 2});
check(items.join() === "11,12" && log.join() === "next,0,next,1,next", log.join());
const empty = await Array.fromAsync(Promise.resolve([9]));
check(empty.length === 0, "source promise should be array-like");
const sync = await Array.fromAsync([Promise.resolve(2), , 4]);
check(sync.join() === "2,,4" && 1 in sync, "dense");
const obj = {length: 2, 0: Promise.resolve(3), 1: 4};
const out = await Array.fromAsync(obj, (v, i) => { obj.length = 1; obj[1] = 8; return v + i; });
check(out.join() === "3,9", "array-like");
async function* gen() { yield 1; yield 2; }
check((await Array.fromAsync(gen())).join() === "1,2", "generator");
""")

    def test_from_async_rejections(self):
        self.compare("""
let closed = false, opens = 0;
const err = Error("map");
const s = {
  [Symbol.asyncIterator]() { opens++; return this; },
  next() { return {value: 1}; },
  async return() { await 0; closed = true; return {}; }
};
const bad = Array.fromAsync(s, 42);
await rejects(() => bad, TypeError);
check(!opens, "validated too late");
await rejects(() => Array.fromAsync(s, () => Promise.reject(err)), err);
check(closed && opens === 1, "missing close");
await rejects(() => Array.fromAsync(null), TypeError);
await rejects(() => Array.fromAsync({[Symbol.asyncIterator]: 3}), TypeError);
await rejects(() => Array.fromAsync({length: 1, get 0() { throw err; }}), err);
""")

    def test_thenable_order_and_combinators(self):
        self.compare("""
const log = [];
let x = {get then() {
  log.push("get");
  return function(resolve, reject) {
    check(this === x, "receiver");
    log.push("call");
    resolve(3); reject(4); throw Error("ignored");
  };
}};
const p = Promise.all([x, Promise.resolve(2)]);
log.push("after");
delete x.then;
check((await p).join() === "3,2", "all");
check(log.join() === "get,after,call", log.join());
const bad = {get then() { throw "bad"; }};
const settled = await Promise.allSettled([bad, 2]);
check(settled[0].reason === "bad" && settled[1].value === 2, "allSettled");
check(await Promise.any([bad, 4]) === 4, "any");
await rejects(() => Promise.race([bad, 1]), "bad");
const a = [];
a.then = r => r(5);
check(await Promise.resolve(a) === 5, "array thenable");
""")

    def test_factories_and_holes(self):
        self.compare("""
function Box(...args) { this.args = args; }
class Derived extends Array {}
check(Derived.from([1]) instanceof Derived, "from subclass");
check(Derived.of(1) instanceof Derived, "of subclass");
check(await Derived.fromAsync([1]) instanceof Derived, "fromAsync subclass");
const plain = Array.from.call(Box, {length: 1, 0: 6});
check(plain instanceof Box && plain.args[0] === 1 && plain[0] === 6, "from constructor");
const box = await Array.fromAsync.call(Box, {length: 2, 0: 7});
check(box instanceof Box && box.args[0] === 2 && box.length === 2 && box[0] === 7, "box");
const iter = await Array.fromAsync.call(Box, [1]);
check(iter.args.length === 0 && iter[0] === 1, "iterator constructor");
check(Array.of(3).join() === "3", "of");
const other = Array.of.call(Box, 3, 5);
check(other.args[0] === 2 && other.length === 2 && other[1] === 5, "of constructor");
const a = [1,2,3];
const mapped = a.map(x => { a.length = 1; return x; });
check(mapped.length === 3 && !(1 in mapped), "holes");
""")

    def test_factory_construction_order(self):
        self.compare("""
const order = [];
function Box() { order.push("construct"); }
const source = {
  get [Symbol.iterator]() {
    order.push("get");
    return function() { order.push("call"); return {next() { return {done: true}; }}; };
  }
};
Array.from.call(Box, source);
check(order.join() === "get,construct,call", order.join());
order.length = 0;
await Array.fromAsync.call(Box, source);
check(order.join() === "get,call,construct", order.join());
""")

    def test_generic_combinators_and_close_priority(self):
        self.compare("""
const events = [];
class P extends Promise {
  static get resolve() {
    events.push("get");
    return function(x) {
      check(this === P, "resolve receiver");
      if (x === 3) throw "resolve";
      return {then(ok, bad) { ok(x); ok(100); bad("ignored"); }};
    };
  }
}
const values = P.allSettled([1, 2]);
check(values instanceof P, "constructor");
const result = await values;
check(result.length === 2 && result[0].value === 1 && result[1].value === 2, "called twice");
const iterable = {
  [Symbol.iterator]() {
    events.push("open");
    return {
      next() { return {value: 3}; },
      return() { events.push("close"); throw "secondary"; }
    };
  }
};
await rejects(() => P.all(iterable), "resolve");
check(events.join() === "get,get,open,close", events.join());
const detached = Promise.race;
let caught = false;
try { detached([]); } catch (e) { caught = e instanceof TypeError; }
check(caught, "detached race");
const d = P.withResolvers();
d.resolve(8);
check(d.promise instanceof P && await d.promise === 8, "capability");
""")

    def test_throwing_capability_rejects_after_iterator_completion(self):
        for method in ("all", "allSettled"):
            with self.subTest(method=method):
                body = """
let finished = 0, closed = 0;
const input = { [Symbol.iterator]() { return {
    next() { finished++; return { done: true }; },
    return() { closed++; return {}; }
}; } };
function P(executor) {
    return new Promise((unused, reject) => executor(() => { throw "resolve-failure"; }, reject));
}
P.resolve = Promise.resolve;
const pending = Promise.METHOD.call(P, input);
check(finished === 1 && closed === 0, "closed a finished iterator");
""".replace("METHOD", method)
                self.compare(body, "resolve-failure")
                self.compare(body + 'await rejects(() => pending, "resolve-failure");')

    def test_synchronous_then_lookup_and_reentry(self):
        self.compare("""
const d = Promise.withResolvers();
let log = [];
function f() {}
Object.defineProperty(f, "then", {get() {
  log.push("lookup");
  d.reject("too late");
  return resolve => { log.push("run"); resolve(1); };
}});
d.resolve(f);
log.push("after");
check(await d.promise === 1 && log.join() === "lookup,after,run", log.join());
const original = Promise.resolve;
Promise.resolve = x => ({then(resolve) { resolve(x + 2); }});
const p = Promise.all([2, 4]);
Promise.resolve = original;
check((await p).join() === "4,6", "override");
""")

    def test_resource_limit_cannot_be_caught(self):
        with TemporaryDirectory() as tmp:
            source = "try { await Array.fromAsync({length: 90000000}); } catch (e) {}"
            Path(tmp, "limit.mjs").write_text(source)
            proc = subprocess.run([BLOODJS, "limit.mjs"], cwd=tmp, env={"PATH": "", "HOME": tmp},
                                  capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 1, proc)
            self.assertIn("Array length limit exceeded", proc.stderr)

    def test_unhandled_and_wrong_assertion_fail(self):
        self.compare('Array.fromAsync([1], () => { throw Error("lost-map"); });', "lost-map")
        self.compare('check((await Array.fromAsync([1]))[0] === 2, "wrong-result");', "wrong-result")


if __name__ == "__main__":
    unittest.main()
