"""Reproduce the pre-registered selection without any test results."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys

SEED = "bloodtest-release-50-v1"
QUOTAS = {
    "vitest": {"S": 6, "M": 6, "L": 5},
    "jest": {"S": 5, "M": 6, "L": 6},
    "bun": {"S": 5, "M": 6, "L": 5},
}

# Projects whose ORIGINAL run gives no clean reference. BloodJS results play no
# part. Striking them and repeating the draw keeps the other 45 projects.
REPLACED = {
    "J04": ("J18", "expects local times of a UTC+8 machine and fails in UTC"),
    "J10": ("J19", "its test script selects a file that does not exist"),
    "B09": ("B17", "its first hook deletes out.log, which a fresh checkout lacks"),
    "B11": ("B18", "its own tests rewrite a tracked source file"),
    "B15": ("B19", "needs a running database (DATABASE_URL)"),
}


def rank(r):
    return hashlib.sha256((SEED + "\0" + r["repo"].lower()).encode()).hexdigest()


def eligible(r):
    if r.get("exclude"):
        return r["exclude"]
    k = r["repo"].lower()
    if re.search(
        r"(?:^|[/_-])(?:expo|react-native|angular|agent|android|ios|webgpu|mysql|redis|mongo|puppeteer|chromium|native|https?-client|telemetry|sentry|keychain|token|db|cdn|mqtt|webkit|mcp|sdk|oauth|payments?|monitor|azure|gcp|aws|api-client|browser|cloud|firebase|cloudflare|graphql-upload|nextjs|cli-agent|e2e|wallet|signer|auth|serverless|plugin-bun|omowright|reportportal|test-runner|postgres|browserstack|sign-in|sqlite|postgresql|testcontainers|infrastructure|infra|devtools|cli-tools)(?:[/_.-]|$)",
        k,
    ) or any(
        t in k
        for t in (
            "redis",
            "ethereal",
            "opentelemetry",
            "surrealdb",
            "bun-pty",
            "download",
            "cypress",
            "apitally",
            "reelvault",
            "launchdarkly",
            "test-flakiness",
            "fuzzytester",
            "ssr-test",
            "crawle",
            "web-driver",
            "hamster-error",
            "visual-test",
            "influx",
            "reactnative",
            "specbandit",
            "tsdav",
            "quickjs",
            "-benchmark",
            "prompt-ai",
            "azure",
            "arctic",
            "e2e",
            "electron",
            "agent-js",
            "test-fixture",
            "stryker",
            "payment",
            "pa11y",
            "adobe/",
            "browserslist",
            "docker",
            "cluster",
            "screenshot",
            "jest-image-snapshot",
        )
    ):
        return "platform, credential, service or browser integration"
    script = r["script"]
    unit = r["unit"]
    if re.search(
        r"--watch|--update|-u\b|--ui\b|browser|fuzz|e2e|--inspect|--debug|jwt|--live", unit or script
    ):
        return "outside local unit scope"
    if not r["testFiles"]:
        return "no checked-in test files"
    if r["fw"] == "bun" and "bun test" not in script + " " + unit:
        return "no unit command"
    if r["fw"] != "bun" and not r["dep"]:
        return "runner not declared at repository root"
    if r["fw"] != "bun" and not re.search(r"\b" + r["fw"] + r"\b", script or unit) and script:
        return "no explicit runner"
    if re.search(
        r"--coverage-provider|--experimental|eval |env-cmd|--forceExit|--runTestsByPath|--config=.*http",
        script,
    ):
        return "custom launcher"
    if (
        not isinstance(r.get("license"), (str, dict))
        or not r.get("license")
        or r["license"] in ["UNLICENSED", "SEE LICENSE"]
    ):
        return "no declared open package license"
    return ""


def draw(rows):
    pool = sorted([x for x in rows if not eligible(x)], key=rank)
    used = Counter()
    chosen = []
    categories = Counter()
    for fw, quotas in QUOTAS.items():
        tools = 0
        for size, n in quotas.items():
            subset = [x for x in pool if x["fw"] == fw and x["size"] == size]
            group = []
            tags = Counter()
            for x in subset:
                owner = x["repo"].lower().split("/")[0]
                if used[owner] >= 2:
                    continue
                domain = next(
                    (k for k in ("ui", "api", "time", "data", "tooling") if k in x["tags"]), "utility"
                )
                plugin = bool(
                    re.search(
                        "jest|vitest|test-|babel|runner|mock|reporter|enzyme|testkit|prettier|specbandit",
                        x["repo"].split("/")[1],
                        re.I,
                    )
                )
                if plugin and tools >= 3:
                    continue
                if tags[domain] >= 3:
                    continue
                if domain == "api" and fw == "bun" and categories[fw, domain] >= 7:
                    continue
                chosen.append(
                    {
                        **x,
                        "domain": domain,
                        "id": fw[0].upper() + str(1 + sum(a["fw"] == fw for a in chosen)).zfill(2),
                        "rank": rank(x),
                    }
                )
                group.append(x)
                used[owner] += 1
                tags[domain] += 1
                categories[fw, domain] += 1
                if plugin:
                    tools += 1
                if len(group) == n:
                    break
            print(fw, size, len(subset), len(group), n)
    return chosen


def redraw(rows):
    first = draw(rows)
    struck = {x["repo"]: REPLACED[x["id"]][0] for x in first if x["id"] in REPLACED}
    kept = {x["repo"]: x["id"] for x in first if x["repo"] not in struck}
    sample = draw([x for x in rows if x["repo"] not in struck])
    if not kept.keys() <= {x["repo"] for x in sample}:
        raise ValueError("The replacement moved another project")
    free = {fw: [new for old, (new, _) in sorted(REPLACED.items()) if old[0] == fw[0].upper()] for fw in QUOTAS}
    for x in sample:
        x["id"] = kept.get(x["repo"]) or free[x["fw"]].pop(0)
    return sample


def verify(source):
    here = Path(__file__).parent
    records = json.loads(source.read_text())
    rows = []
    for record in records:
        reason = record.pop("eligibility")
        if reason != eligible(record):
            raise ValueError("eligibility drift: " + record["repo"])
        rows.append(record)
    sample = redraw(rows)
    expected = {"schema": 1, "seed": SEED, "quotas": QUOTAS, "projects": sample}
    frozen = (here / "cohort.json").read_bytes()
    if (
        json.loads(frozen) != expected
        or len(sample) != 50
        or len(set(r["repo"].lower() for r in sample)) != 50
    ):
        raise ValueError("Different sample or duplicate projects")
    if hashlib.sha256(frozen).hexdigest() != (here / "cohort.sha256").read_text().split()[0]:
        raise ValueError("Sample digest changed")
    print(len(rows), "candidates,", sum(not eligible(x) for x in rows), "eligible,", len(sample), "selected")
    return sample


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
