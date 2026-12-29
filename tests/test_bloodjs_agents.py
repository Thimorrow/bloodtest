"""Native BloodJS Test262 Script host. No reference engine or network needed."""
from pathlib import Path
import subprocess
import tempfile
import unittest


BIN = Path(__file__).resolve().parents[1] / "bloodjs"


class Agents(unittest.TestCase):
    def script(self, code, status=0, flag="--test262-script"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "case.js"
            path.write_text(code, encoding="utf-8")
            proc = subprocess.run([BIN, flag, path], cwd=tmp, text=True,
                                  capture_output=True, timeout=7)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stderr if status else proc.stdout

    def test_isolation_and_atomic_contention(self):
        code = """
        const host = $262.agent;
        globalThis.privateValue = 13;
        const x = new Int32Array(new SharedArrayBuffer(12));
        x[0] = 7;
        for (let i = 0; i < 4; ++i) {
          host.start(`
            $262.agent.receiveBroadcast(function (sab, id) {
              if (typeof privateValue !== "undefined") throw Error("shared global");
              const y = new Int32Array(sab);
              if (y[0] !== 7) throw Error("bad initial bytes");
              for (let j = 0; j < 100; ++j) Atomics.add(y, 1, 1);
              $262.agent.report(id);
              $262.agent.leaving();
            });
          `);
        }
        host.broadcast(x.buffer, 42);
        for (let i = 0; i < 4; ++i) {
          let r;
          while ((r = host.getReport()) === null) host.sleep(1);
          if (r !== "42") throw Error("bad id");
        }
        console.log(x[1], Atomics.load(x, 1), host.getReport());
        """
        for _ in range(5):
            self.assertEqual(self.script(code), "400 400 null\n")

    def test_wait_and_notify(self):
        for wait in ("Atomics.wait(y, 0, 0)", "await Atomics.waitAsync(y, 0, 0).value"):
            code = """
            const a = $262.agent;
            const x = new Int32Array(new SharedArrayBuffer(8));
            a.start(`$262.agent.receiveBroadcast(async function (sab) {
              const y = new Int32Array(sab, 4);
              $262.agent.report(WAIT);
              $262.agent.leaving();
            });`);
            a.broadcast(x.buffer);
            while (!Atomics.notify(x, 1, 1)) a.sleep(1);
            let report;
            while ((report = a.getReport()) === null) a.sleep(1);
            console.log(report);
            """
            self.assertEqual(self.script(code.replace("WAIT", wait)), "ok\n")

    def test_two_broadcasts_share_one_block(self):
        self.assertEqual(self.script("""
        const a = $262.agent;
        const sab = new SharedArrayBuffer(16);
        const x = new Uint8Array(sab);
        a.start(`
          const a = $262.agent;
          a.receiveBroadcast(function (first) {
            new DataView(first).setUint32(4, 17, true);
            a.report("ready");
            a.receiveBroadcast(function (second) {
              const y = new Uint8Array(first);
              a.report(y[4] + ":" + new Uint8Array(second)[5]);
              a.leaving();
            });
          });
        `);
        a.broadcast(sab);
        while (a.getReport() === null) a.sleep(1);
        console.log(x.slice(4, 6).join(","));
        x.set([9, 8], 4);
        a.broadcast(sab);
        let r;
        while ((r = a.getReport()) === null) a.sleep(1);
        console.log(r);
        """), "17,0\n9:8\n")

    def test_wait_before_broadcast(self):
        self.assertEqual(self.script("""
          const x = new Int32Array(new SharedArrayBuffer(4));
          const pending = Atomics.waitAsync(x, 0, 0);
          $262.agent.start(`$262.agent.receiveBroadcast(sab => {
            if (Atomics.notify(new Int32Array(sab), 0) !== 1) throw Error("missing waiter");
            $262.agent.leaving();
          });`);
          $262.agent.broadcast(x.buffer);
          pending.value.then(v => console.log(v));
        """), "ok\n")

    def test_worker_limit(self):
        self.assertIn("capacity exceeded", self.script("""
          for (let i = 0; i < 9; i++) $262.agent.start("");
        """, 1))

    def test_failure_and_teardown(self):
        blocked = """
        $262.agent.start(`$262.agent.receiveBroadcast(function (sab) {
          Atomics.wait(new Int32Array(sab), 0, 0);
        });`);
        $262.agent.broadcast(new SharedArrayBuffer(4));
        """
        self.assertIn("worker fault", self.script(blocked + """
          $262.agent.start('throw new Error("worker fault")');
          while (true) $262.agent.sleep(1);
        """, 1))
        self.assertIn("parent fault", self.script(blocked + """
          $262.agent.sleep(10);
          throw new Error("parent fault");
        """, 1))
        self.assertEqual(self.script("console.log($262.agent.getReport());"), "null\n")

    def test_host_is_opt_in(self):
        self.assertEqual(subprocess.check_output(
            [BIN, "-p", "typeof $262"], text=True, timeout=5), "undefined\n")


if __name__ == "__main__":
    unittest.main()
