"""Recheck the measurement before reporting it. Invalid controls never earn credit."""

from collections import Counter
import json
import re
from xml.etree import ElementTree

from check import PHASES, ENGINES
from sources import BASE, PINS, ROOT, sha

NATIVE = ENGINES[1:]
FAMILIES = ("all-cases", "all-flows", "snapshots")


def read(file):
    return json.loads(file.read_text())


def require(test, *where):
    if not test:
        raise ValueError(" ".join(str(x) for x in where))


def clean(s, length=320):
    s = re.sub(r"\x1b\[[\d;]*m", "", s)
    s = re.sub(r"(file://)?/tmp/tmp[^/\s]+/", "", s)
    s = s.replace(str(BASE), "$D").replace(str(ROOT), "$ROOT")
    return s.strip()[:length]


def ref_message(fw, folder):
    raw = (folder / "reference.txt").read_text()
    msgs = []
    if fw in ("vitest", "jest"):
        data = (
            read(folder / "vitest.json") if fw == "vitest" else json.JSONDecoder().raw_decode(raw.lstrip())[0]
        )
        for suite in data["testResults"]:
            msgs.extend(
                msg.split("\n    at ")[0] for t in suite["assertionResults"] for msg in t["failureMessages"]
            )
            if not msgs and suite.get("message"):
                msgs.append(suite["message"])
    if fw == "rstest":
        data = json.JSONDecoder().raw_decode(raw[raw.index("{") :])[0]
        for result in data["tests"]:
            for err in result.get("errors", []):
                if err.get("message"):
                    msgs.append(err["message"])
                elif err.get("name") == "AssertionError":
                    # assert(false) can emit an empty message. Require a real
                    # assertion frame in this very test file as evidence.
                    path = result.get("testPath", "")
                    frame = re.search(
                        r"(?m)^\s*at (?:[^\n]*?[/\\])?(" + re.escape(path) + r":\d+:\d+)\s*$",
                        err.get("stack", ""),
                    )
                    if path and frame:
                        msgs.append("AssertionError at " + frame[1])
    if fw == "bun":
        # The source excerpt may contain the sentinel on a nearby line. Only
        # messages count, never the source text or the name of the test file.
        msgs.extend(re.findall(r"^((?:[\w.]*[Ee]rror|Expected|Received): .+)$", raw, re.M))
        if not msgs:
            for n in ElementTree.parse(folder / "report.xml").iter("failure"):
                msgs.append(n.attrib.get("message") or n.text or "")
    if fw == "mocha":
        data = json.JSONDecoder().raw_decode(raw[raw.index('{\n  "stats"') :])[0]
        msgs.extend(t["err"]["message"] for t in data["failures"])
    if fw == "deno":
        msgs.extend(
            json.loads(line)["message"].splitlines()[0]
            for line in raw.splitlines()
            if line.strip().startswith('{"message":')
        )
        msgs.extend(re.findall(r"^error: (.+)$", raw, re.M))
    if fw in ("ava", "node"):
        msgs.extend(re.findall(r"^ +((?:error|assertion|message|name|code|failureType): .+)$", raw, re.M))
    if not msgs:
        msgs = [
            v
            for v in raw.splitlines()
            if re.search(r"fail|timed? ?out|only|error", v, re.I) and not re.search(r"^\d+ \|", v)
        ]
    return clean("\n".join(dict.fromkeys(msgs)), 550)


def validate_case(family, item):
    folder = BASE / family / item["path"]
    record = read(folder / "summary.json")
    runs = record.get("runs", record)
    (source,) = [*folder.glob("surface.*.*js")]
    require(sha(source.read_bytes()) == item["sha256"], folder, "source")
    if "hash" in record:
        require(record["hash"] == item["sha256"], folder, "record hash")
    if "members" in record:
        require(record["members"] == [item["id"]], folder, "not isolated")
    if "scenario" in record:
        require(record["scenario"]["id"] == item["id"], folder, "bad scenario id")
    if family == "snapshots":
        require(runs["prepare"]["reference"]["exit"] == 0, folder, "snapshot generation")
        for name, digest in item["fixtures"].items():
            require(sha((folder / name).read_bytes()) == digest, folder, "snapshot fixture", name)
    item["source"] = source.read_text()
    item["file"] = source.name
    item["keys"] = item.get("keys") or [item["api"]]
    item["location"] = str(folder.relative_to(BASE))
    item["helpers"] = record.get("scenario", {}).get("files", {})
    if (folder / "thing.mjs").exists():
        item["helpers"]["thing.mjs"] = (folder / "thing.mjs").read_text()
    item["limited"] = record.get("scenario", {}).get("extra", {}).get("limited", False)
    item["kind"] = family
    stats = Counter()
    for pos, phase in enumerate(PHASES):
        seg = folder / phase
        (fixture,) = [*seg.glob("data.*js")]
        required = "true" if phase == "bad" else "false"
        require(fixture.read_text().endswith(" = " + required + ";\n"), seg, "wrong mutation")
        for engine in ENGINES:
            r = runs[phase][engine]
            result = item[engine]
            require(r["exit"] == result["exits"][pos] and r["exit"] is not None, seg, engine, "exit")
            require(not r.get("changed"), seg, engine, "changed source or snapshot")
            raw = (seg / (engine + ".txt")).read_text()
            require(bool(raw.strip()), seg, engine, "no output")
            require(result["titles"][pos] == [t for t, status in r["rows"]], seg, engine, "case titles")
            require(
                result["status"][pos] == (",".join(s for t, s in r["rows"]) or "missing"),
                seg,
                engine,
                "case status",
            )
            result.setdefault("commands", []).append([clean(str(s), 2000) for s in r["command"]])
            result.setdefault("counts", []).append(
                r.get("counts")
                or [sum(s == k for t, s in r["rows"]) for k in ("passed", "failed", "skipped")]
            )
            stats[engine] += 1
            if engine == "reference":
                if r["exit"]:
                    result["reasons"][pos] = ref_message(item["fw"], seg) or r.get("error", "")
                continue
            require(
                r["command"][0] == str(ROOT / engine)
                and r["command"][1] == ("--blood" if engine == "bloodtest" else "--test"),
                seg,
                engine,
                "wrong command",
            )
            if "counts" not in r:
                require(
                    r.get("error") and r["exit"] != 0 and not result["match"][pos], seg, engine, "no engine"
                )
                stats["rejected"] += 1
                continue
            data = json.JSONDecoder().raw_decode(raw.lstrip())[0]
            summary = data.get("summary", data)
            require(summary.get("engine") == "bloodjs", seg, engine, "engine")
            require(
                [summary[k] for k in ("passed", "failed", "skipped")] == r["counts"], seg, engine, "totals"
            )
            stats["native"] += 1
            if result["match"][pos]:
                require(
                    r["exit"] == runs[phase]["reference"]["exit"] or item["grade"] == "invalid",
                    seg,
                    engine,
                    "incorrect pass",
                )
    return stats


def validate_baselines():
    versions = read(BASE / "originals/versions.json")
    require(versions == read(BASE / "controls/versions.json"), "different controls build")
    for exe in NATIVE:
        require(sha((ROOT / exe).read_bytes()) == versions["executables"][exe], "changed binary", exe)
    originals = read(BASE / "originals/results.json")
    controls = read(BASE / "controls/results.json")
    expected = {(fw, f): digest for fw, pin in PINS.items() for f, digest in pin["files"].items()}
    require(len(originals) == len(expected), "pinned file count")
    require({(x["api"], x["file"]) for x in originals} == set(expected), "files missing")
    for x in originals:
        fw = x["api"]
        name = x["file"]
        require(
            x.get("sha256") == expected[fw, name] == sha((BASE / "upstream" / fw / name).read_bytes()),
            fw,
            name,
            "upstream digest",
        )
    require(len(controls) == len(PINS) * 3, "control count")
    for fw in PINS:
        require(versions[fw] == PINS[fw]["tag"], fw, "version drift")
        triplet = [x for x in controls if x["api"] == fw]
        require(
            [x["stage"] for x in triplet] == ["initial", "broken", "repaired"]
            and len({x.get("sha256") for x in triplet}) == 1,
            fw,
            "control stages",
        )
        require([x["reference"]["exit"] for x in triplet] == [0, 1, 0], fw, "reference control")
    for x in originals + controls:
        require("blocked" not in x, "runner failed", x["api"], x.get("blocked"))
        require(x["match"] == all(x[k]["match"] for k in NATIVE), x["api"], x["file"], "baseline grade")
        for engine in NATIVE:
            if x[engine]["match"]:
                require(
                    x[engine]["reasons_match"] and x[engine]["exit"] == x["reference"]["exit"],
                    x["api"],
                    x["file"],
                    "baseline diagnostic",
                )
    return versions, originals, controls


def measurements():
    cases = {}
    counts = Counter()
    for family in FAMILIES:
        for record in read(BASE / family / "results.json"):
            ident = record["id"]
            require(ident not in cases, ident, "duplicate contract")
            counts.update(validate_case(family, record))
            cases[ident] = record
    for engine in ENGINES:
        require(counts[engine] == len(cases) * 3, engine, "phase count")
    require(counts["native"] + counts["rejected"] == len(cases) * 6, "incomplete native audit")
    return cases, counts


if __name__ == "__main__":
    versions, originals, controls = validate_baselines()
    cases, counts = measurements()
    print(versions)
    print(len(originals), "upstream,", len(controls), "controls,", len(cases), "contracts,", dict(counts))
    print("Bad reference controls", [(a["fw"], a["keys"]) for a in cases.values() if a["grade"] == "invalid"])
    for a in cases.values():
        if a["grade"] == "invalid":
            continue
        reason = a["reference"]["reasons"][1]
        if (
            ("check(" in a["probe"] or "verify(" in a["probe"])
            and a["reference"]["exits"][1]
            and "BT_CONTRACT" not in reason
        ):
            print("other control", a["fw"], a["keys"][0], reason[:85].replace("\n", " "))
