"""Tests for hoisted vi.mock lexical scope and virtual bare-specifier mocks."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BLOODJS = ROOT / "bloodjs"
BLOODTEST = ROOT / "bloodtest"
NODE = shutil.which("node")
ENV = {"PATH": "", "HOME": str(ROOT)}


def run_json(cmd: list[str], cwd: Path) -> tuple[subprocess.CompletedProcess, dict]:
    env = dict(ENV)
    env["HOME"] = str(cwd)
    proc = subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    return proc, json.loads(proc.stdout)


def run_node(code: str, cwd: Path, filename: str = "check.mjs") -> str:
    (cwd / filename).write_text(code)
    proc = subprocess.run(
        [NODE, filename],
        cwd=cwd,
        env={"PATH": "", "HOME": str(cwd)},
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(f"node failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}")
    return proc.stdout.strip()


class DynamicImportHoistTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, content: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def run_both(self, entry: str, expected: tuple[int, int, int]) -> tuple[dict, dict]:
        passed, failed, skipped = expected
        results = []
        for tool in ([str(BLOODJS), "--test"], [str(BLOODTEST), "--blood"]):
            proc, data = run_json([*tool, "--serial", "--json", entry], self.root)
            self.assertEqual(proc.returncode, 0 if failed == 0 else 1, (tool, proc.stdout, proc.stderr))
            self.assertEqual(
                (data["passed"], data["failed"], data["skipped"]),
                (passed, failed, skipped),
                (tool, data),
            )
            results.append(data)
        return results[0], results[1]

    def test_hoisted_mock_factory_sees_top_level_const_mocks_in_closures(self):
        self.write(
            "adapter.ts",
            """
            import { createClient } from 'some-storage-pkg';
            export class Adapter {
              async fetchFiles(bucket: string) {
                const client = createClient('url', 'key');
                const bucketRef = client.storage.from(bucket);
                const signed = await bucketRef.createSignedUrl('a.png', 60);
                const listed = await bucketRef.list('folder');
                return { signed, listed };
              }
            }
            """,
        )
        self.write(
            "adapter.test.ts",
            """
            import { describe, expect, test, vi } from 'vitest';
            import { Adapter } from './adapter.ts';

            const createSignedUrl = vi.fn();
            const list = vi.fn();

            vi.mock('some-storage-pkg', () => ({
              createClient: () => ({
                storage: {
                  from: () => ({ createSignedUrl, list }),
                },
              }),
            }));

            describe('Adapter', () => {
              test('calls hoisted top-level vi.fn() mocks from factory closure', async () => {
                createSignedUrl.mockResolvedValue({ data: { signedUrl: 'https://example.invalid/a' } });
                list.mockResolvedValue({ data: [{ name: 'a.png' }] });
                const adapter = new Adapter();
                const out = await adapter.fetchFiles('uploads');
                expect(createSignedUrl).toHaveBeenCalledWith('a.png', 60);
                expect(list).toHaveBeenCalledWith('folder');
                expect(out).toEqual({
                  signed: { data: { signedUrl: 'https://example.invalid/a' } },
                  listed: { data: [{ name: 'a.png' }] },
                });
              });

              test('top-level const remains immutable', () => {
                let threw = false;
                try {
                  (createSignedUrl as any) = () => {};
                } catch {
                  threw = true;
                }
                expect(threw).toBe(true);
              });
            });
            """,
        )
        self.run_both("adapter.test.ts", (2, 0, 0))

    def test_hoisted_mock_factory_live_let_and_shadowing_matches_node(self):
        self.write(
            "counter.ts",
            """
            export const inc = () => 0;
            export const dec = () => 0;
            export const get = () => 0;
            export const add = (n: number) => n;
            export const ensure = (v: number) => v;
            export const pick = (a: number, b: number) => a + b;
            """,
        )
        self.write(
            "live.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { inc, dec, get, add, ensure, pick } from './counter.ts';

            let count = 10;
            vi.mock('./counter.ts', () => ({
              inc: () => ++count,
              dec: () => count--,
              get: () => count,
              add: (n: number) => {
                count += n;
                return count;
              },
              ensure: (v: number) => {
                let count = 999;
                return count + v;
              },
              pick: (a: number, b: number) => {
                try {
                  throw a;
                } catch (count) {
                  return Number(count) + b;
                }
              },
            }));

            test('shared live let matches JS semantics', () => {
              const out: number[] = [];
              out.push(get());
              out.push(inc());
              out.push(count);
              out.push(dec());
              out.push(count);
              out.push(add(5));
              count = 2;
              out.push(get());
              count += 3;
              out.push(get());
              count++;
              out.push(get());
              out.push(ensure(1));
              out.push(pick(4, 6));
              for (let count = 0; count < 2; count++) {
                out.push(count);
              }
              out.push(get());
              expect(out).toEqual([10, 11, 11, 11, 10, 15, 2, 5, 6, 1000, 10, 0, 1, 6]);
            });
            """,
        )
        if NODE:
            node_out = run_node(
                """
                let count = 10;
                const inc = () => ++count;
                const dec = () => count--;
                const get = () => count;
                const add = (n) => { count += n; return count; };
                const ensure = (v) => { let count = 999; return count + v; };
                const pick = (a, b) => { try { throw a; } catch (count) { return Number(count) + b; } };
                const out = [];
                out.push(get(), inc(), count, dec(), count, add(5));
                count = 2; out.push(get());
                count += 3; out.push(get());
                count++; out.push(get());
                out.push(ensure(1), pick(4, 6));
                for (let count = 0; count < 2; count++) out.push(count);
                out.push(get());
                console.log(JSON.stringify(out));
                """,
                self.root,
            )
            self.assertEqual(json.loads(node_out), [10, 11, 11, 11, 10, 15, 2, 5, 6, 1000, 10, 0, 1, 6])
        self.run_both("live.test.ts", (1, 0, 0))

    def test_hoisted_mock_factory_tdz_on_eager_const_and_let_reads(self):
        self.write("dep.ts", "export const x = 1;")
        for decl in ("const eager = vi.fn();", "let eager = 42;", "const eager = 42;"):
            with self.subTest(decl=decl):
                self.write(
                    "tdz.test.ts",
                    f"""
                    import {{ expect, test, vi }} from 'vitest';
                    import {{ x }} from './dep.ts';
                    {decl}
                    vi.mock('./dep.ts', () => ({{ x: eager }}));
                    test('never', () => expect(x).toBeDefined());
                    """,
                )
                r1, r2 = self.run_both("tdz.test.ts", (0, 1, 0))
                self.assertIn("before initialization", r1["errors"][0])
                self.assertIn("before initialization", r2["errors"][0])

    def test_hoisted_mock_factory_var_has_no_tdz(self):
        self.write("dep.ts", "export const initial = 1; export const later = () => 0;")
        self.write(
            "var_hoist.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { initial, later } from './dep.ts';
            var shared = 'ready';
            vi.mock('./dep.ts', () => ({
              initial: shared,
              later: () => shared,
            }));
            test('var starts undefined then updates', () => {
              expect(initial).toBeUndefined();
              expect(later()).toBe('ready');
              shared = 'updated';
              expect(later()).toBe('updated');
            });
            """,
        )
        self.run_both("var_hoist.test.ts", (1, 0, 0))

    def test_hoisted_mock_factory_destructured_and_class_declarations(self):
        self.write("dep.ts", "export const read = () => ''; export const make = () => null;")
        self.write(
            "destruct.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { read, make } from './dep.ts';

            const { mockRead } = { mockRead: vi.fn(() => 'hello') };
            let { tag } = { tag: 'v1' };
            class CustomToken {
              label: string;
              constructor(label: string) {
                this.label = label;
              }
            }

            vi.mock('./dep.ts', () => ({
              read: () => `${mockRead()}:${tag}`,
              make: () => new CustomToken(tag),
            }));

            test('destructured const/let and class work in factory closures', () => {
              expect(read()).toBe('hello:v1');
              expect(mockRead).toHaveBeenCalledTimes(1);
              tag = 'v2';
              expect(read()).toBe('hello:v2');
              const tok = make() as any;
              expect(tok.label).toBe('v2');
              expect(tok instanceof CustomToken).toBe(true);
            });
            """,
        )
        self.run_both("destruct.test.ts", (1, 0, 0))

    def test_hoisted_mock_factory_logical_assignment_and_helper_fn(self):
        self.write("dep.ts", "export const read = () => ''; export const set = (v: any) => v;")
        self.write(
            "helper.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { read, set } from './dep.ts';

            const fnMock = vi.fn(() => 'from-fn');
            let cached: any = undefined;
            function readHelper() {
              return `${fnMock()}:${cached}`;
            }

            vi.mock('./dep.ts', () => ({
              read: () => readHelper(),
              set: (v: any) => {
                cached ??= v;
                return cached;
              },
            }));

            test('helper fn and nullish assign share hoisted slots', () => {
              expect(read()).toBe('from-fn:undefined');
              expect(set('first')).toBe('first');
              expect(set('second')).toBe('first');
              expect(read()).toBe('from-fn:first');
              cached ||= 'fallback';
              expect(cached).toBe('first');
              cached = '';
              cached ||= 'filled';
              expect(cached).toBe('filled');
            });
            """,
        )
        self.run_both("helper.test.ts", (1, 0, 0))

    def test_virtual_bare_package_mock_static_transitive_and_dynamic(self):
        self.write(
            "service.ts",
            """
            import { appConfig } from '@config/app-server';
            export function getEndpoint() {
              return appConfig.endpoint;
            }
            """,
        )
        self.write(
            "virtual.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { appConfig } from '@config/app-server';
            import * as ns from '@config/app-server';
            import { getEndpoint } from './service.ts';

            const endpoint = 'https://virtual.example.invalid';
            vi.mock('@config/app-server', () => ({
              appConfig: { endpoint: 'https://virtual.example.invalid', getLabel: () => endpoint },
            }));

            test('virtual mock resolves direct, transitive, and dynamic imports', async () => {
              expect(appConfig.endpoint).toBe(endpoint);
              expect(appConfig.getLabel()).toBe(endpoint);
              expect(getEndpoint()).toBe(endpoint);
              const dyn = await import('@config/app-server');
              expect(dyn).toBe(ns);
              expect(dyn.appConfig.endpoint).toBe(endpoint);
            });
            """,
        )
        self.run_both("virtual.test.ts", (1, 0, 0))

    def test_virtual_mock_rejects_spy_original_relative_missing_and_propagates_failure(self):
        cases = [
            (
                "spy on unresolvable",
                "import { a } from '@missing/pkg';\nvi.mock('@missing/pkg', { spy: true });\ntest('x', () => expect(a).toBe(1));",
            ),
            (
                "importOriginal on unresolvable",
                "import { a } from '@missing/pkg';\nvi.mock('@missing/pkg', async (importOriginal) => ({ ...(await importOriginal()), a: 1 }));\ntest('x', () => expect(a).toBe(1));",
            ),
            (
                "missing relative mock",
                "import { a } from './no-such-file.ts';\nvi.mock('./no-such-file.ts', () => ({ a: 1 }));\ntest('x', () => expect(a).toBe(1));",
            ),
            (
                "unmocked missing bare pkg",
                "import { a } from '@unmocked/pkg';\ntest('x', () => expect(a).toBe(1));",
            ),
        ]
        for label, body in cases:
            with self.subTest(label=label):
                self.write("bad.test.ts", 'import { expect, test, vi } from "vitest";\n' + body)
                self.run_both("bad.test.ts", (0, 1, 0))

        # Intentional assertion failure must propagate cleanly.
        self.write(
            "fail_assert.test.ts",
            """
            import { expect, test, vi } from 'vitest';
            import { val } from '@virtual/fail-check';
            const expected = 'actual';
            vi.mock('@virtual/fail-check', () => ({ val: () => expected }));
            test('intentional mismatch', () => {
              expect(val()).toBe('wrong');
            });
            """,
        )
        r1, r2 = self.run_both("fail_assert.test.ts", (0, 1, 0))
        self.assertIn("actual", r1["errors"][0])
        self.assertIn("wrong", r1["errors"][0])
        self.assertIn("actual", r2["errors"][0])
        self.assertIn("wrong", r2["errors"][0])


if __name__ == "__main__":
    unittest.main()
