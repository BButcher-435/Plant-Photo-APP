"""The seed's literal data set is internally consistent (no I/O).

Accounts pass registration (username format, e-mail, the shared password),
texts are NFC and pass the built-in content moderation, every observation
point lies where its expected verification outcome needs it (inside its
species' range and in season when it should verify on its own), contest
windows imply their target states for anchors in every month, and the raw
points can be checked by the privacy helpers against every published value.
"""

from __future__ import annotations

import dataclasses
import itertools
import re
import unicodedata
import uuid
from collections import Counter
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta

import h3
import pytest
from shapely import wkt

from app.core.config import Settings
from app.core.moderation import (
    ContentSurface,
    ModerationVerdict,
    TextSubject,
    build_moderation_pipeline,
)
from app.core.security import check_password_policy
from app.modules.auth.schemas import USERNAME_PATTERN, normalize_display_name, normalize_username
from app.modules.badges.schemas import CODE_PATTERN
from app.seed import data
from app.seed.clock import implied_contest_state, resolve
from app.seed.data import SeedObservation
from app.seed.runner import DEFAULT_SEED_PASSWORD, MESSAGE_NAMESPACE
from tests.privacy import COORDINATE_TOLERANCE_DEGREES, check_test_point

CATEGORIES = {"flower", "plant", "tree", "animal", "insect", "rock", "mountain"}
# Lon/lat bounds of Turkey (with a small margin).
TURKEY = (25.5, 35.5, 45.0, 42.5)
# Every absolute date of the data set lies before the first possible anchor.
LATEST_ABSOLUTE_DATE = datetime(2026, 12, 1, tzinfo=UTC)
GRACE_HOURS = 48
# Anchors in every month after the data set was written.
ANCHORS = [datetime(2027, month, 15, 10, 30, tzinfo=UTC) for month in range(1, 13)]
URL_NUMBERS = re.compile(r"-?\d{1,3}\.\d+")
# Distances (degrees) of the raw points from their cell centres and from every
# published cell centre (app/seed/data.py documents them).
RES6_MARGIN = 0.006
RES7_MARGIN = 0.002
PUBLISHED_MARGIN = 0.0009


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        for item in dataclasses.fields(value):
            yield from _strings(getattr(value, item.name))
    elif isinstance(value, tuple | list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)


def _all_items() -> list[object]:
    return [
        *data.SPECIES, *data.USERS, *data.OBSERVATIONS, *data.POSTS, *data.COMMENTS,
        *data.CONVERSATIONS, *data.REPORTS, *data.TICKETS, *data.PRIZE_BADGES,
        *data.CONTESTS, *data.EVENTS, *data.ANNOUNCEMENTS, data.CAPTIONS,
    ]  # fmt: skip


def _observed(item: SeedObservation, anchor: datetime) -> datetime:
    return resolve(item.observed, anchor=anchor)


def _published_location(item: SeedObservation) -> str:
    """The location visibility the observation gets (the database rule)."""
    species = data.species(item.species)
    requested = item.location_visibility or str(
        data.user(item.owner).settings.get("location_precision", "exact")
    )
    if species.is_location_sensitive and requested == "exact":
        return "generalized"
    return requested


# --- Accounts --------------------------------------------------------------------------------


def test_accounts_are_unique_and_pass_registration() -> None:
    keys = [user.key for user in data.USERS]
    usernames = [user.username.lower() for user in data.USERS]
    emails = [user.email for user in data.USERS]
    assert len(set(keys)) == len(keys)
    assert len(set(usernames)) == len(usernames)
    assert len(set(emails)) == len(emails)
    for user in data.USERS:
        assert USERNAME_PATTERN.fullmatch(user.username)
        assert normalize_username(user.username) == user.username
        assert normalize_display_name(user.display_name) == user.display_name
        assert re.fullmatch(r"[a-z]+\.[a-z]+@example\.org", user.email)
        assert not check_password_policy(
            DEFAULT_SEED_PASSWORD,
            min_length=Settings().security.password_min_length,
            email=user.email,
        )
    assert data.user(data.ANCHOR_USER).email == "ayse.yilmaz@example.org"


def test_roles_specialties_and_settings_are_valid() -> None:
    assert {user.key: user.role for user in data.USERS if user.role != "user"} == {
        "elif": "expert",
        "deniz": "moderator",
    }
    assert set(data.user("elif").specialties) == {"flower", "plant"}
    allowed: dict[str, set[object]] = {
        "profile_visibility": {"public", "followers", "private"},
        "location_precision": {"exact", "generalized", "hidden"},
        "messages_from": {"everyone", "followers", "nobody"},
        "show_in_leaderboards": {True, False},
        "show_journal_publicly": {True, False},
    }
    for user in data.USERS:
        for key, value in user.settings.items():
            assert value in allowed[key], (user.key, key)
    assert [user.key for user in data.USERS if user.frozen] == ["burak"]


def test_every_text_is_nfc() -> None:
    for text in itertools.chain.from_iterable(_strings(item) for item in _all_items()):
        assert unicodedata.is_normalized("NFC", text), text


async def test_texts_pass_the_built_in_moderation_and_the_held_note_is_reviewed() -> None:
    pipeline = build_moderation_pipeline(Settings())
    subjects: list[tuple[ContentSurface, str]] = []
    for user in data.USERS:
        subjects += [
            (ContentSurface.IDENTITY, user.username),
            (ContentSurface.IDENTITY, user.display_name),
        ]
        subjects += [
            (ContentSurface.PROFILE, user.bio),
            (ContentSurface.PROFILE, user.location_label),
        ]
    subjects += [
        (ContentSurface.OBSERVATION_NOTE, item.note) for item in data.OBSERVATIONS if item.note
    ]
    subjects += [
        (ContentSurface.POST, post.body) for post in data.POSTS if post.key != data.HELD_NOTE_KEY
    ]
    subjects += [(ContentSurface.POST, caption) for _, caption in data.CAPTIONS]
    subjects += [(ContentSurface.COMMENT, comment.body) for comment in data.COMMENTS]
    subjects += [
        (ContentSurface.MESSAGE, message.body)
        for conversation in data.CONVERSATIONS
        for message in conversation.messages
        if message.body
    ]
    for surface, text in subjects:
        decision = await pipeline.moderate_text(
            TextSubject(surface=surface, author_id=None, text=text)
        )
        assert decision.verdict is ModerationVerdict.ALLOW, (surface, text, decision.primary)
    held = next(post for post in data.POSTS if post.key == data.HELD_NOTE_KEY)
    decision = await pipeline.moderate_text(
        TextSubject(surface=ContentSurface.POST, author_id=None, text=held.body)
    )
    assert decision.verdict is ModerationVerdict.REVIEW
    assert decision.primary is not None
    assert decision.primary.rule == "coordinate_disclosure"


# --- Species ---------------------------------------------------------------------------------


def test_species_ranges_are_valid_polygons_inside_turkey() -> None:
    names = [item.scientific_name for item in data.SPECIES]
    assert len(set(names)) == len(names)
    assert {item.category_code for item in data.SPECIES} == CATEGORIES
    for item in data.SPECIES:
        shape = wkt.loads(item.habitat_wkt)
        assert shape.geom_type == "MultiPolygon"
        assert shape.is_valid
        lon_min, lat_min, lon_max, lat_max = shape.bounds
        assert TURKEY[0] <= lon_min < lon_max <= TURKEY[2]
        assert TURKEY[1] <= lat_min < lat_max <= TURKEY[3]
        assert 0.0 <= item.rarity <= 1.0
        if item.active_months is not None:
            assert set(item.active_months) <= set(range(1, 13))
    assert data.species("Anemone coronaria").external_refs["gbif_key"] == 3033830


# --- Observations ----------------------------------------------------------------------------


def test_the_observation_mix_matches_the_design() -> None:
    items = data.OBSERVATIONS
    keys = [item.key for item in items]
    assert len(set(keys)) == len(keys)
    assert len(items) >= 30
    assert {data.species(item.species).category_code for item in items} == CATEGORIES
    assert sum(data.species(item.species).is_location_sensitive for item in items) >= 6
    assert sum(item.expected == "verified" for item in items) >= 27
    assert [item.key for item in items if item.expected == "expert_review"] == ["s_anemone"]
    assert [item.key for item in items if item.expected == "rejected"] == ["s_pinus_copy"]
    assert [item.key for item in items if item.approved_by] == ["z_crocus"]
    assert [item.key for item in items if _published_location(item) == "hidden"] == ["c_jet"]
    assert [item.key for item in items if item.visibility == "private"] == ["c_sepiolite"]
    assert {item.visibility for item in items if item.owner == "zeynep"} == {"followers"}
    ayse_species = {
        item.species
        for item in items
        if item.owner == "ayse" and item.expected == "verified" and item.visibility == "public"
    }
    assert len(ayse_species) >= 11
    assert any(data.species(name).is_endemic for name in ayse_species)


def test_no_observation_publishes_its_raw_point() -> None:
    assert all(_published_location(item) != "exact" for item in data.OBSERVATIONS)


def keys_before(first: str, second: str) -> bool:
    keys = [item.key for item in data.OBSERVATIONS]
    return keys.index(first) < keys.index(second)


@pytest.mark.parametrize("anchor", ANCHORS, ids=lambda anchor: anchor.strftime("%b"))
def test_every_point_lies_where_its_outcome_needs_it(anchor: datetime) -> None:
    for item in data.OBSERVATIONS:
        species = data.species(item.species)
        observed = _observed(item, anchor)
        assert observed < anchor, item.key
        if isinstance(item.observed, datetime):
            assert item.observed < LATEST_ABSOLUTE_DATE, item.key
        else:
            # Anchor-relative dates fall in any month: only seasonless species.
            assert species.active_months is None, item.key
        inside = species.contains(item.latitude, item.longitude)
        if item.expected == "verified" and item.approved_by is None:
            assert inside, item.key
            assert species.in_season(observed.astimezone(UTC).month), item.key
        elif item.expected == "expert_review" or item.approved_by is not None:
            assert not inside, item.key
        if item.photo_of is not None:
            original = data.observation(item.photo_of)
            assert keys_before(item.photo_of, item.key)
            assert original.point == item.point


def test_the_approving_expert_reviews_the_category() -> None:
    for item in data.OBSERVATIONS:
        if item.approved_by is not None:
            expert = data.user(item.approved_by)
            assert expert.role == "expert"
            assert data.species(item.species).category_code in expert.specialties


def test_raw_points_satisfy_the_privacy_helpers() -> None:
    """The margins the data module documents (stricter than the helpers need)."""
    assert len(data.RAW_POINTS) == len({item.point for item in data.OBSERVATIONS})
    raw_values = [value for point in data.RAW_POINTS for value in point]
    for latitude, longitude in data.RAW_POINTS:
        check_test_point(latitude, longitude)
        for resolution, margin in ((6, RES6_MARGIN), (7, RES7_MARGIN)):
            centre = h3.cell_to_latlng(h3.latlng_to_cell(latitude, longitude, resolution))
            assert abs(centre[0] - latitude) >= margin
            assert abs(centre[1] - longitude) >= margin
    for latitude, longitude in data.RAW_POINTS:
        for resolution in (4, 5, 6, 7):
            for value in h3.cell_to_latlng(h3.latlng_to_cell(latitude, longitude, resolution)):
                assert all(abs(value - raw) > PUBLISHED_MARGIN for raw in raw_values)
    assert PUBLISHED_MARGIN > COORDINATE_TOLERANCE_DEGREES


def test_texts_and_meeting_points_never_carry_a_raw_coordinate() -> None:
    raw_values = [value for point in data.RAW_POINTS for value in point]
    numbers = [
        float(match.group())
        for text in itertools.chain.from_iterable(_strings(item) for item in _all_items())
        for match in URL_NUMBERS.finditer(text)
    ]
    numbers += [
        value for event in data.EVENTS if event.meeting_point for value in event.meeting_point
    ]
    assert numbers  # the held note's map link and the field trip's meeting point
    for number in numbers:
        assert all(abs(number - raw) > COORDINATE_TOLERANCE_DEGREES for raw in raw_values), number


# --- Contests --------------------------------------------------------------------------------


@pytest.mark.parametrize("anchor", ANCHORS, ids=lambda anchor: anchor.strftime("%b"))
def test_contest_windows_imply_their_target_states(anchor: datetime) -> None:
    for contest in data.CONTESTS:
        starts = resolve(contest.starts, anchor=anchor)
        ends = resolve(contest.ends, anchor=anchor)
        assert starts < ends
        if contest.is_historical:
            assert ends + timedelta(hours=GRACE_HOURS) < LATEST_ABSOLUTE_DATE
            assert contest.target in {"archived", "finalized"}
        elif contest.target != "draft":
            state = implied_contest_state(starts, ends, now=anchor, grace_hours=GRACE_HOURS)
            assert state == contest.target, contest.slug
        assert set(contest.categories) <= CATEGORIES


def _entries(slug: str, anchor: datetime) -> list[SeedObservation]:
    """The observations that count in the contest (the contests module's rules)."""
    contest = next(item for item in data.CONTESTS if item.slug == slug)
    starts = resolve(contest.starts, anchor=anchor)
    ends = resolve(contest.ends, anchor=anchor)
    counted: list[SeedObservation] = []
    for item in data.OBSERVATIONS:
        species = data.species(item.species)
        if (
            item.owner in contest.participants
            and item.expected == "verified"
            and item.visibility == "public"
            and starts <= _observed(item, anchor) < ends
            and (not contest.categories or species.category_code in contest.categories)
            and (not contest.endemic_only or species.is_endemic)
        ):
            counted.append(item)
    return counted


def _scores(slug: str, anchor: datetime) -> Counter[str]:
    return Counter(item.owner for item in _entries(slug, anchor))


@pytest.mark.parametrize("anchor", ANCHORS[:3], ids=lambda anchor: anchor.strftime("%b"))
def test_contest_entries_give_the_designed_winners(anchor: datetime) -> None:
    biyoblitz = _scores("bahar-biyoblitz-2025", anchor)
    assert biyoblitz.most_common(1)[0][0] == "mehmet"
    assert biyoblitz["mehmet"] > biyoblitz["ayse"] >= 1
    # A tie on one endemic flower each: Ayşe's is submitted (and scored) first.
    assert _scores("manisa-endemik-flora-haftasi-2026", anchor) == {"ayse": 1, "elif": 1}
    assert keys_before("a_anemone", "e_anemone")
    assert _scores("agac-dostlari-haftasi", anchor) == {"ayse": 1, "elif": 1, "mehmet": 1}
    kayac = _scores("kayac-ve-mineral-avi", anchor)
    assert kayac.most_common(1)[0] == ("can", 3)
    assert kayac["ayse"] == kayac["burak"] == 1


def test_sensitive_points_of_region_contests_publish_inside_the_region() -> None:
    region_contests = [contest for contest in data.CONTESTS if contest.region_box is not None]
    assert region_contests
    for contest in region_contests:
        assert contest.region_box is not None
        lon_min, lat_min, lon_max, lat_max = contest.region_box
        entries = _entries(contest.slug, ANCHORS[0])
        assert entries
        for item in entries:
            resolution = 6 if data.species(item.species).is_location_sensitive else 7
            cell = h3.latlng_to_cell(item.latitude, item.longitude, resolution)
            latitude, longitude = h3.cell_to_latlng(cell)
            assert lon_min < longitude < lon_max and lat_min < latitude < lat_max, item.key


def test_prize_badges_events_and_announcements_reference_the_data() -> None:
    codes = {badge.code for badge in data.PRIZE_BADGES}
    assert all(re.fullmatch(CODE_PATTERN, code) for code in codes)
    slugs = {contest.slug for contest in data.CONTESTS}
    assert {contest.prize_badge for contest in data.CONTESTS if contest.prize_badge} <= codes
    events = {event.slug for event in data.EVENTS}
    for event in data.EVENTS:
        assert event.contest is None or event.contest in slugs
        for key in event.gallery:
            item = data.observation(key)
            assert item.expected == "verified" and item.visibility == "public"
    for announcement in data.ANNOUNCEMENTS:
        assert announcement.contest is None or announcement.contest in slugs
        assert announcement.event is None or announcement.event in events
    assert [announcement.published for announcement in data.ANNOUNCEMENTS].count(False) == 1


# --- Social ----------------------------------------------------------------------------------


def _visible_to(user: str, target: str) -> bool:
    """Whether ``user`` may see (and interact with) a post reference."""
    kind, key = target.split(":", 1)
    if kind == "share":
        item = data.observation(key)
        owner, visibility = item.owner, item.visibility
        if item.expected != "verified" or visibility == "private":
            return False
    else:
        post = next(post for post in data.POSTS if post.key == key)
        owner, visibility = post.author, post.visibility
        if post.expected != "published":
            return False
    blocked = {frozenset(pair) for pair in data.BLOCKS}
    if frozenset((user, owner)) in blocked:
        return False
    if user == owner:
        return True
    private = data.user(owner).settings.get("profile_visibility") == "private"
    follows = (user, owner) in data.FOLLOWS
    if private and not follows:
        return False
    return visibility == "public" or follows


def test_the_follow_graph_matches_the_design() -> None:
    edges = [*data.FOLLOWS, *data.PENDING_FOLLOWS]
    assert len(set(edges)) == len(edges)
    assert all(a != b for a, b in edges)
    assert len(data.FOLLOWS) >= 18
    assert ("ayse", "mehmet") in data.FOLLOWS and ("mehmet", "ayse") in data.FOLLOWS
    assert ("ayse", "zeynep") in data.FOLLOWS
    assert data.PENDING_FOLLOWS == (("can", "zeynep"),)
    blocked = {frozenset(pair) for pair in data.BLOCKS}
    assert blocked == {frozenset(("selin", "mehmet"))}
    assert all(frozenset(edge) not in blocked for edge in edges)


def test_posts_and_interactions_match_the_design() -> None:
    kinds = Counter(post.kind for post in data.POSTS if post.expected == "published")
    assert kinds["photo"] == 2 and kinds["note"] >= 3
    assert [post.key for post in data.POSTS if post.expected == "held"] == [data.HELD_NOTE_KEY]
    assert len(set(data.LIKES)) == len(data.LIKES) >= 40
    assert len(set(data.BOOKMARKS)) == len(data.BOOKMARKS) == 10
    assert len(set(data.SPECIES_BOOKMARKS)) == len(data.SPECIES_BOOKMARKS) == 5
    assert len(data.COMMENTS) == 15
    replies = [comment for comment in data.COMMENTS if comment.parent]
    assert len(replies) == 2
    comments = {comment.key: comment for comment in data.COMMENTS}
    for reply in replies:
        assert reply.parent is not None
        parent = comments[reply.parent]
        assert parent.parent is None and parent.target == reply.target
    for user, target in [*data.LIKES, *data.BOOKMARKS]:
        assert _visible_to(user, target), (user, target)
    for comment in data.COMMENTS:
        assert _visible_to(comment.author, comment.target), comment.key
    for user, name in data.SPECIES_BOOKMARKS:
        data.species(name)
        data.user(user)
    assert {key for key, _ in data.CAPTIONS} <= {item.key for item in data.OBSERVATIONS}
    for post in data.POSTS:
        for photo in post.photos:
            assert photo.category_code in CATEGORIES
            data.observation(photo.gps_of)


def test_messages_reports_and_tickets_match_the_design() -> None:
    (conversation,) = data.CONVERSATIONS
    keys = [message.key for message in conversation.messages]
    assert len(set(keys)) == len(keys)
    assert {message.sender for message in conversation.messages} == {"ayse", "mehmet"}
    assert conversation.messages[-1].sender == "mehmet"
    assert conversation.readers == ("mehmet",)
    kinds = {message.kind for message in conversation.messages}
    assert kinds == {"text", "image", "observation_card"}
    for message in conversation.messages:
        if message.observation is not None:
            assert data.observation(message.observation).owner == message.sender
    client_ids = {uuid.uuid5(MESSAGE_NAMESPACE, key) for key in keys}
    assert len(client_ids) == len(keys)
    (report,) = data.REPORTS
    spam = next(comment for comment in data.COMMENTS if comment.key == report.comment)
    assert spam.author == "burak" != report.reporter
    assert _visible_to(report.reporter, spam.target)
    assert [ticket.key for ticket in data.TICKETS if ticket.answered_by] == ["t_zeynep_privacy"]
    assert data.user("deniz").role == "moderator"
