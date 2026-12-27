"""Aliased and type-only re-exports and graph pruning in BloodJS."""

import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class TypeReexports(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def run_case(self, entry="case.test.ts", *, passed=1, failed=0):
        for binary, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary, entry=entry):
                proc = subprocess.run(
                    [ROOT / binary, flag, "--json", "--serial", entry],
                    cwd=self.root,
                    env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(proc.returncode, int(failed > 0), proc)
                data = json.loads(proc.stdout)
                self.assertEqual(
                    (data["engine"], data["passed"], data["failed"]),
                    ("bloodjs", passed, failed),
                    data,
                )

    def test_aliased_reexports_with_inline_type_specifiers(self):
        self.write(
            "origin.ts",
            """
            export class BaseValue {
                constructor(public readonly label: string) {}
            }
            export type BaseShape = { label: string };
            export type OtherShape = { count: number };
            export const factor = 2;
            """,
        )
        self.write(
            "reexport_after.ts",
            "export { BaseValue as Value, type BaseShape } from './origin';\n",
        )
        self.write(
            "reexport_before.ts",
            "export { type BaseShape, BaseValue as Value } from './origin';\n",
        )
        self.write(
            "reexport_aliased_type.ts",
            "export { factor as scale, type BaseShape as RenamedShape } from './origin';\n",
        )
        self.write(
            "chain.ts",
            "export * from './reexport_after';\nexport { scale } from './reexport_aliased_type';\n",
        )
        self.write(
            "case.test.ts",
            """
            import { expect, test } from "vitest";
            import { Value as ValueAfter } from "./reexport_after";
            import { Value as ValueBefore } from "./reexport_before";
            import { scale } from "./reexport_aliased_type";
            import { Value as ValueChain, scale as scaleChain } from "./chain";
            test("aliased re-exports preserve live class and value bindings", () => {
                expect(new ValueAfter("a").label).toBe("a");
                expect(new ValueBefore("b").label).toBe("b");
                expect(new ValueChain("c").label).toBe("c");
                expect(scale).toBe(2);
                expect(scaleChain).toBe(2);
            });
            """,
        )
        self.run_case(passed=1, failed=0)
        # Failure and repair control.
        self.write(
            "origin.ts",
            """
            export class BaseValue {
                constructor(public readonly label: string) {}
            }
            export type BaseShape = { label: string };
            export type OtherShape = { count: number };
            export const factor = 3;
            """,
        )
        self.run_case(passed=0, failed=1)
        self.write(
            "origin.ts",
            """
            export class BaseValue {
                constructor(public readonly label: string) {}
            }
            export type BaseShape = { label: string };
            export type OtherShape = { count: number };
            export const factor = 2;
            """,
        )
        self.run_case(passed=1, failed=0)

    def test_type_only_imports_and_reexports_are_pruned(self):
        # Missing or invalid target modules must not be loaded when only referenced by type clauses.
        self.write(
            "types_only.ts",
            """
            import type { MissingA } from "./does-not-exist-a";
            import { type MissingB, type MissingC } from "./does-not-exist-b";
            export type { MissingD } from "./does-not-exist-c";
            export { type MissingE } from "./does-not-exist-d";
            export type { MissingF as RenamedF } from "./does-not-exist-e";
            export { type MissingG as RenamedG } from "./does-not-exist-f";
            export type Combined = MissingA | MissingB | MissingC | MissingD | MissingE | RenamedF | RenamedG;
            export const ok = 42;
            """,
        )
        self.write(
            "case.test.ts",
            """
            import { expect, test } from "vitest";
            import { ok, type Combined } from "./types_only";
            test("type-only edges never load target modules", () => {
                const value: Combined | number = ok;
                expect(value).toBe(42);
            });
            """,
        )
        self.run_case(passed=1, failed=0)

    def test_lazy_missing_mock_exports_fail_only_when_read(self):
        self.write(
            "logger.ts",
            """
            export class RealLogger {
                constructor(public readonly name: string) {}
            }
            export const getLogger = () => "real";
            """,
        )
        self.write(
            "barrel.ts",
            """
            import { RealLogger, getLogger } from "./logger";
            export function useLogger() { return getLogger(); }
            export function makeReal() { return new RealLogger("lazy"); }
            export { RealLogger } from "./logger";
            """,
        )
        self.write(
            "case.test.ts",
            """
            import { expect, test, vi } from "vitest";
            vi.mock("./logger", () => ({ getLogger: () => "mocked" }));
            import { useLogger, makeReal, RealLogger } from "./barrel";
            test("unused missing mock export does not fail linking", () => {
                expect(useLogger()).toBe("mocked");
            });
            """,
        )
        self.run_case(passed=1, failed=0)
        # Reading the missing mock export directly or through a barrel re-export fails.
        self.write(
            "case.test.ts",
            """
            import { expect, test, vi } from "vitest";
            vi.mock("./logger", () => ({ getLogger: () => "mocked" }));
            import { useLogger, makeReal, RealLogger } from "./barrel";
            test("reading missing mock export via helper fails", () => {
                expect(useLogger()).toBe("mocked");
                expect(() => makeReal()).not.toThrow();
            });
            test("reading re-exported missing mock export fails", () => {
                expect(RealLogger).toBeUndefined();
            });
            """,
        )
        for binary, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = subprocess.run(
                    [ROOT / binary, flag, "--json", "--serial", "case.test.ts"],
                    cwd=self.root,
                    env={"PATH": "", "HOME": str(self.root), "BLOODTEST_NO_CACHE": "1"},
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertEqual(proc.returncode, 1, proc)
                data = json.loads(proc.stdout)
                self.assertEqual((data["passed"], data["failed"]), (0, 2), data)
                for error in data["errors"]:
                    self.assertIn("does not export 'RealLogger'", error)


if __name__ == "__main__":
    unittest.main()
