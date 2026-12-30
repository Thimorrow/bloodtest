"""mock.module and modules that a Bun test file loads with import()."""

import unittest

if __package__:
    from . import test_bloodjs_bun
else:
    import test_bloodjs_bun

HEADER = 'import { test, expect, mock, beforeAll } from "bun:test";\n'


class LateImports(unittest.TestCase):
    setUp = test_bloodjs_bun.BloodBunMocks.setUp
    check = test_bloodjs_bun.BloodBunMocks.check

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_a_late_module_sees_the_mock(self):
        self.write("shared.ts", "export const seen: string[] = [];")
        self.write("deep.ts", 'import { base } from "absent-package"; export const twice = base * 2;')
        self.write("subject.ts", """
            import fallback, { base, read } from "absent-package";
            import { seen } from "./shared";
            import { twice } from "./deep";
            seen.push("subject");
            export const values = () => [base, read(), fallback, twice];
        """)
        self.check("""
            import { seen } from "./shared";
            mock.module("absent-package", () => { seen.push("factory"); return {base: 4, read: () => 5, default: "d"}; });
            seen.push("before");
            const { values } = await import("./subject");
            const again = import("./subject");
            test("values", async () => {
                expect(values()).toEqual([4, 5, "d", 8]);
                expect(seen).toEqual(["before", "factory", "subject"]);
                expect((await again).values).toBe(values);
                expect((await import("absent-package")).base).toBe(4);
            });
        """, 1, header=HEADER)

    def test_a_factory_can_load_another_module(self):
        self.write("client.ts", "export const build = 'client';")
        self.write("subject.ts", 'import { build } from "library"; export const used = build;')
        self.check("""
            mock.module("library", () => import("./client"));
            let used, build;
            beforeAll(async () => {
                ({ build } = await import("library"));
                ({ used } = await import("./subject"));
            });
            test("same", () => expect([build, used]).toEqual(["client", "client"]));
        """, 1, header=HEADER)

    def test_failures_stay_visible(self):
        self.write("broken.ts", 'throw new TypeError("while loading");')
        self.write("subject.ts", 'import { base } from "absent-package"; export const value = base;')
        report = self.check("""
            test("rejects", async () => { await expect(import("./broken")).rejects.toThrow("while loading"); });
            test.failing("early", async () => { await import("./subject"); });
            test.failing("unused", () => { mock.module("absent-package", () => ({base: 1})); throw new Error("expected"); });
        """, 2, 1, header=HEADER)
        self.assertIn("before mock.module", report["errors"][0])


if __name__ == "__main__":
    unittest.main()
