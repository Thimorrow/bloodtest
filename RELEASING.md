# Checking a Bloodtest release candidate

Before creating a candidate, run `python3 tools/release_version.py X.Y.Z` with the intended version. Review the diff and write the changelog separately. Run `python3 tools/release_version.py --check` to compare the package manifests, platform dependencies and CLI sources without editing them.

Record the candidate with `git rev-parse HEAD` in a clean checkout. Use the [pinned build tools](README.md#run-the-examples). Review the [changelog](CHANGELOG.md), [known engine limits](BLOODJS.md) and [notices](THIRD_PARTY.md) against that commit.

1. Check [Linux CI](.github/workflows/ci.yml) for the exact SHA. Start it manually on the candidate ref to keep the tested Linux packages as the run artifact `bloodtest-linux-x64`. Record the platform, engines, failures and skips. A project runner result only covers that runner.
2. Before a release, a maintainer manually runs [Release preflight](.github/workflows/release-preflight.yml) on the trusted candidate ref. Check the resulting SHA. This job is **Apple Silicon macOS only**. It packages and checks a temporary installation, but runs no test suites, so run `make test` on a Mac first. It keeps the archive and npm tarballs as the run artifact `bloodtest-darwin-arm64`. It does not publish them.
3. For each binary target, build from the same commit on that platform. Run `make test`, `blood check`, `blood lint` and `make package`. Verify the archive again after copying it to a clean directory. On Apple Silicon, run these checks from the checkout root.

```sh
(cd build && shasum -a 256 -c bloodtest-macos-arm64.tar.gz.sha256)
stage="$(mktemp -d)"
tar -xzf build/bloodtest-macos-arm64.tar.gz -C "$stage"
bin="$stage/bloodtest-macos-arm64"
codesign --verify "$bin/bloodtest"
codesign --verify "$bin/bloodtest-sharp.so"
"$bin/bloodtest" --native --json examples
"$bin/bloodtest" --blood --json examples
```

On Linux x86-64 use `sha256sum`, the `bloodtest-linux-x86_64` archive and its matching directory. Skip the macOS signature check. Inspect all four programs, `bloodtest-sharp.so` and the license files. The local macOS signature is ad hoc.

Record the checksum and tested commit together. Hold distribution on unexpected failures, mismatched contents or unresolved rights. Tagging, publishing and signing for distribution require separate maintainer decisions.

## npm packages

Run `make npm-package` on both release hosts from the same commit. It verifies
the platform archive, packs the runner and launcher under `build/`, then installs
both tarballs offline in a temporary project. Both engines must report a failed
assertion and pass after repair. The installed CLI must also process an image
with the sharp package from the root `node_modules`. This check does not publish anything.

Keep the root build package private. Match the version in
[npm/package.json](npm/package.json), including both optional dependencies,
to the CLI version. Review the tarball contents and compare the launcher
tarballs from both hosts before publishing.

After separate approval, start [Publish to npm](.github/workflows/publish.yml)
on the same commit, from `main` or the release tag:

```sh
gh workflow run publish.yml --ref main -f linux_run=CI_RUN_ID -f macos_run=PREFLIGHT_RUN_ID
```

It rejects runs that failed, were not started manually or tested another commit.
It then publishes the tested tarballs from the two run artifacts, first
`@thimorrow/bloodtest-darwin-arm64` and `@thimorrow/bloodtest-linux-x64`, then the
`bloodtest` launcher. A rerun skips versions that are already on npm.
In a fresh project on each host, install `bloodtest` alone by exact version
and check `npx bloodtest --version` and both engines.

npm accepts the workflow as a [trusted publisher](https://docs.npmjs.com/trusted-publishers),
so there is no npm token. An npm owner sets this up once per package with npm 11.15 or later.
The setup expires if nothing is published within two days. Renaming the workflow file breaks it.

```sh
npm login
for name in @thimorrow/bloodtest-darwin-arm64 @thimorrow/bloodtest-linux-x64 bloodtest; do
  npx npm@^11.15.0 trust github "$name" --file publish.yml --repo Thimorrow/bloodtest --allow-publish --yes
  sleep 2
done
```
