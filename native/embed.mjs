import { build, transform } from "esbuild";
import { readFileSync, writeFileSync } from "node:fs";
import { METHODS, STATUS_CODES, maxHeaderSize } from "node:http";
import { constants as http2 } from "node:http2";
import * as tls from "node:tls";
import { builtinModules } from "node:module";
import constants from "node:constants";
import { decoderTables } from "./encoding-tables.mjs";
import { nodeMetadata } from "./node-metadata.mjs";

const source = (name) => readFileSync(`native/${name}.js`, "utf8");
async function compact(code) {
  // Keep the original names in diagnostics.
  return (
    await transform(code, {
      minifyWhitespace: true,
      minifySyntax: true,
      charset: "ascii",
      target: "esnext",
    })
  ).code;
}

// Keep optional code out of the bootstrap. Each VM asks for a factory only
// when a file actually uses that API. The index never comes from user code.
// C has no universal names for control characters, so those become octal.
const literal = (code) => JSON.stringify(code).replaceAll("?", "\\?").replace(
  /\\(?:u00([01][\da-f]|7f)|[^])/g,
  (escape, hex) => hex ? "\\" + parseInt(hex, 16).toString(8).padStart(3, "0") : escape,
);
const libraries = [];
// The only list of accepted sharp releases. Test a release before adding it.
const sharpVersions = JSON.parse(readFileSync("native/sharp/versions.json", "utf8"));
const release = readFileSync("package.blood", "utf8").match(/^\s*version:\s*"([^"]+)"/m);
if (!release) throw Error("Missing Bloodtest package version");
// runtime.js returns the entry point, so all top-level initializers must run first.
let runtime =
  '"use strict";\n' + "const bloodtestVersion = " + JSON.stringify(release[1]) + ";\n" +
  "const sharpVersions = " + JSON.stringify(sharpVersions) + ";\n" +
  ["globals", "mock-api", "asymmetric", "timers"].map(source).join("\n");
function library(name, code) {
  const index = libraries.push(literal(code)) - 1;
  runtime += `\nfunction ${name}(...args) {
    const factory = compileLibrary(librarySource(${index}))();
    ${name} = factory;
    return factory(...args);
  }\n`;
}
for (const [file, name] of [
  ["mocks", "createMocks"],
  ["dynamic-import", "createImporter"],
  ["data-modules", "createDataModules"],
  ["fake-timers", "createFakeTimers"],
  ["vitest", "createVitest"],
  ["vitest-modules", "createVitestModules"],
  ["vitest-chai", "createVitestChai"],
  ["vitest-poll", "createVitestPoll"],
  ["vitest-extras", "createVitestExtras"],
  ["vitest-fixtures", "createVitestFixtures"],
  ["jest", "createJest"],
  ["jest-mocks", "createJestMocks"],
  ["jest-modules", "createJestModules"],
  ["jest-expect", "createJestExpect"],
  ["bun_test", "createBunTest"],
  ["bun_expect", "createBunExpect"],
  ["bun_mocks", "createBunMocks"],
  ["bun_modules", "createBunModules"],
  ["jest-snapshots", "createJestSnapshots"],
  ["web", "createWeb"],
  ["blob", "createBlobs"],
  ["form-data", "createForms"],
  ["clone", "createClone"],
  ["encoding", "createEncoding"],
  ["node-test", "createNodeTest"],
  ["node-test-runner", "createNodeRunner"],
  ["node-mocks", "createNodeMocks"],
  ["node-timers", "createNodeTimers"],
  ["node-equality", "sameNodeValue"],
  ["inline-snapshot", "checkInlineSnapshot"],
  ["ava", "createAva"],
  ["ava-snapshots", "createAvaSnapshots"],
  ["deno", "createDeno"],
  ["mocha", "createMocha"],
  ["url", "createURLModule"],
  ["path", "createPath"],
  ["primordials", "createPrimordials"],
  ["disposable", "createDisposables"],
  ["web-locks", "createLocks"],
  ["inspect", "createInspect"],
  ["web-inspect", "createWebInspect"],
  ["buffer", "createBuffer"],
  ["fs", "createFS"],
  ["temp-fs", "createTempFS"],
  ["system", "createSystem"],
  ["loopback", "createLoopback"],
  ["http-parser", "createHTTPParser"],
  ["node-http", "createNodeHTTP"],
  ["fetch", "createFetch"],
  ["events", "createEvents"],
  ["stream", "createStream"],
  ["string-decoder", "createStringDecoder"],
  ["zlib", "createZlib"],
  ["crypto", "createCrypto"],
  ["node-crypto", "createNodeCrypto"],
  ["crypto-keys", "createCryptoKeys"],
  ["crypto-subtle", "createSubtle"],
  ["async-hooks", "createAsyncHooks"],
  ["perf-hooks", "createPerfHooks"],
  ["querystring", "createQueryString"],
  ["diagnostics-channel", "createDiagnostics"],
  ["debuglog", "createDebugLog"],
  ["util", "createUtil"],
  ["console", "createConsole"],
  ["worker-threads", "createWorkerThreads"],
  ["vm", "createVM"],
  ["node-internals", "createNodeInternals"],
  ["node-modules", "createNodeModules"],
  ["node-process", "completeProcess"],
  ["node-fs", "completeFS"],
  ["node-util", "completeUtil"],
  ["node-perf", "completePerfHooks"],
  ["node-v8", "createV8"],
  ["node-url", "createLegacyURL"],
  ["node-readline", "createReadline"],
  ["node-win32-path", "createWin32Path"],
  ["node-glob", "createGlobMatcher"],
  ["node-parse-args", "createParseArgs"],
  ["node-mime", "createMIME"],
  ["host", "createHost"],
  ["transfer", "createTransfer"],
]) {
  library(
    name,
    await compact(`"use strict"; ${source(file)}\nreturn ${name};`),
  );
}
// These helpers share the Rstest adapter's private scope. Other frameworks
// neither parse them on VM startup nor install their matchers or globals.
library(
  "createRstest",
  await compact(
    '"use strict";\n' +
      ["rstest", "rstest-cases", "rstest-fixtures", "rstest-expect", "rstest-mocks", "rstest-modules"]
        .map(source)
        .join("\n") +
      "\nreturn createRstest;",
  ),
);
for (const [name, pkg] of [
  ["loadTypes", "expect-type"],
  ["loadStreams", "web-streams-polyfill"],
  ["loadChai", "chai"],
]) {
  const bundle = await build({
    stdin: {
      contents: `module.exports = require("${pkg}")`,
      resolveDir: process.cwd(),
    },
    platform: "browser",
    format: "cjs",
    bundle: true,
    write: false,
    minifyWhitespace: true,
    minifySyntax: true,
    // Chai prints and exposes the names of its own functions.
    minifyIdentifiers: pkg !== "chai",
    legalComments: "inline",
    charset: "ascii",
  });
  library(
    name,
    `"use strict"; return function() { const module = {exports:{}};\n${bundle.outputFiles[0].text}\nreturn module.exports; }`,
  );
}
// Preserve the JSON control escapes. A JS minifier can turn these into
// literal control bytes which are illegal universal characters in C.
const tableSource = JSON.stringify(decoderTables()).replace(
  /[\u007f-\uffff]/g,
  c => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"),
);
library("loadDecoderTables", "const tables = " + tableSource + "; return () => tables;");
// Copy the build host's public metadata once. Keep the tables out of the
// bootstrap and allocate fresh mutable exports for each file.
// Z_MAX_CHUNK is Infinity, which JSON cannot express.
const metadata = JSON.stringify(nodeMetadata(), (_, value) => value === Infinity ? "Infinity" : value)
  .replaceAll('"Infinity"', "Infinity");
library("loadNodeMetadata", `"use strict"; return () => (${metadata});`);
library("loadConstants", `"use strict"; return () => Object.freeze(${JSON.stringify(constants)});`);
library("loadModule", await compact(
  '"use strict";' + source("module") +
  `\nreturn (load, toFilePath, sharp, project) => createModule(${JSON.stringify(builtinModules)}, load, toFilePath, sharp, project, ${JSON.stringify(sharpVersions)});`,
));
library("loadHTTP", await compact(
  '"use strict";' + source("http") +
  `\nreturn (Events, network) => createHTTP(Events, ${JSON.stringify({METHODS, STATUS_CODES, maxHeaderSize})}, ${JSON.stringify(http2)}, network);`,
));
// Embed public build-time defaults only. No certificates or local trust store.
const tlsDefaults = Object.fromEntries([
  "CLIENT_RENEG_LIMIT", "CLIENT_RENEG_WINDOW", "DEFAULT_CIPHERS",
  "DEFAULT_ECDH_CURVE", "DEFAULT_MIN_VERSION", "DEFAULT_MAX_VERSION",
].map((key) => [key, tls[key]]));
library("loadTLS", await compact(
  '"use strict";' + source("tls") +
  `\nreturn Buffer => createTLS(Buffer, ${JSON.stringify(tlsDefaults)}, ${JSON.stringify(tls.getCiphers())});`,
));
// Keep Unicode host mappings out of both the bootstrap and ASCII-only URLs.
library("createIDNA", await compact(
  '"use strict";' + source("url-idna-data") + "\n" + source("url-idna") + "\nreturn createIDNA;",
));
runtime += "\nfunction createURL() { return createURLModule(createIDNA, cwd, getBuffer); }\n";
runtime += "\n" + source("runtime");
writeFileSync(
  "build/runtime.h",
  `static const char *bt_runtime = ${literal(await compact(runtime))};\n` +
    `static const char *const bt_sharp_versions[] = {${sharpVersions.map((v) => JSON.stringify(v)).join(", ")}};\n` +
    `static const char bt_sharp_expected[] = ${JSON.stringify("Expected the platform binary for sharp " + sharpVersions.join(" or "))};\n` +
    `static const char *const bt_libraries[] = {\n${libraries.join(",\n")}\n};\n`,
);
