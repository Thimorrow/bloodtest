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
  if (x instanceof Error || x instanceof RegExp) return String(x);
  if (x instanceof Map || x instanceof Set)
    return (x instanceof Map ? "Map " : "Set ") + show([...x]);
  try {
    return JSON.stringify(x) ?? String(x);
  } catch {
    return String(x);
  }
}
function enumerable(obj, key) {
  return Object.prototype.propertyIsEnumerable.call(obj, key);
}
function sameEntries(a, b, mode, stack) {
  const map = a instanceof Map;
  let remaining;
  for (const x of a.keys()) {
    if (x === null || typeof x !== "object") {
      if (!b.has(x) || (map && !equal(a.get(x), b.get(x), mode, stack)))
        return false;
      continue;
    }
    // Consume each deep match once. Even identical object keys must pass
    // the cycle check when one is a reference to an ancestor.
    remaining ??= new Set(b.keys());
    if (
      remaining.has(x) &&
      !stack.includes(x) &&
      (!map || equal(a.get(x), b.get(x), mode, stack))
    ) {
      remaining.delete(x);
      continue;
    }
    let found = false;
    for (const y of remaining) {
      if (
        equal(x, y, mode, stack) &&
        (!map || equal(a.get(x), b.get(y), mode, stack))
      ) {
        remaining.delete(y);
        found = true;
        break;
      }
    }
    if (!found) return false;
  }
  return true;
}
function equal(a, b, mode, stack) {
  if (!a || !b || typeof a !== "object" || typeof b !== "object")
    return Object.is(a, b);
  stack ??= [];
  const strict = mode === "strict";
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
    if (
      mode === "subset" &&
      (pb === Object.prototype || pb === null || Array.isArray(b))
    ) {
      if (Array.isArray(b) && (!Array.isArray(a) || a.length !== b.length))
        return false;
      for (const key of Reflect.ownKeys(b))
        if (
          enumerable(b, key) &&
          (!Object.hasOwn(a, key) || !equal(a[key], b[key], mode, stack))
        )
          return false;
      return true;
    }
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
        // A collection is matched in full, even inside toMatchObject.
        if (
          pa !== pb ||
          a.size !== b.size ||
          !sameEntries(a, b, strict ? "strict" : undefined, stack)
        )
          return false;
      } else if (Array.isArray(b)) return false;
      else throw Error("Unsupported object in toEqual");
    }
    const keys = Reflect.ownKeys(a);
    let count = 0;
    for (let i = 0; i < keys.length; i++) {
      const key = keys[i];
      if (!enumerable(a, key)) continue;
      const actual = a[key];
      if (!strict && actual === undefined) continue;
      if (!enumerable(b, key)) return false;
      const other = b[key];
      if (!equal(actual, other, mode, stack)) return false;
      count++;
    }
    const otherKeys = Reflect.ownKeys(b);
    for (let i = 0; i < otherKeys.length; i++) {
      const key = otherKeys[i];
      if (enumerable(b, key) && (strict || b[key] !== undefined)) count--;
    }
    return count === 0;
  } finally {
    stack.length -= 2;
  }
}
function numeric(x) {
  if (typeof x !== "number" && typeof x !== "bigint")
    throw TypeError("Comparison requires numbers or bigints");
  return x;
}
function isPattern(x) {
  return typeof x === "string" || x instanceof RegExp;
}
function matches(text, pattern) {
  // Never consume or inherit the caller's lastIndex for a global/sticky regex.
  if (typeof pattern === "string") return text.includes(pattern);
  if (pattern.global || pattern.sticky) pattern = new RegExp(pattern);
  return pattern.test(text);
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
      : path
          .replace(/\[(\d+)\]/g, (_, i, pos) => (pos ? "." : "") + i)
          .split(".");
    if (!keys.length)
      throw TypeError("toHaveProperty requires a non-empty path");
    let value = this.x;
    for (const key of keys) {
      if (key === undefined) throw TypeError("Invalid property path");
      if (value == null || !(key in Object(value)))
        return this.check(false, "to have property", path);
      value = value[key];
    }
    this.check(
      arguments.length === 1 || equal(value, expected),
      "to have property",
      path,
    );
  }
  toMatchObject(x) {
    if (!this.x || !x || typeof this.x !== "object" || typeof x !== "object")
      throw TypeError("toMatchObject requires two objects");
    this.check(equal(this.x, x, "subset"), "toMatchObject", x);
  }
  toBe(x) {
    this.check(Object.is(this.x, x), "toBe", x);
  }
  toEqual(x) {
    this.check(equal(this.x, x), "toEqual", x);
  }
  toStrictEqual(x) {
    this.check(equal(this.x, x, "strict"), "toStrictEqual", x);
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
    this.check(numeric(this.x) > numeric(x), ">", x);
  }
  toBeLessThan(x) {
    this.check(numeric(this.x) < numeric(x), "<", x);
  }
  toBeGreaterThanOrEqual(x) {
    this.check(numeric(this.x) >= numeric(x), ">=", x);
  }
  toBeLessThanOrEqual(x) {
    this.check(numeric(this.x) <= numeric(x), "<=", x);
  }
  toBeCloseTo(x, p = 2) {
    if (
      typeof this.x !== "number" ||
      typeof x !== "number" ||
      !Number.isInteger(p)
    )
      throw TypeError("toBeCloseTo requires numbers and an integer precision");
    this.check(
      this.x === x || Math.abs(this.x - x) < 0.5 * 10 ** -p,
      "to be close to",
      x,
    );
  }
  toHaveLength(x) {
    const length = this.x?.length;
    if (typeof length !== "number" || !Number.isSafeInteger(x) || x < 0)
      throw TypeError("toHaveLength needs a length and a non-negative integer");
    this.check(length === x, "to have length", x);
  }
  toContain(x) {
    if (typeof this.x === "string" && typeof x !== "string")
      throw TypeError("String containment requires a string");
    this.check(
      this.x instanceof Set ? this.x.has(x) : this.x.includes(x),
      "to contain",
      x,
    );
  }
  toMatch(x) {
    if (typeof this.x !== "string" || !isPattern(x))
      throw TypeError("toMatch requires text and a string or RegExp pattern");
    this.check(matches(this.x, x), "to match", x);
  }
  toThrow(x) {
    const fn = this.x;
    if (typeof fn !== "function")
      throw TypeError("toThrow requires a function");
    if (
      x !== undefined &&
      typeof x !== "function" &&
      !(x instanceof Error) &&
      !isPattern(x)
    )
      throw TypeError("toThrow needs an error, constructor, string or RegExp");
    let match = false;
    try {
      fn();
    } catch (e) {
      if (x === undefined) match = true;
      else if (typeof x === "function") match = e instanceof x;
      else if (x instanceof Error)
        match = e instanceof x.constructor && e.message === x.message;
      else match = matches(String(e?.message ?? e), x);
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
  function checkCallback(fn, args = 0, skip = false) {
    if (!collecting)
      throw Error("Cannot register tests, suites or hooks after collection");
    if (skip) return;
    if (typeof fn !== "function" || fn.length > args)
      throw TypeError(
        args
          ? "each callback requires more arguments than the row provides"
          : "Only zero-argument test callbacks are supported",
      );
    if (Object.prototype.toString.call(fn).endsWith("GeneratorFunction]"))
      throw TypeError("Generator callbacks are unsupported");
  }
  function add(name, fn, skip) {
    checkCallback(fn, 0, skip);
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
      if (!Array.isArray(rows) || !rows.length || Object.hasOwn(rows, "raw"))
        throw TypeError("each requires a non-empty array of rows");
      if (typeof fn !== "function") throw TypeError("each requires a callback");
      for (const [i, row] of rows.entries()) {
        const args = Array.isArray(row) ? row : [row];
        // Validate the callback before the wrapper hides its arity.
        checkCallback(fn, args.length, register === test.skip);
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
  function diagnostic(name, error) {
    let text = "Unprintable thrown value";
    try {
      text = String(error);
      const stack = error?.stack;
      if (typeof stack === "string")
        text += "\n" + stack.split("\n").slice(0, 3).join("\n");
    } catch {
      // A broken toString or stack getter must not abort the remaining tests.
    }
    report.errors.push(name + ": " + text);
  }
  // Count each leaf once, even if an ancestor's beforeAll aborts the suite.
  function select(s) {
    s.runnable = 0;
    for (const item of s.items) {
      if (item.items) s.runnable += select(item);
      else if (item.skip || !item.name.includes(filter)) {
        item.skip = true;
        report.skipped++;
      } else s.runnable++;
    }
    return s.runnable;
  }
  async function run(s, parents) {
    if (!s.runnable) return;
    const failedBefore = report.failed;
    const chain = parents.concat(s);
    const before = chain.flatMap((g) => g.beforeEach);
    const after = chain
      .slice()
      .reverse()
      .flatMap((g) => g.afterEach);
    try {
      for (const f of s.beforeAll) {
        try {
          await f();
        } catch (e) {
          diagnostic(s.name + "beforeAll", e);
          report.failed += s.runnable;
          return;
        }
      }
      for (const item of s.items) {
        if (item.skip) continue;
        if (item.items) {
          await run(item, chain);
          continue;
        }
        const previous = report.errors.length;
        let setup = true;
        try {
          if (before.length) for (const f of before) await f();
          setup = false;
          const value = item.fn.call(undefined);
          // Let await read a thenable's getter exactly once.
          if (
            value &&
            (typeof value === "object" || typeof value === "function")
          )
            await value;
        } catch (e) {
          diagnostic(setup ? item.name + " (beforeEach)" : item.name, e);
        }
        if (after.length)
          for (const f of after) {
            try {
              await f();
            } catch (e) {
              diagnostic(item.name + " (afterEach)", e);
            }
          }
        if (previous === report.errors.length) report.passed++;
        else report.failed++;
      }
    } finally {
      for (const f of s.afterAll) {
        try {
          await f();
        } catch (e) {
          diagnostic(s.name + "afterAll", e);
          // A suite-only failure still needs a nonzero exit status.
          if (report.failed === failedBefore) report.failed++;
        }
      }
    }
  }
  async function start() {
    try {
      load(0);
      collecting = false;
      if (!current.items.length) throw Error("No tests registered");
      select(current);
      await run(current, []);
    } catch (e) {
      report.failed++;
      diagnostic("suite", e);
    }
    state.report = JSON.stringify(report);
  }
  start();
  return state;
};
