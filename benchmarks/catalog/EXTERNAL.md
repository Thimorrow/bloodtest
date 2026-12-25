# External catalog runners

The comparison harness can run Vitest, Jest, Mocha, Rstest and AVA against the
[same catalog cases](README.md). Each runner needs Node on `PATH` and an
explicit installation under `$BLOODTEST_RUNNERS/node_modules`. The harness
never runs a package manager or searches for global runner commands.

## Set up once

From the repository root, create a private directory outside the checkout.
Use only packages you trust. Disabling install scripts still lets the runner
and its dependencies execute code when you run tests.

```sh
BLOODTEST_RUNNERS="$(mktemp -d)" && export BLOODTEST_RUNNERS
(
  cd "${BLOODTEST_RUNNERS:?}" || exit 1
  printf '%s\n' '{"name":"bloodtest-catalog-runners","private":true}' > package.json
  npm install --ignore-scripts --save-exact --no-fund --no-audit \
    --registry=https://registry.npmjs.org/ \
    vitest@5.1.2 jest@30.5.2 mocha@12.0.3 @rstest/core@1.0.0 ava@8.6.1
)
```

These direct dependency pins were tested on Linux x86-64 with Node 24.22.1
and 22.23.2. npm 11.19.1 warned about deprecated transitive versions of
`glob` during installation. Keep the private lockfile and use
`npm ci --ignore-scripts` in that directory to reproduce the transitive
versions. You can install just the runners you intend to use.

## Run the comparison

```sh
python3 benchmarks/catalog/compare.py --self-test vitest jest rstest mocha ava
python3 benchmarks/catalog/compare.py --runs 5 --json vitest jest rstest mocha ava
```

The same command accepts `bloodtest`, `bun`, `node` and `deno` when available.

To check an adapter independently, run this Python example from the
repository root. Give each runner its own temporary directory. Call
`prepare` once before timing any subprocesses. Missing tools raise
`FileNotFoundError`.

```python
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.catalog import external

with TemporaryDirectory() as work:
    fixture = Path(work)
    for module in ("cases.mjs", "catalog.mjs"):
        shutil.copyfile(Path("benchmarks/catalog") / module, fixture / module)
    argv = external.prepare("ava", fixture)
    print(external.version("ava"))
    subprocess.run(argv, cwd=fixture, check=True)
```

Remove the temporary installation and unset `BLOODTEST_RUNNERS` when finished.

## What runs

Each command starts a fresh Node process for one test file and keeps the
runner's standard reporter. The adapter passes the runner's registration
function and a throwing matcher to `registerCatalogCases`.

| Runner | Execution and assertions |
| --- | --- |
| Vitest and Rstest | One-shot `run` with the default worker pool, global `test` and `expect`, and console interception disabled. |
| Jest | In-band ESM with Node's `--experimental-vm-modules`, transforms disabled and Jest's global `test` and `expect`. Node may print an experimental warning. |
| Mocha | Serial TDD interface with `test` and Node's `deepStrictEqual`. |
| AVA | Serial tests in a worker thread. AVA's `t.notThrows` checks each callback, which uses Node's `deepStrictEqual`. |

AVA imports its installed package through a symlink in the fixture. The
fixture disables CI sharding so every invocation runs the file. It also
disables AVA's failure cache to avoid writes to a parent project's directory.

The harness instruments its private copy of `cases.mjs` to count completed
callbacks. Jest normally formats console output and AVA sends worker logs
to stderr. Their adapters send the fixture's `console.log` lines directly
to stdout so the single `BLOODTEST_CATALOG` marker stays intact.

Expect 80 passes. Changing `item.stock.available >= minimum` to
`item.stock.available > minimum` in the private `catalog.mjs` must produce
64 passes, 16 minimum-stock failures and a nonzero exit. With these pins,
Mocha exited with 16 and the others exited with 1. Repairing the edit
restored all 80 passes.

Process timings include runner startup, transforms, assertions and reporting.
Disk caches may survive between samples. These runs exercise different
matchers and worker models. They provide no native Bloodtest result.
