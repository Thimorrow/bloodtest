"""Independent export invariants, denominator checks and adversarial scorer tests."""

from collections import Counter
import csv
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from audit import require, read, NATIVE
from check import ENGINES, PHASES, summarize
from probes import Probe
from score import OUT, GRADES, SECTIONS, FW_NAME, rollup, score_contract
from sources import BASE, PINS


def calibration():
    for grades, want in [
        ([], "unknown"),
        (["unsupported", "verified"], "partial"),
        (["verified", "limited"], "limited"),
        (["unsupported", "missed"], "missed"),
        (["invalid", "verified"], "partial"),
        (["verified", "verified"], "verified"),
        (["different", "verified"], "partial"),
    ]:
        require(rollup(grades) == want, "rollup", grades)
    p = {
        "fw": "jest",
        "keys": ["expect().toEqual"],
        "limited": False,
        "grade": "verified",
        "reference": {"exits": [0, 1, 0]},
    }
    for flags, exits, reason, want in [
        ([1, 1, 1], [0, 1, 0], "expected 2 toEqual 1", "verified"),
        ([1, 0, 1], [0, 0, 0], "", "missed"),
        ([0, 0, 0], [1, 0, 1], "", "reversed"),
        ([0, 0, 0], [1, 1, 1], "Unsupported matcher", "unsupported"),
        ([1, 0, 1], [0, 1, 0], "wrong reason", "partial"),
        ([1, 1, 1], [0, 1, 0], "Bun callback timed out after 55ms", "partial"),
    ]:
        p["bloodtest"] = {
            "status": ["passed", "passed" if exits[1] == 0 else "failed", "passed"],
            "exits": exits,
            "match": flags,
            "reasons": ["", reason, ""],
        }
        require(score_contract(p, "bloodtest") == want, "calibration", want)
    p["grade"] = "invalid"
    require(score_contract(p, "bloodtest") == "invalid", "invalid reference")

    # Two probes share a batch. Only the first one fails in the bad phase.
    probe, sibling = Probe("jest", "first", "check(1)", "x"), Probe("jest", "second", "check(1)", "x")
    for phase, stray, matches in [
        (None, [], [True, True, True]),
        ("good", ["afterAll: asynchronous cleanup failed"], [False, True, True]),
        ("bad", ["afterAll: asynchronous cleanup failed"], [True, False, True]),
    ]:
        runs = {}
        for name in PHASES:
            failed = int(name == "bad")
            run = {
                "rows": [[[probe.uid], "failed" if failed else "passed"], [[sibling.uid], "passed"]],
                "errors": [f"{probe.uid}: BT_CONTRACT"] * failed + (stray if name == phase else []),
                "counts": [2 - failed, failed, 0],
                "files": 1,
                "exit": failed,
                "sentinel": True,
            }
            runs[name] = {engine: run for engine in ENGINES[1:]} | {"reference": run | {"errors": []}}
        batch = {"path": "", "hash": "", "members": [probe.uid, sibling.uid], "runs": runs}
        require(summarize(batch, probe)["bloodjs"]["match"] == matches, "stray error", phase)
        sibling_good = summarize(batch, sibling)["bloodjs"]
        require(sibling_good["match"][0] == matches[0], "stray error of a sibling", phase)
        require(sibling_good["reasons"][1] == " | ".join(stray if phase == "bad" else []), "attribution", phase)


def regression_gate(cases):
    known = read(Path(__file__).with_name("regression-cases.json"))
    require(len(known) == len({row["id"] for row in known}) == 56, "changed sentinel set")
    checks = []
    for row in known:
        case = cases[row["id"]]
        require(all(case[key] == expected for key, expected in row.items()), row["id"], "changed control")
        for lane in ("reference", *NATIVE):
            result = case[lane]
            require(result["exits"] == [0, 1, 0] and result["reasons"][1], row["id"], lane, "wrong failure")
        require(case["scores"]["joint"] == "verified", row["id"], "regression")
        checks.append(case)
    # A fault accepted by either engine is significant even if that engine
    # failed both clean phases. Inspect each phase, not just the roll-up.
    for ident, case in cases.items():
        if case["reference"]["exits"] != [0, 1, 0]:
            continue
        for lane in NATIVE:
            require(case[lane]["exits"][1] != 0, ident, lane, "accepted injected fault")
    for name, rows in [("negative-controls", checks[:42]), ("inverted-controls", checks[42:])]:
        (OUT / (name + ".json")).write_text(json.dumps(rows, ensure_ascii=False, indent=2))
    print("Verified 42 original missed faults and 14 inverted cases against both native entry points.")


def verify():
    calibration()
    d = read(OUT / "matrix.json")
    s = d["stats"]
    rows = d["rows"]
    demand = set()
    require(s == read(OUT / "statistik.json"), "summary JSON mismatch")
    require(len(rows) == len(set((r["fw"], r["key"]) for r in rows)), "duplicate key")
    require(set(x["fw"] for x in rows) == set(PINS), "framework list")
    require(set(x["section"] for x in rows) == set(SECTIONS), "scope list")
    for r in rows:
        fw = r["fw"]
        key = r["key"]
        require(r["version"] == PINS[fw]["tag"], fw, key, "wrong version")
        require(
            r["sources"] and all(urlsplit(url).scheme == "https" for url in r["sources"]), fw, key, "source"
        )
        for u in r["sources"]:
            if "/blob/" in u:
                _, suffix = u.split("/blob/")
                rev, rel = suffix.split("/", 1)
                require(rev == PINS[fw]["revision"] or rev == PINS[fw]["tag"], fw, key, "source revision")
                file = BASE / "public" / fw / rel.split("#")[0]
                require(file.is_file(), fw, key, "missing doc", file)
                if "#L" in u:
                    n = int(u.rsplit("#L", 1)[1])
                    require(1 <= n <= len(file.read_text().splitlines()), fw, key, "line range")
        if r["section"] in ("Test-API", "Testoptionen", "Abläufe"):
            require(bool(r["cases"]), fw, key, "uncovered")
        require(len(set(r["cases"])) == len(r["cases"]), fw, key, "same probe twice")
        for ident in r["cases"]:
            c = d["cases"][ident]
            demand.add(ident)
            require(c["fw"] == fw and key in c["keys"], fw, key, "wrong link")
        for lane in (*NATIVE, "joint"):
            if r["scores"][lane] != "verified":
                continue
            require(r["comparable"], fw, key, "unsupported credit")
            for ident in r["cases"]:
                case = d["cases"][ident]
                require(
                    case["grade"] not in ("single", "invalid") and case["reference"]["exits"] == [0, 1, 0],
                    fw,
                    key,
                    "negative control",
                )
                require(case["reference"]["reasons"][1], fw, key, "no failure evidence")
                for engine in NATIVE if lane == "joint" else (lane,):
                    n = case[engine]
                    require(all(n["match"]) and n["exits"] == [0, 1, 0], fw, key, engine, "incomplete match")
                    require(
                        n["reasons"][1]
                        and not re.search(
                            r"(?:SyntaxError|Cannot read properties|ReferenceError)", n["reasons"][1]
                        ),
                        fw,
                        key,
                        "wrong diagnostic",
                    )
                    for j in range(3):

                        def pairs(x):
                            return Counter(
                                (tuple(title), outcome)
                                for title, outcome in zip(
                                    x["titles"][j], x["status"][j].split(","), strict=True
                                )
                            )

                        require(pairs(n) == pairs(case["reference"]), fw, key, "titles or outcomes")
    require(demand == set(d["cases"]), "unlinked probes")
    regression_gate(d["cases"])

    def check(arr, stats):
        require(len(arr) == stats["total"], "incorrect total")
        require(sum(1 for r in arr if r["comparable"]) == stats["comparable"], "denominator mismatch")
        for lane in (*NATIVE, "joint"):
            require(Counter(x["scores"][lane] for x in arr) == Counter(stats[lane]), lane, "counts")

    for fw in [*PINS, None]:
        group = [x for x in rows if not fw or x["fw"] == fw]
        summary = s["frameworks"][fw] if fw else s
        check(group, summary["total"])
        for section in SECTIONS:
            check([x for x in group if x["section"] == section], summary["scopes"][section])
        require(summary["core"] == summary["scopes"]["Test-API"], "incorrect core count")
    for name, length in [
        ("matrix", len(rows)),
        ("durchlaeufe", len(d["cases"]) * 9),
        ("ausgeschlossen", len(d["excluded"])),
        ("originaldateien", len(d["upstream"])),
    ]:
        with (OUT / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=";")
            columns = next(reader)
            n = 0
            for line in reader:
                require(len(line) == len(columns), name, "width", n)
                require(
                    not any(field.lstrip().startswith(("=", "+", "@")) for field in line),
                    name,
                    "unsafe field",
                    n,
                )
                if name == "matrix":
                    r = rows[n]
                    require(
                        line[:4] == [FW_NAME[r["fw"]], r["version"], r["section"], r["category"]],
                        name,
                        "csv order",
                    )
                    require(line[4].removeprefix("'") == r["key"], name, "API identity")
                    require(
                        line[5:8] == [GRADES[r["scores"][k]][0] for k in ("joint", *NATIVE)],
                        name,
                        "csv score",
                    )
                n += 1
            require(n == length, name, "length")
    html = (OUT / "matrix.html").read_text()
    payload = html.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0]
    require("<" not in payload and json.loads(payload) == d, "bad embedded data")
    require("script src=" not in html, "external script")
    print(
        f"OK: {len(rows)} rows, {len(demand)} linked probes, {len(demand) * 9} phases. All framework, scope, engine and export checks passed."
    )


if __name__ == "__main__":
    verify()
