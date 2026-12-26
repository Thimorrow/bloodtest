# Checking a Bloodtest release candidate

Record the candidate with `git rev-parse HEAD` in a clean checkout. Use the [pinned build tools](README.md#run-the-examples). Review the [changelog](CHANGELOG.md), [known engine limits](BLOODJS.md) and [notices](THIRD_PARTY.md) against that commit.

1. Check [Linux CI](.github/workflows/ci.yml) for the exact SHA. Record the platform, engines, failures and skips. A project runner result only covers that runner.
2. Before a release, a maintainer manually runs [Release preflight](.github/workflows/release-preflight.yml) on the trusted candidate ref. Check the resulting SHA. This job is **Apple Silicon macOS only**. It tests, packages and checks a temporary installation. It does not publish or upload the archive.
3. For each binary target, build from the same commit on that platform. Run `make test`, `blood check`, `blood lint` and `make package`. Verify the archive again after copying it to a clean directory. On Apple Silicon, run these checks from the checkout root.

```sh
(cd build && shasum -a 256 -c bloodtest-macos-arm64.tar.gz.sha256)
stage="$(mktemp -d)"
tar -xzf build/bloodtest-macos-arm64.tar.gz -C "$stage"
bin="$stage/bloodtest-macos-arm64"
codesign --verify "$bin/bloodtest"
"$bin/bloodtest" --native --json examples
"$bin/bloodtest" --blood --json examples
```

On Linux x86-64 use `sha256sum`, the `bloodtest-linux-x86_64` archive and its matching directory. Skip the macOS signature check. Inspect all four programs and the license files. The local macOS signature is ad hoc.

Record the checksum and tested commit together. Hold distribution on unexpected failures, mismatched contents or unresolved rights. Tagging, publishing and signing for distribution require separate maintainer decisions.
