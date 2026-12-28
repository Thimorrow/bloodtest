# sharp adapter

Tests in the native engine can import sharp 0.35.5 and 0.35.6 with its real prebuilt addon and libvips, through `import` or `require`. JavaScriptCore runs the package and test code. The adapter implements only the Node-API calls needed by that addon. No Node process runs during a native test.

There is nothing to configure. `make` builds the adapter as `bloodtest-sharp.so`. It ships next to the `bloodtest` executable in the npm package, the release archive and `make install`. Bloodtest opens it when a test first imports sharp. If it is missing or cannot load, only the test files that import sharp fail.

## Finding the addon

The loader looks for `@img/sharp-darwin-arm64` or `@img/sharp-linux-x64` the way Node does: in each `node_modules` directory above the real location of the importing sharp package. This covers nested, hoisted and symlinked (pnpm) installs. Both packages must have the same accepted version. Two installs in one run each load their own addon. On Linux, the dynamic linker shares one libvips between them if its file name includes the same version, as in Node. Yarn Plug'n'Play, local builds of sharp and its WebAssembly version are unsupported.

Loading an addon gives native code the privileges of the Bloodtest process, as it does in Node and Vitest. Use this only for trusted projects. The version and path checks are compatibility checks, not a sandbox.

The host can set `BLOODTEST_SHARP_BRIDGE` and `BLOODTEST_SHARP_ADDON` to absolute paths to override either file. The addon must keep its original file name. Project configuration and the VM's own `process.env` cannot change them.

## Build and test

The build needs a C++17 compiler and `node_api.h`, which it finds under the Node installation prefix. Set `NODE_INCLUDE` to the directory containing that header to override it. `npm ci` installs every accepted sharp version for the tests.

```sh
make
python3 -m unittest discover -s tests -p test_sharp_native.py -v
```

## Accepting another version

[versions.json](versions.json) is the only list of accepted versions. The loader, the check of the addon's file name, the error messages and the tests read it. To add a version:

1. Compare the Node-API functions that the addon imports, for example with `nm -D --undefined-only`. The bridge has to implement all of them.
2. Compare the compiled `dist` files. A new option that names a file has to be refused in [module.js](../module.js).
3. Add the version to the list. Make it `sharp` in `package.json`, and keep each older version as an alias such as `"sharp-0.35.5": "npm:sharp@0.35.5"`.
4. Run the tests above. They repeat for every version.

Versions 0.35.5 and 0.35.6 import the same 55 functions and pass the same options to the addon. An untested version is refused, even within 0.35.x.

## Scope

- Supports in-memory images. File inputs and outputs, custom ICC paths and font files are rejected. Other sharp versions and general `.node` loading remain unsupported.
- `sharp.versions` lists sharp and libvips, but not the libraries bundled with libvips.
- The addon executes work synchronously on the calling VM thread. The adapter delivers the result in a microtask. This differs from Node's worker pool, including cancellation, queue timing and performance. A JSC watchdog cannot interrupt native image processing.
- Each VM has its own JavaScript objects. Native libvips settings and caches are process-wide. Restart Bloodtest after replacing a binary it has already loaded.
