import unittest

from core.log_search import range_query


class LogSearchTests(unittest.TestCase):
    def setUp(self):
        self.entries = [
            {"id": 1, "timestamp": "2026-01-01T09:00:00"},
            {"id": 2, "timestamp": "2026-01-01T10:00:00"},
            {"id": 3, "timestamp": "2026-01-01T10:00:00"},
            {"id": 4, "timestamp": "2026-01-01T11:00:00"},
        ]

    def test_includes_both_boundary_timestamps_and_ties(self):
        self.assertEqual(
            [entry["id"] for entry in range_query(
                self.entries, "2026-01-01T10:00:00", "2026-01-01T10:00:00"
            )],
            [2, 3],
        )

    def test_returns_empty_for_empty_or_reversed_ranges(self):
        self.assertEqual(
            range_query(self.entries, "2026-01-01T09:30:00", "2026-01-01T09:45:00"),
            [],
        )
        self.assertEqual(
            range_query(self.entries, "2026-01-01T11:00:00", "2026-01-01T09:00:00"),
            [],
        )

    def test_returns_empty_when_range_is_past_end(self):
        self.assertEqual(
            range_query(self.entries, "2026-01-02T00:00:00", None),
            [],
        )

    def test_returns_empty_when_range_ends_before_first_entry(self):
        self.assertEqual(
            range_query(self.entries, None, "2025-12-31T23:59:59"),
            [],
        )

    def test_handles_single_entry(self):
        entry = {"id": 1, "timestamp": "2026-01-01T10:00:00"}
        self.assertEqual(
            range_query([entry], "2026-01-01T10:00:00", "2026-01-01T10:00:00"),
            [entry],
        )

    def test_handles_empty_entries(self):
        self.assertEqual(range_query([], None, None), [])
        self.assertEqual(
            range_query([], "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
            [],
        )

    def test_optional_bounds(self):
        self.assertEqual(range_query(self.entries, None, None), self.entries)
        self.assertEqual(
            [entry["id"] for entry in range_query(
                self.entries, None, "2026-01-01T10:00:00"
            )],
            [1, 2, 3],
        )
        self.assertEqual(
            [entry["id"] for entry in range_query(
                self.entries, "2026-01-01T10:00:00", None
            )],
            [2, 3, 4],
        )


if __name__ == "__main__":
    unittest.main()