import json
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import db
from app import create_app


START = datetime(2026, 1, 1, 12, 0, 0)
SEED = [
    {"id": "city", "name": "City", "level": 0, "parentId": None},
    {"id": "barangay", "name": "Barangay", "level": 1, "parentId": "city"},
    {"id": "zone-1", "name": "Zone 1", "level": 2, "parentId": "barangay"},
    {"id": "zone-2", "name": "Zone 2", "level": 2, "parentId": "barangay"},
]


class FakeClock:
    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


class VerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "verification.db"
        self.seed_path = Path(self.temp_dir.name) / "seed.json"
        with self.seed_path.open("w", encoding="utf-8") as seed_file:
            json.dump(SEED, seed_file)
        db.initialize(self.database_path, self.seed_path)
        self.clock = FakeClock()
        self.app = create_app(
            self.database_path,
            self.seed_path,
            {
                "TESTING": True,
                "SECRET_KEY": "test-key",
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": "test-password",
                "CLOCK": self.clock,
                "RESEND_COOLDOWN": timedelta(0),
            },
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def next_email(self):
        return self.app.extensions["water_alert"]["email_queue"].dequeue()

    @staticmethod
    def link_token(message):
        match = re.search(r"/verify/([A-Za-z0-9_-]+)", message)
        if match is None:
            raise AssertionError("Verification email did not contain a link")
        return match.group(1)

    def subscribe(self, email, zone="zone-1"):
        return self.client.post(
            "/api/subscribe",
            json={"email": email, "purok_id": zone},
        )

    def subscribe_and_confirm(self, email, zone="zone-1"):
        response = self.subscribe(email, zone)
        self.assertIn(response.status_code, (200, 201))
        token = self.link_token(self.next_email()[2])
        self.assertEqual(self.client.post(f"/verify/{token}").status_code, 200)
        return response.get_json()["unsubscribe_token"]

    def test_new_address_is_not_alertable_until_explicit_confirmation(self):
        response = self.subscribe("Resident@Example.com")
        self.assertEqual(response.status_code, 201)
        payload = response.get_json()
        self.assertEqual(payload["status"], "pending")
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])
        self.assertNotIn(
            "zone-1",
            self.app.extensions["water_alert"]["subscribers_by_zone"],
        )

        message = self.next_email()[2]
        token = self.link_token(message)
        with db._connection(self.database_path) as connection:
            stored_hash = connection.execute(
                "SELECT token_hash FROM email_verifications"
            ).fetchone()["token_hash"]
        self.assertNotEqual(stored_hash, token)

        landing = self.client.get(f"/verify/{token}")
        self.assertEqual(landing.status_code, 200)
        self.assertIn(b"Confirm email", landing.data)
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])

        self.client.post(
            "/api/login",
            json={"username": "admin", "password": "test-password"},
        )
        self.assertEqual(
            self.client.post(
                "/api/pipes/zone-1/status",
                json={"state": "CLOSED", "reason": "Test"},
            ).status_code,
            200,
        )
        self.assertTrue(
            self.app.extensions["water_alert"]["email_queue"].is_empty()
        )

        self.assertEqual(self.client.post(f"/verify/{token}").status_code, 200)
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["resident@example.com"],
        )
        self.assertEqual(
            self.client.post(
                "/api/pipes/zone-1/status",
                json={"state": "OPEN"},
            ).status_code,
            200,
        )
        self.assertEqual(self.next_email()[0], "resident@example.com")

    def test_expired_and_reused_links_cannot_verify(self):
        self.subscribe("resident@example.com")
        token = self.link_token(self.next_email()[2])
        self.clock.advance(hours=24, seconds=1)
        expired = self.client.post(f"/verify/{token}")
        self.assertEqual(expired.status_code, 410)
        self.assertIn(b"expired", expired.data)
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])

        fresh = self.subscribe("another@example.com")
        self.assertEqual(fresh.status_code, 201)
        fresh_token = self.link_token(self.next_email()[2])
        self.assertEqual(self.client.post(f"/verify/{fresh_token}").status_code, 200)
        self.assertEqual(self.client.post(f"/verify/{fresh_token}").status_code, 410)
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["another@example.com"],
        )

    def test_pending_repeat_replaces_link_and_verified_duplicates_are_rejected(self):
        first = self.subscribe("resident@example.com")
        old_link = self.link_token(self.next_email()[2])
        repeated = self.subscribe(" RESIDENT@example.com ")
        self.assertEqual(repeated.status_code, 200)
        new_link = self.link_token(self.next_email()[2])
        self.assertNotEqual(old_link, new_link)
        self.assertEqual(self.client.post(f"/verify/{old_link}").status_code, 410)
        self.assertEqual(self.client.post(f"/verify/{new_link}").status_code, 200)
        duplicate = self.subscribe("resident@example.com")
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [
            "resident@example.com",
        ])
        self.assertTrue(first.get_json()["unsubscribe_token"])

    def test_same_address_can_subscribe_to_two_zones(self):
        zone_one = self.subscribe_and_confirm("resident@example.com", "zone-1")
        zone_two = self.subscribe_and_confirm("resident@example.com", "zone-2")
        self.assertNotEqual(zone_one, zone_two)
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["resident@example.com"],
        )
        self.assertEqual(
            db.get_subscribers("zone-2", self.database_path),
            ["resident@example.com"],
        )

    def test_multiple_subscribers_share_zone_and_unsubscribe_independently(self):
        first = self.subscribe_and_confirm("first@example.com")
        second = self.subscribe_and_confirm("second@example.com")
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["first@example.com", "second@example.com"],
        )
        self.assertEqual(
            self.client.post(
                "/api/unsubscribe", json={"unsubscribe_token": first}
            ).status_code,
            200,
        )
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["second@example.com"],
        )
        self.assertEqual(
            db.get_subscribers("zone-2", self.database_path),
            [],
        )
        self.assertTrue(second)

    def test_email_change_keeps_old_address_until_new_address_is_confirmed(self):
        old_token = self.subscribe_and_confirm("old@example.com")
        other_token = self.subscribe_and_confirm("other@example.com")
        status_url = "/api/subscription-status"
        self.assertEqual(
            self.client.post(
                status_url, json={"unsubscribe_token": old_token}
            ).get_json()["status"],
            "active",
        )
        response = self.client.post(
            "/api/change-email",
            json={
                "unsubscribe_token": old_token,
                "email": " New@Example.com ",
            },
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.get_json()["email"], "old@example.com")
        self.assertEqual(response.get_json()["pending_email"], "new@example.com")
        self.assertEqual(
            self.client.post(
                status_url, json={"unsubscribe_token": old_token}
            ).get_json()["pending_email"],
            "new@example.com",
        )
        change_link = self.link_token(self.next_email()[2])
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["old@example.com", "other@example.com"],
        )

        verified = self.client.post(f"/verify/{change_link}")
        self.assertEqual(verified.status_code, 200)
        self.assertIn(b"new@example.com", verified.data)
        notice = self.next_email()
        self.assertEqual(notice[0], "old@example.com")
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["new@example.com", "other@example.com"],
        )
        self.assertEqual(
            db.load_subscriber_tokens(self.database_path)["zone-1"]["new@example.com"],
            old_token,
        )
        self.assertEqual(
            self.client.post(f"/verify/{change_link}").status_code,
            410,
        )
        self.assertEqual(
            self.client.post(
                status_url, json={"unsubscribe_token": old_token}
            ).get_json()["email"],
            "new@example.com",
        )
        self.client.post(
            "/api/unsubscribe", json={"unsubscribe_token": old_token}
        )
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["other@example.com"],
        )
        self.assertTrue(other_token)

    def test_expired_change_keeps_old_address_and_duplicate_change_is_refused(self):
        token = self.subscribe_and_confirm("old@example.com")
        self.subscribe_and_confirm("taken@example.com")
        duplicate = self.client.post(
            "/api/change-email",
            json={"unsubscribe_token": token, "email": "taken@example.com"},
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(self.app.extensions["water_alert"]["email_queue"].is_empty(), True)

        self.client.post(
            "/api/change-email",
            json={"unsubscribe_token": token, "email": "new@example.com"},
        )
        change_link = self.link_token(self.next_email()[2])
        self.clock.advance(hours=24, seconds=1)
        expired = self.client.post(f"/verify/{change_link}")
        self.assertEqual(expired.status_code, 410)
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["old@example.com", "taken@example.com"],
        )

    def test_unsubscribing_pending_subscription_invalidates_its_link(self):
        response = self.subscribe("resident@example.com")
        token = response.get_json()["unsubscribe_token"]
        link = self.link_token(self.next_email()[2])
        self.assertEqual(
            self.client.post(
                "/api/unsubscribe", json={"unsubscribe_token": token}
            ).status_code,
            200,
        )
        self.assertEqual(self.client.post(f"/verify/{link}").status_code, 404)
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])

    def test_legacy_subscribers_are_marked_verified_during_schema_upgrade(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.db"
        connection = sqlite3.connect(str(legacy_path))
        try:
            connection.execute(
                """
                CREATE TABLE subscribers (
                    email TEXT NOT NULL,
                    purok_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    unsubscribe_token TEXT NOT NULL UNIQUE,
                    UNIQUE (email, purok_id)
                )
                """
            )
            connection.execute(
                "INSERT INTO subscribers VALUES (?, ?, ?, ?)",
                (
                    "legacy@example.com",
                    "zone-1",
                    "2025-01-01T00:00:00",
                    "legacy-token",
                ),
            )
            connection.commit()
        finally:
            connection.close()

        db.initialize(legacy_path, self.seed_path)
        db.initialize(legacy_path, self.seed_path)
        self.assertEqual(
            db.get_subscribers("zone-1", legacy_path),
            ["legacy@example.com"],
        )
        self.assertEqual(
            db.get_subscription("legacy-token", legacy_path)["status"],
            "active",
        )


if __name__ == "__main__":
    unittest.main()
