import unittest
from manual_control import active, create_override, eligible


class ManualControlTests(unittest.TestCase):
    def setUp(self):
        self.unit = dict(room=1, automatic=True, sample=False, bound_board="board1")
        self.status = dict(online=True, connected=True, kind="esp32", warning="",
                           board="board1", connection="session1", session="session1", pending=None)
        self.flags = dict(monitor_only=False, audit_paused=False)
        self.baseline = (1, "profile", 1)

    def make(self, target=True, duration=300):
        return create_override(self.unit, self.status, self.baseline, target,
                               duration, 100, "rev1", **self.flags)

    def test_targets(self):
        for target in (True, False):
            self.assertIs(self.make(target).target, target)

    def test_expiry(self):
        override = self.make()
        self.assertTrue(active(override, self.unit, self.status, self.baseline, 399, **self.flags))
        self.assertFalse(active(override, self.unit, self.status, self.baseline, 400, **self.flags))

    def test_invalid_duration_and_target(self):
        for target, duration in [(True, 0), (True, 301), (True, True), (1, 10)]:
            with self.subTest(target=target, duration=duration):
                with self.assertRaises(ValueError):
                    self.make(target, duration)

    def test_reject_ineligible(self):
        for key, value in [("online", False), ("connected", False), ("kind", "bench"),
                           ("kind", "sim"), ("warning", "fault"), ("board", "other"),
                           ("connection", ""), ("session", "")]:
            with self.subTest(key=key, value=value):
                self.assertFalse(eligible(self.unit, dict(self.status, **{key: value}), **self.flags))
        for key, value in [("automatic", False), ("sample", True), ("bound_board", "")]:
            self.assertFalse(eligible(dict(self.unit, **{key: value}), self.status, **self.flags))
        for key in self.flags:
            self.assertFalse(eligible(self.unit, self.status, **dict(self.flags, **{key: True})))

    def test_invalidate_changed_context(self):
        override = self.make()
        for unit, status, baseline in [
            (dict(self.unit, room=2), self.status, self.baseline),
            (self.unit, dict(self.status, connection="session2"), self.baseline),
            (self.unit, self.status, (1, "profile", 2)),
            (self.unit, dict(self.status, online=False), self.baseline),
        ]:
            self.assertFalse(active(override, unit, status, baseline, 101, **self.flags))


if __name__ == "__main__":
    unittest.main()
