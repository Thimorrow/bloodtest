// Public constants of the Node release that builds Bloodtest. Copying them
// keeps names and numbers right for the platform that the binary runs on.
import * as asyncHooks from "node:async_hooks";
import dns from "node:dns";
import fs from "node:fs";
import http2 from "node:http2";
import os from "node:os";
import { constants as performance } from "node:perf_hooks";
import { getSystemErrorMap } from "node:util";
import zlib from "node:zlib";

const numbers = (object, keep = () => true) => Object.fromEntries(
  Object.getOwnPropertyNames(object)
    .filter((key) => typeof object[key] === "number" && keep(key))
    .map((key) => [key, object[key]]),
);

export function nodeMetadata() {
  const { UV_UDP_REUSEADDR, dlopen, errno, signals, priority } = os.constants;
  const { name, lts, sourceUrl, headersUrl } = process.release;
  // The process-wide SQLite import prints an experimental warning.
  const { emitWarning } = process;
  process.emitWarning = () => {};
  const sqlite = numbers(process.getBuiltinModule("node:sqlite").constants);
  process.emitWarning = emitWarning;
  return {
    os: { UV_UDP_REUSEADDR, dlopen, errno, signals, priority },
    errors: Array.from(getSystemErrorMap(), ([number, [code, message]]) => [number, code, message]),
    fs: numbers(fs.constants),
    performance: { ...performance },
    asyncProviders: { ...asyncHooks.asyncWrapProviders },
    dns: Object.fromEntries(Object.entries(dns).filter(([key, value]) =>
      /^[A-Z0-9]+$/.test(key) && ["string", "number"].includes(typeof value))),
    http2Settings: http2.getDefaultSettings(),
    zlib: { constants: { ...zlib.constants }, codes: { ...zlib.codes }, names: numbers(zlib) },
    release: { name, lts, sourceUrl, headersUrl },
    features: { ...process.features },
    sqlite,
  };
}
