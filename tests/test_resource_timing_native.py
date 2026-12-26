"""Resource timing from local measurements, with no network requests."""

import json
import subprocess
import unittest

if __package__:
    from . import test_host
else:
    import test_host


class ResourceTiming(unittest.TestCase):
    setUp = test_host.Host.setUp
    check = test_host.Host.check

    def test_timeline_and_resource_properties_against_node(self):
        source = """
          const hooks = require("node:perf_hooks");
          const perf = hooks.performance;
          function results() {
            perf.clearResourceTimings();
            const timing = {
              startTime:5, endTime:45, postRedirectStartTime:9, redirectStartTime:6,
              redirectEndTime:8, finalServiceWorkerStartTime:10,
              finalNetworkRequestStartTime:20, finalNetworkResponseStartTime:31,
              firstInterimNetworkResponseStartTime:23, encodedBodySize:12, decodedBodySize:42,
              finalConnectionTimingInfo:{domainLookupStartTime:11, domainLookupEndTime:12,
                connectionStartTime:13, connectionEndTime:16, secureConnectionStartTime:15,
                ALPNNegotiatedProtocol:"h2"}
            };
            const body = {contentType:"text/plain",contentEncoding:"br"};
            const mark = perf.markResourceTiming;
            const first = mark(timing, "https://example.test/a", "fetch", globalThis, "", body, 200);
            const second = mark({...timing,startTime:0}, "https://example.test/b", "script",
                                globalThis, "local", body, 304, "cache");
            const opaque = mark({startTime:3,endTime:10,encodedBodySize:0,decodedBodySize:0,
              finalConnectionTimingInfo:null,finalNetworkResponseStartTime:0},
              "https://example.test/a","fetch",globalThis,"","",0);
            const snapshot = perf.getEntriesByType("resource");
            const out = [perf === performance, first instanceof hooks.PerformanceEntry,
              first instanceof hooks.PerformanceResourceTiming, JSON.stringify(first),
              JSON.stringify(second), JSON.stringify(opaque), Object.keys(first),
              Object.prototype.toString.call(first), snapshot.map(e=>e.startTime),
              perf.getEntriesByName(first.name).map(e=>e.responseStatus),
              perf.getEntriesByName(second.name,"mark").length, perf.getEntriesByType("mark").length];
            snapshot.pop();
            out.push(perf.getEntries().length, perf.getEntries()[0]===second);
            perf.clearResourceTimings(first.name);
            out.push(perf.getEntries().map(e=>e.name));
            perf.clearResourceTimings();
            out.push(perf.getEntries().length);
            return out;
          }
        """
        ref = subprocess.check_output(
            ["node", "-e", source + "console.log(JSON.stringify(results()))"],
            text=True,
            timeout=10,
        )
        self.check(
            source + 'test("resource entries", () => expect(results()).toEqual('
            + json.dumps(json.loads(ref)) + "));",
            passed=1,
        )

    def test_invalid_inputs_and_limits(self):
        self.check("""
          const {performance:p, PerformanceEntry, PerformanceResourceTiming} = require("perf_hooks");
          test("invalid calls cannot insert partially initialized entries", () => {
            const base = {startTime:2,endTime:7,encodedBodySize:18,decodedBodySize:20};
            expect(() => new PerformanceResourceTiming()).toThrow(TypeError);
            expect(() => new PerformanceEntry()).toThrow(TypeError);
            expect(() => p.getEntriesByName()).toThrow(TypeError);
            expect(() => p.getEntriesByType()).toThrow(TypeError);
            expect(() => p.markResourceTiming(null, "url", "fetch", globalThis, "", {}, 0)).toThrow(TypeError);
            expect(() => p.markResourceTiming(base, null, "fetch", globalThis, "", {}, 0)).toThrow(TypeError);
            expect(() => p.markResourceTiming(base, "url", null, globalThis, "", {}, 0)).toThrow(TypeError);
            try {
              p.markResourceTiming(base, "url", "fetch", globalThis, "invalid", {}, 200);
              throw Error("missing rejection");
            } catch (e) { expect(e.code).toBe("ERR_INTERNAL_ASSERTION"); }
            expect(p.getEntries()).toEqual([]);
            p.setResourceTimingBufferSize(1);
            const first = p.markResourceTiming(base,"one","fetch",globalThis,"",{},200);
            const second = p.markResourceTiming(base,"two","fetch",globalThis,"local",{},304);
            expect(p.getEntries().length).toBe(1);
            expect(p.getEntries()[0]).toBe(first);
            expect(second.transferSize).toBe(0);
            p.clearResourceTimings();
            p.setResourceTimingBufferSize(250);
            expect(p.getEntries()).toEqual([]);
          });
        """, passed=1)

    def test_an_uncaught_invalid_cache_mode_fails_the_test(self):
        self.check("""
          test("invalid cache mode", () => {
            performance.markResourceTiming({startTime:0,endTime:10}, "x", "fetch", globalThis, "network");
          });
        """, failed=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
