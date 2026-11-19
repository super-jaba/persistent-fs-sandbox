import asyncio
from pathlib import Path
from typing import Any, cast

import pytest
from claude_agent_sdk import HookContext, HookInput
from PIL import Image

from sandbox.hooks import build_hooks, image_pixels
from sandbox.shipper import TranscriptShipper
from sandbox.state import TurnState


def _image(path: Path, size: tuple[int, int]) -> Path:
    Image.new("1", size).save(path)
    return path


def _read(tmp_path: Path, file_path: str, *, max_pixels: int) -> dict[str, Any]:
    hooks = build_hooks(
        cast(TranscriptShipper, None),
        TurnState(),
        timeout_s=90,
        max_image_pixels=max_pixels,
    )
    (matcher,) = [m for m in hooks["PreToolUse"] if m.matcher == "Read"]
    input_data = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Read",
        "tool_input": {"file_path": file_path},
        "cwd": str(tmp_path),
    }
    output = asyncio.run(
        matcher.hooks[0](
            cast(HookInput, input_data), "toolu_1", cast(HookContext, {"signal": None})
        )
    )
    return cast(dict[str, Any], output)


def test_denies_image_over_limit(tmp_path: Path) -> None:
    _image(tmp_path / "big.png", (4000, 3000))
    output = _read(tmp_path, "big.png", max_pixels=10_000_000)
    decision = output["hookSpecificOutput"]
    assert decision["permissionDecision"] == "deny"
    assert "12 megapixels" in decision["permissionDecisionReason"]
    assert "limit is 10" in decision["permissionDecisionReason"]


@pytest.mark.parametrize("name", ["small.png", "small.JPG"])
def test_allows_image_within_limit(tmp_path: Path, name: str) -> None:
    Image.new("RGB", (100, 100)).save(tmp_path / name, format="PNG")
    assert _read(tmp_path, str(tmp_path / name), max_pixels=10_000) == {}


@pytest.mark.parametrize(
    "name,content",
    [("notes.txt", b"x" * 100), ("fake.png", b"not an image"), ("missing.png", None)],
)
def test_allows_what_isnt_an_image(
    tmp_path: Path, name: str, content: bytes | None
) -> None:
    if content is not None:
        (tmp_path / name).write_bytes(content)
    assert _read(tmp_path, name, max_pixels=1) == {}


def test_image_pixels_reads_only_the_header(tmp_path: Path) -> None:
    # 200 megapixels: over Pillow's own bomb limit, yet only the header is read.
    path = _image(tmp_path / "huge.png", (20_000, 10_000))
    assert image_pixels(path) == 200_000_000
