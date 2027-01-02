const path = require("node:path");

function literal(token) {
  const escapes = { n: "\n", r: "\r", t: "\t", b: "\b", f: "\f", v: "\v", 0: "\0" };
  return token.slice(1, -1).replace(/\\(x[\da-f]{2}|u[\da-f]{4}|u\{[\da-f]+\}|\r?\n|.)/gi,
    (_, code) => {
      if (code.length === 1) return escapes[code] ?? code;
      if (code.endsWith("\n")) return "";
      const value = parseInt(code.slice(1).replace("{", ""), 16);
      return value <= 0x10ffff ? String.fromCodePoint(value) : code;
    });
}

// Keep offsets in UTF-16 for VS Code. Treat templates and regular expressions
// as opaque. A slash only starts one where no value can end.
function tokenize(source) {
  const lexer = /\/\/[^\n]*|\/\*[\s\S]*?(?:\*\/|$)|(?<=(?:^|[=(,:;!&|?{[+*%~^-]|=>|\b(?:return|typeof|case|void|in|of))\s*)\/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\[\n])+\/\w*|"(?:\\[\s\S]|[^"\\])*"?|'(?:\\[\s\S]|[^'\\])*'?|\x60(?:\\[\s\S]|[^\x60\\])*\x60?|[\w$]+|[^\s]/g;
  return Array.from(source.matchAll(lexer)).filter(([s]) => !/^\/[/*]/.test(s));
}

function usesDeno(source) {
  return tokenize(source).some(([name], i, all) => name === "Deno" && all[i + 1]?.[0] === "." && all[i + 2]?.[0] === "test");
}

function scan(source) {
  const tokens = tokenize(source);
  const at = i => tokens[i]?.[0];
  const suites = [];
  const tests = [];
  let depth = 0;
  let pending;
  for (let i = 0; i < tokens.length; i++) {
    const name = at(i);
    if (name === "{") {
      depth++;
      if (pending) suites.push({ ...pending, depth });
      pending = undefined;
    } else if (name === "}") {
      if (suites.at(-1)?.depth === depth) suites.pop();
      depth--;
    } else if (name === ";") {
      pending = undefined;
    } else if (["describe", "test", "it"].includes(name) && at(i - 1) !== ".") {
      let j = i + 1;
      if (at(j) === "." && ["only", "skip"].includes(at(j + 1))) j += 2;
      if (at(j) !== "(" || !/^['"]/.test(at(j + 1)) || ![",", ")"].includes(at(j + 2))) continue;
      const title = literal(at(j + 1));
      const entry = { title, offset: tokens[i].index };
      if (name === "describe") pending = entry;
      else tests.push({ titles: [...suites.map(s => s.title), title],
        offsets: [...suites.map(s => s.offset), entry.offset] });
    }
  }
  return tests;
}

function args(extra, { file, titles, changed } = {}) {
  const result = [...extra];
  if (!extra.some(arg => ["--native", "--blood", "--hybrid", "--project"].includes(arg))) {
    result.push("--hybrid");
  }
  if (changed) result.push("--changed");
  result.push("--json", "--test-ids");
  if (titles?.length) result.push("-t", titles.join(" > "));
  if (file) result.push("--", file);
  return result;
}

function location(frame, cwd) {
  if (!frame?.file || !(frame.line > 0)) return;
  return { file: path.resolve(cwd, frame.file), line: Number(frame.line), column: Number(frame.column) || 1 };
}

function diagnostic(failure, cwd) {
  const message = failure.message;
  const frame = failure.location ?? failure.stack?.[0];
  const match = /^\s+at (?:.*? \()?(.+?):(\d+):(\d+)\)?\s*$/m.exec(message);
  const fallback = match && { file: match[1], line: match[2], column: match[3] };
  return { message, location: location(frame, cwd) ?? location(fallback, cwd) };
}

function readReport(stdout, cwd) {
  const data = JSON.parse(stdout);
  if (data.schema_version > 1) {
    throw Error("Unsupported Bloodtest report schema " + data.schema_version + ". Update the extension (supports version 1).");
  }
  if (!Array.isArray(data.tests) && !data.errors?.length && !data.failures?.length) {
    throw Error("Missing tests in Bloodtest report. Use a CLI that supports --json --test-ids.");
  }
  const failures = [...(data.failures ?? [])];
  const errors = [...(data.errors ?? [])];
  const occurrences = new Map();
  const named = (entry, test) => entry.file && path.resolve(cwd, entry.file) === path.resolve(cwd, test.file) &&
    entry.project === test.project && JSON.stringify(entry.titles) === JSON.stringify(test.titles);
  const tests = (data.tests ?? []).map(test => {
    const file = path.resolve(cwd, test.file);
    const key = JSON.stringify([file, test.titles]);
    const occurrence = (occurrences.get(key) ?? 0) + 1;
    occurrences.set(key, occurrence);
    const result = { ...test, file, occurrence };
    if (test.status !== "failed") return result;

    // A failure without an ID can belong to a suite or to a test of the same name.
    let index = test.id ? failures.findIndex(f => f.id === test.id) : -1;
    if (index < 0 && [data.failures ?? [], data.tests.filter(t => t.status === "failed")]
      .every(list => list.filter(entry => named(entry, test)).length === 1)) {
      index = failures.findIndex(f => !(f.id && test.id) && named(f, test));
    }
    const failure = index < 0 ? {} : failures.splice(index, 1)[0];
    const suffix = " > " + test.titles.join(" > ") + ": ";
    const prefixes = [test.file, file, path.relative(cwd, file)].map(name => name + suffix);
    const legacy = data.failures && index < 0 ? -1 : errors.findIndex(error =>
      prefixes.some(prefix => error.startsWith(prefix)) && error.includes(failure.message ?? ""));
    const error = legacy < 0 ? undefined : errors.splice(legacy, 1)[0];
    // Some reports keep the formatted diff and stack only in errors.
    const message = failure.message ?? error ?? "Bloodtest reported a failure.";
    result.failure = diagnostic({ ...failure, message }, cwd);
    if (error && failure.message) {
      const legacy = diagnostic({ message: error }, cwd);
      result.failure.location ??= legacy.location;
      if (error.includes("- Expected") && !message.includes("- Expected")) {
        result.failure.message = error.includes(message) ? error : message + "\n" + error;
      }
    }
    return result;
  });
  const problems = failures.map(f => diagnostic(f, cwd));
  for (const message of errors) {
    if (!data.failures?.some(f => message.includes(f.message))) problems.push(diagnostic({ message }, cwd));
  }
  return { tests, problems };
}

// A subtest only runs inside its test, which the scanner finds in the source.
// The steps of Deno have no such entry.
function runnable(titles, { deno, tests } = {}) {
  if (deno) return titles.slice(0, 1);
  const end = titles.findIndex((_, i) => tests?.has(JSON.stringify(titles.slice(0, i + 1))));
  return end < 0 ? titles : titles.slice(0, end + 1);
}

module.exports = { runnable, scan, usesDeno, args, readReport };
