"""Prepare one-shot catalog tests using preinstalled Node runners."""

import json
import os
import shutil
from pathlib import Path

_PACKAGES = {
    "vitest": "vitest",
    "jest": "jest",
    "mocha": "mocha",
    "rstest": "@rstest/core",
    "ava": "ava",
}

_NODE_EXPECT = """\
import { deepStrictEqual } from 'node:assert/strict';
const expect = actual => ({
  toEqual: expected => deepStrictEqual(actual, expected),
});
"""

# AVA routes worker logs to stderr and Jest formats console output. Keep the
# fixture's console.log lines intact on stdout without changing the reporters.
_STDOUT = r"""import { writeSync } from 'node:fs';
import { format } from 'node:util';
console.log = (...args) => { writeSync(1, format(...args) + '\n'); };
"""


def _runner(name: str) -> tuple[Path, Path, str]:
    root = os.environ.get("BLOODTEST_RUNNERS")
    if not root:
        raise FileNotFoundError(
            "Set BLOODTEST_RUNNERS to the directory containing node_modules"
        )
    if name not in _PACKAGES:
        raise FileNotFoundError(f"Unknown catalog runner: {name}")
    package = Path(root).expanduser().resolve() / "node_modules" / _PACKAGES[name]
    manifest = package / "package.json"
    if not manifest.is_file():
        raise FileNotFoundError(f"Missing {_PACKAGES[name]} under BLOODTEST_RUNNERS")
    info = json.loads(manifest.read_text(encoding="utf-8"))
    script = info.get("bin")
    if isinstance(script, dict):
        script = script.get(name)
    if (
        info.get("name") != _PACKAGES[name]
        or not isinstance(script, str)
        or not (package / script).is_file()
    ):
        raise FileNotFoundError(f"Missing {name} CLI under BLOODTEST_RUNNERS")
    return package, package / script, info["version"]


def version(name: str) -> str:
    """Read the selected package version without starting the runner."""
    return _runner(name)[2]


def prepare(name: str, fixture_dir: Path) -> list[str]:
    """Write the adapter and return argv for a subprocess run in fixture_dir."""
    package, cli, _ = _runner(name)
    node = shutil.which("node")
    if not node:
        raise FileNotFoundError("node")

    fixture_dir = fixture_dir.resolve()
    entry = fixture_dir / "catalog.test.mjs"
    source = "import { registerCatalogCases } from './cases.mjs';\n"
    command = [os.path.abspath(node), str(cli)]
    if name in ("vitest", "rstest"):
        command += [
            "run",
            "--root",
            str(fixture_dir),
            "--globals",
            "--disableConsoleIntercept",
            "--reporter=default",
            "--no-color",
        ]
    elif name == "jest":
        source += _STDOUT
        command.insert(1, "--experimental-vm-modules")
        config = {
            "rootDir": str(fixture_dir),
            "transform": {},
            "cacheDirectory": "<rootDir>/.jest-cache",
        }
        command += ["--config", json.dumps(config), "--runInBand", "--runTestsByPath"]
    elif name == "mocha":
        source += _NODE_EXPECT
        command += ["--no-config", "--no-package", "--ui", "tdd"]
    elif name == "ava":
        # Link just AVA for the ESM import.
        link = fixture_dir / "node_modules" / "ava"
        link.parent.mkdir(exist_ok=True)
        if link.resolve() != package.resolve():
            link.symlink_to(package, target_is_directory=True)
        source += _STDOUT + _NODE_EXPECT
        source += """\
import ava from 'ava';
const test = (name, body) => ava(name, t => { t.notThrows(body); });
"""
        # A CI shard can otherwise skip the file. AVA can also put its
        # failure cache next to an ancestor package.json outside the fixture.
        ava_config = fixture_dir / "ava.config.mjs"
        ava_config.write_text(
            "export default { serial: true, cache: false, "
            "utilizeParallelBuilds: false };\n",
            encoding="utf-8",
        )
        command += ["--config", str(ava_config)]
    source += "registerCatalogCases(test, expect);\n"
    entry.write_text(source, encoding="utf-8")
    return command + [str(entry)]
