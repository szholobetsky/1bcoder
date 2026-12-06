"""deepagent_tdd: the tests plan (TESTABILITY, paths in the test folder, TARGETS from the
skeleton), one test file per call (static checks: spec id, targets used, the stub never
expected), the red check by the marker (red OK / broken / vacuous) with a REAL pytest run,
TDD_TESTS + TESTABILITY written into the spec, redo with a person's comment, red alone,
undo. No Ollama: chat._stream_chat is faked."""
import importlib.util
import os
import sys

_P = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows",
                  "deepagent_tdd.py")
_spec = importlib.util.spec_from_file_location("deepagent_tdd", _P)
td = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(td)
sk = td._sk

M = td.MARKER
STUB = f'raise NotImplementedError("{M}")'

import pytest as _pytest


@_pytest.fixture(autouse=True)
def _agreement_inline(monkeypatch):
    """These tests script every model reply; the agreement's extra extraction call
    (mode separate) would eat one -- they run it inline (tests/test_agreement.py
    covers the agreement itself)."""
    orig = sk._ag.configure

    def configure(args, chat=None, share=0.3):
        rest = orig(args, chat, share)
        sk._ag.STATE["mode"] = "inline"
        sk._ag.STATE["contract"] = False      # no step 0 here: tests/test_agreement.py
        return rest
    monkeypatch.setattr(sk._ag, "configure", configure)


ALERT = f'''class Alert:
    """An animal sighting. Spec 1.1."""

    def __init__(self, danger: int):
        self.danger = danger

    def score(self) -> int:
        """danger * 10, never above 100."""
        {STUB}
'''

PLAN = """TESTABILITY: unit

TEST: tests/test_alert.py
MODULE: main
TARGETS: Alert, Alert.score
CASES:
  - score_is_ten_times_danger: given danger 3, when score, then 30
  - score_is_capped: given danger 20, when score, then 100
"""

RED = '''```python
# spec 1.1 -- the score of an alert
from app.alert import Alert


def test_score_is_ten_times_danger():
    assert Alert(3).score() == 30


def test_score_is_capped():
    assert Alert(20).score() == 100
```'''

VACUOUS = '''```python
# spec 1.1 -- the score of an alert
from app.alert import Alert


def test_score_is_ten_times_danger():
    assert Alert(3).score is not None      # never calls it: passes against the stub
```'''

BROKEN = '''```python
# spec 1.1 -- the score of an alert
from app.alerts import Alert


def test_score_is_ten_times_danger():
    assert Alert(3).score() == 30
```'''

EXPECTS_STUB = '''```python
# spec 1.1
import pytest
from app.alert import Alert


def test_score():
    with pytest.raises(NotImplementedError):
        Alert(3).score()
```'''


class _Chat:
    def __init__(self, plans=None, files=None):
        self.plans, self.files, self.calls = dict(plans or {}), dict(files or {}), []

    def _stream_chat(self, msgs):
        system, user = msgs[0]["content"], msgs[-1]["content"]
        self.calls.append(user)
        if system.startswith("You plan the TESTS"):
            sid = user.split("Spec ", 1)[1].split(" ", 1)[0]
            v = self.plans[sid]
            return v.pop(0) if isinstance(v, list) else v
        path = next(l.split(":", 1)[1].strip() for l in user.splitlines()
                    if l.startswith("Test file:"))
        v = self.files[path]
        return v.pop(0) if isinstance(v, list) else v


def _project(root, test_cmd=None):
    """A Python project after deepagent_skeleton: tdd.yaml, src/app/alert.py, the spec
    with SKELETON_FILES, skeleton.json."""
    (root / "src" / "app").mkdir(parents=True)
    (root / "src" / "app" / "__init__.py").write_text("")
    (root / "src" / "app" / "alert.py").write_text(ALERT)
    d = root / ".1bcoder" / "spec" / "p"
    d.mkdir(parents=True)
    (d / "spec_1.1.md").write_text(
        "# PROJ-1.1: alert score\n\nWHO: dev\nWHAT: score an alert\nDEPENDS ON: none\n\n"
        "ACCEPTANCE CRITERIA:\n- danger 3 gives 30\n- never above 100\n\n"
        "SKELETON_FILES:\n- src/app/alert.py  [created] Alert\n\n"
        "SOURCE: [src: item_1.md#1]\n", encoding="utf-8")
    if test_cmd is None:
        test_cmd = (f'"{sys.executable}" -m pytest -q -p no:cacheprovider '
                    f'-o pythonpath=src --rootdir . {{test}}')
    sk._save_cfg("p", {"plan": "p", "modules": {"main": {
        "lang": "python", "root": ".", "source": "src", "test": "tests",
        "test_libs": ["pytest"], "compile_cmd": "",
        "test_cmd": test_cmd, "stub": STUB}}})
    sk._save_registry("p", {"files": {"src/app/alert.py": {
        "module": "main", "kind": "class", "defines": ["Alert"], "specs": ["1.1"]}},
        "specs": {"1.1": {"status": "done"}}})


def _spec_text(root):
    return (root / ".1bcoder" / "spec" / "p" / "spec_1.1.md").read_text(encoding="utf-8")


# ── pieces ───────────────────────────────────────────────────────────────────

def test_parse_tests_plan():
    t, blocks, manual = td.parse_tests_plan(PLAN)
    assert t == "unit" and manual == ""
    assert blocks[0]["test"] == "tests/test_alert.py" and blocks[0]["targets"] == ["Alert", "Alert.score"]
    assert len(blocks[0]["cases"]) == 2
    t, blocks, manual = td.parse_tests_plan("TESTABILITY: manual\nMANUAL: deployment, not code")
    assert (t, blocks, manual) == ("manual", [], "deployment, not code")


def test_check_tests_plan(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    mods = {"main": {"test": "tests"}}
    _t, blocks, _m = td.parse_tests_plan(PLAN)
    assert td.check_tests_plan(blocks, mods, {"Alert", "score"}, "1.1", {}) == []
    errs = td.check_tests_plan(blocks, mods, {"Alert"}, "1.1", {"tests/test_alert.py": "2.1"})
    assert any("score" in e and "not declared" in e for e in errs)
    assert any("spec 2.1" in e for e in errs)
    bad = [dict(blocks[0], test="src/app/test_x.py"), dict(blocks[0], test="tests/.x/test_a.py")]
    errs = td.check_tests_plan(bad, mods, {"Alert", "score"}, "1.1", {})
    assert "test folder tests" in errs[0] and "dot" in errs[1]


def test_stub_name_and_static_check():
    assert td.stub_name(STUB) == "NotImplementedError"
    assert td.stub_name('throw new UnsupportedOperationException("x");') == "UnsupportedOperationException"
    assert td.stub_name('TODO("x")') == "TODO"
    block = {"targets": ["Alert", "Alert.score"]}
    mod = {"stub": STUB}
    assert td.static_check(td._dcode._extract_code(RED)[0], "1.1", block, mod) == []
    errs = td.static_check(td._dcode._extract_code(EXPECTS_STUB)[0], "1.1", block, mod)
    assert any("NotImplementedError" in e for e in errs)
    kt = {"stub": 'TODO("TDD_STUB_NOT_IMPLEMENTED")'}
    assert td.static_check("// spec 1.1  TODO later\nAlert().score()", "1.1", block, kt) == []
    assert td.static_check("// x\nAlert().score()", "1.1", block, mod)[0].startswith("the spec id")


def test_classify():
    assert td.classify(1, f"E   NotImplementedError: {M}") == "red OK"
    assert td.classify(2, "ModuleNotFoundError: No module named 'app.alerts'") == "broken"
    assert td.classify(0, "1 passed") == "vacuous"
    assert td.classify(None, "'mvnw' is not recognized") == "not run"


def test_sections_keep_a_persons_comment(tmp_path):
    p = tmp_path / "spec.md"
    p.write_text("# X-1: t\n\nWHAT: w\n\nSKELETON_FILES:\n- a.py  [created] A\n\n"
                 "TDD_TESTS:\n- tests/test_a.py  [red OK]\n  comment: radius is inclusive\n\n"
                 "SOURCE: [src: item_1.md#1]\n")
    entries = td.read_tdd_section(p.read_text())
    assert entries == [{"path": "tests/test_a.py", "status": "red OK",
                        "extra": ["comment: radius is inclusive"]}]
    entries[0]["status"] = "broken"
    td.write_tdd_section(str(p), entries)
    td.set_testability(str(p), "unit")
    text = p.read_text()
    assert "- tests/test_a.py  [broken]\n  comment: radius is inclusive" in text
    assert text.index("TESTABILITY: unit") < text.index("SKELETON_FILES:")
    assert text.rstrip().splitlines()[-1].startswith("SOURCE:")
    assert td.skeleton_files(text) == ["a.py"]
    assert "TDD_TESTS" not in td.spec_body(text) and "TESTABILITY" not in td.spec_body(text)


# ── end to end, with a real pytest ───────────────────────────────────────────

def test_red_ok_on_the_first_try(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    chat = _Chat(plans={"1.1": PLAN}, files={"tests/test_alert.py": RED})
    td.run(chat, "p --yes")
    assert (tmp_path / "tests" / "test_alert.py").is_file()
    text = _spec_text(tmp_path)
    assert "TESTABILITY: unit" in text and "- tests/test_alert.py  [red OK]" in text
    assert text.rstrip().splitlines()[-1].startswith("SOURCE:")
    reg = td.load_tests("p")
    assert reg["tests"]["tests/test_alert.py"]["status"] == "red OK"
    assert "class Alert" in next(c for c in chat.calls if c.startswith("Language:"))   # the skeleton seen
    n = len(chat.calls)
    td.run(chat, "p --yes")                      # resume: nothing to do
    assert len(chat.calls) == n


def test_vacuous_and_broken_are_sent_back_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    chat = _Chat(plans={"1.1": PLAN},
                 files={"tests/test_alert.py": [EXPECTS_STUB, VACUOUS, BROKEN, RED]})
    td.run(chat, "p --yes --retries 3")
    writes = [c for c in chat.calls if c.startswith("Language:")]
    assert len(writes) == 4
    assert "never catch or expect the stub" in writes[1]
    assert "PASSES while every body is still a stub" in writes[2]
    assert "NOT because of the stub" in writes[3] and "app.alerts" in writes[3]
    assert "- tests/test_alert.py  [red OK]" in _spec_text(tmp_path)


def test_a_test_that_stays_broken_is_kept_with_its_verdict(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    chat = _Chat(plans={"1.1": PLAN}, files={"tests/test_alert.py": BROKEN})
    td.run(chat, "p --yes --retries 1")
    assert (tmp_path / "tests" / "test_alert.py").is_file()
    assert "- tests/test_alert.py  [broken]" in _spec_text(tmp_path)
    assert "  note:" in _spec_text(tmp_path)


def test_manual_spec(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    chat = _Chat(plans={"1.1": "TESTABILITY: manual\nMANUAL: a deployment concern"})
    td.run(chat, "p --yes")
    text = _spec_text(tmp_path)
    assert "TESTABILITY: manual" in text and "- none  [manual]" in text
    assert not (tmp_path / "tests").exists()


def test_no_skeleton_no_tests(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    p = tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.1.md"
    p.write_text(p.read_text().replace("SKELETON_FILES:\n- src/app/alert.py  [created] Alert\n\n", ""))
    td.run(_Chat(), "p --yes")
    assert "deepagent_skeleton p" in capsys.readouterr().out


def test_redo_with_a_comment_red_alone_and_undo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path)
    red_v2 = RED.replace("== 100", "== 100  # capped at 100 inclusive")
    chat = _Chat(plans={"1.1": PLAN}, files={"tests/test_alert.py": [RED, red_v2]})
    td.run(chat, "p --yes")
    td.run(chat, 'redo p tests/test_alert.py --comment "the cap is inclusive"')
    redo_call = [c for c in chat.calls if c.startswith("Language:")][-1]
    assert "the cap is inclusive" in redo_call and "The previous version of this test" in redo_call
    text = _spec_text(tmp_path)
    assert "  comment: the cap is inclusive" in text and "[red OK]" in text
    assert (tmp_path / ".1bcoder" / "tdd" / "p" / "prev" / "tests" / "test_alert.py").is_file()
    assert "inclusive" in (tmp_path / "tests" / "test_alert.py").read_text()

    counts = td.run_red("p")                      # no model
    assert counts == {"red OK": 1}

    td.run(chat, "undo p")
    assert not (tmp_path / "tests" / "test_alert.py").exists()
    assert not (tmp_path / "tests").exists()             # its empty folder too
    assert "TDD_TESTS" not in _spec_text(tmp_path)


def test_a_missing_runner_is_not_run_not_broken(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _project(tmp_path, test_cmd="no_such_runner_xyz {test}")
    chat = _Chat(plans={"1.1": PLAN}, files={"tests/test_alert.py": RED})
    td.run(chat, "p --yes")
    assert "- tests/test_alert.py  [not run]" in _spec_text(tmp_path)


def test_no_runner_the_test_is_written_and_marked_not_run(tmp_path, monkeypatch):
    """A project that cannot be compiled or run here still gets its tests."""
    monkeypatch.chdir(tmp_path)
    _project(tmp_path, test_cmd="")
    chat = _Chat(plans={"1.1": PLAN}, files={"tests/test_alert.py": RED})
    td.run(chat, "p --yes")
    assert (tmp_path / "tests" / "test_alert.py").is_file()
    assert "tests/test_alert.py  [not run]" in _spec_text(tmp_path)


def test_an_old_specs_agreement_section_is_not_read_twice():
    raw = "# P-1: t\n\nWHAT: x\n\nAGREEMENT:\n- A :: B :: C\n\nACCEPTANCE CRITERIA:\n- ok\n\nSOURCE: [src: x]\n"
    body = sk.spec_text(raw)
    assert "A :: B :: C" not in body and "ACCEPTANCE CRITERIA" in body and "WHAT: x" in body

