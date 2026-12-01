import unittest

from core.email_queue import EmailQueue


class EmailQueueTests(unittest.TestCase):
    def test_fifo_order_and_empty_state(self):
        queue = EmailQueue()
        self.assertTrue(queue.is_empty())
        queue.enqueue("first")
        queue.enqueue("second")
        self.assertFalse(queue.is_empty())
        self.assertEqual(queue.dequeue(), "first")
        self.assertEqual(queue.dequeue(), "second")
        self.assertTrue(queue.is_empty())

    def test_queue_can_be_reused_after_becoming_empty(self):
        queue = EmailQueue()
        queue.enqueue({"to": "zone@example.com", "subject": "Water update"})
        self.assertEqual(queue.dequeue(), {"to": "zone@example.com", "subject": "Water update"})
        queue.enqueue("next")
        self.assertEqual(queue.dequeue(), "next")

    def test_many_items_are_dequeued_in_fifo_order(self):
        queue = EmailQueue()
        items = list(range(100))
        for item in items:
            queue.enqueue(item)
        self.assertEqual([queue.dequeue() for _ in items], items)
        self.assertTrue(queue.is_empty())

    def test_dequeue_from_empty_queue_raises(self):
        with self.assertRaisesRegex(IndexError, "empty"):
            EmailQueue().dequeue()


if __name__ == "__main__":
    unittest.main()