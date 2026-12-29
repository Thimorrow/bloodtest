// Separate Script compilation from evaluation. Harness failures must escape both.
const fs = require("node:fs");
const vm = require("node:vm");
const { source, harness, isAsync, fixtures, scriptHost } = JSON.parse(fs.readFileSync(0, "utf8"));
const logs = [];
// A contextified sandbox intercepts global writes. In particular it can
// recreate a binding deleted by its own getter during a strict update.
const context = vm.createContext(vm.constants.DONT_CONTEXTIFY);
context.console = { log: s => logs.push(s) };
function installHost(realm) {
  // Capture these operations before the guest can replace or delete them.
  const transfer = vm.runInContext("Function.prototype.call.bind(ArrayBuffer.prototype.transfer)", realm);
  const detached = vm.runInContext(
    'Function.prototype.call.bind(Object.getOwnPropertyDescriptor(ArrayBuffer.prototype, "detached").get)', realm
  );
  realm.$262 = {
    global: realm,
    evalScript(sourceText) { return vm.runInContext(sourceText, realm); },
    createRealm() { return installHost(vm.createContext(vm.constants.DONT_CONTEXTIFY)); },
    detachArrayBuffer(buffer) {
      if (!detached(buffer)) transfer(buffer, 0);
      return null;
    },
  };
  return realm.$262;
}
if (scriptHost) installHost(context);
const signals = [];
if (isAsync) {
  Object.defineProperty(context, "print", {
    configurable: true,
    writable: true,
    value(value) { signals.push(String(value)); },
  });
}
for (const helper of harness) new vm.Script(helper).runInContext(context);
// Resolve only verified sibling fixtures in this realm. Never hand a
// specifier from the script to the system module loader.
const modules = new Map();
const evaluations = new Map();
function link(specifier) {
  const name = specifier.slice(2);
  if (!specifier.startsWith("./") || !Object.hasOwn(fixtures, name)) {
    throw new Error("Missing module fixture: " + specifier);
  }
  if (!modules.has(name)) {
    modules.set(name, new vm.SourceTextModule(fixtures[name], {
      context, identifier: specifier, importModuleDynamically: load,
    }));
  }
  return modules.get(name);
}
async function load(specifier) {
  const module = link(specifier);
  if (!evaluations.has(module)) {
    evaluations.set(module, (async () => {
      if (module.status === "unlinked") await module.link(link);
      await module.evaluate();
      return module;
    })());
  }
  return evaluations.get(module);
}
let phase = "parse";
let result;
try {
  const script = new vm.Script(source, fixtures && Object.keys(fixtures).length ? { importModuleDynamically: load } : {});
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
