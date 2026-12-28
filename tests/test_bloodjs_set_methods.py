"""Verify ES2025 Set composition methods in BloodJS."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class SetMethods(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "set.test.mjs"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args], cwd=self.entry.parent,
                              env={**os.environ, "PATH": ""}, timeout=12,
                              text=True, capture_output=True)
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source):
        if not NODE:
            self.skipTest("Node required for differential checks")
        self.entry.write_text(source, encoding="utf-8")
        expected = json.loads(self.cli(NODE, self.entry).stdout)
        for tool in ("bloodjs", "bloodrun"):
            with self.subTest(tool=tool):
                self.assertEqual(json.loads(self.cli(tool, self.entry).stdout), expected)

    def test_set_operations_against_sets_and_set_likes(self):
        self.compare("""
            const a = new Set([1, 2, 3]);
            const b = new Set([2, 3, 4]);
            const c = new Set([4, 5]);
            const sub = new Set([1, 3]);
            const like = {
                size: 2,
                has(v) { return v === 2 || v === 5; },
                keys() {
                    const items = [2, 5, 2];
                    let i = 0;
                    return { next() { return i < items.length ? { value: items[i++], done: false } : { value: undefined, done: true }; } };
                },
            };
            const map = new Map([[2, "two"], [4, "four"]]);
            console.log(JSON.stringify({
                union: [...a.union(b)],
                unionLike: [...a.union(like)],
                unionMap: [...a.union(map)],
                inter: [...a.intersection(b)],
                interLike: [...a.intersection(like)],
                diff: [...a.difference(b)],
                diffLike: [...a.difference(like)],
                symDiff: [...a.symmetricDifference(b)],
                symDiffLike: [...a.symmetricDifference(like)],
                subset: [sub.isSubsetOf(a), a.isSubsetOf(sub), a.isSubsetOf(a)],
                superset: [a.isSupersetOf(sub), sub.isSupersetOf(a), a.isSupersetOf(like)],
                disjoint: [a.isDisjointFrom(c), a.isDisjointFrom(b), c.isDisjointFrom(like)],
            }));
        """)

    def test_set_record_validation_errors(self):
        self.compare("""
            const s = new Set([1]);
            const errs = [];
            for (const bad of [null, 42, { size: -1, has() {}, keys() {} }, { size: NaN, has() {}, keys() {} },
                               { size: 1, has: 1, keys() {} }, { size: 1, has() {}, keys: 1 }]) {
                try {
                    s.union(bad);
                    errs.push("ok");
                } catch (e) {
                    errs.push(e.name);
                }
            }
            console.log(JSON.stringify(errs));
        """)

    def test_short_circuit_closes_set_like_iterator(self):
        self.compare("""
            const log = [];
            function makeLike(first) {
                return {
                    size: 1,
                    has() { return false; },
                    keys() {
                        let step = 0;
                        return {
                            next() {
                                step += 1;
                                log.push("next:" + step);
                                if (step === 1) return { value: first, done: false };
                                throw new Error("should not read past decisive key");
                            },
                            return() {
                                log.push("return");
                                return { value: undefined, done: true };
                            },
                        };
                    },
                };
            }
            const s = new Set([1, 2]);
            const sup = s.isSupersetOf(makeLike(99));
            const disj = s.isDisjointFrom(makeLike(2));
            console.log(JSON.stringify({ sup, disj, log }));
        """)

    def test_short_circuit_checks_close_the_iterator(self):
        self.compare("""
            const log = [];
            const like = (size, keys) => ({size, has: () => false, keys});
            function* generated(...items) {
                try { for (const x of items) { log.push(x); yield x; } } finally { log.push("closed"); }
            }
            const manual = (items, close) => () => {
                let i = 0;
                return {
                    next() { log.push(i); return i < items.length ? {value: items[i++], done: false} : {done: true}; },
                    ...(close && {return: close}),
                };
            };
            const attempt = f => { try { return f(); } catch (e) { return e.name + ":" + (e.message === "stop"); } };
            const s = new Set([1, 2, 3]);
            const out = [
                new Set([1]).isSupersetOf(like(0, function* () { yield 2; throw new Error("unreachable"); })),
                s.isSupersetOf(like(0, function* () { for (let i = 1;; i++) yield i; })),
                s.isDisjointFrom(like(0, function* () { for (let i = 9;; i--) yield i; })),
                s.isSupersetOf(like(2, () => generated(1, 2))),
                s.isSupersetOf(like(2, () => generated(1, 9, 2))),
                s.isDisjointFrom(like(2, () => generated(8, 9))),
                s.isDisjointFrom(like(2, () => generated(8, 2, 9))),
                s.isSupersetOf(like(1, manual([1, 9, 2], () => { log.push("return"); return {}; }))),
                s.isSupersetOf(like(1, manual([1, 9, 2]))),
                s.isDisjointFrom(like(1, manual([7, 8], () => { log.push("unused"); return {}; }))),
                attempt(() => s.isSupersetOf(like(1, manual([9], () => { throw new Error("stop"); })))),
                attempt(() => s.isSupersetOf(like(1, manual([9], () => 1)))),
                attempt(() => s.isSupersetOf(like(1, () => 1))),
                attempt(() => s.isSupersetOf(like(1, () => ({})))),
                s.isSupersetOf(new Map([[1, 0], [2, 0]])),
                s.isDisjointFrom(new Map([[2, 0]])),
                [...s.union(like(1, () => generated(4)))],
            ];
            console.log(JSON.stringify([out, log]));
        """)


if __name__ == "__main__":
    unittest.main()
