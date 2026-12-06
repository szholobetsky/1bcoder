"""/proc run md <file> renders the file even before any LLM reply: the proc's
arguments are its input then, stdin is empty (it said "no LLM reply yet")."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import chat  # noqa: E402


def _cli():
    c = object.__new__(chat.CoderCLI)
    c.messages, c.last_reply, c.last_translated_reply = [], "", ""
    c.num_ctx, c._current_task, c._agent_tool_names = 8192, "", []
    c._in_agent, c._last_output, c._last_proc_stdout = False, "", ""
    return c


def test_a_proc_with_a_file_runs_without_a_reply(tmp_path, monkeypatch, capsys):
    md = tmp_path / "note.md"
    md.write_text("# Title here\n\nsome text\n", encoding="utf-8")
    monkeypatch.setattr(chat, "_input", lambda *a, **k: "n")
    monkeypatch.chdir(tmp_path)
    out = _cli()._run_proc("md note.md")
    assert "no LLM reply yet" not in capsys.readouterr().out
    assert "Title here" in out


def test_no_reply_and_no_arguments_still_says_so(capsys):
    assert _cli()._run_proc("md") == ""
    assert "no LLM reply yet" in capsys.readouterr().out


def test_a_windows_path_keeps_its_backslashes(tmp_path, monkeypatch):
    md = tmp_path / "abs.md"
    md.write_text("# Absolute one\n", encoding="utf-8")
    monkeypatch.setattr(chat, "_input", lambda *a, **k: "n")
    assert "Absolute one" in _cli()._run_proc(f'md "{md}"')
