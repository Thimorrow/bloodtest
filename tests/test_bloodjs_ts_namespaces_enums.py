"""Verify TypeScript enum, const enum, namespace, declaration merging, and export declare in BloodJS."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BLOODTEST = ROOT / "bloodtest"
BLOODJS = ROOT / "bloodjs"


class TSNamespacesAndEnums(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, rel, content):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def run_blood(self, *args, status=0):
        proc = subprocess.run(
            [BLOODTEST, "--blood", "--json", *args],
            cwd=self.root,
            env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, status, proc)
        return json.loads(proc.stdout)

    def test_export_namespace_dotted_nested_merging_and_type_only(self):
        self.write("util.ts", """
            export namespace util {
                export type AssertEqual<T, U> = T extends U ? true : false;
                export const joinValues = (arr: any[], sep = " | "): string => arr.join(sep);
                export function assertNever(_x: never): never {
                    throw new Error("unexpected");
                }
                const secret = 40;
                export const answer = secret + 2;
                export namespace nested {
                    export const label = joinValues(["a", "b"], "-");
                }
            }

            export namespace util {
                export const merged = "ok";
            }

            export namespace A.B.C {
                export const depth = 3;
            }

            export namespace TypeOnly {
                export type Id = string;
                export interface Box { value: Id; }
            }

            export function helper(x: number) { return x * 2; }
            export namespace helper {
                export const tag = "fn-ns-merge";
            }

            export declare const AMBIENT: string;
            export declare function ambientFn(x: number): void;
            export declare abstract class Base { abstract run(): void; }
            export declare enum AmbientEnum { X = 1, Y = 2 }
            export declare namespace AmbientNS { export const k: number; }
            export as namespace GlobalUtil;
        """)
        test_file = self.write("util.test.ts", """
            import { test, expect } from "vitest";
            import { util, A, helper, type TypeOnly } from "./util";

            test("exported namespaces, nested, dotted, and merged", () => {
                const _t: TypeOnly.Id = "ok";
                expect(_t).toBe("ok");
                expect(util.joinValues([1, 2, 3])).toBe("1 | 2 | 3");
                expect(util.answer).toBe(42);
                expect(util.nested.label).toBe("a-b");
                expect(util.merged).toBe("ok");
                expect(A.B.C.depth).toBe(3);
                expect(helper(5)).toBe(10);
                expect(helper.tag).toBe("fn-ns-merge");
            });
        """)
        r = self.run_blood(test_file)
        self.assertEqual((r["engine"], r["passed"], r["failed"]), ("bloodjs", 1, 0), r)

        # Also verify standalone bloodjs and hybrid mode run it directly on BloodJS.
        h = subprocess.run(
            [BLOODTEST, "--hybrid", "--json", test_file],
            cwd=self.root,
            env={**os.environ, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(h.returncode, 0, h)
        hr = json.loads(h.stdout)
        self.assertEqual(hr["bloodjs_files"], [str(test_file)], hr)
        self.assertEqual(hr["compiled"], 0, hr)

    def test_export_enum_const_enum_reverse_mapping_and_refs(self):
        self.write("kinds.ts", """
            export enum ZodFirstPartyTypeKind {
                ZodString = "ZodString",
                ZodNumber = "ZodNumber",
                ZodObject = "ZodObject",
            }

            export enum Direction {
                Up,
                Down = 4,
                Left,
                Right = Down + 2,
            }

            export const enum Flags {
                None = 0,
                Read = 1 << 0,
                Write = 1 << 1,
                ReadWrite = Read | Write,
            }

            export namespace Scoped {
                export enum Status {
                    Ok = 200,
                    NotFound = 404,
                }
            }
        """)
        test_file = self.write("kinds.test.ts", """
            import { test, expect } from "vitest";
            import { ZodFirstPartyTypeKind, Direction, Flags, Scoped } from "./kinds";

            test("string enums, numeric auto-increment, reverse mapping, const enum, scoped enum", () => {
                expect(ZodFirstPartyTypeKind.ZodString).toBe("ZodString");
                expect(ZodFirstPartyTypeKind["ZodString"]).toBe("ZodString");
                expect(Direction.Up).toBe(0);
                expect(Direction[0]).toBe("Up");
                expect(Direction.Down).toBe(4);
                expect(Direction.Left).toBe(5);
                expect(Direction[5]).toBe("Left");
                expect(Direction.Right).toBe(6);
                expect(Flags.ReadWrite).toBe(3);
                expect(Flags[3]).toBe("ReadWrite");
                expect(Scoped.Status.Ok).toBe(200);
                expect(Scoped.Status[404]).toBe("NotFound");
            });
        """)
        r = self.run_blood(test_file)
        self.assertEqual((r["engine"], r["passed"], r["failed"]), ("bloodjs", 1, 0), r)

        # Standalone bloodjs --test also passes.
        s = subprocess.run(
            [BLOODJS, "--test", "--json", test_file],
            cwd=self.root,
            env={**os.environ, "PATH": ""},
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(s.returncode, 0, s)
        self.assertEqual(json.loads(s.stdout)["passed"], 1)


if __name__ == "__main__":
    unittest.main()
