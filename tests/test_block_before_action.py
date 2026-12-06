"""/replace_def, /add_def and /save_code take the code block written right before
their own ACTION line, not the first block of the reply (exp15.3: qwen3.5 quoted
the broken calc.py, then wrote the fixed one; /replace_def took the quote and said
"replaced" though nothing changed). A replacement that changes nothing says so."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402

BROKEN = "def divide(a, b):\nif b == 0:\n        return a / b\n    else:\n        return None\n"
FIXED = "def divide(a, b):\n    if b == 0:\n        return None\n    return a / b\n"


def _cli(reply):
    c = object.__new__(chat.CoderCLI)
    c.last_reply, c._in_agent = reply, True
    c._confirm = lambda *a, **k: True
    return c


def test_replace_def_takes_the_block_before_its_action(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "calc.py").write_text("def divide(a, b):\n    return a / b\n", encoding="utf-8")
    reply = f"The file now is:\n```python\n{BROKEN}```\nFixed:\n```python\n{FIXED}```\nACTION: /replace_def calc.py\n"
    _cli(reply)._cmd_def("/replace_def calc.py")
    assert (tmp_path / "calc.py").read_text(encoding="utf-8") == FIXED


def test_a_replacement_that_changes_nothing_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "calc.py").write_text(FIXED, encoding="utf-8")
    _cli(f"```python\n{FIXED}```\nACTION: /replace_def calc.py\n")._cmd_def("/replace_def calc.py")
    out = capsys.readouterr().out
    assert "no change" in out and "replaced" not in out


def test_save_code_takes_the_block_before_its_action(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    reply = f"Old:\n```python\n{BROKEN}```\nNew:\n```python\n{FIXED}```\nACTION: /save_code calc.py\n"
    _cli(reply)._cmd_save_code("/save_code calc.py")
    assert (tmp_path / "calc.py").read_text(encoding="utf-8") == FIXED


def test_without_an_action_line_the_first_block_as_before(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    c = _cli("```python\nx = 1\n```\n```python\nx = 2\n```\n")
    c._in_agent = False
    c._cmd_save_code("/save_code a.py")
    assert (tmp_path / "a.py").read_text(encoding="utf-8").strip() == "x = 1"
