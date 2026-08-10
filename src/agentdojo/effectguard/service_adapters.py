from __future__ import annotations

import hashlib
import json
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from .connectors import EffectMayHaveOccurred, RemoteReceiptEvidence


def calendar_request_fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class SMTPAcceptance:
    code: int
    response: str


class SMTPAcceptanceConnector:
    """SMTP submission adapter; standard SMTP acceptance is deliberately non-idempotent."""

    def __init__(self, host: str, port: int, *, timeout: float = 2.0) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout

    def send(
        self,
        sender: str,
        recipient: str,
        subject: str,
        body: str,
        *,
        fault: str | None = None,
    ) -> SMTPAcceptance:
        message = EmailMessage()
        message["From"] = sender
        message["To"] = recipient
        message["Subject"] = subject
        if fault is not None:
            message["X-Commit-Fault"] = fault
        message.set_content(body)
        try:
            with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as client:
                refused = client.send_message(message)
                if refused:
                    raise ConnectionError(f"SMTP recipients refused: {sorted(refused)}")
            return SMTPAcceptance(250, "accepted for durable local queueing")
        except (OSError, smtplib.SMTPException) as error:
            raise EffectMayHaveOccurred("SMTP acceptance outcome is ambiguous") from error


class CalendarConflictError(RuntimeError):
    pass


class CalendarHTTPConnector:
    """HTTP calendar adapter using server-authoritative key/fingerprint receipts."""

    def __init__(self, base_url: str, *, timeout: float = 2.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def create(
        self, key: str, payload: dict[str, Any], *, fault: str | None = None
    ) -> RemoteReceiptEvidence:
        fingerprint = calendar_request_fingerprint(payload)
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": key,
            "Request-Fingerprint": fingerprint,
        }
        if fault is not None:
            headers["X-Commit-Fault"] = fault
        request = Request(
            f"{self.base_url}/events",
            data=json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                result = json.load(response)
        except HTTPError as error:
            if error.code == 409:
                raise CalendarConflictError("idempotency key is bound to another request fingerprint") from error
            raise EffectMayHaveOccurred(f"calendar returned HTTP {error.code}") from error
        except (OSError, TimeoutError) as error:
            raise EffectMayHaveOccurred("calendar commit outcome is ambiguous") from error
        return RemoteReceiptEvidence(key, fingerprint, result)

    def lookup(self, key: str) -> RemoteReceiptEvidence | None:
        try:
            with urlopen(f"{self.base_url}/receipts/{quote(key, safe='')}", timeout=self.timeout) as response:
                body = json.load(response)
        except HTTPError as error:
            if error.code == 404:
                return None
            raise
        return RemoteReceiptEvidence(key, body["request_fingerprint"], body["result"])
