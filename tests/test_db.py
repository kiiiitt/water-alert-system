import json
import tempfile
import unittest
from pathlib import Path

import db
from core.state_machine import CLOSED
from core.tree import build_tree


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "test.db"
        self.seed_path = Path(self.temp_dir.name) / "seed.json"
        self.write_seed([
            {"id": "city", "name": "City", "level": 0, "parentId": None, "coordinates": []},
            {"id": "zone", "name": "Zone", "level": 2, "parentId": "city", "coordinates": [[1, 2]]},
            {"id": "zone-2", "name": "Zone 2", "level": 2, "parentId": "city", "coordinates": []},
        ])

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_seed(self, records):
        with self.seed_path.open("w", encoding="utf-8") as seed_file:
            json.dump(records, seed_file)

    def test_seed_loads_only_when_pipes_table_is_empty(self):
        db.initialize(self.database_path, self.seed_path)
        self.assertEqual(
            [pipe["id"] for pipe in db.load_pipes(self.database_path)],
            ["city", "zone", "zone-2"],
        )
        self.write_seed([{"id": "replacement", "name": "Replacement", "level": 0}])
        db.initialize(self.database_path, self.seed_path)
        self.assertEqual(
            [pipe["id"] for pipe in db.load_pipes(self.database_path)],
            ["city", "zone", "zone-2"],
        )

    def test_restart_syncs_seed_coordinates_without_touching_status(self):
        db.initialize(self.database_path, self.seed_path)
        pipes = build_tree(db.load_pipes(self.database_path))
        pipes["zone"].state = CLOSED
        pipes["zone"].reason = "Repair"
        db.save_pipe(pipes["zone"], self.database_path)

        self.write_seed([
            {"id": "city", "name": "City", "level": 0, "parentId": None},
            {"id": "zone", "name": "Zone", "level": 2, "parentId": "city",
             "coordinates": [[8.24, 124.24], [8.25, 124.25]],
             "valve_coordinates": [8.24, 124.24]},
            {"id": "unknown", "name": "Unknown", "level": 2, "parentId": "city",
             "coordinates": [[0, 0]]},
        ])
        db.initialize(self.database_path, self.seed_path)

        stored = {pipe["id"]: pipe for pipe in db.load_pipes(self.database_path)}
        self.assertEqual(list(stored), ["city", "zone", "zone-2"])
        self.assertEqual(stored["zone"]["coordinates"], [[8.24, 124.24], [8.25, 124.25]])
        self.assertEqual(stored["zone"]["valve_coordinates"], [8.24, 124.24])
        self.assertEqual(stored["zone"]["state"], CLOSED)
        self.assertEqual(stored["zone"]["reason"], "Repair")
        # no coordinate keys in seed -> keep stored values
        self.assertEqual(stored["city"]["coordinates"], [])
        self.assertEqual(stored["zone-2"]["coordinates"], [])

    def test_save_change_persists_pipe_and_log_together(self):
        db.initialize(self.database_path, self.seed_path)
        pipes = build_tree(db.load_pipes(self.database_path))
        pipe = pipes["zone"]
        pipe.state = CLOSED
        pipe.reason = "Repair"
        entry = {
            "id": 1,
            "timestamp": "2026-01-01T00:00:00+00:00",
            "pipe_id": "zone",
            "from_state": "OPEN",
            "to_state": CLOSED,
            "level": None,
            "reason": "Repair",
            "eta": None,
            "cause_pipe_id": "zone",
            "admin_id": "admin",
        }
        db.save_change(pipe, entry, self.database_path)
        stored_pipe = db.load_pipes(self.database_path)[1]
        self.assertEqual(stored_pipe["state"], CLOSED)
        self.assertEqual(stored_pipe["coordinates"], [[1, 2]])
        self.assertEqual(db.load_log(self.database_path), [entry])

    def test_append_log_returns_id_and_loads_in_id_order(self):
        db.initialize(self.database_path, self.seed_path)
        second = {
            "timestamp": "2026-01-01T01:00:00",
            "pipe_id": "zone",
            "from_state": "CLOSED",
            "to_state": "OPEN",
        }
        first = {
            "timestamp": "2026-01-01T00:00:00",
            "pipe_id": "zone",
            "from_state": "OPEN",
            "to_state": "CLOSED",
        }
        first_id = db.append_log(first, self.database_path)
        second_id = db.append_log(second, self.database_path)
        self.assertEqual(first_id, 1)
        self.assertEqual(second_id, 2)
        loaded = db.load_log(self.database_path)
        self.assertEqual([entry["id"] for entry in loaded], [1, 2])
        self.assertEqual(loaded[0]["pipe_id"], "zone")

    def test_subscribers_are_normalized_loaded_and_removed_by_token(self):
        db.initialize(self.database_path, self.seed_path)
        token = db.add_subscriber(
            " Resident@Example.COM ", "zone", self.database_path
        )
        self.assertTrue(token)
        self.assertEqual(
            db.get_subscribers("zone", self.database_path),
            ["resident@example.com"],
        )
        self.assertEqual(
            db.load_subscribers(self.database_path),
            {"zone": ["resident@example.com"]},
        )
        self.assertEqual(
            db.load_subscriber_tokens(self.database_path),
            {"zone": {"resident@example.com": token}},
        )
        self.assertEqual(
            db.remove_subscriber(token, self.database_path),
            ("zone", "resident@example.com"),
        )
        self.assertEqual(db.get_subscribers("zone", self.database_path), [])
        self.assertEqual(db.load_subscriber_tokens(self.database_path), {})
        self.assertIsNone(db.remove_subscriber(token, self.database_path))

    def test_duplicate_subscriber_pair_is_rejected(self):
        db.initialize(self.database_path, self.seed_path)
        db.add_subscriber("resident@example.com", "zone", self.database_path)
        with self.assertRaisesRegex(ValueError, "Already subscribed"):
            db.add_subscriber(
                " Resident@Example.com ", "zone", self.database_path
            )
        db.add_subscriber("resident@example.com", "zone-2", self.database_path)
        self.assertEqual(len(db.get_subscribers("zone", self.database_path)), 1)

    def test_subscriber_email_and_purok_are_validated(self):
        db.initialize(self.database_path, self.seed_path)
        with self.assertRaisesRegex(ValueError, "valid email"):
            db.add_subscriber("resident-at-example", "zone", self.database_path)
        with self.assertRaisesRegex(ValueError, "Purok"):
            db.add_subscriber("resident@example.com", " ", self.database_path)
        with self.assertRaisesRegex(ValueError, "Only purok"):
            db.add_subscriber("resident@example.com", "city", self.database_path)
        with self.assertRaisesRegex(ValueError, "Only purok"):
            db.add_subscriber("resident@example.com", "unknown", self.database_path)


if __name__ == "__main__":
    unittest.main()
