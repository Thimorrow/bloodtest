"use strict"
;(() => {
  const $ = (id) => document.getElementById(id)
  const { meta: m, stats: s, rows, cases, upstream, controls, excluded } = JSON.parse($("data").textContent)
  const { names, legend, engines, versions } = m,
    core = s.core
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"]/g, (x) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[x])
  const number = (n) => n.toLocaleString("de-DE")
  const pct = (r) =>
    r.comparable
      ? ((100 * r.joint.verified) / r.comparable).toLocaleString("de-DE", {
          minimumFractionDigits: 1,
          maximumFractionDigits: 1,
        }) + " %"
      : "offen"
  const ver = (fw) => versions[fw].replace(/^(bun-)?v/, "")
  const badge = (k) =>
    '<span class="badge ' + esc(k) + '" title="' + esc(legend[k][1]) + '">' + esc(legend[k][0]) + "</span>"
  const small = (s) => "<small>" + esc(s) + "</small>"
  const pre = (s) => "<pre>" + esc(s) + "</pre>"
  const link = (url, label) =>
    url.startsWith("https://")
      ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(label) + "</a>"
      : esc(label)
  const cols = (list) => list.map((v) => "<span>" + v + "</span>").join("")
  const options = (id, list) => {
    $(id).innerHTML = list
      .map(([code, text]) => '<option value="' + esc(code) + '">' + esc(text) + "</option>")
      .join("")
  }
  const good = (t) => (t.match ? "verified" : "different")
  const count = (r) => number(r.joint.verified) + " / " + number(r.comparable)
  const view = {
    matrix: "Matrix",
    upstream: "Originaldateien",
    control: "Warenkorb",
    excluded: "Ausgeschlossene Namen",
  }
  const stages = { initial: "Ausgangszustand", broken: "Fehler", repaired: "Reparatur" }
  const status = {
    passed: "bestanden",
    failed: "Fehler",
    skipped: "übersprungen",
    missing: "keine Testzeile",
    multiple: "mehrfach",
  }
  const fwOrder = Object.keys(m.pins)
  const state = { tab: "matrix", page: 0, quick: "", visible: [] }
  const size = 36
  const short = (v, n = 11) => String(v || "").slice(0, n)
  const head = m.patch ? "Patch " + short(m.patch, 8) : "Commit " + short(m.base, 9)
  $("stamp").textContent = [head, m.created.slice(0, 10).split("-").reverse().join("."), m.system].join(" · ")
  $("overview").innerHTML =
    '<h2>Test-API · beide Aufrufe</h2><strong class="percent">' +
    pct(core) +
    "</strong><p><b>" +
    number(core.joint.verified) +
    "</b> von <b>" +
    number(core.comparable) +
    '</b> vergleichbaren Einträgen bestanden.</p><p class="muted">' +
    number(core.total - core.comparable) +
    " weitere Einträge ohne gültigen Referenzlauf.</p>"
  $("charts").innerHTML = fwOrder
    .map((fw) => {
      const r = s.frameworks[fw].core
      return (
        '<button class="chart" data-fw="' +
        fw +
        '" aria-pressed="false" title="' +
        esc(names[fw]) +
        " " +
        ver(fw) +
        ' · Test-API filtern"><b>' +
        esc(names[fw]) +
        '</b><span class="track"><span class="fill" style="width:' +
        (100 * r.joint.verified) / r.comparable +
        '%"></span></span><small>' +
        count(r).replaceAll(" ", "") +
        '</small><span class="value">' +
        pct(r) +
        "</span></button>"
      )
    })
    .join("")
  $("hint").textContent =
    "Jeder Name zählt einmal pro Framework. Gezählt werden die geprüften Varianten der Test-API. Die Quote beschreibt weder die gesamte Framework-Kompatibilität noch die Häufigkeit im Alltag."
  const table = (heads, lines) =>
    '<div class="table"><table><thead><tr>' +
    heads.map((h) => "<th>" + esc(h) + "</th>").join("") +
    "</tr></thead><tbody>" +
    lines.map((line) => "<tr>" + line.map((t) => "<td>" + t + "</td>").join("") + "</tr>").join("") +
    "</tbody></table></div>"
  const band = (scope) =>
    [
      scope.total,
      scope.attempted,
      scope.comparable,
      scope.bloodtest.verified,
      scope.bloodjs.verified,
      scope.joint.verified,
    ].map(number)
  $("about").innerHTML =
    "<p><b>" +
    number(s.total.total) +
    " Einträge aus acht Versionen.</b> " +
    number(s.total.attempted) +
    " haben mindestens einen Vergleich. Bei " +
    number(s.total.comparable) +
    " erlauben alle zugeordneten Varianten eine Wertung. Ein Versuch kann mehrere Einträge betreffen.</p>" +
    table(
      ["Bereich", "Inventar", "Versucht", "Wertbar", "--blood", "--test", "Beide"],
      Object.entries(s.scopes).map(([k, v]) => [esc(k), ...band(v)]),
    ) +
    "<p>Die letzten drei Spalten zählen bestandene Einträge. Browser, Typprüfung, Erweiterungen, Schalter und Konfiguration fließen nicht in die Test-API-Quote ein. Eine unbekannte Wirkung bleibt offen. Verwandte Schreibweisen und geerbte Felder werden soweit möglich zusammengeführt.</p>" +
    "<h3>Vergleich pro Variante</h3><p>Die gleiche Testdatei läuft vor dem Fehler, mit veränderter Abhängigkeit und nach deren Reparatur in getrennten Verzeichnissen. Das Original läuft separat. Beide nativen Aufrufe haben einen leeren PATH, keinen Zugriff auf die installierten Projektrunner und müssen die Engine bloodjs melden. Abgewiesene Kommandozeilenaufrufe vor Teststart zählen nie als bestanden.</p>" +
    "<p>Verglichen werden jeder Titelpfad einschließlich Wiederholungen, Status, Summen, Fehlerursache im Prüfbeispiel und Exitcode. Eine veränderte Reihenfolge unabhängiger Fälle ist erlaubt. Ausstehende und ignorierte Tests zählen als Skips. Vollständige Fehlertexte, Stacktraces, alle denkbaren Eingaben und Kombinationen sind nicht abgedeckt.</p>" +
    '<div class="legend">' +
    Object.entries(legend)
      .map(([k, v]) => badge(k) + "<span>" + esc(v[1]) + "</span>")
      .join("") +
    "</div>" +
    "<h3>Diagnose und Quellen</h3><p>Die Laufzeitspalte bezieht sich auf den jeweiligen Originalrunner. Eine Typdefinition oder ein Eintrag in der CLI-Hilfe erhält keinen Punkt. Ein separater Parserversuch mit null prüft nur ausdrückliche Ablehnungen. Ein vor dem eigentlichen Aufruf gescheiterter Import kann eine ganze API-Gruppe blockieren.</p>" +
    table(
      ["Version", "Test-API", "Korrekt", "Übersehen", "Originaldateien", "Quelle"],
      fwOrder.map((f) => {
        const x = s.frameworks[f],
          v = x.core,
          p = m.pins[f]
        return [
          esc(names[f]) + " " + ver(f),
          count(v),
          pct(v),
          number(v.joint.missed + v.joint.reversed),
          x.originals.matched + "/" + x.originals.files,
          link("https://github.com/" + p.repo + "/tree/" + p.revision, short(p.revision, 8)),
        ]
      }),
    ) +
    "<p>Mocha liefert im JSON-Bericht zusammengefasste Titel. Ein Node-Abbruch wird als fehlgeschlagener TAP-Fall gezählt. Ein Jest-Fehler im Suite-Abbau steht zusätzlich außerhalb der benannten Fälle. Für die Snapshots wurden Referenzdateien nur mit dem Originalrunner erzeugt.</p>" +
    "<p>Ausgangscommit <code>" +
    esc(m.base) +
    "</code><br>Quellbaum <code>" +
    esc(m.tree) +
    "</code><br>Patch <code>" +
    esc(m.patch || "nicht angegeben") +
    "</code><br>bloodtest <code>" +
    esc(versions.executables.bloodtest) +
    "</code><br>bloodjs <code>" +
    esc(versions.executables.bloodjs) +
    "</code></p>"
  options("fw", [["", "Alle Frameworks"], ...fwOrder.map((f) => [f, names[f]])])
  options("scope", [["", "Alle Bereiche"], ...m.scopes.map((f) => [f, f])])
  options("grade", [["", "Alle Ergebnisse"], ...Object.entries(legend).map(([k, v]) => [k, v[0]])])
  options(
    "engine",
    ["joint", "bloodtest", "bloodjs"].map((k) => [k, engines[k]]),
  )
  $("scope").value = "Test-API"
  const order = [
    "missed",
    "reversed",
    "partial",
    "different",
    "unsupported",
    "limited",
    "invalid",
    "verified",
    "parser",
    "format",
    "unknown",
  ]
  const idx = new Map(rows.map((a, i) => [a, i]))
  const quicks = {
    "": "Alle",
    missed: "Falsch grün",
    reversed: "Umgekehrt",
    diff: "Aufrufe verschieden",
    open: "Ohne Vergleich",
    verified: "Bestanden",
  }
  const matchesQuick = (a, id, eng) =>
    id === "diff"
      ? a.scores.bloodtest !== a.scores.bloodjs
      : id === "open"
        ? !a.cases.length
        : !id || a.scores[eng] === id
  const term = (r) =>
    [
      r.key,
      r.category,
      r.section,
      names[r.fw],
      r.reason,
      ...r.notes,
      ...r.origins,
      ...r.tags,
      r.help,
      ...r.cases.flatMap((id) => [
        id,
        cases[id].contract,
        cases[id].variant,
        ...cases[id].bloodtest.reasons,
        ...cases[id].bloodjs.reasons,
      ]),
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase()
  const hay = new Map(rows.map((r) => [r, term(r)]))
  const extData = {
    upstream: upstream.map((x) => ({ ...x, fw: x.api })),
    control: controls.map((x) => ({ ...x, fw: x.api })),
    excluded,
  }
  function update() {
    const q = $("query").value.trim().toLowerCase().split(/\s+/).filter(Boolean)
    const fw = $("fw").value,
      sect = $("scope").value,
      eng = $("engine").value,
      grade = $("grade").value,
      active = state.tab === "matrix"
    $("tabs").innerHTML = Object.entries(view)
      .map(
        ([k, v]) =>
          '<button data-tab="' +
          k +
          '" aria-pressed="' +
          (k === state.tab) +
          '">' +
          v +
          " · " +
          number(k === "matrix" ? rows.length : extData[k].length) +
          "</button>",
      )
      .join("")
    for (const node of document.querySelectorAll(".chart"))
      node.setAttribute("aria-pressed", String(active && sect === "Test-API" && fw === node.dataset.fw))
    for (const id of ["scope", "grade", "engine"]) $(id).parentNode.classList.toggle("hide", !active)
    $("shortcuts").classList.toggle("hide", !active)
    let group = active ? rows : extData[state.tab]
    group = group.filter(
      (a) =>
        (!fw || a.fw === fw) &&
        (!active || !sect || a.section === sect) &&
        q.every((s) =>
          (active
            ? hay.get(a)
            : [names[a.fw], a.file, a.stage, a.reason, a.member, a.object, JSON.stringify(a.reference?.cases)]
                .join(" ")
                .toLowerCase()
          ).includes(s),
        ),
    )
    if (active) {
      $("shortcuts").innerHTML = Object.entries(quicks)
        .map(
          ([id, label]) =>
            '<button data-quick="' +
            id +
            '" class="' +
            (id === "missed" ? "red" : "") +
            '" aria-pressed="' +
            (!grade && id === state.quick) +
            '">' +
            label +
            " · " +
            number(group.filter((a) => matchesQuick(a, id, eng)).length) +
            "</button>",
        )
        .join("")
      group = group.filter((a) => (!grade || a.scores[eng] === grade) && matchesQuick(a, state.quick, eng))
      group.sort(
        (a, b) => order.indexOf(a.scores[eng]) - order.indexOf(b.scores[eng]) || idx.get(a) - idx.get(b),
      )
    }
    state.visible = group
    state.page = Math.max(0, Math.min(state.page, Math.ceil(group.length / size) - 1))
    const start = state.page * size
    $("count").textContent = number(group.length) + " " + (group.length === 1 ? "Eintrag" : "Einträge")
    $("subcount").textContent = active
      ? "Davon " +
        number(group.filter((a) => a.comparable).length) +
        " vergleichbar und " +
        number(group.filter((a) => a.scores[eng] === "verified").length) +
        " bestanden · " +
        engines[eng]
      : view[state.tab]
    $("heading").innerHTML = cols(
      state.tab === "excluded"
        ? ["Framework", "Eigenschaft", "Objekt", "Grund", ""]
        : ["Framework", active ? "Name und Bereich" : "Datei", "bloodtest --blood", "bloodjs --test", ""],
    )
    $("results").innerHTML =
      group
        .slice(start, start + size)
        .map((a, i) => item(a, start + i))
        .join("") || '<p style="padding:20px">Keine passenden Einträge. Suche oder Filter zurücksetzen.</p>'
    $("paging").textContent = group.length
      ? number(start + 1) +
        " bis " +
        number(Math.min(start + size, group.length)) +
        " von " +
        number(group.length)
      : "Keine Treffer"
    $("page").textContent =
      "Seite " + (state.page + 1) + " von " + Math.max(1, Math.ceil(group.length / size))
    $("prev").disabled = !start
    $("next").disabled = start + size >= group.length
    $("export").disabled = !group.length
  }
  function item(a, i) {
    const active = state.tab === "matrix",
      skip = state.tab === "excluded"
    const label = active ? a.key : skip ? a.member : a.file
    const topic = active
      ? a.section + " · " + a.category
      : skip
        ? "Ausgeschlossen"
        : a.stage
          ? stages[a.stage]
          : a.reference.cases.length + " benannte Fälle"
    const lane = (k) =>
      '<div><span class="mobile">' +
      esc(engines[k]) +
      "</span>" +
      badge(active ? a.scores[k] : good(a[k])) +
      "</div>"
    return (
      '<details class="item" data-i="' +
      i +
      '"><summary><span class="framework">' +
      esc(names[a.fw]) +
      small(ver(a.fw)) +
      '</span><span class="rowname"><span class="key">' +
      esc(label) +
      "</span>" +
      small(topic) +
      "</span>" +
      (skip ? cols([esc(a.object), esc(a.reason)]) : lane("bloodtest") + lane("bloodjs")) +
      '<span class="plus" aria-hidden="true"></span></summary><div class="slot"></div></details>'
    )
  }
  function run(c) {
    let grid =
      '<div class="run-grid"><div class="corner muted">Prüfung</div>' +
      ["Vorher", "Fehler", "Reparatur"].map((x) => '<div class="muted">' + x + "</div>").join("")
    let errors = "",
      commands = ""
    for (const k of ["reference", "bloodtest", "bloodjs"]) {
      const r = c[k]
      grid += '<div class="lane">' + esc(engines[k]) + "</div>"
      for (let i = 0; i < 3; i++) {
        const states = r.status[i].split(",")
        const lab = r.titles[i]
          .map(
            (t, j) =>
              '<span class="case">' +
              esc(t.join(" › ")) +
              " · " +
              esc(status[states[j]] || states[j]) +
              "</span>",
          )
          .join("")
        grid +=
          "<div><b>Exit " +
          esc(r.exits[i]) +
          "</b>" +
          (lab || '<span class="case">Keine Testzeile</span>') +
          "</div>"
      }
      const msgs = [...new Set(r.reasons.filter(Boolean))]
      if (msgs.length)
        errors += '<div class="mini"><b>' + esc(engines[k]) + "</b>" + pre(msgs.join("\n")) + "</div>"
      commands += pre(r.commands[0].map((x) => (/\s/.test(x) ? JSON.stringify(x) : x)).join(" "))
    }
    const sources = Object.entries(c.helpers || {})
      .map(([n, v]) => "<b>" + esc(n) + "</b>" + pre(v))
      .join("")
    const fixtures = Object.entries(c.fixtures || {})
      .map(([n, h]) => "<p><code>" + esc(n + " · " + h) + "</code></p>")
      .join("")
    return (
      '<div class="comparison"><div class="swatch">' +
      badge(c.scores.joint) +
      "<b>" +
      esc(c.contract || c.variant || "Einzelprüfung") +
      '</b></div><p class="mini">' +
      esc(c.short) +
      "</p>" +
      grid +
      "</div>" +
      '<details class="mini"><summary>Fehlermeldungen vergleichen</summary>' +
      errors +
      "</details>" +
      '<details class="mini"><summary>Testdatei, Abhängigkeit und Befehle</summary>' +
      small(c.file) +
      pre(c.source) +
      sources +
      "<p>Die importierte Variable defect ist zuerst false, im Fehlerfall true und nach der Reparatur wieder false.</p>" +
      fixtures +
      commands +
      "</details>" +
      '<code class="digest">' +
      esc(c.location) +
      "<br>SHA-256 · " +
      esc(c.sha256) +
      "</code></div>"
    )
  }
  function detail(a) {
    if (state.tab === "excluded")
      return "<p>" + esc(a.object + "." + a.member) + " · " + esc(a.reason) + "</p>"
    if (state.tab !== "matrix") {
      const p = m.pins[a.fw],
        url = "https://github.com/" + p.repo + "/blob/" + p.revision + "/" + a.file
      const blocks = ["reference", "bloodtest", "bloodjs"]
        .map((k) => {
          const part = a[k]
          return (
            "<section><h3>" +
            esc(engines[k]) +
            " · Exit " +
            part.exit +
            "</h3>" +
            pre(part.cases.map(([t, st]) => t.join(" › ") + " · " + (status[st] || st)).join("\n")) +
            (part.errors?.length
              ? pre(part.errors.join("\n"))
              : part.reasons?.length
                ? pre(part.reasons.map((x) => x[1]).join("\n"))
                : "") +
            "</section>"
          )
        })
        .join("")
      return (
        (a.stage
          ? "<p>" + esc(stages[a.stage]) + " · gleicher Test, ausgetauschte Warenkorblogik</p>"
          : link(url, "Originaldatei auf GitHub")) +
        '<code class="digest">SHA-256 · ' +
        esc(a.sha256) +
        "</code>" +
        blocks
      )
    }
    const origins = [...a.origins, ...a.tags].join(" · ")
    const info = a.sources
      .map((v, i) => link(v, (v.includes("unpkg.com") ? "Typdefinition" : "Quelle") + " " + (i + 1)))
      .join("")
    const names = a.cli
      ? "<p>" +
        ["bloodtest", "bloodjs"].map((k) => esc(engines[k]) + " · " + esc(a.cli[k])).join("<br>") +
        "</p>"
      : ""
    const admission = a.parser
      ? '<details class="mini"><summary>Zusätzlicher Parserversuch mit null</summary><p>Nur eine ausdrückliche Ablehnung ist aussagekräftig. Ein angenommener Wert zeigt keine Wirkung.</p>' +
        ["bloodtest", "bloodjs"]
          .map(
            (k) =>
              "<b>" +
              esc(engines[k]) +
              " · Exit " +
              a.parser[k].exit +
              "</b>" +
              pre(a.parser[k].value + "\n" + (a.parser[k].message || "Keine Fehlermeldung.")),
          )
          .join("") +
        "</details>"
      : ""
    return (
      '<div class="swatch">' +
      badge(a.scores.joint) +
      "<span>" +
      esc(a.reason) +
      '</span></div><p class="muted">' +
      esc(origins) +
      " · " +
      info +
      esc(a.help || "") +
      "</p>" +
      a.notes.map((n) => "<p>" + esc(n) + "</p>").join("") +
      names +
      admission +
      a.cases.map((id) => run(cases[id])).join("")
    )
  }
  $("results").addEventListener(
    "toggle",
    (event) => {
      const box = event.target
      if (!box.classList.contains("item") || !box.open) return
      const slot = box.querySelector(".slot")
      if (!slot.children.length) slot.innerHTML = detail(state.visible[Number(box.dataset.i)])
    },
    true,
  )
  function reset(scope = "Test-API") {
    for (const k of ["query", "grade", "fw"]) $(k).value = ""
    $("engine").value = "joint"
    $("scope").value = scope
    state.quick = ""
    state.page = 0
  }
  function fresh() {
    state.page = 0
    update()
  }
  $("tabs").onclick = (e) => {
    if (e.target.dataset.tab) {
      const t = e.target.dataset.tab
      if (t !== state.tab) {
        state.tab = t
        reset("")
        update()
      }
    }
  }
  $("charts").onclick = (e) => {
    const b = e.target.closest("button")
    if (!b) return
    const chosen = b.getAttribute("aria-pressed") === "true" ? "" : b.dataset.fw
    state.tab = "matrix"
    reset()
    $("fw").value = chosen
    fresh()
  }
  $("shortcuts").onclick = (e) => {
    if (!("quick" in e.target.dataset)) return
    $("grade").value = ""
    state.quick = state.quick === e.target.dataset.quick ? "" : e.target.dataset.quick
    fresh()
  }
  $("query").oninput = fresh
  for (const k of ["scope", "fw", "engine"]) $(k).onchange = fresh
  $("grade").onchange = () => {
    state.quick = ""
    fresh()
  }
  $("reset").onclick = () => {
    reset("")
    update()
  }
  for (const k of ["prev", "next"])
    $(k).onclick = () => {
      state.page += k === "prev" ? -1 : 1
      update()
      $("count").scrollIntoView({ block: "start" })
    }
  $("export").onclick = () => {
    const text = [
      [
        "Framework",
        "Version",
        "Eintrag",
        "Bereich",
        "bloodtest --blood",
        "bloodjs --test",
        "Befund",
        "Quelle",
      ],
    ]
    for (const a of state.visible) {
      const row = [
        names[a.fw],
        ver(a.fw),
        a.key || a.file || a.member,
        a.section || a.object || stages[a.stage] || "Originaldatei",
      ]
      for (const k of ["bloodtest", "bloodjs"])
        row.push(a.scores ? legend[a.scores[k]][0] : a[k] ? "Exit " + a[k].exit : "")
      text.push([...row, a.reason || "", a.sources?.[0] || a.sha256 || ""])
    }
    const csv = text
      .map((row) =>
        row
          .map(
            (cell) =>
              '"' +
              String(cell)
                .replace(/^([+=@\t\r-])/, "'$1")
                .replace(/"/g, '""') +
              '"',
          )
          .join(";"),
      )
      .join("\r\n")
    const url = URL.createObjectURL(new Blob(["\ufeff", csv], { type: "text/csv;charset=utf-8" }))
    const a = document.createElement("a")
    a.href = url
    a.download = "bloodjs-auswahl.csv"
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 2000)
  }
  update()
})()
