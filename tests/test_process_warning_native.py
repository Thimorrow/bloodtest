"""Warnings stay inside the test VM and its current reporter."""

import unittest

if __package__:
    from . import test_host
else:
    import test_host


class NativeProcessWarning(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_warning_events_are_deferred_and_local(self):
        self.check(r"""
          import {emitWarning} from "node:process";
          test("warning listener identity and removal", async () => {
            const seen = [];
            const original = Object.assign(new Error("saved"), {code:"W2"});
            function receive(value) {
              seen.push([this === process, value.name, value.message, value.code, value.detail, value === original]);
            }
            const once = [];
            process.on("warning", receive);
            process.once("warning", value => once.push(value.message));
            try {
              expect(emitWarning("basic")).toBe(undefined);
              process.emitWarning("custom", {type:"Notice", code:"W1", detail:"metadata"});
              process.emitWarning(original);
              expect(seen).toEqual([]);
              await new Promise(resolve => process.nextTick(resolve));
              expect(once).toEqual(["basic"]);
              expect(seen).toEqual([
                [true,"Warning","basic",undefined,undefined,false],
                [true,"Notice","custom","W1","metadata",false],
                [true,"Error","saved","W2",undefined,true]
              ]);
            } finally { process.off("warning", receive); }
            expect(process.listenerCount("warning")).toBe(0);
          });
        """, reruns=3, passed=1,
        logs=["Warning: basic", "[W1] Notice: custom\nmetadata", "[W2] Error: saved"])

    def test_validation_and_deprecation_without_host_effects(self):
        self.check("""
          test("invalid inputs and suppression", async () => {
            for (const args of [[42], [{}], ["warn",123], ["warn","Info",4],
                                ["warn",{type:1}], ["warn",{code:42}]]) {
              try { process.emitWarning(...args); throw Error("accepted"); }
              catch (e) { expect(e.code).toBe("ERR_INVALID_ARG_TYPE"); }
            }
            process.noDeprecation = true;
            process.emitWarning("suppressed", "DeprecationWarning");
            process.emitWarning("visible", "ExperimentalWarning", "EXP");
            await new Promise(resolve => process.nextTick(resolve));
          });
        """, passed=1, logs=["[EXP] ExperimentalWarning: visible"])

    def test_sync_warning_reaches_report_without_any_timer_turn(self):
        self.check("""
          test("sync warning", () => { process.emitWarning("check", "Notice"); });
        """, passed=1, logs=["Notice: check"])

    def test_listener_failure_reaches_the_report(self):
        errors = self.check("""
          test("throw in a warning listener", async () => {
            process.once("warning", () => { throw Error("listener failed"); });
            process.emitWarning("warning");
            await new Promise(resolve => setTimeout(resolve, 1));
          });
        """, failed=1)
        self.assertIn("listener failed", errors[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
