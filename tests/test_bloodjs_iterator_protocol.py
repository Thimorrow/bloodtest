"""Each probe runs in a fresh BloodJS process. Expected results checked with Node 24.22.2."""
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PRELUDE = """
const log = [];
function check(fn) {
  try { fn(); } catch (e) { log.push(e instanceof TypeError ? 'TypeError' : e); }
}
function source(stop) {
  return {
    [Symbol.iterator]() { log.push('open'); return this; },
    i: 0,
    next() { log.push(this.i); return {done: this.i === 3, value: ++this.i}; },
    return() { log.push('close'); return stop(); }
  };
}
"""
CASES = {
    "prototype_chain": ("""
      const a = [1].values(), m = new Map().keys(), s = new Set().entries();
      for (const it of [a,m,s,a.map(x=>x),Iterator.from({next(){return {done:true}}})]) {
        const proto = Object.getPrototypeOf(it);
        log.push(proto.next === it.next, Object.getPrototypeOf(proto) === Iterator.prototype,
                 it[Symbol.iterator]() === it, it.map === Iterator.prototype.map);
      }
      log.push(typeof Iterator.prototype.next);
    """, [True] * 20 + ["undefined"]),
    "helpers_complete": ("""
      const it = new Set([1,2,3,4]).values();
      log.push(it.every(x=>x<2), it.find(x=>x>2), it.some(x=>x===4), it.next().done);
      const a = [];
      [10,20].keys().forEach((value,i)=>a.push([value,i]));
      log.push(a);
      check(() => [].values().reduce((x,y)=>x+y));
    """, [False, 3, True, True, [[0,0],[1,1]], "TypeError"]),
    "mapper_error": ("""
      check(() => Array.from(source(() => {throw 'closing'}), x=>{throw 'mapper'}));
      check(() => new Map(source(() => {throw 'closing'})));
    """, ["open", 0, "close", "mapper", "open", 0, "close", "TypeError"]),
    "reentry": ("""
      const it = [1,2].values();
      const h = it.map(x=>h.next());
      check(() => h.next());
      log.push(h.next().done, it.next().value);
    """, ["TypeError", True, 2]),
    "next_receivers": ("""
      const a = [1].values(), s = new Set([2]).values(), m = new Map().keys();
      const h = a.map(x=>x), g = (function*(){yield 9})();
      for (const [fn,receiver] of [[a.next,s],[s.next,m],[m.next,a],[h.next,g],[g.next,h]]) {
        check(() => fn.call(receiver));
      }
      log.push(h.next.length, h.return.length, h.next().value, g.next().value);
    """, ["TypeError"] * 5 + [0, 0, 1, 9]),
    "subclass_close": ("""
      class S extends Set { add(x){ log.push(x); throw 'add'; } }
      check(() => new S(source(() => {throw 'close-error'})));
    """, ["open", 0, 1, "close", "add"]),
    "live_consumers": ("""
      const s = new Set([1,2,3]);
      log.push(Array.from(s, x => {s.delete(x);return x}));
      const a = [1]; a[Symbol.iterator] = () => [2,3].values();
      log.push([...Uint8Array.from(a)]);
    """, [[1, 2, 3], [2, 3]]),
    "next_error_no_close": ("""
      const it = source(() => ({}));
      it.next = () => {throw 'step'};
      const h = Iterator.prototype.filter.call(it, x=>true);
      check(() => h.next()); log.push(h.next().done);
      check(() => Array.from(it));
      check(() => new Set(it));
    """, ["step", True, "open", "step", "open", "step"]),
    "close_getter": ("""
      const it = source(() => ({}));
      Object.defineProperty(it, 'return', {get(){log.push('get');throw 'getter'}});
      check(() => { for (const x of it) break; });
      check(() => { for (const x of it) throw 'body'; });
    """, ["open", 0, "get", "getter", "open", 1, "get", "body"]),
    "from_identity": ("""
      const a = [1,2], it = a.values();
      log.push(Iterator.from(it) === it, it instanceof Iterator,
               Iterator.prototype.map === it.map, Iterator.from(a).toArray(),
               Iterator.from('a😀').toArray());
      check(() => Iterator.from(1));
      check(() => new Iterator());
    """, [True, True, True, [1, 2], ["a", "😀"], "TypeError", "TypeError"]),
    "from_wrapper": ("""
      const result = {value: 9, done: false};
      const bare = {next(...args){log.push(args.length, this === bare);return result}};
      const it = Iterator.from(bare);
      bare.next = () => ({done:true});
      log.push(it.next(42) === result, it.return().done);
      bare.return = function(){log.push(this === bare);return result};
      log.push(it.return(42) === result);
      check(() => it.next.call({}));
      check(() => Iterator.from({}).next());
    """, [0, True, True, True, True, True, "TypeError", "TypeError"]),
    "elision_and_drop": ("""
      const it = source(() => ({}));
      it.next = function() {
        const i = this.i++;
        return {get value(){log.push(i);return i}};
      };
      const [,x] = it;
      const h = Iterator.prototype.drop.call(it, 2);
      log.push(h.next().value);
    """, ["open", 1, "close", 4, 4]),
    "flat_close": ("""
      const outer = source(() => {throw 'outer'});
      const inner = source(() => {throw 'inner'});
      const h = Iterator.prototype.flatMap.call(outer, () => inner);
      h.next();
      check(() => h.return());
      log.push(h.next().done);
    """, [0, "open", 0, "close", "close", "inner", True]),
    "delegate": ("""
      const it = source(() => ({}));
      it.next = function(v) {log.push(v);return {done:++this.i===2,value:this.i}};
      function* g(){return yield* it}
      const h = g(); const first = h.next(); const last = h.next(7);
      log.push(first.value, first.done, last.value, last.done);
    """, ["open", None, 7, 1, False, 2, True]),
    "replaced_next": ("""
      const it = [3].values(), next = it.next;
      it.next = function() {log.push('next');return next.call(this)};
      const h = it.map(x=>x+1);
      it.next = () => ({done:true});
      log.push(h.toArray());
    """, ["next", "next", [4]]),
    "binding_error": ("""
      const it = source(() => {throw 'close-error'});
      it.next = () => ({value: [undefined]});
      function fail(){throw 'binding'}
      check(() => {for (const [x=fail()] of it) break;});
    """, ["open", "close", "binding"]),
    "empty_binding": ("""
      const it = source(() => ({})); it.next = 1;
      const [] = it;
    """, ["open", "close"]),
    "take_zero": ("""
      const it = [1,2].values();
      it.return = () => {log.push('close');return {}};
      const h = it.take(0); log.push('lazy');
      log.push(h.next().done, h.return().done, it.next().value);
    """, ["lazy", "close", True, True, 1]),
    "early_exit": ("""
      const it = source(() => ({}));
      outer: for (const y of [0,1]) {
        for (const x of it) { log.push(x); continue outer; }
      }
    """, ["open", 0, 1, "close", "open", 1, 2, "close"]),
    "cached_next": ("""
      const it = source(() => ({}));
      const next = it.next;
      Object.defineProperty(it, 'next', {get() { log.push('get'); return next; }});
      for (const x of it) { if (x === 1) continue; log.push(x); }
    """, ["open", "get", 0, 1, 2, 2, 3, 3]),
    "close_precedence": ("""
      for (const mode of [0, 1, 2]) {
        check(() => {
          for (const x of source(() => { throw 'close-error'; })) {
            if (mode === 0) break;
            if (mode === 1) return x;
            throw 'body';
          }
        });
      }
    """, ["open", 0, "close", "close-error"] * 2 + ["open", 0, "close", "body"]),
    "close_result": ("""
      check(() => { for (const x of source(() => 1)) break; });
      check(() => { for (const x of source(() => 1)) throw 'body'; });
    """, ["open", 0, "close", "TypeError", "open", 0, "close", "body"]),
    "step_errors": ("""
      for (const result of [1, {get done(){throw 'done'}}, {get value(){throw 'value'}},
                            {done: true, get value(){throw 'wrong'}}]) {
        const it = source(() => ({}));
        it.next = () => result;
        check(() => { for (const x of it) break; });
      }
    """, ["open", "TypeError", "open", "done", "open", "value", "open"]),
    "invalid_sources": ("""
      for (const it of [{}, {next(){}}, {[Symbol.iterator](){return 1}},
                         {[Symbol.iterator](){return {next: 1}}}, null, 2]) {
        check(() => { for (const x of it) break; });
      }
    """, ["TypeError"] * 6),
    "getter": ("""
      const obj = {get [Symbol.iterator]() {
        log.push('get'); return function() {log.push(this === obj); return [4].values()};
      }};
      for (const x of obj) log.push(x);
    """, ["get", True, 4]),
    "overrides": ("""
      for (const a of [[1], new Map(), new Set()]) {
        a[Symbol.iterator] = function() {return [7].values()};
        for (const x of a) log.push(x);
        log.push([...a], Array.from(a));
      }
    """, [7, [7], [7]] * 3),
    "null_override": ("""
      const a = [1,2]; a[Symbol.iterator] = null;
      check(() => log.push([...a]));
      log.push(Array.from(a));
    """, ["TypeError", [1, 2]]),
    "native_close": ("""
      const it = [1,2,3].values();
      for (const x of it) { it.return = function(){log.push(this === it);return {}}; break; }
      log.push(it.next().value);
    """, [True, 2]),
    "shared_cursor": ("""
      const a = [1,2,3], it = a.values();
      const h = it.map((x,i) => {log.push(i); return x*2});
      log.push('lazy', it.next().value); log.push(h.next().value);
      a.push(4);
      log.push(it.next().value); log.push(h.toArray(), h.next().done);
      a.push(5); log.push(it.next().done);
    """, ["lazy", 1, 0, 4, 3, 1, [8], True, True]),
    "map_set": ("""
      const m = new Map([['a',1],['b',2],['c',3]]);
      const keys = m.keys(), h = keys.drop(1).take(1);
      m.delete('a'); m.set('d', 4);
      log.push(h.toArray(), keys.toArray(), m.values().reduce((a,b)=>a+b));
      const s = new Set([1,2,3]);
      log.push(s.entries().filter(([x])=>x%2).flatMap(x=>x).toArray());
    """, [["c"], ["d"], 9, [1, 1, 3, 3]]),
    "borrow": ("""
      const {map, some} = [].values();
      check(() => map.call(null, x=>x));
      const it = source(() => ({}));
      const h = map.call(it, (x,i)=>x+i);
      it.next = () => ({done:true});
      log.push(h.next().value, h.next().value, h.return().done, h.next().done);
      log.push(some.call(source(() => ({})), x=>x===1));
    """, ["TypeError", 0, 1, "close", 1, 3, True, True, 0, "close", True]),
    "invalid_callback_order": ("""
      const it = { get next(){log.push('next'); throw 'next-error'},
                   return(){log.push('close'); throw 'return-error'} };
      check(() => [].values().map.call(it, 1));
    """, ["close", "TypeError"]),
    "helper_close": ("""
      const it = [1,2].values();
      it.return = () => {log.push('return'); throw 'closing'};
      const h = it.map(() => {throw 'callback'});
      check(() => h.next()); log.push(h.next().done);
      check(() => it.find(()=>true));
    """, ["return", "callback", True, "return", "closing"]),
    "from_entries": ("""
      const it = source(() => {throw 'closing'});
      it.next = () => ({value: {get 0(){log.push('key');return 'x'}, get 1(){throw 'value'}}});
      check(() => Object.fromEntries(it));
      log.push(Object.fromEntries([1,2].values().map(x=>['k'+x,x])));
    """, ["open", "key", "close", "value", {"k1": 1, "k2": 2}]),
}


class IteratorProtocol(unittest.TestCase):
    def test_protocol(self):
        for name, (body, expected) in CASES.items():
            script = PRELUDE + body + "\nconsole.log(JSON.stringify(log));"
            with self.subTest(case=name):
                run = subprocess.run([ROOT / "bloodjs", "-e", script], capture_output=True,
                                     text=True, timeout=5)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.dumps(json.loads(run.stdout)), json.dumps(expected))

    def test_promise_input(self):
        script = PRELUDE + """
          Promise.all(source(() => ({}))).then(xs => {
            log.push(xs);
            console.log(JSON.stringify(log));
          });
        """
        run = subprocess.run([ROOT / "bloodjs", "-e", script], capture_output=True,
                             text=True, timeout=5)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), ["open", 0, 1, 2, 3, [1, 2, 3]])

    def test_failures_escape(self):
        for body, message in [
            ("for (const x of source(() => {throw new Error('close failed')})) break;",
             "close failed"),
            ("""
              let h = [1].values();
              for (let i=0; i<5000; i++) h=h.map(x=>x);
              try { h.next(); } catch (e) { if (e instanceof RangeError) throw e; }
            """, "Maximum call stack size exceeded"),
        ]:
            with self.subTest(message=message):
                run = subprocess.run([ROOT / "bloodjs", "-e", PRELUDE + body],
                                     capture_output=True, text=True, timeout=5)
                self.assertEqual(run.returncode, 1, run)
                self.assertIn(message, run.stderr)


if __name__ == "__main__":
    unittest.main()
