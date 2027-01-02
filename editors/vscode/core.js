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
function scan(source) {
  const lexer = /\/\/[^\n]*|\/\*[\s\S]*?(?:\*\/|$)|(?<=(?:^|[=(,:;!&|?{[+*%~^-]|=>|\b(?:return|typeof|case|void|in|of))\s*)\/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\[\n])+\/\w*|"(?:\\[\s\S]|[^"\\])*"?|'(?:\\[\s\S]|[^'\\])*'?|\x60(?:\\[\s\S]|[^\x60\\])*\x60?|[\w$]+|[^\s]/g;
  const tokens = Array.from(source.matchAll(lexer)).filter(([s]) => !/^\/[/*]/.test(s));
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
  const tests = (data.tests ?? []).map(test => {
    const file = path.resolve(cwd, test.file);
    const key = JSON.stringify([file, test.titles]);
    const occurrence = (occurrences.get(key) ?? 0) + 1;
    occurrences.set(key, occurrence);
    const result = { ...test, file, occurrence };
    if (test.status !== "failed") return result;

    const index = failures.findIndex(f => f.id && test.id ? f.id === test.id :
      f.file && path.resolve(cwd, f.file) === file && f.project === test.project &&
      JSON.stringify(f.titles) === JSON.stringify(test.titles));
    const suffix = " > " + test.titles.join(" > ") + ": ";
    const prefixes = [test.file, file, path.relative(cwd, file)].map(name => name + suffix);
    const legacy = errors.findIndex(error => prefixes.some(prefix => error.startsWith(prefix)));
    const error = legacy < 0 ? undefined : errors.splice(legacy, 1)[0];
    const failure = index < 0 ? {} : failures.splice(index, 1)[0];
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

module.exports = { scan, args, readReport };
