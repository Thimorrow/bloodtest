"""Build exactly the committed runtime, away from fixture and venv symlinks."""
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from sources import BUILD, ROOT


def install(directory, revision):
    BUILD.mkdir(parents=True, exist_ok=True)
    record = {"revision": revision}
    for engine, name in (("jsc", "bloodtest"), ("standalone", "bloodjs")):
        binary = directory / name
        record[engine] = hashlib.sha256(binary.read_bytes()).hexdigest()
        shutil.copy2(binary, ROOT / name)
    (BUILD / "build.json").write_text(json.dumps(record) + "\n")


if __name__ == "__main__":
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with tempfile.TemporaryDirectory() as tmp:
        with tempfile.TemporaryFile() as archive:
            subprocess.run(["git", "archive", head], stdout=archive, cwd=ROOT, check=True)
            archive.seek(0)
            subprocess.run(["tar", "-xf", "-"], stdin=archive, cwd=tmp, check=True)
        subprocess.run(["make", "bloodtest", "bloodjs"], cwd=tmp, check=True)
        install(Path(tmp), head)
