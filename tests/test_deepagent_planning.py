"""deepagent_planning: prose levels with no tools, the ask agent only in the leaves (facts:
DONE / UNDETECTED), the node above judges them (VERDICT yes / missing N / wrong N), the tree flattened into the '## N.' plan the agent iterator reads.
No Ollama: chat._stream_chat and the leaf agent are faked."""
import importlib.util
import os

import chat as chat_mod

_P = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows", "deepagent_planning.py")
_spec = importlib.util.spec_from_file_location("deepagent_planning", _P)
dp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dp)

TREE = {
    "add a lint rule": "WHY: long names are hard to read\nWHAT: a new rule\nCHECK: pytest\n"
                       "STEPS:\n1. Write the rule\n2. Test the rule",
    "Write the rule": "WHY: it does the work\nWHAT: rule class\nCHECK: lint a file",
    "Test the rule": "WHY: proof\nWHAT: test cases\nCHECK: pytest tests/rules",
    "Register the rule": "WHY: else it never runs\nWHAT: plugin entry\nCHECK: rule listed",
}


class _Chat:
    def __init__(self, tree=TREE, verdicts=None):
        self.tree, self.calls, self.verdicts, self.judged = dict(tree), [], list(verdicts or []), []

    def _stream_chat(self, msgs):
        self.msgs = msgs
        user = msgs[-1]["content"]
        if msgs[0]["content"].startswith("You check one step"):
            self.judged.append(user)
            return self.verdicts.pop(0) if self.verdicts else "VERDICT: yes"
        title = next(l.split(":", 1)[1].strip() for l in user.splitlines() if l.startswith("Step to plan now:"))
        self.calls.append((title, "Facts found in the code" in user))
        return self.tree[title]


def _leaves(monkeypatch, answers):
    seen = []

    def fake(chat, question, bed=()):
        fake.bed = bed
        title = next(l.split(":", 1)[1].strip() for l in question.splitlines() if l.startswith("Step:"))
        seen.append(title)
        return answers.get(title, ([f"src/{title.split()[0].lower()}.py — here"], ["find it"],
                                   "### Files\n- src/x.py — add class X\nACTION: /read src/x.py"))
    monkeypatch.setattr(dp, "_run_leaf_agent", fake)
    return seen


def test_parse_node_sections_and_steps():
    n = dp.parse_node("**WHY**: a\ngoes on\nWHAT: b\nCHECK: c\nSTEPS:\n1. one\n2) two\n- three")
    assert n == {"why": "a goes on", "what": "b", "check": "c", "steps": ["one", "two", "three"]}
    assert dp.parse_node("WHY: x\nWHAT: y")["steps"] == []


def test_a_pre_plan_of_changes_is_too_big_for_a_leaf():
    assert dp.too_big(["write the class", "add a test", "register it in the plugin"])
    assert not dp.too_big(["/search_code rule", "read plugin.py to see where rules register", "write down"])


def test_tree_flattens_into_steps_the_iterator_reads(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = _leaves(monkeypatch, {})
    chat = _Chat()
    dp.run(chat, '"add a lint rule" --name r --depth 2')
    assert seen == ["Write the rule", "Test the rule"]
    plan = tmp_path / ".1bcoder" / "planMD" / "r" / "plan.md"
    steps, ctx = chat_mod._parse_file_arg(str(plan))
    assert [s.splitlines()[0] for s in steps] == ["## 1. Write the rule", "## 2. Test the rule"]
    assert "src/write.py — here" in steps[0] and "Check: pytest tests/rules" in steps[1]
    assert "CONCRETE PLAN:\n**Files**\n- src/x.py — add class X" in steps[0]   # the leaf's own heading demoted
    assert "ACTION:" not in steps[0]
    assert "### Why" in ctx and "long names" in ctx and "- 1 Write the rule" in ctx
    # resumable: a second run asks nothing
    n = len(chat.calls)
    dp.run(chat, '"add a lint rule" --name r --depth 2')
    assert len(chat.calls) == n and len(seen) == 2


def test_parse_verdict():
    assert dp.parse_verdict("VERDICT: yes") == ("yes", None, "")
    assert dp.parse_verdict("**VERDICT:** missing 1 — register the rule") == ("missing", 1, "register the rule")
    assert dp.parse_verdict("VERDICT: wrong 2: test it with lint") == ("wrong", 2, "test it with lint")
    assert dp.parse_verdict("I think it is fine")[0] == "yes"          # no verdict: nothing changes


def test_a_leaf_writes_facts_and_never_a_judgement(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _leaves(monkeypatch, {"Write the rule": (["base.py — the Rule class"], ["find the base"],
                                             "Copy AL06.\nUNDETECTED: where rules are registered")})
    chat = _Chat()
    dp.run(chat, '"add a lint rule" --name f --depth 2')
    leaf = (tmp_path / ".1bcoder" / "planMD" / "f" / "item_1-leaf.md").read_text(encoding="utf-8")
    assert dp.leaf_sections(leaf) == {"FOUND": ["base.py — the Rule class"],
                                      "UNDETECTED": ["where rules are registered"]}
    assert "CONCRETE PLAN:\nCopy AL06." in leaf
    # the root is judged once, over both leaves' facts
    assert len(chat.judged) == 1
    assert "found: base.py — the Rule class" in chat.judged[0]
    assert "not found: where rules are registered" in chat.judged[0]


def test_missing_inserts_a_sub_step_after_n(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = _leaves(monkeypatch, {})
    chat = _Chat(verdicts=["VERDICT: missing 1 — Register the rule"])
    dp.run(chat, '"add a lint rule" --name m --depth 2')
    root = tmp_path / ".1bcoder" / "planMD" / "m"
    assert seen == ["Write the rule", "Test the rule", "Register the rule"]   # only the new one is read
    assert (root / "item_2.md").read_text(encoding="utf-8").startswith("# Register the rule")
    assert (root / "item_3.md").read_text(encoding="utf-8").startswith("# Test the rule")
    assert (root / "item_3-leaf.md").exists()                                 # moved with its step
    text = (root / "plan.md").read_text(encoding="utf-8")
    assert "## 2. Register the rule" in text and "## 3. Test the rule" in text
    assert "3. Test the rule" in (root / "index.md").read_text(encoding="utf-8")
    assert len(chat.judged) == 2                                              # judged again after the change


def test_wrong_plans_sub_step_n_again(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = _leaves(monkeypatch, {})
    tree = dict(TREE, **{"Test it with sqlfluff lint": "WHY: w\nWHAT: lint output\nCHECK: sqlfluff lint x.sql"})
    chat = _Chat(tree, verdicts=["VERDICT: wrong 2 — Test it with sqlfluff lint"])
    dp.run(chat, '"add a lint rule" --name w --depth 2')
    root = tmp_path / ".1bcoder" / "planMD" / "w"
    assert seen == ["Write the rule", "Test the rule", "Test it with sqlfluff lint"]
    assert (root / "item_2.md").read_text(encoding="utf-8").startswith("# Test it with sqlfluff lint")


def test_the_verdict_stops_after_the_cap_and_stays_as_a_note(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seen = _leaves(monkeypatch, {})
    tree = dict(TREE, **{"Test it": "WHY: w\nWHAT: x\nCHECK: y"})
    chat = _Chat(tree, verdicts=["VERDICT: wrong 2 — Test it"] * 5)
    dp.run(chat, '"add a lint rule" --name c --depth 2 --replan 1')
    assert seen.count("Test it") == 1 and len(chat.judged) == 2
    text = (tmp_path / ".1bcoder" / "planMD" / "c" / "plan.md").read_text(encoding="utf-8")
    assert "### Notes" in text and "wrong 2: Test it" in text


def test_a_root_without_steps_is_a_one_step_plan(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _leaves(monkeypatch, {})
    dp.run(_Chat({"fix typo": "WHY: x\nWHAT: y\nCHECK: z"}), '"fix typo" --name t')
    steps, _ = chat_mod._parse_file_arg(str(tmp_path / ".1bcoder" / "planMD" / "t" / "plan.md"))
    assert len(steps) == 1 and steps[0].startswith("## 1. fix typo")


def test_the_tree_is_in_deepagent_md_layout_for_alkonost(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _leaves(monkeypatch, {})
    dp.run(_Chat(), '"add a lint rule" --name a --depth 2')
    root = tmp_path / ".1bcoder" / "planMD" / "a"
    names = sorted(p.name for p in root.iterdir())
    assert "index.md" in names and "item_1.md" in names and "item_2.md" in names
    assert (root / "index.md").read_text(encoding="utf-8").startswith("# add a lint rule\n")
    assert (root / "item_1.md").read_text(encoding="utf-8").startswith("# Write the rule\n")


def test_the_bedding_goes_under_every_call(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".1bcoder" / "ctx").mkdir(parents=True)
    (tmp_path / ".1bcoder" / "ctx" / "linters.txt").write_text(
        "=== user ===\nwhat is a lint rule?\n\n=== assistant ===\nA class, registered in a plugin.\n",
        encoding="utf-8")
    seen = _leaves(monkeypatch, {})
    chat = _Chat()
    calls = []
    orig = chat._stream_chat
    chat._stream_chat = lambda msgs: calls.append([m["role"] for m in msgs]) or orig(msgs)
    dp.run(chat, '"add a lint rule" --name b --depth 2 --ctx linters')
    assert calls and all(c[:3] == ["system", "user", "assistant"] for c in calls)   # levels and judge
    assert [m["role"] for m in dp._run_leaf_agent.bed] == ["user", "assistant"] and seen


def test_a_plain_file_is_one_message_and_a_missing_one_stops(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "k.md").write_text("# sqlfluff\nrules live in src/sqlfluff/rules/<group>/", encoding="utf-8")
    assert dp.load_bedding(dp.find_bedding("k.md")) == \
        [{"role": "user", "content": "[project context]\n# sqlfluff\nrules live in src/sqlfluff/rules/<group>/"}]
    _leaves(monkeypatch, {})
    dp.run(_Chat(), '"add a lint rule" --ctx nothing')
    assert "no bedding 'nothing'" in capsys.readouterr().out
