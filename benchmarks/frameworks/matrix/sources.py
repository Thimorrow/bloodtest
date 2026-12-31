"""Read only selected upstream test and documentation files from pinned commits."""

import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import tarfile
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[3]
BASE = Path(os.environ["D"]).resolve()
PINS = json.loads((Path(__file__).resolve().parents[1] / "upstream.json").read_text())
TOOLS = BASE / "tools/node_modules"
RUNNERS = BASE / "runners/node_modules"
BUN = TOOLS / "@oven/bun-linux-x64/bin/bun"
DENO = TOOLS / "@deno/linux-x64-glibc/deno"
DOC_DIRS = {
    "node": ("doc/api/test.md", "doc/api/assert.md", "doc/api/cli.md"),
    "vitest": ("docs/api/", "docs/config/", "docs/guide/", "docs/browser/"),
    "jest": ("docs/", "website/versioned_docs/version-30.5/"),
    "ava": ("docs/",),
    "bun": ("docs/test/", "docs/runtime/bunfig", "docs/guides/test/"),
    "rstest": ("website/", "packages/website/", "docs/", "apps/website/"),
    "mocha": ("docs/", "website/", "packages/website/"),
    "deno": ("cli/schemas/", "cli/dts/", "docs/"),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def download(api):
    pin = PINS[api]
    url = f"https://codeload.github.com/{pin['repo']}/tar.gz/{pin['revision']}"
    files = pin["files"]
    found = set()
    public = BASE / "public" / api
    public.mkdir(exist_ok=True, parents=True)
    records = {}
    listing = []
    for attempt in range(3):
        try:
            with (
                urlopen(url, timeout=160) as response,
                tarfile.open(fileobj=response, mode="r|gz") as archive,
            ):
                for entry in archive:
                    name = entry.name.partition("/")[2]
                    if not entry.isfile() or not name or Path(name).is_absolute() or ".." in Path(name).parts:
                        continue
                    if name.endswith((".md", ".mdx", ".d.ts")):
                        listing.append(name)
                    if name in files:
                        dest = BASE / "upstream" / api / name
                        found.add(name)
                    elif name.startswith(DOC_DIRS[api]) and name.endswith(
                        (".md", ".mdx", ".json", ".d.ts", ".astro")
                    ):
                        dest = public / name
                    else:
                        continue
                    if entry.size > 4_000_000 or not dest.resolve().is_relative_to(BASE):
                        raise ValueError(f"{api} invalid member {name}")
                    data = archive.extractfile(entry).read()
                    check = sha(data)
                    if name in files and files[name] != check:
                        raise ValueError(f"{api}/{name} changed")
                    if dest.exists() and dest.read_bytes() != data:
                        raise ValueError(f"Existing file differs: {dest}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
                    records[name] = check
            break
        except (OSError, tarfile.TarError):
            if attempt >= 2:
                raise
            time.sleep(2)
    if found != set(files):
        raise ValueError(f"{api} missing {set(files) - found}")
    (public / "manifest.json").write_text(json.dumps(records, indent=2))
    (public / "listing").write_text("\n".join(sorted(set(listing))) + "\n")
    print(api, pin["revision"], len(found), "tests", len(records) - len(found), "docs", flush=True)


if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(download, PINS))
