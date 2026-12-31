"""Assemble the release cohort report without changing any measured verdict."""

from collections import Counter, defaultdict
import argparse
import csv
import json
from pathlib import Path
import re
import shutil
import tarfile

from workspace import Q, HERE, read, sha, cohort, write
from measure_projects import ANSI, aligned, ids, normal, read_ref, read_detail, verdict

LANES = ("upstream", "reference", "plain", "diagnostic", "native")
LABELS = {
    "vitest": "Vitest",
    "jest": "Jest",
    "bun": "Bun",
    "blood": "JavaScriptCore",
    "bloodjs": "BloodJS",
    "hybrid": "Gemischt",
    "ambiguous": "Nicht eindeutig",
    "unresolved": "Keine Auswahl",
}
STATES = {
    "green": "Gleich und grün",
    "red": "Gleicher Fehler",
    "mismatch": "Abweichung",
    "blocked": "Keine belastbare Referenz",
    "changed": "Datei verändert",
    "missing": "Noch offen",
}
SIZES = {"S": "Klein", "M": "Mittel", "L": "Groß"}
AREAS = {
    "utility": "Hilfsbibliothek",
    "ui": "Oberfläche",
    "time": "Zeit und Datum",
    "data": "Daten",
    "api": "API",
    "tooling": "Entwicklungswerkzeug",
}
NOTES = {
    "J11": "Ein Test erzeugt seinen Titel aus der aktuellen Uhrzeit. Der Vergleich behält den Zeitstempel bei.",
    "B12": "Die Prüfung konkurrierender SQLite-Schreibvorgänge schwankte in unabhängigen Durchläufen. Der Test verwendet lokale Daten und einen simulierten Speicher.",
}
RUNTIMES = {
    "V01": "20.15.1",
    "V09": "20.10.0",
    "V12": "26.7.0",
    "V15": "22.24.0",
    "V16": "26.7.0",
    "J17": "24.14.0",
}
BUNS = {"B13": "1.4.5", "B14": "1.4.5"}


def lane_folder(stage, project, lane):
    """A replay inherits the lanes that it did not run from its reference stage."""
    path = Q / "measure" / stage
    folder = path / project / lane
    if not (folder / "result.json").is_file():
        meta = read(path / "binaries.json")
        if meta.get("reference") and (
            lane in ("reference", "upstream") or meta.get("nativeOnly") and lane in ("plain", "diagnostic")
        ):
            return Q / "measure" / meta["reference"] / project / lane
    return folder


def rows_from(stage, project):
    blocked = read(Q / "measure" / stage / project / "verdict.json").get("blocked")
    if blocked:
        return {lane: {"lane": lane, "blocked": blocked} for lane in LANES}
    result = {}
    for lane in LANES:
        folder = lane_folder(stage, project, lane)
        r = read(folder / "result.json")
        if r["lane"] != lane:
            raise ValueError("wrong lane " + project)
        if "consoleDigest" in r and sha((folder / "console.log").read_bytes()) != r["consoleDigest"]:
            raise ValueError("Unexpected console change for " + str(folder))
        result[lane] = r
    return result


def same_bun_console(raw, reference):
    """Check direct test output too. Skip the runner's failure/skip recap."""
    names = {t["file"] for t in reference["tests"]}
    # Tests that share a title must have the same outcomes in the same order.
    expected, observed = defaultdict(list), defaultdict(list)
    for t in reference["tests"]:
        expected[t["file"], " > ".join(t["titles"])].append(t["status"])
    active = None
    statuses = {"pass": "passed", "skip": "skipped", "fail": "failed", "todo": "skipped"}
    for line in ANSI.sub("", raw).splitlines():
        if re.fullmatch(r"\d+ tests? (skipped|failed|todo):", line):
            break
        if line.endswith(":") and line[:-1] in names:
            active = line[:-1]
            continue
        if match := re.match(r"^\((pass|skip|fail|todo)\) (.*)", line):
            title = match[2]
            status = statuses[match[1]]
            if (active, title) not in expected:
                title = re.sub(r" \[[0-9.]+(?:ms|s)\]$", "", title)
            observed[active, title].append(status)
    return bool(expected and observed == expected)


def confirm_error(stage, key, runs):
    ref, detail = runs["reference"], runs["diagnostic"]
    failed = [t for t in ref.get("tests", []) if t["status"] == "failed"]
    if not failed or len(failed) != ref["counts"][1]:
        return False
    if not all(t["titles"][-1] for t in failed):
        return False
    for lane in ("upstream", "plain"):
        folder = lane_folder(stage, key, lane)
        if not (folder / "console.log").exists():
            return False
        raw = ANSI.sub("", (folder / "console.log").read_text(errors="replace"))
        if not all(t["titles"][-1] in raw for t in failed):
            return False
    if not ref["errors"] or not detail["errors"]:
        return False
    # Only credit a complete cause for every failure. A shared suite name
    # or the first line of two different matcher reports is insufficient.
    if len(failed) != 1:
        return False
    cause = " ".join(ANSI.sub("", ref["errors"][0]).split())
    return len(cause) >= 20 and any(cause in " ".join(ANSI.sub("", msg).split()) for msg in detail["errors"])


def validate_lanes(e, stage, runs):
    key = e["id"]
    if not any("cmd" in r for r in runs.values()):
        if read(Q / "setup" / key / "state.json")["ok"]:
            raise ValueError("unexecuted lanes despite a complete setup: " + key)
        return
    if runs["plain"].get("cmd") != ["bloodtest"]:
        raise ValueError("not the ordinary command: " + key)
    if runs["native"].get("cmd") != ["/opt/bin/bloodtest", "--blood", "--json", "--test-ids"]:
        raise ValueError("not the direct BloodJS command: " + key)
    signatures = {r.get("inputDigest") for r in runs.values() if "cmd" in r}
    if not signatures or None in signatures or len(signatures) != 1:
        raise ValueError("inconsistent package inputs: " + key)
    if "tests" in runs["reference"]:
        ref = read_ref(lane_folder(stage, key, "reference") / "results", e["fw"])
        if ref["tests"] != runs["reference"]["tests"]:
            raise ValueError("reference changed: " + key)
    for name in LANES:
        result = runs[name]
        if "cmd" not in result:
            continue
        if result.get("clean") != (not result["changed"] and not result["createdSnapshots"]):
            raise ValueError("inconsistent input state: " + key)
        if "counts" not in result or name == "reference":
            continue
        text = (lane_folder(stage, key, name) / "console.log").read_text(errors="replace")
        parsed = (
            normal(text, e["fw"] if name == "upstream" else None)
            if name in ("plain", "upstream")
            else read_detail(text)
        )
        for k in ("engine", "counts", "files", "tests", "omitted"):
            if result.get(k) != parsed.get(k):
                raise ValueError("different " + k + " in " + key + " " + name)


def cases(runs):
    groups = {}
    for role, idx in [("reference", 0), ("diagnostic", 1), ("native", 2)]:
        for path, project, titles, ordinal, status in ids(runs[role]):
            key = (path, project, titles, ordinal)
            item = groups.setdefault(key, [path, project, list(titles), ordinal, None, None, None])
            item[4 + idx] = status
    return list(groups.values())


def brief(r):
    return {
        k: r[k]
        for k in (
            "cmd",
            "exit",
            "counts",
            "files",
            "engine",
            "consistent",
            "clean",
            "changed",
            "createdSnapshots",
            "omitted",
            "inputDigest",
            "consoleDigest",
            "bloodjsFiles",
            "jscFiles",
        )
        if k in r
    }


def summarize(e, stage, runs, baseline, old=None, strict=True):
    key = e["id"]
    if strict:
        validate_lanes(e, stage, runs)
    runs = {k: aligned(runs["reference"], v) for k, v in runs.items()}
    up, r, p, d, n = [runs[k] for k in LANES]
    v = verdict(r, p, d, n, up)
    if strict:
        stored = read(Q / "measure" / stage / key / "verdict.json")
        stored.pop("blocked", None)
        if stored != {"id": key, **v}:
            raise ValueError("different verdict " + key)
    terminal = None
    if e["fw"] == "bun" and v["resultsMatch"] and p["engine"] == "bun":
        terminal = all(
            same_bun_console((lane_folder(stage, key, lane) / "console.log").read_text(errors="replace"), r)
            for lane in ("upstream", "plain")
        )
    green = v["normal"] and terminal is not False
    red = v["failureMatch"] and terminal is not False and confirm_error(stage, key, runs)
    changed = any(row.get("changed") or row.get("createdSnapshots") for row in (up, r, p, d))
    status = (
        "green"
        if green
        else "red"
        if red
        else "changed"
        if changed
        else "blocked"
        if not v["referenceOK"]
        else "mismatch"
    )
    setup = read(Q / "setup" / key / "state.json")
    directory = Q / "prepare" / key / ("rust" if key == "J08" else "build")
    builds = read(directory / "state.json") if (directory / "state.json").exists() else {}
    runtime = BUNS.get(key, "1.5.0") if e["fw"] == "bun" else RUNTIMES.get(key, "24.22.2")
    version = runtime if e["fw"] == "bun" else setup["version"]
    if key == "V16" and (Q / "staging-retry/release/V16/node_modules/vitest/package.json").is_file():
        version = read(Q / "staging-retry/release/V16/node_modules/vitest/package.json")["version"]
    nativeReason = next(iter(n.get("errors", [])), n.get("blocked", ""))
    if not v["native"] and not nativeReason:
        nativeReason = "IDs, Status, Dateizahl oder Exitcode stimmen nicht vollständig überein."
    return {
        "id": key,
        "repo": e["repo"],
        "framework": e["fw"],
        "size": e["size"],
        "domain": e["domain"],
        "testFiles": e["testFiles"],
        "package": e["package"],
        "version": e["version"],
        "sha": e["sha"],
        "archive": e["sha256"],
        "url": "https://github.com/" + e["repo"] + "/tree/" + e["sha"],
        "script": e["script"],
        "unit": e["unit"],
        "runtime": ("Bun " if e["fw"] == "bun" else "Node ") + runtime,
        "runner": version,
        "manager": setup["manager"] if key != "V16" else "pnpm-1228",
        "locked": setup["locked"],
        "builds": [s["cmd"] for s in builds.get("steps", [])],
        "setupFiles": len(builds.get("generated", {})),
        "api": e["tags"],
        "before": baseline.get("normal"),
        "beforeNative": baseline.get("native"),
        "previousReady": old.get("normal") if old else None,
        "previousNative": old.get("native") if old else None,
        "engine": v["engine"],
        "normal": green,
        "red": red,
        "equal": bool(green or red),
        "status": status,
        "omitted": v["omitted"],
        "native": v["native"],
        "nativeReason": ANSI.sub("", nativeReason)[:222],
        "note": NOTES.get(key, ""),
        "unstable": key == "B12",
        "rawMatch": v["resultsMatch"],
        "directTitleCheck": terminal,
        "missing": v["missing"] if r.get("consistent") else None,
        "extra": v["extra"] if r.get("consistent") else None,
        "nativeMissing": sum((ids(r) - ids(n)).values()) if r.get("consistent") else None,
        "nativeExtra": sum((ids(n) - ids(r)).values()) if r.get("consistent") else None,
        "lanes": {a: brief(b) for a, b in runs.items()},
        "cases": cases(runs),
    }


def stats(rows):
    exact = [r for r in rows if r["equal"]]
    green = [r for r in rows if r["normal"]]
    stat = dict(
        total=len(rows),
        before=sum(r["before"] for r in rows) if all(r["before"] is not None for r in rows) else None,
        beforeNative=sum(r["beforeNative"] for r in rows)
        if all(r["beforeNative"] is not None for r in rows)
        else None,
        equal=len(exact),
        green=len(green),
        red=sum(r["red"] for r in rows),
        previous=sum(bool(r["previousReady"]) for r in rows),
        previousN=sum(r["previousReady"] is not None for r in rows),
        native=sum(r["native"] for r in rows),
        omitted=sum(bool(r["omitted"]) for r in exact),
        engine=dict(Counter(r["engine"] for r in exact)),
        states=dict(Counter(r["status"] for r in rows)),
        built=sum(bool(r["builds"]) for r in rows),
        unlocked=sum(not r["locked"] for r in rows),
        raw=sum(r["rawMatch"] for r in rows),
        terminal=sum(r["directTitleCheck"] is True for r in rows),
        stableWithoutExtraTests=sum(
            r["equal"]
            and not r["unstable"]
            and not any("test:node" in cmd or "test:fuzz" in cmd for cmd in r["omitted"])
            for r in rows
        ),
        stable=sum(r["equal"] and not r["unstable"] for r in rows),
        cleanStable=sum(r["normal"] and not r["unstable"] for r in rows),
    )
    for label, group in [
        ("named", exact),
        ("greenCounts", green),
        ("nativeCounts", [r for r in rows if r["native"]]),
    ]:
        stat[label] = [sum(r["lanes"]["reference"]["counts"][i] for r in group) for i in range(3)]
    return stat


def controls_ok(proof):
    if len(proof["proof"]) != 4:
        raise ValueError("Missing control")
    total = 0
    for scenario, phases in proof["proof"].items():
        if [x["phase"] for x in phases] != ["good", "defect", "repair"]:
            raise ValueError(scenario)
        signatures = set()
        inputs = []
        for phase in phases:
            runs = phase["runs"]
            if set(runs) != set(LANES) | {"standalone"}:
                raise ValueError(scenario)
            bad = int(phase["phase"] == "defect")
            inputs.append(runs["reference"]["inputSha256"])
            for name, r in runs.items():
                total += 1
                signatures.add(r["caseSha256"])
                if r["counts"] != [2 - bad, bad, 1] or r["exit"] != bad or r["inputSha256"] != inputs[-1]:
                    raise ValueError(scenario + " " + name)
                if name not in ("plain", "upstream") and ids(r) != ids(runs["reference"]):
                    raise ValueError("Case drift " + scenario)
        if len(signatures) != 1 or inputs[0] != inputs[2] or inputs[1] == inputs[0]:
            raise ValueError("Fault injection drift")
    return total


def check_builds(builds, controlled):
    native = builds.get("native", builds["plain"])
    # A native-only replay inherits the other lanes from an earlier build.
    if (
        native != controlled
        or builds["plain"] != builds["diagnostic"]
        or (builds["plain"] != native and not builds.get("nativeOnly"))
    ):
        raise ValueError("Control binary mismatch")


def assemble(stage, previous, controls, partial=False):
    base = Q / "measure" / stage
    oldroot = Q / "measure" / previous if previous else None
    initial = Q / "measure/initial/results.json"
    original = {r["id"]: r for r in read(initial)} if initial.is_file() and stage != "initial" else {}
    if original and set(original) != {r["id"] for r in cohort()}:
        raise ValueError("Missing baseline projects")
    proof = read(Q / "controls" / controls / "results.json")
    data = []
    for e in cohort():
        k = e["id"]
        if partial and not (base / k / "verdict.json").exists():
            continue
        old = oldroot / k / "verdict.json" if oldroot else None
        row = summarize(
            e, stage, rows_from(stage, k), original.get(k, {}), read(old) if old and old.exists() else None
        )
        data.append(row)
    if not partial and len(data) != 50:
        raise ValueError("Incomplete study")
    builds = read(base / "binaries.json")
    if not partial:
        check_builds(builds, proof["versions"]["bloodtest"])
    return dict(
        rows=data,
        partial=partial,
        stage=stage,
        controls=controls_ok(proof),
        binaries=builds,
        cohortSha=sha((HERE / "cohort.json").read_bytes()),
        stats=stats(data),
        groups={fw: stats([r for r in data if r["framework"] == fw]) for fw in ("vitest", "jest", "bun")},
        labels=LABELS,
        statusLabels=STATES,
        sizeLabels=SIZES,
        areas=AREAS,
    )


def csv_files(dest, data):
    def safe(x):
        if isinstance(x, str) and x.lstrip().startswith(("=", "-", "+", "@")):
            return "'" + x
        if isinstance(x, bool):
            return "ja" if x else "nein"
        return x

    def output(name, columns, lines):
        with (dest / name).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerow(columns)
            for record in lines:
                writer.writerow([safe(x) for x in record])

    def projects():
        for r in data["rows"]:
            row = [
                r["id"],
                r["repo"],
                LABELS[r["framework"]],
                r["runner"],
                r["runtime"],
                r["size"],
                AREAS[r["domain"]],
                r["testFiles"],
                r["url"],
                r["sha"],
                r["manager"],
                r["locked"],
                r["script"],
                r["unit"],
                r["before"],
                r["previousReady"],
                LABELS[r["engine"]],
                STATES[r["status"]],
                r["normal"],
                r["red"],
                r["equal"],
                r["native"],
                r["unstable"],
                r["directTitleCheck"],
                ", ".join(r["omitted"]),
            ]
            for lane in LANES:
                run = r["lanes"][lane]
                row.extend(
                    [*(run.get("counts") or [None] * 3), run.get("files"), run.get("exit"), run.get("clean")]
                )
            yield [
                *row,
                r["missing"],
                r["extra"],
                r["nativeMissing"],
                r["nativeExtra"],
                r["note"],
                r["nativeReason"],
            ]

    labels = ["Original", "Originalbericht", "bloodtest", "ID-Lauf", "BloodJS"]
    fields = [
        "ID",
        "Projekt",
        "Framework",
        "Runner-Version",
        "Laufzeit",
        "Größe",
        "Bereich",
        "Testdateien bei Auswahl",
        "Quelle",
        "Commit",
        "Installation",
        "Lockdatei",
        "Paketbefehl",
        "Unit-Skript",
        "Erster Lauf grün",
        "Vorher gleicher Aufbau grün",
        "Automatische Engine",
        "Ergebnis",
        "Gleich grün",
        "Gleich rot",
        "Gleich",
        "BloodJS grün",
        "Schwankend",
        "Bun-Konsolentitel identisch",
        "Weitere Schritte ausgelassen",
    ]
    fields.extend(
        a + " " + b
        for a in labels
        for b in ["bestanden", "fehlgeschlagen", "übersprungen", "Dateien", "Exit", "unverändert"]
    )
    fields += [
        "Fehlende Ergebnisse",
        "Zusätzliche Ergebnisse",
        "BloodJS fehlend",
        "BloodJS zusätzlich",
        "Hinweis",
        "Erster BloodJS-Hinweis",
    ]
    output("projekte.csv", fields, projects())
    output(
        "testfaelle.csv",
        [
            "ID",
            "Projekt",
            "Datei",
            "Konfiguration",
            "Titel als JSON",
            "Vorkommen",
            "Original",
            "Bloodtest ID-Lauf",
            "BloodJS",
        ],
        (
            [
                r["id"],
                r["repo"],
                file,
                group,
                json.dumps(titles, ensure_ascii=False),
                index,
                ref,
                default,
                native,
            ]
            for r in data["rows"]
            for file, group, titles, index, ref, default, native in r["cases"]
        ),
    )


def headline(data):
    s = data["stats"]

    def de(n):
        return f"{n:,}".replace(",", ".")

    title = "Zwischenstand" if data["partial"] else "Projektvergleich"
    groups = []
    for fw, g in data["groups"].items():
        if not g["total"]:
            continue
        groups.append(
            f"| {LABELS[fw]} | {g['total']} | {g['green']} | {g['red']} | {g['equal']} | {g['native']} |"
        )
    text = [
        "# " + title + " mit Bloodtest",
        "",
        f"Der Aufruf ohne Argumente stimmt in **{s['equal']} von {s['total']}** gemessenen Projekten beim Ergebnis mit dem Framework überein. "
        f"{s['green']} dieser Projekte sind grün. {s['red']} reproduzieren einen Fehler des Originals. "
        f"Reines BloodJS besteht {s['native']} vollständige Projekte.",
        "",
        "| Framework | Projekte | Gleich grün | Gleich rot | Insgesamt gleich | BloodJS grün |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        *groups,
        "",
        f"Die übereinstimmenden Projekte enthalten {de(s['named'][0])} bestandene, {de(s['named'][1])} fehlgeschlagene und {de(s['named'][2])} übersprungene Testfälle. "
        f"Die {s['native']} komplett grünen BloodJS-Projekte enthalten {de(s['nativeCounts'][0])} bestandene und {de(s['nativeCounts'][2])} übersprungene Fälle.",
        "",
        "## Was diese Zahlen messen",
        "",
        "Die Stichprobe wurde anhand öffentlicher Paketdaten, Versionen und Dateinamen vor dem ersten Projektlauf festgelegt. "
        "Sie gewichtet jedes Projekt gleich. Sie erlaubt keine Hochrechnung auf alle Anwendungen oder alle JavaScript-APIs.",
        "",
        "Die Vergleichsläufe nutzen unveränderte Quellarchive. Fehlende Build-Ausgaben werden aus den beigefügten Skripten in isolierten Kopien erzeugt. "
        "Neue Snapshots und Änderungen an bereits vorhandenen Dateien verhindern eine grüne Bewertung.",
        "",
        "Die Original-CLI und der normale Befehl müssen Dateizahl, Ergebnisse, Skips und Exitcode teilen. "
        "Ein getrennter Diagnoselauf prüft die Dateipfade, Projektzuordnung soweit gemeldet, vollständigen Titel, Vorkommen und den Status jeder Test-ID. "
        f"Bei {s['terminal']} Bun-Projekten wurden auch die Titel in beiden normalen Konsolenausgaben abgeglichen. Die anderen Frameworks nennen häufig nur Summen. "
        "Ein Fehler zählt nur bei derselben fehlgeschlagenen Test-ID, passender Fehlermeldung im strukturierten Bericht, dem Testtitel in beiden Konsolenläufen und gleichem Fehlercode.",
        "",
        f"Von den übereinstimmenden Ergebnissen stammen {sum(s['engine'].get(fw, 0) for fw in ('vitest', 'jest', 'bun'))} aus Projektrunnern, "
        f"{s['engine'].get('bloodjs', 0)} aus reinem BloodJS, {s['engine'].get('blood', 0)} aus JavaScriptCore und {s['engine'].get('hybrid', 0)} aus gemischten Läufen.",
        "",
        f"Bei {s['omitted']} übereinstimmenden Projekten wählt Bloodtest den Framework-Teil eines Paketskripts. "
        "Andere Schritte stehen gesondert in der Tabelle. Für B02 und B03 betrifft das zusätzliche Node-Paketprüfungen, für B06 auch einen separaten Fuzz-Lauf. "
        "Dieser Vergleich bewertet nur den Aufruf des jeweiligen Testframeworks. Er belegt keinen vollständigen Lauf aller Paketaufgaben. "
        f"Ohne schwankende Projekte und ohne Pakete mit separatem Node- oder Fuzz-Test bleiben {s['stableWithoutExtraTests']} Übereinstimmungen.",
        "",
        f"Die Kontrolle umfasst {data['controls']} Prozessaufrufe mit unverändertem Testcode. Ein geänderter Multiplikator verursacht genau einen Fehler. "
        "Der andere Test bleibt grün und ein Test bleibt übersprungen. Die Reparatur stellt exakt die erste Eingabe wieder her.",
        "",
        "## Weitere Paketaufgaben",
        "",
        "Die folgenden Schritte sind bei den genannten Aufrufen ausdrücklich ausgenommen.",
        "",
        *[
            f"- {r['id']} · {r['repo']} · " + ", ".join(f"`{step}`" for step in r["omitted"])
            for r in data["rows"]
            if r["omitted"]
        ],
        "",
        "## Ausnahmen und offene Ergebnisse",
        "",
    ]
    for r in data["rows"]:
        if r["status"] == "green" and not r["unstable"]:
            continue
        why = r["note"] or "Die Rohdaten und die abweichenden IDs stehen in der Projektdetailansicht."
        text.append(f"- [{r['id']} · {r['repo']}]({r['url']}) · {STATES[r['status']]}. {why}")
    if not data["partial"]:
        text += [
            "",
            "## Entwicklung",
            "",
        ]
        if s["before"] is not None:
            text += [
                f"Der erste Lauf erreichte {s['before']}/50 grüne Projektvergleiche und {s['beforeNative']}/50 mit BloodJS. "
                "Zu diesem Zeitpunkt fehlten bei einigen Paketen Build-Artefakte, kompatible Laufzeiten und die zweite direkte Kontrolle des Originalrunners.",
                "",
            ]
        if s["previousN"]:
            text += [
                f"Für {s['previousN']} Projekte wurde der alte Stand zusätzlich mit denselben vorbereiteten Eingaben verglichen. Davon waren {s['previous']} grün. "
                "Der alte Befehl benötigt für die zusätzliche Diagnose einen separaten Build mit Unterstützung für Test-IDs.",
                "",
            ]
        text += [
            f"Nach dem Ausschluss schwankender Vergleiche bleiben {s['stable']} Übereinstimmungen und {s['cleanStable']} grüne Ergebnisse auf dem festen Nenner von 50. "
            "Die Testdateien der einzelnen Pakete wurden weder angepasst noch ersetzt.",
            "",
            "## Datenstand",
            "",
            "Die Läufe erfolgten unter Linux x86-64. Die Projektprozesse verwendeten isolierte Netzwerk- und Arbeitsumgebungen. "
            f"{s['built']} Projekte benötigten einen Build, {s['unlocked']} Installationen erfolgten ohne eine strikt eingefrorene Lockdatei. "
            "Die Dateien projekte.csv, testfaelle.csv und vergleich.json enthalten die Einzelwerte. Die SHA-256-Prüfsummen stehen in SHA256SUMS.",
            "",
            "Der SHA-256-Wert der Stichprobe lautet " + data["cohortSha"] + ".",
            "Der SHA-256-Wert von bloodtest lautet " + data["binaries"]["plain"] + ".",
        ]
        if data["binaries"].get("nativeOnly"):
            text += [
                "Dieser Wert gehört zu den Läufen, die aus der Messung "
                + data["binaries"]["reference"]
                + " übernommen wurden. Nur BloodJS wurde neu gemessen. "
                "Der SHA-256-Wert von bloodtest lautet dafür " + data["binaries"]["native"] + ". "
                "Die Kontrollaufrufe gehören zu diesem neuen Stand.",
            ]
    return "\n".join(text) + "\n"


def materialize(data, folder, controls, oldname=None):
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("Refusing to overwrite an existing report")
    folder.mkdir(exist_ok=True, parents=True)
    for name in ("cohort.json", "cohort.sha256"):
        shutil.copyfile(HERE / name, folder / name)
    write(folder / "vergleich.json", data)
    write(folder / "kontrollen.json", read(Q / "controls" / controls / "results.json"))
    (folder / "Pruefbericht.md").write_text(headline(data))
    csv_files(folder, data)
    for filename, outname in [("projects.html", "projekte.html"), ("summary.html", "ueberblick.html")]:
        template = (HERE / filename).read_text()
        payload = data if filename == "projects.html" else {k: v for k, v in data.items() if k != "rows"}
        js = (
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c")
            .replace(">", "\\u003e")
            .replace("&", "\\u0026")
        )
        if template.count("%%PAYLOAD%%") != 1:
            raise ValueError("Missing HTML data slot")
        (folder / outname).write_text(template.replace("%%PAYLOAD%%", js))
    if not data["partial"]:
        proof = folder / "belege"
        initial = "initial" if data["stats"]["before"] is not None else None
        prior_reference = (
            read(Q / "measure" / oldname / "binaries.json").get("reference") if oldname else None
        )
        reference = data["binaries"].get("reference")
        for stage in dict.fromkeys(x for x in (initial, oldname, prior_reference, reference, data["stage"]) if x):
            base = Q / "measure" / stage
            write(proof / stage / "binaries.json", read(base / "binaries.json"))
            for row in data["rows"]:
                source = base / row["id"]
                if not (source / "verdict.json").exists():
                    continue
                write(proof / stage / row["id"] / "verdict.json", read(source / "verdict.json"))
                for name in LANES:
                    path = source / name / "result.json"
                    if path.exists():
                        value = read(path)
                        out = brief(value)
                        out.update(tests=value.get("tests", []), lane=name)
                        if "blocked" in value:
                            out["incomplete"] = True
                        write(proof / stage / row["id"] / (name + ".json"), out)
        with tarfile.open(folder / "belege.tar.gz", "w:gz") as f:
            for path in sorted(proof.rglob("*.json")):
                f.add(path, arcname=path.relative_to(proof).as_posix(), recursive=False)
        shutil.rmtree(proof)
    digests = [
        sha(path.read_bytes()) + "  " + path.name
        for path in sorted(folder.iterdir())
        if path.is_file() and path.name != "SHA256SUMS"
    ]
    (folder / "SHA256SUMS").write_text("\n".join(digests) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage")
    parser.add_argument("--previous")
    parser.add_argument("--controls", required=True)
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = assemble(args.stage, args.previous, args.controls, args.partial)
    materialize(data, args.output, args.controls, args.previous)
    print(json.dumps(data["stats"], ensure_ascii=False))


if __name__ == "__main__":
    main()
