import json

from crossby.handoff.readers.grok_build import _export_turns, locate_sessions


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
            }
        ),
        encoding="utf-8",
    )
    [ref] = locate_sessions(checkout)
    assert ref.session_id == session_id
    assert ref.path == session / "session.sqlite"
    assert ref.started_at.timestamp() == 1
    assert locate_sessions(tmp_path / "another-repo") == []


def test_export_keeps_only_visible_turns_and_respects_code_fences():
    turns = _export_turns(
        "## User\n\nCheck this\n\n## Tools\n\n- Read: path\n\n"
        "## Assistant\n\nFound this\n\n```markdown\n## User\n```\n"
    )
    assert [(turn.role, turn.content) for turn in turns] == [
        ("user", "Check this"),
        ("assistant", "Found this\n\n```markdown\n## User\n```"),
    ]
