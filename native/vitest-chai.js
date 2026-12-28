// Loaded when a file uses assert, chai, or a chai assertion on expect().
// The native matchers join the chain, so chai plugins and mixed forms such as
// expect(x).to.not.toBe(1) see one assertion object, as in Vitest.
function createVitestChai(chai, { matchers, call }) {
  const { Assertion, util } = chai;
  const { flag } = util;
  function toMatch(assertion) {
    return {
      value: flag(assertion, "object"),
      negated: !!flag(assertion, "negate"),
      message: flag(assertion, "message"),
      promise: flag(assertion, "promise") ?? "",
    };
  }
  function define(name) {
    util.addMethod(Assertion.prototype, name, function (...args) {
      return call(toMatch(this), name, args);
    });
  }
  for (const name of matchers) define(name);
  // Vitest mirrors sinon-chai with these names.
  for (const [name, target, ...args] of [
    ["called", "toHaveBeenCalled"], ["calledOnce", "toHaveBeenCalledOnce"],
    ["calledTwice", "toHaveBeenCalledTimes", 2], ["calledThrice", "toHaveBeenCalledTimes", 3],
  ])
    util.addProperty(Assertion.prototype, name, function () {
      this[target](...args);
    });
  for (const [name, target] of Object.entries({
    callCount: "toHaveBeenCalledTimes", calledWith: "toHaveBeenCalledWith",
    calledOnceWith: "toHaveBeenCalledExactlyOnceWith", lastCalledWith: "toHaveBeenLastCalledWith",
    nthCalledWith: "toHaveBeenNthCalledWith", returned: "toHaveReturnedWith",
    returnedWith: "toHaveReturnedWith", returnedTimes: "toHaveReturnedTimes",
    lastReturnedWith: "toHaveLastReturnedWith", nthReturnedWith: "toHaveNthReturnedWith",
    calledBefore: "toHaveBeenCalledBefore", calledAfter: "toHaveBeenCalledAfter",
    matchSnapshot: "toMatchSnapshot",
  }))
    util.addMethod(Assertion.prototype, name, function (...args) {
      return this[target](...args);
    });
  // A settled promise has a value, not a function that throws.
  for (const name of ["throw", "throws", "Throw"])
    util.overwriteMethod(Assertion.prototype, name, (original) => function (...args) {
      const promise = flag(this, "promise");
      const value = flag(this, "object");
      if (promise === "rejects") flag(this, "object", () => { throw value; });
      else if (promise === "resolves" && typeof value !== "function") flag(this, "object", () => {});
      original.apply(this, args);
    });

  function start(match) {
    const assertion = new Assertion(match.x, match.message);
    if (match.neg) flag(assertion, "negate", true);
    return assertion;
  }
  // The value only exists later. Record the words of the chain on the promise
  // and run the final method on the settled value.
  function settle(match, name, run) {
    const assertion = start(match);
    flag(assertion, "promise", name);
    const proxy = new Proxy(assertion, {
      get(target, key) {
        const value = Reflect.get(target, key, target);
        if (typeof key !== "string") return value;
        if (typeof value !== "function") return value instanceof Assertion ? proxy : value;
        return (...args) => run(String(key), (settled) => {
          flag(assertion, "object", settled);
          return Reflect.apply(value, assertion, args);
        });
      },
    });
    return proxy;
  }
  return { chai, define, start, settle };
}
