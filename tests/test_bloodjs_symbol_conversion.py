"""Property access, JS string hints and abrupt completions for Symbol and URI globals."""

from pathlib import Path
import shutil
import subprocess
import unittest

JS = Path(__file__).resolve().parents[1] / "bloodjs"


class SymbolConversion(unittest.TestCase):
    def compare(self, source):
        outputs = []
        for engine in (shutil.which("node"), JS):
            result = subprocess.run([engine, "-e", source], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(result.stderr, "")
            self.assertTrue(result.stdout)
            outputs.append(result.stdout)
        self.assertEqual(*outputs)

    def test_string_hint_and_abrupt_completion(self):
        self.compare("""
            let log = [];
            const input = {
              [Symbol.toPrimitive](hint) { log.push(hint); return 'a b'; },
              toString() { throw new Error('ordinary conversion'); }
            };
            console.log(Symbol(input).description, Symbol.for(input) === Symbol.for("a b"));
            console.log(encodeURI(input), encodeURIComponent(input), decodeURI(input), decodeURIComponent(input));
            console.log(log.join(','));
            const sentinel = {};
            for (const convert of [Symbol, Symbol.for, encodeURI, encodeURIComponent, decodeURI, decodeURIComponent]) {
              try { convert({get toString(){ throw sentinel; }}); } catch (e) { console.log(e === sentinel); }
              try { convert(Symbol()); } catch (e) { console.log(e instanceof TypeError); }
            }
            console.log(Symbol.for() === Symbol.for("undefined"), Symbol(undefined).description === undefined);
        """)

    def test_symbol_intrinsics_and_descriptors(self):
        self.compare("""
            const sym = Symbol(32n), box = Object(sym), p = Symbol.prototype;
            const get = Object.getOwnPropertyDescriptor(p, "description").get;
            console.log(get.call(box), get.call(sym), get.call(Symbol()) === undefined);
            console.log(p.toString.call(sym), p.valueOf.call(box) === sym);
            console.log(p[Symbol.toPrimitive].call(box, 'string') === sym, p[Symbol.toStringTag]);
            for (const f of [get, p.toString, p.valueOf, p[Symbol.toPrimitive]]) {
              try { f.call({}); } catch (e) { console.log(e.name); }
              console.log(f.name, f.length);
            }
            for (const f of [Symbol.for, Symbol.keyFor, encodeURI, decodeURI, encodeURIComponent, decodeURIComponent]) {
              console.log(f.name, f.length, f.prototype === undefined);
              for (const k of ["name", "length"]) {
                const d = Object.getOwnPropertyDescriptor(f, k);
                console.log(d.writable, d.enumerable, d.configurable);
              }
            }
        """)
