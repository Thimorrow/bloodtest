// Separate Script compilation from evaluation. Harness failures must escape both.
const vm = require("node:vm");
const { source, harness } = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const logs = [];
const context = vm.createContext({ console: { log: s => logs.push(s) } });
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
process.stdout.write(JSON.stringify(result));
