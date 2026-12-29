"""Standalone BloodJS probes, cross-checked with Bun 1.5.0."""
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
LIMIT = ("""
        for (const method of ["take", "drop"]) {
          const input = {
            get next() { log.push("next"); },
            return() { log.push("close"); throw Error("secondary"); }
          };
          try {
            Iterator.prototype[method].call(input, {
              valueOf() { log.push(method); return Number.MAX_SAFE_INTEGER + 1; }
            });
          } catch (e) { log.push(e instanceof RangeError); }
        }
    """, ["take", "close", True, "drop", "close", True])
CASES = {
    "primitive iterable and flattenable object": ("""
        Number.prototype[Symbol.iterator] = function* () { yield this.valueOf(); };
        log.push(Array.from(7));
        try { Iterator.from(7); } catch (e) { log.push(e instanceof TypeError); }
        log.push([7].values().flatMap(n => new Number(n)).toArray());
    """, [[7], True, [7]]),
    "concat acquisition and early close": ("""
        function make(id) {
          return {get [Symbol.iterator]() {
            log.push('get' + id);
            return function () {
              log.push('open' + id);
              return {next() { return {value: id}; },
                      return() { log.push('close' + id); return {}; }};
            };
          }};
        }
        const it = Iterator.concat(make(1), make(2));
        log.push('ready', it.next().value);
        it.return();
        log.push(it.next().done);
    """, ["get1", "get2", "open1", "ready", 1, "close1", True]),
    "zip cleanup preserves original error": ("""
        function make(id) {
          return {next() { if (id === 2) throw 'step'; return {value:id}; },
                  return() { log.push(id); throw 'close'; }};
        }
        const it = Iterator.zip([make(1), make(2), make(3)]);
        try { it.next(); } catch (e) { log.push(e); }
        log.push(it.next().done);
    """, [3, 1, "step", True]),
    "zip modes and padding": ("""
        log.push([...Iterator.zip([[1], [2,3]])]);
        log.push([...Iterator.zip([[1], [2,3]], {mode:'longest', padding:[9]})]);
        const it = Iterator.zip([[1], [2,3]], {mode:'strict'});
        log.push(it.next().value);
        try { it.next(); } catch (e) { log.push(e instanceof TypeError); }
    """, [[[1, 2]], [[1, 2], [9, 3]], [1, 2], True]),
    "zipKeyed symbols and skipped keys": ("""
        const k = Symbol();
        const rows = Iterator.zipKeyed({a:[1], b:undefined, [k]:[2,3]},
                                       {mode:'longest', padding:{a:4}});
        for (const row of rows) {
          log.push([Object.getPrototypeOf(row) === null, 'b' in row, row.a, row[k]]);
        }
    """, [[True, False, 1, 2], [True, False, 4, 3]]),
    "zipKeyed proxy descriptor failure": ("""
        const first = {next() { throw 'unexpected'; },
                       return() { log.push('closed'); return {}; }};
        const input = new Proxy({first, second: []}, {
          construct() { throw 'unexpected'; },
          getOwnPropertyDescriptor(target, key) {
            log.push(key);
            if (key === 'second') throw 'descriptor';
            return Reflect.getOwnPropertyDescriptor(target, key);
          }
        });
        try { Iterator.zipKeyed(input); } catch (e) { log.push(e); }
    """, ["first", "second", "closed", "descriptor"]),
    "zip return reentry": ("""
        function probe(started) {
          const it = Iterator.zip([{
            next() { return {value: 1}; },
            return() {
              try { log.push(it.next().done); }
              catch (e) { log.push(e instanceof TypeError ? 'running' : 'error'); }
              return {};
            }
          }]);
          if (started) it.next();
          it.return();
        }
        probe(false);
        probe(true);
    """, [True, "running"]),
    "fresh windows and partial chunks": ("""
        const it = [1,2,3].values().windows(2);
        const first = it.next().value;
        first[1] = 9;
        log.push(first, it.next().value, it.next().done);
        log.push([...([1].values().windows(3, 'allow-partial'))]);
        log.push([...([1,2,3].values().chunks(2))]);
    """, [[1, 9], [2, 3], True, [[1]], [[1, 2], [3]]]),
    "includes and join close": ("""
        function* items() {
          try { yield 1; yield NaN; yield Symbol(); }
          finally { log.push('closed'); }
        }
        log.push(items().includes(NaN, 1));
        try { items().join(); } catch (e) { log.push(e instanceof TypeError); }
        log.push([null,2,undefined].values().join('-'));
    """, ["closed", True, "closed", True, "-2-"]),
}


class IteratorMore(unittest.TestCase):
    def test_large_finite_limit(self):
        body, closes = LIMIT
        script = "const log = [];\n" + body + "\nconsole.log(JSON.stringify(log));"
        for flags, expected in (([], ["take", "next", "drop", "next"]), (["--experimental"], closes)):
            with self.subTest(flags=flags):
                run = subprocess.run([ROOT / "bloodjs", *flags, "-e", script],
                                     capture_output=True, text=True, timeout=5)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(run.stdout), expected)

    def test_examples(self):
        for name, (body, expected) in CASES.items():
            with self.subTest(name=name):
                script = "const log = [];\n" + body + "\nconsole.log(JSON.stringify(log));"
                run = subprocess.run([ROOT / "bloodjs", "-e", script],
                                     capture_output=True, text=True, timeout=5)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(json.loads(run.stdout), expected)

    def test_close_failure_escapes(self):
        script = """
          const bad = {next() {return {value: 1};},
                       return() {throw new Error('zip close failed');}};
          Iterator.zip([bad, []]).next();
        """
        run = subprocess.run([ROOT / "bloodjs", "-e", script],
                             capture_output=True, text=True, timeout=5)
        self.assertEqual(run.returncode, 1, run)
        self.assertIn("zip close failed", run.stderr)


if __name__ == "__main__":
    unittest.main()
