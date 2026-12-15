import os
import smtplib
from datetime import datetime
from email.message import EmailMessage
from typing import Mapping, Optional, Tuple
from urllib.parse import quote


HEADLINES = {
    "shutdown_scheduled": "Planned water shutdown scheduled",
    "shutdown_called_off": "Planned water shutdown called off",
    "closed": "Water service closed",
    "under_repair": "Water service under repair",
    "awaiting_leak_test": "Water service awaiting leak test",
    "partially_open": "Water service partially restored",
    "fully_operational": "Water service fully operational",
    "leak_test_failed": "Leak test failed; repairs continue",
}

WATER_LEVEL_NAMES = {
    0: "No water",
    1: "Low pressure",
    2: "Medium pressure",
    3: "Near normal",
    4: "Full",
}


def _describe_water_level(value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return WATER_LEVEL_NAMES.get(value, str(value))
    return str(value)


def get_email_mode() -> str:
    mode = os.environ.get("EMAIL_MODE", "print").strip().lower()
    if mode not in {"print", "send"}:
        raise ValueError("EMAIL_MODE must be 'print' or 'send'")
    return mode


def _format_datetime(value: object) -> Optional[str]:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("Email dates must be ISO 8601 text")
    parsed = datetime.fromisoformat(value)
    hour = parsed.strftime("%I").lstrip("0") or "12"
    return (
        f"{parsed.strftime('%b')} {parsed.day}, {parsed.year}, "
        f"{hour}:{parsed.strftime('%M')} {parsed.strftime('%p')}"
    )


def build_message(kind: str, details: Mapping[str, object]) -> Tuple[str, str]:
    try:
        headline = HEADLINES[kind]
    except KeyError as error:
        raise ValueError(f"Unknown email kind: {kind}") from error

    area = (
        details.get("area_name")
        or details.get("purok_name")
        or details.get("zone_name")
        or details.get("zone_id")
    )
    subject = f"{area}: {headline}" if area else headline
    lines = [
        f"Water service update for {area or 'your subscribed area'}.",
        f"Status: {headline}.",
        f"Cause: {details.get('cause_name') or 'a local pipe status change'}.",
    ]
    for key, label in (
        ("reason", "Reason"),
        ("level", "Current water level"),
    ):
        value = details.get(key)
        if value not in (None, ""):
            if key == "level":
                value = _describe_water_level(value)
            lines.append(f"{label}: {value}.")
    for key, label in (
        ("scheduled_start", "Planned start"),
        ("eta", {
            "shutdown_scheduled": "Planned end",
            "under_repair": "Estimated repair completion",
            "awaiting_leak_test": "Leak test time",
            "closed": "Expected return",
        }.get(kind, "Expected back")),
    ):
        value = _format_datetime(details.get(key))
        if value:
            lines.append(f"{label}: {value}.")
    unsubscribe_url = details.get("unsubscribe_url")
    if unsubscribe_url:
        lines.extend(("", f"Unsubscribe: {unsubscribe_url}"))
    return subject, "\n".join(lines)


def make_unsubscribe_url(token: str) -> str:
    if not isinstance(token, str) or not token:
        raise ValueError("An unsubscribe token is required")
    base_url = (os.environ.get("BASE_URL") or "http://localhost:5000").rstrip("/")
    return f"{base_url}/unsubscribe/{quote(token, safe='')}"


def send_email(recipient: str, subject: str, body: str) -> None:
    if get_email_mode() == "print":
        print(f"To: {recipient}\nSubject: {subject}\n\n{body}")
        return

    address = os.environ.get("GMAIL_ADDRESS", "").strip()
    app_password = os.environ.get("GMAIL_APP_PASSWORD", "")
    if not address or not app_password:
        raise RuntimeError(
            "GMAIL_ADDRESS and GMAIL_APP_PASSWORD are required when EMAIL_MODE=send"
        )
    message = EmailMessage()
    message["From"] = address
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
        server.starttls()
        server.login(address, app_password)
        server.send_message(message)