"""/ctx cut N: the N oldest messages go; the savepoint (an index into messages) moves with them."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


def _cli(n):
    c = object.__new__(chat.CoderCLI)
    c.messages = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"} for i in range(n)]
    c.num_ctx, c._savepoint = 8192, None
    return c


def test_cut_n_removes_the_oldest():
    c = _cli(5)
    c._cmd_ctx("/ctx cut 2")
    assert [m["content"] for m in c.messages] == ["m2", "m3", "m4"]


def test_cut_more_than_there_is_empties_it(capsys):
    c = _cli(3)
    c._cmd_ctx("/ctx cut 10")
    assert c.messages == [] and "removed 3" in capsys.readouterr().out


def test_cut_moves_the_savepoint():
    c = _cli(6)
    c._savepoint = 4
    c._cmd_ctx("/ctx cut 3")
    assert c._savepoint == 1 and c.messages[c._savepoint]["content"] == "m4"
    c._cmd_ctx("/ctx cut 5")
    assert c._savepoint == 0


def test_cut_n_must_be_a_positive_number(capsys):
    c = _cli(3)
    c._cmd_ctx("/ctx cut x")
    c._cmd_ctx("/ctx cut 0")
    assert len(c.messages) == 3 and "usage: /ctx cut [N]" in capsys.readouterr().out


def test_cut_without_n_still_fits_the_limit(capsys):
    c = _cli(3)
    c._cmd_ctx("/ctx cut")
    assert len(c.messages) == 3 and "nothing to cut" in capsys.readouterr().out
