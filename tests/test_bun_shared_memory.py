"""The Bun adapter must expose real shared memory, never ordinary storage."""

import unittest

if __package__:
    from . import bun_test
else:
    import bun_test


class BunSharedMemory(unittest.TestCase):
    setUp = bun_test.NativeBun.setUp
    check = bun_test.NativeBun.check

    def test_native_shared_backing_store_and_atomic_access(self):
        self.check("""
            test("shared memory", () => {
                const memory = new SharedArrayBuffer(32);
                expect(memory instanceof ArrayBuffer).toBeFalse();
                expect(Object.prototype.toString.call(memory)).toBe("[object SharedArrayBuffer]");
                const a = new Int32Array(memory);
                const b = new Int32Array(memory);
                expect(Atomics.store(a, 0, 7)).toBe(7);
                expect(Atomics.add(b, 0, 4)).toBe(7);
                expect(Atomics.load(a, 0)).toBe(11);
                expect(memory.byteLength).toBe(32);
                expect(() => mock.module(SharedArrayBuffer, () => ({}))).toThrow("module name string");
            });
        """, 1, runs=2, args=("--hot",))
