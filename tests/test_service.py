import unittest

from core.email_queue import EmailQueue
from core.state_machine import (
    CLOSED,
    OPEN,
    PARTIALLY_OPEN,
    SCHEDULED_SHUTDOWN,
    UNDER_REPAIR,
)
from core.tree import FULL, LEVEL_3, NO_WATER, build_tree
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
        self.queue = EmailQueue()
        self.log = []
        self.service = StatusService(self.pipes, self.subscribers, self.queue, self.log)

    def queued_items(self):
        items = []
        while not self.queue.is_empty():
            items.append(self.queue.dequeue())
        return items

    def test_subscriber_index_updates_and_only_accepts_puroks(self):
        self.service.register_subscriber("zone-1", " Resident@Example.com ")
        self.assertEqual(
            self.subscribers["zone-1"],
            ["one@example.com", "resident@example.com"],
        )
        with self.assertRaisesRegex(ValueError, "Only purok"):
            self.service.register_subscriber("tibanga", "resident@example.com")
        self.service.unregister_subscriber("zone-1", "RESIDENT@example.com")
        self.assertEqual(self.subscribers["zone-1"], ["one@example.com"])
        self.subscribers["zone-2"].clear()
        self.service.register_subscriber("zone-2", "resident@example.com")
        self.service.unregister_subscriber("zone-2", "resident@example.com")
        self.assertNotIn("zone-2", self.subscribers)

    def test_closing_branch_diffs_and_notifies_only_affected_zones(self):
        changes = self.service.change_pipe_status("tibanga", CLOSED, "Main repair")
        self.assertEqual([change["purok_id"] for change in changes], ["zone-1", "zone-2"])
        items = self.queued_items()
        self.assertEqual([item["to"] for item in items], ["one@example.com", "two@example.com"])
        self.assertEqual(items[0]["cause_pipe_id"], "tibanga")
        self.assertEqual(self.log[0]["from_state"], OPEN)
        self.assertEqual(self.log[0]["to_state"], CLOSED)

    def test_invalid_transition_does_not_change_pipe_log_or_queue(self):
        with self.assertRaisesRegex(ValueError, "transition"):
            self.service.change_pipe_status("tibanga", UNDER_REPAIR, "Repair")
        self.assertEqual(self.pipes["tibanga"].state, OPEN)
        self.assertEqual(self.log, [])
        self.assertTrue(self.queue.is_empty())

    def test_exact_repeat_is_a_no_op(self):
        self.service.change_pipe_status("tibanga", CLOSED, "Repair", eta="Friday")
        self.queued_items()
        changes = self.service.change_pipe_status("tibanga", CLOSED, "Repair", eta="Friday")
        self.assertEqual(changes, [])
        self.assertEqual(len(self.log), 1)
        self.assertTrue(self.queue.is_empty())

    def test_repair_stage_and_eta_updates_are_notified(self):
        self.service.change_pipe_status("tibanga", CLOSED, "Leak")
        self.queued_items()
        changes = self.service.change_pipe_status(
            "tibanga", UNDER_REPAIR, "Crew repairing", eta="Friday"
        )
        self.assertEqual(len(changes), 2)
        self.assertTrue(all(change["before"][0] == NO_WATER for change in changes))
        items = self.queued_items()
        self.assertEqual([item["kind"] for item in items], ["under_repair", "under_repair"])
        self.assertEqual(items[0]["eta"], "Friday")

        changes = self.service.change_pipe_status(
            "tibanga", UNDER_REPAIR, "Crew repairing", eta="Saturday"
        )
        self.assertEqual(len(changes), 2)
        self.assertEqual(self.queued_items()[0]["eta"], "Saturday")

    def test_scheduled_shutdown_and_cancellation_notify_without_status_diff(self):
        scheduled = self.service.change_pipe_status(
            "tibanga", SCHEDULED_SHUTDOWN, "Valve work",
            eta="Friday", scheduled_start="Thursday",
        )
        self.assertEqual(scheduled, [])
        self.assertEqual(self.pipes["zone-1"].effective, FULL)
        self.assertEqual(
            [item["kind"] for item in self.queued_items()],
            ["shutdown_scheduled", "shutdown_scheduled"],
        )

        cancelled = self.service.change_pipe_status(
            "tibanga", OPEN, "Cancelled", eta="Friday", scheduled_start="Thursday"
        )
        self.assertEqual(cancelled, [])
        self.assertIsNone(self.pipes["tibanga"].eta)
        self.assertIsNone(self.pipes["tibanga"].scheduled_start)
        self.assertEqual(
            [item["kind"] for item in self.queued_items()],
            ["shutdown_called_off", "shutdown_called_off"],
        )

    def test_scheduled_shutdown_closes_manually_with_normal_diff(self):
        self.service.change_pipe_status(
            "tibanga", SCHEDULED_SHUTDOWN, "Valve work",
            eta="Friday", scheduled_start="Thursday",
        )
        self.queued_items()
        changes = self.service.change_pipe_status("tibanga", CLOSED, "Work started")
        self.assertEqual(len(changes), 2)
        self.assertEqual(
            [item["kind"] for item in self.queued_items()],
            ["closed", "closed"],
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
        self.service.change_pipe_status(
            "zone-1", PARTIALLY_OPEN, "Testing pressure", level_or_turns=24
        )
        self.assertEqual(self.pipes["zone-1"].partial_level, LEVEL_3)
        self.assertEqual(self.pipes["zone-1"].effective, LEVEL_3)
        self.queued_items()

        self.service.change_pipe_status(
            "zone-1", PARTIALLY_OPEN, "Fully open", level_or_turns=34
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

    def test_invalid_partial_turns_do_not_mutate_pipe(self):
        self.service.change_pipe_status("zone-1", CLOSED, "Leak")
        self.queued_items()
        with self.assertRaisesRegex(ValueError, "turns"):
            self.service.change_pipe_status(
                "zone-1", PARTIALLY_OPEN, "Testing", level_or_turns=35
            )
        self.assertEqual(self.pipes["zone-1"].state, CLOSED)
        self.assertEqual(len(self.log), 1)
        self.assertTrue(self.queue.is_empty())


if __name__ == "__main__":
    unittest.main()
