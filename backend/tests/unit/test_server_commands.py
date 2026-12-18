"""Every API server command caps WebSocket frames like the compose command.

The direct-message WebSocket reads client frames of at most
``messages.ws_max_frame_bytes`` (section 8.8). uvicorn's own limit
(``--ws-max-size``, 16 MiB by default) is the first line of defence: it must
equal the largest value the setting accepts, so a frame the application would
refuse anyway is dropped by the server before it is buffered. Both image
stages of ``backend/Dockerfile`` and the compose ``api`` service pass it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from annotated_types import Le

from app.core.config import MessagesSettings

BACKEND_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = BACKEND_ROOT / "Dockerfile"
COMPOSE = BACKEND_ROOT.parent / "docker-compose.yml"

_EXEC_FORM_CMD = re.compile(r"^CMD (\[.*\])$", re.MULTILINE)
_COMPOSE_COMMAND = re.compile(r"^\s+command: (\[.*\])$", re.MULTILINE)


def _largest_frame_setting() -> int:
    field = MessagesSettings.model_fields["ws_max_frame_bytes"]
    bounds = [item.le for item in field.metadata if isinstance(item, Le)]
    assert len(bounds) == 1
    return int(bounds[0])


def _ws_max_size(command: list[str]) -> int:
    assert command.count("--ws-max-size") == 1, f"no --ws-max-size in {command}"
    return int(command[command.index("--ws-max-size") + 1])


def _uvicorn_commands(pattern: re.Pattern[str], text: str) -> list[list[str]]:
    commands = [json.loads(match) for match in pattern.findall(text)]
    return [command for command in commands if command and command[0] == "uvicorn"]


def test_every_image_stage_caps_websocket_frames_at_the_frame_setting_bound() -> None:
    commands = _uvicorn_commands(_EXEC_FORM_CMD, DOCKERFILE.read_text(encoding="utf-8"))

    assert len(commands) == 2  # the dev stage and the runtime stage
    assert {_ws_max_size(command) for command in commands} == {_largest_frame_setting()}


def test_the_compose_api_command_caps_websocket_frames_like_the_image() -> None:
    if not COMPOSE.is_file():
        pytest.skip("docker-compose.yml is not part of this checkout (container run)")

    commands = _uvicorn_commands(_COMPOSE_COMMAND, COMPOSE.read_text(encoding="utf-8"))

    assert len(commands) == 1
    assert _ws_max_size(commands[0]) == _largest_frame_setting()
