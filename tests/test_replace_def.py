"""/replace_def and /add_def: the last reply's code block goes in as one whole
definition; the model writes no line numbers and no old text."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    c = object.__new__(chat.CoderCLI)
    c.last_reply = ""
    monkeypatch.setattr(c, "_confirm", lambda *a, **k: True, raising=False)
    return c


def _write(name, text):
    with open(name, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def _read(name):
    with open(name, encoding="utf-8", newline="") as f:
        return f.read()


def test_replace_def_from_the_reply(cli, capsys):
    _write("calc.py", "def add(a, b):\r\n    return a - b\r\n\r\ndef mul(a, b):\r\n    return a * b\r\n")
    cli.last_reply = "The sign is wrong.\n```python\ndef add(a, b):\n    return a + b\n```\nACTION: /replace_def calc.py"
    cli._cmd_def("/replace_def calc.py")
    assert _read("calc.py") == "def add(a, b):\r\n    return a + b\r\n\r\ndef mul(a, b):\r\n    return a * b\r\n"
    assert "[replace_def] add: lines 1-2 of calc.py replaced" in capsys.readouterr().out


def test_replace_def_error_tells_the_model_what_exists(cli, capsys):
    _write("calc.py", "def add(a, b):\n    return a\n")
    cli.last_reply = "```python\ndef plus(a, b):\n    return a + b\n```"
    cli._cmd_def("/replace_def calc.py")
    out = capsys.readouterr().out
    assert "no definition named 'plus'" in out and "add (1)" in out
    assert _read("calc.py") == "def add(a, b):\n    return a\n"


def test_no_code_block_says_how(cli, capsys):
    _write("calc.py", "def add(a, b):\n    return a\n")
    cli.last_reply = "ACTION: /replace_def calc.py"
    cli._cmd_def("/replace_def calc.py")
    assert "write the whole definition in one ``` block" in capsys.readouterr().out


def test_add_def_after_a_function(cli):
    _write("A.java", "class A {\n    int f() {\n        return 1;\n    }\n}\n")
    cli.last_reply = "```java\nint g() {\n    return 2;\n}\n```\nACTION: /add_def A.java f"
    cli._cmd_def("/add_def A.java f")
    assert _read("A.java") == ("class A {\n    int f() {\n        return 1;\n    }\n\n"
                               "    int g() {\n        return 2;\n    }\n}\n")


def test_agent_sees_one_short_form():
    text = chat.get_help_list(["replace_def", "add_def"])
    assert text.splitlines()[0] == "/replace_def <file>"
    assert "name|line" not in text and "after>" not in text


def test_an_agent_file_runs_only_its_own_tools(cli):
    cli._agent_tool_names = ["read", "replace_def", "note list"]
    assert cli._agent_tool_allowed("/replace_def calc.py")
    assert cli._agent_tool_allowed("/note list")
    assert not cli._agent_tool_allowed("/tree")
    assert not cli._agent_tool_allowed("/note def x y")
    cli._agent_tool_names = None
    assert cli._agent_tool_allowed("/tree")
