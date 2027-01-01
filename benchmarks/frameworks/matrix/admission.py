"""Non-executing CLI-name crosswalk and isolated native key-rejection checks.

A rejected configuration key is evidence about the parser only. It never makes a
claim that an arbitrary sample value was legal for the reference runner.
"""

from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
import re
import subprocess as sp
from inventory import registry, PUB
from sources import BASE, ROOT

EQUIVALENTS = {
    "--testNamePattern": "--filter",
    "--test-name-pattern": "--filter",
    "--match": "--filter",
    "--grep": "--filter",
    "--fgrep": "--filter",
    "--project": "--vitest-project",
    "--bail": "--fail-fast",
    "--rerun-failures": "--last-failed",
    "--test-rerun-failures": "--last-failed",
    "--only-failures": "--last-failed",
    "--onlyFailures": "--last-failed",
    "--onlyChanged": "--changed",
    "--runInBand": "--serial",
    "--findRelatedTests": "--related",
    "--reporter": "--json",
    "--test-reporter": "--json",
    "--tap": "--json",
    "--watchAll": "--watch",
    "--no-cache": "BLOODTEST_NO_CACHE",
    "--test": "--test",
    "--isolate": "--no-isolate",
}


def crosswalk(fw, key, tool):
    h = (PUB / (tool + ".help")).read_text()
    flags = set(re.findall(r"--[a-zA-Z][\w-]*", h))
    if key == "--project" and fw != "vitest":
        return "keine Zuordnung"
    if key == "--config" and (fw not in ["vitest", "jest"] or (fw == "jest" and tool == "bloodjs")):
        return "anderes Konfigurationsformat"
    if key == "--parallel" and tool == "bloodtest":
        return "Bun-Prozessmodus, kein Beleg für BloodJS"
    if key == "--mode" and tool == "bloodtest":
        return "außerhalb von --blood"
    if key == "--project" and fw == "vitest":
        return "ähnlich · --vitest-project"
    if key == "--isolate":
        return "Datei-Isolation als Standard"
    if key in flags:
        return "gleich geschrieben"
    if EQUIVALENTS.get(key) in flags:
        return "ähnlich · " + EQUIVALENTS[key]
    return "in Hilfe nicht aufgeführt"


def check(pair):
    fw, key = pair
    option = key[7:]
    nested = option.split(".")
    result = {"fw": fw, "key": key}
    for tool in ("bloodtest", "bloodjs"):
        base = {"testMatch": ["**/sample.test.mjs"]} if fw == "jest" else {"include": ["**/sample.test.mjs"]}
        value = None
        for other in reversed(nested[1:]):
            value = {other: value}
        base[nested[0]] = value
        with TemporaryDirectory() as work:
            folder = Path(work)
            config = "jest.config.json" if fw == "jest" else "vitest.config.mjs"
            code = json.dumps(base) if fw == "jest" else "export default " + json.dumps({"test": base})
            (folder / config).write_text(code)
            (folder / "sample.test.mjs").write_text(
                'import {test} from "'
                + ("@jest/globals" if fw == "jest" else "vitest")
                + '";test("marker",()=>{})'
            )
            cmd = [
                ROOT / tool,
                *(
                    ["--blood", "--json", "--test-ids"]
                    if tool == "bloodtest"
                    else ["--test", "--vitest-cases"]
                ),
            ]
            if fw == "jest":
                cmd += ["--framework", "jest"]
            cmd += ["--config", config]
            p = sp.run(
                cmd,
                cwd=folder,
                env={"HOME": work, "PATH": "", "BLOODTEST_NO_CACHE": "1"},
                capture_output=True,
                text=True,
                timeout=12,
            )
            message = p.stderr.strip()
            try:
                d = json.loads(p.stdout)
                summary = d.get("summary", d)
                assert summary["engine"] == "bloodjs"
                message = " ".join(summary["errors"])
            except (ValueError, KeyError):
                if not message:
                    raise
            message = message.replace(work + "/", "")
            # Distinguish value diagnostics from refusal of the key itself.
            refusal = any(
                phrase in message
                for phrase in (
                    "Unsupported key '" + nested[0] + "'",
                    "Unsupported Vitest configuration key '" + nested[0] + "'",
                    "test.browser is unsupported",
                )
            )
            format_error = "Cannot combine --framework jest with --config" in message
            state = "key" if refusal else "format" if format_error else "no-verdict"
            result[tool] = {
                "state": state,
                "exit": p.returncode,
                "message": message[:280],
                "command": list(map(str, cmd[1:])),
                "value": code,
            }
    return result


if __name__ == "__main__":
    rows, excluded = registry()
    todo = [
        pair
        for pair, row in rows.items()
        if pair[0] in ("vitest", "jest")
        and pair[1].startswith("config.")
        and row["section"] in ("Konfiguration", "Browser")
    ]
    with ThreadPoolExecutor(4) as pool:
        out = list(pool.map(check, todo))
    print(len(out), Counter((r["bloodtest"]["state"], r["bloodjs"]["state"]) for r in out))
    (BASE / "admission.json").write_text(json.dumps(out, indent=2, ensure_ascii=False))
