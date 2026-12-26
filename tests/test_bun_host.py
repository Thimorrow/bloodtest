"""Public Bun host helpers exercised by the embedded JavaScriptCore runner."""

import unittest

if __package__:
    from . import bun_test
else:
    import bun_test


class BunHost(unittest.TestCase):
    setUp = bun_test.NativeBun.setUp
    check = bun_test.NativeBun.check

    def test_jsc_origin_is_the_calling_module(self):
        # Both module frames must be preserved even in a one-shot run.
        (self.root / "source #é:helper.ts").write_text("""
            import { callerSourceOrigin } from "bun:jsc";
            export const caller = () => callerSourceOrigin();
        """)
        code = """
            import {caller} from "./source #é:helper";
            import {callerSourceOrigin} from "bun:jsc";
            test("module origins", () => {
                const helper = Bun.fileURLToPath(caller());
                expect(helper).toEndWith("/source #é:helper.ts");
                expect(Bun.pathToFileURL(helper).href).toBe(caller());
                expect(Bun.fileURLToPath(callerSourceOrigin())).toEndWith("/example.test.ts");
                expect(Bun.jest(helper).test).toBe(test);
                expect(() => Bun.jest("relative.ts")).toThrow("absolute file path");
                expect(() => Bun.jest(undefined)).toThrow("string filename");
            });
        """
        self.check(code, 1)
        self.check(code, 1, runs=2)

    def test_heap_and_dynamic_registration(self):
        self.check("""
            const {heapStats} = await import("bun:jsc");
            const memory = heapStats();
            test("heap", () => {
                // JSC can report zero live bytes until its first collection.
                expect(memory.heapCapacity).toBeGreaterThan(0);
                expect(memory.heapSize).toBeGreaterThanOrEqual(0);
                expect(Bun.gc(true)).toBeGreaterThan(0);
                expect(heapStats().heapSize).toBeGreaterThan(0);
                expect(heapStats().objectCount).toBeGreaterThan(0);
                expect(Bun.gc(false)).toBeGreaterThan(0);
            });
        """, 1, header="", args=("--framework=bun",))

    def test_mock_metadata_and_return_diagnostics(self):
        data = self.check("""
            test("metadata", () => {
                function fn(a) { return a; }
                Object.defineProperty(fn, "name", {get() { throw Error("not readable"); }});
                const f = mock(fn);
                expect(f.name).toBeString();
                expect(f.length).toBe(1);
                expect(f._protoImpl).toBe(fn);
                expect(f(4)).toBe(4);
            });
            test("counts", () => {
                const f = mock(() => 4).mockImplementationOnce(() => { throw Error("failure"); });
                expect(f).toThrow("failure");
                f();
                f();
                expect(f).toHaveReturnedTimes(3);
            });
        """, 1, 1)
        self.assertRegex(data["errors"][0], r"Received number of succesful returns:\s+2\n")
        self.assertRegex(data["errors"][0], r"Received number of calls:\s+3\n")


if __name__ == "__main__":
    unittest.main()
