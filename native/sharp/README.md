# Optional sharp adapter

Bloodtest can run the ESM entry of sharp 0.35.5 with its real prebuilt addon and libvips. It uses JavaScriptCore for the package and test code. The adapter implements only the Node-API calls needed by that addon. No Node process runs during a native test.

Use this only for trusted projects and binaries. Loading the two shared libraries gives native code the privileges of the Bloodtest process. The environment variables must be set on the host. Project configuration and the VM's own `process.env` cannot enable loading.

## Build and run

From the Bloodtest checkout, run the following with a C++17 compiler and Node 24 development headers installed. The build looks for headers under the Node installation prefix. Set `NODE_INCLUDE` to the directory containing `node_api.h` to override it.

```sh
make bloodtest
native/sharp/build.sh
export BLOODTEST_SHARP_BRIDGE="$PWD/build/bloodtest-sharp.so"
export BLOODTEST_SHARP_ADDON="/absolute/path/to/sharp-darwin-arm64-0.35.5.node"
export BLOODTEST_SHARP_MODULES="/absolute/path/to/project/node_modules"
python3 -m unittest discover -s tests -p test_sharp_native.py -v
```

Replace the example paths with your own. The addon is the binary in the `lib` directory of the installed `@img/sharp-darwin-arm64` package. Keep its matching libvips installation in place. The Linux x64 build uses `javascriptcoregtk-4.1` and expects `sharp-linux-x64-0.35.5.node`. Only the macOS ARM64 combination has been verified locally.

Run the compiled Bloodtest executable with `--framework vitest` from the project directory. Only the first two variables are needed at runtime. Unset both to return to the builtin-only loader.

## Scope

- Supports in-memory images. File inputs and outputs, custom ICC paths and font files are rejected. The adapter checks the ESM loader path and package version. These checks are compatibility checks, so only run trusted JavaScript. General `.node` loading remains unsupported.
- The addon executes work synchronously on the calling VM thread. The adapter delivers the result in a microtask. This differs from Node's worker pool, including cancellation, queue timing and performance. A JSC watchdog cannot interrupt native image processing.
- Each VM has its own JavaScript objects. Native libvips settings and caches are process-wide. Restart Bloodtest when changing either binary.
