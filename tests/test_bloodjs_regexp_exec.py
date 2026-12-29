"""RegExp cursor and protocol checks against Node in separate processes."""

from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RegExpExec(unittest.TestCase):
    def compare(self, body):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "case.mjs"
            script.write_text(body, encoding="utf-8")
            outputs = []
            for engine in ("node", ROOT / "bloodjs"):
                proc = subprocess.run([engine, script], cwd=directory, text=True,
                                      capture_output=True, timeout=5)
                self.assertEqual(proc.returncode, 0, proc)
                self.assertTrue(proc.stdout, proc)
                outputs.append(proc.stdout)
            self.assertEqual(outputs[1], outputs[0])

    def test_deferred_conversion_and_reentry(self):
        self.compare("""
            for (const r of [/a/g, /a/y, /a/]) {
                let count = 0;
                const cursor = { valueOf() { count++; r.lastIndex = 7; return '1.9'; } };
                r.lastIndex = cursor;
                console.log(count, r.lastIndex === cursor, r.exec('aa').index, count, r.lastIndex);
                for (const value of [true, -2, Infinity, NaN, undefined, '1.5']) {
                    r.lastIndex = value;
                    console.log(r.test('aa'), r.lastIndex);
                }
                for (const value of [1n, Symbol(), { valueOf() { throw new RangeError(); } }]) {
                    r.lastIndex = value;
                    try { r.test('aa'); } catch (e) { console.log(e.name, r.lastIndex === value); }
                }
            }
        """)

    def test_cursor_descriptor(self):
        self.compare("""
            const r = new RegExp('a', 'g');
            Object.defineProperties(r, {lastIndex: {value: '1', writable: false}});
            const d = Object.getOwnPropertyDescriptors(r).lastIndex;
            console.log(d.value, d.writable, d.enumerable, d.configurable, Reflect.ownKeys(r).join());
            console.log(Reflect.defineProperty(r, 'lastIndex', {value: '1'}),
                        Reflect.defineProperty(r, 'lastIndex', {value: 1}),
                        Reflect.defineProperty(r, 'lastIndex', {get() { return 1; }}));
            console.log(Reflect.set(r, 'lastIndex', 1), Reflect.deleteProperty(r, 'lastIndex'));
            for (const action of [() => r.exec('aa'), () => r.test('z'), () => r[Symbol.match]('aa'),
                    () => Object.defineProperty(r, 'lastIndex', {writable: true})]) {
                try { action(); } catch (e) { console.log(e.name, r.lastIndex); }
            }
            const fixed = Object.freeze(/x/);
            console.log(fixed.test('x'), Object.getOwnPropertyDescriptor(fixed, 'lastIndex').writable);
        """)

    def test_exec_protocol(self):
        self.compare("""
            const r = /x/g;
            let calls = 0;
            r.exec = function(s) {
                console.log(this === r, s, this.lastIndex);
                if (++calls === 2) return null;
                return {0: '', index: 1, length: 1};
            };
            console.log('abc'.match(r).length, r.lastIndex);
            r.lastIndex = -0;
            r.exec = function() { this.lastIndex = 3; return {index: 'custom'}; };
            console.log('abc'.search(r), Object.is(r.lastIndex, -0));
            r.exec = () => 1;
            for (const op of [Symbol.match, Symbol.search, Symbol.replace]) {
                try { r[op]('abc', ''); } catch (e) { console.log(e.name); }
            }
            r.exec = null;
            console.log(r.test('x'));
        """)

    def test_replacement_results(self):
        self.compare("""
            const r = /./g;
            let i = 0;
            r.exec = () => i++ === 0 ? {0:'X', 1:42, length:2, index:1, groups:{n:'N'}} : null;
            console.log('abc'.replace(r, '[$&:$1:$<n>]'));
            i = 0;
            console.log('abc'.replace(r, (m, c, at, s, g) => [m,c,at,s,g.n,i].join('/')));
            const sticky = /a/y;
            sticky.lastIndex = {valueOf() { return 1; }};
            console.log('ba'.replace(sticky, '!'), sticky.lastIndex);
        """)

    def test_species_and_lazy_exec(self):
        self.compare("""
            const r = /a/g;
            r.lastIndex = '1';
            let calls = 0;
            r.constructor = { [Symbol.species]: function(original, flags) {
                console.log(original === r, flags);
                return { exec(s) {
                    calls++;
                    if (this.lastIndex !== 1) return null;
                    this.lastIndex = 2;
                    return {0:'a', 1:'A', length:2, index:1};
                }};
            }};
            const it = r[Symbol.matchAll]('bab');
            console.log(calls, it.next().value.index, calls, it.next().done, calls);
            console.log('bab'.split(r).join(','), r.lastIndex);
        """)

    def test_match_all_observes_exec_between_steps(self):
        self.compare("""
            const re = /(.)/g;
            const it = "abc".matchAll(re);
            const original = RegExp.prototype.exec;
            console.log(it.next().value[1], RegExp.$1);
            let calls = 0;
            const sentinel = {};
            RegExp.prototype.exec = function(s) {
                console.log(this !== re, this.lastIndex, s);
                if (++calls === 1) throw sentinel;
                return {get 0() { throw sentinel; }};
            };
            for (let i = 0; i < 2; i++) {
                try { it.next(); } catch (e) { console.log(e === sentinel); }
            }
            RegExp.prototype.exec = original;
            console.log(it.next().value[1], RegExp.$1, re.lastIndex);
            RegExp.prototype.exec = () => { calls++; return null; };
            console.log(it.next().done, it.next().done, calls);
        """)

    def test_match_all_resumes_native_exec_after_getter(self):
        self.compare("""
            const it = "abc".matchAll(/(.)/dg);
            const original = RegExp.prototype.exec;
            let matcher;
            Object.defineProperty(RegExp.prototype, "exec", {configurable: true, get() {
                matcher = this;
                return function() { this.lastIndex = 1; return [""]; };
            }});
            console.log(it.next().value[0], matcher.lastIndex);
            Object.defineProperty(RegExp.prototype, "exec", {configurable: true, value: original});
            console.log(it.next().value.indices[0].join(), matcher.lastIndex,
                        RegExp.$1, it.next().done, matcher.lastIndex);
        """)

    def test_match_all_brand_and_completion(self):
        self.compare("""
            const r = /./g;
            const native = "ab".matchAll(r);
            const proto = Object.getPrototypeOf(native);
            const string = "ab"[Symbol.iterator]();
            let calls = 0;
            r.constructor = { [Symbol.species]: function() {
                return { exec() { return ++calls === 1 ? ["z"] : null; } };
            }};
            const custom = "ab".matchAll(r);
            console.log(custom.next === proto.next, custom.next === string.next);
            console.log(proto.next.call(custom).value[0], custom.next.call(native).value[0]);
            console.log(custom.next().done, proto.next.call(custom).done, calls);
            for (const other of [string, [1].values(), Object.create(proto), new Proxy(native, {})]) {
                try { proto.next.call(other); } catch (e) { console.log(e.name); }
            }
            try { string.next.call(custom); } catch (e) { console.log(e.name); }
            console.log(string.next().value, native.next().value[0]);
        """)

    def test_native_match_all_consumers_and_empty_unicode_matches(self):
        self.compare(r"""
            const it = "aabb".matchAll(/(.)\1/g);
            console.log(new URLSearchParams(it).toString(), it.next().done, RegExp.$1);
            const empty = "x😀".matchAll(/(?:)/gu);
            console.log(Array.from(empty, m => m.index).join(), empty.next().done);
            const one = /a/[Symbol.matchAll]("aa");
            console.log(one.next().value.index, one.next().done, one.next().done);
            const prefix = "x".repeat(50000).matchAll(/x/g);
            console.log(prefix.next().value.index);
        """)

    def test_borrowed_methods_on_non_regexp_receivers(self):
        self.compare("""
            for (const key of ["exec", "test"]) {
                Object.prototype[key] = RegExp.prototype[key];
                try { "x"[key]("x"); } catch (e) { console.log(e.name); }
                delete Object.prototype[key];
            }
            Math.test = RegExp.prototype.test;
            try { Math.test("x"); } catch (e) { console.log(e.name); }
            Math.exec = () => ({});
            console.log(Math.test("x"));
        """)

    def test_string_protocol_overrides_and_abrupt_completion(self):
        self.compare("""
            const r = /x/g;
            for (const op of ['match', 'search', 'replace', 'split', 'matchAll']) {
                r[Symbol[op]] = function(s) { return op + s + (this === r); };
                console.log('abc'[op](r));
            }
            const other = /x/;
            const error = {};
            let reads = 0;
            Object.defineProperty(other, 'exec', {get() {
                reads++;
                return function() { this.lastIndex = 9; throw error; };
            }});
            other.lastIndex = 3;
            try { 'x'.search(other); } catch (e) { console.log(e === error, reads, other.lastIndex); }
        """)

    def test_no_replace_hook_uses_string_conversion(self):
        self.compare("""
            const events = [];
            const search = { toString() { events.push("search"); return "5"; } };
            const text = { toString() { events.push("text"); return 0; } };
            console.log("555".replace(search, text), events.join());
            console.log("555".replaceAll(search, 7), "555".replace(search, () => 42));
            const invalid = { toString() { return /5/; } };
            try { String.prototype.replace.call(new Number(555), invalid, 1); }
            catch (e) { console.log(e.name); }
        """)

    def test_uncaught_failure_propagates(self):
        body = 'const r = /a/g; Object.freeze(r); r.exec("a"); console.log("unreachable");'
        for engine in ("node", ROOT / "bloodjs"):
            proc = subprocess.run([engine, "-e", body], text=True, capture_output=True, timeout=5)
            self.assertNotEqual(proc.returncode, 0, proc)
            self.assertNotIn("unreachable", proc.stdout)
            self.assertIn("TypeError", proc.stderr)
