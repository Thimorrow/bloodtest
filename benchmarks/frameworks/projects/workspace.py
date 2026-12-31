"""Disposable, network-isolated workspaces for the pinned project cohort."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tarfile
import time
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
Q = Path(os.environ["Q"]).resolve()
BWRAP = Path(os.environ.get("BWRAP", Q / "tools/usr/bin/bwrap"))
BIN = Path(os.environ.get("BLOOD_BIN_DIR", ROOT)).resolve()
NODE = Path(shutil.which("node")).resolve()
NPM = Path(shutil.which("npm")).resolve().parents[1]
BUN = Path(
    os.environ.get(
        "BUN_EXE",
        str(Path(os.environ.get("D", "/nonexistent")) / "tools/node_modules/@oven/bun-linux-x64/bin/bun"),
    )
).resolve()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    path.with_suffix(path.suffix + ".tmp").write_text(data)
    path.with_suffix(path.suffix + ".tmp").replace(path)


def cohort():
    frozen = read(HERE / "cohort.json")
    if sha((HERE / "cohort.json").read_bytes()) != (HERE / "cohort.sha256").read_text().split()[0]:
        raise ValueError("The preregistered cohort changed")
    projects = frozen["projects"]
    if len(projects) != 50 or len(set(p["repo"].lower() for p in projects)) != 50:
        raise ValueError("Expected 50 distinct projects")
    for fw, band in frozen["quotas"].items():
        for size, n in band.items():
            if sum(p["fw"] == fw and p["size"] == size for p in projects) != n:
                raise ValueError("Cohort mismatch")
    return projects


def selected(ids):
    rows = [e for e in cohort() if not ids or e["id"] in ids]
    if ids and len(rows) != len(ids):
        raise ValueError("Unknown or repeated identifier in " + " ".join(ids))
    return rows


def check_output(result):
    if result["exit"] != 0:
        raise ValueError(str(result["exit"]) + " " + result["tail"][-480:])


def archive(entry):
    repo = entry["repo"]
    rev = entry["sha"]
    if not re.fullmatch(r"[\w.\-]+/[\w.\-]+", repo) or not re.fullmatch("[a-f0-9]{40}", rev):
        raise ValueError("Invalid source")
    path = Q / "archives" / (repo.lower().replace("/", "--") + ".tgz")
    if not path.exists():
        path.parent.mkdir(exist_ok=True, parents=True)
        url = "https://codeload.github.com/" + repo + "/tar.gz/" + rev
        with urlopen(
            Request(url, headers={"User-Agent": "Bloodtest public release compatibility study"}), timeout=65
        ) as resp:
            data = resp.read(36 * 1024 * 1024)
        if sha(data) != entry["sha256"]:
            raise ValueError("Source digest changed")
        path.write_bytes(data)
    if sha(path.read_bytes()) != entry["sha256"]:
        raise ValueError("Local source digest changed")
    return path


def extract(entry, folder):
    # No git checkout, build output from the host, or user files. Reject every
    # non-regular member except for links wholly within the same archive.
    path = archive(entry)
    if folder.exists() and any(folder.iterdir()):
        raise ValueError("Nonempty destination")
    folder.mkdir(exist_ok=True, parents=True)
    seen = set()
    symlinks = []
    total = 0
    with tarfile.open(path, "r:gz") as tar:
        for record in tar:
            name = record.name.partition("/")[2]
            if not name or record.isdir():
                continue
            local = Path(name)
            if local.is_absolute() or ".." in local.parts or local in seen or ".git" in local.parts:
                raise ValueError("Unexpected member " + name)
            dest = folder / local
            seen.add(local)
            if record.issym():
                target = (dest.parent / record.linkname).resolve()
                if Path(record.linkname).is_absolute() or not target.is_relative_to(folder.resolve()):
                    raise ValueError("External link " + name)
                symlinks.append((dest, record.linkname))
                continue
            if not record.isfile():
                raise ValueError("Non-regular input " + name)
            total += record.size
            if total > 155 * 1024 * 1024 or len(seen) > 16500:
                raise ValueError("Cohort archive limit")
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = tar.extractfile(record).read()
            dest.write_bytes(data)
            if record.mode & 0o111:
                dest.chmod(0o755)
    # A link can redirect the path of another one, so check the real location
    # before each creation and every target once all links exist.
    root = folder.resolve()
    for dest, target in symlinks:
        if not all(p.resolve().is_relative_to(root) for p in (dest.parent, dest.parent / target)):
            raise ValueError("External link " + str(dest.relative_to(folder)))
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() or dest.is_symlink():
            raise ValueError("Duplicate link")
        dest.symlink_to(target)
    for dest, _ in symlinks:
        if not dest.resolve().is_relative_to(root):
            raise ValueError("External link " + str(dest.relative_to(folder)))
    return manifest(folder)


def manifest(root):
    results = {}
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(files + dirs):
            p = Path(folder) / name
            if p.is_symlink():
                results[str(p.relative_to(root))] = "link:" + os.readlink(p)
            elif p.is_file():
                results[str(p.relative_to(root))] = sha(p.read_bytes())
        dirs[:] = [d for d in dirs if d not in ("node_modules", ".git")]
    return results


def changes(root, original):
    diffs = []
    for rel, digest in original.items():
        local = root / rel
        try:
            if not local.parent.resolve().is_relative_to(root.resolve()) or not (
                local.is_symlink() or local.is_file()
            ):
                diffs.append(rel)
                continue
            current = "link:" + os.readlink(local) if local.is_symlink() else sha(local.read_bytes())
            if digest != current:
                diffs.append(rel)
        except OSError:
            diffs.append(rel)
    return diffs


def sandbox(
    project,
    out,
    cmd,
    *,
    online=False,
    native=False,
    env=None,
    tools=(),
    timeout=100,
    log=None,
    dependencies=(),
    bins=None,
    runtime=None,
):
    bins = bins or BIN
    project = project.resolve()
    out = out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    if not project.is_relative_to(Q) or not out.is_relative_to(Q) or not cmd:
        raise ValueError("Invalid work directory")
    if online and str(cmd[0]) not in ("/opt/bin/node", "/opt/bin/bun"):
        raise ValueError("Only dependency setup may use the network")
    if online and "--ignore-scripts" not in cmd and "--mode=skip-build" not in cmd:
        raise ValueError("Dependency installation must skip scripts")
    if not BWRAP.exists():
        raise FileNotFoundError(BWRAP)
    tools26 = Q / "tools/node26/node_modules"
    node26 = project.name == "V12"
    node = tools26 / "node-linux-x64/bin/node" if node26 else NODE
    npm = tools26 / "npm" if node26 else NPM
    bun = BUN
    key = project.name
    release = os.getenv("PROFILE") == "release"
    work = "/work/lint-staged" if not online and release and key == "V14" else "/work"
    if not online:
        pins = Q / "tools/node-pins/node_modules"
        if key in ("V01", "V09", "V15"):
            name = {"V01": "node2015", "V09": "node2010", "V15": "node22"}[key]
            node = pins / name / "bin/node"
        if key == "V16":
            node = tools26 / "node-linux-x64/bin/node"
        if key == "J17":
            node = Q / "tools/pinned-more/node_modules/node18/bin/node"
        if key in ("B13", "B14"):
            bun = Q / "tools/pinned-more/node_modules/@oven/bun-linux-x64/bin/bun"
    if not online and release and key == "J17" and not runtime:
        runtime = "node2414"
    if runtime:
        if online:
            raise ValueError("Runtime override restricted to offline comparisons")
        runtime_dir = Q / "tools/study-pins/node_modules"
        if runtime in ("node2020", "node2222", "node2414"):
            node = runtime_dir / runtime / "bin/node"
        else:
            raise ValueError("Unknown runtime version")
    args = [
        str(BWRAP),
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--cap-drop",
        "ALL",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dir",
        "/tmp/home",
        "--dir",
        "/tmp/runtime",
        "--ro-bind",
        str(node),
        "/opt/bin/node",
        "--ro-bind",
        str(bun),
        "/opt/bin/bun",
        "--ro-bind",
        str(npm),
        "/opt/npm",
        "--symlink",
        "/opt/npm/bin/npm-cli.js",
        "/opt/bin/npm",
        "--symlink",
        "/opt/npm/bin/npx-cli.js",
        "/opt/bin/npx",
        "--symlink",
        "/opt/bin/bun",
        "/opt/bin/bunx",
        "--bind",
        str(project),
        work,
        "--bind",
        str(out),
        "/out",
        "--chdir",
        work,
        "--hostname",
        "project",
    ]
    if not online:
        hosts = Q / "sandbox" / "hosts"
        hosts.parent.mkdir(parents=True, exist_ok=True)
        if not hosts.exists():
            hosts.write_text("127.0.0.1 localhost project\n::1 localhost ip6-localhost\n")
        args += ["--ro-bind", str(hosts), "/etc/hosts", "--ro-bind", "/etc/ssl/certs", "/etc/ssl/certs"]
        for tool in ("bloodtest", "bloodjs"):
            args += ["--ro-bind", str(bins / tool), "/opt/bin/" + tool]
    for original, rel in dependencies:
        if (
            not (
                original.resolve().is_relative_to(Q / "projects")
                or original.resolve().is_relative_to(Q / "staging-retry")
            )
            or original.name != "node_modules"
            or rel.is_absolute()
            or ".." in rel.parts
        ):
            raise ValueError("Unexpected dependency directory")
        # Lanes share one installation. Their writes stay in a discarded layer.
        args += ["--overlay-src", str(original), "--tmp-overlay", work + "/" + str(rel)]
    for real, target in tools:
        args += ["--ro-bind", str(real), target]
    if online:
        args += [
            "--share-net",
            "--ro-bind",
            "/etc/resolv.conf",
            "/etc/resolv.conf",
            "--ro-bind",
            "/etc/ssl/certs",
            "/etc/ssl/certs",
        ]
        cache = Q / "npm"
        cache.mkdir(exist_ok=True, parents=True)
        args += ["--bind", str(cache), "/cache"]
    variables = {
        "HOME": "/tmp/home",
        "LANG": "C.UTF-8",
        "CI": "true",
        "NO_COLOR": "1",
        "TZ": "UTC",
        "XDG_RUNTIME_DIR": "/tmp/runtime",
        "PATH": "" if native else "/opt/bin:/usr/bin",
        "npm_config_audit": "false",
        "npm_config_fund": "false",
        "npm_config_ignore_scripts": "true",
        "npm_config_update_notifier": "false",
        "npm_config_fetch_retries": "1",
        "npm_config_cache": "/cache/npm" if online else "/tmp/npm",
        "BUN_INSTALL_CACHE_DIR": "/cache/bun" if online else "/tmp/bun",
        "npm_config_registry": "https://registry.npmjs.org/",
        "npm_config_offline": "false" if online else "true",
        "BUN_CONFIG_NO_INSTALL": "1",
        "BUN_TELEMETRY_DISABLE": "1",
        "DO_NOT_TRACK": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    if not online:
        if not native:
            variables["PATH"] = "/opt/bin:" + work + "/node_modules/.bin:/usr/bin"
        tools_dir = Q / "tools/packages/node_modules"
        version = {"V03": "pnpm1032", "V05": "pnpm1014", "V07": "pnpm1230", "V16": "pnpm1228"}.get(
            key, "pnpm1032"
        )
        ext = "mjs" if version.startswith("pnpm12") else "cjs"
        yarn = {"V15": "yarn414", "J17": "yarn47"}.get(key, "yarn1")
        args += [
            "--ro-bind",
            str(tools_dir),
            "/packagers",
            "--symlink",
            "/packagers/" + version + "/bin/pnpm." + ext,
            "/opt/bin/pnpm",
            "--symlink",
            "/packagers/" + yarn + "/bin/yarn.js",
            "/opt/bin/yarn",
        ]
        variables.update(
            YARN_ENABLE_NETWORK="false", YARN_ENABLE_TELEMETRY="false", COREPACK_ENABLE_NETWORK="0"
        )
        if key == "J17":
            variables.update(TZ="Europe/Rome", LANG="it_IT.utf8")
        if key == "J08" and not native:
            rust = Q / "tools/rust/usr"
            cache = Q / "rust-build"
            cache.mkdir(parents=True, exist_ok=True)
            # BloodJS hands child processes only PATH, so cargo sets its own
            # variables. Every lane uses the same launcher.
            cargo = Q / "sandbox" / "cargo"
            cargo.write_text(
                "#!/bin/sh\n"
                "export CARGO_HOME=/cargo CARGO_TARGET_DIR=/target CARGO_NET_OFFLINE=true\n"
                "export LD_LIBRARY_PATH=/rust/lib/x86_64-linux-gnu PATH=/rust/bin:$PATH\n"
                'exec /rust/bin/cargo "$@"\n'
            )
            cargo.chmod(0o755)
            args += [
                "--symlink",
                "/usr/bin/gcc",
                "/opt/bin/cc",
                "--ro-bind",
                str(rust),
                "/rust",
                "--ro-bind",
                str(Q / "tools/cargo"),
                "/cargo",
                "--bind",
                str(cache),
                "/target",
                "--ro-bind",
                str(cargo),
                "/opt/bin/cargo",
            ]
    if native:
        variables["BLOODTEST_NO_CACHE"] = "1"
    for k, v in (env or {}).items():
        if online and k in (
            "YARN_ENABLE_SCRIPTS",
            "YARN_ENABLE_TELEMETRY",
            "YARN_ENABLE_PROGRESS_BARS",
            "YARN_CACHE_FOLDER",
            "YARN_ENABLE_GLOBAL_CACHE",
        ):
            variables[k] = v
            continue
        if k not in ("TZ", "NODE_ENV", "NODE_OPTIONS", "BABEL_ENV", "LC_ALL", "LANG", "STRICT_MODE", "BLOODTEST_NO_CACHE"):
            raise ValueError("Unknown runner setting " + k)
        variables[k] = v
    for k, v in variables.items():
        args += ["--setenv", k, v]
    if log is None:
        log = out / "console.log"
    log.parent.mkdir(exist_ok=True, parents=True)
    start = time.monotonic()
    with log.open("wb") as stdout:
        run = sp.Popen(
            [*args, "--", *cmd],
            stdin=sp.DEVNULL,
            stdout=stdout,
            stderr=sp.STDOUT,
            start_new_session=True,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        )
        try:
            exitcode = run.wait(timeout=timeout)
        except sp.TimeoutExpired:
            run.kill()
            run.wait()
            exitcode = 124
    with log.open("rb") as f:
        f.seek(max(0, log.stat().st_size - 1700))
        tail = f.read(1700).decode("utf-8", "replace")
    return {"cmd": cmd, "exit": exitcode, "seconds": round(time.monotonic() - start, 2), "tail": tail}
