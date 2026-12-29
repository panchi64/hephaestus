"""The mail capability.

One facade (:class:`~plugins.mail.services.service.MailService`) over a pluggable provider seam
(:class:`~plugins.mail.services.transport.MailTransport`), with the AI parts — triage
and the writing-style profile — layered on top of the cache rather than the
network.
"""

from __future__ import annotations

from .accounts import AccountView
from .drafts import DraftView, StyleProfileView
from .errors import (
    MailAuthError,
    MailConflictError,
    MailError,
    MailReconnectError,
    MailUnavailableError,
    MailUnsupportedError,
)
from .message_rows import MessageDetail, MessageView
from .models import (
    AccountSpec,
    MailAddress,
    MailBody,
    MailFolder,
    MailHeader,
    OutgoingMail,
    TransportCapabilities,
)
from .service import MailService
from .transport import MailTransport, WatchableTransport

__all__ = [
    "AccountSpec",
    "AccountView",
    "DraftView",
    "MailAddress",
    "MailAuthError",
    "MailBody",
    "MailConflictError",
    "MailError",
    "MailFolder",
    "MailHeader",
    "MailReconnectError",
    "MailService",
    "MailTransport",
    "MailUnavailableError",
    "MailUnsupportedError",
    "MessageDetail",
    "MessageView",
    "OutgoingMail",
    "StyleProfileView",
    "TransportCapabilities",
    "WatchableTransport",
]
