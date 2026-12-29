"""Explicit async resource scopes in the standalone interpreter."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AsyncResource(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.entry = Path(tmp.name) / "job.test.mjs"

    def cli(self, tool, *args, status=0):
        proc = subprocess.run([ROOT / tool, *args, self.entry], cwd=self.entry.parent,
                              env={"HOME": str(self.entry.parent), "PATH": ""},
                              text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, status, proc)
        return proc.stdout

    def compare(self, source, expected):
        self.entry.write_text(source)
        tools = ["bloodjs", "bloodrun"]
        if node := shutil.which("node"):
            tools.append(node)
        for tool in tools:
            with self.subTest(tool=tool):
                self.assertEqual(self.cli(tool), expected)

    def test_subclasses_context_arguments_and_nesting(self):
        self.compare("""
            import hooks, {AsyncResource as R, AsyncLocalStorage as S} from 'node:async_hooks';
            import {AsyncResource} from 'async_hooks';
            class Work extends R {}
            const store = new S(), state = {value: 1};
            const job = store.run(state, () => new Work("job"));
            state.value = 12;
            console.log(hooks.AsyncResource === R, AsyncResource === R, job instanceof R);
            function action(n) { return this.x + n + store.getStore().value; }
            const dynamic = job.bind(action), fixed = job.bind(action, {x: 4});
            const other = store.run({value: 9}, () => R.bind(action, "other", {x: 1}));
            store.run({value: 0}, () => {
                console.log(dynamic.length, dynamic.call({x: 2}, 10), fixed.call({x: 0}, 3), other(1));
                console.log(job.runInAsyncScope(action, {x: 2}, 1));
                try {
                    job.runInAsyncScope(() => {
                        const child = new R("nested");
                        console.log(child.asyncId() !== job.asyncId(), child.triggerAsyncId() === job.asyncId());
                        child.runInAsyncScope(() => { throw Error("inner"); });
                    });
                } catch(e) { console.log(e.message, store.getStore().value); }
                console.log(job.emitDestroy() === job, fixed(1));
            });
            console.log(store.getStore());
        """, "true true true\n1 24 19 11\n15\ntrue true\ninner 0\ntrue 17\nundefined\n")

    def test_host_constructor_and_subclass_with_private_method(self):
        self.compare("""
            import { EventEmitter } from "node:events";
            import { AsyncResource } from "node:async_hooks";
            class Work extends EventEmitter {
                #value() { return 2; }
                run() { return this.#value(); }
            }
            const job = new Work();
            console.log(new AsyncResource("a").asyncId() > 0, job.run(), typeof job.emit);
            console.log(typeof Function.prototype.toString.call(EventEmitter) === "string",
                        Function.prototype.toString.call(Work).includes("#value()"));
        """, "true 2 function\ntrue true\n")

    def test_options_and_invalid_inputs(self):
        self.compare("""
            import { AsyncResource as R } from 'async_hooks';
            console.log(new R("r", 0).triggerAsyncId(), new R("r", {triggerAsyncId:-1}).triggerAsyncId());
            for (const id of [-2, 1.5, "12", NaN]) {
                try { new R("r", {triggerAsyncId:id}); } catch (e) { console.log(e.name); }
            }
            try { new R(1); } catch (e) { console.log(e.name); }
            try { new R("r").bind(false); } catch (e) { console.log(e.name); }
        """, "0 -1\n" + "RangeError\n"*4 + "TypeError\n"*2)

    def test_promise_context_failure_and_repair(self):
        source = """
            import { AsyncResource, AsyncLocalStorage } from 'node:async_hooks';
            import {test, expect} from 'vitest';
            test('restore across await', async () => {
                const s = new AsyncLocalStorage();
                const create = n => s.run(n, () => new AsyncResource("job"));
                const a = create(3), b = create(7);
                async function task() {
                    const before = s.getStore();
                    await 0;
                    return before + s.getStore();
                }
                const left = a.runInAsyncScope(task);
                const right = b.runInAsyncScope(task);
                expect(s.getStore()).toBeUndefined();
                expect(await left).toBe(6);
                expect(await right).toBe(EXPECTED);
                expect(s.getStore()).toBeUndefined();
            });
        """
        for status, value in [(0, "14"), (1, "15"), (0, "14")]:
            self.entry.write_text(source.replace("EXPECTED", value))
            for tool, flag in (("bloodjs", "--test"), ("bloodtest", "--blood")):
                data = json.loads(self.cli(tool, flag, "--vitest-cases", status=status))
                result = data["summary"]
                self.assertEqual([result[k] for k in ("engine", "passed", "failed", "skipped")],
                                 ["bloodjs", 1-status, status, 0])
