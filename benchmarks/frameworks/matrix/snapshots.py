"""Generate each golden file with its own runner, then freeze it for all three paths."""

from sources import BASE, sha
from probes import EXPECT, header, surface
from check import PHASES, ENGINES, DIAGNOSTIC, invoke
from tempfile import TemporaryDirectory
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
import re


def cases():
    cases = []

    def item(fw, keys, code, label, imp="", name=""):
        source = header(fw, imp) + '\nimport {defect} from "./data.mjs";\n' + code + "\n"
        ident = sha(source.encode())[:15]
        cases.append(dict(fw=fw, keys=keys, code=source, contract=label, id="snap" + ident, variant=name))

    for fw in EXPECT:
        for method in (
            "toMatchSnapshot",
            "matchSnapshot",
            "toThrowErrorMatchingSnapshot",
            "toMatchFileSnapshot",
        ):
            if method not in surface(fw, "matcher"):
                continue
            call = {
                "toMatchSnapshot": "expect({n:defect?8:7}).toMatchSnapshot()",
                "matchSnapshot": "expect({n:defect?8:7}).matchSnapshot()",
                "toThrowErrorMatchingSnapshot": 'expect(()=>{throw Error(defect?"wrong":"right")}).toThrowErrorMatchingSnapshot()',
                "toMatchFileSnapshot": 'await expect(defect?"wrong":"right").toMatchFileSnapshot("./value.txt")',
            }[method]
            item(
                fw,
                ["expect()." + method],
                'test("amount",async()=>{' + call + ";});",
                "Gespeicherten Referenzwert lesen und Abweichung erkennen",
                "expect",
            )
        item(
            fw,
            ["expect.addSnapshotSerializer"],
            """expect.addSnapshotSerializer({test:v=>v&&v.bt===true,print:v=>"CART#"+v.amount});
test("amount",()=>{expect({bt:true,amount:defect?8:7}).toMatchSnapshot()});""",
            "Eigene Serialisierung auf eine Referenzdatei anwenden",
            "expect",
        )
    item(
        "node",
        ["t.assert.snapshot"],
        'test("amount",t=>t.assert.snapshot({n:defect?8:7}));',
        "Node-Snapshot prüfen",
    )
    item(
        "node",
        ["t.assert.fileSnapshot"],
        'test("amount",t=>t.assert.fileSnapshot({n:defect?8:7},"./value.txt"));',
        "Snapshot mit Dateinamen prüfen",
    )
    item(
        "node",
        ["snapshot.setDefaultSnapshotSerializers"],
        """snapshot.setDefaultSnapshotSerializers([v=>"count="+v.n]);test("amount",t=>t.assert.snapshot({n:defect?8:7}));""",
        "Eigenen Snapshot-Serializer festlegen",
        "snapshot",
    )
    item(
        "node",
        ["snapshot.setResolveSnapshotPath"],
        """snapshot.setResolveSnapshotPath(p=>p+".custom.snap");test("amount",t=>t.assert.snapshot({n:defect?8:7}));""",
        "Speicherort einer Snapshot-Datei anpassen",
        "snapshot",
    )
    item(
        "deno",
        ["t.assertSnapshot"],
        'Deno.test("amount",async t=>{await t.assertSnapshot({n:defect?8:7})});',
        "Deno-Snapshot prüfen",
    )
    for k, v in {
        "name": '"basket"',
        "dir": '"snapshots"',
        "path": '"cart.snap"',
        "serializer": 'v=>"count="+v.n',
        "msg": '"Incorrect amount"',
    }.items():
        item(
            "deno",
            ["snapshot." + k],
            'Deno.test("amount",async t=>{await t.assertSnapshot({n:defect?8:7},{' + k + ":" + v + "})});",
            "Snapshot-Option " + k + " mit eigener Datei prüfen",
        )
    item("ava", ["t.snapshot"], 'test("amount",t=>t.snapshot({n:defect?8:7}));', "AVA-Snapshot prüfen")
    return cases


def run(item):
    fw = item["fw"]
    root = BASE / "snapshots"
    loc = root / fw / item["id"]
    loc.mkdir(exist_ok=True, parents=True)
    file = "surface.test.mjs"
    data = item["code"].encode()
    (loc / file).write_bytes(data)
    artifact = {}
    results = {}
    for phase in ["prepare"] + PHASES:
        segment = loc / phase
        segment.mkdir(exist_ok=True)
        dependency = ("export const defect = " + ("true" if phase == "bad" else "false") + ";\n").encode()
        (segment / "data.mjs").write_bytes(dependency)
        results[phase] = r = {}
        for engine in ["reference"] if phase == "prepare" else ENGINES:
            with TemporaryDirectory() as w:
                work = Path(w)
                (work / "package.json").write_text('{"type":"module"}')
                (work / file).write_bytes(data)
                (work / "data.mjs").write_bytes(dependency)
                for name, content in artifact.items():
                    (work / name).parent.mkdir(exist_ok=True, parents=True)
                    (work / name).write_bytes(content)

                def modify(fw, key, cmd, folder, stage):
                    if key != "reference":
                        return cmd
                    args = []
                    if fw == "deno":
                        args = ["--allow-read=."]
                    if stage == "prepare":
                        args += ["--test-update-snapshots"] if fw == "node" else ["-u"]
                        if fw == "deno":
                            args += ["--allow-write=."]
                    return [*cmd[:-1], *args, cmd[-1]]

                r[engine] = invoke(fw, file, engine, phase, work, segment, modify)
                assert (work / file).read_bytes() == data and (work / "data.mjs").read_bytes() == dependency
                if phase == "prepare":
                    for path in work.rglob("*"):
                        if (
                            path.is_symlink()
                            or not path.is_file()
                            or path.name in (file, "data.mjs", "package.json", "report.xml", "vitest.json")
                        ):
                            continue
                        if (
                            path.suffix not in (".snap", ".txt", ".md", ".snapshot", ".json", ".cjs", ".mjs")
                            and "snap" not in path.name
                        ):
                            continue
                        if any(p.startswith(".") for p in path.relative_to(work).parts):
                            continue
                        if path.stat().st_size > 100_000:
                            continue
                        name = str(path.relative_to(work))
                        artifact[name] = path.read_bytes()
                        (loc / name).parent.mkdir(exist_ok=True, parents=True)
                        (loc / name).write_bytes(artifact[name])
                else:
                    r[engine]["changed"] = any(
                        not (work / n).exists() or (work / n).read_bytes() != v for n, v in artifact.items()
                    )
    (loc / "summary.json").write_text(json.dumps(results, indent=2))
    report = dict(
        item,
        path=str(loc.relative_to(root)),
        sha256=sha(data),
        probe=item["code"],
        fixtures={k: sha(v) for k, v in artifact.items()},
    )
    for key in ENGINES:
        passed = []
        reasons = []
        status = []
        exits = []
        titles = []
        for phase in PHASES:
            a = results[phase][key]
            expected = "failed" if phase == "bad" else "passed"
            ok = (
                a["exit"] == int(phase == "bad")
                and a["rows"] == [[["amount"], expected]]
                and not a.get("changed")
            )
            reason = " | ".join(a["errors"]) or a.get("error", "")
            if key != "reference":
                ok = (
                    ok
                    and a.get("files") == 1
                    and a.get("counts") == ([0, 1, 0] if phase == "bad" else [1, 0, 0])
                )
                if phase == "bad":
                    ok = (
                        ok
                        and not DIAGNOSTIC.search(reason)
                        and bool(re.search("mismatch|did not match|does not match|expected", reason, re.I))
                    )
                else:
                    ok = ok and not reason
            passed.append(bool(ok))
            reasons.append(re.sub(r"/tmp/tmp[^/ ]+/", "", reason)[:400])
            status.append(",".join(s for t, s in a["rows"]) or "missing")
            exits.append(a["exit"])
            titles.append([t for t, s in a["rows"]])
        report[key] = dict(match=passed, reasons=reasons, status=status, exits=exits, titles=titles)
    if not artifact or not all(report["reference"]["match"]):
        grade = "invalid"
    elif all(all(report[k]["match"]) for k in ENGINES[1:]):
        grade = "verified"
    elif any(report[k]["match"][0] for k in ENGINES[1:]):
        grade = "partial"
    elif any(DIAGNOSTIC.search(s) for s in report["bloodtest"]["reasons"]):
        grade = "unsupported"
    else:
        grade = "different"
    report["grade"] = grade
    print(
        fw,
        item["keys"],
        grade,
        report["reference"]["exits"],
        report["bloodtest"]["exits"],
        list(artifact),
        flush=True,
    )
    return report


if __name__ == "__main__":
    with ThreadPoolExecutor(3) as pool:
        out = list(pool.map(run, cases()))
    (BASE / "snapshots/results.json").write_text(json.dumps(out, indent=2, ensure_ascii=False))
