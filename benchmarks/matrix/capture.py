"""Re-run selected upstream groups without overwriting the checked-in baseline."""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from report import read_rows, report

HERE = Path(__file__).resolve().parent
GROUPS = sorted(p.parent.name for p in HERE.glob("*/run.py"))


def capture(binary, output, groups):
    binary = binary.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    metadata = {
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "platform": platform.platform(),
        "node": subprocess.check_output(["node", "--version"], text=True).strip(),
        "groups": {},
    }
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        local = work / "bloodtest"
        shutil.copy2(binary, local)
        if hashlib.sha256(local.read_bytes()).hexdigest() != metadata["binary_sha256"]:
            raise RuntimeError("binary changed during copy")
        home = work / "home"
        home.mkdir()
        env = dict(PATH=os.environ["PATH"], HOME=str(home), CI="1",
                   npm_config_ignore_scripts="true", BLOODTEST=str(local))
        for group in groups:
            print(f"Running {group}", flush=True)
            folder = work / "benchmarks" / "matrix" / group
            shutil.copytree(HERE / group, folder, ignore=shutil.ignore_patterns(
                "__pycache__", "results.json", "candidate.json", "node_modules"))
            args = [str(local)] if group == "schema" else []
            proc = subprocess.run([sys.executable, "-I", "run.py", *args],
                                  cwd=folder, env=env)
            metadata["groups"][group] = proc.returncode
            result = folder / "results.json"
            if proc.returncode not in (0, 1) or not result.is_file():
                errors.append(group)
                continue
            text = result.read_text()
            if any(path in text for path in (str(work), str(work.resolve()), str(Path.home()))):
                raise ValueError(f"{group} report contains a local path")
            target = output / group
            target.mkdir()
            (target / "results.json").write_text(text)
    (output / "capture.json").write_text(json.dumps(metadata, indent=2) + "\n")
    if errors:
        raise RuntimeError(f"No valid capture for {', '.join(errors)}")
    rows = list(read_rows(output))
    if {source.split('/')[0] for _, source in rows} != set(groups):
        raise ValueError("incomplete capture")
    (output / "RESULTS.md").write_text(report(output, standalone=True) + "\n")
    return int(any(metadata["groups"].values()) or any(r["status"] != "match" for r, _ in rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for this capture")
    parser.add_argument("groups", nargs="+", choices=GROUPS)
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "bloodtest")
    args = parser.parse_args()
    sys.exit(capture(args.binary, args.output, list(dict.fromkeys(args.groups))))
