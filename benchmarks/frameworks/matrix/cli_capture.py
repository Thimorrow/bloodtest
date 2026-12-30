"""Capture published CLI inventories in the absence of local runner configuration."""

from sources import BASE, RUNNERS, DENO, BUN
import subprocess as sp
import os

out = BASE / "public"
env = {
    "HOME": str(BASE / "reference"),
    "PATH": os.environ["PATH"],
    "NO_COLOR": "1",
    "DENO_NO_UPDATE_CHECK": "1",
    "CI": "1",
    "LANG": "C.UTF-8",
}
cmds = {
    "node": ["node", "--help"],
    "bun": [BUN, "test", "--help"],
    "deno": [DENO, "test", "--help"],
    "jest": [RUNNERS / ".bin/jest", "--help"],
    "vitest": [RUNNERS / ".bin/vitest", "--help", "--expand-help"],
    "mocha": [RUNNERS / ".bin/mocha", "--help"],
    "ava": [RUNNERS / ".bin/ava", "--help"],
    "rstest": [RUNNERS / ".bin/rstest", "--help"],
}
SUBCOMMANDS = {
    "vitest": ("run", "related", "watch", "dev", "bench", "list", "init", "doctor", "complete"),
    "rstest": ("run", "list", "watch", "init", "merge-reports"),
    "ava": ("debug", "reset-cache"),
}
if __name__ == "__main__":
    cmds["deno-types"] = [DENO, "types"]
    # AVA's reset-cache is an action. Its documentation is in the main help.
    for fw in ("vitest", "rstest"):
        for sub in SUBCOMMANDS[fw]:
            if sub in ("init", "complete"):
                continue
            cmds[fw + "-" + sub] = [RUNNERS / ".bin" / fw, sub, *cmds[fw][1:]]
    for key, cmd in cmds.items():
        p = sp.run(cmd, env=env, cwd=out, timeout=40, capture_output=True, text=True)
        print(key, p.returncode, len(p.stdout), str(p.stderr)[:120], flush=True)
        if p.returncode != 0 or not p.stdout:
            raise RuntimeError("invalid help " + key)
        f = out / ("deno-runtime.d.ts" if key == "deno-types" else key + ".help")
        f.write_text(p.stdout if p.stdout else p.stderr)
    for tool in ("bloodjs", "bloodtest"):
        from sources import ROOT

        p = sp.run(
            [ROOT / tool, "--help"],
            env={**env, "PATH": ""},
            cwd=out,
            timeout=10,
            capture_output=True,
            text=True,
        )
        (out / (tool + ".help")).write_text(p.stdout)
