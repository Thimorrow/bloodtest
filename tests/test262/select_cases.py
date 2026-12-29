"""Rebuild the offline corpus from the pinned upstream tarball (requires PyYAML)."""
import hashlib
import json
from pathlib import Path
import re
import sys
import tarfile

import yaml

REVISION = "3bdf15a6e251c469fea90cc613486b84272785a7"
DIGEST = "85e9e9fecb4ccfcb45271d563a928643750b6b6a556a97d8571f934999956dd6"
AREAS = {
    "language/expressions": """addition subtraction multiplication division modulus
        exponentiation bitwise-and bitwise-or bitwise-xor left-shift right-shift
        unsigned-right-shift equals strict-equals greater-than less-than logical-and
        logical-or logical-not conditional coalesce comma assignment compound-assignment
        postfix-increment unary-minus typeof void array object function arrow-function
        template-literal optional-chaining class in instanceof""",
    "language/statements": """block break continue do-while for for-in for-of if
        switch try throw while function return let const variable""",
    "language/literals": "boolean null numeric string regexp bigint",
    "built-ins": """Array/prototype/map Array/prototype/reduce Array/prototype/slice
        String/prototype/includes String/prototype/slice Object/keys Math/abs Math/round
        Number/isNaN JSON/parse JSON/stringify Map/prototype/get Set/prototype/has""",
}
ROOT = Path(__file__).parent
INCLUDES = ("compareArray.js", "isConstructor.js", "doneprintHandle.js", "asyncHelpers.js", "propertyHelper.js")


def select(files):
    selected = {}
    for prefix, names in AREAS.items():
        for name in names.split():
            area = prefix + "/" + name
            paths = [p for p in files if p.startswith("test/" + area + "/")]
            paths.sort(key=lambda p: hashlib.sha256(p.encode()).digest())
            quota = {"positive": 3, "parse": 1, "runtime": 1, "excluded": 1}
            for path in paths:
                source = files[path].decode()
                block = re.search(r"/\*---(.*?)---\*/", source, re.S)
                if not block:
                    continue
                meta = yaml.safe_load(block[1])
                flags = meta.get("flags", [])
                negative = meta.get("negative")
                kind = negative["phase"] if negative else "positive"
                if (set(flags) - {"onlyStrict", "noStrict", "generated"}
                        or meta.get("includes") or "$262" in source
                        or re.search(r"\bassert\.(?!sameValue\b|notSameValue\b)", source)
                        or ("assert." in source and re.search(r"\bassert\s*\(", source))):
                    kind = "excluded"
                if not quota.get(kind):
                    continue
                quota[kind] -= 1
                selected[path] = dict(area=area, flags=flags, negative=negative,
                                      features=meta.get("features", []),
                                      includes=meta.get("includes", []), source=source)
    return selected


def main(archive):
    if hashlib.sha256(archive.read_bytes()).hexdigest() != DIGEST:
        raise SystemExit("Unexpected Test262 archive SHA-256")
    files = {}
    helpers = {"harness/" + name for name in INCLUDES}
    with tarfile.open(archive) as tar:
        for member in tar:
            path = member.name.removeprefix("test262-" + REVISION + "/")
            if member.isfile() and (path in ("LICENSE", "harness/sta.js", "harness/assert.js")
                                    or path in helpers
                                    or (path.startswith("test/") and path.endswith(".js")
                                        and not path.endswith("_FIXTURE.js") and member.size <= 2048)):
                files[path] = tar.extractfile(member).read()
    data = dict(revision=REVISION, harness=[files["harness/" + f + ".js"].decode()
                                           for f in ("sta", "assert")],
                includes={name: files["harness/" + name].decode() for name in INCLUDES},
                cases=select(files))
    (ROOT / "corpus.json").write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")
    license_text = "\n".join(line.rstrip() for line in files["LICENSE"].decode().splitlines())
    (ROOT / "LICENSE").write_text(license_text + "\n", encoding="utf8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
