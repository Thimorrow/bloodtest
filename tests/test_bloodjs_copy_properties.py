"""CopyDataProperties order and observable mutations for spread and rest."""
import subprocess
import unittest
from pathlib import Path

BINARY = Path(__file__).resolve().parents[1] / "bloodjs"


class CopyProperties(unittest.TestCase):
    def compare(self, source, expected):
        for binary in ("node", BINARY):
            with self.subTest(binary=binary):
                run = subprocess.run([binary, "-e", source], capture_output=True,
                                     text=True, timeout=10)
                self.assertEqual((run.returncode, run.stdout.splitlines()), (0, expected), run)

    def test_index_string_symbol_order_and_enumerability(self):
        self.compare("""
          const calls = [];
          const s = Symbol("key");
          const source = {};
          for (const key of [s, "z", "11", "03", "4294967295", "2", "4294967294"]) {
            Object.defineProperty(source, key, {
              enumerable: true, configurable: true,
              get() { calls.push(String(key)); return key; }
            });
          }
          const target = {...source};
          console.log(calls.join(), target[s] === s);
          calls.length = 0;
          const {z, ...rest} = source;
          console.log(calls.join(), "z" in rest, rest[s] === s);
        """, ["2,11,4294967294,z,03,4294967295,Symbol(key) true",
              "z,2,11,4294967294,03,4294967295,Symbol(key) false true"])

    def test_snapshot_keys_but_observe_getter_changes(self):
        self.compare("""
          const source = {old: 1};
          Object.defineProperty(source, "hidden", {configurable: true, value: 9});
          Object.defineProperty(source, "0", {
            enumerable: true,
            get() {
              delete source.old;
              source.added = 1;
              Object.defineProperty(source, "hidden", {enumerable: true});
              return 4;
            }
          });
          console.log(JSON.stringify({...source}));
        """, ['{"0":4,"hidden":9}'])

    def test_non_string_primitives_have_no_own_enumerable_keys(self):
        self.compare("""
          for (const value of [Symbol("s"), false, 17, 1n]) {
            let rest;
            const result = ({...rest} = value);
            const {...bound} = value;
            console.log(value === result, rest instanceof Object,
                        JSON.stringify([rest, bound, {...value}]));
          }
        """, ["true true [{},{},{}]"] * 4)
