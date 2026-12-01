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
        ])

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_seed(self, records):
        with self.seed_path.open("w", encoding="utf-8") as seed_file:
            json.dump(records, seed_file)

    def test_seed_loads_only_when_pipes_table_is_empty(self):
        db.initialize(self.database_path, self.seed_path)
        self.assertEqual([pipe["id"] for pipe in db.load_pipes(self.database_path)], ["city", "zone"])
        self.write_seed([{"id": "replacement", "name": "Replacement", "level": 0}])
        db.initialize(self.database_path, self.seed_path)
        self.assertEqual([pipe["id"] for pipe in db.load_pipes(self.database_path)], ["city", "zone"])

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


if __name__ == "__main__":
    unittest.main()
