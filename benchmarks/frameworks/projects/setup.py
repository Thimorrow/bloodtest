"""Install declared dependencies without running project or package scripts."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import shutil
from measure_projects import deps
from workspace import Q, read, write, changes, extract, sandbox, selected, sha

PACKAGERS = Q / "tools/packages/node_modules"


def strategies(e):
    locks = e["locks"]
    mgr = e["manager"].split("+")[0]
    node = "/opt/bin/node"
    common = ["--ignore-scripts", "--no-fund", "--no-audit", "--fetch-retries=1", "--fetch-timeout=24000"]
    if "bun.lock" in locks or "bun.lockb" in locks:
        yield (
            "bun-frozen",
            [
                "/opt/bin/bun",
                "install",
                "--ignore-scripts",
                "--frozen-lockfile",
                "--no-progress",
                "--concurrent-scripts",
                "1",
            ],
            {},
        )
    if "pnpm-lock.yaml" in locks or mgr.startswith("pnpm@"):
        version = {"pnpm@10.14.0": "1014", "pnpm@12.30.1": "1230", "pnpm@12.28.0": "1228"}.get(mgr, "1032")
        use = "/packagers/pnpm" + version + "/bin/pnpm." + ("mjs" if version.startswith("12") else "cjs")
        args = [
            node,
            use,
            "install",
            "--ignore-scripts",
            "--ignore-pnpmfile",
            "--store-dir=/cache/pnpm",
            "--reporter=append-only",
        ]
        if locks:
            args.append("--frozen-lockfile")
        else:
            args.append("--no-frozen-lockfile")
        yield "pnpm-" + version, args, {}
    if "yarn.lock" in locks:
        if mgr.startswith("yarn@4"):
            name = "yarn414" if mgr == "yarn@4.14.1" else "yarn47"
            yield (
                name,
                [node, "/packagers/" + name + "/bin/yarn.js", "install", "--mode=skip-build", "--immutable"],
                {
                    "YARN_ENABLE_SCRIPTS": "false",
                    "YARN_ENABLE_TELEMETRY": "0",
                    "YARN_ENABLE_PROGRESS_BARS": "0",
                    "YARN_CACHE_FOLDER": "/cache/yarn4",
                    "YARN_ENABLE_GLOBAL_CACHE": "false",
                },
            )
        else:
            yield (
                "yarn1",
                [
                    node,
                    "/packagers/yarn1/bin/yarn.js",
                    "install",
                    "--ignore-scripts",
                    "--non-interactive",
                    "--frozen-lockfile",
                    "--cache-folder",
                    "/cache/yarn1",
                    "--registry",
                    "https://registry.npmjs.org",
                ],
                {},
            )
    if "package-lock.json" in locks:
        yield "npm-ci", [node, "/opt/npm/bin/npm-cli.js", "ci", *common], {}
    # Always disclose an unlocked resolution. Tests still use exactly the same installation.
    yield "npm-install", [node, "/opt/npm/bin/npm-cli.js", "install", "--package-lock=false", *common], {}
    yield (
        "npm-legacy",
        [node, "/opt/npm/bin/npm-cli.js", "install", "--package-lock=false", "--legacy-peer-deps", *common],
        {},
    )


def setup_one(e, again=False):
    key = e["id"]
    src = Q / "projects" / key
    log = Q / "setup" / key
    log.mkdir(exist_ok=True, parents=True)
    state = log / "state.json"
    if state.exists() and (read(state)["ok"] or not again):
        return read(state)
    master = Q / "sources" / (key + ".json")
    if not master.exists():
        write(master, extract(e, src))
    before = read(master)
    if changes(src, before):
        raise RuntimeError("Source changed before installation " + key)
    attempts = []
    for label, cmd, env in strategies(e):
        record = log / (label + ".json")
        if record.exists():
            run = read(record)
            if "moving" in run:
                # Interrupted between the moves. Discard them and install again.
                for rel in run["moving"]:
                    if (src / rel).is_dir():
                        shutil.rmtree(src / rel)
            else:
                attempts.append(run)
                if run["exit"] == 0 and (src / "node_modules").is_dir():
                    break
                if not again:
                    continue
        if shutil.disk_usage(Q).free < 5 * 1024**3:
            raise RuntimeError("Insufficient free space")
        # A fresh install area contains manifests and lockfiles, never user
        # configuration, auth tokens, test data or arbitrary install hooks.
        folder = Q / "staging" / key
        if folder.is_dir():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        allowed = {
            "package.json",
            "bun.lock",
            "bun.lockb",
            "package-lock.json",
            "yarn.lock",
            "pnpm-lock.yaml",
            "pnpm-workspace.yaml",
            ".yarnrc.yml",
            "bunfig.toml",
        }
        for rel in before:
            workspace = e["workspaces"] or "pnpm-workspace.yaml" in before
            package = workspace and rel.endswith("/package.json")
            patch = rel.startswith("patches/") and rel.endswith(".patch") and "pnpm-workspace.yaml" in before
            if rel not in allowed and not package and not patch:
                continue
            if (src / rel).is_symlink():
                raise RuntimeError("unexpected setup symlink")
            target = folder / rel
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(src / rel, target)
        if (folder / ".yarnrc.yml").is_file():
            conf = (folder / ".yarnrc.yml").read_text()
            if any(k in conf for k in ("plugins:", "npmAuthToken:", "npmAuthIdent:")):
                raise ValueError("custom Yarn setup")
            if "yarnPath:" in conf:
                rel = ".yarn/releases/yarn-4.14.1.cjs"
                if "yarnPath: " + rel not in conf or sha((src / rel).read_bytes()) != sha(
                    (PACKAGERS / "yarn414/bin/yarn.js").read_bytes()
                ):
                    raise ValueError("unverified Yarn binary")
                (folder / rel).parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(PACKAGERS / "yarn414/bin/yarn.js", folder / rel)
        result = sandbox(
            folder,
            log,
            cmd,
            online=True,
            env=env,
            tools=[(PACKAGERS, "/packagers")],
            timeout=185,
            log=log / (label + ".log"),
        )
        result["manager"] = label
        if result["exit"] == 0 and e["fw"] != "bun":
            runner = folder / "node_modules" / e["fw"] / "package.json"
            if not runner.is_file():
                result.update(exit=125, tail="No project-local " + e["fw"] + " package installed")
            else:
                result["version"] = read(runner)["version"]
        if result["exit"] == 0 and not (folder / "node_modules").is_dir() and e["deps"] > 0:
            result.update(exit=125, tail="Missing node_modules")
        attempts.append(result)
        if result["exit"] != 0:
            write(record, result)
            continue
        moves = list(deps(folder))
        for _, rel in moves:
            if (src / rel).exists():
                raise RuntimeError("Refusing to overwrite " + str(src / rel))
        write(record, {**result, "moving": [str(rel) for _, rel in moves]})
        for installed, rel in moves:
            (src / rel).parent.mkdir(exist_ok=True, parents=True)
            installed.rename(src / rel)
        write(record, result)
        break
    if changes(src, before):
        raise RuntimeError("Source changed during installation " + key)
    ok = attempts[-1]["exit"] == 0
    data = {
        "id": key,
        "ok": ok,
        "attempts": attempts,
        "manager": attempts[-1]["manager"],
        "version": "1.5.0" if e["fw"] == "bun" else attempts[-1].get("version", ""),
        "locked": ok and bool(e["locks"]) and attempts[-1]["manager"] not in ("npm-install", "npm-legacy"),
    }
    write(state, data)
    return data


def prepare(e, again):
    try:
        row = setup_one(e, again)
        print(row["id"], "ready" if row["ok"] else "blocked", row["manager"], row["version"], flush=True)
        return row
    except Exception as exc:
        print(e["id"], "error", str(exc)[:155], flush=True)
        row = {
            "id": e["id"],
            "ok": False,
            "error": str(exc)[:200],
            "attempts": [],
            "manager": "",
            "version": "",
            "locked": False,
        }
        write(Q / "setup" / e["id"] / "state.json", row)
        return row


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--jobs", type=int, default=3)
    args.add_argument("--retry", action="store_true")
    args.add_argument("ids", nargs="*")
    opts = args.parse_args()
    rows = selected(opts.ids)
    with ThreadPoolExecutor(opts.jobs) as pool:
        data = list(pool.map(lambda e: prepare(e, opts.retry), rows))
    print(sum(x["ok"] for x in data), "/", len(rows), "ready")
    raise SystemExit(any("error" in x for x in data))
