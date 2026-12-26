"""Jest DOM selection must fail closed when no project DOM is installed."""

import unittest

if __package__:
    from . import jest_native
else:
    import jest_native


class JestEnvironment(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_environment_is_selected_per_file(self):
        self.write("jest.config.ts", "export default {testEnvironment:'jest-environment-jsdom'};")
        self.write("node.test.js", """
            /** @jest-environment node */
            test('no DOM requested', () => expect(typeof document).toBe('undefined'));
        """)
        self.check(1)
        self.write("dom.test.ts", "test('no fallback',()=>console.log('ran'));")
        report = self.check(0, 1, files=0)
        self.assertIn("requires a locally installed jsdom", report["errors"][0])
        self.assertEqual(report["logs"], [])

    def test_script_execution_and_resource_loading_rejected_before_collection(self):
        source = self.write("dom.test.mjs", "")
        for option in ['"resources":"usable"', '"runScripts":"dangerously"', '"storageQuota":-1']:
            source.write_text("/**\n * @jest-environment jsdom\n * @jest-environment-options {" + option +
                              "}\n */\ntest('no fallback', () => console.log('ran'));")
            report = self.check(0, 1, files=0)
            self.assertIn("testEnvironmentOptions", report["errors"][0])
            self.assertEqual(report["logs"], [])


if __name__ == "__main__":
    unittest.main()
