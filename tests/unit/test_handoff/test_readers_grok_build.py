import json
from unittest.mock import MagicMock

import pytest

from crossby.handoff.models import SessionRef
from crossby.handoff.readers.grok_build import locate_sessions, read_session


def test_locate_sessions_matches_workspace_and_native_id(tmp_path, monkeypatch):
    home = tmp_path / "grok"
    monkeypatch.setenv("GROK_HOME", str(home))
    checkout = tmp_path / "repo"
    session_id = "23fc622f-92bc-479f-a970-e7b61cc407ab"
    session = home / "agent-host" / "sessions" / session_id
    session.mkdir(parents=True)
    (session / "session.sqlite").touch()
    (session / "meta.json").write_text(
        json.dumps(
            {
                "sessionId": session_id,
                "workspacePaths": [str(checkout)],
                "createdAtMs": 1000,
                "updatedAtMs": 2000,
            }
        ),
        encoding="utf-8",
    )
    [ref] = locate_sessions(checkout)
    assert ref.session_id == session_id
    assert ref.path == session / "session.sqlite"
    assert ref.started_at.timestamp() == 2
    assert locate_sessions(tmp_path / "another-repo") == []


def test_replay_preserves_native_roles_and_ignores_non_message_updates(tmp_path, monkeypatch):
    from crossby.handoff.models import SessionRef

    sid = "23fc622f-92bc-479f-a970-e7b61cc407ab"
    ref = SessionRef(
        tool_id="cursor",
        session_id=sid,
        path=tmp_path / "session.sqlite",
        cwd=tmp_path,
        started_at="2026-12-04T00:00:00Z",
    )
    rpc = MagicMock()
    rpc.__enter__.return_value = rpc
    monkeypatch.setattr("crossby.handoff.readers.grok_build.JsonRpcProcess", lambda *a, **kw: rpc)
    monkeypatch.setattr("crossby.handoff.readers.grok_build._REPLAY_TURN_LIMIT", 2)
    replay = [
        ("user_message_chunk", "Check"),
        ("user_message_chunk", " "),
        ("user_message_chunk", "this"),
        ("agent_thought_chunk", "Internal"),
        ("agent_message_chunk", "## User"),
        ("agent_message_chunk", "\n\n"),
        ("agent_message_chunk", "This is part of the assistant's message in src/"),
        ("agent_message_chunk", "main.py."),
    ]
    rpc.read.side_effect = [
        {"id": 1, "result": {}},
        {"id": 2, "result": {}},
        *[
            {
                "method": "session/update",
                "params": {
                    "sessionId": sid,
                    "update": {"sessionUpdate": kind, "content": {"type": "text", "text": text}},
                },
            }
            for kind, text in replay
        ],
        {"id": 3, "result": {"_meta": {"sessionId": sid}}},
        {"id": 4, "result": {}},
    ]
    transcript = read_session(ref, ["agent", "acp"], lambda _: {"methodId": "cached_token"})
    assert [(turn.role, turn.content) for turn in transcript.turns] == [
        ("user", "Check this"),
        ("assistant", "## User\n\nThis is part of the assistant's message in src/main.py."),
    ]
    assert not transcript.truncated
    assert [call.args[1] for call in rpc.request.call_args_list] == [
        "initialize",
        "authenticate",
        "session/load",
        "session/close",
    ]


def _make_ref(tmp_path, sid="23fc622f-92bc-479f-a970-e7b61cc407ab") -> SessionRef:
    return SessionRef(
        tool_id="grok",
        session_id=sid,
        path=tmp_path / "session.sqlite",
        cwd=tmp_path,
        started_at="2026-12-04T00:00:00Z",
    )


def _success_rpc(sid: str, text: str = "hello") -> MagicMock:
    rpc = MagicMock()
    rpc.__enter__.return_value = rpc
    rpc.read.side_effect = [
        {"id": 1, "result": {}},
        {"id": 2, "result": {}},
        {
            "method": "session/update",
            "params": {
                "sessionId": sid,
                "update": {
                    "sessionUpdate": "user_message_chunk",
                    "content": {"type": "text", "text": text},
                },
            },
        },
        {"id": 3, "result": {"_meta": {"sessionId": sid}}},
        {"id": 4, "result": {}},
    ]
    return rpc


@pytest.mark.parametrize("profile", ["off", "workspace", "custom-profile"])
def test_read_session_uses_sidecar_sandbox_profile_on_first_attempt(
    tmp_path, monkeypatch, profile
):
    ref = _make_ref(tmp_path)
    (tmp_path / "grok-sandbox-profile").write_text(f"{profile}\n", encoding="utf-8")
    seen_profiles: list[str | None] = []

    def make_rpc(cmd, **_kw):
        return _success_rpc(ref.session_id)

    monkeypatch.setattr("crossby.handoff.readers.grok_build.JsonRpcProcess", make_rpc)

    def build_cmd(selected: str | None) -> list[str]:
        seen_profiles.append(selected)
        return ["grok", f"--sandbox={selected or 'enabled'}", "acp"]

    transcript = read_session(ref, build_cmd, lambda _: {"methodId": "cached_token"})
    assert seen_profiles == [profile]
    assert [(t.role, t.content) for t in transcript.turns] == [("user", "hello")]


@pytest.mark.parametrize(
    "raw_content",
    [
        None,
        "",
        "   \n",
        "--always-approve",
        "two words",
        "bad\x00profile",
        "x" * 257,
        "symlink",
    ],
)
def test_read_session_ignores_invalid_or_unsafe_sidecar_sandbox_profile(
    tmp_path, monkeypatch, raw_content
):
    ref = _make_ref(tmp_path)
    profile_file = tmp_path / "grok-sandbox-profile"
    if raw_content == "symlink":
        target = tmp_path / "real-profile"
        target.write_text("off", encoding="utf-8")
        profile_file.symlink_to(target)
    elif raw_content is not None:
        profile_file.write_text(raw_content, encoding="utf-8")

    seen_profiles: list[str | None] = []
    monkeypatch.setattr(
        "crossby.handoff.readers.grok_build.JsonRpcProcess",
        lambda *_a, **_kw: _success_rpc(ref.session_id),
    )

    def build_cmd(selected: str | None) -> list[str]:
        seen_profiles.append(selected)
        return ["grok", f"--sandbox={selected or 'enabled'}", "acp"]

    read_session(ref, build_cmd, lambda _: {"methodId": "cached_token"})
    assert seen_profiles == [None]


def test_read_session_retries_once_on_sandbox_mismatch_when_sidecar_missing_or_stale(
    tmp_path, monkeypatch
):
    ref = _make_ref(tmp_path)
    (tmp_path / "grok-sandbox-profile").write_text("workspace", encoding="utf-8")
    seen_commands: list[list[str]] = []

    mismatch_rpc = MagicMock()
    mismatch_rpc.__enter__.return_value = mismatch_rpc
    mismatch_rpc.read.side_effect = [
        {"id": 1, "result": {}},
        {"id": 2, "result": {}},
        {
            "id": 3,
            "error": {
                "code": -32600,
                "message": "Invalid request",
                "data": {
                    "code": "sandbox_mismatch",
                    "message": (
                        f"session '{ref.session_id}' was saved under sandbox profile 'off', "
                        "not 'workspace'"
                    ),
                },
            },
        },
    ]
    success_rpc = _success_rpc(ref.session_id, text="recovered")
    processes = iter([mismatch_rpc, success_rpc])

    def fake_process(cmd, **_kw):
        seen_commands.append(cmd)
        return next(processes)

    monkeypatch.setattr("crossby.handoff.readers.grok_build.JsonRpcProcess", fake_process)
    transcript = read_session(
        ref,
        lambda selected: ["grok", f"--sandbox={selected or 'enabled'}", "acp"],
        lambda _: {"methodId": "cached_token"},
    )
    assert seen_commands == [
        ["grok", "--sandbox=workspace", "acp"],
        ["grok", "--sandbox=off", "acp"],
    ]
    assert [(t.role, t.content) for t in transcript.turns] == [("user", "recovered")]


def test_read_session_bounds_sandbox_mismatch_retry_to_once_and_surfaces_detail(
    tmp_path, monkeypatch
):
    ref = _make_ref(tmp_path)
    seen_profiles: list[str | None] = []

    def mismatch(saved: str) -> MagicMock:
        rpc = MagicMock()
        rpc.__enter__.return_value = rpc
        rpc.read.side_effect = [
            {"id": 1, "result": {}},
            {"id": 2, "result": {}},
            {
                "id": 3,
                "error": {
                    "code": -32600,
                    "message": "Invalid request",
                    "data": {
                        "code": "sandbox_mismatch",
                        "message": (
                            f"session '{ref.session_id}' was saved under sandbox profile "
                            f"'{saved}', not 'other'"
                        ),
                    },
                },
            },
        ]
        return rpc

    processes = iter([mismatch("off"), mismatch("custom")])
    monkeypatch.setattr(
        "crossby.handoff.readers.grok_build.JsonRpcProcess",
        lambda *_a, **_kw: next(processes),
    )

    def build_cmd(selected: str | None) -> list[str]:
        seen_profiles.append(selected)
        return ["grok", f"--sandbox={selected or 'enabled'}", "acp"]

    with pytest.raises(OSError, match="saved under sandbox profile 'custom'"):
        read_session(ref, build_cmd, lambda _: {"methodId": "cached_token"})
    assert seen_profiles == [None, "off"]


@pytest.mark.parametrize(
    ("error_payload", "expected_detail"),
    [
        (
            {"code": -32000, "message": "Invalid request", "data": {"message": "session missing"}},
            "session missing",
        ),
        (
            {"code": -32000, "message": "Transport rejected"},
            "Transport rejected",
        ),
    ],
)
def test_read_session_surfaces_non_mismatch_rpc_error_detail(
    tmp_path, monkeypatch, error_payload, expected_detail
):
    ref = _make_ref(tmp_path)
    rpc = MagicMock()
    rpc.__enter__.return_value = rpc
    rpc.read.side_effect = [
        {"id": 1, "result": {}},
        {"id": 2, "result": {}},
        {"id": 3, "error": error_payload},
    ]
    monkeypatch.setattr("crossby.handoff.readers.grok_build.JsonRpcProcess", lambda *_a, **_kw: rpc)

    with pytest.raises(OSError, match=expected_detail):
        read_session(ref, ["grok", "acp"], lambda _: {"methodId": "cached_token"})
