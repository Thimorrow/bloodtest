"""Check or update the stable release version without touching dependency locks."""
import argparse
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = rf"{NUMBER}\.{NUMBER}\.{NUMBER}"
FIELDS = {
    "npm/package.json": ['"version": "', '"@thimorrow/bloodtest-darwin-arm64": "',
                         '"@thimorrow/bloodtest-linux-x64": "'],
    "package.blood": ['version: "'],
    "standalone/package.blood": ['version: "'],
    "engine/package.blood": ['version: "'],
    "engine/node_globals.blood": ['const RUNTIME_VERSION: str = "'],
    "main.blood": ['write_out("bloodtest '],
    "engine/pack.blood": ['write_out("bloodpack '],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("version", nargs="?")
    args = parser.parse_args()
    if not args.check and not re.fullmatch(VERSION, args.version):
        parser.error("expected a stable X.Y.Z version")

    # Validate all locations before the first write.
    updates = {}
    expected = None
    for name, prefixes in FIELDS.items():
        path = ROOT / name
        source = path.read_text(encoding="utf-8")
        for prefix in prefixes:
            suffix = r'\n"' if prefix.endswith(" ") else '"'
            field = re.compile(re.escape(prefix) + f"({VERSION})" + re.escape(suffix))
            values = field.findall(source)
            if len(values) != 1:
                parser.error(f"{name}: expected exactly one version after {prefix!r}")
            expected = expected or values[0]
            if values[0] != expected:
                parser.error(f"{name}: found {values[0]}, expected {expected}")
            if not args.check:
                source = field.sub(lambda _: prefix + args.version + suffix, source)
        updates[path] = source
    if not args.check:
        for path, source in updates.items():
            path.write_text(source, encoding="utf-8")
    print(args.version or expected)


if __name__ == "__main__":
    main()
