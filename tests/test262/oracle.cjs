// Separate Script compilation from evaluation. Harness failures must escape both.
const fs = require("node:fs");
const vm = require("node:vm");
const { source, harness, isAsync } = JSON.parse(fs.readFileSync(0, "utf8"));
const logs = [];
// A contextified sandbox intercepts global writes. In particular it can
// recreate a binding deleted by its own getter during a strict update.
const context = vm.createContext(vm.constants.DONT_CONTEXTIFY);
context.console = { log: s => logs.push(s) };
const signals = [];
if (isAsync) {
  Object.defineProperty(context, "print", {
    configurable: true,
    writable: true,
    value(value) { signals.push(String(value)); },
  });
}
for (const helper of harness) new vm.Script(helper).runInContext(context);
let phase = "parse";
let result;
try {
  const script = new vm.Script(source);
  phase = "runtime";
  script.runInContext(context);
  result = { negative: null, logs };
} catch (error) {
  result = { negative: { phase, type: error?.constructor?.name }, logs };
}
if (isAsync) {
  // Emit recorded signals on exit so microtasks run first and unhandled
  // rejections still preserve Node's non-zero exit status.
  process.once("exit", () => {
    fs.writeSync(1, JSON.stringify({ ...result, signals }));
  });
} else {
  process.stdout.write(JSON.stringify(result));
}
