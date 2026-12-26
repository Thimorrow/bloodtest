"""Timer ownership and callback deadlines in a configured Vitest VM."""

import unittest

if __package__:
    from .test_vite_native import ViteProject
else:
    from test_vite_native import ViteProject


class VitestTimers(ViteProject, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.write("vite.config.ts", "export default { test: { globals: true } }")

    def test_only_dispose_background_work_after_cleanup(self):
        self.write("file.test.ts", """
          let fired = false
          beforeAll(() => {
            setInterval(() => {}, 8000)
            setTimeout(() => {}, 60000)
          })
          test("schedule", () => {
            setTimeout(() => { fired = true }, 5)
          })
          afterAll(async () => {
            await new Promise(resolve => setTimeout(resolve, 25))
            expect(fired).toBe(true)
          })
        """)
        self.cli()
        self.cli(stdin=True)

    def test_pending_callback_cannot_be_mistaken_for_a_finished_file(self):
        for callback in ("test('still running', wait, 0)", "afterAll(wait)"):
            with self.subTest(callback):
                self.write("file.test.ts", f"""
                  const wait = () => new Promise(resolve => setTimeout(resolve, 60000))
                  test("registered", () => {{}})
                  {callback}
                """)
                error = self.cli(passed=0, failed=1)["errors"][0]
                self.assertIn("Timer queue exceeded", error)

    def test_immediate_failures_survive_teardown(self):
        for schedule, message in (
            ("process.nextTick(fail)", "late error"),
            ("setImmediate(fail)", "late error"),
            ("setTimeout(fail, 0)", "late error"),
            ("setTimeout(async () => fail(), 1)", "Unhandled promise rejection"),
            ("setInterval(fail, 1)", "late error"),
        ):
            with self.subTest(schedule):
                self.write("file.test.ts", f"""
                  const fail = () => {{ throw Error("late error") }}
                  test("cleanup", () => {{ setTimeout(() => {{}}, 60000) }})
                  afterAll(() => {{ {schedule} }})
                """)
                self.assertIn(message, self.cli(passed=0, failed=1)["errors"][0])

    def test_slow_callback_still_fails_with_background_work(self):
        self.write("file.test.ts", """
          afterAll(() => { setTimeout(() => {}, 60000) })
          test("slow", {timeout: 3}, async () => {
            await new Promise(resolve => setTimeout(resolve, 25))
          })
          test("next", () => expect(2 + 2).toBe(4))
        """)
        self.assertIn("Test timed out in 3ms", self.cli(failed=1)["errors"][0])

    def test_time_is_budgeted_per_callback(self):
        # Use real timers. The VM's monotonic clock deliberately ignores fake timers.
        self.write("file.test.ts", """
          const wait = () => new Promise(resolve => setTimeout(resolve, 2600))
          beforeAll(wait, 10000)
          test("separate budget", wait, 10000)
          test("new budget", () => expect(1).toBe(1))
        """)
        self.cli(passed=2)
