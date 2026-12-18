"""Who may message whom (decision D27, amended by D75).

A sender S may send to a recipient R in a conversation C only when R's
participant row exists (R is not anonymised) and R is active, neither user
blocked the other, and either R accepted C (R opened C or sent a message in
it since R last cleared it: ``accepted_at`` is set) or R's ``messages_from``
allows S: ``everyone``; ``followers`` when S is an accepted follower of R;
``nobody`` never.

The rule is pure: :func:`may_send` decides over :class:`SendFacts` that the
service gathers (one conversation through ``service.messaging_gate``, a page
of conversations in batches for ``ConversationOut.can_send``). Nothing
derived from another user's state is stored in the messaging tables; the
facts are read at every decision.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.modules.settings.enums import MessagePermission

__all__ = ["SendFacts", "may_send"]


@dataclass(frozen=True, slots=True)
class SendFacts:
    """Everything the send rule needs about one (sender, recipient, conversation)."""

    # The recipient's participant row exists (the recipient is not anonymised).
    recipient_present: bool
    # The recipient's account is active (not frozen, banned or deleted).
    recipient_active: bool
    # Either user blocked the other.
    blocked_either_way: bool
    # The recipient's participant row has ``accepted_at`` set.
    recipient_accepted: bool
    # The recipient's ``user_settings.messages_from``.
    recipient_permission: MessagePermission
    # The sender is an accepted follower of the recipient.
    sender_follows_recipient: bool


def may_send(facts: SendFacts) -> bool:
    """Whether the sender may send a message to the recipient (module docstring)."""
    if not facts.recipient_present or not facts.recipient_active or facts.blocked_either_way:
        return False
    if facts.recipient_accepted:
        return True
    if facts.recipient_permission is MessagePermission.EVERYONE:
        return True
    if facts.recipient_permission is MessagePermission.FOLLOWERS:
        return facts.sender_follows_recipient
    return False
