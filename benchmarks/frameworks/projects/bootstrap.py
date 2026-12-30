"""Prepare the public tool versions and two additional project prerequisites.

Run on the isolated Linux x86-64 study machine. No package scripts, project
code or tests are run in the network-enabled preparation step.
"""

import argparse
import shutil
import subprocess as sp

from workspace import Q, BWRAP, BUN, NODE, NPM, cohort, read, sha

TOOLS = Q / "tools"
PACKAGES = {
    "packages": {
        "pnpm1014": "pnpm@10.14.0",
        "pnpm1032": "pnpm@10.32.1",
        "pnpm1228": "pnpm@12.28.0",
        "pnpm1230": "pnpm@12.30.1",
        "yarn1": "yarn@1.22.22",
        "yarn414": "@yarnpkg/cli-dist@4.14.1",
        "yarn47": "@yarnpkg/cli-dist@4.7.0",
    },
    "node26": {"node-linux-x64": "node-linux-x64@26.7.0", "npm": "npm@12.0.2"},
    "node-pins": {
        "node2010": "node-linux-x64@20.10.0",
        "node2015": "node-linux-x64@20.15.1",
        "node22": "node-linux-x64@22.24.0",
    },
    "pinned-more": {"node18": "node-linux-x64@18.20.8", "@oven/bun-linux-x64": "@oven/bun-linux-x64@1.4.5"},
    "study-pins": {
        "node2414": "node-linux-x64@24.14.0",
        "bun136": "@oven/bun-linux-x64@1.3.6",
        "node2020": "node-linux-x64@20.20.1",
        "node2222": "node-linux-x64@22.22.1",
    },
}


def environment():
    home = Q / "empty-home"
    home.mkdir(exist_ok=True, parents=True)
    return dict(
        PATH=str(NODE.parent) + ":/usr/bin:/bin",
        HOME=str(home),
        LANG="C.UTF-8",
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
        npm_config_userconfig="/dev/null",
        npm_config_ignore_scripts="true",
        npm_config_audit="false",
        npm_config_fund="false",
        npm_config_registry="https://registry.npmjs.org/",
    )


def packages(check):
    if not BWRAP.is_file() or not BUN.is_file():
        raise RuntimeError("Need Bubblewrap and the pinned Bun executable")
    if sp.check_output([NODE, "--version"], env=environment()).strip() != b"v24.22.2":
        raise ValueError("Run the study with Node 24.22.2")
    if sp.check_output([BUN, "--version"], env=environment()).strip() != b"1.5.0":
        raise ValueError("Run the study with Bun 1.5.0")
    for folder, spec in PACKAGES.items():
        dest = TOOLS / folder
        deps = dest / "node_modules"
        if not check and not deps.is_dir():
            dest.mkdir(exist_ok=True, parents=True)
            args = [
                name + "@npm:" + version if version.rsplit("@", 1)[0] != name else version
                for name, version in spec.items()
            ]
            sp.run(
                [
                    NODE,
                    NPM / "bin/npm-cli.js",
                    "install",
                    "--prefix",
                    str(dest),
                    "--ignore-scripts",
                    "--no-fund",
                    "--no-audit",
                    "--save-exact",
                    *args,
                ],
                check=True,
                cwd=dest,
                env=environment(),
                timeout=300,
            )
        for name, value in spec.items():
            package, version = value.rsplit("@", 1)
            meta = read(deps / name / "package.json")
            if meta["name"] != package or meta["version"].removeprefix("v") != version:
                raise ValueError("Wrong tool version: " + name)
    print("Pinned package managers and runtimes verified")


def git_metadata(check):
    # lint-staged reads its own repository root, index and HEAD. Do not
    # create any commits. Use only Git metadata for the exact public SHA.
    e = next(x for x in cohort() if x["id"] == "V14")
    dest = Q / "sources/v14-metadata"
    if e["repo"] != "lint-staged/lint-staged":
        raise ValueError("Unexpected project")
    if not check and not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        sp.run(
            [
                "git",
                "-c",
                "credential.helper=",
                "clone",
                "--quiet",
                "--depth=1",
                "--no-tags",
                "--no-checkout",
                "--revision=" + e["sha"],
                "https://github.com/" + e["repo"] + ".git",
                str(dest),
            ],
            cwd=dest.parent,
            env=environment(),
            check=True,
            timeout=140,
        )
        if (dest / ".git/HEAD").read_text().strip() != e["sha"]:
            raise ValueError("Different source revision")
        sp.run(["git", "read-tree", "HEAD"], cwd=dest, env=environment(), check=True)
    if (dest / ".git/HEAD").read_text().strip() != e["sha"] or not (dest / ".git/index").is_file():
        raise ValueError("Missing checkout metadata")
    print("Pinned checkout metadata verified")


def rust(check):
    # Cargo fetch only sees these manifests. The compiler runs offline
    # later inside the same network isolation used by the other projects.
    target = TOOLS / "offline-rust"
    src = Q / "projects/J08"
    toolchain = TOOLS / "rust/usr"
    for name in ("Cargo.toml", "tests/rust-integration/Cargo.toml"):
        dest = target / name
        if not check and not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / name, dest)
        if sha(dest.read_bytes()) != read(Q / "sources/J08.json")[name]:
            raise ValueError("Cargo manifest mismatch")
    if not check:
        env = environment()
        env.update(
            PATH=str(toolchain / "bin") + ":/usr/bin:/bin",
            LD_LIBRARY_PATH=str(toolchain / "lib/x86_64-linux-gnu"),
            CARGO_HOME=str(TOOLS / "cargo"),
        )
        sp.run(
            [toolchain / "bin/cargo", "fetch", "--target", "x86_64-unknown-linux-gnu"],
            cwd=target,
            env=env,
            check=True,
            timeout=210,
        )
    if not (toolchain / "bin/rustc").is_file() or not (TOOLS / "cargo/registry").is_dir():
        raise ValueError("Missing unpacked Rust packages or Cargo registry")
    print("Offline Cargo inputs verified")


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--check", action="store_true")
    args.add_argument("--rust", action="store_true")
    opts = args.parse_args()
    packages(opts.check)
    git_metadata(opts.check)
    if opts.rust:
        rust(opts.check)
