import unittest

from core.state_machine import (
    AWAITING_LEAK_TEST,
    CLOSED,
    OPEN,
    PARTIALLY_OPEN,
    SCHEDULED_SHUTDOWN,
    TRANSITIONS,
    UNDER_REPAIR,
    blocks,
    validate,
)


class StateMachineTests(unittest.TestCase):
    def test_allowed_transitions(self):
        for from_state, to_states in TRANSITIONS.items():
            for to_state in to_states:
                with self.subTest(from_state=from_state, to_state=to_state):
                    self.assertIsNone(validate(from_state, to_state))

    def test_illegal_transitions(self):
        for from_state, to_state in (
            (UNDER_REPAIR, OPEN),
            (OPEN, UNDER_REPAIR),
            (AWAITING_LEAK_TEST, OPEN),
            (OPEN, PARTIALLY_OPEN),
        ):
            with self.subTest(from_state=from_state, to_state=to_state):
                with self.assertRaisesRegex(ValueError, "transition"):
                    validate(from_state, to_state)

    def test_blocks_only_non_flowing_states(self):
        for state in (CLOSED, UNDER_REPAIR, AWAITING_LEAK_TEST):
            with self.subTest(state=state):
                self.assertTrue(blocks(state))
        for state in (OPEN, SCHEDULED_SHUTDOWN, PARTIALLY_OPEN):
            with self.subTest(state=state):
                self.assertFalse(blocks(state))


if __name__ == "__main__":
    unittest.main()
