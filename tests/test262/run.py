"""Offline Test262 sample and differential regression gate for standalone BloodJS."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

if __package__:
    from .probes import scripts
else:
    from probes import scripts

ROOT = Path(__file__).resolve().parent
BASELINE = ROOT / "baseline.json"
CORPUS = ROOT / "corpus.json"
DONE = 'console.log("completed");'
ASYNC_COMPLETE = "Test262:AsyncTestComplete"
ASYNC_FAILURE = "Test262:AsyncTestFailure:"
ASYNC_OUTPUT = "Test262 print: "
REJECTED_RECEIVER = ("test/language/expressions/optional-chaining/"
                     "member-expression-async-identifier.js")
ASYNC_PRINT = (
    'Object.defineProperty(globalThis, "print", {configurable: true, writable: true, '
    f'value: function(value) {{ console.log("{ASYNC_OUTPUT}" + JSON.stringify(String(value))); }}}});'
)


def skip_reason(case, includes=(), *, script_hosts=False):
    flags = set(case["flags"])
    blocking = flags & {"CanBlockIsTrue", "CanBlockIsFalse"}
    if script_hosts and len(blocking) == 1:
        flags -= blocking
    if flags - {"onlyStrict", "noStrict", "generated", "async"}:
        return "flags"
    if "async" in flags and (case.get("negative") or "doneprintHandle.js" not in includes):
        return "flags"
    if any(name not in includes for name in case["includes"]):
        return "includes"
    source = case["source"]
    if script_hosts:
        # atomicsHelper extends the agent in JavaScript. Those methods
        # only exist if the case actually loads the upstream helper.
        if "atomicsHelper.js" in case["includes"]:
            source = re.sub(r"\$262\.agent\.(?:getReportAsync|safeBroadcast(?:Async)?|waitUntil|timeouts|"
                            r"tryYield|trySleep|setTimeout)\b", "", source)
        # Leave unknown host hooks as explicit skips.
        source = re.sub(r"\$262\.agent\.(?:start|broadcast|getReport|receiveBroadcast|report|leaving|sleep|monotonicNow)\b", "", source)
        source = re.sub(r"\$262\.agent\b(?!\s*\.)", "", source)
        source = re.sub(r"\$262\.(?:createRealm|evalScript|global|IsHTMLDDA|detachArrayBuffer)\b", "", source)
    if "$262" in source:
        return "host API"
    return None


def variants(case):
    if "onlyStrict" not in case["flags"]:
        yield "sloppy", ""
    if "noStrict" not in case["flags"]:
        yield "strict", '"use strict";\n'


def command(args, **kwargs):
    return subprocess.run(args, text=True, encoding="utf8", capture_output=True,
                          timeout=5, **kwargs)


def oracle(source, harness, *, is_async=False, fixtures=None, script_host=False):
    args = ["node"]
    if fixtures:
        args.append("--experimental-vm-modules")
    proc = command([*args, ROOT / "oracle.cjs"],
                   input=json.dumps(dict(source=source, harness=harness, isAsync=is_async,
                                         fixtures=fixtures, scriptHost=script_host)))
    proc.check_returncode()
    return json.loads(proc.stdout)


def async_failure(signals):
    if not signals:
        return "missing $DONE"
    if len(signals) != 1:
        return f"expected one $DONE, got {len(signals)}"
    if signals[0] == ASYNC_COMPLETE:
        return None
    if signals[0].startswith(ASYNC_FAILURE):
        return signals[0][len(ASYNC_FAILURE):]
    return f"invalid async completion {signals[0]!r}"


def classify(proc, negative, checking, expected, *, is_async=False):
    error = proc.stderr.strip()
    if proc.returncode not in (0, 1):
        return "error", f"exit {proc.returncode}"
    if proc.returncode == 1:
        if not error.startswith("bloodjs:"):
            return "error", "unexpected CLI diagnostic"
        reason = re.sub(r"^bloodjs: (?:(?:.*/)?case\.js:\d+: |line \d+: )?", "", error)
        if re.search(r"^Unsupported | (is|are) unsupported$|^Expected a supported "
                     r"|^Invalid or unsupported | is only supported ", reason):
            return "unsupported", reason
        if checking and negative and negative["phase"] == "parse":
            # Unsupported grammar alone does not establish a SyntaxError.
            if not reason.startswith("SyntaxError:"):
                return "unsupported", "untyped rejection: " + reason
            if negative["type"] == "SyntaxError":
                return "pass", ""
        if not checking and negative and negative["phase"] == "runtime":
            if reason.startswith(negative["type"] + ":"):
                return "pass", ""
        return "fail", reason
    if checking:
        if negative and negative["phase"] == "parse":
            return "fail", "accepted invalid syntax"
        return None
    if negative:
        return "fail", "missing " + negative["type"]
    if is_async:
        signals = []
        for line in proc.stdout.split("\n"):
            if line.startswith(ASYNC_OUTPUT):
                try:
                    value = json.loads(line[len(ASYNC_OUTPUT):])
                except json.JSONDecodeError:
                    return "fail", f"invalid async output {line!r}"
                if not isinstance(value, str):
                    return "fail", f"invalid async output {line!r}"
                signals.append(value)
        failure = async_failure(signals)
        return ("fail", failure) if failure is not None else ("pass", "")
    if proc.stdout != expected:
        return "fail", f"expected {expected!r}, got {proc.stdout!r}"
    return "pass", ""


def stage_fixtures(directory, path, fixtures):
    siblings = fixtures.get(path.rpartition("/")[0], {})
    for filename, raw in siblings.items():
        if (not filename.endswith(("_FIXTURE.js", "_FIXTURE.json"))
                or "/" in filename or "\\" in filename):
            raise ValueError(f"Invalid sibling fixture name: {filename}")
        with (directory / filename).open("xb") as out:
            out.write(raw)
    return {name: raw.decode() for name, raw in siblings.items() if name.endswith(".js")}


def runtime_negative(command_line, directory, harness, kind, large, can_block):
    (directory / "harness.js").write_text("\n".join(harness) + "\n", encoding="utf8")
    option = "--test262-script" if can_block else "--test262-script-nonblocking"
    args = [*command_line, option]
    if large:
        args.append("--large")
    proc = command([*args, "--runtime-error", "harness.js", "case.js"], cwd=directory)
    if proc.returncode not in (0, 1) or proc.stderr:
        return "error", f"runtime protocol exit {proc.returncode}: {proc.stderr.strip()}"
    try:
        row = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return "error", "invalid runtime protocol"
    if not isinstance(row, dict) or row.get("ok") is not (proc.returncode == 0):
        return "error", "inconsistent runtime protocol"
    if row.get("phase") != "runtime":
        return "fail", f"{row.get('phase')}: {row.get('reason')}"
    if row["ok"]:
        return "fail", "missing " + kind
    if row.get("exception") != kind:
        return "fail", f"expected {kind}, got {row.get('exception') or 'unclassified'}: {row.get('reason')}"
    return "pass", ""


def candidate(binary, directory, source, negative, expected, *, is_async=False,
              large=False, script_host=False, can_block=True, runtime_harness=None, experimental=False):
    args = [binary, "--experimental"] if experimental else [binary]
    (directory / "case.js").write_text(source, encoding="utf8")
    if negative and negative["phase"] == "runtime" and runtime_harness is not None:
        return runtime_negative(args, directory, runtime_harness, negative["type"], large, can_block)
    if negative:
        check = "--check-script" if negative["phase"] == "parse" else "--check"
        result = classify(command([*args, check, "case.js"], cwd=directory),
                          negative, True, expected)
        if result:
            return result
    if not can_block:
        args.append("--test262-script-nonblocking")
    elif script_host:
        args.append("--test262-script")
    if large:
        args.append("--large")
    return classify(command([*args, "case.js"], cwd=directory), negative, False, expected,
                    is_async=is_async)


# Capture the intrinsic before the test can replace it. Transferring to an
# empty buffer detaches the original, including every existing view of it.
DETACH_HOST = """
var $262 = (function (proto) {
    if (typeof proto.transfer !== "function") throw new Error("Missing host buffer transfer");
    const transfer = Function.prototype.call.bind(proto.transfer);
    const detached = Function.prototype.call.bind(Object.getOwnPropertyDescriptor(proto, "detached").get);
    // Check the host before an assertion can mistake a missing operation
    // for the TypeError expected from using a genuinely detached buffer.
    const probe = new ArrayBuffer(1);
    transfer(probe, 0);
    if (!detached(probe)) throw new Error("Host buffer transfer did not detach");
    return { detachArrayBuffer(buffer) {
        if (!detached(buffer)) transfer(buffer, 0);
        return null;
    } };
})(ArrayBuffer.prototype);
"""


def script_cases(data, *, script_hosts=False):
    includes = data["includes"]
    for path, case in data["cases"].items():
        if script_hosts and case["flags"] == ["raw"] and not case["includes"]:
            # Raw scripts run exactly once, with no prefix or completion code.
            body = case["source"]
            yield (path + "#raw", case["area"], None, body, [], body, False, case["negative"])
            continue
        skip = skip_reason(case, includes, script_hosts=script_hosts)
        is_async = "async" in case["flags"]
        harness = list(data["harness"])
        if not skip:
            if script_hosts and not is_async:
                harness.insert(0, 'Object.defineProperty(globalThis, "print", {configurable: true, '
                               'writable: true, value: function print(value) { console.log(String(value)); }});')
            if is_async and "doneprintHandle.js" not in case["includes"]:
                harness.append(includes["doneprintHandle.js"])
            # The native host already supplies detachment. Replacing the
            # whole host would also erase createRealm, global and evalScript.
            if "detachArrayBuffer.js" in case["includes"] and not (script_hosts and "$262" in case["source"]):
                harness.append(DETACH_HOST)
            harness.extend(includes[name] for name in case["includes"])
        helper = "\n".join(harness) + "\n"
        if is_async:
            helper = ASYNC_PRINT + "\n" + helper
        for mode, directive in variants(case):
            negative = case["negative"]
            body = case["source"]
            target = directive + ("" if negative else helper) + body
            if not negative and not is_async:
                target += "\n;" + DONE
            yield (path + "#" + mode, case["area"], skip, directive + body,
                   harness, target, is_async, negative)


def cases(data):
    yield from script_cases(data)
    for name, area, script in scripts():
        yield name, area, None, script, [], script, False, None


def evaluate(binary, directory, item, *, fixtures=None, large=False, script_hosts=False, can_block=True, experimental=False):
    name, area, skip, source, harness, target, is_async, negative = item
    if skip:
        return "skip", skip
    host = script_hosts and "$262" in source and not name.endswith("#raw")
    if not can_block:
        return "unsupported", "The Node reference agent can block"
    if host and "$262.agent" in source:
        return "unsupported", "The Node reference harness does not implement Test262 agents"
    if host and "$262.IsHTMLDDA" in source:
        return "unsupported", "Node has no IsHTMLDDA host object"
    try:
        ref = oracle(source, harness, is_async=is_async, fixtures=fixtures, script_host=host)
    except subprocess.CalledProcessError as exc:
        # This specific test reads a property on Promise.reject(undefined)
        # without handling the rejection. Node exits 1 after successful $DONE.
        if (is_async and name.rsplit("#", 1)[0] == REJECTED_RECEIVER
                and exc.returncode == 1 and "ERR_UNHANDLED_REJECTION" in exc.stderr
                and 'reason "undefined"' in exc.stderr
                and json.loads(exc.stdout) == dict(negative=None, logs=[], signals=[ASYNC_COMPLETE])):
            return "skip", "Node rejects the unhandled promise after successful $DONE"
        raise
    if (name == "test/language/expressions/compound-assignment/S11.13.2_A5.10_T1.js#sloppy"
            and ref["negative"] == {"phase": "runtime", "type": "Test262Error"}):
        return "skip", "Node disagrees with Test262 on with binding"
    if ref["negative"] != negative:
        return "error", f"oracle expected {negative}, observed {ref['negative']}"
    if is_async:
        failure = async_failure(ref["signals"])
        if failure is not None:
            return "error", f"oracle: {failure}"
    expected = "" if name.endswith("#raw") else "completed\n"
    if name.startswith("diff/"):
        if len(ref["logs"]) != 1:
            return "error", "missing oracle output"
        expected = ref["logs"][0] + "\n"
    return candidate(binary, directory, target, negative, expected, is_async=is_async,
                     large=large, script_host=host, experimental=experimental,
                     runtime_harness=harness if script_hosts and not name.endswith("#raw") else None)


def regressions(old, new):
    return sorted(key for key in old.keys() | new.keys()
                  if key not in old or key not in new
                  or (old[key] != new[key] and new[key] != "pass"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bloodjs", type=Path, default=ROOT.parents[1] / "bloodjs")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--write-baseline", type=Path)
    args = parser.parse_args()
    binary = args.bloodjs.resolve()
    data = json.loads(CORPUS.read_bytes())
    results = {}
    areas = defaultdict(Counter)
    groups = defaultdict(Counter)
    features = defaultdict(Counter)
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        for item in cases(data):
            key, area = item[:2]
            try:
                status, reason = evaluate(binary, directory, item)
            except (subprocess.SubprocessError, UnicodeError, json.JSONDecodeError) as exc:
                status, reason = "error", type(exc).__name__
            if key in results:
                raise ValueError(key)
            results[key] = dict(status=status, reason=reason, area=area)
            areas[area][status] += 1
            group = "differential" if key.startswith("diff/") else "positive"
            if item[-1]:
                group = item[-1]["phase"]
            groups[group][status] += 1
            if group != "differential":
                case = data["cases"][key.rsplit("#", 1)[0]]
                for feature in case["features"]:
                    features[feature][status] += 1
    statuses = {k: v["status"] for k, v in results.items()}
    counts = Counter(statuses.values())
    fingerprint = hashlib.sha256(
        CORPUS.read_bytes() + (ROOT / "probes.py").read_bytes()
    ).hexdigest()
    baseline = dict(revision=data["revision"], sha256=fingerprint, statuses=statuses)
    changes = []
    if args.write_baseline:
        if not counts["error"]:
            args.write_baseline.write_text(json.dumps(baseline, indent=2, sort_keys=True) + "\n")
    else:
        old = json.loads(BASELINE.read_bytes())
        changes = regressions(old["statuses"], statuses)
        if old["sha256"] != fingerprint or old["revision"] != data["revision"]:
            changes.append("corpus changed")
    report = dict(revision=data["revision"], sha256=fingerprint, files=len(data["cases"]),
                  node=command(["node", "-v"]).stdout.strip(),
                  bloodjs=command([binary, "--version"]).stdout.strip(),
                  counts=counts, groups=groups, areas=areas, features=features,
                  results=results, regressions=changes)
    args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(dict(counts=counts, regressions=changes)))
    return int(bool(changes or counts["error"] or (args.strict and counts["fail"])))


if __name__ == "__main__":
    raise SystemExit(main())
