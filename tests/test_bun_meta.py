"""Bun-only import.meta aliases are bound to each source, including helpers."""

import unittest

if __package__:
    from . import bun_test
else:
    import bun_test


class BunMeta(unittest.TestCase):
    setUp = bun_test.NativeBun.setUp
    check = bun_test.NativeBun.check

    def test_metadata_does_not_cross_modules_or_frameworks(self):
        (self.root / "sub").mkdir()
        (self.root / "sub" / "helper #é.ts").write_text("""
            export const read = () => [import.meta.path, import.meta.file, import.meta.dir];
        """)
        code = """
            import {read} from "./sub/helper #é";
            test("files", () => {
                const dir = import.meta.dirname;
                expect(import.meta.path).toBe(import.meta.filename);
                expect(import.meta.dir).toBe(dir);
                expect(import.meta.file).toBe("example.test.ts");
                expect(read()).toEqual([dir + "/sub/helper #é.ts", "helper #é.ts", dir + "/sub"]);
                expect(Bun.fileURLToPath(import.meta.url)).toBe(import.meta.path);
            });
        """
        self.check(code, 1)
        self.check(code, 1, header="", args=("--framework=bun",), runs=2)
        self.check("""
            test("ordinary globals", () => {
                expect(import.meta.path).toBeUndefined();
                expect(import.meta.file).toBeUndefined();
                expect(import.meta.dir).toBeUndefined();
            });
        """, 1, header="")


if __name__ == "__main__":
    unittest.main()
