"""Differential tests for Layer-2 undici/http Agent, events maxListeners, and ReadableStream.tee()."""

from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "bloodjs"
NODE = shutil.which("node")


class Layer2UndiciAgentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def write(self, name, source):
        (self.root / name).write_text(source, encoding="utf-8")

    def cli(self, *args, status=0):
        proc = subprocess.run(
            args,
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=15,
            env={"PATH": "", "HOME": str(self.root)},
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare(self, source, expected):
        self.write("case.mjs", source)
        self.cli(CLI, "--check", "case.mjs")
        for tool in [CLI, ROOT / "bloodrun"] + ([NODE] if NODE else []):
            result = self.cli(tool, "case.mjs")
            self.assertEqual(result.stdout, expected, f"tool={tool}\nstdout={result.stdout}\nstderr={result.stderr}")
        self.assertEqual(list(self.root.iterdir()), [self.root / "case.mjs"])

    def test_http_agent_defaults_subclassing_and_methods(self):
        self.compare(
            r"""
import http from "node:http";
import { EventEmitter } from "node:events";

class SubAgent extends http.Agent {
  constructor(opts) {
    super(opts);
    this.tag = "sub";
  }
}

const a = new http.Agent();
const sub = new SubAgent({
  keepAlive: true,
  keepAliveMsecs: 2500,
  maxSockets: 10,
  maxTotalSockets: 20,
  maxFreeSockets: 5,
  scheduling: "fifo",
});

console.log(
  http.globalAgent instanceof http.Agent,
  http.globalAgent instanceof EventEmitter,
  a instanceof http.Agent,
  sub instanceof SubAgent,
  sub instanceof http.Agent,
  sub instanceof EventEmitter,
  sub.tag,
  http.Agent.name
);
console.log(
  a.defaultPort,
  a.protocol,
  a.keepAlive,
  a.keepAliveMsecs,
  a.maxSockets === Infinity,
  a.maxTotalSockets === Infinity,
  a.maxFreeSockets,
  a.scheduling,
  Object.getPrototypeOf(a.sockets) === null,
  Object.getPrototypeOf(a.freeSockets) === null,
  Object.getPrototypeOf(a.requests) === null
);
console.log(
  sub.keepAlive,
  sub.keepAliveMsecs,
  sub.maxSockets,
  sub.maxTotalSockets,
  sub.maxFreeSockets,
  sub.scheduling
);
console.log(
  JSON.stringify([
    a.getName({ host: "localhost", port: 80 }),
    a.getName({ host: "localhost", port: 80, localAddress: "127.0.0.1" }),
    a.getName({}),
    a.getName({ host: "example.com" }),
  ])
);
console.log(sub.destroy() === undefined);
try {
  new http.Agent({ scheduling: "bogus" });
  console.log("NO_THROW");
} catch (e) {
  console.log(e.name, e.code);
}
""",
            """true true true true true true sub Agent
80 http: false 1000 true true 256 lifo true true true
true 2500 10 20 5 fifo
["localhost:80:","localhost:80:127.0.0.1","localhost::","example.com::"]
true
TypeError ERR_INVALID_ARG_VALUE
""",
        )

    def test_http_agent_create_connection_is_offline(self):
        self.write(
            "offline.mjs",
            r"""
import http from "node:http";
const a = new http.Agent();
a.createConnection();
""",
        )
        proc = self.cli(CLI, "offline.mjs", status=1)
        self.assertIn("offline", proc.stderr.lower())

    def test_events_max_listeners_static_and_instance(self):
        self.compare(
            r"""
import events, { EventEmitter } from "node:events";

console.log(
  events === EventEmitter,
  events.defaultMaxListeners,
  EventEmitter.defaultMaxListeners
);
const ee = new EventEmitter();
console.log(
  events.getMaxListeners(ee),
  ee.getMaxListeners()
);
events.setMaxListeners(5, ee);
console.log(
  events.getMaxListeners(ee),
  ee.getMaxListeners(),
  ee.eventNames().length
);
console.log(ee.setMaxListeners(3) === ee, ee.getMaxListeners());
ee.setMaxListeners(Infinity);
console.log(ee.getMaxListeners() === Infinity);

const et = new EventTarget();
console.log(events.getMaxListeners(et));
events.setMaxListeners(7, et);
console.log(events.getMaxListeners(et));

events.setMaxListeners(0);
console.log(
  events.defaultMaxListeners,
  events.getMaxListeners(new EventEmitter())
);
events.setMaxListeners(10);

for (const [label, fn] of [
  ["neg", () => events.setMaxListeners(-1, ee)],
  ["str", () => events.setMaxListeners("5", ee)],
  ["nan", () => events.setMaxListeners(NaN, ee)],
  ["badTarget", () => events.setMaxListeners(5, {})],
  ["getPlain", () => events.getMaxListeners({})],
]) {
  try {
    fn();
    console.log(label, "NO_THROW");
  } catch (e) {
    console.log(label, e.name, e.code);
  }
}
""",
            """true 10 10
10 10
5 5 0
true 3
true
10
7
0 0
neg RangeError ERR_OUT_OF_RANGE
str TypeError ERR_INVALID_ARG_TYPE
nan RangeError ERR_OUT_OF_RANGE
badTarget TypeError ERR_INVALID_ARG_TYPE
getPlain TypeError ERR_INVALID_ARG_TYPE
""",
        )

    def test_readable_stream_tee(self):
        self.compare(
            r"""
async function readAll(stream) {
  const reader = stream.getReader();
  const out = [];
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    out.push(value);
  }
  return out;
}

async function main() {
  const s = new ReadableStream({
    start(c) {
      c.enqueue("a");
      c.enqueue("b");
      c.close();
    },
  });
  const [b1, b2] = s.tee();
  console.log(s.locked, b1.locked, b2.locked);
  const [out1, out2] = await Promise.all([readAll(b1), readAll(b2)]);
  console.log(out1.join(","), out2.join(","));

  const events = [];
  const s2 = new ReadableStream({
    cancel(reason) {
      events.push("cancel:" + reason.join(","));
    },
  });
  const [c1, c2] = s2.tee();
  let firstResolved = false;
  const p1 = c1.cancel("one").then(() => { firstResolved = true; });
  await Promise.resolve();
  await Promise.resolve();
  events.push("afterOne:" + events.length + ":" + firstResolved);
  await Promise.all([p1, c2.cancel("two")]);
  console.log(events.join("|"), "firstResolved=" + firstResolved);

  const s3 = new ReadableStream({
    start(c) {
      c.error(new Error("boom"));
    },
  });
  const [e1, e2] = s3.tee();
  for (const [label, st] of [["e1", e1], ["e2", e2]]) {
    try {
      await st.getReader().read();
      console.log(label, "NO_THROW");
    } catch (e) {
      console.log(label, e.message);
    }
  }
}
main();
""",
            """true false false
a,b a,b
afterOne:0:false|cancel:one,two firstResolved=true
e1 boom
e2 boom
""",
        )

    def test_assertion_failure_propagates(self):
        self.write(
            "fail.mjs",
            r"""
import assert from "node:assert/strict";
import http from "node:http";
assert.equal(new http.Agent().defaultPort, 999);
""",
        )
        self.cli(CLI, "fail.mjs", status=1)


if __name__ == "__main__":
    unittest.main()
