"""QUESTIONS of a plan (--question), their answers (deepagent_clarify) and where the answers go
(deepagent_spec: the leaf's specs and the contract of the specs, written in one call each).
No Ollama: _stream_chat is faked."""
import importlib.util
import os
import sys

import pytest

_F = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows")


def _load(name, as_):
    spec = importlib.util.spec_from_file_location(as_, os.path.join(_F, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ag = _load("_agreement", "_agreement_q_test")
cl = _load("deepagent_clarify", "deepagent_clarify_test")
ds = _load("deepagent_spec", "deepagent_spec_q_test")

NODE = """## 1. Users

Users log in with a name and a password.

QUESTIONS:
- How is the users table named?
ANSWER: T_USER
- How many seconds does an active session live?
- Can input_1 be larger than LIMIT_1?
"""


def test_questions_are_read_with_their_answers():
    qs = ag.questions(NODE)
    assert [(q["q"], q["answer"]) for q in qs] == [
        ("How is the users table named?", "T_USER"),
        ("How many seconds does an active session live?", None)]   # the example is no question


def test_none_and_one_line_forms():
    assert ag.questions("text\n\nQUESTIONS:\nNONE\n") == []
    assert ag.questions("text\n\n**QUESTIONS:** none\n") == []
    qs = ag.questions("text\n\nQUESTIONS: Is a guest allowed to buy?\n")
    assert [q["q"] for q in qs] == ["Is a guest allowed to buy?"]
    assert "ANSWER: no" in ag.set_answer("text\n\nQUESTIONS: Is a guest allowed to buy?\n", 0, "no")


def test_a_sentence_about_questions_is_not_the_section():
    assert ag.questions("## 1. Help\n\nQuestions about orders go to the shop.\n") == []


def test_the_section_ends_at_the_next_heading():
    text = "QUESTIONS:\n- One?\n\n## 2. Next\n\n- not a question\n"
    assert [q["q"] for q in ag.questions(text)] == ["One?"]
    assert "## 2. Next" in ag.strip_questions(text)
    assert "One?" not in ag.strip_questions(text)


def test_set_answer_inserts_then_replaces():
    once = ag.set_answer(NODE, 1, "900")
    assert "How many seconds does an active session live?\nANSWER: 900" in once
    twice = ag.set_answer(once, 0, "T_USERS")
    assert "ANSWER: T_USERS" in twice and "ANSWER: T_USER\n" not in twice
    assert [q["answer"] for q in ag.questions(twice)] == ["T_USERS", "900"]


def test_strip_questions_keeps_the_rest():
    out = ag.strip_questions(NODE)
    assert "Users log in" in out and "QUESTIONS" not in out and "T_USER" not in out


def test_the_flag_and_the_one_call_default():
    ag.STATE.update(plan_dir=None, on=True)
    rest = ag.configure("plan3 --question --maxdepth 2")
    assert rest == "plan3 --maxdepth 2" and ag.STATE["questions"] and ag.STATE["mode"] == "inline"
    block = ag.block_plan("x")
    assert block.index("QUESTIONS:") < block.index("AGREEMENT:")       # both in the one reply
    ag.configure("plan3")
    assert not ag.STATE["questions"] and "QUESTIONS:" not in ag.block_plan("x")


def test_record_keeps_the_questions_in_the_node(tmp_path):
    ag.configure("p")
    body = ag.record(str(tmp_path), "1", NODE + "\nAGREEMENT:\n- USER :: HAS :: PASSWORD\n", quiet=True)
    assert "QUESTIONS:" in body and "USER :: HAS" not in body
    assert "USER :: HAS :: PASSWORD" in (tmp_path / "ontology.txt").read_text(encoding="utf-8")


# ── deepagent_clarify ────────────────────────────────────────────────────────

def _plan(root):
    d = root / ".1bcoder" / "planMD" / "p"
    d.mkdir(parents=True)
    (d / "index.md").write_text("# a shop\n\n## 1. Users\n\nlogin\n\nQUESTIONS:\nNONE\n", encoding="utf-8")
    (d / "item_1.md").write_text("# Users\n\n" + NODE, encoding="utf-8")
    return d


class _Chat:
    def __init__(self, replies=None):
        self.calls, self.replies = [], replies or {}
        self.params, self.num_ctx, self.messages = {}, 8192, []

    def _stream_chat(self, msgs):
        system, user = msgs[0]["content"], msgs[-1]["content"]
        self.calls.append((system, user))
        for start, reply in self.replies.items():
            if system.startswith(start):
                return reply
        return ""


def test_proposals_are_parsed():
    got = cl.parse_proposals("1: 600 | 900 | 3600\n2. yes | no\nnoise\n9: out", 2)
    assert got == {1: ["600", "900", "3600"], 2: ["yes", "no"]}


def test_clarify_writes_the_answer_under_its_question(tmp_path, monkeypatch):
    d = _plan(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    answers = iter(["2"])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    chat = _Chat({"You propose short answers": "1: 600 | 900 | 3600"})
    cl.run(chat, "p")
    text = (d / "item_1.md").read_text(encoding="utf-8")
    assert "How many seconds does an active session live?\nANSWER: 900" in text
    assert "ANSWER: T_USER" in text                                   # the answered one untouched
    assert len(chat.calls) == 1 and "active session" in chat.calls[0][1]


def test_clarify_without_a_console_only_lists(tmp_path, monkeypatch, capsys):
    _plan(tmp_path)
    monkeypatch.chdir(tmp_path)
    chat = _Chat()
    cl.run(chat, "p")
    assert chat.calls == [] and "1 open question(s)" in capsys.readouterr().out


# ── deepagent_spec: the contract of the specs, the leaf's answers ────────────

SPEC = ("WHO: a user\nWHAT: logs in\nDEPENDS ON: none\n\nDESCRIPTION:\nchecks T_USER\n\n"
        "ACCEPTANCE CRITERIA:\n- ok\n\nHOW TO TEST:\n- a test\n\nBOUNDARIES:\n- none\n\n"
        "AGREEMENT:\n- LOGIN :: READS :: T_USER\n")


def test_spec_reads_both_contracts_and_the_leaf_answers(tmp_path, monkeypatch):
    d = _plan(tmp_path)
    (d / "item_1.md").write_text("# Users\n\n" + ag.set_answer(NODE, 1, "900"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "instr.txt").write_text("Python, Flask, SQLite. pytest.", encoding="utf-8")
    chat = _Chat({"You write a short text": "PLAN CONTRACT TEXT",
                  "You write the contract every spec": "SPEC CONTRACT TEXT",
                  "Write ONE atomic": SPEC})
    ds.run(chat, f"p --yes --instruction {tmp_path / 'instr.txt'} --project {tmp_path / 'app'}")
    adir = tmp_path / ".1bcoder" / "agreement" / "p"
    assert (adir / "contract_spec.md").read_text(encoding="utf-8").strip() == "SPEC CONTRACT TEXT"
    contract_prompt = [u for s, u in chat.calls if s.startswith("You write the contract every spec")][0]
    for part in ("Python, Flask, SQLite", "does not exist yet", "PLAN CONTRACT TEXT",
                 "1. Users", "How is the users table named? -- T_USER", "Naming rules"):
        assert part in contract_prompt
    specs = [(s, u) for s, u in chat.calls if s.startswith("Write ONE atomic")]
    assert len(specs) == 1                                     # QUESTIONS are not a section
    system, user = specs[0]
    assert "HOW TO TEST:" in system
    assert "PLAN CONTRACT TEXT" in user and "SPEC CONTRACT TEXT" in user
    assert "ANSWER: 900" in user and "AGREEMENT:" in user      # one call: the facts too
    out = (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.1.md").read_text(encoding="utf-8")
    assert "CLARIFIED:\n- How is the users table named?\n  ANSWER: T_USER" in out
    assert out.index("CLARIFIED:") < out.index("SOURCE:") and "LOGIN :: READS" not in out
    assert "LOGIN :: READS :: T_USER" in (adir / "ontology_spec.txt").read_text(encoding="utf-8")
    assert "LOGIN" not in (adir / "ontology.txt").read_text(encoding="utf-8") \
        if (adir / "ontology.txt").exists() else True


def test_spec_contract_subcommand_and_redo(tmp_path, monkeypatch):
    _plan(tmp_path)
    monkeypatch.chdir(tmp_path)
    chat = _Chat({"You write a short text": "P", "You write the contract every spec": "FIRST"})
    ds.run(chat, "contract p --yes")
    adir = tmp_path / ".1bcoder" / "agreement" / "p"
    assert (adir / "contract_spec.md").read_text(encoding="utf-8").strip() == "FIRST"
    chat.replies["You write the contract every spec"] = "SECOND"
    ds.run(chat, "contract p --yes")
    assert (adir / "contract_spec.md").read_text(encoding="utf-8").strip() == "FIRST"   # kept
    ds.run(chat, "contract p --redo --yes")
    assert (adir / "contract_spec.md").read_text(encoding="utf-8").strip() == "SECOND"


def test_children_do_not_inherit_the_parent_questions(tmp_path):
    dmd = ds._dmd
    d = tmp_path / "plan"
    d.mkdir()
    (d / "item_1.md").write_text("# Users\n\n## 1. Login\n\nlogin text\n\nQUESTIONS:\n- One?\n", encoding="utf-8")
    ctx = dmd._extract_parent_section(str(d), "1.1", 0)
    assert "login text" in ctx and "One?" not in ctx


def test_last_is_the_newest_plan(tmp_path):
    base = tmp_path / "planMD"
    for n in ("plan2", "plan10", "plan9"):
        (base / n).mkdir(parents=True)
    assert ag.plan_path("last", str(base)) == str(base / "plan10")
    assert ag.plan_path("plan2", str(base)) == str(base / "plan2")


def test_the_instruction_may_be_the_text_itself(tmp_path, monkeypatch):
    _plan(tmp_path)
    monkeypatch.chdir(tmp_path)
    chat = _Chat({"You write a short text": "P", "You write the contract every spec": "C"})
    ds.run(chat, 'contract last --yes --instruction "Delphi forms, logic in Oracle packages"')
    prompt = [u for s, u in chat.calls if s.startswith("You write the contract every spec")][0]
    assert "Delphi forms, logic in Oracle packages" in prompt


def test_the_script_runs_every_step_with_two_variables():
    path = os.path.join(os.path.dirname(_F), "scripts", "deepagent_clarified_spec.txt")
    steps = [l for l in open(path, encoding="utf-8").read().splitlines() if l.startswith("/flow")]
    assert steps == ["/flow deepagent_tree_md {{TASK}} --question",
                     "/flow deepagent_clarify last",
                     '/flow deepagent_spec last --instruction "{{INSTRUCTION}}"']


def test_propose_writes_the_proposals_for_a_page(tmp_path, monkeypatch):
    import json
    _plan(tmp_path)
    monkeypatch.chdir(tmp_path)
    chat = _Chat({"You propose short answers": "1: 600 | 900"})
    cl.run(chat, "propose p")
    got = json.loads((tmp_path / ".1bcoder" / "agreement" / "p" / "proposals.json").read_text(encoding="utf-8"))
    assert got == {"1": {"How many seconds does an active session live?": ["600", "900"]}}


def test_index_stop_and_the_console_check(tmp_path, monkeypatch, capsys):
    d = tmp_path / "plan7"
    d.mkdir()
    idx = d / "index.md"
    idx.write_text("# the task\n\n## 1. Sub-part Title\n", encoding="utf-8")
    ag.configure("plan7 --index-stop")
    assert ag.check_index(str(idx), "## 1. Sub-part Title\n", "deepagent_tree_md", str(d)) is None
    assert "/flow deepagent_tree_md resume plan7" in capsys.readouterr().out
    ag.configure("plan7")
    monkeypatch.setattr(sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    ag.STATE["editor"] = lambda default: ("# the task\n\n## 1. Add Stock\n## 2. Use Stock\n", None)
    monkeypatch.setattr("builtins.input", lambda *_: "2")
    got = ag.check_index(str(idx), "## 1. Sub-part Title\n", "deepagent_tree_md", str(d))
    assert got.startswith("## 1. Add Stock") and "## 1. Add Stock" in idx.read_text(encoding="utf-8")
    monkeypatch.setattr("builtins.input", lambda *_: "3")
    assert ag.check_index(str(idx), got, "deepagent_tree_md", str(d)) is None
    ag.STATE["yes"] = True                                   # a script / --yes: goes on as written
    assert ag.check_index(str(idx), got, "deepagent_tree_md", str(d)) == got
    ag.configure("plan7")
