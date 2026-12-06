"""--preplan / --done in the agent loop: turn 1 writes a numbered pre-plan whose items
go before the given plan; a plan step stays until "DONE: <conclusion>" (at most
_STEP_TURNS turns); the conclusions reach the summary."""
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
    c.messages = []
    c.last_reply = ""
    c._last_output = ""
    c._in_agent = False
    c.num_ctx = 100000
    c._agent_ctx = 0
    c.params = {}
    c._proc_active = c._proc_before = c._proc_gates = c._proc_gates_post = []
    monkeypatch.setattr(c, "_sep", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(c, "_agent_exec", lambda cmd, auto: f"result of {cmd}", raising=False)
    monkeypatch.setattr(c, "_expand_alias", lambda cmd: cmd, raising=False)
    monkeypatch.setattr(c, "_truncate_ask_result", lambda cmd, r: r, raising=False)
    return c


def _model(cli, monkeypatch, replies):
    seen = []
    it = iter(replies)

    def fake(msgs, hint=""):
        seen.append([m["content"] for m in msgs])
        return next(it)
    monkeypatch.setattr(cli, "_stream_chat", fake, raising=False)
    return seen


def _keys(monkeypatch, *answers):
    it = iter(answers)
    monkeypatch.setattr(chat, "_input", lambda *a, **k: next(it))


def _msgs():
    return [{"role": "system", "content": "sys"}, {"role": "user", "content": "task"}]


def test_preplan_items_go_first_and_steps_wait_for_done(cli, monkeypatch):
    seen = _model(cli, monkeypatch, [
        "1. find the config\n2. read it\nACTION: /tree",        # pre-plan turn, its ACTION runs
        "looking\nACTION: /find config",                       # step 1, not done yet
        "DONE: config is in app.yml",                          # step 1 done
        "ACTION: /read app.yml",                               # step 2: a look first
        "DONE: it sets the port",                              # step 2 done
        "ACTION: /read app.yml",
        "DONE: port changed",                                  # step 3 = the given plan; last → ends
    ])
    _keys(monkeypatch, "1", "s")                              # 1: go on with the plan
    cli._run_agent_loop("agent", _msgs(), 10, True, True,
                        plan_steps=["change the port"], preplan=True)
    assert "[pre-plan]" in seen[0][-1] and "change the port" in seen[0][-1]
    assert any("[plan step 1/3: find the config]" in c for c in seen[1])
    assert any("[still plan step 1/3" in c for c in seen[2])      # stayed on step 1
    assert any("[plan step 2/3: read it]" in c for c in seen[3])
    assert any("[plan step 3/3: change the port]" in c for c in seen[5])
    result = cli.messages[-1]["content"]
    assert "1. find the config — config is in app.yml" in result
    assert "3. change the port — port changed" in result and result.endswith("DONE: port changed")


def test_step_moves_on_after_the_turn_limit(cli, monkeypatch):
    monkeypatch.setattr(chat.CoderCLI, "_STEP_TURNS", 2)
    seen = _model(cli, monkeypatch, [
        "ACTION: /read a", "ACTION: /read b",                   # step 1 never says DONE
        "ACTION: /read c", "DONE: second ok", "end",
    ])
    _keys(monkeypatch, "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True,
                        plan_steps=["first", "second"], done_mode=True)
    assert any("[plan step 2/2: second]" in c for c in seen[2])
    assert "1. first — [not finished in 2 turns]" in cli.messages[-1]["content"]


def test_preplan_turn_never_ends_the_loop(cli, monkeypatch):
    seen = _model(cli, monkeypatch, ["I will think about it.", "the answer"])
    _keys(monkeypatch, "", "n")                               # Enter: go on (no steps here)
    cli._run_agent_loop("agent", _msgs(), 5, True, True, preplan=True)
    assert len(seen) == 2


def test_done_inside_a_sentence_does_not_close_a_step(cli, monkeypatch):
    seen = _model(cli, monkeypatch, ["the step is not DONE: yet\nACTION: /read a",
                                     "DONE: read", "end"])
    _keys(monkeypatch, "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True, plan_steps=["read a"], done_mode=True)
    assert any("[still plan step 1/1" in c for c in seen[1])


def test_flags_are_stripped_from_the_task(cli):
    assert cli._strip_step_flags("--preplan fix the bug --done") == ("fix the bug", True, True, False)
    assert cli._strip_step_flags("line one\nline two") == ("line one\nline two", False, False, False)
    assert cli._strip_step_flags("use --doneness here")[1:] == (False, False, False)
    assert cli._strip_step_flags("--done --soft read it") == ("read it", False, True, True)


def test_agent_file_keys(tmp_path, cli):
    p = tmp_path / "a.txt"
    p.write_text("description = x\npreplan = true\ndone = yes\n", encoding="utf-8")
    cfg = cli._load_agent_def(str(p))
    assert cfg["preplan"] and cfg["done"]


def test_all_adds_the_step_list_after_the_conversation(cli, monkeypatch):
    _model(cli, monkeypatch, ["ACTION: /read a", "DONE: a is read"])
    _keys(monkeypatch, "a")
    cli._run_agent_loop("ask", _msgs(), 10, True, True, plan_steps=["read a"], done_mode=True)
    assert cli.messages[-1]["content"] == "[ask steps]\n1. read a — a is read"
    assert any(m["content"] == "DONE: a is read" for m in cli.messages[:-1])


def test_done_next_to_an_action_is_not_taken(cli, monkeypatch):
    seen = _model(cli, monkeypatch, [
        "ACTION: /find README\nDONE: there is no README",          # a guess before the result
        "DONE: README.md exists",                                   # after the result
    ])
    _keys(monkeypatch, "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True, plan_steps=["look for a README"], done_mode=True)
    assert any("Your DONE was not taken" in c for c in seen[1])
    result = cli.messages[-1]["content"]
    assert "1. look for a README — README.md exists" in result and "no README" not in result.split("\n\n")[0]


def test_max_turns_asks_and_can_continue(cli, monkeypatch):
    """At max_turns the loop asks what to keep, as at the other stops; [c] goes on."""
    seen = _model(cli, monkeypatch, ["ACTION: /ls src", "ACTION: /grep length src"])
    _keys(monkeypatch, "c", "look in rules/", "s")         # [c] = max_turns more turns (here 1), then it asks again
    cli._run_agent_loop("ask", _msgs(), 1, True, True)
    assert len(seen) == 2
    assert any("look in rules/" in c for c in seen[1])
    assert cli.messages[-1]["content"] == "[ask result]\nACTION: /grep length src"


def test_max_turns_summary_keeps_the_search(cli, monkeypatch):
    _model(cli, monkeypatch, ["ACTION: /ls src"])
    _keys(monkeypatch, "s")
    cli._run_agent_loop("ask", _msgs(), 1, True, True)
    assert cli.messages[-1]["content"] == "[ask result]\nACTION: /ls src"


def test_each_continue_collects_its_own_dones(cli, monkeypatch):
    """After [c] there is no plan step: the DONEs that follow go under the request, one
    group per [c]; a DONE next to an ACTION still does not count."""
    _model(cli, monkeypatch, [
        "ACTION: /ls rules",
        "DONE: rules live in rules/",                                  # the plan's one step
        "ACTION: /grep length\nDONE: guessed",                         # round 1: a guess, not taken
        "DONE: LT05 checks line length\nDONE: no identifier rule yet",
        "ACTION: /ls test",
        "DONE: a new rule needs a test file",                          # round 2
    ])
    _keys(monkeypatch, "c", "look for an identifier length rule", "c", "what about tests?", "s")
    cli._run_agent_loop("ask", _msgs(), 10, True, True, plan_steps=["find the rules"], done_mode=True)
    result = cli.messages[-1]["content"]
    assert "1. find the rules — rules live in rules/" in result
    assert ("Continue: look for an identifier length rule\n"
            "  - LT05 checks line length\n  - no identifier rule yet\n"
            "Continue: what about tests?\n  - a new rule needs a test file") in result
    assert "guessed" not in result.split("\n\n")[0]


def test_done_without_any_action_in_the_step_is_not_taken(cli, monkeypatch):
    """gemma3:1b wrote five DONEs without one command: a DONE needs an ACTION that ran since
    the last DONE; without one the step stays and the reminder says why."""
    seen = _model(cli, monkeypatch, [
        "DONE: the structure is basic",                             # nothing looked at
        "ACTION: /tree",
        "DONE: src/ and test/",
        "DONE: the rule is written",                                # step 2: still no look
        "ACTION: /ls src/rules",
        "DONE: rules/ holds the rules",
    ])
    _keys(monkeypatch, "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True, plan_steps=["see the layout", "find rules"],
                        done_mode=True)
    assert any("you have not looked at anything for this step" in c for c in seen[1])
    result = cli.messages[-1]["content"]
    assert "1. see the layout — src/ and test/" in result and "2. find rules — rules/ holds the rules" in result
    assert "basic" not in result and "is written" not in result


def test_preplan_action_counts_for_the_first_step(cli, monkeypatch):
    _model(cli, monkeypatch, ["1. see the layout\nACTION: /tree", "DONE: src/ and test/"])
    _keys(monkeypatch, "1", "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True, preplan=True)
    assert "1. see the layout — src/ and test/" in cli.messages[-1]["content"]


def test_soft_takes_a_done_without_a_look_marked(cli, monkeypatch):
    """--soft: a DONE with no ACTION before it is taken, marked [no evidence]."""
    _model(cli, monkeypatch, [
        "DONE: the structure is basic",                             # no look: taken, marked
        "ACTION: /ls src",
        "DONE: src/ holds the code",                                # after a look: plain
    ])
    _keys(monkeypatch, "s")
    cli._run_agent_loop("agent", _msgs(), 10, True, True, plan_steps=["see the layout", "find code"],
                        done_mode=True, soft=True)
    result = cli.messages[-1]["content"]
    assert "1. see the layout — [no evidence] the structure is basic" in result
    assert "2. find code — src/ holds the code" in result


def test_soft_is_an_agent_file_key(tmp_path, cli):
    p = tmp_path / "a.txt"
    p.write_text("description = x\ndone = true\nsoft = true\n", encoding="utf-8")
    assert cli._load_agent_def(str(p))["soft"]
