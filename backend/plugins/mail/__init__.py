"""Email — accounts, the sync loop, the inbox cache, triage, drafts, and the email
notification channel. Built after the attention surface so a triage alert has somewhere
to land, and so it stops first: the sync loop can raise an alert on its way down. Its sync
worker seals message content, so it parks while the vault is locked rather than failing."""

from __future__ import annotations

from harness.manifest import (
    FeatureManifest,
    FeatureRuntime,
    HarnessContext,
    PluginInfo,
    ServiceContainer,
)
from services.credential_store import CredentialStore
from services.exits import Reach
from services.notifications import NotificationService
from services.permissions.projections import Projection
from services.plugins.contributions.alert_channels import AlertChannel
from services.plugins.contributions.background import Background
from services.registry import ModelRegistry
from services.settings_store import SettingsStore

from . import label_routes, oauth_routes
from . import routes as mail_routes
from .services import MailService
from .services.channel import EmailChannel
from .services.labels import MailLabels
from .services.oauth import OAUTH_CLIENT_SERVICES
from .services.signin import MailSignIn
from .tools import mail_toolset

_REACH = {
    "mail_list": Reach.READ,
    "mail_read": Reach.READ,
    # A draft is sealed in this installation's own database and reaches no server; a send
    # stops itself for approval (`tools.py`).
    "mail_send": Reach.INSIDE,
    # Reversible, and still on the far side of the operator's mail server.
    "mail_mark": Reach.EXIT,
}

# The body is in no group: it is pure content, often the operator's own words, and who a
# message goes to is what a review of "should this be sent" turns on. `explanation` is the
# tool's mandated plain statement of who it reaches and what it says, written for a reader.
_PROJECTIONS = {
    "mail_send": Projection(
        "Sends an email",
        identity=("account_id", "to", "cc", "subject", "in_reply_to", "reply_all", "draft"),
        content=("explanation",),
    ),
    "mail_mark": Projection("Changes an email's flags", identity=("message_id", "seen", "flagged")),
}


async def _available(caps: ServiceContainer, owner_id: str) -> bool:
    """Whether there is a mailbox to read at all.

    One id off an indexed column — no transport is opened and nothing is decrypted, so
    the question is answerable on every turn and while the app is locked. Without it the
    mail tools ride in every request and each one answers "no account configured",
    which costs the model a call to learn what the catalog could have told it for free.
    """
    return await caps.get(MailService).has_accounts(owner_id)


async def _build(ctx: HarnessContext) -> FeatureRuntime:
    notifications = ctx.services.get(NotificationService)
    mail = MailService(
        ctx.engine,
        ctx.vault,
        ctx.services.get(CredentialStore),
        ctx.services.get(ModelRegistry),
        notifications=notifications,
        fixture_mailboxes=ctx.settings.mail_fixture,
    )
    settings = ctx.services.get(SettingsStore)
    email = EmailChannel(mail, settings, ctx.vault)
    sign_in = MailSignIn(
        mail, settings, ctx.services.get(CredentialStore), origins=ctx.settings.cors_origins
    )
    return FeatureRuntime(
        services=(mail, sign_in, MailLabels(mail)),
        capabilities=(mail,),
        contributions=(
            Background("mail-sync", mail.start, mail.stop),
            AlertChannel(notifications, email),
        ),
    )


MANIFEST = FeatureManifest(
    name="mail",
    plugin=PluginInfo(
        title="Mail",
        description=(
            "Connects your mailboxes (IMAP/SMTP, JMAP, Gmail, Microsoft 365), syncs and "
            + "triages the inbox, and drafts and sends replies."
        ),
    ),
    after=("notifications",),
    routers=(mail_routes.router, label_routes.router, oauth_routes.router),
    toolsets=(("mail", mail_toolset),),
    available=_available,
    tool_reach=_REACH,
    gated_tools=frozenset({"mail_send"}),
    projections=_PROJECTIONS,
    personal_categories=frozenset({"mail"}),
    credentials=OAUTH_CLIENT_SERVICES,
    build=_build,
)
