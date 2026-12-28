"""Generate compatibility rows from validated real-world benchmark captures."""
import json
import sys
from pathlib import Path

REAL = Path(__file__).resolve().parents[2] / "public" / "real"
sys.path.insert(0, str(REAL))
from analyze import read, render
from sources import JS, PINS, require


def load_verified(folder):
    path = Path(__file__).with_name("verify.json")
    if folder != REAL or not path.is_file():
        return {}
    entries = json.loads(path.read_text(encoding="utf-8"))
    return {(e["project"], e["engine"]): e for e in entries if e.get("status") == "match"}


def rows(folder):
    process = read(folder / "process.jsonl")
    render(process, read(folder / "watch.jsonl"))
    controls = [json.loads(line) for line in (folder / "controls.jsonl").read_text().splitlines()]
    verified = load_verified(folder)
    for project, (_, revision, _) in PINS.items():
        data = [r for r in process if r.get("project") == project]
        meta, = [r for r in data if "manifest" in r]
        probe, = [r for r in data if r.get("engine") == "blood"]
        stages = [r for r in controls if r["project"] == project]
        require([r["stage"] for r in stages] == ["baseline", "failure", "repair"]
                and [r["exit"] for r in stages] == [0, 1, 0]
                and [bool(r["failures"]) for r in stages] == [False, True, False],
                "missing failure or repair")
        base = dict(project=project, revision=revision, tests=meta["passed"],
                    reference="Jest " + meta["packages"]["jest"])
        mode = "Native Jest globals" if project == JS else "Direct JSC without ts-jest"
        if (project, "blood") in verified:
            entry = verified[project, "blood"]
            require((entry["files"], entry["tests"]) == (meta["files"], meta["passed"]),
                    f"verified mismatch for {project}")
            detail = (f"{mode}, {meta['files']} files. All {meta['passed']} exact IDs and outcomes match "
                      f"via --test-ids, 0 skips. Single-file fresh and watch control: "
                      f"{len(stages[1]['failures'])} matching failures, then clean repair.")
        else:
            detail = (f"{mode}, {meta['files']} files. Counts and {probe['filters']} "
                      "title filters agree. No per-run pass IDs. Single-file control: "
                      f"{len(stages[1]['failures'])} matching failures, then clean repair.")
        yield dict(**base, engine="blood", status="match", detail=detail)
        for item in data:
            if "incompatible" in item:
                ref = ("Vitest " + meta["packages"]["vitest"]
                       if item["runner"] == "jsc-vitest" else base["reference"])
                if (project, item["runner"]) in verified:
                    entry = verified[project, item["runner"]]
                    require((entry["files"], entry["tests"]) == (meta["files"], meta["passed"]),
                            f"verified mismatch for {project} {item['runner']}")
                    yield dict(base, engine=item["runner"], status="match", reference=ref,
                               detail=f"Upstream configs/vitest.config.ts (test.isolate: false), "
                                      f"{meta['files']} files. All {meta['passed']} exact IDs and outcomes match "
                                      f"via --test-ids, 0 skips. Single-file control: "
                                      f"{len(stages[1]['failures'])} matching failures, then clean repair.")
                else:
                    yield dict(base, engine=item["runner"], status="blocked", reference=ref,
                               detail=f"Exit {item['exit']}: {item['incompatible']}")


if __name__ == "__main__":
    print(json.dumps(list(rows(Path(sys.argv[1]) if len(sys.argv) > 1 else REAL)), indent=2))
