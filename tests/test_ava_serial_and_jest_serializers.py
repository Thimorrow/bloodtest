"""Package-level AVA scheduling and configured Jest serializer registration."""

import json
import unittest

if __package__:
    from . import jest_native
else:
    import jest_native


class NativePackageConfig(unittest.TestCase):
    setUp = jest_native.NativeJest.setUp
    write = jest_native.NativeJest.write
    check = jest_native.NativeJest.check

    def test_ava_nearest_package_controls_overlap(self):
        self.write("package.json", '{"ava":{"serial":true}}')
        file = self.write("nested/tests/order.test.js", """
            import test from 'ava';
            const events = [];
            test('first', async t => {
              events.push('start');
              await new Promise(resolve => setTimeout(resolve, 1));
              events.push('end');
              t.pass();
            });
            test.serial('explicit', t => { events.push('serial'); t.pass(); });
            test('second', t => { events.push('second'); t.pass(); });
            test.after(t => t.deepEqual(events, EXPECTED));
        """)
        source = file.read_text()
        for pkg, order in [
            (None, ['start', 'end', 'serial', 'second']),
            ({}, ['serial', 'start', 'second', 'end']),
            ({"ava": {"serial": False}}, ['serial', 'start', 'second', 'end']),
            ({"ava": {"serial": "true"}}, ['serial', 'start', 'second', 'end']),
        ]:
            with self.subTest(pkg=pkg):
                if pkg is not None:
                    self.write("nested/package.json", json.dumps(pkg))
                file.write_text(source.replace("EXPECTED", json.dumps(order)))
                self.check(3, globals=False, args=(file,))

    def test_jest_serializer_precedence_and_exports(self):
        self.write("jest.config.js", """
            module.exports = {
              injectGlobals: false,
              setupFiles: ['./early.js'],
              snapshotSerializers: ['<rootDir>/local.js', 'raw/always'],
              setupFilesAfterEnv: ['./late.js'],
            };
        """)
        self.write("early.js", """
            globalThis.plugins = [];
            const {expect} = require('@jest/globals');
            expect.addSnapshotSerializer = plugin => plugins.unshift(plugin.name);
        """)
        self.write("local.js", "export default {name: 'local'};")
        self.write("node_modules/raw/always.js", "module.exports = {name: 'raw'};")
        self.write("late.js", """
            const {expect} = require('@jest/globals');
            expect.addSnapshotSerializer({name: 'late'});
        """)
        self.write("case.test.js", """
            import {expect, test} from '@jest/globals';
            test('order', () => expect(plugins).toEqual(['late', 'local', 'raw']));
        """)
        self.check(1)

    def test_invalid_serializer_stops_collection(self):
        self.write("case.test.js", "throw Error('unexpected collection');")
        for value in [["missing-plugin"], [42]]:
            self.write("jest.config.json", json.dumps({"snapshotSerializers": value}))
            error = self.check(0, 1, files=0)["errors"][0]
            self.assertIn("snapshotSerializers", error)
            self.assertNotIn("unexpected collection", error)
