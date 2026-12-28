// A small node:vm subset. The host creates a separate JavaScriptCore global
// for every context. Anything it cannot reproduce fails with an explicit error.
function createVM(createRealm, exposedCollector) {
  const realms = new WeakMap();
  const DONT_CONTEXTIFY = Symbol("vm.constants.DONT_CONTEXTIFY");
  const constants = Object.freeze({ DONT_CONTEXTIFY });
  function unsupported(what) {
    return Object.assign(Error("Native node:vm does not support " + what), {
      code: "ERR_NOT_IMPLEMENTED",
    });
  }
  function invalid(name, expected) {
    return Object.assign(TypeError(`The "${name}" argument must be ${expected}`), {
      code: "ERR_INVALID_ARG_TYPE",
    });
  }
  const isObject = (value) => typeof value === "object" && value !== null;
  function checkOptions(options, allowed) {
    if (options === undefined) return {};
    if (!isObject(options)) throw invalid("options", "an object");
    for (const key in options)
      if (options[key] !== undefined && !allowed.includes(key))
        throw unsupported("the " + key + " option");
    return options;
  }
  function outOfRange(name) {
    return Object.assign(RangeError(`The value of "${name}" is out of range`), {
      code: "ERR_OUT_OF_RANGE",
    });
  }
  function runOptionsOf(options) {
    if (typeof options === "string") return { filename: options, lineOffset: 0 };
    const {
      filename = "evalmachine.<anonymous>",
      lineOffset = 0,
      columnOffset = 0,
      displayErrors = true,
    } = checkOptions(options, [
      "filename",
      "lineOffset",
      "columnOffset",
      "displayErrors",
    ]);
    if (typeof filename !== "string") throw invalid("options.filename", "a string");
    if (typeof displayErrors !== "boolean")
      throw invalid("options.displayErrors", "a boolean");
    if (typeof lineOffset !== "number")
      throw invalid("options.lineOffset", "a number");
    if (!Number.isInteger(lineOffset) || lineOffset < -2147483648 || lineOffset > 2147483647)
      throw outOfRange("options.lineOffset");
    if (lineOffset < 0 || lineOffset > 2147483646)
      throw unsupported("a negative or max-int32 lineOffset option");
    if (typeof columnOffset !== "number")
      throw invalid("options.columnOffset", "a number");
    if (!Number.isInteger(columnOffset) || columnOffset < -2147483648 || columnOffset > 2147483647)
      throw outOfRange("options.columnOffset");
    if (columnOffset !== 0)
      throw unsupported("a nonzero columnOffset option");
    return { filename, lineOffset };
  }
  function isContext(object) {
    if (!isObject(object)) throw invalid("object", "an object");
    return realms.has(object);
  }
  // Well-known symbols are the same in every realm. The engine lacks two.
  function shareSymbols(evaluate) {
    const RealmSymbol = evaluate("(function () {}).constructor('return typeof Symbol === \"function\" ? Symbol : undefined')()", "", 1);
    for (const key of ["dispose", "asyncDispose"])
      if (RealmSymbol && RealmSymbol !== Symbol && !(key in RealmSymbol))
        Object.defineProperty(RealmSymbol, key, { value: Symbol[key] });
  }
  function createContext(contextObject = {}, options) {
    if (contextObject === DONT_CONTEXTIFY) {
      checkOptions(options, []);
      const pair = createRealm(undefined, exposedCollector());
      if (!Array.isArray(pair) || !pair[0] || typeof pair[1] !== "function")
        throw Error("Could not create a JavaScriptCore context");
      shareSymbols(pair[1]);
      realms.set(pair[0], pair[1]);
      return pair[0];
    }
    if (!isObject(contextObject)) throw invalid("contextObject", "an object");
    // The iframe adapter in compiler/vite_dom.js. Its window must keep its identity.
    const frame = options === Symbol.for("bloodtest.vm.frame");
    if (!frame) checkOptions(options, []);
    if (realms.has(contextObject)) return contextObject;
    const evaluate = createRealm(contextObject, exposedCollector(), frame);
    if (!evaluate) throw Error("Could not create a JavaScriptCore context");
    shareSymbols(evaluate);
    realms.set(contextObject, evaluate);
    return contextObject;
  }
  function evaluate(code, contextObject, filename, lineOffset) {
    try {
      // JSC runs a script made only of literal assignments statement by
      // statement, before it checks later declarations. A trailing comment
      // selects the ordinary path without moving any source position.
      return realms.get(contextObject)(code + "\n//", filename, 1 + lineOffset);
    } catch (error) {
      const binding = isObject(error) && typeof error.message === "string" &&
        /^Can't declare global (?:variable|function) '([^']+)'/.exec(error.message);
      if (!binding) throw error;
      throw Object.assign(
        unsupported(`top-level var or function declarations (${binding[1]}). ` +
          "Use let, const or an assignment"),
        { cause: error },
      );
    }
  }
  function runInContext(code, contextObject, options) {
    if (!isContext(contextObject)) throw invalid("contextifiedObject", "a vm.Context");
    const { filename, lineOffset } = runOptionsOf(options);
    return evaluate(`${code}`, contextObject, filename, lineOffset);
  }
  function runInNewContext(code, contextObject, options) {
    const { filename, lineOffset } = runOptionsOf(options);
    code = `${code}`;
    return evaluate(code, createContext(contextObject), filename, lineOffset);
  }
  let evaluateHere;
  const here = (...args) => (evaluateHere ??= createRealm(globalThis))(...args);
  class Script {
    #code; #filename; #line;
    constructor(code, options) {
      const { filename, lineOffset } = runOptionsOf(options);
      this.#code = `${code}`;
      this.#filename = filename;
      this.#line = 1 + lineOffset;
      here(this.#code, filename, this.#line, true);
    }
    runInThisContext(options) {
      checkOptions(options, ["displayErrors"]);
      return here(this.#code + "\n//", this.#filename, this.#line);
    }
    runInContext(contextObject, options) {
      if (!isContext(contextObject)) throw invalid("contextifiedObject", "a vm.Context");
      checkOptions(options, ["displayErrors"]);
      return evaluate(this.#code, contextObject, this.#filename, this.#line - 1);
    }
    runInNewContext(contextObject, options) {
      return this.runInContext(createContext(contextObject), options);
    }
  }
  const unavailable = (name) => function () { throw unsupported(name); };
  return {
    constants,
    createContext, isContext, runInContext, runInNewContext,
    Script,
    createScript: (code, options) => new Script(code, options),
    runInThisContext: (code, options) => new Script(code, options).runInThisContext(),
    compileFunction: unavailable("compileFunction"),
    measureMemory: unavailable("measureMemory"),
    SourceTextModule: unavailable("SourceTextModule"),
    SyntheticModule: unavailable("SyntheticModule"),
  };
}
