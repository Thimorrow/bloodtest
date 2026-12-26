"""One Vitest suite exercising the standalone loader, VM and file APIs together."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
MODULE = """
import {readFile} from 'node:fs/promises'
export const Reader = class {
    #reads = 0
    constructor(public readonly file: string) {}
    async value() {
        this.#reads += 1
        const data = await readFile(this.file, 'utf8')
        return Number(data) * 2
    }
    get reads() { return this.#reads }
}
"""
SOURCE = """
import {describe, it, expect, vi} from 'vitest'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {mkdtemp, writeFile, rm} from 'node:fs/promises'
import {Reader} from '@fixture/files/reader'

describe.runIf(true)('readers', () => {
    it.each([[3,6], [0,0]])('double %i', async (input, expected) => {
        const dir = await mkdtemp(join(tmpdir(), 'work-'))
        try {
            const file = join(dir, 'n')
            await writeFile(file, String(input))
            const reader = new Reader(file)
            const read = vi.fn(async () => await reader.value())
            const result = await Promise.all([read(), read()])
            expect(reader.reads).toBe(2)
            expect(read).toHaveBeenCalledTimes(2)
            expect(result).toEqual([expected, expected])
        } finally {
            await rm(dir, {recursive: true})
        }
    })
    it.skipIf(true)('not selected', () => { throw Error('unexpected') })
})
"""


class WorkspaceWorkflow(unittest.TestCase):
    def test_change_only_dependency_and_repair(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "package.json").write_text(json.dumps({
                "name": "@fixture/files", "type": "module", "exports": {"./*": "./*.ts"},
            }))
            case = root / "reader.test.ts"
            case.write_text(SOURCE)
            dep = root / "reader.ts"
            node = shutil.which("node")
            runner = os.environ.get("BLOODTEST_RUNNERS")
            if runner and node:
                (root / "node_modules").symlink_to(Path(runner).resolve() / "node_modules")
            for multiplier in (2, 3, 2):
                dep.write_text(MODULE.replace("* 2", f"* {multiplier}"))
                failed = int(multiplier != 2)
                for binary, mode in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                    with self.subTest(binary=binary, multiplier=multiplier):
                        proc = subprocess.run(
                            [ROOT / binary, mode, "--json", case.name], cwd=root,
                            env={"PATH": "", "HOME": tmp, "BLOODTEST_NO_CACHE": "1"},
                            capture_output=True, text=True, timeout=15)
                        self.assertEqual(proc.returncode, failed, proc)
                        report = json.loads(proc.stdout)
                        self.assertEqual([report[k] for k in ("engine", "files", "passed", "failed", "skipped")],
                                         ["bloodjs", 1, 2 - failed, failed, 1], report)
                        if failed:
                            self.assertIn("double 3", report["errors"][0])
                if runner and node:
                    output = root / "vitest.json"
                    output.unlink(missing_ok=True)
                    proc = subprocess.run(
                        [node, "node_modules/vitest/vitest.mjs", "run", "--no-cache",
                         "--reporter=json", "--outputFile=vitest.json", case.name],
                        cwd=root, env={**os.environ, "TMPDIR": tmp}, capture_output=True,
                        text=True, timeout=30)
                    self.assertEqual(proc.returncode, failed, proc)
                    ref = json.loads(output.read_text())
                    self.assertEqual([ref[k] for k in ("numPassedTests", "numFailedTests", "numPendingTests")],
                                     [2 - failed, failed, 1])
                    titles = [a["title"] for a in ref["testResults"][0]["assertionResults"] if a["status"] == "failed"]
                    self.assertEqual(titles, ["double 3"] if failed else [])


if __name__ == "__main__":
    unittest.main()
