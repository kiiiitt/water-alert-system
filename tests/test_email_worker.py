import os
import threading
import unittest
from unittest.mock import patch

from core.email_queue import EmailQueue
from core.email_worker import run_email_worker


class _StopAfterWait:
    def __init__(self):
        self.stopped = False

    def is_set(self):
        return self.stopped

    def wait(self, timeout):
        self.stopped = True


class EmailWorkerTests(unittest.TestCase):
    def test_worker_retries_in_place_and_drops_after_three_failures(self):
        queue = EmailQueue()
        failed_item = ("bad@example.com", "First", "Body")
        next_item = ("good@example.com", "Second", "Body")
        queue.enqueue(failed_item)
        queue.enqueue(next_item)
        lock = threading.Lock()
        sent = []

        def send(recipient, subject, body):
            self.assertFalse(lock.locked())
            sent.append((recipient, subject, body))
            if recipient == "bad@example.com":
                raise OSError("SMTP unavailable")

        with patch("core.email_worker.send_email", side_effect=send):
            with patch("builtins.print") as print_output:
                run_email_worker(queue, lock, _StopAfterWait())

        self.assertEqual(
            sent,
            [failed_item, failed_item, failed_item, next_item],
        )
        self.assertTrue(queue.is_empty())
        print_output.assert_called_once_with(
            "Email delivery failed after 3 attempts for bad@example.com: "
            "SMTP unavailable"
        )

    def test_worker_sends_queued_message_in_print_mode(self):
        queue = EmailQueue()
        item = ("resident@example.com", "Water update", "The water is back.")
        queue.enqueue(item)

        with patch.dict(os.environ, {"EMAIL_MODE": "print"}):
            with patch("builtins.print") as print_output:
                run_email_worker(queue, threading.Lock(), _StopAfterWait())

        print_output.assert_called_once_with(
            "To: resident@example.com\n"
            "Subject: Water update\n\n"
            "The water is back."
        )
        self.assertTrue(queue.is_empty())


if __name__ == "__main__":
    unittest.main()
