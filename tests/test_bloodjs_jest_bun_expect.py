"""Jest and Bun matcher parity through both BloodJS entry points."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODULES = {"jest": "@jest/globals", "bun": "bun:test"}
IMPLEMENTATION = """
    export const profile = {
        "user.id": 7, user: {id: 7},
        "roles[0]": "admin", roles: ["admin"],
    };
    export const read = () => Promise.resolve(7);
    export const denied = () => Promise.reject(new TypeError("denied"));
"""
BROKEN = """
    export const profile = {
        "user.id": 7, user: {id: 8},
        "roles[0]": "admin", roles: ["guest"],
    };
    export const read = () => Promise.resolve(8);
    export const denied = () => Promise.reject(new Error("denied"));
"""
CASES = """
    import {profile, read, denied} from "./profile.mjs";
    test("nested", () => expect(profile).toHaveProperty("user.id", 7));
    test("indexed", () => expect(profile).toHaveProperty("roles[0]", "admin"));
    test("literal keys", () => {
        expect(profile).toHaveProperty(["user.id"], 7);
        expect({"user.id": 7}).not.toHaveProperty("user.id");
        expect(profile).toHaveProperty(["roles[0]"], "admin");
    });
    test("membership", () => expect(new Set(profile.roles)).toContain("admin"));
    test("entries", () => expect(new Map([["id", profile.user]])).toContainEqual(["id", {id: 7}]));
    test("iteration", () => {
        expect(new Uint8Array([5, 6])).toContain(6);
        expect("abc").toContain("ab");
        expect("abc").not.toContainEqual("ab");
        expect(new Set([NaN])).not.toContain(NaN);
        expect(new Set([NaN])).toContainEqual(NaN);
        expect([{id: 7}]).not.toContain({id: 7});
        const item = {id: 0};
        function* rows() { yield item; item.id = 7; }
        expect(rows()).toContainEqual({id: 7});
    });
    test("length", () => {
        expect(Object.create({length: 3})).toHaveLength(3);
        expect((a, b) => a + b).toHaveLength(2);
    });
    test("equality", () => {
        const bad = new Date(NaN);
        expect(bad).toStrictEqual(bad);
        expect({d: bad}).not.toEqual({d: new Date(NaN)});
        expect([bad]).not.toContainEqual(new Date(NaN));
        expect({d: bad}).not.toHaveProperty("d", new Date(NaN));
        expect([1, undefined]).toEqual([1]);
        expect([1, undefined]).not.toStrictEqual([1]);
        expect([[1]]).toContainEqual([1, undefined]);
    });
    test("subset", () => {
        const proto = {get name() { return this.first; }};
        const user = Object.create(proto);
        user.first = "Lin";
        expect({users: [user]}).toMatchObject({users: [{name: "Lin"}]});
        expect({id: 7}).toMatchObject({get id() { return 7; }});
        expect({id: 7, get other() { throw Error("unused"); }}).toMatchObject({id: 7});
        expect({}).not.toMatchObject({id: undefined});
    });
    test("factory reuse", async () => {
        let n = 0;
        const assertion = expect(() => Promise.resolve(++n)).resolves;
        await assertion.toBe(1);
        await assertion.toBe(2);
    });
    test("resolved", async () => {
        expect.assertions(2);
        await expect(read).resolves.toBe(7);
        await expect(read()).resolves.not.toBe(8);
    });
    test("rejected", async () => {
        await expect(denied).rejects.toThrow(TypeError);
        await expect(denied()).rejects.toThrow("denied");
    });
    test.skip("disabled", () => { throw new Error("should never run"); });
"""
EXTRA = {
    "jest": """
        test("reason", async () => {
            await expect(Promise.reject("denied")).rejects.not.toThrow("denied");
        });
        test("framework values", () => {
            expect({items: [1, undefined]}).toMatchObject({items: [1]});
            expect({d: new Date(NaN)}).not.toMatchObject({d: new Date(NaN)});
        });
    """,
    "bun": """
        test("reason", async () => {
            await expect(Promise.reject("denied")).rejects.toThrow("denied");
            await expect(Promise.resolve(true)).resolves.toBeTrue();
        });
        test("framework values", () => {
            expect({items: [1, undefined]}).not.toMatchObject({items: [1]});
            expect({length: "3"}).toHaveLength(3);
            expect(new Date(1)).toMatchObject(new Date(2));
            expect({d: new Date(1)}).toMatchObject({d: new Date(2)});
            expect({d: new Date(NaN)}).toMatchObject({d: new Date(NaN)});
            expect([new Date(1)]).toMatchObject([new Date(2)]);
            expect({d: {}}).toMatchObject({d: new Date(2)});
            expect({d: null}).not.toMatchObject({d: new Date(2)});
            expect({d: 2}).not.toMatchObject({d: new Date(2)});
            expect({}).not.toMatchObject({d: new Date(2)});
            expect({d: /a/}).toMatchObject({d: /b/});
            expect({d: new Set([1])}).toMatchObject({d: new Set([2])});
            expect({d: new Map([[1, 2]])}).toMatchObject({d: new Map([[2, 3]])});
            expect(Error("one")).toMatchObject(Error("two"));
            expect(Error("one")).not.toMatchObject({message: "two"});
        });
    """,
}
NAMES = ["nested", "indexed", "literal keys", "membership", "entries", "iteration",
         "length", "equality", "subset", "factory reuse", "resolved", "rejected",
         "disabled", "reason", "framework values"]
FAILURES = {"nested": "toHaveProperty", "indexed": "toHaveProperty", "membership": "toContain",
            "entries": "toContainEqual", "resolved": "toBe", "rejected": "Unexpected rejection"}


class JestBunExpect(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {"PATH": "", "HOME": tmp.name, "XDG_CACHE_HOME": tmp.name, "BLOODTEST_NO_CACHE": "1"}

    def check(self, entry, names, failures, preset=None):
        for binary, flags in (("bloodtest", ["--blood", "--json", "--test-ids"]),
                              ("bloodjs", ["--test", "--vitest-cases"])):
            if preset:
                flags += ["--framework", preset]
            with self.subTest(binary=binary, entry=entry.name, preset=preset, failures=list(failures)):
                proc = subprocess.run([ROOT / binary, *flags, entry], cwd=self.root, env=self.env,
                                      capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, int(bool(failures)), proc)
                data = json.loads(proc.stdout)
                report = data.get("summary", data)
                cases = data["reports"][0]["tests"] if binary == "bloodjs" else data["tests"]
                expected = [([n], "failed" if n in failures else "skipped" if n == "disabled" else "passed")
                            for n in names]
                self.assertEqual([(t["titles"], t["status"]) for t in cases], expected, report)
                skips = names.count("disabled")
                self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                 ["bloodjs", 1, len(names) - len(failures) - skips, len(failures), skips], report)
                self.assertEqual(len(report["errors"]), len(failures))
                for title, matcher in failures.items():
                    self.assertTrue(any(f" > {title}:" in e and matcher in e for e in report["errors"]), report)

    def test_change_and_repair(self):
        for framework, module in MODULES.items():
            entry = self.root / f"{framework}.test.mjs"
            header = f'import {{test, expect}} from "{module}";\n'
            for preset in (None, framework):
                entry.write_text(("" if preset else header) + CASES + EXTRA[framework])
                for source, failures in ((IMPLEMENTATION, {}), (BROKEN, FAILURES), (IMPLEMENTATION, {})):
                    (self.root / "profile.mjs").write_text(source)
                    self.check(entry, NAMES, failures, preset)

    def test_errors_survive_negation_and_iteration(self):
        for framework, module in MODULES.items():
            entry = self.root / f"{framework}.test.mjs"
            entry.write_text(f'import {{test, expect}} from "{module}";\n' + """
                test("late", () => {
                    function* items() { yield 1; throw new Error("iterator tail"); }
                    expect(items()).toContain(1);
                });
                test("invalid", () => expect({}).not.toContain(1));
                test("getter", () => {
                    expect({get n() { throw new Error("read failed"); }}).not.toMatchObject({n: 2});
                });
                test("wrong settlement", async () => {
                    await expect(Promise.reject("bad")).resolves.not.toBe(1);
                });
                test("factory", async () => {
                    await expect(() => { throw Error("sync failure"); }).rejects.toThrow("sync failure");
                });
            """)
            errors = {"late": "iterator tail", "invalid": "requires an iterable",
                      "getter": "read failed", "wrong settlement": "Unexpected promise settlement", "factory": "sync failure"}
            self.check(entry, list(errors), errors)


if __name__ == "__main__":
    unittest.main()
