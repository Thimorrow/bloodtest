"use strict";
// Compiled once per file in hot mode. Each call registers a fresh suite.
let types, streams;
for (const key of [
  "TransformStream",
  "ReadableStream",
  "WritableStream",
  "ByteLengthQueuingStrategy",
  "CountQueuingStrategy",
]) {
  if (!(key in globalThis))
    Object.defineProperty(globalThis, key, {
      configurable: true,
      get() {
        streams ??= loadStreams();
        return streams[key];
      },
      set(value) {
        Object.defineProperty(globalThis, key, {
          value,
          configurable: true,
          writable: true,
        });
      },
    });
}
function show(x) {
  if (typeof x === "bigint") return x + "n";
  if (typeof x === "number" && !Number.isFinite(x)) return String(x);
  if (Object.is(x, -0)) return "-0";
  if (x instanceof Error) return String(x);
  try {
    return JSON.stringify(x) ?? String(x);
  } catch {
    return String(x);
  }
}
function equal(a, b, strict = false, stack = []) {
  if (!a || !b || typeof a !== "object" || typeof b !== "object")
    return Object.is(a, b);
  const pa = Object.getPrototypeOf(a),
    pb = Object.getPrototypeOf(b);
  if (strict && pa !== pb) return false;
  // A pair must point back to the same depth on both sides. A one-way
  // cycle check could incorrectly match a nested object against its parent.
  for (let i = stack.length - 2; i >= 0; i -= 2) {
    if (stack[i] === a || stack[i + 1] === b)
      return stack[i] === a && stack[i + 1] === b;
  }
  if (a === b) return true;
  stack.push(a, b);
  try {
    if (Array.isArray(a)) {
      if (!Array.isArray(b) || a.length !== b.length) return false;
    } else if (
      (pa !== Object.prototype && pa !== null) ||
      (pb !== Object.prototype && pb !== null)
    ) {
      if (a instanceof Date || b instanceof Date)
        return a instanceof Date && b instanceof Date && Object.is(+a, +b);
      if (a instanceof RegExp || b instanceof RegExp)
        return (
          a instanceof RegExp && b instanceof RegExp && String(a) === String(b)
        );
      if (
        a instanceof Set ||
        b instanceof Set ||
        a instanceof Map ||
        b instanceof Map
      ) {
        if (pa !== pb || a.size !== b.size) return false;
        const remaining = new Set(b);
        for (const x of a) {
          if (a instanceof Set && remaining.delete(x)) continue;
          let found = false;
          for (const y of remaining) {
            if (equal(x, y, strict, stack)) {
              remaining.delete(y);
              found = true;
              break;
            }
          }
          if (!found) return false;
        }
        return true;
      }
      if (Array.isArray(b)) return false;
      throw Error("Unsupported object in toEqual");
    }
    const keys = Reflect.ownKeys(a);
    let count = 0;
    for (let i = 0; i < keys.length; i++) {
      const key = keys[i];
      if (!Object.prototype.propertyIsEnumerable.call(a, key)) continue;
      const actual = a[key];
      if (!strict && actual === undefined) continue;
      if (!Object.prototype.propertyIsEnumerable.call(b, key)) return false;
      const other = b[key];
      if (!equal(actual, other, strict, stack)) return false;
      count++;
    }
    const otherKeys = Reflect.ownKeys(b);
    for (let i = 0; i < otherKeys.length; i++) {
      const key = otherKeys[i];
      if (
        Object.prototype.propertyIsEnumerable.call(b, key) &&
        (strict || b[key] !== undefined)
      )
        count--;
    }
    return count === 0;
  } finally {
    stack.length -= 2;
  }
}
function subset(actual, expected) {
  if (
    !expected ||
    typeof expected !== "object" ||
    expected instanceof RegExp ||
    expected instanceof Date
  )
    return equal(actual, expected);
  if (!actual || typeof actual !== "object") return false;
  if (
    Array.isArray(expected) &&
    (!Array.isArray(actual) || actual.length !== expected.length)
  )
    return false;
  if (
    !Array.isArray(expected) &&
    Object.getPrototypeOf(expected) !== Object.prototype
  )
    throw Error("Unsupported toMatchObject value");
  return Object.keys(expected).every(
    (k) => Object.hasOwn(actual, k) && subset(actual[k], expected[k]),
  );
}
class Match {
  constructor(x, neg = false) {
    this.x = x;
    this.neg = neg;
  }
  get not() {
    return new Match(this.x, !this.neg);
  }
  check(ok, method, expected) {
    if (Boolean(ok) === this.neg)
      throw Error(
        "expected " +
          show(this.x) +
          (this.neg ? " not " : " ") +
          method +
          " " +
          show(expected),
      );
  }
  toBeInstanceOf(x) {
    this.check(this.x instanceof x, "to be instance of", x.name);
  }
  toHaveProperty(path, expected) {
    const keys = Array.isArray(path)
      ? path
      : path.replace(/\[(\d+)\]/g, ".$1").split(".");
    let value = this.x;
    const present = keys.every((key) => {
      if (value == null || !(key in Object(value))) return false;
      value = value[key];
      return true;
    });
    this.check(
      present && (arguments.length === 1 || equal(value, expected)),
      "to have property",
      path,
    );
  }
  toMatchObject(x) {
    this.check(subset(this.x, x), "toMatchObject", x);
  }
  toBe(x) {
    this.check(Object.is(this.x, x), "toBe", x);
  }
  toEqual(x) {
    this.check(equal(this.x, x), "toEqual", x);
  }
  toStrictEqual(x) {
    this.check(equal(this.x, x, true), "toStrictEqual", x);
  }
  toBeTruthy() {
    this.check(this.x, "to be truthy", true);
  }
  toBeFalsy() {
    this.check(!this.x, "to be falsy", false);
  }
  toBeDefined() {
    this.check(this.x !== undefined, "to be defined", true);
  }
  toBeUndefined() {
    this.toBe(undefined);
  }
  toBeNull() {
    this.toBe(null);
  }
  toBeNaN() {
    this.check(Number.isNaN(this.x), "to be", NaN);
  }
  toBeGreaterThan(x) {
    this.check(this.x > x, ">", x);
  }
  toBeLessThan(x) {
    this.check(this.x < x, "<", x);
  }
  toBeGreaterThanOrEqual(x) {
    this.check(this.x >= x, ">=", x);
  }
  toBeLessThanOrEqual(x) {
    this.check(this.x <= x, "<=", x);
  }
  toBeCloseTo(x, p = 2) {
    this.check(
      this.x === x || Math.abs(this.x - x) < 0.5 * 10 ** -p,
      "to be close to",
      x,
    );
  }
  toHaveLength(x) {
    this.check(this.x.length === x, "to have length", x);
  }
  toContain(x) {
    this.check(this.x.includes(x), "to contain", x);
  }
  toMatch(x) {
    this.check(
      x instanceof RegExp ? x.test(this.x) : this.x.includes(x),
      "to match",
      String(x),
    );
  }
  toThrow(x) {
    if (typeof this.x !== "function")
      throw TypeError("toThrow requires a function");
    let match = false;
    try {
      this.x();
    } catch (e) {
      const message = String(e?.message ?? e);
      match =
        x === undefined ||
        (typeof x === "function"
          ? e instanceof x
          : x instanceof RegExp
            ? x.test(message)
            : message.includes(String(x)));
    }
    this.check(match, "to throw", x);
  }
}
function expect(x) {
  return new Match(x);
}
return function execute(filter, factories, links) {
  const state = {};
  const report = { passed: 0, failed: 0, skipped: 0, errors: [], logs: [] };
  function log(...args) {
    report.logs.push(
      args.map((x) => (typeof x === "string" ? x : show(x))).join(" "),
    );
  }
  const console = { log, error: log, warn: log, info: log, debug: log };
  function suite(name, skip) {
    return {
      name,
      skip,
      items: [],
      beforeEach: [],
      afterEach: [],
      beforeAll: [],
      afterAll: [],
    };
  }
  let current = suite("", false);
  let collecting = true;
  function checkCallback(fn) {
    if (!collecting || typeof fn !== "function" || fn.length)
      throw Error("Only zero-argument test callbacks are supported");
  }
  function add(name, fn, skip) {
    if (!skip) checkCallback(fn);
    current.items.push({
      name: current.name + name,
      fn,
      skip: current.skip || skip,
    });
  }
  function test(name, fn) {
    add(name, fn, false);
  }
  test.skip = test.todo = (name) => add(name, null, true);
  const it = test;
  function group(name, fn, skip) {
    checkCallback(fn);
    const parent = current;
    current = suite(parent.name + name + " > ", parent.skip || skip);
    parent.items.push(current);
    try {
      if (fn()?.then) throw Error("async describe is unsupported");
    } finally {
      current = parent;
    }
  }
  function describe(name, fn) {
    group(name, fn, false);
  }
  describe.skip = (name, fn) => group(name, fn, true);
  function each(register) {
    return (rows) => (template, fn) => {
      if (!Array.isArray(rows) || typeof fn !== "function")
        throw TypeError("each requires a table and callback");
      for (const [i, row] of rows.entries()) {
        const args = Array.isArray(row) ? row : [row];
        let pos = 0;
        const name = template.replace(
          /%[%#sifdjoO]|\$([a-zA-Z_]\w*(?:\.\w+)*)/g,
          (token, path) => {
            if (path)
              return String(path.split(".").reduce((v, k) => v?.[k], row));
            if (token === "%%") return "%";
            if (token === "%#") return String(i);
            const v = args[pos++];
            return token === "%s" ? String(v) : show(v);
          },
        );
        register(name, () => fn(...args));
      }
    };
  }
  for (const register of [test, describe, test.skip, describe.skip])
    register.each = each(register);
  const hook = (key) => (fn) => {
    checkCallback(fn);
    current[key].push(fn);
  };
  const beforeEach = hook("beforeEach"),
    afterEach = hook("afterEach");
  const beforeAll = hook("beforeAll"),
    afterAll = hook("afterAll");
  const api = {
    get expectTypeOf() {
      types ??= loadTypes();
      return types.expectTypeOf;
    },
    test,
    it,
    describe,
    expect,
    beforeEach,
    afterEach,
    beforeAll,
    afterAll,
  };
  // A fresh CommonJS module table on every run, even in --hot mode.
  const cache = [];
  function load(index) {
    if (cache[index]) return cache[index].exports;
    const module = (cache[index] = { exports: {} });
    function require(name) {
      if (["vitest", "bun:test", "bloodtest", "@jest/globals"].includes(name))
        return api;
      if (!Object.hasOwn(links[index], name))
        throw Error("Unsupported import " + name);
      return load(links[index][name]);
    }
    factories[index](api, console)(module, module.exports, require);
    return module.exports;
  }
  function failure(name, error) {
    report.failed++;
    report.errors.push(
      name +
        ": " +
        String(error) +
        (error?.stack
          ? "\n" + error.stack.split("\n").slice(0, 3).join("\n")
          : ""),
    );
  }
  function selected(item) {
    return item.items
      ? item.items.some(selected)
      : !item.skip && item.name.includes(filter);
  }
  async function run(s, parents) {
    if (!selected(s)) {
      for (const item of s.items) {
        if (item.items) await run(item, []);
        else report.skipped++;
      }
      return;
    }
    const chain = parents.concat(s);
    const before = chain.flatMap((g) => g.beforeEach);
    const after = chain
      .slice()
      .reverse()
      .flatMap((g) => g.afterEach);
    try {
      for (const f of s.beforeAll) await f();
      for (const item of s.items) {
        if (item.items) {
          await run(item, chain);
          continue;
        }
        if (!selected(item)) {
          report.skipped++;
          continue;
        }
        const previous = report.failed;
        try {
          if (before.length) for (const f of before) await f();
          const value = item.fn.call(undefined);
          if (value && typeof value.then === "function") await value;
        } catch (e) {
          failure(item.name, e);
        }
        if (after.length)
          for (const f of after) {
            try {
              await f();
            } catch (e) {
              failure(item.name + " (afterEach)", e);
            }
          }
        if (previous === report.failed) report.passed++;
      }
    } catch (e) {
      failure(s.name + "beforeAll", e);
    } finally {
      for (const f of s.afterAll) {
        try {
          await f();
        } catch (e) {
          failure(s.name + "afterAll", e);
        }
      }
    }
  }
  async function start() {
    try {
      load(0);
      collecting = false;
      if (!current.items.length) throw Error("No tests registered");
      await run(current, []);
    } catch (e) {
      failure("suite", e);
    }
    state.report = JSON.stringify(report);
  }
  start();
  return state;
};
