// Rstest spreads tuples only in homogeneous tables. A tagged template
// constructs objects from the header and the actual interpolated values.
function rstestRows(rows, values) {
  if (!Array.isArray(rows)) throw TypeError("Expected an array or a table");
  if (!Object.hasOwn(rows, "raw")) return rows;
  const fields = rows[0]
    .trim()
    .split("|")
    .map((key) => key.trim());
  if (fields.includes("") || values.length % fields.length || !values.length)
    throw Error("Invalid Rstest table");
  const table = [];
  for (let i = 0; i < values.length; i += fields.length)
    table.push(Object.fromEntries(fields.map((key, j) => [key, values[i + j]])));
  return table;
}

// Bound both depth and output while visiting a row. A small input can be a
// graph whose full JSON or inspection string would be exponentially large.
function rstestRender(value, json = false) {
  const ancestors = new Set();
  let output = "";
  function emit(text) {
    output += text.slice(0, 501 - output.length);
  }
  function visit(value, depth, key) {
    if (json && typeof value?.toJSON === "function") value = value.toJSON(key);
    if (!value || typeof value !== "object") {
      if (json) emit(JSON.stringify(value) ?? "null");
      else if (typeof value === "string")
        emit("'" + value.replace(/['\\]/g, "\\$&").replace(/\n/g, "\\n") + "'");
      else emit(String(value));
      return;
    }
    if (ancestors.has(value)) return emit("[Circular]");
    const array = Array.isArray(value);
    if (depth > (json ? 64 : 2)) return emit(array ? "[Array]" : "[Object]");
    ancestors.add(value);
    const kind = !json && Object.prototype.toString.call(value);
    const map = kind === "[object Map]",
      set = kind === "[object Set]";
    if (map || set) emit(map ? "Map" : "Set");
    emit(array ? "[" : "{");
    let count = 0;
    function next() {
      if (count++) emit(json ? "," : ", ");
      else if (!json) emit(" ");
      if (!json && count > 20) {
        emit("…");
        return false;
      }
      return output.length <= 500;
    }
    if (map || set) {
      for (const entry of value) {
        if (!next()) break;
        if (map) {
          visit(entry[0], depth + 1);
          emit(" => ");
        }
        visit(map ? entry[1] : entry, depth + 1);
      }
    } else if (array) {
      const length = value.length;
      for (let i = 0; i < length && next(); i++) visit(value[i], depth + 1, String(i));
    } else {
      for (const field of Object.keys(value)) {
        if (output.length > 500) break;
        const item = value[field];
        if (json && ["undefined", "function", "symbol"].includes(typeof item)) continue;
        if (!next()) break;
        emit(json ? JSON.stringify(field) + ":" : field + ": ");
        visit(item, depth + 1, field);
      }
    }
    if (count && !json) emit(" ");
    emit(array ? "]" : "}");
    ancestors.delete(value);
  }
  visit(value, 0, "");
  return output.length > 500 ? output.slice(0, 499) + "…" : output;
}

function rstestTitle(template, row, index) {
  const args = Array.isArray(row) ? row : [row];
  let at = 0;
  // Do a single substitution pass so values containing "$" or "%" are data.
  return template.replace(/%[%#sdfijoO]|\$[\p{L}\d_]+(?:\.[\p{L}\d_]+)*/gu, (token) => {
    if (token === "%%") return "%";
    if (token === "%#") return String(index);
    if (token[0] === "$") {
      let value = row,
        suffix = "";
      for (const part of token.slice(1).split(".")) {
        const name = /^[a-zA-Z_0-9]+/.exec(part)?.[0];
        let key = part;
        if (name && part.length > name.length && !(part in Object(value))) {
          key = name;
          suffix = part.slice(name.length);
        }
        value = value?.[key];
      }
      return String(value?.toString?.() ?? value) + suffix;
    }
    if (at >= args.length) return token;
    const value = args[at++];
    switch (token) {
      case "%i":
        return String(parseInt(value, 10));
      case "%d":
        return String(Number(value));
      case "%f":
        return String(parseFloat(value));
      case "%j":
        return rstestRender(value, true);
      case "%s":
        if (!value || typeof value !== "object") return String(value);
        if (value.toString && value.toString !== Object.prototype.toString)
          return String(value.toString());
    }
    return rstestRender(value);
  });
}

function rstestRegister(isSuite, add, extend, flags = {}, fixtures, base = true) {
  function register(name, second, third, row) {
    const title = typeof name === "function" ? name.name : String(name);
    let fn = second,
      options = {};
    if (second && typeof second === "object") {
      options = second;
      fn = third;
    } else if (third !== undefined) {
      if (typeof third !== "number")
        throw TypeError("Rstest options must precede the callback");
      options = { timeout: third };
    }
    for (const key of Object.keys(options))
      if (!["timeout", "retry", "repeats", "meta"].includes(key))
        throw new RstestUnsupported("Rstest option " + key);
    if (fn !== undefined) rstestCallback(fn);
    if (flags.concurrent) throw new RstestUnsupported("Concurrent Rstest tests");
    add({ title, fn, options, isSuite, flags, row, fixtures });
  }
  function chain(overrides) {
    return rstestRegister(
      isSuite,
      add,
      extend,
      { ...flags, ...overrides },
      fixtures,
      false,
    );
  }
  const modifiers = {
    only: { mode: "only" },
    todo: { mode: "todo" },
    skip: { mode: "skip" },
    concurrent: { concurrent: true },
    sequential: { concurrent: false },
  };
  if (!isSuite)
    Object.defineProperty(register, "fails", {
      enumerable: true,
      get: () => chain({ fails: true }),
    });
  for (const [name, overrides] of Object.entries(modifiers))
    Object.defineProperty(register, name, {
      enumerable: true,
      get: () => chain(overrides),
    });
  const skipIf = (value) => (value ? register.skip : register);
  const runIf = (value) => skipIf(!value);
  Object.assign(register, isSuite ? { skipIf, runIf } : { runIf, skipIf });
  for (const kind of ["each", "for"]) {
    register[kind] = (table, ...values) => {
      const rows = rstestRows(table, values);
      const spread = kind === "each" && rows.every(Array.isArray);
      return (name, second, third) => {
        const title = typeof name === "function" ? name.name : String(name);
        rows.forEach((value, i) => {
          register(rstestTitle(title, value, i), second, third, {
            args: spread ? value : [value],
            context: !isSuite && kind === "for",
          });
        });
      };
    };
  }
  if (base && !isSuite)
    register.extend = (...args) =>
      rstestRegister(false, add, extend, flags, extend(fixtures, args));
  return rstestGuard(register, isSuite ? "describe" : "test");
}
