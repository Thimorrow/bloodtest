"""Direct global defines in native Vitest projects."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class GlobalDefines(ViteProject, unittest.TestCase):
    def test_project_modes_and_repair(self):
        config = """
          export default {test:{setupFiles:['./setup.ts'],projects:[
            {extends:true,test:{name:'async',provide:{sync:false}},
             define:{'global.YUP_USE_SYNC':false}},
            {extends:true,test:{name:'sync',provide:{sync:true}},
             define:{'global.YUP_USE_SYNC':true}}
          ]},define:{'globalThis.$label':JSON.stringify('test')}}
        """
        self.write("vitest.config.ts", config)
        self.write("setup.ts", "globalThis.fromSetup = global.YUP_USE_SYNC")
        self.write("mode.ts", "export const sync = global.YUP_USE_SYNC")
        self.write("mode.test.ts", """
          import {test, expect, inject} from 'vitest'
          import {sync} from './mode'
          test('mode', () => {
            expect(sync).toBe(inject('sync'))
            expect(globalThis.fromSetup).toBe(sync)
            expect(globalThis.$label).toBe('test')
            expect(((global) => global.YUP_USE_SYNC)({YUP_USE_SYNC:42})).toBe(42)
          })
        """)
        report = self.session()
        report(2)
        self.write("vitest.config.ts", config.replace("SYNC':true", "SYNC':false"))
        self.assertIn("[sync]", report(1, 1)["errors"][0])
        self.write("vitest.config.ts", config)
        report(2)

    def test_reject_unsupported_defines(self):
        for key, value in [
            ("global.", "1"), ("global.a.b", "1"), ("global.bad-key", "1"),
            ("globalThis.__proto__", "{}"), ("global.constructor", "1"),
            ("globalThis.prototype", "1"), ("global.flag", "'window.flag'"),
        ]:
            with self.subTest(key=key):
                self.write("vitest.config.ts", f"export default {{define:{{'{key}':{value}}}}}")
                result = self.cli(passed=0, failed=1)
                self.assertIn(f'define["{key}"]', result["errors"][0])
