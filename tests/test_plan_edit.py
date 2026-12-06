"""[p]lan: the person edits the steps still to do — after the pre-plan (before its ACTION
runs), at a stop ([p] next to [c]), and after Ctrl+C during a reply."""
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
    return c


def _model(cli, monkeypatch, replies):
    seen, it = [], iter(replies)

    def fake(msgs, hint=""):
        seen.append([m["content"] for m in msgs])
        r = next(it)
        return None if r is KeyboardInterrupt else r
    monkeypatch.setattr(cli, "_stream_chat", fake, raising=False)
    return seen


def _keys(monkeypatch, *answers):
    it = iter(answers)
    monkeypatch.setattr(chat, "_input", lambda *a, **k: next(it))


def _editor(cli, monkeypatch, *plans):
    """Each call of the editor returns the next plan (None = Ctrl+C, keep)."""
    shown, it = [], iter(plans)

    def fake(label, done_log, todo):
        shown.append((list(done_log), list(todo)))
        return next(it)
    monkeypatch.setattr(cli, "_plan_editor", fake, raising=False)
    return shown


def _msgs():
    return [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]


def test_preplan_is_agreed_before_its_action_runs(cli, monkeypatch):
    seen = _model(cli, monkeypatch, ["1. read the rules\n2. add a rule\nACTION: /tree",
                                     "DONE: rules are in rules/", "ACTION: /ls test", "DONE: test written"])
    shown = _editor(cli, monkeypatch, ["read the rules", "write a test"])
    _keys(monkeypatch, "2", "s")                              # 2: edit
    cli._run_agent_loop("ask", _msgs(), 10, True, True, plan_steps=["mine"], preplan=True)
    assert shown[0][1] == ["read the rules", "add a rule", "mine"]     # pre-plan + the given plan
    assert cli.ran[0] == "/tree"                                        # turn 1's ACTION still runs
    assert any("[plan step 1/2: read the rules]" in c for c in seen[1])
    assert any("[plan step 2/2: write a test]" in c for c in seen[2])   # (seen[3] is its DONE)  # the person's step, not the model's
    result = cli.messages[-1]["content"]
    assert "1. read the rules — rules are in rules/" in result and "2. write a test — test written" in result


def test_plan_at_the_end_goes_on_with_new_steps(cli, monkeypatch):
    seen = _model(cli, monkeypatch, ["the answer", "ACTION: /ls test", "DONE: checked"])
    shown = _editor(cli, monkeypatch, ["check the tests"])
    _keys(monkeypatch, "p", "s")
    cli._run_agent_loop("ask", _msgs(), 5, True, True, done_mode=True)
    assert shown == [([], [])]
    assert any("[plan step 1/1: check the tests]" in c for c in seen[1])
    assert "1. check the tests — checked" in cli.messages[-1]["content"]


def test_plan_kept_at_the_end_asks_again(cli, monkeypatch):
    _model(cli, monkeypatch, ["the answer"])
    _editor(cli, monkeypatch, None)                     # Ctrl+C in the editor
    _keys(monkeypatch, "p", "n")
    cli._run_agent_loop("ask", _msgs(), 5, True, True)
    assert cli.messages == []


def test_ctrl_c_then_plan_replaces_the_steps(cli, monkeypatch):
    seen = _model(cli, monkeypatch, [KeyboardInterrupt, "ACTION: /read b", "DONE: b is fine"])
    shown = _editor(cli, monkeypatch, ["look at b"])
    _keys(monkeypatch, "p", "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True, plan_steps=["look at a", "look at c"], done_mode=True)
    assert shown[0][1] == ["look at a", "look at c"]    # the current step first, then the rest
    assert not any("look at a" in c for c in seen[1])   # its step note left with it
    assert any("[plan step 1/1: look at b]" in c for c in seen[1])
    assert "1. look at b — b is fine" in cli.messages[-1]["content"]


def test_editor_parses_lines_and_skips_done_ones(cli, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(chat, "_multiline_input",
                        lambda default="": ("# 1. old → ok\n2. first\n\n3) second\nthird", None))
    assert cli._plan_editor("x", [(1, "old", "ok")], ["first"]) == ["first", "second", "third"]
    monkeypatch.setattr(chat, "_multiline_input", lambda default="": ("", None))
    assert cli._plan_editor("x", [], ["first"]) is None
    assert cli._plan_editor("x", [], ["a\nb"]) is None   # a multi-line step plan is not edited here


def test_preplan_go_on_keeps_the_plan_without_the_editor(cli, monkeypatch):
    seen = _model(cli, monkeypatch, ["1. read the rules\nACTION: /tree", "DONE: done"])
    shown = _editor(cli, monkeypatch)                         # must not be opened
    _keys(monkeypatch, "1", "s")
    cli._run_agent_loop("ask", _msgs(), 10, True, True, preplan=True)
    assert shown == [] and cli.ran == ["/tree"]
    assert any("[plan step 1/1: read the rules]" in c for c in seen[1])


def test_preplan_no_plan_drops_the_steps(cli, monkeypatch):
    seen = _model(cli, monkeypatch, ["1. read the rules\n2. guess\nACTION: /tree", "the answer"])
    _editor(cli, monkeypatch)
    _keys(monkeypatch, "3", "s")
    cli._run_agent_loop("ask", _msgs(), 10, True, True, plan_steps=["mine"], preplan=True)
    assert cli.ran == ["/tree"]
    assert not any("[plan step" in c for c in seen[1])
    assert cli.messages[-1]["content"] == "[ask result]\nthe answer"


def test_preplan_turn_is_not_judged_by_action_required(cli, monkeypatch):
    """A gate like action-required rejects a reply with no ACTION and no done phrase; the
    pre-plan turn is read before it, so a list without ACTION keeps its plan."""
    def gate(spec, auto=True, input_text=None):
        r = cli.last_reply
        return "" if ("ACTION:" in r or "done:" in r.lower()) else "FAIL: no ACTION: command and no completion signal"
    monkeypatch.setattr(cli, "_run_proc", gate, raising=False)
    cli._proc_gates = ["action-required"]
    seen = _model(cli, monkeypatch, ["1. find the rules\n2. read one", "ACTION: /ls rules", "DONE: in rules/",
                                     "ACTION: /read LT05.py", "DONE: LT05 is the model"])
    _keys(monkeypatch, "1", "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True, use_procs=True, preplan=True)
    assert any("[plan step 1/2: find the rules]" in c for c in seen[1])     # not rejected, plan kept
    result = cli.messages[-1]["content"]
    assert "1. find the rules — in rules/" in result and "2. read one — LT05 is the model" in result


def test_preplan_items_that_are_commands(cli, monkeypatch):
    """A pre-plan whose items are commands ("1. ACTION: /search_code x") is a plan too: the
    commands become the steps. They do not run this turn (an ACTION after "1." is no
    command) — they ran here and again as their steps, everything twice."""
    seen = _model(cli, monkeypatch, [
        '1. ACTION: /search_code "lint rule length"\n2. ACTION: /ls src/\n3. ACTION: /read pyproject.toml',
        'ACTION: /search_code "lint rule length"', "DONE: rules are in src/sqlfluff/rules",
        "ACTION: /ls src/sqlfluff/rules", "DONE: one file a rule",
        "ACTION: /read pyproject.toml", "DONE: plugins register rules",
    ])
    shown = _editor(cli, monkeypatch)
    _keys(monkeypatch, "1", "s")
    cli._run_agent_loop("ask", _msgs(), 15, True, True, preplan=True)
    assert cli.ran == ['/search_code "lint rule length"', "/ls src/sqlfluff/rules", "/read pyproject.toml"]
    assert any('[plan step 1/3: /search_code "lint rule length"]' in c for c in seen[1])
    assert "3. /read pyproject.toml — plugins register rules" in cli.messages[-1]["content"]


def test_hints_show_a_real_command_not_the_placeholder():
    import inspect
    src = inspect.getsource(chat.CoderCLI._run_agent_loop) + inspect.getsource(chat.CoderCLI._agent_feedback)
    assert "ACTION: /command" not in src
