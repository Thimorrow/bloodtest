import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).parent.parent


@unittest.skipUnless(sys.platform == "linux", "Linux gives files a coarse or an exact time")
class WatchClock(unittest.TestCase):
    def test_no_earlier_write_looks_later(self):
        with tempfile.TemporaryDirectory() as folder:
            library = Path(folder, "watch.so")
            subprocess.run([os.environ.get("CC", "cc"), "-shared", "-fPIC", "-D_GNU_SOURCE", ROOT / "native/watch_linux.c", "-o", library], check=True)
            clock = ctypes.CDLL(str(library)).bt_file_clock
            clock.restype = ctypes.c_uint64
            file = Path(folder, "file")
            for i in range(300):
                # open() reads the state of the file, so the write gets an exact time.
                file.write_text("before")
                earlier = file.stat().st_ctime_ns
                started = clock()
                file.write_text("after")
                self.assertLess(earlier, started)
                self.assertLessEqual(started, file.stat().st_ctime_ns)
                time.sleep(i % 7 * 0.0003)


if __name__ == "__main__":
    unittest.main()
