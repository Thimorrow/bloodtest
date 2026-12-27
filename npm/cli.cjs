#!/usr/bin/env node
const { optionalDependencies, version } = require("./package.json");
const target = process.platform + "-" + process.arch;
const name = "@thimorrow/bloodtest-" + target;

function fail(message) {
  console.error("bloodtest: " + message);
  process.exit(1);
}

if (!optionalDependencies[name]) fail("Unsupported platform " + target);
if (!process.execve) fail("Use Node.js 22.15+ (22.x) or 24+.");

let binary;
try {
  if (require(name + "/package.json").version !== version) {
    fail("Expected " + name + "@" + version + ". Reinstall bloodtest.");
  }
  binary = require.resolve(name + "/bin/bloodtest");
} catch {
  fail("Missing " + name + ". Reinstall with npm install --include=optional.");
}

process.execve(binary, [binary, ...process.argv.slice(2)], process.env);
