"""Produce a German offline viewer, CSV files, chat chart and a short report."""

import csv
from html import escape
import json
from pathlib import Path

from audit import NATIVE, read, require, ENGINES
from score import OUT, NAMES, GRADES, FW_NAME, PINS

HERE = Path(__file__).parent


def pct(x):
    return (
        ("%.1f" % (100 * x["joint"]["verified"] / x["comparable"])).replace(".", ",") + " %"
        if x["comparable"]
        else "offen"
    )


def num(x):
    return f"{x:,}".replace(",", ".")


def csv_file(name, headers, rows):
    # Excel on a German locale uses semicolon as its list separator.
    def safe(x):
        if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + x
        return x

    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";", quoting=csv.QUOTE_MINIMAL)
        writer.writerow(headers)
        for row in rows:
            require(len(row) == len(headers), name, "incorrect column count")
            writer.writerow([safe(x) for x in row])


def exports(data):
    def detail(row):
        return [
            FW_NAME[row["fw"]],
            row["version"],
            row["section"],
            row["category"],
            row["key"],
            *[GRADES[row["scores"][k]][0] for k in ("joint", *NATIVE)],
            row["reason"],
            len(row["cases"]),
            "ja" if row["comparable"] else "nein",
            "ja" if row["types"] else "",
            "ja" if row["live"] else "",
            "ja" if row["docs"] else "",
            " | ".join(row["origins"]),
            " | ".join(row["tags"]),
            " | ".join(row["notes"]),
            *[row.get("parser", {}).get(k, {}).get("message", "") for k in NATIVE],
            *[row.get("cli", {}).get(k, "") for k in NATIVE],
            " | ".join(row["cases"]),
            " | ".join(row["sources"]),
            row.get("help", ""),
        ]

    csv_file(
        "matrix.csv",
        [
            "Framework",
            "Version",
            "Bereich",
            "Kategorie",
            "Name",
            "Beide Aufrufe",
            NAMES["bloodtest"],
            NAMES["bloodjs"],
            "Befund",
            "Anzahl Varianten",
            "Wertbar",
            "In Typdefinition",
            "Zur Laufzeit erfasst",
            "In Dokumentation oder Hilfe",
            "Herkunft",
            "Kennzeichnung",
            "Anmerkung",
            "Parser --blood",
            "Parser --test",
            "CLI --blood",
            "CLI --test",
            "Beleg-IDs",
            "Quellen",
            "Hilfe",
        ],
        map(detail, data["rows"]),
    )

    def records():
        for ident, c in data["cases"].items():
            for n, stage in enumerate(("Vorher", "Fehler", "Reparatur")):
                for engine in ENGINES:
                    run = c[engine]
                    yield [
                        FW_NAME[c["fw"]],
                        " | ".join(c["keys"]),
                        ident,
                        c["contract"] or c["variant"],
                        stage,
                        NAMES[engine],
                        run["exits"][n],
                        *run["counts"][n],
                        run["status"][n],
                        json.dumps(run["titles"][n], ensure_ascii=False),
                        run["reasons"][n],
                        GRADES[c["scores"]["joint"]][0],
                        c["location"],
                        c["sha256"],
                    ]

    csv_file(
        "durchlaeufe.csv",
        [
            "Framework",
            "Namen",
            "Beleg-ID",
            "Variante",
            "Phase",
            "Aufruf",
            "Exitcode",
            "Bestanden",
            "Fehler",
            "Skips",
            "Statusfolge",
            "Titelpfade",
            "Fehlerauszug",
            "Vergleich",
            "Belegpfad",
            "SHA-256",
        ],
        records(),
    )
    csv_file(
        "originaldateien.csv",
        [
            "Framework",
            "Version",
            "Datei",
            "SHA-256",
            "Testeinträge",
            "Bestanden",
            "Fehler",
            "Skips",
            "Suite-Fehler",
            "Abbrüche in Fehlern",
            "Exit Original",
            "Exit --blood",
            "Exit --test",
            "Übereinstimmung",
            "Original",
        ],
        (
            [
                FW_NAME[r["api"]],
                PINS[r["api"]]["tag"],
                r["file"],
                r["sha256"],
                len(r["reference"]["cases"]),
                *[
                    sum(1 for t, s in r["reference"]["cases"] if s == status)
                    for status in ("passed", "failed", "skipped")
                ],
                r["reference"].get("suite_errors", 0),
                r["reference"].get("cancelled", 0),
                *[r[k]["exit"] for k in ENGINES],
                "ja" if r["match"] else "nein",
                f"https://github.com/{PINS[r['api']]['repo']}/blob/{PINS[r['api']]['revision']}/{r['file']}",
            ]
            for r in data["upstream"]
        ),
    )
    csv_file(
        "ausgeschlossen.csv",
        ["Framework", "Objekt", "Name", "Grund"],
        ([FW_NAME[r["fw"]], r["object"], r["member"], r["reason"]] for r in data["excluded"]),
    )


def html(data):
    # Inert data block. Do not interpret inputs from runner output as markup.
    raw = (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
    )
    template = (HERE / "matrix.html").read_text()
    script = (HERE / "matrix.js").read_text()
    require(template.count("__DATA__") == template.count("__SCRIPT__") == 1, "template")
    body = template.replace("__SCRIPT__", script).replace("__DATA__", raw)
    (OUT / "matrix.html").write_text(body)


def chart(data):
    s = data["stats"]
    c = s["core"]
    top = f"""<div class="top"><div><strong>{pct(c)}</strong> <b>der geprüften Test-API</b></div>
    <div>{num(c["joint"]["verified"])} von {num(c["comparable"])} bestanden</div></div>"""
    lines = []
    for fw, block in s["frameworks"].items():
        x = block["core"]
        p = 100 * x["joint"]["verified"] / x["comparable"] if x["comparable"] else 0
        bad = x["joint"]["missed"] + x["joint"]["reversed"]
        lines.append(f"""<div class="row"><b>{escape(FW_NAME[fw])}</b>
         <div class="bar" aria-hidden="true"><div style="width:{p:.4f}%"></div></div>
         <div class="fraction">{x["joint"]["verified"]} / {x["comparable"]}</div>
         <b class="pct">{pct(x)}</b><span class="{"bad" if bad else "dim"}">{bad}</span></div>""")
    page = (
        """<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
    *{box-sizing:border-box}body{margin:0;color:var(--foreground,#18221f);font:14px/1.45 var(--font-sans,system-ui);font-variant-numeric:tabular-nums}
    .top{display:flex;align-items:baseline;gap:4px 14px;justify-content:space-between;flex-wrap:wrap;margin-bottom:14px}
    .top strong{font-size:27px;color:var(--success,#087654);font-weight:680;letter-spacing:-.7px;margin-right:4px}
    .row{display:grid;grid-template-columns:65px minmax(36px,1fr) 85px 66px 85px;gap:10px;align-items:center;padding:7px 0;border-bottom:1px solid var(--border,#dee4e2);text-align:right}
    .row>:first-child{text-align:left}.head{font-size:12px;padding:4px 0 7px}.head,.dim,.fraction,.foot{color:var(--muted-foreground,#59635e)}
    .row b{font-weight:580}.bar{height:9px;border-radius:3px;overflow:hidden;background:var(--border,#dfe6e2)}
    .bar>div{height:9px;border-radius:3px;background:var(--success,#087654)}.bad{color:var(--destructive,#b52e3e);font-weight:610}
    .foot{font-size:12px;margin:12px 0 0}.fraction{font-size:13px}.pct{white-space:nowrap}
    @media(max-width:500px){body{font-size:13px}.row{grid-template-columns:55px minmax(20px,1fr) 61px 51px 55px;gap:5px}.head,.fraction{font-size:11px}.head{line-height:1.15}.top{margin-bottom:9px}}
    @media(max-width:310px){.bar,.row>:nth-child(2){display:none}.row{grid-template-columns:1fr 54px 48px 45px;gap:3px}.fraction{font-size:10px}}
    </style></head><body>"""
        + top
        + """
    <div class="row head"><span>Framework</span><span></span><span>Bestanden</span><span>Anteil</span><span>Falsch grün</span></div>"""
        + "".join(lines)
        + f"""
    <p class="foot">Beide BloodJS-Aufrufe müssen alle geprüften Varianten bestehen. {c["joint"]["invalid"]} Einträge ohne gültige Referenz sind ausgenommen. „Falsch grün“ bedeutet, dass der eingebaute Fehler unentdeckt blieb.</p></body></html>"""
    )
    (OUT / "ueberblick.html").write_text(page)


def markdown(data):
    m, s = data["meta"], data["stats"]
    c = s["core"]
    files = s["originals"]
    n = s["total"]
    out = [
        "# BloodJS im Vergleich mit acht Testframeworks",
        "",
        f"**{num(c['joint']['verified'])} von {num(c['comparable'])} vergleichbaren Einträgen der Test-API bestanden auf beiden nativen Aufrufen ({pct(c)}).** "
        f"{c['joint']['invalid']} weitere Einträge ließen sich im Original nicht ausführen. "
        f"Bei {c['joint']['missed'] + c['joint']['reversed']} Einträgen bestand eine defekte Variante zu Unrecht. "
        f"Davon lehnten {c['joint']['reversed']} auch die korrekte und die reparierte Variante ab.",
        "",
        f"Stand vom {m['created'][:10]}. Gemessen mit {m['system']}. "
        "Jeder API-Name zählt einmal je Framework. Die Quote gilt für die hier festgelegten Varianten. Sie beschreibt weder den Anteil kompatibler Projekte noch den Implementierungsgrad aller acht Frameworks.",
        "",
        "[Filterbare Matrix](matrix.html) · [CSV](matrix.csv) · [Einzelne Durchläufe](durchlaeufe.csv) · [Rohdaten](matrix.json)",
        "",
        "## Ergebnis pro Framework",
        "",
        "| Framework | Version | Namen | Vergleichbar | Bestanden | Anteil | Falsch grün | Umgekehrt | Abgewiesen | Originaldateien |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for fw, x in s["frameworks"].items():
        r = x["core"]
        v = r["joint"]
        o = x["originals"]
        p = PINS[fw]
        out.append(
            f"| {FW_NAME[fw]} | [{p['tag']}](https://github.com/{p['repo']}/tree/{p['revision']}) | {r['total']} | {r['comparable']} | {v['verified']} | {pct(r)} | {v['missed']} | {v['reversed']} | {v['unsupported']} | {o['matched']}/{o['files']} |"
        )
    out += [
        "",
        "Die Frameworks haben unterschiedlich große Test-APIs. Aliase wie Chai-Sprachketten und alternative Matcher zählen einzeln, sofern sie einen eigenen Namen im Katalog haben. Ein nicht unterstützter Import kann mehrere Versuche blockieren. Daher entspricht die Zahl abgewiesener Einträge keiner Zahl unabhängiger Implementierungsfehler.",
        "",
        "## Was geprüft ist",
        "",
        "| Bereich | Inventar | Versucht | Wertbar | --blood bestanden | --test bestanden | Beide bestanden |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, row in [*s["scopes"].items(), ("Alle Bereiche", n)]:
        out.append(
            f"| {label} | {num(row['total'])} | {num(row['attempted'])} | {num(row['comparable'])} | {row['bloodtest']['verified']} | {row['bloodjs']['verified']} | {row['joint']['verified']} |"
        )
    passes = sum(s["families"].values())
    out += [
        "",
        f"{num(passes)} Prüfbeispiele ergeben {num(s['runs']['reference'] * 3)} Aufrufe mit drei Phasen auf jeweils drei Runnern. Ein Beispiel kann mehrere Inventareinträge abdecken. "
        f"{num(n['total'] - n['attempted'])} Einträge haben noch keinen direkten Wirkungsvergleich. "
        "Ein Wert von 0 bei fehlenden Vergleichsläufen gibt keinen Aufschluss über die Funktionsfähigkeit.",
        "",
        f"Zusätzlich wurden {sum(s['admission']['bloodtest'].values())} Konfigurationsfelder einzeln mit null an die nativen Parser übergeben. "
        f"Bei {s['admission']['bloodtest'].get('key', 0)} davon weist bloodtest den Schlüssel oder seinen übergeordneten Bereich ausdrücklich ab. "
        "bloodjs weist das verwendete Jest-Konfigurationsformat insgesamt ab. Ein anderer oder fehlender Fehler ist kein Nachweis für eine wirksame Option.",
        "",
        "## Wichtigste Risiken",
        "",
    ]
    for label, key in [("Fehler bleiben unentdeckt", "missed"), ("Umgekehrte Ergebnisse", "reversed")]:
        out += ["### " + label, ""]
        matches = 0
        for fw in PINS:
            entries = [
                r
                for r in data["rows"]
                if r["fw"] == fw and r["section"] == "Test-API" and r["scores"]["joint"] == key
            ]
            if entries:
                matches += len(entries)
                out.append(
                    "- **"
                    + FW_NAME[fw]
                    + "** ("
                    + str(len(entries))
                    + ") "
                    + ", ".join(chr(96) + r["key"] + chr(96) for r in entries)
                )
        if not matches:
            out.append("In den geprüften Test-API-Varianten wurde kein solcher Fall beobachtet.")
        out.append("")
    out += [
        "### Ausgewählte Praxisfälle",
        "",
        "| Framework | Prüfung | bloodtest --blood | bloodjs --test |",
        "|---|---|---|---|",
    ]
    by_key = {(a["fw"], a["key"]): a for a in data["rows"]}
    for fw, key in [
        ("vitest", "--project"),
        ("vitest", "workflow.unselectedBrowser"),
        ("vitest", "test.concurrent"),
        ("vitest", "expect().toContain"),
        ("vitest", "expect().true"),
        ("jest", "config.testMatch"),
        ("jest", "jest.useFakeTimers"),
        ("jest", "expect().toMatchSnapshot"),
        ("bun", "vi.fn"),
        ("node", "mock.fn"),
        ("mocha", "this.timeout"),
        ("deno", "Deno.test.only"),
        ("ava", "t.timeout"),
        ("ava", "t.snapshot"),
        ("rstest", "test.concurrent"),
        ("rstest", "rs.fn"),
    ]:
        if (fw, key) in by_key:
            r = by_key[fw, key]
            out.append(
                "| "
                + FW_NAME[fw]
                + " | "
                + chr(96)
                + key
                + chr(96)
                + " | "
                + " | ".join(GRADES[r["scores"][k]][0] for k in NATIVE)
                + " |"
            )
    out += [
        "",
        "Die statischen Projektfälle enthalten Platzhalter, Negation, Setup-Isolation und eine doppelt ausgeführte Datei mit je einem Skip. Die Browserprobe hat einen installierten Vitest-Provider, wählt aber ausschließlich das Node-Projekt. Sie prüft keine Ausführung in einem Browser.",
        "",
        "## Test-API nach Kategorie",
        "",
        "| Kategorie | Vergleichbar | Beide bestanden | Falsch grün | Umgekehrt | Abgewiesen |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for category, r in s["categories"].items():
        out.append(
            "| "
            + category
            + " | "
            + str(r["comparable"])
            + " | "
            + " | ".join(str(r["joint"][g]) for g in ("verified", "missed", "reversed", "unsupported"))
            + " |"
        )
    out += [
        "",
        "## Unveränderte Originaldateien und Fehlerkontrollen",
        "",
        f"- {files['matched']}/{files['files']} ausgewählte, per SHA-256 fixierte Originaldateien stimmen mit beiden nativen Aufrufen überein.",
        f"- {files['passed']} bestandene, {files['failed']} erwartete fehlgeschlagene und {files['skipped']} übersprungene Einträge. Darin steckt {files['cancelled']} als Fehler gezählter Node-Abbruch. Separat kommen {files['suiteErrors']} Jest-Suitefehler hinzu.",
        f"- {s['controls']['matched']}/{s['controls']['files']} Vergleiche mit derselben Warenkorb-Testdatei je Runner. Der korrekte Preis 6 wurde im Produktionsmodul zu 7 geändert und anschließend wieder auf 6 gesetzt. Der Test für den leeren Warenkorb bleibt grün.",
        "",
        "Die 101 Dateien sind eine gezielte Auswahl. Ein erfolgreiches Ergebnis auf diesem Korpus kann mit vielen ungetesteten oder abweichenden Funktionen im API-Katalog einhergehen.",
        "",
        "## Methode und Grenzen",
        "",
        "1. Die Erfassung kombiniert öffentliche Typdeklarationen, Laufzeitnamen, CLI-Hilfe und ausgewählte versionierte Dokumentationsabschnitte. Sie ist vollständig für die aufgelisteten Namen und Versuche. Neue Plugins, undokumentierte Kombinationen, alle Überladungen, dynamische Konfigurationsprogramme und sämtliche Plattformvarianten sind kein abgeschlossener Katalog.",
        "2. Jede Testdatei bleibt über alle drei Phasen bytegleich. Eine importierte Abhängigkeit ändert sich von korrekt zu fehlerhaft und zurück. Die Originalrunner starten separat. Snapshots entstehen ausschließlich mit dem Originalrunner. Weitere Prozesse müssen dieselben Referenzdateien unverändert verwenden.",
        f"3. Beide nativen Programme laufen in eigenen temporären Verzeichnissen ohne Projektinstallation, ohne Cache und mit leerem PATH. {num(s['runs']['native'])} Ausgaben nennen die Engine bloodjs. {s['runs']['rejected']} Aufrufe wurden bereits vor einem maschinenlesbaren Bericht abgewiesen. Diese zählen nie als bestanden.",
        "4. Jeder vollständige Titelpfad mit Wiederholungen, Status, Summen, Exitcode und die für den Versuch relevante Fehlerart werden geprüft. Bei den eigenen Assertions wird ein negativer Kontrollfall verlangt. Explizite Testfehler prüfen den Marker BT_CONTRACT, sofern der Test den Marker nutzt. Nicht jede Fehlermeldung wird wortgleich verglichen. Stacktraces, Reporter-Layout und Laufzeitgeschwindigkeit sind ausgenommen.",
        "5. Unabhängige Fälle dürfen ihre Reihenfolge ändern. Pending, Todo und Ignore zählen als Skips. Mocha meldet zusammengefasste Titel. Ein Eintrag erhält erst dann einen Punkt, wenn alle zugeordneten Varianten bestanden sind. Gültige, aber begrenzte Versuche bleiben im Nenner. Unbrauchbare Originalreferenzen werden ausgewiesen.",
        "",
        "## Bedeutung der Ergebnisse",
        "",
    ]
    out.extend(f"- **{v[0]}**. {v[1]}" for v in GRADES.values())
    out += [
        "",
        "## Nachvollziehbarkeit",
        "",
        "~~~text",
        f"Commit    {m['base']}",
        f"Quellbaum {m['tree']}",
        f"Patch     {m['patch'] or 'nicht angegeben'}",
        *[f"{a:9} {h}" for a, h in m["versions"]["executables"].items()],
        "~~~",
        "",
        "Die ausführbaren Prüfskripte liegen in benchmarks/frameworks/matrix. Das Belegarchiv enthält die geprüften Vorlagen, alle Phasenergebnisse, den Wortlaut der Ausgaben und die Versionsnachweise. IDs und Pfade in der Matrix verweisen auf diese Dateien.",
    ]
    (OUT / "Pruefbericht.md").write_text("\n".join(out) + "\n")


def publish(data):
    exports(data)
    html(data)
    chart(data)
    markdown(data)


if __name__ == "__main__":
    publish(read(OUT / "matrix.json"))
