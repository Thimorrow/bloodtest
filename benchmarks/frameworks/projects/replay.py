"""Replay selected lanes without rerunning or overwriting a reference.

Useful for a previous build lacking project IDs or for testing a later
interpreter with the same package installations. Never pool successes.
"""

import argparse
from pathlib import Path
import os
from measure_projects import lane, verdict
from workspace import Q, read, selected, sha, write


def rerun(opts, entry):
    root = Q / "measure" / opts.reference
    out = Q / "measure" / opts.stage / entry["id"]
    src = root / entry["id"]
    if not (src / "verdict.json").is_file():
        raise ValueError("Reference is incomplete for " + entry["id"])
    blocked = read(src / "verdict.json")
    if "blocked" in blocked:
        write(out / "verdict.json", blocked)
        print(entry["id"], "blocked by", blocked["blocked"], flush=True)
        return blocked
    upstream = read(src / "upstream/result.json")
    ref = read(src / "reference/result.json")
    if opts.native_only:
        plain = read(src / "plain/result.json")
        detail = read(src / "diagnostic/result.json")
    else:
        plain = lane(entry, "plain", out, opts.bin, timeout=opts.timeout)
        detail = lane(
            entry,
            "diagnostic",
            out,
            opts.replay or opts.bin,
            engine=plain.get("engine"),
            timeout=opts.timeout,
        )
    native = lane(entry, "native", out, opts.bin, timeout=opts.timeout)
    result = {"id": entry["id"], **verdict(ref, plain, detail, native, upstream)}
    write(out / "verdict.json", result)
    print(entry["id"], result["engine"], result["normal"], result["native"], native.get("counts"), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage")
    parser.add_argument("--reference", required=True)
    parser.add_argument("--bin", type=Path, required=True)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--native-only", action="store_true")
    parser.add_argument("--only", nargs="+")
    opts = parser.parse_args()
    if not opts.stage.isidentifier() or opts.stage == opts.reference:
        raise ValueError("Choose a new stage name")
    root = Q / "measure" / opts.reference
    dest = Q / "measure" / opts.stage
    state = read(root / "binaries.json")
    if state["profile"] != os.getenv("PROFILE", "setup") or state["prepared"] != (
        os.getenv("PREPARED") == "1"
    ):
        raise ValueError("The preparation profile must be identical")
    opts.timeout = state["timeout"]

    def digest(path):
        return sha((path / "bloodtest").read_bytes())

    label = dict(state, reference=opts.reference, native=digest(opts.bin), nativeOnly=opts.native_only)
    if not opts.native_only:
        label.update(plain=digest(opts.bin), diagnostic=digest(opts.replay or opts.bin))
    if (dest / "binaries.json").is_file():
        if read(dest / "binaries.json") != label:
            raise ValueError("Different build or stage settings")
    else:
        write(dest / "binaries.json", label)
    entries = selected(opts.only)
    results = [rerun(opts, e) for e in entries]
    if len(results) == 50:
        write(dest / "results.json", results)
    print(
        "compared",
        len(results),
        "green",
        sum(x["normal"] for x in results),
        "native",
        sum(x["native"] for x in results),
    )


if __name__ == "__main__":
    main()
