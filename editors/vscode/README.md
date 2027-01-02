# Bloodtest for VS Code and Cursor

Use the Testing view or gutter to run all tests, a workspace folder, a file,
a suite or a single test. **Bloodtest: Run Affected Tests** runs
`--changed --json --test-ids` in each workspace folder against changes since
Git HEAD. Failures show the CLI message, including any expected/received diff,
at the reported location or the test declaration.

## Install

In VS Code, search for Bloodtest in the Extensions view or run
`code --install-extension thimorrow.bloodtest`.

Cursor uses another registry, so build the extension there. From the repository
root, with Node.js and npm installed, run

```sh
cd editors/vscode
npx @vscode/vsce package
cursor --install-extension bloodtest-0.1.0.vsix
```

Install the CLI separately in your project with `npm install --save-dev bloodtest`
or put it on PATH. The extension requires a trusted workspace to run tests.
Test files and configuration can execute code. In Restricted Mode only discovery
is available.

Both settings can be set per workspace folder.

- `bloodtest.path` accepts an absolute executable path or one relative to the
  folder. By default the extension tries `node_modules/.bin/bloodtest`, then PATH.
- `bloodtest.args` accepts extra arguments, for example `["--native", "--serial"]`.
  The default engine is `--hybrid`, BloodJS first and JavaScriptCore as the fallback. Supply a single-run engine compatible with
  `--json --test-ids`. The affected command also requires support for `--changed`.

Discovery scans saved `.test.` and `.spec.` files with JS, JSX, TS, TSX, MJS,
MTS, CJS or CTS extensions outside node_modules. It recognizes quoted titles
in `describe`, `it` and `test`, including `.skip` and `.only`, using braces for
nesting. This is a lightweight scanner. Run a file to discover generated cases
such as `test.each` and template titles. The CLI uses substring matching for
`-t`, so repeated or overlapping full titles can run together. Missing results
are marked skipped. A failed CLI invocation is reported as an error.

Run `node --test test/*.test.js` here to test the scanner, arguments and report
reader. The CLI test uses `BLOODTEST_BIN` or `bloodtest` on PATH when available.
