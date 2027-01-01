// Extract public declaration surfaces without invoking framework APIs or test code.
// Each framework gets a separate program so matcher type augmentations cannot leak.
const fs = require("node:fs"),
  path = require("node:path")
const D = process.env.D
const ts = require(path.join(D, "tools/node_modules/typescript"))
const root = path.join(D, "runners")
const probes = {
  vitest: [
    "import * as A from 'vitest'; import * as C from 'vitest/config'; ",
    {
      exports: "A",
      test: "A.test",
      it: "A.it",
      describe: "A.describe",
      expect: "A.expect",
      matcher: "A.expect(1)",
      asym: "A.expect.not",
      assert: "A.assert",
      vi: "A.vi",
      Mock: "A.vi.fn()",
      MockState: "A.vi.fn().mock",
      types: "A.expectTypeOf(1)",
      t: ":A.TestContext",
      options: ":A.TestOptions",
      suiteOptions: ":A.SuiteOptions",
      timeOptions: ":A.FakeTimersConfig",
      config: ":C.TestUserConfig",
      configModule: "C",
      browserOptions: ":NonNullable<C.TestUserConfig['browser']>",
      benchOptions: ":A.BenchOptions",
      worker: ":A.WorkerGlobalState",
      matcherOptions: ":A.ExpectStatic",
      task: ":A.TestContext['task']",
    },
  ],
  jest: [
    "import * as A from '@jest/globals'; import type {Config} from '@jest/types';",
    {
      exports: "A",
      test: "A.test",
      describe: "A.describe",
      expect: "A.expect",
      matcher: "A.expect(1)",
      asym: "A.expect.not",
      jest: "A.jest",
      Mock: "A.jest.fn()",
      MockState: "A.jest.fn().mock",
      replaced: "A.jest.replaceProperty({a:1},'a',2)",
      config: ":Config.InitialOptions",
      timeOptions: ":Config.FakeTimersConfig",
      mockOptions: ":Parameters<typeof A.jest.mock>[2]",
      state: "A.expect.getState()",
    },
  ],
  rstest: [
    "import * as A from '@rstest/core';",
    {
      exports: "A",
      test: "A.test",
      describe: "A.describe",
      expect: "A.expect",
      matcher: "A.expect(1)",
      asym: "A.expect.not",
      assert: "A.assert",
      rs: "A.rs",
      Mock: "A.rs.fn()",
      MockState: "A.rs.fn().mock",
      t: ":A.TestContext",
      options: ":A.TestOptions",
      config: ":A.RstestConfig",
      timeOptions: ":A.FakeTimerInstallOpts",
      fixtureOptions: ":A.FileFixtureOptions",
      workerOptions: ":A.WorkerFixtureOptions",
      browserOptions: ":NonNullable<A.RstestConfig['browser']>",
      project: ":A.ProjectConfig",
      suite: ":A.SuiteContext",
    },
  ],
  ava: [
    "import test, * as A from 'ava';",
    {
      exports: "A",
      test: "test",
      serial: "test.serial",
      t: ":A.ExecutionContext",
      assertions: ":A.Assertions",
      attempt: ":A.TryResult",
      exception: ":A.ThrowsExpectation<Error>",
      meta: "test.meta",
      macro: ":A.Macro<[]>",
    },
  ],
  bun: [
    "import * as A from 'bun:test';",
    {
      exports: "A",
      test: "A.test",
      it: "A.it",
      describe: "A.describe",
      expect: "A.expect",
      asym: "A.expect.not",
      matcher: "A.expect(1)",
      mock: "A.mock",
      jest: "A.jest",
      vi: "A.vi",
      Mock: "A.mock(()=>1)",
      MockState: "A.mock(()=>1).mock",
      t: ":A.TestContext",
      options: ":A.TestOptions",
      fixtureOptions: ":A.FixtureOptions",
      timeOptions: ":A.FakeTimersOptions",
      task: ":A.TestTask",
      moduleOptions: ":A.ModuleMockOptions",
      types: "A.expectTypeOf(1)",
      extended: "A.test.extend({})",
    },
  ],
  node: [
    "import * as A from 'node:test'; import * as R from 'node:test/reporters'; import * as Q from 'node:assert/strict';",
    {
      exports: "A",
      test: "A.test",
      describe: "A.describe",
      t: ":A.TestContext",
      mock: "A.mock",
      assert: "Q",
      tassert: ":A.TestContext['assert']",
      mockTimers: "A.mock.timers",
      mockContext: "A.mock.fn().mock",
      options: ":A.TestOptions",
      runOptions: ":A.RunOptions",
      reporter: "R",
      snapshot: "A.snapshot",
    },
  ],
  deno: [
    "",
    {
      test: "Deno.test",
      t: ":Deno.TestContext",
      options: ":Deno.TestDefinition",
      step: ":Deno.TestStepDefinition",
      snapshot: ":Deno.TestSnapshotOptions",
      bench: "Deno.bench",
      benchOptions: ":Deno.BenchDefinition",
      benchCtx: ":Deno.BenchContext",
    },
  ],
}
function inspect(fw) {
  const [header, fields] = probes[fw]
  const work = fw === "bun" ? path.join(D, "tools") : root
  const input = path.join(work, "surface-" + fw + ".mts")
  const lines = [header]
  const sub = {
    vitest: [
      "coverage",
      "sequence",
      "browser",
      "expect",
      "deps",
      "chaiConfig",
      "typecheck",
      "snapshotFormat",
      "experimental",
      "benchmark",
      "environmentOptions",
      "server",
    ],
    jest: ["snapshotFormat", "fakeTimers", "haste"],
    rstest: ["coverage", "sequence", "browser", "expect", "output", "snapshotFormat", "pool"],
  }
  for (const key of sub[fw] || []) {
    const base = fields.config
    if (key === "sandboxInjectedGlobals" || key === "browser") continue
    fields["config." + key] = base + '["' + key + '"]'
  }
  for (const [key, expr] of Object.entries(fields)) {
    lines.push(
      expr.startsWith(":")
        ? "declare const _" + key.replace(".", "$") + expr + ";"
        : "const _" + key + " = " + expr + ";",
    )
  }
  fs.writeFileSync(input, lines.join("\n") + "\n")
  const tsOptions = {
    strict: true,
    target: ts.ScriptTarget.ESNext,
    module: ts.ModuleKind.NodeNext,
    moduleResolution: ts.ModuleResolutionKind.NodeNext,
    skipLibCheck: true,
    types: [],
    noEmit: true,
  }
  const files = [input]
  if (fw === "deno") files.push(path.join(D, "public/deno-runtime.d.ts"))
  if (fw === "bun") files.push(path.join(work, "node_modules/bun-types/index.d.ts"))
  if (fw === "node") files.push(path.join(D, "tools/node_modules/@types/node/index.d.ts"))
  const pg = ts.createProgram(files, tsOptions),
    c = pg.getTypeChecker(),
    src = pg.getSourceFile(input)
  const out = {},
    errors = pg
      .getSemanticDiagnostics(src)
      .map((d) => [
        d.file?.getLineAndCharacterOfPosition(d.start).line + 1,
        ts.flattenDiagnosticMessageText(d.messageText, " "),
      ])
  function location(d) {
    if (!d) return null
    const f = d.getSourceFile(),
      n = f.getLineAndCharacterOfPosition(d.getStart(f))
    return [path.relative(D, f.fileName), n.line + 1]
  }
  function getInfo(type, site) {
    const members = {}
    for (const s of c.getPropertiesOfType(c.getNonNullableType(type))) {
      const name = s.getName()
      const decl = s.valueDeclaration || s.declarations?.[0]
      if (
        name.startsWith("__@") ||
        name.startsWith("#") ||
        (decl && ts.getCombinedModifierFlags(decl) & (ts.ModifierFlags.Private | ts.ModifierFlags.Protected))
      )
        continue
      const tags = s.getJsDocTags().map((t) => t.name)
      const t = c.getNonNullableType(c.getTypeOfSymbolAtLocation(s, site))
      members[name] = {
        source: location(decl),
        callable: !!t.getCallSignatures().length,
        tags,
        form: decl?.type?.getText().slice(0, 120) || "",
      }
    }
    return members
  }
  for (const st of src.statements) {
    if (!ts.isVariableStatement(st)) continue
    const d = st.declarationList.declarations[0],
      k = d.name.text.slice(1).replace("$", ".")
    const type = c.getTypeAtLocation(d.name)
    out[k] = getInfo(type, d)
  }
  fs.writeFileSync(path.join(D, "public", fw + ".types.json"), JSON.stringify({ out, errors }, null, 2))
  console.log(
    fw,
    Object.entries(out)
      .map(([k, v]) => k + "=" + Object.keys(v).length)
      .join(" "),
    errors.map((d) => d[1].slice(0, 105)),
  )
}
if (process.argv.length > 2) {
  for (const fw of process.argv.slice(2)) inspect(fw)
} else {
  for (const fw of Object.keys(probes))
    require("node:child_process").execFileSync(process.execPath, [__filename, fw], { stdio: "inherit" })
}
