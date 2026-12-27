"""One serial execution lane. Raw JSONL goes to stdout only after verification."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil

from identity import bun_ids, filtered, load, report_ids
from sources import BUILD, HERE, JS, PINS, ROOT, require, verify

sys.path.insert(0, str(HERE.parent))
from measure import deadline, reap, stop
from run import host, versions
from runners import MODULES, RUNNERS

RUNS = 20


def setup(folder):
    folder.mkdir(exist_ok=True)
    return dict(PATH=os.environ["PATH"], HOME=str(folder), TMPDIR=str(folder),
                XDG_CACHE_HOME=str(folder), TZ="UTC", NO_COLOR="1", NODE_ENV="test",
                BUN_RUNTIME_TRANSPILER_CACHE_PATH=str(folder / "bun"))


def runners(project):
    if project == JS:
        return ["jsc", "standalone", "bun", "jest", "vitest"]
    return ["jsc-direct", "bun", "jest", "vitest-shared"]


def command(project, runner, folder, ids, watch=False):
    if runner.startswith("jsc"):
        args = [ROOT / "bloodtest", "--native", "--serial", "--json"]
        if project == JS:
            args += ["--framework", "jest"]
    elif runner == "standalone":
        require(not watch, "no standalone watcher")
        args = [ROOT / "bloodjs", "--test", "--serial", "--json"]
    elif runner == "bun":
        args = ["bun", "test", "--isolate", "--max-concurrency=1"]
    elif runner == "jest":
        args = ["node", "node_modules/jest/bin/jest.js", "--runInBand", "--json",
                "--outputFile", folder / "result.json", "--cacheDirectory", folder / "jest",
                "--runTestsByPath"]
        if project == "zod":
            args += ["--config", "configs/ts-jest.config.json"]
    else:
        cli = MODULES / "vitest/vitest.mjs" if project == JS else "node_modules/vitest/vitest.mjs"
        args = ["node", cli, "watch" if watch else "run", "--reporter=json",
                "--outputFile", folder / "result.json"]
        if project == JS:
            args += ["--globals", "--maxWorkers=1", "--no-file-parallelism"]
        else:
            args += ["--single-thread", "--config", "configs/vitest.config.ts"]
    if watch and not runner.startswith("vitest"):
        args.append("--watchAll" if runner == "jest" else "--watch")
    return args + sorted(ids)


def check(project, runner, folder, ids, output, mode):
    if runner == "bun":
        require(bun_ids(output) == ids, "Bun IDs")
    elif runner == "jest" or runner.startswith("vitest"):
        report = folder / "result.json"
        data = json.loads(report.read_bytes())
        report.unlink()
        require(report_ids(project, data) == ids, "reporter IDs")
    else:
        data = json.loads(output)
        engine = "bloodjs" if runner == "standalone" else "blood"
        count = sum(map(len, ids.values()))
        require((data["engine"], data["files"], data["passed"], data["failed"], data["skipped"])
                == (engine, len(ids), count, 0, 0) and not data["errors"], "native counts")
        if engine == "blood" and mode in ("cold", "warm"):
            require((data["compiled"] > 0) == (mode == "cold"), "unexpected compilation")
            return {"compiled": data["compiled"]}
    return {}


class Tree:
    def __init__(self, pid):
        self.done = threading.Event()
        self.peak = self.scans = 0
        self.thread = threading.Thread(target=self.sample, args=(pid,), daemon=True)
        self.thread.start()

    def sample(self, pid):
        try:
            root = psutil.Process(pid)
            while not self.done.is_set():
                total = root.memory_info().rss
                for child in root.children(recursive=True):
                    try:
                        total += child.memory_info().rss
                    except psutil.NoSuchProcess:
                        pass
                self.peak = max(self.peak, total)
                self.scans += 1
                self.done.wait(0.015)
        except psutil.NoSuchProcess:
            pass

    def close(self):
        self.done.set()
        self.thread.join()
        return dict(tree_rss=self.peak or None, scans=self.scans)


def start(project, runner, folder, ids, watch=False):
    args = command(project, runner, folder, ids, watch)
    env = setup(folder)
    t = time.perf_counter_ns()
    proc = subprocess.Popen(args, cwd=BUILD / project, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    return proc, t, Tree(proc.pid)


def once(project, runner, folder, ids, mode):
    proc, t, tree = start(project, runner, folder, ids)
    try:
        with deadline(120):
            output = proc.stdout.read()
            rss = reap(proc)
            wall = time.perf_counter_ns() - t
    finally:
        if proc.returncode is None:
            stop(proc)
        memory = tree.close()
        proc.stdout.close()
    require(proc.returncode == 0, f"{runner} exited {proc.returncode}")
    extra = check(project, runner, folder, ids, output.decode(), mode)
    return dict(wall_ns=wall, rss=rss, **memory, **extra)


def clear_vite(project):
    for name in (".vite", ".vitest-cache", ".vitest"):
        path = BUILD / project / "node_modules" / name
        if path.exists():
            shutil.rmtree(path)


def emit(**row):
    print(json.dumps(row, separators=(",", ":")), flush=True)


def inventory(project):
    verify(project)
    ids = load(project)
    packages = ["jest", "@babel/preset-env"] if project == JS else ["jest", "ts-jest", "typescript", "vitest"]
    tools = {name: json.loads((BUILD / project / "node_modules" / name / "package.json").read_text())["version"]
             for name in packages}
    if project == JS:
        tools["vitest"] = "5.1.2"
    expected = ({"jest": "30.2.0", "@babel/preset-env": "7.29.0", "vitest": "5.1.2"}
                if project == JS else {"jest": "29.7.0", "ts-jest": "29.1.2",
                                       "typescript": "4.5.5", "vitest": "0.32.4"})
    require(tools == expected, "runner pins differ")
    return dict(project=project, packages=tools, archive=PINS[project][2],
                manifest=hashlib.sha256((HERE / (project + ".json")).read_bytes()).hexdigest(),
                files=len(ids), passed=sum(map(len, ids.values())), failed=0, skipped=0)


def preflight(project):
    ids = load(project)
    with tempfile.TemporaryDirectory() as tmp:
        env = setup(Path(tmp))
        for engine in (["blood", "bloodjs"] if project == JS else ["blood"]):
            checks = filtered(project, ids, engine, env)
            emit(project=project, engine=engine, filters=checks)
        if project == "zod":
            for label, args, reason in [
                ("jsc-jest", ["bloodtest", "--native", "--framework", "jest"], "Jest transform"),
                ("jsc-vitest", ["bloodtest", "--native", "--config", "configs/vitest.config.ts"], "isolate: false"),
                ("standalone", ["bloodjs", "--test"], "Expected a named export declaration"),
            ]:
                p = subprocess.run([ROOT / args[0], *args[1:], "--serial", "--json", *ids],
                                   cwd=BUILD / project, env=env, capture_output=True, timeout=60)
                data = json.loads(p.stdout)
                require(p.returncode == 1 and reason in data["errors"][0], "unexpected compatibility result")
                emit(project=project, runner=label, incompatible=reason, exit=p.returncode,
                     files=data["files"], passed=data["passed"], failed=data["failed"], skipped=data["skipped"])


def measure(project):
    ids = load(project)
    names = runners(project)
    with tempfile.TemporaryDirectory() as tmp:
        for mode in ("cold", "warm"):
            if mode == "warm":
                clear_vite(project)
                for name in names:
                    once(project, name, Path(tmp) / name, ids, "prime")
            for i in range(RUNS):
                print(project, mode, i + 1, file=sys.stderr, flush=True)
                # Rotate positions, reversing direction after each cycle.
                order = names if (i // len(names)) % 2 == 0 else names[::-1]
                pos = i % len(names)
                for name in order[pos:] + order[:pos]:
                    if mode == "cold":
                        if name.startswith("vitest"):
                            clear_vite(project)
                        with tempfile.TemporaryDirectory() as cold:
                            result = once(project, name, Path(cold), ids, mode)
                    else:
                        result = once(project, name, Path(tmp) / name, ids, mode)
                    emit(project=project, mode=mode, round=i + 1, runner=name, **result)
    verify(project)


def metadata():
    tools = versions(RUNNERS)
    build = json.loads((BUILD / "build.json").read_text())
    require(build["revision"] == tools["base"], "rebuild for current HEAD")
    for name in ("jsc", "standalone"):
        require(tools[name]["sha256"] == build[name], "binary differs from clean build")
    tools["real_harness_sha256"] = hashlib.sha256(b"".join(
        p.name.encode() + p.read_bytes() for p in sorted(HERE.glob("*.py")))).hexdigest()
    require(psutil.__version__ == "7.2.2", "psutil version")
    emit(host=host(), tools=tools, psutil=psutil.__version__, repetitions=RUNS)


if __name__ == "__main__":
    metadata()
    for project in PINS:
        emit(**inventory(project))
        preflight(project)
        measure(project)
