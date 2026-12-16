import os
import unittest
from unittest.mock import patch

from mailer import (
    HEADLINES,
    build_email_changed_notice,
    build_message,
    build_verification_message,
    get_email_mode,
    make_unsubscribe_url,
    make_verification_url,
    send_email,
)


class MailerTests(unittest.TestCase):
    def test_email_mode_defaults_to_print_and_rejects_unknown_values(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(get_email_mode(), "print")
        with patch.dict(os.environ, {"EMAIL_MODE": "SEND"}):
            self.assertEqual(get_email_mode(), "send")
        with patch.dict(os.environ, {"EMAIL_MODE": "smtp"}):
            with self.assertRaisesRegex(ValueError, "EMAIL_MODE"):
                get_email_mode()

    def test_build_message_includes_area_cause_and_readable_dates(self):
        subject, body = build_message("under_repair", {
            "area_name": "Tibanga, Zone 1",
            "purok_name": "Zone 1",
            "cause_name": "Tibanga",
            "reason": "Crew on site",
            "eta": "2026-12-02T18:00:00",
            "scheduled_start": "2026-12-02T09:05:00",
            "level": 2,
            "unsubscribe_url": "http://localhost:5000/unsubscribe/token",
        })
        self.assertEqual(subject, "Tibanga, Zone 1: Water service under repair")
        self.assertIn("Zone 1", body)
        self.assertIn("Cause: Tibanga.", body)
        self.assertIn("Reason: Crew on site.", body)
        self.assertIn("Current water level: Medium pressure.", body)
        self.assertIn("Dec 2, 2026, 6:00 PM", body)
        self.assertIn("Dec 2, 2026, 9:05 AM", body)
        self.assertIn("http://localhost:5000/unsubscribe/token", body)

    def test_all_supported_kinds_have_headlines(self):
        self.assertEqual(len(HEADLINES), 8)
        for kind in HEADLINES:
            subject, body = build_message(kind, {})
            self.assertEqual(subject, HEADLINES[kind])
            self.assertIn(subject, body)

    def test_water_levels_are_named_instead_of_numeric_in_alerts(self):
        for level, name in (
            (0, "No water"),
            (1, "Low pressure"),
            (2, "Medium pressure"),
            (3, "Near normal"),
            (4, "Full"),
        ):
            with self.subTest(level=level):
                subject, body = build_message("partially_open", {"level": level})
                self.assertIn(f"Current water level: {name}.", body)
                self.assertNotIn(f"Current water level: {level}.", body)

    def test_partial_restoration_alert_does_not_add_a_restoration_time(self):
        subject, body = build_message("partially_open", {
            "area_name": "Tibanga, Zone 1",
            "level": 3,
            "eta": None,
        })
        self.assertEqual(
            subject,
            "Tibanga, Zone 1: Water service partially restored",
        )
        self.assertIn("Current water level: Near normal.", body)
        self.assertNotIn("Expected back", body)

    def test_unsubscribe_url_uses_configured_base_url_and_escapes_token(self):
        with patch.dict(os.environ, {"BASE_URL": "https://example.test/"}):
            self.assertEqual(
                make_unsubscribe_url("token/with space"),
                "https://example.test/unsubscribe/token%2Fwith%20space",
            )

    def test_verification_emails_distinguish_new_subscriptions_from_changes(self):
        subscribe_subject, subscribe_body = build_verification_message(
            "subscribe",
            "Tibanga, Zone 1",
            "https://example.test/verify/token",
            24,
        )
        self.assertIn("Confirm your water alerts", subscribe_subject)
        self.assertIn("No alerts are sent until it is confirmed", subscribe_body)
        self.assertIn("expires in 24 hours", subscribe_body)

        change_subject, change_body = build_verification_message(
            "change",
            "Tibanga, Zone 1",
            "https://example.test/verify/token",
            24,
        )
        self.assertIn("Confirm your new email", change_subject)
        self.assertIn("alerts keep going to the old address", change_body)

    def test_verification_url_uses_configured_base_url_and_escapes_token(self):
        with patch.dict(os.environ, {"BASE_URL": "https://example.test/"}):
            self.assertEqual(
                make_verification_url("token/with space"),
                "https://example.test/verify/token%2Fwith%20space",
            )

    def test_email_changed_notice_is_sent_as_a_clear_old_address_notice(self):
        with patch.dict(os.environ, {"BASE_URL": "https://example.test"}):
            subject, body = build_email_changed_notice("Tibanga, Zone 1")
        self.assertIn("moved to another email", subject)
        self.assertIn("will no longer receive alerts", body)
        self.assertIn("https://example.test", body)

    def test_print_mode_does_not_open_smtp(self):
        with patch.dict(os.environ, {"EMAIL_MODE": "print"}):
            with patch("mailer.smtplib.SMTP") as smtp:
                with patch("builtins.print") as print_output:
                    send_email("resident@example.test", "Subject", "Body")
        smtp.assert_not_called()
        print_output.assert_called_once_with(
            "To: resident@example.test\nSubject: Subject\n\nBody"
        )

    def test_send_mode_uses_gmail_smtp_and_environment_credentials(self):
        with patch.dict(os.environ, {
            "EMAIL_MODE": "send",
            "GMAIL_ADDRESS": "sender@example.test",
            "GMAIL_APP_PASSWORD": "app-password",
        }):
            with patch("mailer.smtplib.SMTP") as smtp_class:
                smtp = smtp_class.return_value.__enter__.return_value
                send_email("resident@example.test", "Subject", "Body")
        smtp_class.assert_called_once_with("smtp.gmail.com", 587, timeout=30)
        smtp.starttls.assert_called_once_with()
        smtp.login.assert_called_once_with("sender@example.test", "app-password")
        sent_message = smtp.send_message.call_args.args[0]
        self.assertEqual(sent_message["To"], "resident@example.test")

    def test_send_mode_requires_credentials(self):
        with patch.dict(os.environ, {"EMAIL_MODE": "send"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "GMAIL_ADDRESS"):
                send_email("resident@example.test", "Subject", "Body")


if __name__ == "__main__":
    unittest.main()
