import unittest
from ota_jobs import State, transition

class TestOTAJobs(unittest.TestCase):
    def test_success_path(self):
        states = [State.QUEUED, State.PRECHECK, State.DOWNLOADING,
                  State.READY, State.ACTIVATING, State.VERIFYING, State.SUCCEEDED]
        for a, b in zip(states, states[1:]):
            self.assertEqual(transition(a, b, activation_approved=True), b)

    def test_activation_requires_approval(self):
        with self.assertRaises(ValueError):
            transition(State.READY, State.ACTIVATING)

    def test_no_skip_download(self):
        with self.assertRaises(ValueError):
            transition(State.QUEUED, State.ACTIVATING, activation_approved=True)

    def test_no_cancel_after_activation(self):
        with self.assertRaises(ValueError):
            transition(State.ACTIVATING, State.CANCELLED)

    def test_unknown_not_redispatched(self):
        self.assertEqual(transition(State.ACTIVATING, State.UNKNOWN), State.UNKNOWN)
        with self.assertRaises(ValueError):
            transition(State.UNKNOWN, State.QUEUED)

    def test_rollback(self):
        self.assertEqual(transition(State.VERIFYING, State.ROLLED_BACK), State.ROLLED_BACK)

    def test_terminal_states(self):
        for state in (State.SUCCEEDED, State.FAILED, State.CANCELLED, State.ROLLED_BACK):
            with self.assertRaises(ValueError):
                transition(state, State.QUEUED)

if __name__ == "__main__":
    unittest.main()
