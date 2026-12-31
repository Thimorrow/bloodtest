"""Bun tests whose modules suspend while they load, and JSX in .js files."""

import json
import subprocess
import unittest

if __package__:
    from . import test_bloodjs_bun
else:
    import test_bloodjs_bun

ROOT = test_bloodjs_bun.ROOT


class BunModules(unittest.TestCase):
    def setUp(self):
        test_bloodjs_bun.BloodBunMocks.setUp(self)

    def write(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def run_test(self, files, passed, failed=0, entry="a.test.js"):
        self.write({"package.json": '{"type": "module", "scripts": {"test": "bun test"}}', **files})
        for command in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            proc = subprocess.run([ROOT / command[0], command[1], "--framework", "bun", "--json", self.root / entry]
                                  if command[0] == "bloodtest" else [ROOT / command[0], command[1], "--json", self.root / entry],
                                  cwd=self.root, env=self.env, text=True, capture_output=True, timeout=20, check=False)
            data = json.loads(proc.stdout or "{}")
            self.assertEqual((data.get("engine"), data.get("passed"), data.get("failed"), proc.returncode),
                             ("bloodjs", passed, failed, int(failed > 0)), proc.stdout + proc.stderr)
        return data

    ORDER = {
        "log.js": "export const log = [];",
        "slow.js": 'import { log } from "./log.js"; log.push("slow 1"); await null; await null; log.push("slow 2"); export const slow = 1;',
        "quick.mjs": 'import { log } from "./log.js"; log.push("quick 1"); await null; log.push("quick 2"); export let quick = 1; export const inc = () => quick++;',
        "plain.ts": 'import { log } from "./log.js"; log.push("plain"); export const plain: number = 3;',
        "user.js": 'import { log } from "./log.js"; import { slow } from "./slow.js"; log.push("user " + slow); export const user = slow + 1;',
    }

    def test_static_imports_wait_and_siblings_overlap(self):
        # The order is the one Node prints for the same files.
        self.run_test({**self.ORDER, "a.test.js": """
            import { expect, test } from "bun:test";
            import { log } from "./log.js";
            import { user } from "./user.js";
            import { quick, inc } from "./quick.mjs";
            import { plain } from "./plain.ts";
            log.push("entry");
            const seen = await Promise.resolve(user + quick + plain);
            test("order", () => {
                expect(log).toEqual(["slow 1", "quick 1", "plain", "quick 2", "slow 2", "user 1", "entry"]);
                expect(seen).toBe(6);
                inc();
                expect(quick).toBe(2);
            });
        """}, 1)

    def test_dynamic_imports_share_one_evaluation(self):
        self.run_test({**self.ORDER, "bad.js": 'await null; throw new Error("late " + 1);', "onbad.js": 'import "./bad.js"; globalThis.reached = true;',
                       "helper.js": """
            export const load = () => import("./user.js");
            export const fail = () => import("./onbad.js");
        """, "a.test.js": """
            import { expect, test } from "bun:test";
            import { log } from "./log.js";
            import { load, fail } from "./helper.js";
            test("load", async () => {
                const first = load();
                log.push("asked");
                const second = load();
                const [a, b] = await Promise.all([first, second]);
                expect(a).toBe(b);
                expect(a.user).toBe(2);
                expect(log).toEqual(["asked", "slow 1", "slow 2", "user 1"]);
                expect(await load()).toBe(a);
            });
            test("errors", async () => {
                const reasons = [];
                for (let i = 0; i < 2; i++) await fail().catch(e => reasons.push(e));
                expect(reasons[0].message).toBe("late 1");
                expect(reasons[1]).toBe(reasons[0]);
                expect(globalThis.reached).toBeUndefined();
            });
        """}, 2)

    def test_failures_stop_the_file(self):
        for body, message in (('await null; throw new Error("broken setup");', "broken setup"),
                              ("await new Promise(() => {});", "did not settle")):
            with self.subTest(body=body):
                data = self.run_test({"dep.js": body, "a.test.js": """
                    import { expect, test } from "bun:test";
                    import "./dep.js";
                    test("never", () => expect(1).toBe(1));
                """}, 0, 1)
                self.assertIn(message, data["errors"][0])

    def test_require_of_an_asynchronous_module_throws(self):
        self.run_test({
            "node_modules/late/package.json": '{"type": "module", "main": "index.js"}',
            "node_modules/late/index.js": "export const x = await 1;",
            "node_modules/old/package.json": '{"main": "index.js"}',
            "node_modules/old/index.js": 'exports.load = () => require("late");',
            "ask.js": 'export const ask = () => import("late");',
            "a.test.js": """
                import { expect, test } from "bun:test";
                import { ask } from "./ask.js";
                import { load } from "old";
                test("require", async () => {
                    expect(load).toThrow("async module");
                    expect((await ask()).x).toBe(1);
                    expect(load().x).toBe(1);
                });
            """}, 1)

    def test_javascript_files_hold_jsx(self):
        react = {"node_modules/react/package.json": '{"main": "index.js"}',
                 "node_modules/react/index.js": "exports.createElement = (type, props, ...children) => ({ type, props, children });"}
        self.run_test({**react, "card.js": """
            import React from "react";
            export const Card = ({ n }) => <b title="a/b">{n < 3 ? "it's" : /x/.test("x")}</b>;
        """, "a.test.js": """
            import { expect, test } from "bun:test";
            import React from "react";
            import { Card } from "./card.js";
            const wait = await Promise.resolve(2);
            test("jsx", () => {
                expect((<Card n={wait}>/ text</Card>).children).toEqual(["/ text"]);
                expect(Card({ n: 1 }).children).toEqual(["it's"]);
                expect(Card({ n: 5 }).children).toEqual([true]);
            });
        """}, 1)
        data = self.run_test({**react, "a.test.js": 'import { test } from "bun:test";\nimport React from "react";\n\nconst x = <a></b>;\ntest("x", () => {});'}, 0, 1)
        self.assertIn("a.test.js:4", data["errors"][0])


if __name__ == "__main__":
    unittest.main()
