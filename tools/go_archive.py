"""Let the Linux CLI decide when the Go runtime starts, see start_go in native/jsc.c."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

START = "_rt0_amd64_linux_lib"
WAIT = "_cgo_wait_runtime_init_done"

archive = Path(sys.argv[1]).resolve()
# Each exported function first waits for the runtime. Find the object that
# contains them, not the one that defines the wait.
callers = [row.rsplit("]: ", 1)[0].rsplit("[", 1)[1]
           for row in subprocess.check_output(["nm", "-A", "-P", archive], text=True).splitlines()
           if row.rsplit("]: ", 1)[-1].split()[:2] == [WAIT, "U"]]
if len(callers) != 1:
    raise ValueError(f"Expected one object with the Go exports: {callers}")
with TemporaryDirectory() as folder:
    subprocess.check_call(["ar", "x", archive, *callers], cwd=folder)
    subprocess.check_call(["objcopy", f"--redefine-sym={WAIT}=bt_go_ready", *callers], cwd=folder)
    subprocess.check_call(["ar", "r", archive, *callers], cwd=folder)
subprocess.check_call(["objcopy", "--remove-section=.init_array", f"--globalize-symbol={START}", archive])
symbols = {tuple(row.split()[:2]) for row in subprocess.check_output(["nm", "-P", archive], text=True).splitlines() if row}
if (START, "T") not in symbols or ("bt_go_ready", "U") not in symbols:
    raise ValueError("Cannot delay the Go runtime")
