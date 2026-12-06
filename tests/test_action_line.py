"""An ACTION is a command only where ACTION: starts the line (indent allowed),
as the action-required gate reads it; /save_code in an agent
takes only file names and never writes the reply itself into a file.
qwen3.5:2b wrote "…via an `ACTION: /save_code calc.py` command via the tool
interface…": every word became a file, and calc.py got the prose."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "WORKDIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    c = object.__new__(chat.CoderCLI)
    c.messages, c.last_reply, c._last_output, c._in_agent = [], "", "", False
    c.num_ctx, c._agent_ctx, c.params = 100000, 0, {}
    c._proc_active = c._proc_before = c._proc_gates = c._proc_gates_post = []
    c.ran = []
    monkeypatch.setattr(c, "_sep", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(c, "_agent_exec", lambda cmd, auto: c.ran.append(cmd) or f"result of {cmd}", raising=False)
    monkeypatch.setattr(c, "_expand_alias", lambda cmd: cmd, raising=False)
    monkeypatch.setattr(c, "_truncate_ask_result", lambda cmd, r: r, raising=False)
    monkeypatch.setattr(chat, "_input", lambda *a, **k: "n")
    return c


def _run(cli, monkeypatch, replies):
    it = iter(replies)
    monkeypatch.setattr(cli, "_stream_chat", lambda msgs, hint="": next(it), raising=False)
    cli._run_agent_loop("agent", [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}],
                        len(replies), True, True)


def test_an_action_quoted_mid_sentence_is_not_run(cli, monkeypatch):
    _run(cli, monkeypatch, ["I did not execute the save command via an `ACTION: /save_code calc.py` "
                            "command via the tool interface properly. task is done."])
    assert cli.ran == []


@pytest.mark.parametrize("line,cmd", [
    ("ACTION: /read calc.py", "/read calc.py"),
    ("    ACTION: /ls src", "/ls src"),
])
def test_an_action_that_starts_the_line_runs(cli, monkeypatch, line, cmd):
    _run(cli, monkeypatch, [f"Let me look.\n{line}", "task is done."])
    assert cli.ran == [cmd]


@pytest.mark.parametrize("line", ["1. ACTION: /ls src", "- ACTION: /tree", "**ACTION:** /read a.py",
                                  "`ACTION: /read a.py`", "Next: ACTION: /read a.py"])
def test_an_action_after_anything_else_is_not_run(cli, monkeypatch, line):
    _run(cli, monkeypatch, [f"Let me look.\n{line}\ntask is done."])
    assert cli.ran == []


def _write(name, text):
    with open(name, "w", encoding="utf-8") as f:
        f.write(text)


def _read(name):
    with open(name, encoding="utf-8") as f:
        return f.read()


@pytest.fixture
def agent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    c = object.__new__(chat.CoderCLI)
    c._in_agent = True
    monkeypatch.setattr(c, "_confirm", lambda *a, **k: True, raising=False)
    return c


def test_save_code_in_an_agent_never_writes_the_reply_into_the_file(agent, capsys):
    _write("calc.py", "def add(a, b):\n    return a + b\n")
    agent.last_reply = "I will save it now.\nACTION: /save_code calc.py"
    agent._cmd_save_code("/save_code calc.py")
    assert _read("calc.py") == "def add(a, b):\n    return a + b\n"
    assert "no ``` code block" in capsys.readouterr().out


def test_save_code_in_an_agent_takes_only_file_names(agent, tmp_path):
    agent.last_reply = "```python\nprint(1)\n```"
    agent._cmd_save_code("/save_code expr.py command via the tool interface properly")
    assert sorted(os.listdir(tmp_path)) == ["expr.py"]
    agent._cmd_save_code("/save_code Makefile")
    assert "Makefile" in os.listdir(tmp_path)


def test_save_code_for_a_person_still_saves_the_reply(agent, tmp_path):
    agent._in_agent = False
    agent.last_reply = "plain text, no fence"
    agent._cmd_save_code("/save_code notes.txt")
    assert _read("notes.txt") == "plain text, no fence"


@pytest.mark.parametrize("line", ["Action: /read calc.py", "action: /read calc.py", "  Action:/read calc.py"])
def test_action_in_any_case_at_a_line_start_runs(cli, monkeypatch, line):
    """qwen3.5 wrote "Action: /save_code expr.py" — the gate and the loop missed it."""
    _run(cli, monkeypatch, [f"Let me look.\n{line}", "task is done."])
    assert cli.ran == ["/read calc.py"]


def test_the_word_action_in_prose_is_not_run(cli, monkeypatch):
    _run(cli, monkeypatch, ["The action: read calc.py first, then fix it.\ntask is done."])
    assert cli.ran == []
