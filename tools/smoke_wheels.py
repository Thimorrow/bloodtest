"""Check installed CLI behavior in a temporary project, including nonzero exits."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path


def smoke(command, version, directory):
    actual = subprocess.check_output([*command, "--version"], cwd=directory, text=True)
    if actual.strip() != "bloodtest " + version:
        sys.exit(f"Unexpected version: {actual}")
    test = directory / "example file.test.ts"
    for expected in (2, 1):
        test.write_text('import { test, expect } from "bun:test";\n'
                        f'test("one", () => expect(1).toBe({expected}));\n')
        for flag, engine in [("--native", "blood"), ("--blood", "bloodjs")]:
            result = subprocess.run([*command, flag, "--json", test.name], cwd=directory,
                                    stdout=subprocess.PIPE, text=True)
            data = json.loads(result.stdout)
            failed = expected - 1
            if (result.returncode, data["engine"], data["passed"], data["failed"], data["skipped"]) != (
                failed, engine, 1 - failed, failed, 0
            ):
                sys.exit(f"Unexpected {flag} exit {result.returncode}: {data}")
            print(command[0], flag, "exit", result.returncode, "skipped", data["skipped"])


if __name__ == "__main__":
    dist = Path(sys.argv[1]).resolve()
    root = Path(__file__).resolve().parents[1]
    version = json.loads((root / "npm/package.json").read_text())["version"]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        subprocess.run([sys.executable, "-m", "venv", base / "venv"], check=True)
        args = ["--no-index", "--find-links", str(dist)]
        subprocess.run([base / "venv/bin/pip", "install", *args, "bloodtest==" + version], check=True)
        smoke([base / "venv/bin/bloodtest"], version, base)
        smoke(["uvx", "--no-cache", *args, "bloodtest@" + version], version, base)
