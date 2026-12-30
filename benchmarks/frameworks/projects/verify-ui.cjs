// Optional offline check. The viewer itself has no dependencies.
const assert = require("node:assert/strict")
const path = require("node:path")
const fs = require("node:fs")
const { JSDOM, VirtualConsole } = require(path.join(process.env.D, "ui/node_modules/jsdom"))
const folder = process.argv[2]
const data = JSON.parse(fs.readFileSync(path.join(folder, "vergleich.json"), "utf8"))
const events = [],
  log = new VirtualConsole()
log.on("jsdomError", (error) => events.push(error.message))
const load = (name) =>
  new JSDOM(fs.readFileSync(path.join(folder, name), "utf8"), {
    url: "https://example.invalid/reports/" + name,
    runScripts: "dangerously",
    virtualConsole: log,
  }).window
const preview = load("ueberblick.html")
assert.deepEqual(events, [])
assert.ok(preview.document.querySelector("#title").textContent.includes(String(data.stats.total)))
assert.equal(preview.document.querySelectorAll(".bar").length, 4)
const win = load("projekte.html")
assert.deepEqual(events, [])
const el = (id) => win.document.getElementById(id)
const all = (selector) => Array.from(win.document.querySelectorAll(selector))
const set = (target, value) => {
  const field = typeof target === "string" ? el(target) : target
  field.value = value
  assert.equal(field.value, value)
  field.dispatchEvent(new win.Event(field.tagName === "SELECT" ? "change" : "input", { bubbles: true }))
}
const matching = () => all(".item").map((d) => d.dataset.id)
const subset = (fn) => data.rows.filter(fn).map((r) => r.id)
const check = (id, value, fn) => {
  set(id, value)
  assert.deepEqual(matching(), subset(fn))
  el("reset").click()
}
assert.equal(all(".metric").length, 4)
assert.deepEqual(
  matching(),
  subset(() => true),
)
for (const fw of Object.keys(data.groups)) check("framework", fw, (r) => r.framework === fw)
for (const size of Object.keys(data.sizeLabels)) check("size", size, (r) => r.size === size)
for (const state of Object.keys(data.statusLabels)) check("result", state, (r) => r.status === state)
check("native", "yes", (r) => r.native)
check("native", "no", (r) => !r.native)
set("search", "an impossible query no row names this 6737294")
assert.deepEqual(matching(), [])
assert.equal(el("none").hidden, false)
el("reset").click()
for (const [id, pred] of Object.entries({
  different: (r) => !r.equal,
  unstable: (r) => r.unstable,
  omitted: (r) => r.omitted.length > 0,
  build: (r) => r.builds.length > 0,
  native: (r) => r.native,
})) {
  win.document.querySelector('[data-filter="' + id + '"]').click()
  assert.deepEqual(matching(), subset(pred))
  el("reset").click()
}
let duplicates = 0,
  rendered = 0
for (const d of all(".item")) {
  const row = data.rows.find((r) => r.id === d.dataset.id)
  d.open = true
  d.dispatchEvent(new win.Event("toggle"))
  const select = (selector) => d.querySelector(selector)
  assert.equal(d.querySelectorAll(".lanes tbody tr").length, 5, row.id)
  assert.equal(select("a").href, row.url)
  if (!row.cases.length) continue
  const mode = select(".caseMode")
  function count() {
    return d.querySelectorAll(".cases tbody tr").length
  }
  for (const [idx, pred] of [
    () => true,
    (c) => c[4] !== c[5],
    (c) => c[4] !== c[6],
    (c) => c[4] === "failed",
    (c) => c[4] === "skipped",
  ].entries()) {
    set(mode, mode.options[idx].value)
    const expected = row.cases.filter(pred).length
    assert.equal(count(), Math.min(60, expected), row.id + " / filter " + idx)
    if (expected > 60) {
      select(".next").click()
      assert.equal(count(), Math.min(60, expected - 60))
      select(".prev").click()
      assert.equal(count(), 60)
    }
  }
  set(mode, mode.options[0].value)
  set(select(".caseSearch"), row.cases[0][0])
  assert.ok(count() > 0, row.id)
  set(select(".caseSearch"), "impossible_title_6248294")
  assert.equal(count(), 0)
  set(select(".caseSearch"), "")
  const limit = Math.ceil(row.cases.length / 60)
  for (let i = 0; i < limit; i++) {
    const page = Array.from(d.querySelectorAll(".cases tbody tr"))
    for (const [index, tr] of page.entries()) {
      rendered++
      const c = row.cases[i * 60 + index]
      if (c[3] > 1) {
        assert.ok(tr.firstChild.textContent.includes("#" + c[3]))
        duplicates++
      }
      const status = { passed: "Grün", failed: "Rot", skipped: "Skip" }
      assert.deepEqual(
        Array.from(tr.children)
          .slice(1)
          .map((cell) => cell.textContent),
        c.slice(4, 7).map((v) => status[v] || "–"),
      )
    }
    if (i + 1 < limit) select(".next").click()
  }
  assert.equal(select(".next").disabled, true)
  d.open = false
}
assert.equal(
  rendered,
  data.rows.reduce((t, r) => t + r.cases.length, 0),
)
assert.deepEqual(events, [])
console.log(
  "Offline viewer verified",
  data.rows.length,
  "projects,",
  rendered,
  "case rows,",
  duplicates,
  "duplicate titles",
)
win.close()
preview.close()
