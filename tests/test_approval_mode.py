"""One approval mode for the session (_APPROVAL): AUTO answers every [Y/n] question
yes by itself, MANUAL leaves it to the person; agents, scripts and flows read it live,
so a switch (Shift+Tab / F2 while a run works, /yes, `a` at a question) takes the
next question. A default-no question and a retry after an interrupt are never answered."""
import builtins
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_action_line import _run, cli  # noqa: F401,E402

import chat  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_mode(monkeypatch):
    monkeypatch.setattr(chat, "_APPROVAL", chat._Approval())
    monkeypatch.setenv("BCODER_NO_KEYS", "1")
    return chat._APPROVAL


@pytest.mark.parametrize("prompt,ans", [
    ("  execute? [Y/n/e/f/q]: ", "y"),
    ("  run? [Y/n/q]: ", "y"),
    ("Add to context? [Y/n] ", "y"),
    ("[Enter] write  [e] edit  [s] skip spec  [q] quit: ", ""),
    ("  Continue? [y]es [n]o [b]ranch [a]ll: ", "y"),
    ("[ctxtimer] Delete report.csv? [y/N] ", None),
    ("  Response interrupted. Retry current turn? [Y/n/q] or [p]lan: ", None),
    ("  [x] interrupted/failed — retry? [Y/n/q]: ", None),
    ("  Add to main context? [s]ummary / [a]ll / [n]one: ", None),
    ("> ", None),
])
def test_which_questions_auto_answers(prompt, ans):
    assert chat._Approval._kind(prompt) == ans


def test_the_run_decides_until_the_person_chooses(fresh_mode):
    a = fresh_mode
    assert a.auto() is False
    a.push(True)                       # a -y run
    assert a.auto() is True
    a.set(False, quiet=True)           # Shift+Tab during it
    assert a.auto() is False and a.auto(True) is False
    a.pop()
    assert a.auto() is False           # the person's choice stays
    a.set(None, quiet=True)
    assert a.auto() is False and a.auto(True) is True


def test_toggle_flips_what_is_in_force(fresh_mode, capsys):
    fresh_mode.push(True)
    fresh_mode.toggle()
    assert fresh_mode.auto() is False
    fresh_mode.toggle()
    assert fresh_mode.auto() is True
    assert "AUTO" in capsys.readouterr().out


def test_input_answers_by_itself_in_auto(fresh_mode, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", None)          # must not be read
    fresh_mode.set(True, quiet=True)
    assert chat._input("  apply? [Y/n]: ") == "y"
    assert "(auto)" in capsys.readouterr().out


def test_a_default_no_question_still_asks_in_auto(fresh_mode, monkeypatch):
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO("n\n"))
    fresh_mode.set(True, quiet=True)
    assert chat._input("Delete it? [y/N] ") == "n"


def test_a_at_a_question_is_yes_and_auto_on(fresh_mode, monkeypatch):
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO("a\nzzz\n"))
    assert chat._input("  run? [Y/n/q]: ") == "y"
    assert fresh_mode.mode is True
    assert chat._input("  run? [Y/n/q]: ") == "y"      # answered by itself now
    assert sys.stdin.readline() == "zzz\n"


def test_a_keeps_its_own_meaning_where_the_question_has_an_a(fresh_mode, monkeypatch):
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO("a\n"))
    assert chat._input("  Add to main context? [s]ummary / [a]ll / [n]one: ") == "a"
    assert fresh_mode.mode is None


def test_typeahead_goes_to_the_next_question(fresh_mode, monkeypatch):
    import io
    fresh_mode._typeahead = list("fix it\bt")
    monkeypatch.setattr(sys, "stdin", io.StringIO(" now\n"))
    assert chat._input("> ") == "fix it now"


def test_manual_mode_asks_in_an_auto_agent(cli, monkeypatch, fresh_mode):
    asked = []
    monkeypatch.setattr(cli, "_agent_confirm", lambda cmd: asked.append(cmd) or ("skip", None),
                        raising=False)
    fresh_mode.set(False, quiet=True)
    _run(cli, monkeypatch, ["ACTION: /read a.py", "task is done."])   # the agent says auto_exec
    assert asked == ["/read a.py"] and cli.ran == []


def test_auto_mode_runs_without_asking_in_a_manual_agent(cli, monkeypatch, fresh_mode):
    monkeypatch.setattr(cli, "_agent_confirm", lambda cmd: pytest.fail("asked"), raising=False)
    fresh_mode.set(True, quiet=True)
    it = iter(["ACTION: /read a.py", "task is done."])
    monkeypatch.setattr(cli, "_stream_chat", lambda msgs, hint="": next(it), raising=False)
    cli._run_agent_loop("agent", [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}],
                        2, False, False)
    assert cli.ran == ["/read a.py"]


def test_the_agent_loop_leaves_the_stack_as_it_was(cli, monkeypatch, fresh_mode):
    _run(cli, monkeypatch, ["task is done."])
    assert fresh_mode.stack == []


def test_confirm_in_an_agent_follows_the_mode(fresh_mode):
    c = object.__new__(chat.CoderCLI)
    c._in_agent, c._last_output = True, ""
    fresh_mode.set(True, quiet=True)
    assert c._confirm("  apply? [Y/n]:") is True


def test_a_flow_input_follows_the_mode(fresh_mode, monkeypatch):
    monkeypatch.setattr(chat, "_ORIG_INPUT", lambda p="": pytest.fail("read the keyboard"))
    fresh_mode.set(True, quiet=True)
    assert chat._approval_builtin_input("  Continue? [y]es [n]o [b]ranch [a]ll: ") == "y"
    monkeypatch.setattr(chat, "_ORIG_INPUT", lambda p="": "typed")
    assert chat._approval_builtin_input("  comment (optional): ") == "typed"


def test_yes_command(fresh_mode, capsys):
    c = object.__new__(chat.CoderCLI)
    c._cmd_yes("/yes on")
    assert fresh_mode.mode is True
    c._cmd_yes("/yes off")
    assert fresh_mode.mode is False
    c._cmd_yes("/yes default")
    assert fresh_mode.mode is None
    c._cmd_yes("/yes maybe")
    assert "WRONG COMMAND FORMAT" in capsys.readouterr().out



@pytest.mark.parametrize("vk,alt,ctrl,shift,hit", [
    (0x4D, True, False, False, True),      # Alt+M
    (0x4D, True, True, False, False),      # AltGr+M (Ctrl+Alt): a letter of some layouts
    (0x4D, False, True, False, False),     # Ctrl+M = Enter in characters
    (0x0D, False, False, False, False),    # Enter
    (0x4D, False, False, False, False),    # m
    (0x09, False, False, True, True),      # Shift+Tab
    (0x09, False, False, False, False),    # Tab
    (0x71, False, False, False, True),     # F2
])
def test_the_switch_keys(vk, alt, ctrl, shift, hit):
    assert chat._Approval._is_switch(vk, alt, ctrl, shift) is hit


def test_a_switch_prints_the_mode(fresh_mode, capsys):
    fresh_mode.set(True)
    assert "MODE: AUTO" in capsys.readouterr().out
    fresh_mode.set(False)
    assert "MODE: MANUAL" in capsys.readouterr().out


def test_a_question_asked_by_hand_in_a_run_shows_the_mode(fresh_mode):
    assert fresh_mode.shown("  run? [Y/n/q]: ") == "  run? [Y/n/q]: "      # no run: as it was
    fresh_mode.push(False)
    assert "[MANUAL" in fresh_mode.shown("  run? [Y/n/q]: ")
    assert fresh_mode.shown("  comment: ") == "  comment: "
    fresh_mode.pop()


def test_an_auto_answer_shows_the_mode(fresh_mode, capsys):
    fresh_mode.set(True, quiet=True)
    chat._input("  execute? [Y/n/e/f/q]: ")
    assert "[AUTO]" in capsys.readouterr().out
