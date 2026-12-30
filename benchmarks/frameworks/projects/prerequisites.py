"""Build documented local prerequisites without modifying tracked inputs."""

from concurrent.futures import ThreadPoolExecutor
import argparse
import shutil

from measure_projects import fresh
from workspace import Q, cohort, sandbox, changes, manifest, write, read

BUILD = {
    "V02": [["bun", "run", "build"]],
    "V03": [["pnpm", "build"]],
    "V08": [["bun", "run", "bundle"]],
    "V11": [["npm", "run", "build"]],
    "V13": [["npm", "run", "build"]],
    "V15": [["yarn", "release:build"]],
    "J04": [["yarn", "build"]],
    "J10": [["yarn", "build"]],
    "J08": [["cargo", "build", "--offline", "--manifest-path", "tests/rust-integration/Cargo.toml"]],
    "B16": [["npm", "run", "build"]],
}


def prepare(e, commands, target):
    key = e["id"]
    log = Q / "prepare" / key / target
    log.mkdir(exist_ok=True, parents=True)
    state = log / "state.json"
    if state.exists():
        return read(state)
    if (log / "active").is_file():
        raise RuntimeError("already started " + key)
    (log / "active").touch(exist_ok=False)
    with fresh(e) as (folder, source, dependencies):
        steps = []
        for i, cmd in enumerate(commands):
            r = sandbox(folder, log, cmd, dependencies=dependencies, log=log / f"step-{i}.log", timeout=290)
            steps.append(r)
            if r["exit"] != 0:
                break
        diff = changes(folder, source)
        generated = manifest(folder)
        extra = sorted(set(generated) - source.keys())
        artifacts = {}
        dest = Q / "generated" / key / target
        if not diff and steps[-1]["exit"] == 0:
            for name in extra:
                f = folder / name
                if (
                    f.is_symlink()
                    or "node_modules" in f.relative_to(folder).parts
                    or name.startswith((".git/", ".cache/", "coverage/", ".yarn/"))
                ):
                    continue
                if not f.is_file():
                    continue
                if name.endswith((".snap", ".snapshot")) or "__snapshots__/" in name:
                    raise ValueError("unexpected snapshot " + name)
                dst = dest / name
                dst.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(f, dst)
                dst.chmod(f.stat().st_mode & 0o777)
                artifacts[name] = generated[name]
        result = {
            "id": key,
            "steps": steps,
            "changed": diff,
            "generated": artifacts,
            "ok": not diff and steps[-1]["exit"] == 0,
        }
        write(state, result)
        print(key, steps[-1]["exit"], len(artifacts), "files, changed", diff[:5], flush=True)
        return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--name", default="build")
    p.add_argument("ids", nargs="*")
    opts = p.parse_args()
    with ThreadPoolExecutor(opts.jobs) as pool:
        out = list(
            pool.map(
                lambda e: prepare(
                    e, BUILD[e["id"]], "rust" if e["id"] == "J08" and opts.name == "build" else opts.name
                ),
                [e for e in cohort() if e["id"] in BUILD and (not opts.ids or e["id"] in opts.ids)],
            )
        )
    print(sum(a["ok"] for a in out), "/", len(out), "completed")
