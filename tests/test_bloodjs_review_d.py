"""Findings of the last review round before the merge."""
import json
import subprocess
import unittest

from test_bloodjs_review_c import NODE, RUNNER, Runner

VITEST = json.dumps({"type": "module", "devDependencies": {"vitest": "4.0.0"}})


class Streams(Runner):
    def test_the_end_of_an_iterator_follows_auto_destroy(self):
        self.script("""
            import { Duplex, Readable } from "node:stream";
            const make = (chunk, options) => new Duplex({ read() { this.push(chunk); }, write(c, e, done) { done(); }, ...options });
            const open = make(null, { autoDestroy: false });
            for await (const _ of open);
            console.log(open.destroyed, await new Promise(done => open.write("x", error => done(error ?? "written"))));
            const left = make("a", { autoDestroy: false });
            for await (const _ of left) break;
            const usual = Readable.from(["a"]);
            for await (const _ of usual);
            console.log(left.destroyed, usual.destroyed);
        """, ["false written", "true true"])

    def test_a_pipeline_reports_an_earlier_error_of_its_source(self):
        self.script("""
            import { Readable, Writable } from "node:stream"; import { pipeline } from "node:stream/promises";
            const run = async error => {
                const source = new Readable({ read() { this.push(null); }, destroy(_, done) { done(error); } });
                source.on("error", () => {}); source.resume();
                await new Promise(done => source.on("close", done));
                return pipeline(source, new Writable({ write(c, e, done) { done(); } })).then(() => "done", e => e.message);
            };
            console.log(await run(null), await run(new Error("cleanup")));
        """, ["done cleanup"])

    def test_an_abort_while_fetch_reads_its_body(self):
        self.write({"a.test.mjs": """
            import test from "node:test"; import assert from "node:assert"; import http from "node:http";
            test("abort", async () => {
                let requests = 0;
                const server = http.createServer((request, response) => { requests++; response.end(); });
                await new Promise(done => server.listen(0, "127.0.0.1", done));
                const send = (body, signal) => fetch(`http://127.0.0.1:${server.address().port}/`, { method: "POST", body, duplex: "half", signal }).then(r => r.status, e => e.message);
                const stop = new AbortController(), wait = () => new Promise(done => setTimeout(done, 10));
                const slow = new ReadableStream({ async pull(sink) { await wait(); stop.abort(new Error("stopped")); await wait(); sink.close(); } });
                const never = new AbortController(); setTimeout(() => never.abort(new Error("gave up")), 10);
                assert.deepEqual([await send(slow, stop.signal), await send(new ReadableStream({}), never.signal), requests], ["stopped", "gave up", 0]);
                assert.deepEqual([await send("x", new AbortController().signal), requests], [200, 1]);
                await new Promise(done => server.close(done));
            });
        """})
        if NODE:
            proc = self.run_in(NODE, "--test", "a.test.mjs")
            self.assertEqual(proc.returncode, 0, proc.stdout)
        data = self.report("a.test.mjs")
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_wide_views_are_the_input_of_a_process(self):
        self.script("""
            import { execFileSync } from "node:child_process";
            const cat = input => execFileSync("/bin/cat", { input }).toString();
            console.log(cat(new Uint16Array([0x4241, 0x4443])), cat(new DataView(new TextEncoder().encode("xyz").buffer, 1)));
        """, ["ABCD yz"])


class Values(Runner):
    def test_a_replacer_and_a_proxy_get_the_value_itself(self):
        self.script("""
            const a = Object.assign(new Uint8Array([1]), { tag: 1 });
            console.log(JSON.stringify(a, (_, value) => value === a ? "same" : "different"), JSON.stringify(a), JSON.stringify([a], (_, value) => value));
            const query = new URL("https://a/b?q=1").searchParams;
            console.log(typeof new Proxy(query, {}), new Proxy(query, { get: (target, key) => target.get(key) }).q);
            const url = new URL("https://a/b?q=1#h"), proxy = new Proxy(url.searchParams, {});
            console.log(Object.getOwnPropertyDescriptor(proxy, "href"), delete proxy.href, "href" in proxy, url.href, url.searchParams.get("q"));
        """, ['"same" {"0":1,"tag":1} [{"0":1,"tag":1}]', "object 1", "undefined true false https://a/b?q=1#h 1"])

    def test_the_type_of_a_slice_in_bun(self):
        self.bun("""
            test("type", () => {
                const text = Bun.file("a.txt").slice(0, undefined, "text/x");
                expect([text, text.slice(0, undefined, ""), text.slice(0), text.slice(0).slice(1)].map(part => part.type)).toEqual(["text/x", "", "", ""]);
                const plain = Bun.file("a.txt");
                expect([plain.slice(0), plain.slice(0, 2, ""), plain.slice(0).slice(1)].map(part => part.type)).toEqual([plain.type, plain.type, plain.type]);
            });
        """, {"a.txt": "abc"})


class Matchers(Runner):
    def test_custom_matchers_get_the_value_itself(self):
        self.write({"a.test.js": """
            import { test, expect } from "vitest";
            const seen = [];
            expect.extend({ is: (received, wanted) => { seen.push(received); return { pass: received === wanted, message: () => "" }; } });
            test("identity", () => {
                const plain = {}, read = { get a() { return 1; }, b: { c: 1 } }, proxy = new Proxy({ d: 1 }, {});
                for (const value of [plain, read, proxy]) {
                    expect({ x: value }).toMatchObject({ x: expect.is(value) });
                    expect({ x: value, get y() { return 2; } }).toEqual({ x: expect.is(value), y: 2 });
                    expect([[value]]).toEqual([[expect.is(value)]]);
                    expect({ x: value }).not.toMatchObject({ x: expect.is({}) });
                }
                expect(seen.every(value => [plain, read, proxy].includes(value))).toBe(true);
            });
        """, "package.json": VITEST})
        data = self.report("a.test.js")
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_a_getter_that_asserts_keeps_the_original_values(self):
        self.write({"a.test.js": """
            import { test, expect } from "vitest";
            expect.extend({ is: (received, wanted) => ({ pass: received === wanted, message: () => "" }) });
            const nested = () => { let reads = 0; return { get a() { return ++reads; } }; };
            test("nested", () => {
                const original = { b: 1 }, inner = nested();
                const value = {
                    get first() { return 1; }, x: original,
                    get last() { expect(1).toBe(1); expect(nested()).toEqual({ a: expect.is(1) }); expect(inner).toEqual({ a: 1 }); return 2; },
                    inner,
                };
                expect(value).toEqual({ first: 1, x: expect.is(original), last: 2, inner: { a: 2 } });
                expect(() => expect(value).toEqual({ first: 1, x: expect.is({}), last: 2, inner: expect.anything() })).toThrow();
            });
        """, "package.json": VITEST})
        data = self.report("a.test.js")
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_strict_equality_of_a_buffer(self):
        self.write({"a.test.js": """
            import { test, expect } from "vitest";
            test("buffer", () => {
                const buffer = Buffer.from([1]);
                expect(buffer).toStrictEqual(expect.anything());
                expect({ a: buffer }).toStrictEqual({ a: expect.anything() });
                expect(buffer).not.toStrictEqual(new Uint8Array([1]));
                expect(new Uint8Array([1])).not.toStrictEqual(buffer);
                expect(buffer).not.toStrictEqual({});
                expect(buffer).toStrictEqual(Buffer.from([1]));
            });
        """, "package.json": VITEST})
        data = self.report("a.test.js")
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)


class Projects(Runner):
    def test_a_late_failure_of_the_global_teardown_counts(self):
        self.write({"package.json": json.dumps({"devDependencies": {"jest": "30.0.0"}, "jest": {"globalTeardown": "./down.js"}}),
                    "a.test.js": 'test("x", () => {});', "down.js": 'module.exports = () => { setTimeout(() => { throw new Error("late"); }, 0); };'})
        data = self.report()
        self.assertEqual((data["passed"], data["failed"]), (1, 1), data)
        self.assertIn("late", data["errors"][0])
        # Jest only complains about what stays open.
        self.write({"down.js": "module.exports = () => { setInterval(() => {}, 1000); };"})
        data = self.report()
        self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_a_condition_on_an_import_of_the_configuration(self):
        self.write({"package.json": VITEST, "node_modules/shared-config/package.json": '{"name":"shared-config","type":"module","main":"i.js"}',
                    "node_modules/shared-config/i.js": "export const enabled = false; export const check = () => false;",
                    "node_modules/broken-config/package.json": '{"name":"broken-config","type":"module","main":"i.js"}', "node_modules/broken-config/i.js": "throw new Error('broken');",
                    "a.test.js": 'import {test, expect} from "vitest"; test("x", () => expect(typeof globalThis.describe).toBe("undefined"));'})
        for config in ("import { enabled } from 'shared-config'; export default { test: { globals: !!enabled } };",
                       "import { check } from 'shared-config'; export default { test: { globals: check() ? true : false } };",
                       "import extra from 'broken-config'; export default { plugins: [false && extra()] };",
                       "import extra from 'broken-config'; export default { css: { plugins: [extra()] } };"):
            with self.subTest(config=config):
                self.write({"vitest.config.mjs": config})
                data = self.report()
                self.assertEqual((data["passed"], data["failed"]), (1, 0), data)

    def test_an_empty_selection_keeps_configuration_problems(self):
        self.write({"package.json": json.dumps({"devDependencies": {"jest": "30.0.0"}, "jest": {"automock": True}}), "a.test.js": 'test("x", () => {});'})
        for command in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "x"]):
            subprocess.run(["git", *command], cwd=self.root, check=True)
        self.env["PATH"] = "/usr/bin:/bin"
        proc = self.run_in(RUNNER, "--blood", "--json", "--changed")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["errors"]), (1, ["Unsupported automock"]))
        self.write({"package.json": json.dumps({"devDependencies": {"jest": "30.0.0"}})})
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "y"], cwd=self.root, check=True)
        proc = self.run_in(RUNNER, "--blood", "--json", "--changed")
        self.assertEqual((proc.returncode, json.loads(proc.stdout)["failed"]), (0, 0), proc.stdout)

    def test_a_dot_beside_a_file_selects_the_whole_folder_in_bun(self):
        self.write({"package.json": '{"scripts":{"test":"bun test ./a.test.js ."}}',
                    **{f"{name}.test.js": f"import {{test, expect}} from 'bun:test'; test('{name}', () => expect('{name}').toBe('a'));" for name in "ab"}})
        data = self.report()
        self.assertEqual((data["passed"], data["failed"]), (1, 1), data)


if __name__ == "__main__":
    unittest.main()
