import json
from unittest.mock import MagicMock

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
