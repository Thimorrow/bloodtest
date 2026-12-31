"""Custom matchers and snapshot serializers, registered by tests, setup files and configurations."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_bloodjs_project_command import ProjectCase as Base  # noqa: E402

HEADERS = {
    "jest": ("", {"scripts": {"test": "jest"}, "devDependencies": {"jest": "^29.7.0"}, "jest": {}}),
    "vitest": ('import { test, expect } from "vitest";', {"scripts": {"test": "vitest run"}, "devDependencies": {"vitest": "^3.0.0"}}),
    "bun": ('import { test, expect } from "bun:test";', {"scripts": {"test": "bun test"}}),
}
MATCHERS = """
expect.extend({
  toBeWithin(received, low, high) {
    const pass = received >= low && received <= high;
    return { pass, message: () => `${this.isNot}|${this.promise}|${this.utils.printReceived([received])}|${this.utils.matcherHint("toBeWithin")}` };
  },
  async toArrive(received, expected) {
    const value = await received;
    return { pass: this.equals(value, expected), message: () => "late " + value };
  },
  toBeBare(received) { return { pass: received === 1 }; },
  toBeBroken() { return true; },
});
const text = action => { try { action(); } catch (error) { return error.message; } return "passed"; };
"""


class ExpectExtend(Base):
    def suite(self, body, **files):
        for name, (header, manifest) in HEADERS.items():
            with self.subTest(framework=name):
                self.check({"package.json": manifest, "a.test.js": header + MATCHERS + body, **files}, [("a.test.js", "", "case")])

    def test_results_messages_and_modifiers(self):
        self.suite("""
            test("case", async () => {
              expect(2).toBeWithin(1, 3);
              expect(5).not.toBeWithin(1, 3);
              expect(text(() => expect(5).toBeWithin(1, 3))).toBe("false||[5]|expect(received).toBeWithin(expected)");
              expect(text(() => expect(2).not.toBeWithin(1, 3))).toBe("true||[2]|expect(received).toBeWithin(expected)");
              expect(text(() => expect(2).toBeBare())).toBe("No message was specified for this matcher.");
              expect(text(() => expect(2).toBeBroken())).toContain("Unexpected return from a matcher function");
              await expect(Promise.resolve(2)).resolves.toBeWithin(1, 3);
              await expect(Promise.reject(9)).rejects.not.toBeWithin(1, 3);
              let failure;
              try { await expect(Promise.resolve(9)).resolves.toBeWithin(1, 3); } catch (error) { failure = error.message; }
              expect(failure).toBe("false|resolves|[9]|expect(received).toBeWithin(expected)");
              await expect(Promise.resolve({ a: 1 })).toArrive({ a: 1 });
              try { await expect(Promise.resolve(3)).toArrive(4); failure = ""; } catch (error) { failure = error.message; }
              expect(failure).toBe("late 3");
            });
        """)

    def test_asymmetric_use(self):
        self.suite("""
            test("case", () => {
              const near = expect.toBeWithin(1, 3);
              const data = { list: [{ n: 2 }] };
              expect(data).toEqual({ list: [{ n: near }] });
              data.list[0].n = 7;
              expect(data).not.toEqual({ list: [{ n: near }] });
              expect(data).toEqual({ list: [{ n: expect.not.toBeWithin(1, 3) }] });
              expect({ a: 2, b: 0 }).toMatchObject({ a: expect.toBeWithin(1, 3) });
              expect([9, 2]).toContainEqual(near);
              expect({ a: 2 }).toEqual(expect.objectContaining({ a: near }));
            });
        """)

    def test_answers_survive_the_test_that_asked_first(self):
        names = ["first", "second", "third"]
        body = "".join(f"""
            test("{name}", () => {{
              expect({{ a: 2 }}).toEqual({{ a: expect.toBeWithin(1, 3) }});
              expect(text(() => expect({{ a: 9 }}).toEqual({{ a: expect.toBeWithin(1, 3) }}))).not.toBe("passed");
              expect(text(() => expect(9).toBeWithin(1, 3))).toContain("toBeWithin");
              expect(Array.from({{ length: 200 }}, () => ({{}}))).toHaveLength(200);
            }});""" for name in names)
        for name, (header, manifest) in HEADERS.items():
            with self.subTest(framework=name):
                self.check({"package.json": manifest, "a.test.js": header + MATCHERS + body}, [("a.test.js", "", name) for name in names])

    def test_an_override_can_call_a_matcher_of_the_expect_package(self):
        package = {
            "node_modules/expect/package.json": {"name": "expect", "exports": {"./build/matchers": "./build/matchers.js"}},
            "node_modules/expect/build/matchers.js": """
                Object.defineProperty(exports, "__esModule", { value: true });
                exports.default = { toBe(received, expected) { return { pass: Object.is(received, expected), message: () => "strict " + this.isNot }; } };
            """,
            "setup.js": """
                const { toBe } = require("expect/build/matchers").default;
                expect.extend({ toBe(received, expected) { return toBe.call(this, received.trim(), expected); } });
            """,
        }
        self.check({
            "package.json": {**HEADERS["jest"][1], "jest": {"setupFilesAfterEnv": ["<rootDir>/setup.js"]}}, **package,
            "a.test.js": 'test("trims", () => { expect(" a ").toBe("a"); expect(() => expect("b").toBe("a")).toThrow("strict false"); });',
        }, [("a.test.js", "", "trims")])

    def test_an_override_stays_in_its_file(self):
        self.check({
            "package.json": HEADERS["jest"][1],
            "a.test.js": 'expect.extend({ toBe() { return { pass: true }; } }); test("loose", () => { expect(1).toBe(2); });',
            "b.test.js": 'test("strict", () => { expect(() => expect(1).toBe(2)).toThrow(); expect(expect.toBeLoose).toBe(undefined); });',
        }, [("a.test.js", "", "loose"), ("b.test.js", "", "strict")], 1, ["Unsupported builtin property 'toBeLoose'"],
            {("b.test.js", "", "strict"): "failed"})

    def test_invalid_registrations_fail(self):
        self.suite("""
            test("case", () => {
              expect(text(() => expect.extend({ toFail: 1 }))).toBe("expect.extend: `toFail` is not a valid matcher. Must be a function, is \\"number\\"");
              expect(text(() => expect.addSnapshotSerializer({ test: () => true }))).toContain("serialize or print");
            });
        """)


class Assertions(Base):
    def test_missing_and_asymmetric_expectations(self):
        for name in ("jest", "vitest"):
            header, manifest = HEADERS[name]
            with self.subTest(framework=name):
                self.check({"package.json": manifest, "a.test.js": header + """
                    test("case", async () => {
                      await expect(Promise.resolve()).resolves.toEqual();
                      expect(() => expect(1).toBe()).toThrow();
                      const failure = Object.assign(new Error("late"), { context: { codes: new Set(["a"]) } });
                      await expect(Promise.reject(failure)).rejects.toMatchObject(expect.objectContaining({ message: "late", context: { codes: new Set(["a"]) } }));
                      expect(() => expect(failure).toMatchObject(expect.objectContaining({ message: "early" }))).toThrow();
                    });
                """}, [("a.test.js", "", "case")])


class TestContext(Base):
    def test_jest_callbacks_share_this(self):
        self.check({"package.json": HEADERS["jest"][1], "a.test.js": """
            beforeEach(function () { this.log = ["before"]; });
            afterEach(function (done) { expect(this.log).toEqual(["before", "test"]); done(); });
            test("done", function (done) { this.log.push("test"); this.extra = 1; done(); });
            test("plain", async function () { expect(this.extra).toBeUndefined(); this.log.push("test"); });
        """}, [("a.test.js", "", "done"), ("a.test.js", "", "plain")])

    def test_unknown_symbols_of_buffers_are_undefined(self):
        self.check({"package.json": HEADERS["jest"][1], "a.test.js": """
            test("case", () => {
              const bytes = Buffer.from([1]);
              expect(bytes[Symbol.toStringTag]).toBe("Uint8Array");
              expect(bytes[Symbol.for("other")]).toBeUndefined();
              expect([...bytes]).toEqual([1]);
            });
        """}, [("a.test.js", "", "case")])


class Serializers(Base):
    BODY = """
        test("case", () => {
          expect.addSnapshotSerializer({ test: v => typeof v === "string", print: v => v });
          expect("plain").toMatchInlineSnapshot(`plain`);
          expect.addSnapshotSerializer({
            test: v => v && v.box,
            serialize: (v, config, indentation, depth, refs, printer) => "Box " + printer({ in: v.box }, config, indentation, depth, refs),
          });
          expect({ a: { box: [1] } }).toMatchInlineSnapshot(`
            {
              a: Box {
                in: [
                  1,
                ],
              },
            }
          `);
          expect.addSnapshotSerializer({ test: v => v instanceof Set, print: (v, print, indent) => "S(\\n" + indent(print([...v])) + "\\n)" });
          expect(new Set([1])).toMatchInlineSnapshot(`
            S(
              [
                1,
              ]
            )
          `);
          expect.addSnapshotSerializer({ test: v => v === 0, print: () => 5 });
          expect(() => expect(0).toMatchInlineSnapshot(`0`)).toThrow("Plugin must return type");
        });
    """

    def test_serializers_print_nested_values(self):
        for name in ("jest", "vitest"):
            header, manifest = HEADERS[name]
            with self.subTest(framework=name):
                self.check({"package.json": manifest, "a.test.js": header + self.BODY}, [("a.test.js", "", "case")])

    def test_configured_serializers_keep_their_order(self):
        make = "({ test: v => v === 1, print: () => %s })"
        shared = {"one.mjs": "export default " + make % '"one"', "two.mjs": "export default " + make % '"two"'}
        case = 'test("case", () => { expect(1).toMatchInlineSnapshot(`%s`); });'
        self.check({**shared, "package.json": HEADERS["vitest"][1], "a.test.js": HEADERS["vitest"][0] + case % "two",
                    "vitest.config.mjs": 'export default { test: { snapshotSerializers: ["./one.mjs", "./two.mjs"] } };'}, [("a.test.js", "", "case")])
        self.check({"one.js": "module.exports = " + make % '"one"', "two.js": "module.exports = " + make % '"two"', "a.test.js": case % "one",
                    "package.json": {**HEADERS["jest"][1], "jest": {"snapshotSerializers": ["<rootDir>/one.js", "<rootDir>/two.js"]}}}, [("a.test.js", "", "case")])


if __name__ == "__main__":
    unittest.main()
