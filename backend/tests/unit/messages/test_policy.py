"""``policy.may_send``: the whole matrix of the send rule (decision D27, D75)."""

from __future__ import annotations

import itertools

import pytest

from app.modules.messages.policy import SendFacts, may_send
from app.modules.settings.enums import MessagePermission


def _expected(facts: SendFacts) -> bool:
    if not (facts.recipient_present and facts.recipient_active) or facts.blocked_either_way:
        return False
    if facts.recipient_accepted:
        return True
    return {
        MessagePermission.EVERYONE: True,
        MessagePermission.FOLLOWERS: facts.sender_follows_recipient,
        MessagePermission.NOBODY: False,
    }[facts.recipient_permission]


@pytest.mark.parametrize(
    "values",
    list(
        itertools.product(
            [True, False],
            [True, False],
            [True, False],
            [True, False],
            list(MessagePermission),
            [True, False],
        )
    ),
)
def test_every_combination(values: tuple[bool, bool, bool, bool, MessagePermission, bool]) -> None:
    present, active, blocked, accepted, permission, follows = values
    facts = SendFacts(
        recipient_present=present,
        recipient_active=active,
        blocked_either_way=blocked,
        recipient_accepted=accepted,
        recipient_permission=permission,
        sender_follows_recipient=follows,
    )
    assert may_send(facts) is _expected(facts)


def _facts(**overrides: object) -> SendFacts:
    values: dict[str, object] = {
        "recipient_present": True,
        "recipient_active": True,
        "blocked_either_way": False,
        "recipient_accepted": False,
        "recipient_permission": MessagePermission.FOLLOWERS,
        "sender_follows_recipient": False,
    }
    values.update(overrides)
    return SendFacts(**values)  # type: ignore[arg-type]


def test_acceptance_overrides_nobody_but_never_a_block_or_an_inactive_recipient() -> None:
    assert may_send(_facts(recipient_accepted=True, recipient_permission=MessagePermission.NOBODY))
    assert not may_send(_facts(recipient_accepted=True, blocked_either_way=True))
    assert not may_send(_facts(recipient_accepted=True, recipient_active=False))
    assert not may_send(_facts(recipient_accepted=True, recipient_present=False))


def test_followers_means_accepted_followers_of_the_recipient() -> None:
    assert not may_send(_facts())
    assert may_send(_facts(sender_follows_recipient=True))
    assert not may_send(
        _facts(sender_follows_recipient=True, recipient_permission=MessagePermission.NOBODY)
    )
    assert may_send(_facts(recipient_permission=MessagePermission.EVERYONE))
