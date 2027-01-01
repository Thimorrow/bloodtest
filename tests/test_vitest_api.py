"""The public Vitest API in the native engine, with an empty PATH.

Every test titled "must fail" has to fail and every other one has to pass. Set
BLOODTEST_RUNNERS to an npm project with Vitest 5.1 to hold the real runner to
the same sources.
"""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

BIN = Path(__file__).resolve().parents[1] / "bloodtest"
RUNNERS = os.environ.get("BLOODTEST_RUNNERS")
NODE = shutil.which("node")

IMPORTS = """
import {
  afterAll, afterEach, aroundAll, aroundEach, assert, assertType, beforeAll, beforeEach, chai, createExpect,
  describe, expect, expectTypeOf, should, test, vi,
} from "vitest"
const message = (run: () => unknown) => {
  try { run() } catch (error: any) { return error.message }
  return "no error"
}
"""

RETURNED_VI = """
import { AsyncLocalStorage } from "node:async_hooks"
const storage = new AsyncLocalStorage()
beforeAll(() => vi.useRealTimers())
afterAll(() => vi.unstubAllEnvs())
beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())
afterEach(() => vi.restoreAllMocks())
test("returns vi", () => vi.clearAllMocks())
test("resolves vi", async () => vi)
test("unknown names are undefined", ctx => {
  for (const object of [vi, expect, test, describe, ctx] as any[])
    for (const key of ["next", "then", "missing", Symbol.iterator, Symbol.asyncIterator])
      expect(object[key]).toBeUndefined()
})
test("chainable mocks", () => {
  for (const name of ["clearAllMocks", "resetAllMocks", "restoreAllMocks"] as const) expect(vi[name]()).toBe(vi)
})
test("keeps the async context", async () => {
  await storage.run(5, async () => { await null; expect(storage.getStore()).toBe(5) })
})
"""

ASYNC_CONSTRUCTORS = """
import { AsyncLocalStorage } from "node:async_hooks"
const storage = new AsyncLocalStorage<number>()
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
test("async function", async () => {
  const run = new AsyncFunction("github", "context", "await null; return github + context")
  expect(await run(1, 2)).toBe(3)
  expect(AsyncFunction.name).toBe("AsyncFunction")
  expect(() => new AsyncFunction("a", "await await (")).toThrow(SyntaxError)
})
test("arrow function", async () => {
  expect(await Object.getPrototypeOf(async () => null).constructor("return await 4")()).toBe(4)
  expect(await ((async () => {}).constructor as any)("a", "return await a")(5)).toBe(5)
})
test("context survives await", async () => {
  const run = new AsyncFunction("storage", "await null; await null; return storage.getStore()")
  expect(await storage.run(7, () => run(storage))).toBe(7)
})
test("generators", async () => {
  const Generator = Object.getPrototypeOf(function* () {}).constructor
  expect([...new Generator("a", "yield a; yield a + 1")(3)]).toEqual([3, 4])
  const AsyncGenerator = Object.getPrototypeOf(async function* () {}).constructor
  const items = []
  for await (const item of new AsyncGenerator("a", "yield await a; yield 9")(8)) items.push(item)
  expect(items).toEqual([8, 9])
})
test("must fail on a rejected body", async () => { await new AsyncFunction("await null; throw Error('inside')")() })
"""

POLL = """
test("retries until it passes", async () => {
  let n = 0
  await expect.poll(() => ++n, { interval: 5 }).toBe(3)
  expect(n).toBe(3)
  await expect.poll(async () => ++n, { interval: 5 }).not.toBe(4)
  expect(n).toBe(5)
})
test("retries after an error", async () => {
  let n = 0
  await expect.poll(() => { if (n++ < 2) throw Error("not yet"); return n }, { interval: 5 }).toBe(3)
})
test("accepts chai assertions", async () => {
  let n = 0
  await expect.poll(() => ++n, { interval: 5 }).to.equal(2)
})
test("advances fake timers", async () => {
  vi.useFakeTimers()
  let ready = false
  setTimeout(() => { ready = true }, 200)
  await expect.poll(() => ready).toBe(true)
  vi.useRealTimers()
})
test("reports the last failure", async () => {
  const poll = expect.poll(() => 1, { timeout: 25, interval: 5, message: "count" })
  const error: any = await poll.toBe(2).then(() => undefined, (error: any) => error)
  expect(error.message).toMatch(/^count: expected 1/)
  expect(error.cause.message).toBe("Matcher did not succeed in time.")
})
test("aborts a callback that never settles", async () => {
  let signal: any
  const error: any = await expect.poll((options: any) => new Promise(() => { signal = options.signal }), { timeout: 25 })
    .toBe(2).then(() => undefined, (error: any) => error)
  expect(error.message).toBe("expect.poll() function didn't resolve in time.")
  expect(signal.aborted).toBe(true)
})
test("refuses snapshots and promises", () => {
  const poll = expect.poll(() => 1) as any
  expect(message(() => poll.toMatchSnapshot())).toContain("not supported in combination with .toMatchSnapshot")
  expect(message(() => poll.toThrow())).toContain("Use vi.waitFor()")
  expect(message(() => poll.resolves)).toContain("not supported in combination with .resolves")
})
test("must fail on a timeout", async () => { await expect.poll(() => 1, { timeout: 25, interval: 5 }).toBe(2) })
test("must fail without await", () => { expect.poll(() => 1).toBe(1) })
test("must fail on a dropped promise", () => { expect(Promise.resolve(1)).resolves.toBe(1) })
"""

SPIES = """
import * as source from "./source"
import { use } from "./user"
import * as barrel from "./barrel"
import fs from "node:fs"
import * as fsNamespace from "node:fs"
import * as external from "chai"
afterEach(() => vi.restoreAllMocks())
test("reaches every importer", async () => {
  const spy = vi.spyOn(source, "f").mockReturnValue(5)
  expect([source.f(), use(), barrel.f(), (await import("./source")).f()]).toEqual([5, 5, 5, 5])
  expect(spy).toHaveBeenCalledTimes(4)
  expect(source.local()).toBe(1)
  spy.mockRestore()
  expect([source.f(), use(), barrel.f()]).toEqual([1, 1, 1])
})
test("spies through a dynamic namespace", async () => {
  const namespace = await import("./source")
  vi.spyOn(namespace, "f").mockReturnValue(6)
  expect(use()).toBe(6)
})
test("restores after a test", () => expect(use()).toBe(1))
test("keeps live bindings", () => {
  expect(source.count).toBe(0)
  source.increment()
  expect(source.count).toBe(1)
})
test("default export of a builtin", () => {
  vi.spyOn(fs, "readFileSync").mockReturnValue("text")
  expect(fs.readFileSync("absent")).toBe("text")
})
test("refuses frozen namespaces", () => {
  for (const [object, key] of [[external, "expect"], [fsNamespace, "readFileSync"]] as any[])
    expect(message(() => vi.spyOn(object, key))).toContain('Cannot spy on export "' + key + '"')
  expect(message(() => vi.spyOn(source, "count" as any))).not.toBe("no error")
})
test("accessors", () => {
  const object = { get a() { return 1 }, set a(_) {} }
  const get = vi.spyOn(object, "a", "get").mockReturnValue(3)
  const set = vi.spyOn(object, "a", "set")
  expect(object.a).toBe(3)
  object.a = 4
  expect(get).toHaveBeenCalledTimes(1)
  expect(set).toHaveBeenCalledWith(4)
  const method = () => 1
  const holder = { get run() { return method } }
  vi.spyOn(holder, "run").mockReturnValue(9)
  expect(holder.run()).toBe(9)
  set.mockRestore()
  get.mockRestore()
  expect(object.a).toBe(1)
  vi.restoreAllMocks()
  expect(holder.run()).toBe(1)
})
test("console.trace", () => {
  const spy = vi.spyOn(console, "trace").mockImplementation(() => {})
  console.trace("x")
  expect(spy).toHaveBeenCalledWith("x")
})
test("must fail on a wrong call count", () => {
  vi.spyOn(source, "f")
  use()
  expect(source.f).toHaveBeenCalledTimes(2)
})
"""

TIMERS = """
afterEach(() => vi.useRealTimers())
test("default selection", () => {
  const read = (): any => ({
    performance: performance.now, hrtime: process.hrtime, Intl, Date, setImmediate, setTimeout,
    queueMicrotask, nextTick: process.nextTick,
  })
  const real = read()
  vi.useFakeTimers()
  const fake = read()
  expect(Object.keys(real).filter(key => real[key] !== fake[key]))
    .toEqual(["performance", "hrtime", "Intl", "Date", "setImmediate", "setTimeout"])
  vi.useRealTimers()
  expect(performance.now).toBe(real.performance)
})
test("performance and hrtime follow the clock", () => {
  vi.useFakeTimers({ now: 0 })
  const start = process.hrtime(), exact = process.hrtime.bigint()
  vi.advanceTimersByTime(1500)
  expect(performance.now()).toBe(1500)
  expect(process.hrtime(start)).toEqual([1, 5e8])
  expect(process.hrtime.bigint() - exact).toBe(1500000000n)
  vi.setSystemTime(new Date("2020-06-01"))
  expect(performance.now()).toBe(1500)
  const year = new Intl.DateTimeFormat("en", { timeZone: "UTC", year: "numeric" })
  expect(year.format()).toBe("2020")
  expect(year.format(new Date(0))).toBe("1970")
})
test("toNotFake", () => {
  const { Date: date, setTimeout: timeout } = globalThis
  vi.useFakeTimers({ toNotFake: ["Date"] })
  expect(Date).toBe(date)
  expect(setTimeout).not.toBe(timeout)
  expect(() => vi.useFakeTimers({ toFake: ["Date"], toNotFake: ["Date"] })).toThrow("cannot be used together")
})
test("microtasks on request", () => {
  vi.useFakeTimers({ toFake: ["queueMicrotask", "setTimeout"] })
  const job = vi.fn()
  queueMicrotask(job)
  expect(vi.getTimerCount()).toBe(1)
  vi.runAllTicks()
  expect(job).toHaveBeenCalledTimes(1)
})
test("shouldAdvanceTime", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  await new Promise(resolve => setTimeout(resolve, 40))
})
test("tick mode", async () => {
  vi.useFakeTimers()
  vi.setTimerTickMode("nextTimerAsync")
  await new Promise(resolve => setTimeout(resolve, 100000))
  vi.setTimerTickMode("manual")
})
test("pending and next timers", async () => {
  vi.useFakeTimers()
  const call = vi.fn()
  setTimeout(() => { call(); setTimeout(call, 10) }, 10)
  vi.runOnlyPendingTimers()
  expect(call).toHaveBeenCalledTimes(1)
  vi.advanceTimersToNextTimer()
  expect(call).toHaveBeenCalledTimes(2)
  setTimeout(call, 10)
  await vi.advanceTimersToNextTimerAsync()
  setTimeout(call, 10)
  await vi.runOnlyPendingTimersAsync()
  expect(call).toHaveBeenCalledTimes(4)
})
test("timer objects", () => {
  vi.useFakeTimers()
  const call = vi.fn()
  const timer: any = setTimeout(call, 10)
  expect(timer.unref()).toBe(timer)
  expect(timer.hasRef()).toBe(false)
  vi.advanceTimersByTime(5)
  timer.refresh()
  vi.advanceTimersByTime(5)
  expect(call).not.toHaveBeenCalled()
  vi.advanceTimersByTime(5)
  expect(call).toHaveBeenCalledTimes(1)
  clearTimeout(setTimeout(call, 1))
  vi.runAllTimers()
  expect(call).toHaveBeenCalledTimes(1)
})
test("an error does not stop the clock", () => {
  vi.useFakeTimers()
  const later = vi.fn()
  setTimeout(() => { throw Error("early") }, 1)
  setTimeout(later, 2)
  expect(() => vi.advanceTimersByTime(5)).toThrow("early")
  expect(later).toHaveBeenCalled()
  expect(performance.now()).toBe(5)
})
test("immediates run first", () => {
  vi.useFakeTimers()
  const order: string[] = []
  setTimeout(() => order.push("timeout"), 0)
  setImmediate(() => order.push("immediate"))
  vi.runAllTimers()
  expect(order).toEqual(["immediate", "timeout"])
})
test("waitUntil", async () => {
  let n = 0
  expect(await vi.waitUntil(() => ++n === 3 && "ok", { interval: 5 })).toBe("ok")
  await expect(vi.waitUntil(() => false, { timeout: 20, interval: 5 })).rejects.toThrow("Timed out in waitUntil!")
  await expect(vi.waitUntil(() => { throw Error("at once") })).rejects.toThrow("at once")
})
test("must fail on the wrong elapsed time", () => {
  vi.useFakeTimers()
  vi.advanceTimersByTime(100)
  expect(performance.now()).toBe(101)
})
"""

CHAI = """
test("assert interface", () => {
  assert(true)
  assert.exists(0)
  assert.equal(1, "1" as any)
  assert.deepEqual({ a: [1] }, { a: [1] })
  assert.sameMembers([1, 2], [2, 1])
  assert.throws(() => { throw new TypeError("no") }, TypeError, /no/)
  expect(message(() => assert.exists(null))).toBe("expected null to exist")
  expect(message(() => assert(false, "reason"))).toBe("reason")
  expect(message(() => assert.fail("explicit"))).toBe("explicit")
  expect(Object.keys(assert).length).toBeGreaterThan(140)
  expect(expect.assert).toBe(assert)
})
test("chains", () => {
  expect([1, 2, 3]).to.have.lengthOf(3).and.include(2)
  expect([1, 2, 3]).to.have.length.above(2)
  expect({ a: { b: 1 } }).to.have.nested.property("a.b", 1)
  expect("abc").to.be.a("string").that.matches(/b/)
  expect({ a: 1 }).to.deep.equal({ a: 1 })
  expect(() => { throw new TypeError("no") }).to.throw(TypeError, /no/)
  expect(1).to.not.equal(2)
  expect(1).not.to.equal(2)
  expect(2).to.toBe(2)
  expect(null).to.be.null
  expect(message(() => expect(null).to.exist)).toBe("expected null to exist")
  expect(message(() => expect(1).to.be.a("string"))).toBe("expected 1 to be a string")
  expect(message(() => (expect(1) as any).toBeMissing())).toContain("Invalid Chai property: toBeMissing")
})
test("promises", async () => {
  await expect(Promise.resolve(3)).resolves.to.equal(3)
  await expect(Promise.reject(Error("no"))).rejects.to.throw("no")
  await expect(expect(Promise.resolve(3)).resolves.to.equal(4)).rejects.toThrow("expected 3 to equal 4")
})
test("spies", () => {
  const spy = vi.fn(() => 4)
  spy()
  expect(spy).to.have.been.called
  expect(spy).to.have.been.calledOnce
  expect(spy).to.have.returned(4)
  expect(message(() => expect(spy).to.have.been.calledTwice)).not.toBe("no error")
})
test("plugins and should", () => {
  chai.use(({ Assertion }) => {
    Assertion.addProperty("answer", function (this: any) {
      this.assert(this._obj === 42, "expected #{this} to be 42", "unused", 42)
    })
  })
  void (expect(42).to.be as any).answer
  expect(message(() => (expect(41).to.be as any).answer)).toBe("expected 41 to be 42")
  ;(should as any)()
  ;(5 as any).should.equal(5)
  delete (Object.prototype as any).should
})
test("must fail on a property", () => { expect(undefined).to.exist })
test("must fail on a method", () => { expect([1]).to.include(2) })
test("must fail on assert", () => assert.lengthOf([1], 2))
"""

EXPECT = """
test("messages", () => {
  expect(message(() => expect(1, "count").toBe(2))).toMatch(/^count: /)
  expect(message(() => expect(1, "count").to.equal(2))).toMatch(/^count: /)
  expect(message(() => expect.unreachable("branch"))).toBe('expected "branch" not to be reached')
  expect(message(() => expect.fail("explicit"))).toBe("explicit")
})
test("state", () => {
  const { assertionCalls, currentTestName, testPath } = expect.getState()
  expect(currentTestName).toBe("state")
  expect(testPath).toMatch(/expect\\.test\\.ts$/)
  expect(expect.getState().assertionCalls).toBe(assertionCalls + 2)
  createExpect()(1).toBe(1)
})
test("equality testers and schemas", () => {
  class Length { constructor(public value: number) {} }
  expect.addEqualityTesters([(a, b) => {
    const left = a instanceof Length, right = b instanceof Length
    return left && right ? Math.abs(a.value - b.value) < 1 : left === right ? undefined : false
  }])
  expect({ a: new Length(1) }).toEqual({ a: new Length(1.5) })
  expect({ a: new Length(1) }).not.toEqual({ a: new Length(3) })
  const schema: any = { "~standard": { version: 1, vendor: "test", validate: (value: any) =>
    typeof value === "number" ? { value } : { issues: [{ message: "no number" }] } } }
  expect({ a: 1 }).toEqual({ a: expect.schemaMatching(schema) })
  expect({ a: "1" }).toEqual({ a: expect.not.schemaMatching(schema) })
})
test("custom matchers", () => {
  expect.extend({ toBeEven(value: number) {
    return { pass: value % 2 === 0, message: () => value + " is odd" }
  } })
  const check = (value: number) => expect(value, "parity") as any
  check(2).toBeEven()
  check(1).not.toBeEven()
  check(2).to.be.toBeEven()
  expect(message(() => check(1).toBeEven())).toBe("parity: 1 is odd")
})
test("settled results", async () => {
  const spy = vi.fn(async (value: number) => { if (value < 0) throw Error("negative"); return value })
  await spy(1); await spy(2); await spy(-1).catch(() => {})
  expect(spy).toHaveResolvedTimes(2)
  expect(spy).toHaveResolvedWith(1)
  expect(spy).toHaveNthResolvedWith(2, 2)
  expect(spy).not.toHaveLastResolvedWith(2)
  expect(spy.mock.settledResults.map(result => result.type)).toEqual(["fulfilled", "fulfilled", "rejected"])
})
let reached = false
test("must fail softly and go on", () => {
  expect.soft(1).toBe(2)
  expect.soft([1]).toContain(3)
  reached = true
})
test("soft failures continue", () => { expect(reached).toBe(true); expect.soft(1).toBe(1) })
test("must fail at once in a chain", () => { expect.soft([1]).to.include(3); reached = false })
test("chains are not soft", () => expect(reached).toBe(true))
test("must fail softly after a promise", async () => { await expect.soft(Promise.resolve(1)).resolves.toBe(2) })
"""

MOCKS = """
import { inHelper } from "./meta"
test("mock behavior", async () => {
  const spy = vi.fn(() => 1)
  spy.withImplementation(() => 2, () => { expect(spy()).toBe(2) })
  await spy.withImplementation(() => 3, async () => { await null; expect(spy()).toBe(3) })
  expect(spy()).toBe(1)
  spy.mockThrowOnce(Error("once"))
  expect(spy).toThrow("once")
  expect(spy()).toBe(1)
  expect(vi.fn(spy)).toBe(spy)
})
test("disposal", () => {
  const object = { a() { return 1 } }
  {
    using spy = vi.spyOn(object, "a").mockReturnValue(2)
    expect(spy.getMockName()).toBe("a")
    expect(object.a()).toBe(2)
  }
  expect(object.a()).toBe(1)
})
class Shop {
  open = true
  sell() { return "sold" }
  static find() { return 1 }
}
const library = { run: () => 1, size: 5, list: [1, 2], deep: { get() { return 2 } }, Shop }
test("mockObject", () => {
  const mocked = vi.mockObject(library)
  expect([mocked.run(), mocked.size, mocked.list, mocked.deep.get()]).toEqual([undefined, 5, [], undefined])
  const shop = new mocked.Shop()
  expect(shop.sell()).toBeUndefined()
  vi.mocked(shop.sell).mockReturnValue("mocked")
  expect(shop.sell()).toBe("mocked")
  expect(new mocked.Shop().sell()).toBeUndefined()
  expect(mocked.Shop.prototype.sell).toHaveBeenCalledTimes(3)
  expect(mocked.Shop.find()).toBeUndefined()
  expect(library.run()).toBe(1)
  const spied = vi.mockObject(library, { spy: true })
  expect([spied.run(), spied.list, new spied.Shop().sell()]).toEqual([1, [1, 2], "sold"])
  expect(spied.run).toHaveBeenCalledTimes(1)
})
test("when", async () => {
  const spy = vi.fn((_: unknown): unknown => -1)
  const chain = vi.when(spy).calledWith(1).thenReturn(5).calledWith(2).thenResolveOnce(7)
  expect([spy(1), await spy(2), spy(2), spy(3)]).toEqual([5, 7, -1, -1])
  expect(vi.isWhenChain(chain)).toBe(true)
  expect(chain).toHaveBeenExhausted()
  vi.when(spy, { onUnmatched: "throw" }).calledWith("a").thenThrow(Error("matched"))
  expect(() => spy("a")).toThrow("matched")
  expect(() => spy("b")).toThrow("no behavior")
})
test("import.meta", () => {
  expect((import.meta as any).vitest.test).toBe(test)
  expect(inHelper).toBe("undefined")
  const { MODE, DEV, PROD, SSR } = (import.meta as any).env
  expect([MODE, DEV, PROD, SSR]).toEqual(["test", true, false, true])
})
test("helpers", async () => {
  expect(vi.defineHelper((value: number) => value + 1)(1)).toBe(2)
  await vi.dynamicImportSettled()
  vi.setConfig({ hookTimeout: 100, testTimeout: 500 })
  vi.resetConfig()
  assertType<number>(1)
  expectTypeOf(1).toBeNumber()
})
"""

REGISTRATION = """
let tries = 0, repeats = 0
test("retry", { retry: 2 }, () => { expect(++tries).toBe(3) })
test("repeats", { repeats: 2 }, () => { repeats++ })
test("attempts", () => expect([tries, repeats]).toEqual([3, 3]))
test.fails("expected failure", () => { expect(1).toBe(2) })
test("must fail after its retries", { retry: 1 }, () => { throw Error("always") })
test.fails("must fail when nothing fails", () => {})
test.each([[1], [2, 3]] as any)("short row %i", (a: any, b: any) => { expect(a + (b ?? a)).toBeGreaterThan(1) })
test.each([1])("options %i", { timeout: 500 }, value => { expect(value).toBe(1) })
test.for([[1, 2]])("for %i", ([a, b], { expect }) => { expect(a + b).toBe(3) })
test.concurrent("concurrent", async ({ expect }) => { expect(1).toBe(1) })
test.runIf(true).each([1])("runIf %i", value => { expect(value).toBe(1) })
describe.for([[1, 2]])("suite %i", ([a, b]) => { test("row", () => expect(a + b).toBe(3)) })
describe.shuffle("shuffle", () => { test("one", () => {}) })
describe("inherited options", { retry: 1 }, () => {
  let n = 0
  test("retry", () => { expect(++n).toBe(2) })
})
const log: string[] = []
describe("around", () => {
  aroundAll(async run => { log.push("A"); await run(); log.push("a") })
  aroundEach(async run => { log.push("E"); await run(); log.push("e") })
  beforeAll(() => { log.push("B") })
  beforeEach(() => { log.push("b") })
  afterEach(() => { log.push("c") })
  test("body", () => { log.push("1") })
})
test("around order", () => expect(log.splice(0)).toEqual(["A", "B", "E", "b", "1", "c", "e", "a"]))
describe("without run", () => {
  aroundEach(async () => {})
  test("must fail when the hook skips it", () => {})
})
test("context", async ({ task, signal, annotate }) => {
  expect(task).toMatchObject({ name: "context", type: "test", file: { name: "registration.test.ts" } })
  expect(task.fullName).toBe("registration.test.ts > context")
  expect(signal.aborted).toBe(false)
  expect(await annotate("note", "warning")).toMatchObject({ message: "note", type: "warning" })
})
"""

FIXTURES = """
const log: string[] = []
const base = test.extend<{ db: string, kind: string }>({
  db: async ({}, use) => { log.push("open"); await use("db"); log.push("close") },
  kind: "x",
})
base("starts what is used", ({ db, kind }) => { expect(db + kind).toBe("dbx") })
base("stops afterwards", () => { expect(log.slice(-2)).toEqual(["open", "close"]) })
base.for([1])("for %i", (row, { db }) => { expect(db + row).toBe("db1") })
const extended = base
  .extend("label", ({ db, kind }) => db + kind + "!")
  .extend("auto", { auto: true }, () => { log.push("auto") })
extended("builder", ({ label }) => { expect(label).toBe("dbx!"); expect(log).toContain("auto") })
describe("overridden", () => {
  extended.override({ kind: "y" })
  extended("label", ({ label }) => expect(label).toBe("dby!"))
})
extended("not overridden", ({ label }) => expect(label).toBe("dbx!"))
let started = 0
const shared = test.extend("id", { scope: "file" }, () => ++started)
shared.beforeAll(({ id }) => { log.push("id " + id) })
shared("first use", ({ id }) => { expect(id).toBe(1); expect(log).toContain("id 1") })
shared("second use", ({ id }) => expect(id).toBe(1))
describe("hooks", () => {
  let seen = ""
  base.beforeEach(({ db }: any) => { seen = db })
  base("share fixtures", ({ db }) => expect(seen).toBe(db))
})
describe("aroundEach", () => {
  const order: string[] = []
  const nested = test
    .extend("outer", async ({}, { onCleanup }: any) => { onCleanup(() => { order.push("outer") }) })
    .extend("inner", async ({}, { onCleanup }: any) => { onCleanup(() => { order.push("inner") }) })
  nested.aroundEach(async (run: any, { outer }: any) => { await run(); order.push("hook") })
  nested("start", ({ inner }) => {})
  nested("order", () => expect(order).toEqual(["inner", "hook", "outer"]))
})
const broken = test.extend<{ value: number }>({ value: async ({}, use) => { throw Error("setup") } })
broken("must fail in a fixture", ({ value }) => {})
const leaking = test.extend<{ value: number }>({ value: async ({}, use) => { await use(1); throw Error("cleanup") } })
leaking("must fail in a cleanup", ({ value }) => { expect(value).toBe(1) })
test("unknown fixture", () => {
  expect(() => base.extend({ bad: async ({ nothing }: any, use: any) => use(1) })).toThrow('unknown fixture "nothing"')
})
"""

DATA = """
const encoded = btoa("export default 4; export const later = await Promise.resolve(5)")
test("computed base64", async () => {
  const url = "data:text/javascript;base64," + encoded
  const module = await import(url)
  expect(module.default + module.later).toBe(9)
  expect(await import(url)).toBe(module)
})
test("literal text", async () => {
  const module = await import("data:text/javascript,import {sep} from 'node:path'; export default sep + '%20'")
  expect(module.default).toBe("/ ")
})
test("webassembly", async () => {
  // (module (func (export "answer") (result i32) i32.const 42))
  const bytes = "AGFzbQEAAAABBQFgAAF/AwIBAAcKAQZhbnN3ZXIAAAoGAQQAQSoL"
  const module = await import("data:application/wasm;base64," + bytes)
  expect(module.answer()).toBe(42)
})
test("wrong types", async () => {
  await expect(import("data:text/plain,x" + "")).rejects.toThrow("Unknown module format")
  const json = "data:application/json,{}"
  await expect(import(json)).rejects.toThrow('needs an import attribute of "type: json"')
})
test("must fail on a broken module", async () => { await import("data:text/javascript,throw Error('inside')" + "") })
"""

WARNINGS = """
const label = (value: string) => {
  switch (value) { case "a": return 1; case "a": return 2; case "b": return 3 }
}
const object = { a: 1, a: 2 } as any
test("suspicious code still runs", () => {
  expect([label("a"), label("b"), object.a]).toEqual([1, 3, 2])
  expect(typeof (null as any) === "undefned").toBe(false)
  expect([1].indexOf(NaN) === NaN).toBe(false)
})
"""

SOURCES = {
    "source.ts": """
        export function f() { return 1 }
        export const local = () => f()
        export let count = 0
        export const increment = () => { count++ }
    """,
    "user.ts": "import { f } from './source'; export const use = () => f()",
    "barrel.ts": "export * from './source'",
    "meta.ts": "export const inHelper = typeof (import.meta as any).vitest",
}
TESTS = {
    "returned.test.ts": RETURNED_VI, "constructors.test.ts": ASYNC_CONSTRUCTORS, "poll.test.ts": POLL,
    "spies.test.ts": SPIES, "timers.test.ts": TIMERS, "chai.test.ts": CHAI, "expect.test.ts": EXPECT,
    "mocks.test.ts": MOCKS, "registration.test.ts": REGISTRATION, "fixtures.test.ts": FIXTURES,
    "data.test.ts": DATA, "warnings.test.ts": WARNINGS,
}

# Module graphs with top-level await, import cycles and mocks. These need their
# own directory per case, since each one replaces the same module.
GRAPH = {
    "async.ts": "await Promise.resolve(); export const v = 1",
    "barrel.ts": "export * from './async'; export const own = 2",
    "left.ts": "import { r } from './right'; await null; export const l = 'l'; export const both = () => l + r()",
    "right.ts": "import { l } from './left'; export const r = () => 'r' + l",
    "lazy.ts": "export const load = async () => (await import('./barrel')).v",
    "index.ts": "export * from './foo'; export * from './bar'",
    "foo.ts": "import { bar } from './index'; export const foo = () => 'foo' + bar()",
    "bar.ts": "export const bar = () => 'bar'; export const list = [1]; export class Box { open() { return 1 } }",
    "user.ts": "import { foo, bar } from './index'; export const use = () => foo() + '-' + bar()",
    "manual.ts": "export const kind = 'real'",
    "loaded.ts": "export const state = { loud: 0 }",
    "loud.ts": "import { state } from './loaded'; state.loud++; export const loud = 0",
    "__mocks__/manual.ts": "import { vi } from 'vitest'; export const kind = 'manual'; export const extra = vi.fn(() => 1)",
}
PARTIAL = "vi.mock('./index', async original => ({ ...(await original<any>()), bar: () => 'BAR' }))\n"
GRAPHS = {
    "static": """
        import { v, own } from './barrel'
        import { both } from './left'
        import { load } from './lazy'
        test("awaits", async () => {
          expect([v, own, both()]).toEqual([1, 2, 'lrl'])
          expect(await Promise.all([load(), load(), import('./async').then(m => m.v)])).toEqual([1, 1, 1])
        })
    """,
    "original": "import { use } from './user'\n" + PARTIAL + """
        test("the original keeps its own cycle", () => expect(use()).toBe('foobar-BAR'))
    """,
    "dynamic": PARTIAL + """
        beforeEach(() => { vi.resetModules() })
        test.each([1, 2])("import %i", async () => {
          const [a, b] = await Promise.all([import('./user'), import('./user')])
          expect([a.use(), b.use()]).toEqual(['foobar-BAR', 'foobar-BAR'])
        })
    """,
    "promise": """
        import { use } from './user'
        vi.mock('./index', original => original<any>().then((all: any) => ({ ...all, bar: () => 'then' })))
        test("without async", () => expect(use()).toBe('foobar-then'))
    """,
    "helper": """
        import { use } from './user'
        const create = vi.hoisted(() => async () => ({ foo: () => 'f', bar: () => 'b' }))
        vi.mock('./index', () => create())
        test("a call returns the promise", () => expect(use()).toBe('f-b'))
    """,
    "automock": """
        import * as bar from './bar'
        import { use } from './user'
        vi.mock('./bar')
        test("without a factory", async () => {
          expect([bar.bar(), bar.list, new bar.Box().open(), use()]).toEqual([undefined, [], undefined, 'fooundefined-undefined'])
          vi.mocked(bar.bar).mockReturnValue('set')
          expect(use()).toBe('fooset-set')
          expect((await vi.importActual<typeof bar>('./bar')).bar()).toBe('bar')
          const copy = await vi.importMock<typeof bar>('./foo') as any
          expect(copy.foo()).toBeUndefined()
        })
    """,
    "directory": """
        import * as manual from './manual'
        vi.mock('./manual')
        test("prefers __mocks__", () => {
          expect(manual.kind).toBe('manual')
          expect((manual as any).extra()).toBe(1)
          expect((manual as any).extra).toHaveBeenCalledTimes(1)
        })
    """,
    "import": """
        import { state } from './loaded'
        vi.mock('./foo', () => ({ foo: 'factory' }))
        vi.mock('./lazy', async () => ({ load: await Promise.resolve('async') }))
        vi.mock('./bar', { spy: true })
        vi.mock('./virtual', () => ({ here: true }))
        test("importMock uses the registered mock", async () => {
          const foo = await vi.importMock<any>('./foo')
          expect(foo.foo).toBe('factory')
          expect(await import('./foo')).toBe(foo)
          expect((await vi.importMock<any>('./lazy')).load).toBe('async')
          expect((await vi.importMock<any>('./virtual')).here).toBe(true)
          const bar = await vi.importMock<any>('./bar')
          expect(bar.bar()).toBe('bar')
          expect(bar.bar).toHaveBeenCalledTimes(1)
        })
        test("later mocks", async () => {
          vi.doMock('./left', () => ({ l: 'later' }))
          await import('./async') // Vitest registers vi.doMock with the next import().
          expect((await vi.importMock<any>('./left')).l).toBe('later')
          vi.doMock('./loud', () => ({ loud: 1 }))
          await import('./async')
          expect((await vi.importMock<any>('./loud')).loud).toBe(1)
          expect(state.loud).toBe(0)
        })
        test("a failing factory", async () => {
          vi.doMock('./right', () => { throw Error('inside') })
          await import('./async')
          await expect(vi.importMock('./right')).rejects.toThrow()
        })
        test("importMock prefers __mocks__", async () => {
          const manual = await vi.importMock<any>('./manual')
          expect([manual.kind, manual.extra()]).toEqual(['manual', 1])
          expect((await import('./manual')).kind).toBe('real')
        })
        test("doMock prefers __mocks__", async () => {
          vi.resetModules()
          vi.doMock('./manual')
          expect((await import('./manual')).kind).toBe('manual')
        })
    """,
    "mutation": """
        import * as bar from './bar'
        import { foo } from './foo'
        import './index'
        vi.mock('./bar', async original => ({ ...(await original<any>()), bar: () => 'factory' }))
        test("must fail on the original value", () => expect(bar.bar()).toBe('bar'))
    """,
}


class VitestAPI(unittest.TestCase):
    maxDiff = None

    def project(self, files):
        tmp = TemporaryDirectory(prefix="vitest api ")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        for name, source in files.items():
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text(IMPORTS + source if ".test." in name else source)
        return root

    def check_titles(self, results):
        self.assertTrue(results)
        wrong = [(title, status) for title, status in results
                 if status != ("failed" if "must fail" in title else "passed")]
        self.assertEqual(wrong, [])

    def native(self, root, *args):
        proc = subprocess.run(
            [BIN, "--framework", "vitest", "--json", "--test-ids", *args], cwd=root,
            env={"PATH": "", "HOME": str(root), "XDG_CACHE_HOME": str(root)},
            capture_output=True, text=True, timeout=60, check=False,
        )
        report = json.loads(proc.stdout)
        self.assertEqual(report["engine"], "blood")
        self.assertEqual(proc.returncode, int(report["failed"] > 0), proc)
        self.assertEqual(report["passed"] + report["failed"], len(report["tests"]), report["errors"])
        return [(json.dumps(t), t["status"]) for t in report["tests"]]

    def reference(self, root):
        (root / "node_modules").symlink_to(Path(RUNNERS).resolve() / "node_modules")
        out = root / "result.json"
        subprocess.run([NODE, "node_modules/vitest/vitest.mjs", "run", "--reporter=json", f"--outputFile={out}"],
                       cwd=root, capture_output=True, timeout=120, check=False)
        report = json.loads(out.read_text())
        return [(a["fullName"], a["status"]) for f in report["testResults"] for a in f["assertionResults"]]

    def native_packages(self, root):
        # The refusal of an external namespace needs a package that Node loads.
        package = root / "node_modules/chai"
        package.mkdir(parents=True)
        (package / "package.json").write_text('{"name":"chai","type":"module","exports":"./index.js"}')
        (package / "index.js").write_text("export const expect = () => {}")

    def test_api(self):
        root = self.project({**SOURCES, **TESTS})
        self.native_packages(root)
        self.check_titles(self.native(root))
        self.check_titles(self.native(root, "--serial"))

    def test_module_graphs(self):
        files = {f"{case}/{name}": source for case in GRAPHS for name, source in GRAPH.items()}
        root = self.project(files | {f"{case}/{case}.test.ts": source for case, source in GRAPHS.items()})
        self.check_titles(self.native(root))

    def test_manual_mock_added_and_removed_between_runs(self):
        root = self.project({"manual.ts": "export const kind = () => 'real'", "a.test.ts": """
            import { kind } from './manual'
            vi.mock('./manual')
            test("kind", () => expect(kind()).toBe('manual'))
        """})
        mock = root / "__mocks__/manual.ts"
        for exists in (False, True, False):
            if exists:
                mock.parent.mkdir()
                mock.write_text("export const kind = () => 'manual'")
            elif mock.exists():
                shutil.rmtree(mock.parent)
            [(_, status)] = self.native(root)
            self.assertEqual(status, "passed" if exists else "failed")

    def test_hooks_return_their_framework_object(self):
        # Tracking async contexts inspects returned values for generators.
        cases = {
            "jest": ("@jest/globals", "jest", "jest.useRealTimers()"),
            "bun": ("bun:test", "vi", "vi.useRealTimers()"),
            "rstest": ("@rstest/core", "rs", "rs.useRealTimers()"),
        }
        for framework, (module, name, call) in cases.items():
            with self.subTest(framework=framework):
                root = self.project({"a.spec.ts": f"""
                    import {{ AsyncLocalStorage }} from "node:async_hooks"
                    import {{ {name}, test, expect, beforeEach, afterEach }} from "{module}"
                    beforeEach(() => {{ {call} }})
                    afterEach(() => {call})
                    test("one", () => {{ new AsyncLocalStorage(); expect(1).toBe(1) }})
                """})
                proc = subprocess.run([BIN, "--native", "--json", "a.spec.ts"], cwd=root, env={"PATH": ""},
                                      capture_output=True, text=True, timeout=20, check=False)
                report = json.loads(proc.stdout)
                self.assertEqual((report["passed"], report["failed"], proc.returncode), (1, 0, 0), report)

    @unittest.skipUnless(RUNNERS and NODE, "set BLOODTEST_RUNNERS to an npm project with Vitest 5.1")
    def test_vitest_agrees(self):
        self.check_titles(self.reference(self.project({**SOURCES, **TESTS})))
        files = {f"{case}/{name}": source for case in GRAPHS for name, source in GRAPH.items()}
        self.check_titles(self.reference(self.project(
            files | {f"{case}/{case}.test.ts": source for case, source in GRAPHS.items()})))


if __name__ == "__main__":
    unittest.main()
