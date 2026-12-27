"""Native hash capability reporting follows the existing digest registry."""

import unittest

if __package__:
    from . import test_host
else:
    import test_host


class CryptoMetadata(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_hash_names_match_the_existing_implementations(self):
        self.check("""
          import {getHashes, createHash} from "node:crypto";
          test("report only available algorithms and return a fresh array", () => {
            const names = getHashes();
            expect(names).toEqual(["md5","sha1","sha224","sha256","sha384","sha512"]);
            for (const name of names) expect(createHash(name).update("test").digest().length).toBeGreaterThan(0);
            names.push("unsupported");
            expect(require("crypto").getHashes().includes("unsupported")).toBe(false);
            expect(() => createHash("unsupported")).toThrow("Unsupported digest");
          });
        """, passed=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
