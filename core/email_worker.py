from threading import Event, Thread
from typing import ContextManager, Tuple

from core.email_queue import EmailQueue
from mailer import send_email


EmailItem = Tuple[str, str, str]


def send_queued_email(item: EmailItem, attempts: int = 3) -> None:
    if attempts < 1:
        raise ValueError("Email attempts must be at least one")
    for attempt in range(attempts):
        try:
            send_email(*item)
            return
        except Exception as error:
            if attempt == attempts - 1:
                print(
                    f"Email delivery failed after {attempts} attempts "
                    f"for {item[0]}: {error}"
                )


def run_email_worker(
    email_queue: EmailQueue[EmailItem],
    lock: ContextManager[object],
    stop_event: Event,
    poll_interval: float = 0.1,
) -> None:
    while not stop_event.is_set():
        with lock:
            item = None if email_queue.is_empty() else email_queue.dequeue()
        if item is None:
            stop_event.wait(poll_interval)
            continue
        send_queued_email(item)


def start_email_worker(
    email_queue: EmailQueue[EmailItem], lock: ContextManager[object]
) -> Tuple[Thread, Event]:
    stop_event = Event()
    thread = Thread(
        target=run_email_worker,
        args=(email_queue, lock, stop_event),
        name="water-alert-email-worker",
        daemon=True,
    )
    thread.start()
    return thread, stop_event
