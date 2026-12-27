"""Generate compatibility rows from validated real-world benchmark captures."""
import json
import sys
from pathlib import Path

REAL = Path(__file__).resolve().parents[2] / "public" / "real"
sys.path.insert(0, str(REAL))
from analyze import read, render
from sources import JS, PINS, require


def rows(folder):
    process = read(folder / "process.jsonl")
    render(process, read(folder / "watch.jsonl"))
    controls = [json.loads(line) for line in (folder / "controls.jsonl").read_text().splitlines()]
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
        yield dict(**base, engine="blood", status="match",
                   detail=f"{mode}, {meta['files']} files. Counts and {probe['filters']} "
                          "title filters agree. No per-run pass IDs. Single-file control: "
                          f"{len(stages[1]['failures'])} matching failures, then clean repair.")
        for item in data:
            if "incompatible" in item:
                yield dict(base, engine=item["runner"], status="blocked",
                           reference=("Vitest " + meta["packages"]["vitest"]
                                      if item["runner"] == "jsc-vitest" else base["reference"]),
                           detail=f"Exit {item['exit']}: {item['incompatible']}")


if __name__ == "__main__":
    print(json.dumps(list(rows(Path(sys.argv[1]) if len(sys.argv) > 1 else REAL)), indent=2))
