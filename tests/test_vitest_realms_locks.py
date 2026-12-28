"""What a Vitest file shares with other realms, tabs and accounts. Compared with Vitest 5 on Node 24."""

import unittest

if __package__:
    from .test_vitest_runtime_config import Project
else:
    from test_vitest_runtime_config import Project


class RealmsAndLocks(Project):
    def files(self, text, name="a.test.ts"):
        self.write("vitest.config.ts", "export default {};")
        self.write(name, 'import { expect, it, vi } from "vitest";\n' + text)

    def test_every_matcher_compares_like_vitest(self):
        self.files("""
            import vm from "node:vm";
            class P { constructor(public x: number) {} }
            const foreign = (code: string) => vm.runInNewContext(code);
            it("calls and results", () => {
              const fn = vi.fn((value: unknown) => value);
              fn(new P(1)); fn(foreign("({k: 1})"));
              expect(fn).toHaveBeenCalledWith(new P(1));
              expect(fn).toHaveBeenNthCalledWith(1, {x: 1});
              expect(fn).toHaveBeenLastCalledWith({k: 1});
              expect(fn).toHaveReturnedWith({x: 1});
              expect(fn).not.toHaveBeenCalledWith(new P(2));
              expect(fn).not.toHaveBeenCalledWith({k: 2});
            });
            it("containers", () => {
              const o = foreign("({k: 1})");
              expect([o]).toContainEqual({k: 1});
              expect([o]).not.toContainEqual({k: 2});
              expect([o]).toEqual(expect.arrayContaining([{k: 1}]));
              expect({a: o}).toHaveProperty("a", {k: 1});
              expect(o).not.toStrictEqual({k: 1});
            });
            it("dates and expressions of another realm", () => {
              expect(foreign("new Date(5)")).toEqual(new Date(5));
              expect(foreign("new Date(5)")).not.toEqual(new Date(6));
              expect(foreign("/a/g")).toEqual(/a/g);
              expect(foreign("/a/g")).not.toEqual(/a/i);
              expect(foreign("new Date(5)")).not.toEqual({});
            });
        """)
        self.check(passed=3)

    def test_function_text_runs_in_another_realm(self):
        self.files("""
            import vm from "node:vm";
            function send(base: number) {
              const add = (n: number) => base + n;
              function twice(n: number) { return add(n) * 2; }
              class Box { value = twice(1); }
              return new Box().value;
            }
            it("text", () => {
              expect(vm.runInNewContext(`(${send.toString()})(2)`)).toBe(6);
              expect([send.name, (() => { const add = () => 1; return add.name; })()]).toEqual(["send", "add"]);
            });
        """)
        self.check(passed=1)

    def test_temporary_files_belong_to_the_user(self):
        self.files("""
            import fs from "node:fs";
            import { mkdtemp, open, stat } from "node:fs/promises";
            import { tmpdir } from "node:os";
            import { join } from "node:path";
            it("owner", async () => {
              const dir = await mkdtemp(join(tmpdir(), "owner-"));
              const handle = await open(join(dir, "a"), "wx", 0o600);
              expect((await handle.stat()).uid).toBe(process.getuid!());
              await handle.close();
              expect((await stat(dir)).uid).toBe(process.getuid!());
              fs.symlinkSync(join(dir, "a"), join(dir, "b"));
              expect(fs.lstatSync(join(dir, "b")).uid).toBe(process.getuid!());
            });
        """)
        self.check(passed=1)

    def test_computed_path_to_json(self):
        self.write("node_modules/pkg/package.json", '{"name": "pkg", "version": "1.2.3", "main": "index.js"}')
        self.write("node_modules/pkg/index.js",
                   'const path = require("path"); module.exports = require(path.join(__dirname, "package.json")).version;')
        self.files("""
            import version from "pkg";
            it("version", () => expect(version).toBe("1.2.3"));
        """)
        self.check(passed=1)

    def test_web_locks(self):
        self.files("""
            const locks = navigator.locks;
            const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
            const nameOf = (error: Error) => error.name;
            it("exclusive, shared and ifAvailable", async () => {
              const log: string[] = [];
              const shared = {mode: "shared"} as const;
              await Promise.all([
                locks.request("s", shared, async () => { log.push("a"); await wait(5); log.push("a2"); }),
                locks.request("s", shared, () => { log.push("b"); }),
                locks.request("s", () => { log.push("x"); }),
                locks.request("s", shared, () => { log.push("c"); }),
                locks.request("s", {ifAvailable: true}, (lock) => { log.push(String(lock)); }),
              ]);
              expect(log.filter((entry) => entry !== "null")).toEqual(["a", "b", "a2", "x", "c"]);
              expect(log).toContain("null");
            });
            it("steal, abort and query", async () => {
              const held = locks.request("h", () => new Promise(() => {})).catch(nameOf);
              const next = locks.request("h", () => 5);
              const control = new AbortController();
              const aborted = locks.request("h", {signal: control.signal}, () => 6).catch(nameOf);
              await wait(1);
              const state = await locks.query();
              expect([state.held!.length, state.pending!.length]).toEqual([1, 2]);
              control.abort();
              expect(await aborted).toBe("AbortError");
              expect(await locks.request("h", {steal: true}, () => 7)).toBe(7);
              expect([await held, await next]).toEqual(["AbortError", 5]);
              expect(await locks.query()).toEqual({held: [], pending: []});
            });
            it("errors free the lock", async () => {
              await expect(locks.request("e", async () => { throw Error("boom"); })).rejects.toThrow("boom");
              expect(await locks.request("e", (lock) => [lock!.name, lock!.mode])).toEqual(["e", "exclusive"]);
              await expect(locks.request("-e", () => 1)).rejects.toThrow("hyphen");
              await expect((locks as any).request("e")).rejects.toThrow(TypeError);
            });
        """)
        self.check(passed=3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
