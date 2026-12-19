"""Documentation tooling: generate the ER document and check the docs.

``docs/er-diagram.md`` is generated from ``Base.metadata`` and the template
``docs/templates/er-diagram.md.in``: every ``<!-- ER:<domain> -->`` marker
becomes a Mermaid ``erDiagram`` block of that domain's tables and
``<!-- ENUMS -->`` becomes the enum value table. The prose lives in the
template, the schema facts come from the models, so the two cannot drift.

``docs/openapi.json`` is the OpenAPI document of the real API
(:func:`app.api.openapi.build_openapi`), built from the default settings so
the export never depends on the environment it runs in.

Commands (run from ``backend/``; ``make docs`` / ``make openapi`` /
``make docs-check`` wrap them)::

    python scripts/docs_tool.py er            # regenerate docs/er-diagram.md
    python scripts/docs_tool.py openapi       # regenerate docs/openapi.json
    python scripts/docs_tool.py check         # fail if the docs disagree with the code

``check`` verifies that the ER document and the OpenAPI export are up to
date, that every
``table.column`` and constraint/index name quoted in inline code exists, that
the FK deletion policy table lists every foreign key exactly once with its real
``ON DELETE`` action, and that intra-repository links and anchors resolve
(GitHub slug rules).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from geoalchemy2 import Geometry
from pgvector.sqlalchemy import VECTOR
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, INET, JSONB

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api.openapi import build_openapi  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402
from app.model_registry import metadata  # noqa: E402

DEFAULT_REPO_ROOT = BACKEND_DIR.parent
TEMPLATE = Path("docs/templates/er-diagram.md.in")
ER_DOCUMENT = Path("docs/er-diagram.md")
OPENAPI_DOCUMENT = Path("docs/openapi.json")
CHECKED_DOCUMENTS = (
    Path("README.md"),
    Path("docs/architecture.md"),
    Path("docs/api.md"),
    Path("docs/guvenlik-testi.md"),
    ER_DOCUMENT,
)

# Tables of each diagram, in diagram order. Every table appears exactly once.
DOMAINS: dict[str, tuple[str, ...]] = {
    "D1": (
        "users",
        "user_profiles",
        "refresh_tokens",
        "expert_specialties",
        "user_settings",
        "support_tickets",
    ),
    "D2": (
        "taxon_categories",
        "species_encyclopedia",
        "species_media",
        "media_assets",
        "media_embeddings",
        "observations",
        "verification_logs",
    ),
    "D3A": ("journal_entries", "heatmap_cells", "heatmap_contributions"),
    "D3B": (
        "badges",
        "user_badges",
        "contests",
        "contest_categories",
        "contest_participants",
        "contest_entries",
        "announcements",
        "events",
        "event_media",
    ),
    "D4A": (
        "follows",
        "posts",
        "post_media",
        "likes",
        "comments",
        "bookmarks",
        "user_blocks",
        "moderation_reports",
    ),
    "D4B": (
        "dm_conversations",
        "dm_participants",
        "direct_messages",
        "dm_sync_states",
        "dm_sync_events",
        "notifications",
    ),
    "D5": ("outbox_events", "processed_events"),
}
SKIP_COLUMNS = frozenset({"created_at", "updated_at"})

# Short Turkish notes for columns whose meaning is not obvious from the name.
NOTES: dict[str, str] = {
    "users.email": "anonimleştirmede NULL",
    "users.token_version": "JWT ver claim",
    "users.erased_at": "silinen hesabın veri temizliği tamamlandı",
    "user_profiles.avatar_media_id": "avatarın medya kaydı, türev anahtarında sahip yok",
    "refresh_tokens.token_hash": "HMAC-SHA256 (pepper)",
    "refresh_tokens.family_id": "rotasyon ailesi",
    "species_encyclopedia.is_location_sensitive": "GENERATED: endemik, korunan veya IUCN VU/EN/CR",
    "species_encyclopedia.habitat_polygon": "MULTIPOLYGON 4326, GiST",
    "species_encyclopedia.active_months": "1-12",
    "species_encyclopedia.rarity_score": "0-1",
    "species_media.media_id": "referans görselin medya kaydı (kopya tespiti)",
    "media_assets.object_key": "ingested/ sunucu kopyası",
    "media_assets.exif": "HASSAS: deferred + raiseload",
    "media_assets.sha256": "birebir kopya tespiti",
    "media_assets.phash": "64-bit algısal özet",
    "media_assets.dhash": "64-bit fark özeti",
    "media_assets.variants": "türev adı -> bucket ve anahtar",
    "media_assets.original_purged_at": "orijinal silindi, yalnızca EXIF içermeyen türevler kaldı",
    "media_assets.objects_purged_at": "atılan kaydın nesneleri medya GC ile silindi",
    "media_assets.attached_at": "gönderi, mesaj veya avatara bağlandı, bağlanmayan atılır",
    "media_embeddings.embedding": "vector(512), sürüm başına kısmi HNSW",
    "observations.raw_location": "HASSAS: POINT 4326, deferred + raiseload",
    "observations.altitude_m": "HASSAS: GPS yüksekliği, deferred + raiseload",
    "observations.public_altitude_m": "yalnızca exact konumda dolu",
    "observations.is_location_sensitive": "türün hassasiyetinin anlık görüntüsü",
    "observations.requested_location_visibility": "enum LocationVisibility, kullanıcının seçimi",
    "observations.location_visibility": "enum LocationVisibility, uygulanan",
    "observations.public_location": "POINT 4326, gizliyse NULL",
    "observations.generalized_grid_id": "H3 hücre indeksi (int64)",
    "observations.grid_resolution": "H3 çözünürlüğü, hassasta en fazla 6",
    "observations.version_id": "iyimser kilit",
    "observations.confidence_score": "0-1",
    "verification_logs.seq": "deneme içindeki adım sırası",
    "journal_entries.visibility": "enum ContentVisibility, doğrulandığı andaki içerik görünürlüğü",
    "heatmap_cells.h3_index": "H3 hücre indeksi (int64)",
    "heatmap_cells.month": "1-12",
    "heatmap_cells.is_sensitive": "true ise çözünürlük en fazla 6",
    "heatmap_contributions.observation_id": "sayım defteri: katkı veren gözlem başına bir satır",
    "heatmap_contributions.month": "observed_at değerinin UTC ayı, 1-12",
    "heatmap_contributions.cell_r4": "saklanan hücrenin çözünürlük 4 atası (int64)",
    "heatmap_contributions.cell_r5": "çözünürlük 5 atası, saklanan hücre daha kabaysa NULL",
    "heatmap_contributions.cell_r6": "çözünürlük 6 atası, saklanan hücre daha kabaysa NULL",
    "heatmap_contributions.is_sensitive": "sayıldığı andaki konum hassasiyeti",
    "contests.region": "MULTIPOLYGON 4326, GiST",
    "events.location": "POINT 4326, herkese açık buluşma noktası",
    "badges.rule_type": "kural motoru strateji anahtarı",
    "contest_participants.last_scored_at": "puan getiren son katılımın zamanı, eşitlik bozucu",
    "user_badges.context_key": "tekrarlanabilir rozet ayırıcı",
    "user_badges.source_event_id": "tetikleyen olay, FK yok",
    "user_badges.revoked_at": "moderatör geri alması, satır korunur ve yeniden verilmez",
    "user_badges.revoked_by_id": "geri alan moderatör",
    "notifications.dedupe_key": "idempotent oluşturma",
    "follows.accepted_at": "yalnızca kabul edilmiş takipte dolu",
    "posts.status": "enum ContentStatus, is_feed_eligible ile birlikte (CHECK)",
    "posts.moderation_reason": "yalnızca yayında olmayan gönderide dolu",
    "posts.revision": "durum, görünürlük veya silmede artar, akış özeti koruması",
    "posts.edited_at": "son metin düzenlemesi",
    "comments.status": "enum ContentStatus",
    "comments.moderation_reason": "yalnızca yayında olmayan yorumda dolu",
    "moderation_reports.target_id": "polimorfik, FK yok",
    "moderation_reports.source": "enum ReportSource, kullanıcı veya moderasyon hattı",
    "moderation_reports.priority": "0 en acil (hassas konum), 3 en düşük",
    "moderation_reports.target_owner_id": "bildirilen içeriğin sahibi",
    "moderation_reports.rule_name": "sistem bildirimini açan kural",
    "moderation_reports.action": "enum ModerationAction, çözüm kararı",
    "dm_conversations.last_seq": "son mesajın sıra numarası",
    "direct_messages.seq": "konuşma içindeki sıra (1, 2, ...)",
    "direct_messages.client_message_id": "istemcinin verdiği kimlik, idempotent gönderim",
    "dm_participants.last_read_seq": "okunan son mesajın sırası",
    "dm_participants.cleared_through_seq": "bu sıraya kadarki mesajlar kullanıcıdan gizli",
    "dm_participants.accepted_at": "konuşmayı açınca veya yanıtlayınca dolar, temizlemede NULL",
    "dm_participants.last_message_at": "gelen kutusu sırası, temizlemede NULL",
    "dm_sync_states.last_seq": "kullanıcının senkron günlüğündeki son sıra",
    "dm_sync_states.purged_through_seq": "silinmiş günlük öneki",
    "dm_sync_events.seq": "kullanıcı başına boşluksuz, commit sıralı",
    "dm_sync_events.conversation_id": "FK yok, yalnızca kimlik",
    "dm_sync_events.message_id": "FK yok, yalnızca kimlik",
    "support_tickets.response": "moderatörün yanıtı",
    "support_tickets.responded_at": "yanıt zamanı, response ile birlikte",
    "outbox_events.id": "event_id (UUIDv7)",
    "outbox_events.available_at": "yeniden deneme zamanı",
    "processed_events.consumer": "tüketici adı",
}

# Checked in order: subclasses before their bases (BigInteger is an Integer,
# Text a String, CITEXT a Text).
_TYPE_TOKENS: tuple[tuple[type[sa.types.TypeEngine[Any]], str], ...] = (
    (sa.Enum, "varchar"),
    (Geometry, "geometry"),
    (VECTOR, "vector"),
    (sa.Uuid, "uuid"),
    (CITEXT, "citext"),
    (INET, "inet"),
    (JSONB, "jsonb"),
    (sa.SmallInteger, "smallint"),
    (sa.BigInteger, "bigint"),
    (sa.Integer, "int"),
    (sa.Boolean, "bool"),
    (sa.Double, "float8"),
    (sa.Float, "float8"),
    (sa.Text, "text"),
    (sa.String, "varchar"),
)


class DocsError(Exception):
    """The template or the models cannot produce a consistent document."""


def _type_token(column_type: sa.types.TypeEngine[Any]) -> str:
    if isinstance(column_type, ARRAY):
        return f"{_type_token(column_type.item_type)}[]"
    if isinstance(column_type, sa.DateTime):
        return "timestamptz" if column_type.timezone else "timestamp"
    for type_class, token in _TYPE_TOKENS:
        if isinstance(column_type, type_class):
            return token
    raise DocsError(f"no diagram type for {column_type!r}")


def _single_column_uniques(table: sa.Table) -> set[str]:
    names = {column.name for column in table.columns if column.unique}
    for constraint in table.constraints:
        if isinstance(constraint, sa.UniqueConstraint) and len(constraint.columns) == 1:
            names.add(next(iter(constraint.columns)).name)
    return names


def _attribute_line(table: sa.Table, column: sa.Column[Any], uniques: set[str]) -> str:
    keys = []
    if column.primary_key:
        keys.append("PK")
    if column.foreign_keys:
        keys.append("FK")
    if column.name in uniques:
        keys.append("UK")
    note = NOTES.get(f"{table.name}.{column.name}")
    if note is None and isinstance(column.type, sa.Enum) and column.type.enum_class is not None:
        note = f"enum {column.type.enum_class.__name__}"
    parts = [_type_token(column.type), column.name]
    if keys:
        parts.append(", ".join(keys))
    if note:
        if '"' in note:
            raise DocsError(f"note of {table.name}.{column.name} contains a double quote")
        parts.append(f'"{note}"')
    return "    " + " ".join(parts)


def _relationship_lines(table_names: Iterable[str]) -> list[str]:
    lines = []
    for name in table_names:
        table = metadata.tables[name]
        primary_key = {column.name for column in table.primary_key.columns}
        uniques = _single_column_uniques(table)
        unique_sets = [
            {column.name for column in constraint.columns}
            for constraint in table.constraints
            if isinstance(constraint, sa.UniqueConstraint)
        ]
        foreign_keys = sorted(
            table.foreign_key_constraints, key=lambda fk: [column.name for column in fk.columns]
        )
        for foreign_key in foreign_keys:
            columns = [column.name for column in foreign_key.columns]
            column_set = set(columns)
            nullable = any(table.c[column].nullable for column in columns)
            one_to_one = (
                column_set == primary_key
                or (len(columns) == 1 and columns[0] in uniques)
                or column_set in unique_sets
            )
            left = "|o" if nullable else "||"
            right = "o|" if one_to_one else "o{"
            label = columns[0] if len(columns) == 1 else "(" + ", ".join(columns) + ")"
            parent = foreign_key.referred_table.name
            lines.append(f'  {parent} {left}--{right} {name} : "{label}"')
    return lines


def _diagram(domain: str) -> str:
    table_names = DOMAINS[domain]
    lines = ["```mermaid", "erDiagram"]
    for name in table_names:
        table = metadata.tables[name]
        uniques = _single_column_uniques(table)
        lines.append(f"  {name} {{")
        lines.extend(
            _attribute_line(table, column, uniques)
            for column in table.columns
            if column.name not in SKIP_COLUMNS
        )
        lines.append("  }")
    lines.extend(_relationship_lines(table_names))
    lines.append("```")
    return "\n".join(lines)


def _enum_rows() -> str:
    rows = []
    for table in metadata.sorted_tables:
        for column in table.columns:
            column_type = column.type
            if isinstance(column_type, sa.Enum) and column_type.enum_class is not None:
                values = ", ".join(f"`{value}`" for value in column_type.enums)
                enum_name = column_type.enum_class.__name__
                rows.append(
                    (
                        table.name,
                        column.name,
                        f"| `{table.name}.{column.name}` | `{enum_name}` | {values} |",
                    )
                )
    return "\n".join(row for *_, row in sorted(rows))


def render_er_document(template: str) -> str:
    """Return the ER document for ``template`` and the current models."""
    covered = [name for names in DOMAINS.values() for name in names]
    if len(covered) != len(set(covered)):
        raise DocsError("a table is listed in more than one domain")
    if missing := set(metadata.tables) ^ set(covered):
        raise DocsError(f"tables missing from or unknown to DOMAINS: {sorted(missing)}")
    text = template
    for marker, replacement in (
        *((f"<!-- ER:{domain} -->", _diagram(domain)) for domain in DOMAINS),
        ("<!-- ENUMS -->", _enum_rows()),
    ):
        if text.count(marker) != 1:
            raise DocsError(f"the template must contain {marker} exactly once")
        text = text.replace(marker, replacement)
    return text


# --- checks -------------------------------------------------------------------

_FENCED_BLOCK = re.compile(r"```.*?```", flags=re.DOTALL)
_QUALIFIED_COLUMN = re.compile(r"([a-z][a-z0-9_]*)\.([a-z_][a-z0-9_]*)")
_CONSTRAINT_NAME = re.compile(r"(ix|uq|ck|fk|pk)_[a-z0-9_]+")


def _schema_names() -> tuple[dict[str, set[str]], set[str]]:
    columns = {
        name: {column.name for column in table.columns} for name, table in metadata.tables.items()
    }
    names: set[str] = set()
    for table in metadata.tables.values():
        names.update(str(constraint.name) for constraint in table.constraints if constraint.name)
        names.update(str(index.name) for index in table.indexes)
    return columns, names


def check_identifiers(path: Path, text: str) -> list[str]:
    """Inline-code ``table.column`` and constraint/index names must exist."""
    columns, names = _schema_names()
    problems = []
    for token in re.findall(r"`([^`\n]+)`", _FENCED_BLOCK.sub("", text)):
        for part in re.split(r"[\s,()]+", token):
            if (match := _QUALIFIED_COLUMN.fullmatch(part)) and match.group(1) in columns:
                if match.group(2) not in columns[match.group(1)]:
                    problems.append(f"{path}: unknown column {part}")
            elif _CONSTRAINT_NAME.fullmatch(part) and part not in names:
                problems.append(f"{path}: unknown constraint or index {part}")
    return problems


def check_fk_policy_table(path: Path, text: str) -> list[str]:
    """The FK deletion policy section lists every foreign key once, correctly."""
    try:
        section = text.split("## 6. FK silme politikası", 1)[1].split("## 7.", 1)[0]
    except IndexError:
        return [f"{path}: section '## 6. FK silme politikası' not found"]
    problems = []
    documented: dict[str, str] = {}
    for row in section.splitlines():
        if not row.startswith("| `"):
            continue
        cells = [cell.strip() for cell in row.strip("|").split("|")]
        policy = re.findall(r"`([A-Z ]+)`", cells[0])[0]
        for reference in re.findall(r"`([^`]+)`", cells[2]):
            key = reference.replace(" (", ".(")
            if key in documented:
                problems.append(f"{path}: FK listed twice: {reference}")
            documented[key] = policy
    expected: dict[str, str | None] = {}
    for table in metadata.tables.values():
        for foreign_key in table.foreign_key_constraints:
            columns = [column.name for column in foreign_key.columns]
            key = (
                f"{table.name}.{columns[0]}"
                if len(columns) == 1
                else f"{table.name}.(" + ", ".join(columns) + ")"
            )
            expected[key] = foreign_key.ondelete
    for key, policy in expected.items():
        if key not in documented:
            problems.append(f"{path}: FK missing from the policy table: {key}")
        elif documented[key] != policy:
            problems.append(f"{path}: FK policy of {key}: doc {documented[key]}, model {policy}")
    problems.extend(
        f"{path}: policy table lists a non-FK {key}" for key in documented.keys() - expected
    )
    return problems


def github_slug(heading: str) -> str:
    """Anchor GitHub generates for a heading."""
    text = heading.replace("`", "").strip().lower()
    kept = [
        char
        for char in text
        if char in " -_"
        or unicodedata.category(char)[0] in "LMN"
        or unicodedata.category(char) == "Pc"
    ]
    return "".join(kept).replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    seen: dict[str, int] = {}
    anchors = set()
    text = _FENCED_BLOCK.sub("", path.read_text(encoding="utf-8"))
    for match in re.finditer(r"^#{1,6}\s+(.+?)\s*$", text, flags=re.MULTILINE):
        slug = github_slug(match.group(1))
        count = seen.get(slug, 0)
        anchors.add(slug if count == 0 else f"{slug}-{count}")
        seen[slug] = count + 1
    return anchors


def check_links(path: Path, text: str, label: Path) -> list[str]:
    """Relative links point to existing files and existing heading anchors."""
    problems = []
    for target in re.findall(r"\]\(([^)\s]+)\)", _FENCED_BLOCK.sub("", text)):
        if target.startswith(("http://", "https://", "mailto:")):
            continue
        file_part, _, fragment = target.partition("#")
        destination = (path.parent / file_part).resolve() if file_part else path
        if not destination.exists():
            problems.append(f"{label}: missing file {target}")
        elif fragment and destination.suffix == ".md" and fragment not in _anchors(destination):
            problems.append(f"{label}: missing anchor {target}")
    return problems


class DefaultSettings(Settings):
    """The application settings with their defaults only (no environment, no ``.env``)."""

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (init_settings,)


def render_openapi_document() -> str:
    """The OpenAPI document of the application built with the default settings.

    The settings read neither the environment nor a ``.env`` file, so the
    export (``servers`` included) is the same on every machine.
    """
    document = build_openapi(create_app(DefaultSettings()))
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def run_checks(repo_root: Path) -> list[str]:
    template = (repo_root / TEMPLATE).read_text(encoding="utf-8")
    er_document = repo_root / ER_DOCUMENT
    problems = []
    if render_er_document(template) != er_document.read_text(encoding="utf-8"):
        problems.append(f"{ER_DOCUMENT} is out of date: run `make docs`")
    openapi_document = repo_root / OPENAPI_DOCUMENT
    if not openapi_document.is_file() or render_openapi_document() != openapi_document.read_text(
        encoding="utf-8"
    ):
        problems.append(f"{OPENAPI_DOCUMENT} is out of date: run `make openapi`")
    for relative in CHECKED_DOCUMENTS:
        path = repo_root / relative
        text = path.read_text(encoding="utf-8")
        problems += check_identifiers(relative, text)
        problems += check_links(path, text, relative)
    problems += check_fk_policy_table(ER_DOCUMENT, er_document.read_text(encoding="utf-8"))
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("command", choices=("er", "openapi", "check"))
    parser.add_argument("--repo-root", type=Path, default=DEFAULT_REPO_ROOT)
    args = parser.parse_args(argv)
    repo_root: Path = args.repo_root
    try:
        if args.command == "er":
            template = (repo_root / TEMPLATE).read_text(encoding="utf-8")
            (repo_root / ER_DOCUMENT).write_text(render_er_document(template), encoding="utf-8")
            print(f"wrote {ER_DOCUMENT}")
            return 0
        if args.command == "openapi":
            (repo_root / OPENAPI_DOCUMENT).write_text(render_openapi_document(), encoding="utf-8")
            print(f"wrote {OPENAPI_DOCUMENT}")
            return 0
        problems = run_checks(repo_root)
    except DocsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(problem, file=sys.stderr)
    print("docs: no problems" if not problems else f"docs: {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
