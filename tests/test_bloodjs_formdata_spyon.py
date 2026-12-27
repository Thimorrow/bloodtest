"""Differential tests for FormData (+ Request/Response .formData()) and vi.spyOn
on non-plain objects, class constructors, functions, arrays, and host objects.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "bloodjs"
NODE = shutil.which("node")
VITEST_HEAD = 'import { describe, expect, test, vi } from "vitest";\n'


def _formdata_global_wired():
    if not BIN.exists():
        return False
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "probe.mjs"
        path.write_text('console.log(typeof FormData === "function" && typeof new FormData().get === "function");\n')
        res = subprocess.run(
            [str(BIN), path.name],
            cwd=tmp,
            text=True,
            capture_output=True,
            env={"PATH": "", "HOME": tmp},
            timeout=10,
        )
        return res.returncode == 0 and res.stdout.strip() == "true"


FORMDATA_WIRED = _formdata_global_wired()


class FormDataAndSpyOn(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def run_js(self, binary, code, name="case.mjs", status=0):
        path = self.root / name
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [str(binary), path.name],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={"PATH": "", "HOME": str(self.root)},
            timeout=20,
        )
        self.assertEqual(proc.returncode, status, proc)
        return proc

    def compare_node(self, code, lines=None):
        self.assertIsNotNone(NODE, "Node binary not found")
        expected = self.run_js(NODE, code)
        if lines is not None:
            self.assertEqual(len(expected.stdout.splitlines()), lines, expected)
        actual = self.run_js(BIN, code)
        self.assertEqual(actual.stdout, expected.stdout, (actual, expected))

    def run_vitest(self, source, name="spy.test.ts"):
        path = self.root / name
        path.write_text(source, encoding="utf-8")
        proc = subprocess.run(
            [str(BIN), "--test", "--json", path.name],
            cwd=self.root,
            text=True,
            capture_output=True,
            env={**os.environ, "PATH": ""},
            timeout=20,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["engine"], "bloodjs")
        self.assertEqual(proc.returncode, int(data["failed"] > 0), proc)
        self.assertEqual(len(data["errors"]), data["failed"], data)
        return data

    # --- vi.spyOn on non-plain, class, function, array, and host targets ---

    def test_spyon_class_static_own_and_inherited(self):
        data = self.run_vitest(
            VITEST_HEAD
            + """
            class Base {
                static greet(name) { return "hi " + name; }
                static label = "base";
            }
            class Child extends Base {
                static calc(x) { return x * 2; }
            }

            test("spy on own static method and restore", () => {
                const spy = vi.spyOn(Child, "calc");
                expect(vi.spyOn(Child, "calc")).toBe(spy);
                expect(Child.calc(4)).toBe(8);
                expect(spy).toHaveBeenCalledWith(4);
                expect(spy).toHaveReturnedWith(8);

                spy.mockReturnValue(99);
                expect(Child.calc(4)).toBe(99);

                spy.mockRestore();
                expect(Child.calc(4)).toBe(8);
            });

            test("spy on inherited static method shadows only subclass", () => {
                const spy = vi.spyOn(Child, "greet").mockReturnValue("yo");
                expect(Child.greet("a")).toBe("yo");
                expect(Base.greet("a")).toBe("hi a");
                expect(spy).toHaveBeenCalledOnce();

                vi.restoreAllMocks();
                expect(Child.greet("a")).toBe("hi a");
                expect(Object.hasOwn(Child, "greet")).toBe(false);
            });

            test("spy on prototype object method", () => {
                class Box { value(n) { return n + 1; } }
                const b = new Box();
                const spy = vi.spyOn(Box.prototype, "value").mockReturnValue(42);
                expect(b.value(1)).toBe(42);
                spy.mockRestore();
                expect(b.value(1)).toBe(2);
            });
            """
        )
        self.assertEqual((data["passed"], data["failed"]), (3, 0), data["errors"])

    def test_spyon_null_prototype_function_array_and_host_objects(self):
        data = self.run_vitest(
            VITEST_HEAD
            + """
            test("spy on Object.create(null) method", () => {
                const map = Object.create(null);
                map.get = (k) => "v:" + k;
                const spy = vi.spyOn(map, "get");
                expect(map.get("a")).toBe("v:a");
                spy.mockReturnValue("mock");
                expect(map.get("a")).toBe("mock");
                spy.mockRestore();
                expect(map.get("a")).toBe("v:a");
            });

            test("spy on function with attached method", () => {
                function handler(x) { return x; }
                handler.format = (x) => "[" + x + "]";
                const spy = vi.spyOn(handler, "format");
                expect(handler.format("ok")).toBe("[ok]");
                spy.mockReturnValue("override");
                expect(handler.format("ok")).toBe("override");
                expect(spy).toHaveBeenCalledTimes(2);
                vi.restoreAllMocks();
                expect(handler.format("ok")).toBe("[ok]");
            });

            test("spy on array with custom method", () => {
                const arr = [1, 2];
                arr.sum = function () { return this[0] + this[1]; };
                const spy = vi.spyOn(arr, "sum");
                expect(arr.sum()).toBe(3);
                spy.mockReturnValue(10);
                expect(arr.sum()).toBe(10);
                spy.mockRestore();
                expect(arr.sum()).toBe(3);
            });

            test("spy on host objects console and globalThis", () => {
                const logSpy = vi.spyOn(console, "log").mockImplementation(() => {});
                console.log("muted");
                expect(logSpy).toHaveBeenCalledWith("muted");
                logSpy.mockRestore();

                globalThis.__bloodTestHelper = (n) => n + 10;
                const gSpy = vi.spyOn(globalThis, "__bloodTestHelper").mockReturnValue(77);
                expect(globalThis.__bloodTestHelper(1)).toBe(77);
                expect(gSpy).toHaveBeenCalledWith(1);
                gSpy.mockRestore();
                expect(globalThis.__bloodTestHelper(1)).toBe(11);
                delete globalThis.__bloodTestHelper;
            });

            test("spy on globalThis synthesized callable property restores cleanly", () => {
                const origFetch = globalThis.fetch;
                const fSpy = vi.spyOn(globalThis, "fetch").mockReturnValue("stubbed");
                expect(globalThis.fetch("https://example.test")).toBe("stubbed");
                expect(fSpy).toHaveBeenCalledWith("https://example.test");
                fSpy.mockRestore();
                expect(globalThis.fetch).toBe(origFetch);
            });
            """
        )
        self.assertEqual((data["passed"], data["failed"]), (5, 0), data["errors"])

    def test_spyon_still_rejects_primitives_and_non_functions(self):
        for body in [
            "vi.spyOn(null, 'a')",
            "vi.spyOn(undefined, 'a')",
            "vi.spyOn(42, 'toString')",
            "vi.spyOn('hi', 'slice')",
            "vi.spyOn({ a: 1 }, 'a')",
            "vi.spyOn({}, 'missing')",
            "class C { static n = 5; }; vi.spyOn(C, 'n')",
            "const f = () => 1; f.v = 3; vi.spyOn(f, 'v')",
            "const o = Object.create(null); o.x = 1; vi.spyOn(o, 'x')",
        ]:
            with self.subTest(body=body):
                data = self.run_vitest(
                    VITEST_HEAD
                    + f"""
                    test("rejected", () => {{ try {{ {body}; }} catch (e) {{}} }});
                    test("sentinel", () => {{ expect(1).toBe(1); }});
                    """
                )
                self.assertEqual((data["passed"], data["failed"]), (1, 1), (body, data))
                self.assertIn("spyOn", data["errors"][0], body)

    # --- Request / Response .formData() rejections (work even pre-FormData global) ---

    def test_response_formdata_rejections_match_node(self):
        self.compare_node(
            """
            (async () => {
                for (const ct of ["", "text/plain", "multipart/form-data", "multipart/form-data; boundary=bad"]) {
                    const r = new Response("invalid", { headers: ct ? { "content-type": ct } : {} });
                    try {
                        await r.formData();
                        throw new Error("expected rejection");
                    } catch (e) {
                        console.log(ct || "<none>", e.name, r.bodyUsed);
                    }
                }
                const empty = new Response(null, { status: 204 });
                try {
                    await empty.formData();
                    throw new Error("expected rejection");
                } catch (e) {
                    console.log("null", e.name, empty.bodyUsed);
                }
                const consumed = new Response("a=1", { headers: { "content-type": "application/x-www-form-urlencoded" } });
                await consumed.text();
                try {
                    await consumed.formData();
                    throw new Error("expected rejection");
                } catch (e) {
                    console.log("consumed", e.name, consumed.bodyUsed);
                }
            })();
            """,
            lines=6,
        )

    # --- Full FormData + Request/Response .formData() differential tests ---

    @unittest.skipUnless(FORMDATA_WIRED, "FormData global wiring pending in builtins.blood/machine.blood")
    def test_formdata_crud_and_validation_match_node(self):
        self.compare_node(
            """
            const f = new FormData();
            console.log(globalThis.FormData === FormData, f instanceof FormData);
            console.log(Object.prototype.toString.call(f), f[Symbol.iterator] === f.entries);
            console.log(FormData.name, FormData.length);
            const file = new File(["ok"], "old.txt", { lastModified: 10, type: "text/plain" });
            const blob = new Blob(["hi"], { type: "text/html" });
            console.log(f.append("k", 1), f.append("file", file), f.append("k", 2));
            f.append("blob", blob);
            f.append("blob2", new Blob(["z"]), "custom.bin");
            console.log(f.get("file") === file, f.get("blob") instanceof File, f.get("blob").name, f.get("blob").type);
            console.log(f.get("blob2").name, JSON.stringify(f.get("blob2").type));
            console.log(JSON.stringify(f.getAll("k")), f.get("missing"), f.has("k"), f.has("missing"));
            console.log(f.set("k", false));
            f.set("file", file, "new.txt");
            const renamed = f.get("file");
            console.log(renamed !== file, renamed.name, renamed.lastModified, renamed.type);
            console.log(JSON.stringify([...f.keys()]));
            const seen = [];
            f.forEach(function (v, k, self) { seen.push([k, v === self.get(k), this.n]); }, { n: 7 });
            console.log(JSON.stringify(seen));
            console.log(f.delete("file"), f.has("file"), f.get("file"));
            for (const run of [
                () => FormData(),
                () => new FormData({}),
                () => f.append("x"),
                () => f.set("x", "text", "fn"),
                () => f.append("x", "text", undefined),
                () => f.get(),
                () => f.getAll(),
                () => f.has(),
                () => f.delete(),
                () => f.forEach(1),
            ]) {
                try { run(); throw new Error("expected throw"); } catch (e) { console.log(e.name); }
            }
            """,
            lines=22,
        )

    @unittest.skipUnless(FORMDATA_WIRED, "FormData global wiring pending in builtins.blood/machine.blood")
    def test_formdata_request_response_roundtrip_match_node(self):
        self.compare_node(
            """
            (async () => {
                const form = new FormData();
                form.append("q", "é\\nx");
                form.append("q", "2");
                form.append("a\\"b\\nc", "v");
                form.append("upload", new Blob([new Uint8Array([0, 255, 13, 10, 128])], { type: "image/png" }), "a.png");
                const req = new Request("https://example.test/", { method: "POST", body: form });
                form.delete("q");
                const ct = req.headers.get("content-type");
                console.log(ct.startsWith("multipart/form-data; boundary="));
                const wire = await req.clone().arrayBuffer();
                const res = new Response(wire, { headers: { "content-type": ct } });
                for (const body of [res, req]) {
                    const parsed = await body.formData();
                    console.log(JSON.stringify(parsed.getAll("q")));
                    console.log(parsed.get("a\\"b\\r\\nc"));
                    const file = parsed.get("upload");
                    console.log(file instanceof File, file.name, file.type);
                    console.log(JSON.stringify([...await file.bytes()]));
                    try { await body.formData(); } catch (e) { console.log("reuse", e.name, body.bodyUsed); }
                }
                const custom = new Response(new FormData(), { headers: { "content-type": "custom/type" } });
                console.log(custom.headers.get("content-type"));
                const emptyRes = new Response(new FormData());
                const emptyParsed = await emptyRes.formData();
                console.log(JSON.stringify([...emptyParsed]));
                const enc = new Response("name=one+two&name=%ff&escape=%zz", {
                    headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
                });
                console.log(JSON.stringify([...await enc.formData()]));
                const mp = 'preamble\\r\\n--B\\r\\ncontent-disposition: form-data; name="t"\\r\\n\\r\\nhello\\r\\n--B\\r\\nContent-Disposition: form-data; name=u; filename=plain.txt\\r\\n\\r\\nabc\\r\\n--B--\\r\\nepilogue';
                const pmp = await new Response(mp, { headers: { "content-type": 'multipart/form-data; boundary="B"' } }).formData();
                console.log(pmp.get("t"), pmp.get("u").name, pmp.get("u").type, await pmp.get("u").text());
            })();
            """,
            lines=15,
        )


if __name__ == "__main__":
    unittest.main()
