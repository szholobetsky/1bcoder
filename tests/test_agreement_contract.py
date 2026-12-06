"""The contract (_bcoder_data/flows/_agreement.py): a free text the model writes before a stage
acts, a person reads or edits, and every call of the loop reads. No form and no check."""
import importlib.util
import os
import sys

import pytest

_PATH = os.path.join(os.path.dirname(__file__), "..", "_bcoder_data", "flows", "_agreement.py")

PROSE = """A small site of 250 information pages about local birds. Every page has a title,
a short description and a date; one navigation; no JavaScript. The tone is that of a reference book."""


@pytest.fixture()
def ag():
    spec = importlib.util.spec_from_file_location("_agreement_contract_test", _PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.STATE.update(on=True, chars=4000, plan_dir=None, contract=True, contract_file="",
                     yes=True, mode="separate", call=None, editor=None, auto=False)
    return mod


def _tty(monkeypatch, answers):
    """A person at a console answering the question."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    it = iter(answers)
    monkeypatch.setattr("builtins.input", lambda *_: next(it))


@pytest.mark.parametrize("text", [
    PROSE,
    "STORAGE: one SQLite file\nACTION add: POST /add",
    "1. every page has a title\n2. no JavaScript",
    "# Heading\n\nЦе опис українською, будь-якою формою.",
])
def test_any_form_stands_as_written(ag, tmp_path, text):
    d = str(tmp_path)
    asked = []
    got = ag.ensure_contract(d, "a site", "plan", call=lambda s, u: asked.append(u) or text)
    assert got == text.strip() and len(asked) == 1           # never asked twice: no check
    assert ag.context(d, "x").endswith(text.strip())
    assert sorted(os.listdir(d)) == ["contract.md"]          # not in the ontology


def test_the_prompt_asks_for_no_form(ag, tmp_path):
    seen = []
    ag.ensure_contract(str(tmp_path), "a site of 250 pages", "plan", call=lambda s, u: seen.append(u) or PROSE)
    assert "a site of 250 pages" in seen[0] and "Output only the text." in seen[0]
    for word in ("STORAGE", "RESPONSES", "ENTITY", "ACTION", "library"):
        assert word not in seen[0]


def test_on_disk_it_is_read_with_no_model(ag, tmp_path):
    d = str(tmp_path)
    ag.save_contract(d, PROSE)
    assert ag.ensure_contract(d, "x", "plan", call=lambda s, u: 1 / 0) == PROSE.strip()


def test_every_call_reads_it(ag, tmp_path):
    d = str(tmp_path)
    ag.save_contract(d, PROSE)
    assert PROSE in ag.block(d, "any part")
    ag.add(d, "1", [("PAGE", "HAS", "TITLE")])
    ctx = ag.context(d, "any part")
    assert ctx.index(PROSE) < ctx.index("PAGE: HAS TITLE")


def test_a_person_goes_on_edits_or_refuses(ag, tmp_path, monkeypatch):
    ag.STATE["yes"] = False
    # 1 / Enter: goes on
    _tty(monkeypatch, [""])
    d = str(tmp_path / "a")
    assert ag.ensure_contract(d, "t", "plan", call=lambda s, u: PROSE) == PROSE.strip()
    # 2: the editor opens with the text; what is saved there is what every call reads
    opened = []

    def editor(default=""):
        opened.append(default)
        return "My own text.", None
    ag.STATE["editor"] = editor
    _tty(monkeypatch, ["2"])
    d = str(tmp_path / "b")
    assert ag.ensure_contract(d, "t", "plan", call=lambda s, u: PROSE) == "My own text."
    assert opened == [PROSE.strip()] and ag.read_contract(d) == "My own text."
    # Ctrl+C in the editor, or an empty text: kept as it was
    def stop(default=""):
        raise KeyboardInterrupt
    ag.STATE["editor"] = stop
    _tty(monkeypatch, ["2"])
    d = str(tmp_path / "c")
    assert ag.ensure_contract(d, "t", "plan", call=lambda s, u: PROSE) == PROSE.strip()
    ag.STATE["editor"] = lambda default="": ("  ", None)
    _tty(monkeypatch, ["2"])
    d = str(tmp_path / "d")
    assert ag.ensure_contract(d, "t", "plan", call=lambda s, u: PROSE) == PROSE.strip()
    # 3: no contract, and it is not asked for again in this run
    _tty(monkeypatch, ["3"])
    d = str(tmp_path / "e")
    assert ag.ensure_contract(d, "t", "plan", call=lambda s, u: PROSE) == ""
    assert not os.path.exists(os.path.join(d, "contract.md")) and ag.STATE["contract"] is False


def test_a_script_does_not_ask(ag, tmp_path, monkeypatch):
    def no_question(*_):
        raise AssertionError("asked")
    monkeypatch.setattr("builtins.input", no_question)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    ag.STATE.update(yes=False, auto=True)            # chat._script_auto
    assert ag.ensure_contract(str(tmp_path / "a"), "t", "plan", call=lambda s, u: PROSE)
    ag.STATE.update(yes=True, auto=False)            # --yes
    assert ag.ensure_contract(str(tmp_path / "b"), "t", "plan", call=lambda s, u: PROSE)
    ag.STATE.update(yes=False, auto=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert ag.ensure_contract(str(tmp_path / "c"), "t", "plan", call=lambda s, u: PROSE)


def test_the_editor_is_the_one_of_the_chat(ag):
    # the same _multiline_input an agent's --preplan opens, and its _script_auto
    class Chat:
        num_ctx = 4096
        _script_auto = True

        def _stream_chat(self, msgs):
            return ""
    mod = sys.modules[Chat.__module__]
    def _multiline_input(default=""):
        return default, None
    mod._multiline_input = _multiline_input
    try:
        ag.configure("p", Chat())
        assert ag.STATE["editor"] is _multiline_input and ag.STATE["auto"] is True
    finally:
        del mod._multiline_input


def test_a_later_stage_sees_the_earlier_ones_then_reads_its_own(ag, tmp_path):
    d = str(tmp_path)
    ag.save_contract(d, "PLAN TEXT", "plan")
    seen = []
    ag.ensure_contract(d, "Modules: ...", "skeleton", call=lambda s, u: seen.append(u) or "SKELETON TEXT")
    assert "PLAN TEXT" in seen[0]
    ctx = ag.context(d, "", 4000, "skeleton")
    assert "SKELETON TEXT" in ctx and "PLAN TEXT" not in ctx
    assert os.path.isfile(os.path.join(d, "contract_skeleton.md"))
    tdd = []
    ag.ensure_contract(d, "Modules: ...", "tdd", call=lambda s, u: tdd.append(u) or "TDD TEXT")
    assert "PLAN TEXT" in tdd[0] and "SKELETON TEXT" in tdd[0]
    assert "TDD TEXT" in ag.context(d, "", 4000, "tdd")


def test_nocontract_and_a_persons_own(ag, tmp_path):
    rest = ag.configure("plan1 --nocontract --yes")
    assert rest == "plan1 --yes" and ag.STATE["contract"] is False
    assert ag.ensure_contract(str(tmp_path), "x", "plan", call=lambda s, u: PROSE) == ""
    mine = tmp_path / "mine.md"
    mine.write_text(PROSE, encoding="utf-8")
    ag.configure(f"plan1 --contract {mine}")
    d = str(tmp_path / "agr")
    assert "local birds" in ag.ensure_contract(d, "x", "plan", call=lambda s, u: 1 / 0)


def test_it_is_written_from_the_task_and_the_levels_of_the_tree(ag, tmp_path):
    import yaml
    plan_dir = tmp_path / ".1bcoder" / "planMD" / "plan9"
    plan_dir.mkdir(parents=True)
    (plan_dir / "_deepagent_meta.yaml").write_text(yaml.safe_dump(
        {"task": "a stock app", "plan_labels": ["a feature", "the flow naming the HTML page or form"],
         "aspects": []}), encoding="utf-8")
    text = ag.task_with_levels(str(plan_dir))
    assert text.startswith("a stock app") and "2) the flow naming the HTML page or form" in text
    seen = []
    ag.ensure_contract(ag.dir_for(str(plan_dir)), text, "plan", call=lambda s, u: seen.append(u) or PROSE)
    assert "the HTML page or form" in seen[0]
    assert ag.task_with_levels(str(tmp_path / "none"), "just the task") == "just the task"
