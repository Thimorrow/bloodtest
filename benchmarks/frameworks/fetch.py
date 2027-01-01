"""Fetch the pinned public test files. Never unpack arbitrary archive paths."""

import argparse
from hashlib import sha256
from pathlib import Path
import tarfile
from urllib.request import urlopen

from compare import PINS


def fetch(root, api):
    pin = PINS[api]
    url = f"https://codeload.github.com/{pin['repo']}/tar.gz/{pin['revision']}"
    missing = {}
    for name, digest in pin["files"].items():
        target = (root / api / name).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"Outside the requested source folder: {name}")
        if target.exists():
            if sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Already present with a different digest: {target}")
        else:
            missing[name] = (target, digest)
    if missing:
        with urlopen(url, timeout=120) as response, tarfile.open(fileobj=response, mode="r|gz") as archive:
            for entry in archive:
                name = entry.name.partition("/")[2]
                if name not in missing or not entry.isfile():
                    continue
                target, digest = missing.pop(name)
                data = archive.extractfile(entry).read(4_000_001)
                if len(data) > 4_000_000 or sha256(data).hexdigest() != digest:
                    raise ValueError(f"Digest mismatch for {api}/{name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as file:
                    file.write(data)
                if not missing:
                    break
    if missing:
        raise ValueError(f"Missing files for {api}: {list(missing)}")
    print(api, len(pin["files"]), pin["revision"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--api", action="append", choices=PINS)
    options = parser.parse_args()
    for name in options.api or PINS:
        fetch(options.sources.resolve(), name)
