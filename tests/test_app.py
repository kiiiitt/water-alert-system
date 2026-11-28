import json
import tempfile
import unittest
from pathlib import Path

import db
from app import create_app
from core.tree import FULL, NO_WATER


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "app.db"
        self.seed_path = Path(self.temp_dir.name) / "seed.json"
        with self.seed_path.open("w", encoding="utf-8") as seed_file:
            json.dump([
                {"id": "city", "name": "City", "level": 0, "parentId": None, "coordinates": []},
                {"id": "tibanga", "name": "Tibanga", "level": 1, "parentId": "city", "coordinates": []},
                {"id": "zone-1", "name": "Zone 1", "level": 2, "parentId": "tibanga", "coordinates": []},
                {"id": "zone-2", "name": "Zone 2", "level": 2, "parentId": "tibanga", "coordinates": []},
            ], seed_file)
        self.config = {
            "TESTING": True,
            "SECRET_KEY": "test-key",
            "ADMIN_USERNAME": "admin",
            "ADMIN_PASSWORD": "test-password",
        }
        self.app = create_app(self.database_path, self.seed_path, self.config)
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self):
        return self.client.post(
            "/api/login",
            json={"username": "admin", "password": "test-password"},
        )

    def test_public_page_and_pipe_api(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"water-alert-system", response.data)
        response.close()
        pipes = self.client.get("/api/pipes").get_json()
        self.assertEqual(len(pipes), 4)
        self.assertEqual(pipes[0]["effective"], FULL)
        self.assertFalse(self.client.get("/api/session").get_json()["is_admin"])

    def test_status_change_requires_login(self):
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Repair"},
        )
        self.assertEqual(response.status_code, 401)

    def test_admin_change_persists_and_recomputes_zones(self):
        self.assertEqual(self.login().status_code, 200)
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Repair"},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual([change["purok_id"] for change in payload["changes"]], ["zone-1", "zone-2"])
        zones = {pipe["id"]: pipe for pipe in payload["pipes"]}
        self.assertEqual(zones["zone-1"]["effective"], NO_WATER)
        self.assertEqual(len(db.load_log(self.database_path)), 1)

        restarted = create_app(self.database_path, self.seed_path, self.config)
        persisted = {
            pipe["id"]: pipe
            for pipe in restarted.test_client().get("/api/pipes").get_json()
        }
        self.assertEqual(persisted["tibanga"]["state"], "CLOSED")
        self.assertEqual(persisted["zone-2"]["effective"], NO_WATER)

    def test_bad_transition_is_reported_without_persistence(self):
        self.login()
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "UNDER_REPAIR", "reason": "Repair"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(db.load_log(self.database_path), [])
        pipes = {pipe["id"]: pipe for pipe in db.load_pipes(self.database_path)}
        self.assertEqual(pipes["tibanga"]["state"], "OPEN")

    def test_bad_optional_field_is_reported_without_persistence(self):
        self.login()
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Repair", "eta": 0},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(db.load_log(self.database_path), [])


if __name__ == "__main__":
    unittest.main()
