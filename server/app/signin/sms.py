"""Sending the text with the code. No text service is set up (they cost money), so the default sender
doesn't send: it writes the message to the server's own log, where the owner can read the code out.
A real one is a class with `send`, added to SENDERS and picked with SMS_SENDER."""

from __future__ import annotations

import logging
from collections import deque
from typing import Protocol

from ..config import get_settings

log = logging.getLogger("forgelab.sms")


class SmsSender(Protocol):
    def send(self, phone: str, text: str) -> None: ...


class FakeSender:
    """Keeps the last few messages and logs them. Nothing leaves the server."""

    def __init__(self) -> None:
        self.sent: deque[tuple[str, str]] = deque(maxlen=20)

    def send(self, phone: str, text: str) -> None:
        self.sent.append((phone, text))
        log.warning("Text not sent (SMS_SENDER=fake). To the number ending %s: %s", phone[-4:], text)


fake = FakeSender()
SENDERS: dict[str, SmsSender] = {"fake": fake}


def get_sender() -> SmsSender | None:
    """None: signing in by phone is off."""
    return SENDERS.get(get_settings().sms_sender)
