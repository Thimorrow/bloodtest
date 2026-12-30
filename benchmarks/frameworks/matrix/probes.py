"""Generate byte-identical tests. Change only the imported value for defect and repair."""

import dataclasses
import hashlib
import json
from sources import BASE, PINS

MODULES = {
    "vitest": "vitest",
    "jest": "@jest/globals",
    "rstest": "@rstest/core",
    "bun": "bun:test",
    "node": "node:test",
    "mocha": "mocha",
    "ava": "ava",
}
EXPECT = ["vitest", "jest", "bun", "rstest"]
UTILITY = dict(vitest="vi", rstest="rs", bun="jest", jest="jest")
PROBES = {}


def facts(fw):
    root = BASE / "public"
    d = root / (fw + ".types.json")
    declared = json.loads(d.read_text()) if d.exists() else {"out": {}, "errors": []}
    if declared["errors"]:
        raise ValueError(f"{fw} declaration errors: {declared['errors']}")
    return declared["out"], json.loads((root / (fw + ".runtime.json")).read_text())


SURFACE = {fw: facts(fw) for fw in PINS}


def surface(fw, key):
    decl, run = SURFACE[fw]
    return set(decl.get(key, {})) | set(run.get(key, []))


@dataclasses.dataclass
class Probe:
    fw: str
    api: str
    code: str
    group: str
    imports: str = ""
    async_: bool = False
    variant: str = ""
    label: str = ""
    control: bool = True
    expect: tuple = ("passed", "failed", "passed")
    standalone: bool = False

    @property
    def uid(self):
        return (
            "bt" + hashlib.sha256((self.fw + "|" + self.api + "|" + self.variant).encode()).hexdigest()[:12]
        )

    def render(self):
        if self.standalone:
            return self.code.replace("CASE_ID", self.uid)
        call = {"deno": "Deno.test", "mocha": "it", "ava": "test.serial"}.get(self.fw, "test")
        arg = "t" if self.fw in ("node", "deno", "ava") or self.group == "context" else ""
        return f'{call}("{self.uid}", {"async " if self.async_ else ""}({arg}) => {{\n  {self.code}\n}});'


def add(fw, api, code, group="assert", imports="", **kw):
    if "await " in code and "async_" not in kw:
        kw["async_"] = True
    entry = Probe(fw, api, code, group, imports, **kw)
    k = entry.uid
    if k in PROBES:
        raise ValueError((fw, api, entry.variant))
    PROBES[k] = entry
    return entry


def header(fw, imports=""):
    if fw == "ava":
        return 'import test from "ava";'
    if fw == "deno":
        return ""
    names = ["it" if fw == "mocha" else "test"]
    names.extend(i for i in imports.split() if i not in names)
    return "import {" + ",".join(names) + "} from " + json.dumps(MODULES[fw]) + ";"


def render(batch):
    p = batch[0]
    common = """import {defect} from "./data.mjs";
const pick = (good, bad) => defect ? bad : good;
function check(value) { if (!value) throw Error("BT_CONTRACT"); }
"""
    return (
        header(p.fw, p.imports) + "\n" + common + "\n" + "\n".join(item.render() for item in batch) + "\n"
    ).encode()


def batches(probes, limit=25):
    groups = {}
    for p in probes:
        k = (p.fw, p.group, p.imports, p.uid if p.standalone else "")
        groups.setdefault(k, []).append(p)
    for group in groups.values():
        for i in range(0, len(group), limit):
            yield group[i : i + limit]


def register():
    from assertions import expect_probes, chai_probes, node_assertions, ava_assertions

    expect_probes()
    chai_probes()
    node_assertions()
    ava_assertions()
    from doubles import mock_probes, clock_probes

    mock_probes()
    clock_probes()
    from context_probes import context_probes

    context_probes()
    from more import more

    more()
    from option_probes import options

    options()
    return PROBES
