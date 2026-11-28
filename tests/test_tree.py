import unittest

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
    NO_WATER,
    build_tree,
    compute_subtree,
    diff,
    snapshot_subtree,
)


class TreeTests(unittest.TestCase):
    def setUp(self):
        self.pipes = build_tree([
            {"id": "city", "name": "City", "level": 0, "parentId": None},
            {"id": "tibanga", "name": "Tibanga", "level": 1, "parentId": "city"},
            {"id": "zone-1", "name": "Zone 1", "level": 2, "parentId": "tibanga"},
            {"id": "zone-2", "name": "Zone 2", "level": 2, "parentId": "tibanga"},
            {"id": "sanmiguel", "name": "San Miguel", "level": 1, "parentId": "city"},
            {"id": "sanmiguel-zone-1", "name": "San Miguel Zone 1", "level": 2, "parentId": "sanmiguel"},
        ])
        self.city = self.pipes["city"]
        self.tibanga = self.pipes["tibanga"]
        self.zone_1 = self.pipes["zone-1"]
        self.zone_2 = self.pipes["zone-2"]
        self.sanmiguel = self.pipes["sanmiguel"]
        compute_subtree(self.city, FULL, None)

    def test_builds_parent_child_links_and_propagates_closures(self):
        self.assertIs(self.zone_1.parent, self.tibanga)
        self.tibanga.state = CLOSED
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        self.assertEqual(self.tibanga.effective, NO_WATER)
        self.assertEqual(self.zone_1.cause, self.tibanga)
        self.assertEqual(self.zone_2.effective, NO_WATER)
        self.assertEqual(self.sanmiguel.effective, FULL)
        self.city.state = CLOSED
        compute_subtree(self.city, FULL, None)
        self.assertTrue(all(pipe.effective == NO_WATER for pipe in self.pipes.values()))

    def test_reopening_parent_preserves_closed_zone(self):
        self.zone_1.state = CLOSED
        compute_subtree(self.city, FULL, None)
        self.tibanga.state = CLOSED
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        self.tibanga.state = OPEN
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        self.assertEqual(self.zone_1.effective, NO_WATER)
        self.assertEqual(self.zone_1.cause, self.zone_1)
        self.assertEqual(self.zone_2.effective, FULL)

    def test_partial_levels_use_the_lowest_open_level(self):
        self.tibanga.state = PARTIALLY_OPEN
        self.tibanga.partial_level = LEVEL_2
        self.zone_1.state = PARTIALLY_OPEN
        self.zone_1.partial_level = LEVEL_1
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        self.assertEqual(self.zone_1.effective, LEVEL_1)
        self.assertEqual(self.zone_2.effective, LEVEL_2)

    def test_scheduled_shutdown_keeps_water_flowing(self):
        self.tibanga.state = SCHEDULED_SHUTDOWN
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        self.assertEqual(self.zone_1.effective, FULL)
        before = snapshot_subtree(self.tibanga)
        self.tibanga.state = OPEN
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        self.assertEqual(diff(before, snapshot_subtree(self.tibanga), self.pipes), [])

    def test_diff_includes_repair_stage_and_eta_changes(self):
        before = snapshot_subtree(self.tibanga)
        self.tibanga.state = CLOSED
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        closed = snapshot_subtree(self.tibanga)
        self.assertEqual(len(diff(before, closed, self.pipes)), 2)

        self.tibanga.state = UNDER_REPAIR
        self.tibanga.eta = "tomorrow"
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        repairing = snapshot_subtree(self.tibanga)
        changes = diff(closed, repairing, self.pipes)
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0]["before"], (NO_WATER, CLOSED, None))
        self.assertEqual(changes[0]["after"], (NO_WATER, UNDER_REPAIR, "tomorrow"))
        self.assertEqual(changes[0]["cause_pipe_id"], "tibanga")

    def test_diff_includes_eta_only_changes(self):
        self.tibanga.state = UNDER_REPAIR
        self.tibanga.eta = "tomorrow"
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        before = snapshot_subtree(self.tibanga)
        self.tibanga.eta = "Friday"
        compute_subtree(self.tibanga, self.city.effective, self.city.cause)
        changes = diff(before, snapshot_subtree(self.tibanga), self.pipes)
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0]["before"], (NO_WATER, UNDER_REPAIR, "tomorrow"))
        self.assertEqual(changes[0]["after"], (NO_WATER, UNDER_REPAIR, "Friday"))

    def test_change_below_closed_ancestor_has_no_diff(self):
        self.city.state = CLOSED
        compute_subtree(self.city, FULL, None)
        before = snapshot_subtree(self.zone_1)
        self.zone_1.state = AWAITING_LEAK_TEST
        compute_subtree(self.zone_1, self.tibanga.effective, self.tibanga.cause)
        after = snapshot_subtree(self.zone_1)
        self.assertEqual(diff(before, after, self.pipes), [])


if __name__ == "__main__":
    unittest.main()
