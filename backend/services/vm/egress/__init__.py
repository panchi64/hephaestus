"""What leaves a conversation's machine: every connection passes the host-side gate
(:mod:`.gate`), which reads HTTPS with the machine's own CA (:mod:`.ca`) and stops uploads
(:mod:`.classify`) the operator hasn't granted (:mod:`.policy`)."""

from .ca import EgressCA
from .classify import RequestHead, upload_reason
from .gate import EgressGate, is_public
from .policy import EgressRules, Stopped, UploadGrants

__all__ = [
    "EgressCA",
    "EgressGate",
    "EgressRules",
    "RequestHead",
    "Stopped",
    "UploadGrants",
    "is_public",
    "upload_reason",
]
