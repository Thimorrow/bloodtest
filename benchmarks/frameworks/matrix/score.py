"""Score observed contracts without inferring support from names or shared helpers."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
import json
import os
import re
import subprocess as sp

from admission import crosswalk
from audit import validate_baselines, measurements, require, read, NATIVE, clean
from check import DIAGNOSTIC
from inventory import FW_NAME, SECTIONS, registry
from sources import BASE, PINS, ROOT

OUT = BASE / "outputs"
GRADES = {
    "verified": (
        "Bestanden",
        "Alle zugeordneten Varianten erfüllen den Vergleich für Start, Fehler und Reparatur.",
    ),
    "missed": (
        "Falsch grün",
        "Das Original scheitert am eingebauten Fehler. Der native Aufruf meldet Erfolg.",
    ),
    "reversed": (
        "Umgekehrt",
        "Der native Aufruf scheitert vor und nach der Reparatur. Im Fehlerfall meldet er Erfolg.",
    ),
    "partial": ("Teilweise", "Ein Teil der Varianten oder Phasen stimmt. Mindestens eine Abweichung bleibt."),
    "different": ("Abweichend", "Andere Fälle, Ergebnisse, Fehler oder Exitcodes."),
    "unsupported": (
        "Abgewiesen",
        "Der Versuch scheitert an einer nicht unterstützten API, einem Import oder einer anderen Voraussetzung.",
    ),
    "limited": (
        "Begrenzt",
        "Der Aufruf läuft. Mindestens eine relevante Wirkung ist durch den Versuch nicht belegt.",
    ),
    "invalid": ("Referenz offen", "Der Originalrunner lässt den Vergleich in dieser Form nicht zu."),
    "parser": (
        "Parser lehnt ab",
        "Der Konfigurationsschlüssel oder sein übergeordneter Bereich wird ausdrücklich abgewiesen.",
    ),
    "format": ("Format abgewiesen", "Dieser Aufruf akzeptiert das verwendete Konfigurationsformat nicht."),
    "unknown": ("Ungeprüft", "Inventarisiert, aber ohne passenden Verhaltensvergleich."),
}

# An accepted option or the default value alone cannot demonstrate its effect.
LIMITED = {
    "deno": {
        "test.options.sanitizeOps",
        "test.options.sanitizeResources",
        "test.options.sanitizeExit",
        "test.options.permissions",
        "snapshot.msg",
    },
    "node": {"test.options.concurrency", "test.options.plan", "test.options.signal"},
    # The serial probes run in a serial suite and the manual tick mode is the default.
    "vitest": {
        "config.environment",
        "config.allowOnly",
        "vi.unmock",
        "vi.resetConfig",
        "vi.setTimerTickMode",
        "test.sequential",
        "test.serial",
    },
    "jest": {"config.testEnvironment", "jest.setTimerTickMode"},
    "rstest": {
        "rs.unmock",
        "rs.resetConfig",
        "rs.setTimerTickMode",
        "test.sequential",
        "test.serial",
    },
    "bun": {
        "vi.unmock",
        "vi.resetConfig",
        "vi.setTimerTickMode",
        "jest.setTimerTickMode",
        "test.sequential",
        "test.serial",
    },
}
NAMES = {
    "bloodtest": "bloodtest --blood",
    "bloodjs": "bloodjs --test",
    "reference": "Original",
    "joint": "Beide Aufrufe",
}


@lru_cache(maxsize=None)
def cli_name(fw, key, tool):
    if not key.startswith("-"):
        return "Unterbefehl des Originalrunners"
    return crosswalk(fw, key, tool)


def score_contract(c, engine):
    r = c[engine]
    if c["grade"] == "invalid":
        return "invalid"
    if c["reference"]["exits"] == [0, 1, 0] and r["exits"] == [1, 0, 1]:
        return "reversed"
    if (
        c["reference"]["exits"] == [0, 1, 0]
        and r["exits"] == [0, 0, 0]
        and "passed" in r["status"][1]
        and "failed" not in r["status"][1]
    ):
        return "missed"
    if all(r["match"]):
        if re.search(
            r"expects (?:no|one|two|[0-9]+) arguments?|requires? (?:at least )?[0-9]+ arguments?",
            r["reasons"][1],
            re.I,
        ):
            return "partial"
        if c["fw"] != "bun" and "Bun callback timed out" in r["reasons"][1]:
            return "partial"
        if c["limited"] or c["grade"] == "single" or LIMITED.get(c["fw"], set()).intersection(c["keys"]):
            return "limited"
        return "verified"
    evidence = " ".join(r["reasons"])
    if (
        DIAGNOSTIC.search(evidence)
        or "Cannot combine --framework" in evidence
        or "Expected a JS, TS or JSON file, got --" in evidence
    ):
        return "unsupported"
    return "partial" if r["match"][0] or r["match"][2] else "different"


def rollup(grades):
    grades = set(grades)
    if not grades:
        return "unknown"
    if "missed" in grades:
        return "missed"
    if "reversed" in grades:
        return "reversed"
    if len(grades) == 1:
        return next(iter(grades))
    if grades <= {"verified", "limited"}:
        return "limited"
    if grades <= {"parser", "format"}:
        return "parser"
    if grades <= {"different", "unsupported"}:
        return "different"
    if grades <= {"unknown", "parser", "format"}:
        return "unknown"
    return "partial"


def brief(c):
    ref = c["reference"]
    native = c["bloodtest"]
    if c["scores"]["joint"] == "invalid":
        return "Kein belastbarer Referenzlauf. " + ref["reasons"][0].split("\n")[0][:165]
    if c["scores"]["joint"] == "missed":
        lanes = [NAMES[k] for k in NATIVE if c["scores"][k] == "missed"]
        return (
            "Fehler übersehen. " + ", ".join(lanes) + " meldet Erfolg."
            if len(lanes) == 1
            else "Beide nativen Aufrufe übersehen den eingebauten Fehler."
        )
    if c["scores"]["joint"] == "reversed":
        return "Umgekehrte Exitcodes. Das Original meldet 0 / 1 / 0 und die native Prüfung 1 / 0 / 1."
    if c["scores"]["joint"] == "verified":
        return "Testnamen, Status, Fehlerprüfung und Exitcodes stimmen in allen drei Phasen."
    if c["scores"]["joint"] == "limited":
        return "Aufruf und Kontrollfall stimmen. Die Wirkung der Option ist nur teilweise geprüft."
    if "expects no arguments" in native["reasons"][1]:
        return "Der Fehler wird aus einem anderen Grund gemeldet. Die native Prüfung lehnt das Argument ab."
    if c["fw"] != "bun" and "Bun callback timed out" in native["reasons"][1]:
        return "Der Timeout greift. Die Fehlermeldung nennt fälschlich Bun."
    for k in NATIVE:
        n = c[k]
        for j, label in enumerate(("Vorher", "Fehler", "Reparatur")):
            if n["match"][j]:
                continue
            if ref["status"][j] != n["status"][j] or ref["titles"][j] != n["titles"][j]:
                if c["scores"][k] != "unsupported":
                    return f"{label} · Fallauswahl oder Status weicht ab ({NAMES[k]})."
            if n["reasons"][j]:
                return f"{label} · " + clean(
                    re.sub(r"^surface\.[\w.]+ > (bt[0-9a-f]+: )?(line \d+: )?", "", n["reasons"][j]), 156
                )
            return f"{label} · Exit {n['exits'][j]}, Original {ref['exits'][j]} ({NAMES[k]})."
    return "Einzelbelege öffnen."


def stats(rows):
    results = {}
    valid = [r for r in rows if r["comparable"]]
    for key in (*NATIVE, "joint"):
        c = Counter(r["scores"][key] for r in rows)
        results[key] = {grade: c[grade] for grade in GRADES}
    return dict(
        total=len(rows),
        attempted=sum(bool(r["cases"]) for r in rows),
        comparable=len(valid),
        named=sum(r["live"] for r in rows),
        declared=sum(r["types"] for r in rows),
        **results,
    )


def original_stats(files):
    counts = Counter(state for f in files for titles, state in f["reference"]["cases"])
    return dict(
        files=len(files),
        matched=sum(x["match"] for x in files),
        **{s: counts[s] for s in ("passed", "failed", "skipped")},
        cancelled=sum(f["reference"].get("cancelled", 0) for f in files),
        suiteErrors=sum(f["reference"].get("suite_errors", 0) for f in files),
    )


def describe(items):
    core = [x for x in items if x["section"] == "Test-API"]
    return dict(
        total=stats(items),
        core=stats(core),
        scopes={s: stats([x for x in items if x["section"] == s]) for s in SECTIONS},
        categories={
            k: stats([x for x in core if x["category"] == k]) for k in sorted({x["category"] for x in core})
        },
    )


def profile():
    versions, originals, controls = validate_baselines()
    data, counts = measurements()
    rows, excluded = registry()
    admissions = read(BASE / "admission.json")
    for item in admissions:
        row = rows[item["fw"], item["key"]]
        row["parser"] = {k: item[k] for k in NATIVE}
    links = defaultdict(list)
    for ident, c in data.items():
        c["scores"] = {k: score_contract(c, k) for k in NATIVE}
        c["scores"]["joint"] = rollup(c["scores"].values())
        c["short"] = brief(c)
        for key in c["keys"]:
            require((c["fw"], key) in rows, c["fw"], key, "missing inventory entry")
            links[(c["fw"], key)].append(ident)
    for (fw, key), row in rows.items():
        row["cases"] = ids = links[fw, key]
        if row["section"] in ("Test-API", "Testoptionen", "Abläufe"):
            require(ids, fw, key, "no probe")
        row["comparable"] = bool(ids) and all(data[i]["grade"] != "invalid" for i in ids)
        row["scores"] = {}
        if row["section"] == "CLI":
            row["cli"] = {k: cli_name(fw, key, k) for k in NATIVE}
        for engine in NATIVE:
            if ids:
                grade = rollup(data[i]["scores"][engine] for i in ids)
            else:
                state = row.get("parser", {}).get(engine, {}).get("state")
                grade = {"key": "parser", "format": "format"}.get(state, "unknown")
            row["scores"][engine] = grade
        row["scores"]["joint"] = rollup(row["scores"].values())
        row["reason"] = ""
        if ids:
            candidates = sorted(
                (data[i] for i in ids),
                key=lambda c: [
                    "missed",
                    "reversed",
                    "invalid",
                    "different",
                    "unsupported",
                    "partial",
                    "limited",
                    "verified",
                ].index(c["scores"]["joint"]),
            )
            row["reason"] = candidates[0]["short"]
        elif row["section"] == "CLI":
            row["reason"] = "Nur Abgleich mit der Hilfe. " + row["cli"]["bloodtest"]
        elif "parser" in row:
            row["reason"] = next(
                (row["parser"][k]["message"] for k in NATIVE if row["parser"][k]["state"] != "no-verdict"),
                "Der Testwert null erlaubt keine Aussage zur Wirkung.",
            )
        if not row["reason"]:
            row["reason"] = GRADES[row["scores"]["joint"]][1]
        for k in (*NATIVE, "joint"):
            require(row["comparable"] or row["scores"][k] != "verified", fw, key, "unearned pass")
    items = sorted(
        rows.values(),
        key=lambda x: (SECTIONS.index(x["section"]), list(PINS).index(x["fw"]), x["key"].lower(), x["key"]),
    )
    summary = describe(items)
    summary["frameworks"] = {}
    for fw in PINS:
        scope = describe([x for x in items if x["fw"] == fw])
        scope["originals"] = original_stats([x for x in originals if x["api"] == fw])
        scope["controls"] = original_stats([x for x in controls if x["api"] == fw])
        summary["frameworks"][fw] = scope
    summary["originals"] = original_stats(originals)
    summary["controls"] = original_stats(controls)
    summary["runs"] = dict(counts)
    summary["families"] = dict(Counter(c["kind"] for c in data.values()))
    summary["contracts"] = dict(Counter(c["scores"]["joint"] for c in data.values()))
    summary["admission"] = {k: dict(Counter(x[k]["state"] for x in admissions)) for k in NATIVE}
    meta = dict(
        created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        base=sp.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        tree=(BASE / "tree").read_text().strip() if (BASE / "tree").is_file() else "",
        patch=os.environ.get("PATCH_SHA256", ""),
        system=sp.check_output(["uname", "-sm"], text=True).strip(),
        versions=versions,
        names=FW_NAME,
        pins={fw: {k: v for k, v in x.items() if k != "files"} for fw, x in PINS.items()},
        scopes=SECTIONS,
        engines=NAMES,
        legend=GRADES,
    )
    return dict(
        meta=meta,
        stats=summary,
        rows=items,
        cases=data,
        excluded=excluded,
        upstream=originals,
        controls=controls,
    )


def save():
    OUT.mkdir(exist_ok=True, parents=True)
    data = profile()
    for name, value in [("matrix", data), ("statistik", data["stats"])]:
        (OUT / (name + ".json")).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    s = data["stats"]
    for name, scope in [*s["frameworks"].items(), ("alle", s)]:
        row = scope["core"]
        print(
            name,
            row["total"],
            row["comparable"],
            row["bloodtest"]["verified"],
            row["bloodjs"]["verified"],
            {k: v for k, v in row["joint"].items() if v},
        )
    for name, item in s["scopes"].items():
        print(
            name,
            item["total"],
            item["comparable"],
            item["bloodtest"]["verified"],
            item["bloodjs"]["verified"],
            item["joint"]["verified"],
        )
    for k in ("runs", "contracts", "originals", "controls", "families", "admission"):
        print(k, s[k])
    return data


if __name__ == "__main__":
    save()
