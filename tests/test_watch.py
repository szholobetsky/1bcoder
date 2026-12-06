"""/watch: files read from disk into every request, in front of the last message,
never stored in the context; agent --watch watches what the agent reads or changes."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


def _write(name, text):
    with open(name, "w", encoding="utf-8") as f:
        f.write(text)


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "WORKDIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    c = object.__new__(chat.CoderCLI)
    c.messages, c.last_reply, c._last_output, c._in_agent = [], "", "", False
    c.num_ctx, c._agent_ctx, c.params = 100000, 0, {}
    c._proc_active = c._proc_before = c._proc_gates = c._proc_gates_post = []
    c._watched, c._agent_watch, c._capturing = [], None, False
    c._stats = {"files_read": 0}
    return c


def test_watch_add_list_clear(cli, capsys):
    _write("a.py", "x = 1\n")
    _write("b.py", "y = 2\n")
    cli._cmd_watch("/watch a.py b.py missing.py")
    assert cli._watched == ["a.py", "b.py"]
    assert "file not found: missing.py" in capsys.readouterr().out
    cli._cmd_watch("/watch clear a.py")
    assert cli._watched == ["b.py"]
    cli._cmd_watch("/watch clear")
    assert cli._watched == []


def test_a_file_named_clear_is_watched_as_dot_slash(cli):
    _write("clear", "data\n")
    cli._cmd_watch("/watch ./clear")
    assert cli._watched == ["./clear"]


def test_watched_content_goes_before_the_last_message_and_is_fresh(cli):
    _write("calc.py", "def add(a, b):\n    return a + b\n")
    cli._cmd_watch("/watch calc.py")
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "first"},
            {"role": "assistant", "content": "ok"}, {"role": "user", "content": "add sub"}]
    sent = cli._with_watched(msgs)
    last = sent[-1]["content"]
    assert last.index("[file: calc.py]") < last.index("add sub") and last.endswith("add sub")
    assert "return a + b" in last
    assert msgs[-1]["content"] == "add sub"          # the stored messages are untouched
    assert sent[1]["content"] == "first"              # only the last user message carries it
    _write("calc.py", "def sub(a, b):\n    return a - b\n")
    again = cli._with_watched(msgs)[-1]["content"]
    assert "return a - b" in again and "return a + b" not in again


def test_nothing_watched_sends_the_messages_as_they_are(cli):
    msgs = [{"role": "user", "content": "hi"}]
    assert cli._with_watched(msgs) is msgs


def test_agent_read_with_watch_answers_with_one_line(cli, capsys):
    _write("calc.py", "def add(a, b):\n    return a + b\n")
    cli._in_agent, cli._agent_watch = True, []
    cli._cmd_read("/read calc.py")
    out = capsys.readouterr().out
    assert "watched" in out and "return a + b" not in out
    assert cli._agent_watch == ["calc.py"]


def test_agent_read_without_watch_shows_the_text(cli, capsys):
    _write("calc.py", "a = 1\nb = 2\n")
    cli._in_agent = True
    cli._cmd_read("/read calc.py")
    assert "a = 1" in capsys.readouterr().out and cli._agent_watch is None


@pytest.mark.parametrize("cmd", ["/read calc.py 1-1", "/read calc.py 1 200"])
def test_agent_watch_reads_the_whole_file_whatever_the_range(cli, capsys, cmd):
    """No map of definitions, no way to know the lines: a range is a guess, the file goes whole."""
    _write("calc.py", "a = 1\nb = 2\n")
    cli._in_agent, cli._agent_watch = True, []
    cli._cmd_read(cmd)
    out = capsys.readouterr().out
    assert cli._agent_watch == ["calc.py"] and "a = 1" not in out and "not found" not in out


def test_agent_watch_takes_the_files_it_changes(cli):
    cli._agent_watch = []
    _write("expr.py", "print(1)\n")
    cli._watch_changed("/save_code expr.py")
    cli._watch_changed("/replace_def calc.py")      # no such file: not watched
    cli._watch_changed("/run python expr.py")       # not a change
    assert cli._agent_watch == ["expr.py"]
    cli._agent_watch = None
    cli._watch_changed("/save_code expr.py")        # --watch off: nothing


def test_the_agent_loop_sends_the_watched_file_with_every_turn(cli, monkeypatch):
    _write("calc.py", "def add(a, b):\n    return a + b\n")
    sent = []
    replies = iter(["ACTION: /read calc.py", "task is done."])

    def fake_stream(msgs, hint=""):
        sent.append(msgs[-1]["content"])
        return next(replies)

    monkeypatch.setattr(cli, "_stream_chat", fake_stream, raising=False)
    monkeypatch.setattr(cli, "_sep", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(cli, "_expand_alias", lambda cmd: cmd, raising=False)
    monkeypatch.setattr(cli, "_truncate_ask_result", lambda cmd, r: r, raising=False)
    monkeypatch.setattr(cli, "_agent_exec", lambda cmd, auto: (cli._cmd_read(cmd), "[watched]")[1], raising=False)
    monkeypatch.setattr(chat, "_input", lambda *a, **k: "n")
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "fix calc.py"}]
    cli._run_agent_watched(True, lambda: cli._run_agent_loop("agent", msgs, 2, True, True))
    assert "return a + b" not in sent[0]              # not read yet
    assert "[file: calc.py]" in sent[1] and "return a + b" in sent[1]
    assert all("return a + b" not in m["content"] for m in msgs)   # never stored
    assert cli._agent_watch is None                    # the agent's own list ends with it


def test_agent_flag_and_agent_file_key(cli, tmp_path):
    assert cli._strip_watch_flag("--watch fix calc.py") == ("fix calc.py", True)
    assert cli._strip_watch_flag("fix calc.py") == ("fix calc.py", False)
    p = tmp_path / "a.txt"
    p.write_text("description = x\nwatch = true\nsystem =\n    s\n", encoding="utf-8")
    assert cli._load_agent_def(str(p))["watch"] is True
