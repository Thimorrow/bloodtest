import { build } from "esbuild";
import { readFileSync, writeFileSync } from "node:fs";

// The optional libraries are loaded only if a test or its imports need them.
let runtime = readFileSync("native/runtime.js", "utf8");
for (const [name, pkg] of [
  ["loadTypes", "expect-type"],
  ["loadStreams", "web-streams-polyfill"],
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
    minify: true,
    legalComments: "inline",
    charset: "ascii",
  });
  runtime += `\nfunction ${name}(){ const module = {exports:{}};\n${bundle.outputFiles[0].text}\nreturn module.exports; }\n`;
}
writeFileSync(
  "build/runtime.h",
  "static const char *bt_runtime = " + JSON.stringify(runtime) + ";\n",
);
