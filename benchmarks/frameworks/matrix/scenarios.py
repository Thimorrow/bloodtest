"""Contracts requiring file isolation, multiple registrations or runner options."""

from probes import PINS, header, surface, EXPECT
from sources import BASE, sha, RUNNERS
from check import PHASES, ENGINES, invoke, DIAGNOSTIC
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import argparse
import json
import re

SCENARIOS = []
DEFAULT = """import {defect} from './data.mjs';
function verify(v){ if(!v) throw Error("BT_CONTRACT") }
const pick=(ok,bad)=>defect?bad:ok;
"""


def add(
    fw,
    keys,
    code,
    label,
    group="selection",
    imports="",
    extra=None,
    variant="",
    want_negative=True,
    extra_files=None,
    globals=False,
):
    if isinstance(keys, str):
        keys = [keys]
    code = ("" if globals else header(fw, imports) + "\n") + DEFAULT + code + "\n"
    s = dict(
        fw=fw,
        keys=keys,
        code=code,
        label=label,
        group=group,
        extra=extra or {},
        variant=variant,
        negative=want_negative,
        files=extra_files or {},
    )
    s["id"] = "s" + sha(json.dumps(s, sort_keys=True).encode())[:15]
    SCENARIOS.append(s)


def observed(rows):
    by = {}
    for title, status in rows:
        by.setdefault(tuple(title), []).append(status)
    return by


def execute(s, out, reuse=False):
    loc = out / s["fw"] / s["id"]
    loc.mkdir(exist_ok=True, parents=True)
    cjs = s["extra"].get("cjs", False)
    file = "surface.test.cjs" if cjs else "surface.test.mjs"
    code = s["code"]
    if cjs:
        code = code.replace("import {defect} from './data.mjs';", "const {defect}=require('./data.cjs');")
    data = code.encode()
    (loc / file).write_bytes(data)
    for name, value in s["files"].items():
        (loc / name).write_text(value)
    record = loc / "summary.json"
    if record.is_file() and reuse:
        info = json.loads(record.read_text())
        assert info["hash"] == sha(data)
        return info
    runs = {}
    for phase in PHASES:
        segment = loc / phase
        segment.mkdir(exist_ok=True)
        dependency = ("export const defect = " + ("true" if phase == "bad" else "false") + ";\n").encode()
        depname = "data.cjs" if cjs else "data.mjs"
        if cjs:
            dependency = dependency.replace(b"export const defect = ", b"exports.defect = ")
        (segment / depname).write_bytes(dependency)
        runs[phase] = r = {}
        for engine in ENGINES:
            with TemporaryDirectory() as w:
                work = Path(w)
                (work / "package.json").write_text('{"type":"module"}')
                (work / file).write_bytes(data)
                (work / depname).write_bytes(dependency)
                for name, value in s["files"].items():
                    (work / name).write_text(value)

                def modify(fw, key, cmd, folder, stage):
                    args = s["extra"].get(key, s["extra"].get("native", []) if key != "reference" else [])
                    if s["extra"].get("discovery"):
                        if key == "reference" and fw == "jest":
                            return [*cmd[: cmd.index("--config")], *args, "--json"]
                        return [*cmd[:-1], *args]
                    if key == "reference" and fw == "node" and args:
                        return [cmd[0], *args, *cmd[1:]]
                    if key == "reference" and fw == "mocha" and "--ui" in args:
                        idx = cmd.index("--ui")
                        cmd = cmd[:idx] + cmd[idx + 2 :]
                    if key != "reference" and "--config" in args and fw == "jest":
                        return [*cmd[:-1], *args]
                    return [*cmd[:-1], *args, cmd[-1]]

                runners = RUNNERS
                if s["extra"].get("withProvider"):
                    runners = BASE / "browser/node_modules"
                    for pkg in ("vitest", "@vitest/browser-preview"):
                        if (
                            json.loads((runners / pkg / "package.json").read_text())["version"]
                            != PINS["vitest"]["tag"][1:]
                        ):
                            raise ValueError("Vitest reference provider version mismatch")
                r[engine] = invoke(s["fw"], file, engine, phase, work, segment, modify, runners)
                if (work / file).read_bytes() != data or (work / depname).read_bytes() != dependency:
                    r[engine]["changed"] = True
                if engine != "reference" and (work / "node_modules").exists():
                    raise ValueError("unexpected dependencies")
    info = {"scenario": s, "hash": sha(data), "runs": runs}
    record.write_text(json.dumps(info, indent=2, ensure_ascii=False))
    return info


def grade_case(info):
    runs = info["runs"]
    s = info["scenario"]
    orig = [run["reference"] for run in runs.values()]
    # Validate that the reference exercises a control case and reports the injected defect.
    valid = all(not o.get("error") and not o.get("changed") and len(o["rows"]) > 0 for o in orig)
    valid = (
        valid
        and orig[0]["exit"] == orig[2]["exit"] == 0
        and observed(orig[0]["rows"]) == observed(orig[2]["rows"])
    )
    if s["negative"]:
        valid = (
            valid
            and orig[1]["exit"] > 0
            and (s["extra"].get("late") or any(v == "failed" for t, v in orig[1]["rows"]))
        )
    if s["extra"].get("reason") == "timeout":
        valid = valid and orig[1].get("timeout", False)
    elif s["negative"] and not s["extra"].get("late") and "test.only.failing" not in s["keys"]:
        valid = valid and orig[1].get("sentinel", False)
    if s.get("extra", {}).get("reference") and s["group"] == "filter":
        valid = valid and not any("poison" in " ".join(t) and v == "passed" for t, v in orig[0]["rows"])
    item = {
        "fw": s["fw"],
        "keys": s["keys"],
        "variant": s["variant"],
        "id": s["id"],
        "path": s["fw"] + "/" + s["id"],
        "sha256": info["hash"],
        "probe": s["code"],
        "contract": s["label"],
    }
    all_ok = []
    diag = []
    if s["extra"].get("cjs"):
        item["probe"] = s["code"].replace(
            "import {defect} from './data.mjs';", "const {defect}=require('./data.cjs');"
        )
    for key in ENGINES:
        statuses = []
        reasons = []
        passes = []
        exits = []
        titles = []
        for phase in PHASES:
            entry = runs[phase][key]
            ref = runs[phase]["reference"]
            statuses.append(",".join(x[1] for x in entry["rows"]) or "missing")
            titles.append([x[0] for x in entry["rows"]])
            exits.append(entry["exit"])
            reason = " | ".join(entry["errors"]) or entry.get("error", "")
            reasons.append(re.sub(r"/tmp/tmp[^/ ]+/", "", reason)[:380])
            ok = (
                not entry.get("changed")
                and not entry.get("error")
                and observed(ref["rows"]) == observed(entry["rows"])
                and entry["exit"] == ref["exit"]
            )
            if key != "reference":
                counts = Counter(x[1] for x in ref["rows"])
                if s["extra"].get("late") and phase == "bad" and counts["failed"] == 0:
                    counts["failed"] = 1
                ok = (
                    ok
                    and entry.get("files") == s["extra"].get("fileCount", 1)
                    and entry.get("counts") == [counts[x] for x in ("passed", "failed", "skipped")]
                )
                if phase == "bad" and s["negative"]:
                    signature = "Failing test passed" if "test.only.failing" in s["keys"] else "BT_CONTRACT"
                    matched = signature in reason
                    if s["extra"].get("reason") == "only":
                        matched = "only" in reason.lower()
                    if s["extra"].get("reason") == "timeout":
                        matched = bool(re.search(r"timed? ?out|timeout|deadline", reason, re.I))
                    ok = ok and bool(reason) and not DIAGNOSTIC.search(reason) and matched
                elif ref["exit"] == 0:
                    ok = ok and not reason
                diag.append(reason)
                all_ok.append(bool(ok))
            passes.append(bool(ok))
        item[key] = dict(status=statuses, reasons=reasons, match=passes, exits=exits, titles=titles)
    if not valid:
        grade = "invalid"
    elif all(all_ok):
        grade = "verified" if s["negative"] and not s["extra"].get("limited") else "single"
    elif any(item[k]["match"][0] or item[k]["match"][2] for k in ENGINES[1:]):
        grade = "partial"
    elif DIAGNOSTIC.search(" | ".join(diag)):
        grade = "unsupported"
    else:
        grade = "different"
    item["grade"] = grade
    return item


def selection():
    for fw in PINS:
        test = {"mocha": "it", "deno": "Deno.test"}.get(fw, "test")
        body = "t=>{verify(!defect);t.pass()}" if fw == "ava" else "()=>{verify(!defect)}"
        poison = 't=>{t.fail("POISON")}' if fw == "ava" else '()=>{throw Error("POISON")}'
        normal = f'{test}("control",{body});'
        a = surface(fw, "test" if fw != "mocha" else "it")
        for mode in ("skip", "todo", "ignore", "skipIf", "runIf", "if", "todoIf"):
            if mode not in a:
                continue
            call = f"{test}.{mode}" + (
                {"skipIf": "(true)", "runIf": "(false)", "if": "(false)", "todoIf": "(true)"}.get(mode, "")
            )
            params = '"inactive"' if mode == "todo" else f'"inactive",{poison}'
            if fw == "node" and mode == "todo":
                params = '"inactive",()=>{}'
            add(
                fw,
                test + "." + mode,
                f"{call}({params});\n" + normal,
                "Inaktiven Fall und laufende Kontrolle unterscheiden",
            )
        if "only" in a and fw != "deno":
            extra = {"reference": ["--test-only"]} if fw == "node" else {}
            add(
                fw,
                test + ".only",
                f'{test}("inactive",{poison});\n{test}.only("control",{body});',
                "Exklusive Auswahl mit absichtlich fehlerhaftem Nachbarfall",
                extra=extra,
            )
        if fw == "ava":
            add(
                fw,
                "test.macro",
                'const m=test.macro({ title:n=>n+" macro",exec(t,n){verify(n===pick(7,8));t.pass()} });test("control",m,7);',
                "Makroparameter und Testtitel",
            )
            continue
        if fw == "deno":
            add(
                fw,
                "t.step",
                'Deno.test("parent",async t=>{await t.step("child",()=>{verify(!defect)})});',
                "Fehler eines Untertests an den Elternfall weitergeben",
            )
        if fw == "node":
            add(
                fw,
                "t.test",
                'test("parent",async t=>{await t.test("child",()=>{verify(!defect)})});',
                "Fehler eines Untertests an den Elternfall weitergeben",
            )
            for k in ("skip", "todo"):
                add(
                    fw,
                    "t." + k,
                    f'test("inactive",t=>t.{k}("later"));' + normal,
                    "Status im laufenden Test ändern",
                )
            for k in ("before", "beforeEach", "after", "afterEach"):
                if k.startswith("before"):
                    code = f'test("parent",async t=>{{let n=0;t.{k}(()=>{{n++}});await t.test("child",()=>{{verify(n===pick(1,2))}})}});'
                else:
                    code = f'test("parent",async t=>{{let n=0;t.{k}(()=>{{verify(n===pick(1,2))}});await t.test("child",()=>{{n++}})}});'
                add(fw, "t." + k, code, "Lokalen Hook mit einem Untertest ausführen")
        if fw in ("vitest", "rstest"):
            add(
                fw,
                "t.skip",
                'test("inactive",({skip})=>{skip();throw Error("POISON")});' + normal,
                "Dynamischen Skip samt Abbruch des Testkörpers prüfen",
            )
        if fw == "mocha":
            add(
                fw,
                "this.skip",
                'it("inactive",function(){this.skip();throw Error("POISON")});' + normal,
                "Dynamische Pending-Markierung mit Abbruch",
            )
        for group in ("describe", "test"):
            obj = "describe" if group == "describe" else test
            props = surface(fw, group)
            for k in ("each", "for"):
                if k not in props:
                    continue
                head = f"{obj}.{k}([1,2])"
                row = "verify(n===1 || (n===2 && !defect))"
                cb = f"n=>{{{row}}}" if group == "test" else f'n=>{{{test}("leaf",()=>{{{row}}})}}'
                add(
                    fw,
                    obj + "." + k,
                    f'{head}("n=%i",{cb});',
                    "Zwei Parameterzeilen mit individuellen Ergebnissen",
                    imports="describe" if group == "describe" else "",
                )
        if fw != "deno":
            for k in ("skip", "only", "todo", "runIf", "if", "skipIf"):
                if k not in surface(fw, "describe"):
                    continue
                cond = {"runIf": "(false)", "skipIf": "(true)", "if": "(false)"}.get(k, "")
                chosen = k == "only"
                fn = body if chosen else poison
                other = f'{test}("inactive",{poison});' if chosen else normal
                extra = {"reference": ["--test-only"]} if fw == "node" and chosen else {}
                cmd = f'describe.{k}{cond}("group",()=>{{{test}("inside",{fn})}});' + other
                add(
                    fw,
                    "describe." + k,
                    cmd,
                    "Auswahl einer Gruppe einschließlich der enthaltenen Fälle",
                    imports="describe",
                    extra=extra,
                )
        if fw in EXPECT:
            if fw in ("vitest", "rstest", "bun"):
                add(
                    fw,
                    "test.extend",
                    'const scoped=test.extend({price:3});scoped("control",({price})=>{verify(price===pick(3,4))});',
                    "Konstante Fixture in den Test einfügen",
                    group="fixtures",
                )
                add(
                    fw,
                    "test.extend",
                    'const q=[]; const scoped=test.extend({x:async ({},use)=>{q.push(1); await use(2);q.push(3)}});scoped("use",({x})=>{q.push(x)});test("control",()=>{verify(q.join("")===pick("123","132"))});',
                    "Asynchrone Bereitstellung und Aufräumen",
                    group="fixtures",
                    variant="use",
                )
                for k, cond in [("concurrent", "true"), ("sequential", "false"), ("serial", "false")]:
                    if k not in a:
                        continue
                    if k == "concurrent":
                        cmd = """let started=0;
test.concurrent("one",async()=>{started++; await new Promise(r=>setTimeout(r,45)); verify(started===pick(2,3))});
test.concurrent("two",async()=>{started++; await new Promise(r=>setTimeout(r,45)); verify(started===2)});"""
                    else:
                        cmd = """let finished=false;
test.MODE("one",async()=>{await new Promise(r=>setTimeout(r,10));finished=true});
test.MODE("two",()=>{verify(finished===!defect)});""".replace("MODE", k)
                    add(
                        fw,
                        "test." + k,
                        cmd,
                        "Echte zeitliche Überlappung"
                        if k == "concurrent"
                        else "Serielle Ausführung nach einem Timer",
                        group="scheduling",
                    )
            for key in ("fit", "xit", "xtest", "xdescribe", "fdescribe"):
                if key not in surface(fw, "exports"):
                    continue
                if key == "fit":
                    code = f'fit("control",{body});test("inactive",{poison})'
                elif key == "fdescribe":
                    code = f'fdescribe("group",()=>{{test("control",{body})}});test("inactive",{poison})'
                elif key == "xdescribe":
                    code = f'xdescribe("group",()=>{{test("inactive",{poison})}});' + normal
                else:
                    code = f'{key}("inactive",{poison});' + normal
                add(fw, key, code, "Kurzform der Testauswahl", imports=key, variant="Auswahl")
    # Explicit globals are required for Mocha's non-ESM interface aliases.
    for title in ("xit", "xspecify", "xcontext", "xdescribe", "specify", "context"):
        if title in ("xcontext", "xdescribe"):
            code = title + '("group",()=>it("inactive",()=>verify(false)));it("control",()=>verify(!defect));'
        elif title in ("xit", "xspecify"):
            code = title + '("inactive",()=>verify(false));it("control",()=>verify(!defect));'
        elif title == "context":
            code = 'context("group",()=>{it("control",()=>verify(!defect))});'
        else:
            code = 'specify("control",()=>verify(!defect));'
        add("mocha", title, code, "Globale BDD-Kurzform", globals=True, variant="BDD globals")
    for key in ["test", "suite", "setup", "teardown", "suiteSetup", "suiteTeardown"]:
        if key in ["test", "suite"]:
            code = 'suite("cart",()=>{test("control",()=>verify(!defect))});'
        elif key in ("setup", "suiteSetup"):
            code = "let n=0;" + key + '(()=>{n++});test("control",()=>verify(n===pick(1,2)));'
        else:
            code = "let n=0;" + key + '(()=>{n++});suite("basket",()=>{test("control",()=>verify(!defect))});'
        if key in ("teardown", "suiteTeardown"):
            continue
        add(
            "mocha",
            "tdd." + key,
            code,
            "TDD-Oberfläche mit Mocha-Globals",
            globals=True,
            extra={"reference": ["--ui", "tdd"]},
        )


def collect():
    selection()
    from behavior import expand

    expand(add)
    from projects import add_projects

    add_projects(add)
    from modules import module_probes

    module_probes(add)
    from option_probes import workflows

    workflows(add)
    return SCENARIOS


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--group", nargs="+")
    parser.add_argument("--api", nargs="+")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--reuse", action="store_true")
    args = parser.parse_args()
    out = BASE / args.name
    out.mkdir(exist_ok=True, parents=True)
    selected = [
        s
        for s in collect()
        if (not args.api or s["fw"] in args.api) and (not args.group or s["group"] in args.group)
    ]
    print(len(selected), "scenarios", flush=True)

    def runner(s):
        item = grade_case(execute(s, out, args.reuse))
        print(
            s["fw"],
            s["keys"][0],
            item["grade"],
            item["reference"]["exits"],
            item["bloodtest"]["exits"],
            flush=True,
        )
        return item

    with ThreadPoolExecutor(args.jobs) as pool:
        results = list(pool.map(runner, selected))
    print(dict(Counter(row["grade"] for row in results)))
    (out / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
