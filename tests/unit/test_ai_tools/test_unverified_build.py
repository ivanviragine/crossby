"""A CLI older than the build crossby verified is refused, unless the caller allows it.

``allow_unverified_build`` runs an unattended session on such a build with a warning
naming each floor it missed. It does not waive ``require_blocked`` (channels are
reported only at or above the read-only floor), brokered sessions reject it, and a
version that could not be read is still refused.

Codex is the example: its unattended floor is 0.154.0, and its read-only and resume
floors are 0.166.0.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from crossby.ai_tools.base import AbstractAITool
from crossby.ai_tools.headless import (
    HeadlessRequestError,
    HeadlessRequirementError,
    HeadlessUnsupportedError,
)
from crossby.models.ai import (
    AIToolID,
    HeadlessInteractionMode,
    HeadlessTerminalStatus,
    RestrictionChannel,
    RestrictionState,
)
from crossby.utils.versioning import BinaryVersion, VersionProbe, VersionProbeStatus
from tests.unit.test_ai_tools.test_restrictions import SUCCESS, _at_build, _recording_cli, _request

CODEX = AIToolID.CODEX
BELOW_MODE_FLOOR = "0.100.0"
BELOW_READ_ONLY_FLOOR = "0.160.0"
AT_FLOOR = "0.166.0"
SESSION = "019cb497-ec14-7453-9224-ab7ac2d1c001"

# (build, request fields, the floor the warning names)
MISSED = [
    (BELOW_MODE_FLOOR, {}, "unattended sessions"),
    (BELOW_READ_ONLY_FLOOR, {"read_only": True}, "read-only sessions"),
    (BELOW_READ_ONLY_FLOOR, {"resume_id": SESSION}, "resuming a session"),
    (AT_FLOOR, {"minimum_version": "9.9.9"}, "this session"),
]


def _cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, version: str) -> tuple[Any, Path]:
    record = tmp_path / "ran.json"
    adapter = _at_build(monkeypatch, CODEX, _recording_cli(record, SUCCESS[CODEX], ()), version)
    return adapter, record


@pytest.mark.parametrize(("build", "fields", "what"), MISSED)
def test_an_older_build_is_refused_and_the_message_names_the_way_out(
    build: str, fields: dict[str, Any], what: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, record = _cli(monkeypatch, tmp_path, build)
    with pytest.raises(HeadlessUnsupportedError) as raised:
        adapter.run_headless_session(_request(tmp_path, **fields))
    message = str(raised.value)
    assert "crossby tools update --tool codex" in message
    assert "allow_unverified_build" in message
    assert not record.exists()


@pytest.mark.parametrize(("build", "fields", "what"), MISSED)
def test_allowing_it_preflights_with_a_warning_for_each_floor_missed(
    build: str, fields: dict[str, Any], what: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, record = _cli(monkeypatch, tmp_path, build)
    report = adapter.preflight_headless_session(
        _request(tmp_path, allow_unverified_build=True, **fields)
    )
    assert any(what in w and build in w and "running it unverified" in w for w in report.warnings)
    assert not record.exists()


def test_allowing_it_runs_the_session_and_the_result_carries_the_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, record = _cli(monkeypatch, tmp_path, BELOW_READ_ONLY_FLOOR)
    request = _request(tmp_path, read_only=True, allow_unverified_build=True)
    result = adapter.run_headless_session(request)
    assert result.status is HeadlessTerminalStatus.SUCCEEDED
    assert record.exists()
    assert any("read-only sessions" in w and "0.166.0" in w for w in result.warnings)


def test_on_an_older_build_every_channel_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, _record = _cli(monkeypatch, tmp_path, BELOW_READ_ONLY_FLOOR)
    report = adapter.preflight_headless_session(
        _request(tmp_path, read_only=True, allow_unverified_build=True)
    )
    assert report.restrictions
    assert all(item.state is RestrictionState.UNKNOWN for item in report.restrictions)


def test_allowing_it_does_not_waive_a_required_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, record = _cli(monkeypatch, tmp_path, BELOW_READ_ONLY_FLOOR)
    request = _request(
        tmp_path,
        read_only=True,
        allow_unverified_build=True,
        require_blocked=frozenset({RestrictionChannel.FILE_EDITS}),
    )
    with pytest.raises(HeadlessRequirementError):
        adapter.run_headless_session(request)
    assert not record.exists()


def test_a_build_at_the_floor_gets_no_unverified_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, _record = _cli(monkeypatch, tmp_path, AT_FLOOR)
    report = adapter.preflight_headless_session(
        _request(tmp_path, read_only=True, allow_unverified_build=True)
    )
    assert not any("unverified" in w for w in report.warnings)


def test_a_brokered_session_rejects_the_option(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, _record = _cli(monkeypatch, tmp_path, AT_FLOOR)
    request = _request(
        tmp_path,
        interaction_mode=HeadlessInteractionMode.BROKERED,
        allow_unverified_build=True,
    )
    with pytest.raises(HeadlessRequestError, match="allow_unverified_build"):
        adapter.preflight_headless_session(request, interaction_handler=lambda _interaction: None)


# -- the detection step: an unreadable version is never allowed -----------------------


def _detected(monkeypatch: pytest.MonkeyPatch, version: BinaryVersion | None) -> AbstractAITool:
    monkeypatch.setattr(
        "crossby.utils.versioning.detect_binary_version_info", lambda *_a, **_k: version
    )
    monkeypatch.setattr(
        "crossby.utils.versioning.probe_binary_version",
        lambda *_a, **_k: VersionProbe(VersionProbeStatus.FAILED, None),
    )
    return AbstractAITool.get(CODEX)


def test_detection_refuses_an_older_build_unless_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    old = BinaryVersion((0, 100, 0), "codex-cli 0.100.0")
    adapter = _detected(monkeypatch, old)
    with pytest.raises(HeadlessUnsupportedError, match="crossby tools update --tool codex"):
        adapter._detect_headless_version(timeout_seconds=1)
    assert adapter._detect_headless_version(timeout_seconds=1, allow_below_floor=True) == old


def test_detection_still_refuses_an_unreadable_version_even_when_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _detected(monkeypatch, None)
    with pytest.raises(HeadlessUnsupportedError, match="installed version unknown") as raised:
        adapter._detect_headless_version(timeout_seconds=1, allow_below_floor=True)
    # Nothing was read, so there is nothing to update or allow.
    assert "allow_unverified_build" not in str(raised.value)
