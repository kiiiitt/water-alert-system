import unittest

from core.email_queue import EmailQueue
from core.state_machine import (
    AWAITING_LEAK_TEST,
    CLOSED,
    OPEN,
    PARTIALLY_OPEN,
    SCHEDULED_SHUTDOWN,
    UNDER_REPAIR,
)
from core.tree import (
    FULL,
    LEVEL_1,
    LEVEL_2,
    LEVEL_3,
    NO_WATER,
    build_tree,
)
from service import StatusService


class StatusServiceTests(unittest.TestCase):
    def setUp(self):
        self.pipes = build_tree([
            {"id": "city", "name": "City", "level": 0, "parentId": None},
            {"id": "tibanga", "name": "Tibanga", "level": 1, "parentId": "city"},
            {"id": "zone-1", "name": "Zone 1", "level": 2, "parentId": "tibanga"},
            {"id": "zone-2", "name": "Zone 2", "level": 2, "parentId": "tibanga"},
            {"id": "sanmiguel", "name": "San Miguel", "level": 1, "parentId": "city"},
            {"id": "sanmiguel-zone-1", "name": "San Miguel Zone 1", "level": 2, "parentId": "sanmiguel"},
        ])
        self.subscribers = {
            "zone-1": ["one@example.com"],
            "zone-2": ["two@example.com"],
            "sanmiguel-zone-1": ["other@example.com"],
        }
        self.unsubscribe_tokens = {
            "zone-1": {"one@example.com": "token-one"},
            "zone-2": {"two@example.com": "token-two"},
            "sanmiguel-zone-1": {"other@example.com": "token-other"},
        }
        self.queue = EmailQueue()
        self.log = []
        self.service = StatusService(
            self.pipes,
            self.subscribers,
            self.queue,
            self.log,
            self.unsubscribe_tokens,
        )

    def queued_items(self):
        items = []
        while not self.queue.is_empty():
            items.append(self.queue.dequeue())
        return items

    def test_subscriber_index_updates_and_only_accepts_puroks(self):
        self.service.register_subscriber(
            "zone-1", " Resident@Example.com ", "token-resident"
        )
        self.assertEqual(
            self.subscribers["zone-1"],
            ["one@example.com", "resident@example.com"],
        )
        with self.assertRaisesRegex(ValueError, "Only purok"):
            self.service.register_subscriber(
                "tibanga", "resident@example.com", "token-invalid"
            )
        self.service.unregister_subscriber("zone-1", "RESIDENT@example.com")
        self.assertEqual(self.subscribers["zone-1"], ["one@example.com"])
        self.service.unregister_subscriber("zone-2", "two@example.com")
        self.service.register_subscriber(
            "zone-2", "resident@example.com", "token-resident"
        )
        self.service.unregister_subscriber("zone-2", "resident@example.com")
        self.assertNotIn("zone-2", self.subscribers)
        self.assertNotIn("zone-2", self.unsubscribe_tokens)

    def test_closing_branch_diffs_and_notifies_only_affected_zones(self):
        changes = self.service.change_pipe_status("tibanga", CLOSED, "Main repair")
        self.assertEqual([change["purok_id"] for change in changes], ["zone-1", "zone-2"])
        items = self.queued_items()
        self.assertEqual([item[0] for item in items], ["one@example.com", "two@example.com"])
        self.assertIn("Cause: Tibanga.", items[0][2])
        self.assertIn("/unsubscribe/token-one", items[0][2])
        self.assertIn("Zone 1", items[0][2])
        self.assertEqual(self.log[0]["from_state"], OPEN)
        self.assertEqual(self.log[0]["to_state"], CLOSED)

    def test_reopening_clears_the_previous_reason(self):
        self.service.change_pipe_status("tibanga", CLOSED, "Main repair")
        self.queued_items()

        self.service.change_pipe_status("tibanga", OPEN, "Main repair")

        self.assertEqual(self.pipes["tibanga"].reason, "")
        self.assertEqual(self.log[-1]["reason"], "")

    def test_invalid_transition_does_not_change_pipe_log_or_queue(self):
        with self.assertRaisesRegex(ValueError, "transition"):
            self.service.change_pipe_status("tibanga", UNDER_REPAIR, "Repair")
        self.assertEqual(self.pipes["tibanga"].state, OPEN)
        self.assertEqual(self.log, [])
        self.assertTrue(self.queue.is_empty())

    def test_exact_repeat_is_a_no_op(self):
        self.service.change_pipe_status(
            "tibanga", CLOSED, "Repair", eta="2026-12-03T18:00:00"
        )
        self.queued_items()
        changes = self.service.change_pipe_status(
            "tibanga", CLOSED, "Repair", eta="2026-12-03T18:00:00"
        )
        self.assertEqual(changes, [])
        self.assertEqual(len(self.log), 1)
        self.assertTrue(self.queue.is_empty())

    def test_repair_stage_and_eta_updates_are_notified(self):
        self.service.change_pipe_status("tibanga", CLOSED, "Leak")
        self.queued_items()
        changes = self.service.change_pipe_status(
            "tibanga", UNDER_REPAIR, "Crew repairing", eta="2026-12-03T18:00:00"
        )
        self.assertEqual(len(changes), 2)
        self.assertTrue(all(change["before"][0] == NO_WATER for change in changes))
        items = self.queued_items()
        self.assertEqual(
            [item[1] for item in items],
            [
                "Tibanga, Zone 1: Water service under repair",
                "Tibanga, Zone 2: Water service under repair",
            ],
        )
        self.assertIn("Dec 3, 2026, 6:00 PM", items[0][2])

        changes = self.service.change_pipe_status(
            "tibanga", UNDER_REPAIR, "Crew repairing", eta="2026-12-04T18:00:00"
        )
        self.assertEqual(len(changes), 2)
        self.assertIn("Dec 4, 2026, 6:00 PM", self.queued_items()[0][2])

    def test_scheduled_shutdown_and_cancellation_notify_without_status_diff(self):
        with self.assertRaisesRegex(ValueError, "on or after"):
            self.service.change_pipe_status(
                "tibanga", SCHEDULED_SHUTDOWN, "Invalid times",
                eta="2026-12-05T13:00:00",
                scheduled_start="2026-12-05T14:00:00",
            )
        scheduled = self.service.change_pipe_status(
            "tibanga", SCHEDULED_SHUTDOWN, "Valve work",
            eta="2026-12-05T18:00:00", scheduled_start="2026-12-05T14:00:00",
        )
        self.assertEqual(scheduled, [])
        self.assertEqual(self.pipes["zone-1"].effective, FULL)
        self.assertEqual(
            [item[1] for item in self.queued_items()],
            [
                "Tibanga, Zone 1: Planned water shutdown scheduled",
                "Tibanga, Zone 2: Planned water shutdown scheduled",
            ],
        )

        rescheduled = self.service.change_pipe_status(
            "tibanga", SCHEDULED_SHUTDOWN, "Valve work delayed",
            eta="2026-12-06T18:00:00", scheduled_start="2026-12-06T14:00:00",
        )
        self.assertEqual(rescheduled, [])
        rescheduled_emails = self.queued_items()
        self.assertEqual(
            [item[1] for item in rescheduled_emails],
            [
                "Tibanga, Zone 1: Planned water shutdown scheduled",
                "Tibanga, Zone 2: Planned water shutdown scheduled",
            ],
        )
        self.assertIn("Dec 6, 2026, 2:00 PM", rescheduled_emails[0][2])

        cancelled = self.service.change_pipe_status(
            "tibanga", OPEN, "Cancelled",
            eta="2026-12-06T18:00:00", scheduled_start="2026-12-06T14:00:00"
        )
        self.assertEqual(cancelled, [])
        self.assertIsNone(self.pipes["tibanga"].eta)
        self.assertIsNone(self.pipes["tibanga"].scheduled_start)
        self.assertEqual(
            [item[1] for item in self.queued_items()],
            [
                "Tibanga, Zone 1: Planned water shutdown called off",
                "Tibanga, Zone 2: Planned water shutdown called off",
            ],
        )

    def test_scheduled_shutdown_closes_manually_with_normal_diff(self):
        self.service.change_pipe_status(
            "tibanga", SCHEDULED_SHUTDOWN, "Valve work",
            eta="2026-12-05T18:00:00", scheduled_start="2026-12-05T14:00:00",
        )
        self.queued_items()
        changes = self.service.change_pipe_status("tibanga", CLOSED, "Work started")
        self.assertEqual(len(changes), 2)
        self.assertEqual(
            [item[1] for item in self.queued_items()],
            [
                "Tibanga, Zone 1: Water service closed",
                "Tibanga, Zone 2: Water service closed",
            ],
        )

    def test_change_below_closed_ancestor_logs_without_notifying(self):
        self.service.change_pipe_status("tibanga", CLOSED, "Tibanga repair")
        self.queued_items()
        self.service.change_pipe_status("city", CLOSED, "City repair")
        self.queued_items()
        changes = self.service.change_pipe_status("tibanga", UNDER_REPAIR, "Crew arrived")
        self.assertEqual(changes, [])
        self.assertEqual(self.pipes["zone-1"].cause.id, "city")
        self.assertEqual(len(self.log), 3)
        self.assertTrue(self.queue.is_empty())

    def test_partial_turns_map_to_levels_and_full_open(self):
        self.service.change_pipe_status("zone-1", CLOSED, "Leak")
        self.queued_items()
        cases = (
            (10, LEVEL_1),
            (20, LEVEL_2),
            (29, LEVEL_3),
        )
        for turns, expected_level in cases:
            with self.subTest(turns=turns):
                self.service.change_pipe_status(
                    "zone-1", PARTIALLY_OPEN,
                    f"Pressure test at {turns} turns",
                    level_or_turns=turns,
                )
                self.assertEqual(
                    self.pipes["zone-1"].partial_level,
                    expected_level,
                )
                self.queued_items()

        self.service.change_pipe_status(
            "zone-1", PARTIALLY_OPEN, "Fully open", level_or_turns=30
        )
        self.assertEqual(self.pipes["zone-1"].state, OPEN)
        self.assertEqual(self.pipes["zone-1"].effective, FULL)
        self.assertEqual(
            self.queued_items()[0][1],
            "Tibanga, Zone 1: Water service fully operational",
        )

    def test_thirty_turns_after_leak_test_fully_opens_pipe(self):
        self.service.change_pipe_status("zone-1", CLOSED, "Leak")
        self.service.change_pipe_status("zone-1", UNDER_REPAIR, "Crew repairing")
        self.service.change_pipe_status("zone-1", AWAITING_LEAK_TEST, "Testing")
        self.service.change_pipe_status(
            "zone-1", PARTIALLY_OPEN, "Test passed", level_or_turns=30
        )
        self.assertEqual(self.pipes["zone-1"].state, OPEN)
        self.assertEqual(self.pipes["zone-1"].effective, FULL)

    def test_reason_only_change_logs_without_email(self):
        self.service.change_pipe_status("tibanga", CLOSED, "Old reason")
        self.queued_items()
        changes = self.service.change_pipe_status("tibanga", CLOSED, "New reason")
        self.assertEqual(changes, [])
        self.assertEqual(len(self.log), 2)
        self.assertTrue(self.queue.is_empty())

    def test_leak_test_failure_uses_specific_message_kind(self):
        self.service.change_pipe_status("tibanga", CLOSED, "Leak")
        self.queued_items()
        self.service.change_pipe_status(
            "tibanga", UNDER_REPAIR, "Crew repairing", eta="2026-12-03T18:00:00"
        )
        self.queued_items()
        self.service.change_pipe_status(
            "tibanga", AWAITING_LEAK_TEST, "Testing", eta="2026-12-03T19:00:00"
        )
        self.queued_items()
        self.service.change_pipe_status(
            "tibanga", UNDER_REPAIR, "Test failed", eta="2026-12-04T18:00:00"
        )
        items = self.queued_items()
        self.assertEqual(
            items[0][1],
            "Tibanga, Zone 1: Leak test failed; repairs continue",
        )

    def test_unsubscribed_addresses_get_no_email(self):
        self.service.unregister_subscriber("zone-1", "one@example.com")
        self.service.change_pipe_status("zone-1", CLOSED, "Leak")
        self.assertTrue(self.queue.is_empty())

    def test_invalid_partial_turns_do_not_mutate_pipe(self):
        self.service.change_pipe_status("zone-1", CLOSED, "Leak")
        self.queued_items()
        with self.assertRaisesRegex(ValueError, "turns"):
            self.service.change_pipe_status(
                "zone-1", PARTIALLY_OPEN, "Testing", level_or_turns=31
            )
        self.assertEqual(self.pipes["zone-1"].state, CLOSED)
        self.assertEqual(len(self.log), 1)
        self.assertTrue(self.queue.is_empty())


if __name__ == "__main__":
    unittest.main()
