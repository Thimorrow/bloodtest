// A distinct prototype keeps matchers out of the plain-data equality path.
let hasAsymmetric = false;
function Asymmetric(name, test, inverse) {
  hasAsymmetric = true;
  this.asymmetricMatch = inverse ? (value) => !test(value) : test;
  this.toJSON = () => (inverse ? "expect.not." : "expect.") + name;
}

function matchAsymmetric(a, b) {
  if (b instanceof Asymmetric)
    return a instanceof Asymmetric ? a === b : b.asymmetricMatch(a);
  if (a instanceof Asymmetric) return a.asymmetricMatch(b);
}

function installAsymmetric(expect, equal) {
  expect.not = {};
  function define(name, create) {
    expect[name] = (sample) => new Asymmetric(name, create(sample), false);
    expect.not[name] = (sample) => new Asymmetric(name, create(sample), true);
  }

  define("anything", () => (value) => value != null);
  define("any", (type) => {
    if (type === Object)
      return (value) => value !== null && typeof value === "object";
    if (type === Function) return (value) => typeof value === "function";
    if ([Number, String, Boolean, BigInt, Symbol].includes(type))
      return (value) => Object(value) instanceof type;
    // Validate even under negation, without invoking the user's constructor.
    Reflect.construct(Object, [], type);
    return (value) => value instanceof type;
  });
  define("objectContaining", (sample) => {
    if (sample === null || typeof sample !== "object")
      throw TypeError("objectContaining requires an object");
    return (value) => {
      if (value === null || typeof value !== "object") return false;
      for (const key of Reflect.ownKeys(sample))
        if (
          Object.prototype.propertyIsEnumerable.call(sample, key) &&
          (!(key in value) || !equal(value[key], sample[key]))
        )
          return false;
      return true;
    };
  });
  define("arrayContaining", (sample) => {
    if (!Array.isArray(sample))
      throw TypeError("arrayContaining requires an array");
    return (value) =>
      Array.isArray(value) &&
      Array.prototype.every.call(sample, (item) =>
        Array.prototype.some.call(value, (entry) => equal(entry, item)),
      );
  });
  define("stringContaining", (sample) => {
    if (typeof sample !== "string")
      throw TypeError("stringContaining requires a string");
    return (value) => typeof value === "string" && value.includes(sample);
  });
  define("stringMatching", (sample) => {
    if (typeof sample !== "string" && !(sample instanceof RegExp))
      throw TypeError("stringMatching requires a string or RegExp");
    const pattern = new RegExp(sample);
    return (value) => {
      pattern.lastIndex = 0;
      return typeof value === "string" && pattern.test(value);
    };
  });
}
