"""Object literal generator methods and angle-bracket template assertions."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


class ObjectGeneratorsAndTemplateAssertions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")

    def compare_node(self, source, expected, name="entry.mjs"):
        self.write(name, source)
        proc = subprocess.run(
            [ROOT / "bloodrun", name],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc)
        self.assertEqual(proc.stdout, expected)
        if NODE and name.endswith(".mjs"):
            node_proc = subprocess.run(
                [NODE, name],
                cwd=self.root,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(node_proc.returncode, 0, node_proc)
            self.assertEqual(node_proc.stdout, expected)

    def run_vitest(self, source, *, passed=1, failed=0, name="case.test.ts"):
        self.write(name, source)
        for binary, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
            with self.subTest(binary=binary):
                proc = subprocess.run(
                    [ROOT / binary, flag, "--json", "--serial", name],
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

    def test_object_literal_generator_methods(self):
        self.compare_node(
            """
            const key = "dyn";
            const obj = {
                base: 10,
                *seq(n) {
                    for (let i = 0; i < n; i++) {
                        yield this.base + i;
                    }
                },
                *[key]() {
                    yield "first";
                    yield "second";
                },
                *[Symbol.iterator]() {
                    yield this.base;
                    yield this.base + 1;
                },
                *get() {
                    yield "named-get";
                },
            };
            console.log([...obj.seq(3)].join(","));
            console.log([...obj[key]()].join(","));
            const it = obj[Symbol.iterator]();
            console.log(it.next().value, it.next().value, it.next().done);
            console.log([...obj.get()].join(","));
            """,
            "10,11,12\nfirst,second\n10 11 true\nnamed-get\n",
        )
        # Failure and repair control through vitest mode.
        source = """
            import { expect, test } from "vitest";
            const obj = {
                base: 5,
                *items() { yield this.base; yield this.base + 1; },
                async *aitems() { yield await Promise.resolve(this.base * 2); },
            };
            test("sync and async object generator methods", async () => {
                expect([...obj.items()]).toEqual([5, EXPECTED]);
                const asyncIt = obj.aitems();
                const first = await asyncIt.next();
                const end = await asyncIt.next();
                expect(first).toEqual({ value: 10, done: false });
                expect(end.done).toBe(true);
            });
        """
        self.run_vitest(source.replace("EXPECTED", "6"), passed=1, failed=0)
        self.run_vitest(source.replace("EXPECTED", "9"), passed=0, failed=1)
        self.run_vitest(source.replace("EXPECTED", "6"), passed=1, failed=0)

    def test_angle_bracket_type_assertions_before_templates(self):
        source = """
            import { expect, test } from "vitest";
            type Prompt = string;
            function format(name: string): Prompt {
                return <Prompt>`hello ${name}`;
            }
            const direct = <Prompt>`plain`;
            const nested = <Record<string, unknown>>({ ok: true });
            const fromTag = <Prompt>`a-${direct}`;
            function genericTag<T>(strings: TemplateStringsArray, value: T): string {
                return `${strings[0]}${String(value)}${strings[1]}`;
            }
            test("angle-bracket assertions work with template literals", () => {
                expect(format("world")).toBe("hello world");
                expect(direct).toBe("plain");
                expect(fromTag).toBe("a-plain");
                expect(nested).toEqual({ ok: true });
                expect(genericTag<string>`tag:${"ok"}`).toBe("EXPECTED");
            });
        """
        self.run_vitest(source.replace("EXPECTED", "tag:ok"), passed=1, failed=0)
        self.run_vitest(source.replace("EXPECTED", "wrong"), passed=0, failed=1)
        self.run_vitest(source.replace("EXPECTED", "tag:ok"), passed=1, failed=0)


if __name__ == "__main__":
    unittest.main()
