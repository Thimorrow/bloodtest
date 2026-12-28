// Errors and validators shared by the modules ported from Node.js. Messages
// and codes match lib/internal/errors.js and lib/internal/validators.js.
function createNodeInternals({ AbortError, inspect }) {
  const kTypes = ["string", "function", "number", "object", "Function", "Object",
    "boolean", "bigint", "symbol"];
  function received(value) {
    if (value == null) return String(value);
    switch (typeof value) {
      case "bigint": return `type bigint (${value}n)`;
      case "number": return `type number (${Object.is(value, -0) ? "-0" : value})`;
      case "boolean": return `type boolean (${value})`;
      case "symbol": return `type symbol (${String(value)})`;
      case "function": return `function ${value.name}`;
      case "object": {
        const name = value.constructor?.name;
        if (typeof name === "string" && name) return "an instance of " + name;
        return inspect(value, { depth: -1 });
      }
      default: {
        const text = value.length > 28 ? value.slice(0, 25) + "..." : value;
        return text.includes("'") ? `type string (${JSON.stringify(text)})` : `type string ('${text}')`;
      }
    }
  }
  function list(items) {
    if (items.length < 3) return items.join(" or ");
    return items.slice(0, -1).join(", ") + ", or " + items.at(-1);
  }
  function separated(value) {
    const [, sign, digits] = /^(-?)(.*)$/.exec(String(value));
    return sign + digits.replace(/\B(?=(\d{3})+$)/g, "_");
  }
  const messages = {
    ERR_HTTP_BODY_NOT_ALLOWED: () => "Adding content for this request method or response status is not allowed.",
    ERR_HTTP_CONTENT_LENGTH_MISMATCH: (actual, expected) => `Response body's content-length of ${actual} byte(s) ` +
      `does not match the content-length of ${expected} byte(s) set in header`,
    ERR_HTTP_HEADERS_SENT: (action) => `Cannot ${action} headers after they are sent to the client`,
    ERR_HTTP_INVALID_HEADER_VALUE: (value, name) => `Invalid value "${value}" for header "${name}"`,
    ERR_HTTP_INVALID_STATUS_CODE: (status) => "Invalid status code: " + status,
    ERR_HTTP_REQUEST_TIMEOUT: () => "Request timeout",
    ERR_HTTP_SOCKET_ASSIGNED: () => "ServerResponse has an already assigned socket",
    ERR_HTTP_SOCKET_ENCODING: () => "Changing the socket encoding is not allowed per RFC7230 Section 3.",
    ERR_HTTP_TRAILER_INVALID: () => "Trailers are invalid with this transfer encoding",
    ERR_INVALID_CHAR: (name, field) => `Invalid character in ${name}` + (field === undefined ? "" : ` ["${field}"]`),
    ERR_INVALID_HTTP_TOKEN: (name, value) => `${name} must be a valid HTTP token ["${value}"]`,
    ERR_INVALID_PROTOCOL: (actual, expected) => `Protocol "${actual}" not supported. Expected "${expected}"`,
    ERR_METHOD_NOT_IMPLEMENTED: (name) => `The ${name} method is not implemented`,
    ERR_SERVER_ALREADY_LISTEN: () => "Listen method has been called more than once without closing.",
    ERR_SERVER_NOT_RUNNING: () => "Server is not running.",
    ERR_STREAM_ALREADY_FINISHED: (name) => `Cannot call ${name} after a stream was finished`,
    ERR_STREAM_CANNOT_PIPE: () => "Cannot pipe, not readable",
    ERR_STREAM_DESTROYED: (name) => `Cannot call ${name} after a stream was destroyed`,
    ERR_STREAM_NULL_VALUES: () => "May not write null values to stream",
    ERR_STREAM_WRITE_AFTER_END: () => "write after end",
    ERR_UNESCAPED_CHARACTERS: (name) => name + " contains unescaped characters",
    ERR_UNKNOWN_ENCODING: (name) => "Unknown encoding: " + name,
    ERR_INVALID_ARG_TYPE(name, expected, actual) {
      const types = [], instances = [], other = [];
      for (const value of [expected].flat()) {
        if (kTypes.includes(value)) types.push(value.toLowerCase());
        else if (/^[A-Z][a-zA-Z0-9]*$/.test(value)) instances.push(value);
        else other.push(value);
      }
      if (instances.length && types.includes("object")) {
        types.splice(types.indexOf("object"), 1);
        instances.push("Object");
      }
      const parts = [];
      if (types.length) parts.push((types.length > 1 ? "one of type " : "of type ") + list(types));
      if (instances.length) parts.push("an instance of " + list(instances));
      if (other.length)
        parts.push(other.length > 1 ? "one of " + list(other)
          : (other[0].toLowerCase() === other[0] ? "" : "an ") + other[0]);
      const subject = name.endsWith(" argument") ? name
        : `"${name}" ${name.includes(".") ? "property" : "argument"}`;
      return `The ${subject} must be ${parts.join(" or ")}. Received ${received(actual)}`;
    },
    ERR_INVALID_ARG_VALUE(name, value, reason = "is invalid") {
      let shown = inspect(value);
      if (shown.length > 128) shown = shown.slice(0, 128) + "...";
      return `The ${name.includes(".") ? "property" : "argument"} '${name}' ${reason}. Received ${shown}`;
    },
    ERR_INVALID_CURSOR_POS: () => "Cannot set cursor row without setting its column",
    ERR_INVALID_MIME_SYNTAX: (production, text, index) =>
      `The MIME syntax for a ${production} in "${text}" is invalid` + (index === -1 ? "" : " at " + index),
    ERR_INVALID_THIS: (type) => `Value of "this" must be of type ${type}`,
    ERR_INVALID_URI: () => "URI malformed",
    ERR_INVALID_URL: () => "Invalid URL",
    ERR_ILLEGAL_CONSTRUCTOR: () => "Illegal constructor",
    ERR_MISSING_ARGS(...names) {
      const wrapped = names.map((name) => `"${name}"`);
      const text = wrapped.length < 3 ? wrapped.join(" and ")
        : wrapped.slice(0, -1).join(", ") + ", and " + wrapped.at(-1);
      return `The ${text} argument${names.length > 1 ? "s" : ""} must be specified`;
    },
    ERR_PARSE_ARGS_INVALID_OPTION_VALUE: (text) => text,
    ERR_PARSE_ARGS_UNEXPECTED_POSITIONAL: (value) =>
      `Unexpected argument '${value}'. This command does not take positional arguments`,
    ERR_PARSE_ARGS_UNKNOWN_OPTION: (option, positionals) => `Unknown option '${option}'` +
      (positionals ? `. To specify a positional argument starting with a '-', place it at the end of the command after '--', as in '-- ${JSON.stringify(option)}` : ""),
    ERR_PERFORMANCE_INVALID_TIMESTAMP: (time) => `${time} is not a valid timestamp`,
    ERR_PERFORMANCE_MEASURE_INVALID_OPTIONS: (text) => text,
    ERR_OUT_OF_RANGE(name, range, input) {
      let shown;
      if (Number.isInteger(input) && Math.abs(input) > 2 ** 32) shown = separated(input);
      else if (typeof input === "bigint")
        shown = (input > 2n ** 32n || input < -(2n ** 32n) ? separated(input) : String(input)) + "n";
      else shown = inspect(input);
      return `The value of "${name}" is out of range. It must be ${range}. Received ${shown}`;
    },
    ERR_SOCKET_BAD_PORT: (name, port, zero = true) =>
      `${name} should be ${zero ? ">=" : ">"} 0 and < 65536. Received ${received(port)}.`,
    ERR_UNKNOWN_SIGNAL: (name) => "Unknown signal: " + name,
    ERR_USE_AFTER_CLOSE: (name) => name + " was closed",
    ERR_WORKER_UNSUPPORTED_OPERATION: (name) => name + " is not supported in workers",
    ERR_FALSY_VALUE_REJECTION: () => "Promise was rejected with falsy value",
    ERR_BUFFER_OUT_OF_BOUNDS: (name) => name ? `"${name}" is outside of buffer bounds`
      : "Attempt to access memory outside buffer bounds",
    ERR_INVALID_BUFFER_SIZE: (bits) => "Buffer size must be a multiple of " + bits,
    ERR_UNKNOWN_ENCODING: (name) => "Unknown encoding: " +
      (typeof name === "object" ? inspect(name, { depth: 0 }) : String(name)),
  };
  const bases = {
    ERR_HTTP_INVALID_STATUS_CODE: RangeError,
    ...Object.fromEntries(["HTTP_BODY_NOT_ALLOWED", "HTTP_CONTENT_LENGTH_MISMATCH", "HTTP_HEADERS_SENT",
      "HTTP_REQUEST_TIMEOUT", "HTTP_SOCKET_ASSIGNED", "HTTP_SOCKET_ENCODING", "HTTP_TRAILER_INVALID",
      "METHOD_NOT_IMPLEMENTED", "SERVER_ALREADY_LISTEN", "SERVER_NOT_RUNNING", "STREAM_ALREADY_FINISHED",
      "STREAM_CANNOT_PIPE", "STREAM_DESTROYED", "STREAM_WRITE_AFTER_END"].map((name) => ["ERR_" + name, Error])),
    ERR_OUT_OF_RANGE: RangeError, ERR_SOCKET_BAD_PORT: RangeError, ERR_INVALID_URI: URIError,
    ERR_BUFFER_OUT_OF_BOUNDS: RangeError, ERR_INVALID_BUFFER_SIZE: RangeError,
    ERR_USE_AFTER_CLOSE: Error, ERR_FALSY_VALUE_REJECTION: Error,
  };
  const codes = {};
  for (const code of Object.keys(messages)) {
    const Base = bases[code] ?? TypeError;
    codes[code] = class NodeError extends Base {
      code = code;
      constructor(...args) {
        super(messages[code](...args));
      }
      get ["constructor"]() { return Base; }
      toString() { return `${this.name} [${code}]: ${this.message}`; }
    };
  }
  const { ERR_INVALID_ARG_TYPE, ERR_INVALID_ARG_VALUE, ERR_OUT_OF_RANGE } = codes;

  // A method absent in the native runtime. It loads, and fails when called.
  function unsupported(name) {
    const key = name.slice(name.lastIndexOf(".") + 1);
    const fn = { [key]: function () { throw unsupportedError(name); } }[key];
    return fn;
  }
  function unsupportedError(name) {
    return Object.assign(Error(name + " is unsupported in Bloodtest"), {
      code: "ERR_FEATURE_UNAVAILABLE_ON_PLATFORM",
    });
  }

  function type(expected, name, value) {
    throw new ERR_INVALID_ARG_TYPE(name, expected, value);
  }
  const primitive = (kind) => (value, name) => {
    if (typeof value !== kind) type(kind, name, value);
  };
  const validateString = primitive("string");
  const validateBoolean = primitive("boolean");
  const validateFunction = primitive("function");
  function validateNumber(value, name, min, max) {
    if (typeof value !== "number") type("number", name, value);
    if ((min != null && value < min) || (max != null && value > max) ||
        ((min != null || max != null) && Number.isNaN(value)))
      throw new ERR_OUT_OF_RANGE(name,
        [min != null && ">= " + min, max != null && "<= " + max].filter(Boolean).join(" && "), value);
  }
  function validateInteger(value, name, min = Number.MIN_SAFE_INTEGER, max = Number.MAX_SAFE_INTEGER) {
    if (typeof value !== "number") type("number", name, value);
    if (!Number.isInteger(value)) throw new ERR_OUT_OF_RANGE(name, "an integer", value);
    if (value < min || value > max)
      throw new ERR_OUT_OF_RANGE(name, `>= ${min} && <= ${max}`, value);
  }
  function validateObject(value, name, { nullable, array, fn } = {}) {
    if ((value === null && !nullable) || (Array.isArray(value) && !array) ||
        (typeof value !== "object" && !(fn && typeof value === "function")))
      type("Object", name, value);
  }
  function validateArray(value, name, min = 0) {
    if (!Array.isArray(value)) type("Array", name, value);
    if (value.length < min)
      throw new ERR_INVALID_ARG_VALUE(name, value, "must have a length of at least " + min);
  }
  function validateBuffer(value, name = "buffer") {
    if (!ArrayBuffer.isView(value)) type(["Buffer", "TypedArray", "DataView"], name, value);
  }
  const each = (check) => (value, name) => {
    validateArray(value, name);
    for (let i = 0; i < value.length; i++) check(value[i], `${name}[${i}]`);
  };
  function validateOneOf(value, name, allowed) {
    if (!allowed.includes(value))
      throw new ERR_INVALID_ARG_VALUE(name, value, "must be one of: " +
        allowed.map((item) => typeof item === "string" ? `'${item}'` : String(item)).join(", "));
  }
  function validateUnion(value, name, union) {
    if (!union.includes(value)) type(`('${union.join("|")}')`, name, value);
  }
  function validateAbortSignal(value, name) {
    if (value !== undefined && (value === null || typeof value !== "object" || !("aborted" in value)))
      type("AbortSignal", name, value);
  }
  function validatePort(port, name = "Port", zero = true) {
    if ((typeof port !== "number" && typeof port !== "string") ||
        (typeof port === "string" && !port.trim()) || +port !== +port >>> 0 ||
        port > 0xffff || (port === 0 && !zero))
      throw new codes.ERR_SOCKET_BAD_PORT(name, port, zero);
    return port | 0;
  }

  const ansi = /(?:\x1b\][\s\S]*?(?:\x07|\x1b\\|\x9c))|[\x1b\x9b][[\]()#;?]*(?:\d{1,4}(?:[;:]\d{0,4})*)?[\dA-PR-TZcf-nq-uy=><~]/g;
  function stripVTControlCharacters(text) {
    validateString(text, "str");
    return text.replace(ansi, "");
  }
  const zeroWidth = (c) => c <= 0x1f || (c >= 0x7f && c <= 0x9f) || (c >= 0x300 && c <= 0x36f) ||
    (c >= 0x200b && c <= 0x200f) || (c >= 0x20d0 && c <= 0x20ff) || (c >= 0xfe00 && c <= 0xfe0f) ||
    (c >= 0xfe20 && c <= 0xfe2f) || (c >= 0xe0100 && c <= 0xe01ef);
  const wide = [[0x1100, 0x115f], [0x2329, 0x232a], [0x2e80, 0x303e], [0x3040, 0x3247],
    [0x3250, 0x4dbf], [0x4e00, 0xa4c6], [0xa960, 0xa97c], [0xac00, 0xd7a3], [0xf900, 0xfaff],
    [0xfe10, 0xfe19], [0xfe30, 0xfe6b], [0xff01, 0xff60], [0xffe0, 0xffe6], [0x1b000, 0x1b001],
    [0x1f200, 0x1f251], [0x1f300, 0x1f64f], [0x20000, 0x3fffd]];
  function getStringWidth(text, strip = true) {
    if (strip) text = stripVTControlCharacters(text);
    let width = 0;
    for (const char of text.normalize("NFC")) {
      const c = char.codePointAt(0);
      if (wide.some(([low, high]) => c >= low && c <= high)) width += 2;
      else if (!zeroWidth(c)) width++;
    }
    return width;
  }

  return {
    AbortError, codes, unsupported, unsupportedError, received,
    validateString, validateBoolean, validateFunction, validateNumber, validateInteger,
    validateObject, validateArray, validateBuffer, validateOneOf, validateUnion, validateAbortSignal, validatePort,
    validateInt32: (value, name, min = -2147483648, max = 2147483647) =>
      validateInteger(value, name, min, max),
    validateUint32: (value, name, positive = false) =>
      validateInteger(value, name, positive ? 1 : 0, 4294967295),
    validateStringArray: each(validateString), validateBooleanArray: each(validateBoolean),
    stripVTControlCharacters, getStringWidth,
    isWritable: (stream) => typeof stream?.write === "function" && typeof stream.on === "function",
    assignFunctionName: (name, fn) => Object.defineProperty(fn, "name", {
      value: typeof name === "symbol" ? `[${name.description}]` : name, configurable: true,
    }),
    addAbortListener(signal, listener) {
      if (signal.aborted) queueMicrotask(() => listener());
      else signal.addEventListener("abort", listener, { once: true });
      return { [Symbol.dispose]: () => signal.removeEventListener("abort", listener) };
    },
  };
}
