"""/save_code over an existing file prints the diff (what was lost): the model reads its
own tool result (exp15.3: granite saved three new functions as calc.py and believed it
had added them)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


def _cli():
    return object.__new__(chat.CoderCLI)


def test_overwrite_of_an_existing_file_shows_the_diff(tmp_path, capsys):
    p = tmp_path / "calc.py"
    p.write_text("def divide(a, b):\n    return a / b\n", encoding="utf-8")
    _cli()._write_saved_files([str(p)], ["def add(a, b):\n    return a + b\n"], "overwrite")
    out = capsys.readouterr().out
    assert "it existed: overwritten" in out
    assert "-def divide(a, b):" in out and "+def add(a, b):" in out


def test_a_new_file_or_the_same_text_is_just_saved(tmp_path, capsys):
    p = tmp_path / "new.py"
    _cli()._write_saved_files([str(p)], ["x = 1\n"], "overwrite")
    _cli()._write_saved_files([str(p)], ["x = 1\n"], "overwrite")
    out = capsys.readouterr().out
    assert out.count("saved →") == 2 and "overwritten" not in out


def test_a_long_diff_keeps_every_removed_line():
    old = "".join(f"old{i}\n" for i in range(50))
    new = "".join(f"new{i}\n" for i in range(50))
    d = chat._overwrite_diff("f", old, new, limit=60)
    assert all(f"-old{i}" in d for i in range(50)) and "more line(s)" in d
