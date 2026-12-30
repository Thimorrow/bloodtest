// Optional smoke test for the offline viewer. jsdom is for this report only.
const assert = require("node:assert/strict")
const fs = require("node:fs"),
  path = require("node:path")
const D = process.env.D
const { JSDOM, VirtualConsole } = require(path.join(D, "ui/node_modules/jsdom"))
const log = new VirtualConsole(),
  errors = []
log.on("jsdomError", (e) => errors.push(e.message))
const doc = fs.readFileSync(path.join(D, "outputs/matrix.html"), "utf8")
const win = new JSDOM(doc, {
  runScripts: "dangerously",
  url: "https://example.invalid/",
  virtualConsole: log,
}).window
const el = (id) => win.document.getElementById(id)
const data = JSON.parse(el("data").textContent),
  s = data.stats
const count = () => parseInt(el("count").textContent.replaceAll(".", ""), 10)
const query = (q) => win.document.querySelector(q)
const choose = (id, value) => {
  el(id).value = value
  assert.equal(el(id).value, value, id)
  el(id).dispatchEvent(new win.Event(id === "query" ? "input" : "change", { bubbles: true }))
}
function open() {
  const box = query(".item")
  box.open = true
  box.dispatchEvent(new win.Event("toggle"))
  assert.ok(box.querySelector(".slot").textContent.length)
  return box
}
function click(sel) {
  const element = query(sel)
  assert.ok(element, sel)
  element.click()
}
assert.deepEqual(errors, [])
assert.equal(count(), s.core.total)
assert.equal(win.document.querySelectorAll(".chart").length, 8)
for (const [fw, v] of Object.entries(s.frameworks)) {
  click('[data-fw="' + fw + '"]')
  assert.equal(count(), v.core.total)
  click('[data-quick="verified"]')
  assert.equal(count(), v.core.joint.verified)
}
click("#reset")
assert.equal(count(), s.total.total)
for (const [scope, summary] of Object.entries(s.scopes)) {
  choose("scope", scope)
  assert.equal(count(), summary.total, scope)
  open()
  for (const k of ["joint", "bloodtest", "bloodjs"]) {
    choose("engine", k)
    choose("grade", "verified")
    assert.equal(count(), summary[k].verified, [scope, k])
    choose("grade", "")
  }
}
choose("engine", "joint")
choose("scope", "Test-API")
click('[data-quick="missed"]')
assert.equal(count(), s.core.joint.missed)
click("#reset")
choose("query", "expect().true")
choose("fw", "vitest")
assert.equal(count(), 1)
const detail = open()
assert.ok(detail.textContent.includes("SHA-256"))
assert.ok(
  detail.querySelector(".run-grid").textContent.includes("Exit 1") ||
    data.rows.find((x) => x.key === "expect().true" && x.fw === "vitest").scores.joint === "invalid",
)
assert.ok(detail.querySelector("pre"))
click("#reset")
choose("query", "config.testMatch")
choose("fw", "jest")
assert.equal(count(), 1)
assert.ok(open().querySelector(".comparison"))
click("#reset")
choose("scope", "CLI")
click('[data-quick="diff"]')
assert.equal(
  count(),
  data.rows.filter((x) => x.section === "CLI" && x.scores.bloodjs !== x.scores.bloodtest).length,
)
choose("query", "not-a-method-42-9aaa")
assert.equal(count(), 0)
assert.ok(el("export").disabled)
click("#reset")
win.HTMLElement.prototype.scrollIntoView = () => {}
click("#next")
assert.match(el("page").textContent, /^Seite 2 /)
click("#prev")
assert.ok(el("prev").disabled)
for (const [key, expected] of [
  ["upstream", s.originals.files],
  ["control", s.controls.files],
  ["excluded", data.excluded.length],
  ["matrix", s.total.total],
]) {
  click('[data-tab="' + key + '"]')
  assert.equal(count(), expected)
  open()
}
let csv
win.URL.createObjectURL = (blob) => {
  csv = blob
  return "blob:test"
}
win.URL.revokeObjectURL = () => {}
win.HTMLAnchorElement.prototype.click = () => {}
click("#export")
assert.ok(csv.size > 1000)
assert.deepEqual(errors, [])
assert.ok(!query('script[src],link[rel="stylesheet"],iframe,img'))
console.log(
  "Viewer OK: all scopes, frameworks, outcomes, test details, navigation, text search, export, no external assets.",
)
win.close()
