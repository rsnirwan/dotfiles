"""Run: PYTHONDONTWRITEBYTECODE=1 uvx pytest -q -p no:cacheprovider ~/.config/tmux/test_claude_status.py"""
from claude_status import (attach_target, claude_record, is_claude, most_urgent, parse_ps, plan,
                           record_for)

PS = """\
  100     1 -zsh
  101   100 /Users/n/.local/share/claude/versions/2.1.339 --resume lumen
  200     1 -zsh
  201   200 /Users/n/.local/bin/claude attach a5e927f5
  300     1 -zsh
  301   300 vim notes.md
  400     1 -zsh
  401   400 claude --resume parked
  500     1 /Users/n/.local/share/claude/versions/2.1.336 --session-id x
  600     1 -zsh
  601   600 /Users/n/.local/bin/claude attach lumen-tags
"""
RECORDS = [
    {"pid": 101, "name": "lumen", "kind": "interactive", "status": "busy"},
    {"pid": 500, "name": "lumen-tags", "kind": "bg", "jobId": "a5e927f5", "status": "idle"},
    {"pid": 401, "name": "parked", "kind": "interactive", "status": "idle", "parkedJobId": "j2"},
    {"pid": 701, "name": "parked (2)", "kind": "bg", "jobId": "j2", "status": "busy"},
]
PROCS = parse_ps(PS)


def test_parse_ps_keeps_args_with_spaces():
    assert PROCS[201] == (200, "/Users/n/.local/bin/claude attach a5e927f5")


def test_is_claude():
    assert is_claude("/Users/n/.local/bin/claude attach x")
    assert is_claude("/Users/n/.local/share/claude/versions/2.1.339 --resume lumen")
    assert is_claude("claude")
    assert not is_claude("vim notes.md") and not is_claude("-zsh") and not is_claude("")


def test_attach_target():
    assert attach_target("/x/claude attach a5e927f5") == "a5e927f5"
    assert attach_target("/x/claude --resume lumen") is None
    assert attach_target("/x/claude attach") is None


def test_normal_session():
    assert claude_record(100, PROCS, RECORDS)["name"] == "lumen"


def test_attach_viewer_by_id_and_by_name():
    assert claude_record(200, PROCS, RECORDS)["name"] == "lumen-tags"
    assert claude_record(600, PROCS, RECORDS)["name"] == "lumen-tags"


def test_parked_session_follows_its_job():
    assert record_for(401, "claude --resume parked", RECORDS)["status"] == "busy"


def test_non_claude_pane_has_no_record():
    assert claude_record(300, PROCS, RECORDS) is None


def test_most_urgent():
    assert most_urgent(["idle", "busy"]) == "🔹"
    assert most_urgent(["idle", "waiting", "busy"]) == "🔸"
    assert most_urgent(["idle"]) == ""
    assert most_urgent([None, "weird"]) == "" and most_urgent([]) == ""


def test_plan_marks_windows_and_fills_empty_titles():
    panes = [
        {"id": "%1", "window": "@1", "pid": 100, "title": "✳ lumen"},
        {"id": "%2", "window": "@1", "pid": 200, "title": ""},
        {"id": "%3", "window": "@2", "pid": 300, "title": "vim"},
    ]
    emoji, titles = plan(panes, PROCS, RECORDS)
    assert emoji == {"@1": "🔹", "@2": ""}
    assert titles == {"%2": "✳ lumen-tags"}
