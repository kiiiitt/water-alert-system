import json
import re
import sqlite3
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

    def confirm_next_email(self):
        queued = self.app.extensions["water_alert"]["email_queue"].dequeue()
        token = re.search(r"/verify/([A-Za-z0-9_-]+)", queued[2]).group(1)
        return self.client.post(f"/verify/{token}")

    def test_public_page_and_pipe_api(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"FlowState", response.data)
        response.close()
        pipes = self.client.get("/api/pipes").get_json()
        self.assertEqual(len(pipes), 4)
        self.assertEqual(pipes[0]["effective"], FULL)
        self.assertEqual(pipes[0]["allowed_next_states"], ["CLOSED", "SCHEDULED_SHUTDOWN"])
        self.assertFalse(self.client.get("/api/session").get_json()["is_admin"])

    def test_map_library_is_served_locally(self):
        page = self.client.get("/")
        self.assertIn(b"/static/vendor/leaflet/leaflet.js", page.data)
        self.assertNotIn(b"unpkg.com", page.data)
        page.close()
        for asset in ("leaflet.js", "leaflet.css", "LICENSE"):
            response = self.client.get(f"/static/vendor/leaflet/{asset}")
            self.assertEqual(response.status_code, 200, asset)
            response.close()

    def test_subscribers_are_loaded_into_the_in_memory_index_at_startup(self):
        db.add_subscriber("resident@example.com", "zone-1", self.database_path)
        restarted = create_app(self.database_path, self.seed_path, self.config)
        state = restarted.extensions["water_alert"]
        loaded_tokens = db.load_subscriber_tokens(self.database_path)
        self.assertEqual(
            state["subscribers_by_zone"],
            {"zone-1": ["resident@example.com"]},
        )
        self.assertEqual(
            state["unsubscribe_tokens_by_zone"],
            loaded_tokens,
        )
        self.assertIs(state["service"].subscribers_by_zone, state["subscribers_by_zone"])

    def test_public_subscribe_route_validates_and_updates_subscribers(self):
        response = self.client.post(
            "/api/subscribe",
            json={"email": " Resident@Example.com ", "purok_id": "zone-1"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["status"], "pending")
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])
        self.assertNotIn(
            "zone-1",
            self.app.extensions["water_alert"]["subscribers_by_zone"],
        )
        queued = self.app.extensions["water_alert"]["email_queue"].dequeue()
        token = re.search(r"/verify/([A-Za-z0-9_-]+)", queued[2]).group(1)
        landing = self.client.get(f"/verify/{token}")
        self.assertIn(b"Confirm email", landing.data)
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])
        self.assertEqual(self.client.post(f"/verify/{token}").status_code, 200)
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["resident@example.com"],
        )
        self.assertEqual(
            self.app.extensions["water_alert"]["subscribers_by_zone"]["zone-1"],
            ["resident@example.com"],
        )
        self.assertIn(
            "resident@example.com",
            self.app.extensions["water_alert"]["unsubscribe_tokens_by_zone"]["zone-1"],
        )
        self.assertIn("Tibanga, Zone 1", response.get_json()["message"])

        duplicate = self.client.post(
            "/api/subscribe",
            json={"email": "resident@example.com", "purok_id": "zone-1"},
        )
        self.assertEqual(duplicate.status_code, 409)
        self.assertIn("Already subscribed", duplicate.get_json()["error"])

    def test_different_people_in_one_zone_remain_independent(self):
        first = self.client.post(
            "/api/subscribe",
            json={"email": "first@example.com", "purok_id": "zone-1"},
        )
        first_token = first.get_json()["unsubscribe_token"]
        self.confirm_next_email()

        second = self.client.post(
            "/api/subscribe",
            json={"email": "second@example.com", "purok_id": "zone-1"},
        )
        self.assertEqual(second.status_code, 201)
        self.confirm_next_email()
        self.assertEqual(
            sorted(db.get_subscribers("zone-1", self.database_path)),
            ["first@example.com", "second@example.com"],
        )

        removed = self.client.post(
            "/api/unsubscribe",
            json={"unsubscribe_token": first_token},
        )
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(
            db.get_subscribers("zone-1", self.database_path),
            ["second@example.com"],
        )

    def test_subscribe_route_reports_invalid_email_unknown_and_non_purok(self):
        invalid_email = self.client.post(
            "/api/subscribe",
            json={"email": "not-an-email", "purok_id": "zone-1"},
        )
        self.assertEqual(invalid_email.status_code, 400)
        self.assertIn("valid email", invalid_email.get_json()["error"])

        unknown = self.client.post(
            "/api/subscribe",
            json={"email": "resident@example.com", "purok_id": "not-a-purok"},
        )
        self.assertEqual(unknown.status_code, 404)
        self.assertIn("Unknown purok", unknown.get_json()["error"])

        barangay = self.client.post(
            "/api/subscribe",
            json={"email": "resident@example.com", "purok_id": "tibanga"},
        )
        self.assertEqual(barangay.status_code, 400)
        self.assertIn("Only purok", barangay.get_json()["error"])

    def test_public_unsubscribe_route_deletes_subscription_and_handles_old_tokens(self):
        token = db.add_subscriber(
            "resident@example.com", "zone-1", self.database_path
        )
        restarted = create_app(self.database_path, self.seed_path, self.config)
        client = restarted.test_client()

        response = client.get(f"/unsubscribe/{token}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/plain")
        self.assertIn(b"You have been unsubscribed from Tibanga, Zone 1.", response.data)
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])
        self.assertNotIn(
            "zone-1",
            restarted.extensions["water_alert"]["subscribers_by_zone"],
        )

        repeated = client.get(f"/unsubscribe/{token}")
        self.assertEqual(repeated.status_code, 200)
        self.assertIn(b"already unsubscribed", repeated.data)

    def test_public_unsubscribe_control_uses_subscription_token(self):
        subscribed = self.client.post(
            "/api/subscribe",
            json={"email": "resident@example.com", "purok_id": "zone-1"},
        )
        self.assertEqual(subscribed.status_code, 201)
        token = subscribed.get_json()["unsubscribe_token"]

        response = self.client.post(
            "/api/unsubscribe",
            json={"unsubscribe_token": token},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "unsubscribed from Tibanga, Zone 1",
            response.get_json()["message"],
        )
        self.assertEqual(db.get_subscribers("zone-1", self.database_path), [])
        self.assertNotIn(
            "zone-1",
            self.app.extensions["water_alert"]["subscribers_by_zone"],
        )

        repeated = self.client.post(
            "/api/unsubscribe",
            json={"unsubscribe_token": token},
        )
        self.assertEqual(repeated.status_code, 200)
        self.assertIn("already unsubscribed", repeated.get_json()["message"])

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
        restarted_state = restarted.extensions["water_alert"]
        self.assertEqual(len(restarted_state["log_entries"]), 1)
        self.assertEqual(
            len(restarted_state["log_entries_by_pipe"]["tibanga"]),
            1,
        )

    def test_reopening_clears_the_persisted_reason(self):
        self.login()
        self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Repair"},
        )

        reopened = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "OPEN", "reason": "Repair"},
        )

        self.assertEqual(reopened.status_code, 200)
        pipe = next(
            item for item in reopened.get_json()["pipes"] if item["id"] == "tibanga"
        )
        self.assertEqual(pipe["state"], "OPEN")
        self.assertEqual(pipe["reason"], "")
        persisted = {
            item["id"]: item for item in db.load_pipes(self.database_path)
        }
        self.assertEqual(persisted["tibanga"]["reason"], "")

    def test_startup_clears_stale_reasons_only_for_open_pipes(self):
        connection = sqlite3.connect(str(self.database_path))
        try:
            connection.execute(
                "UPDATE pipes SET state = 'OPEN', reason = 'Old reason' "
                "WHERE id IN ('city', 'tibanga')"
            )
            connection.execute(
                "UPDATE pipes SET state = 'CLOSED', reason = 'Active repair' "
                "WHERE id = 'zone-1'"
            )
            connection.commit()
        finally:
            connection.close()

        restarted = create_app(self.database_path, self.seed_path, self.config)
        pipes = {
            pipe["id"]: pipe
            for pipe in restarted.test_client().get("/api/pipes").get_json()
        }

        self.assertIsNone(pipes["city"]["reason"])
        self.assertIsNone(pipes["tibanga"]["reason"])
        self.assertEqual(pipes["zone-1"]["reason"], "Active repair")
        persisted = {pipe["id"]: pipe for pipe in db.load_pipes(self.database_path)}
        self.assertIsNone(persisted["city"]["reason"])
        self.assertIsNone(persisted["tibanga"]["reason"])
        self.assertEqual(persisted["zone-1"]["reason"], "Active repair")

    def test_status_change_queues_send_ready_message_after_database_save(self):
        subscribed = self.client.post(
            "/api/subscribe",
            json={"email": "resident@example.com", "purok_id": "zone-1"},
        )
        self.assertEqual(subscribed.status_code, 201)
        verification_email = self.app.extensions["water_alert"][
            "email_queue"
        ].dequeue()
        verification_token = re.search(
            r"/verify/([A-Za-z0-9_-]+)", verification_email[2]
        ).group(1)
        self.assertEqual(
            self.client.post(f"/verify/{verification_token}").status_code,
            200,
        )
        token = db.load_subscriber_tokens(self.database_path)["zone-1"][
            "resident@example.com"
        ]
        self.login()

        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Main repair"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(db.load_pipes(self.database_path)[1]["state"], "CLOSED")

        email_queue = self.app.extensions["water_alert"]["email_queue"]
        self.assertFalse(email_queue.is_empty())
        recipient, subject, body = email_queue.dequeue()
        self.assertEqual(recipient, "resident@example.com")
        self.assertEqual(subject, "Tibanga, Zone 1: Water service closed")
        self.assertIn("Zone 1", body)
        self.assertIn("Cause: Tibanga.", body)
        self.assertIn(f"/unsubscribe/{token}", body)
        self.assertTrue(email_queue.is_empty())

    def test_bad_transition_is_reported_without_persistence(self):
        self.login()
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "UNDER_REPAIR", "reason": "Repair"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("not a valid next step", response.get_json()["error"])
        self.assertEqual(db.load_log(self.database_path), [])
        pipes = {pipe["id"]: pipe for pipe in db.load_pipes(self.database_path)}
        self.assertEqual(pipes["tibanga"]["state"], "OPEN")

    def test_same_status_save_logs_one_entry_but_exact_repeat_logs_nothing(self):
        self.login()
        first = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Repair"},
        )
        self.assertEqual(first.status_code, 200)

        updated = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Crew on site"},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(len(db.load_log(self.database_path)), 2)

        repeat = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Crew on site"},
        )
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(repeat.get_json()["changes"], [])
        self.assertEqual(len(db.load_log(self.database_path)), 2)

    def test_public_history_route_filters_by_dates_and_returns_newest_first(self):
        db.append_log({
            "timestamp": "2026-12-01T09:00:00",
            "pipe_id": "tibanga",
            "from_state": "OPEN",
            "to_state": "CLOSED",
        }, self.database_path)
        db.append_log({
            "timestamp": "2026-12-02T10:00:00",
            "pipe_id": "tibanga",
            "from_state": "CLOSED",
            "to_state": "UNDER_REPAIR",
        }, self.database_path)
        db.append_log({
            "timestamp": "2026-12-02T10:00:00",
            "pipe_id": "tibanga",
            "from_state": "UNDER_REPAIR",
            "to_state": "AWAITING_LEAK_TEST",
        }, self.database_path)
        db.append_log({
            "timestamp": "2026-12-03T08:00:00",
            "pipe_id": "zone-1",
            "from_state": "OPEN",
            "to_state": "CLOSED",
        }, self.database_path)
        restarted = create_app(self.database_path, self.seed_path, self.config)
        client = restarted.test_client()

        all_entries = client.get("/api/pipes/tibanga/history").get_json()
        self.assertEqual(
            [entry["id"] for entry in all_entries],
            [3, 2, 1],
        )

        december_2 = client.get(
            "/api/pipes/tibanga/history",
            query_string={"from": "2026-12-02", "to": "2026-12-02"},
        ).get_json()
        self.assertEqual([entry["id"] for entry in december_2], [3, 2])

        end_before_entries = client.get(
            "/api/pipes/tibanga/history",
            query_string={"to": "2026-11-30"},
        ).get_json()
        self.assertEqual(end_before_entries, [])

    def test_history_route_rejects_unknown_pipe_and_bad_dates(self):
        unknown = self.client.get("/api/pipes/not-real/history")
        self.assertEqual(unknown.status_code, 404)
        bad = self.client.get(
            "/api/pipes/tibanga/history",
            query_string={"from": "tomorrow"},
        )
        self.assertEqual(bad.status_code, 400)

    def test_clear_history_requires_admin_in_standard_mode(self):
        db.append_log({
            "timestamp": "2026-12-02T10:00:00",
            "pipe_id": "tibanga",
            "from_state": "OPEN",
            "to_state": "CLOSED",
        }, self.database_path)

        unauthorized = self.client.post("/api/admin/clear-history")
        self.assertEqual(unauthorized.status_code, 401)

        self.login()
        cleared = self.client.post("/api/admin/clear-history")
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.get_json(), {"cleared": True})
        self.assertEqual(db.load_log(self.database_path), [])

    def test_dev_clear_history_empties_database_and_in_memory_lists(self):
        dev_config = dict(self.config)
        dev_config["DEV_MODE"] = "on"
        dev_app = create_app(self.database_path, self.seed_path, dev_config)
        dev_client = dev_app.test_client()
        dev_client.post("/api/login", json={
            "username": "admin",
            "password": "test-password",
        })

        dev_client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Repair"},
        )
        dev_state = dev_app.extensions["water_alert"]
        self.assertEqual(len(dev_state["log_entries"]), 1)
        self.assertEqual(len(dev_state["log_entries_by_pipe"]["tibanga"]), 1)

        cleared = dev_client.post("/api/admin/clear-history")
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.get_json(), {"cleared": True})
        self.assertEqual(db.load_log(self.database_path), [])
        self.assertEqual(dev_state["log_entries"], [])
        self.assertEqual(dev_state["log_entries_by_pipe"], {})
        self.assertEqual(
            dev_client.get("/api/pipes/tibanga/history").get_json(),
            [],
        )
        pipe_states = dev_app.extensions["water_alert"]["pipes"]
        self.assertEqual(pipe_states["tibanga"].state, "CLOSED")

        restarted = create_app(self.database_path, self.seed_path, dev_config)
        restarted_state = restarted.extensions["water_alert"]
        self.assertEqual(restarted_state["log_entries"], [])
        self.assertEqual(restarted_state["log_entries_by_pipe"], {})

    def test_bad_optional_field_is_reported_without_persistence(self):
        self.login()
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Repair", "eta": 0},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(db.load_log(self.database_path), [])

    def test_scheduled_shutdown_requires_reason_and_both_times(self):
        self.login()
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={
                "state": "SCHEDULED_SHUTDOWN",
                "reason": "Pipe replacement",
                "eta": "2026-12-05T18:00",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("planned start", response.get_json()["error"])
        self.assertEqual(db.load_log(self.database_path), [])

        before_start = self.client.post(
            "/api/pipes/tibanga/status",
            json={
                "state": "SCHEDULED_SHUTDOWN",
                "reason": "Pipe replacement",
                "eta": "2026-12-05T13:00",
                "scheduled_start": "2026-12-05T14:00",
            },
        )
        self.assertEqual(before_start.status_code, 400)
        self.assertIn("on or after", before_start.get_json()["error"])
        self.assertEqual(db.load_log(self.database_path), [])

        saved = self.client.post(
            "/api/pipes/tibanga/status",
            json={
                "state": "SCHEDULED_SHUTDOWN",
                "reason": "Pipe replacement",
                "eta": "2026-12-05T18:00",
                "scheduled_start": "2026-12-05T14:00",
            },
        )
        self.assertEqual(saved.status_code, 200)
        pipe = next(
            item for item in saved.get_json()["pipes"] if item["id"] == "tibanga"
        )
        self.assertEqual(pipe["eta"], "2026-12-05T18:00")
        self.assertEqual(pipe["scheduled_start"], "2026-12-05T14:00")

    def test_repair_requires_standard_datetime_and_returns_saved_value(self):
        self.login()
        self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "CLOSED", "reason": "Main line burst"},
        )
        missing_eta = self.client.post(
            "/api/pipes/tibanga/status",
            json={"state": "UNDER_REPAIR", "reason": "Crew working"},
        )
        self.assertEqual(missing_eta.status_code, 400)

        invalid_eta = self.client.post(
            "/api/pipes/tibanga/status",
            json={
                "state": "UNDER_REPAIR",
                "reason": "Crew working",
                "eta": "Dec 2, 6:00 PM",
            },
        )
        self.assertEqual(invalid_eta.status_code, 400)

        saved = self.client.post(
            "/api/pipes/tibanga/status",
            json={
                "state": "UNDER_REPAIR",
                "reason": "Crew working",
                "eta": "2026-12-02T18:00",
            },
        )
        self.assertEqual(saved.status_code, 200)
        pipe = next(
            item for item in saved.get_json()["pipes"] if item["id"] == "tibanga"
        )
        self.assertEqual(pipe["eta"], "2026-12-02T18:00")

    def test_partial_opening_requires_turns_and_computes_pressure_level(self):
        self.login()
        self.client.post(
            "/api/pipes/zone-1/status",
            json={"state": "CLOSED", "reason": "Valve work"},
        )
        missing_turns = self.client.post(
            "/api/pipes/zone-1/status",
            json={"state": "PARTIALLY_OPEN"},
        )
        self.assertEqual(missing_turns.status_code, 400)

        opened = self.client.post(
            "/api/pipes/zone-1/status",
            json={"state": "PARTIALLY_OPEN", "level_or_turns": 15},
        )
        self.assertEqual(opened.status_code, 200)
        pipe = next(
            item for item in opened.get_json()["pipes"] if item["id"] == "zone-1"
        )
        self.assertEqual(pipe["state"], "PARTIALLY_OPEN")
        self.assertEqual(pipe["partial_level"], 2)

    def test_irrelevant_fields_are_rejected(self):
        self.login()
        response = self.client.post(
            "/api/pipes/tibanga/status",
            json={
                "state": "CLOSED",
                "reason": "Repair",
                "scheduled_start": "2026-12-02T18:00",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("planned start only applies", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
