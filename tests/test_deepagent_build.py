"""deepagent_build: the code from the idea cards, then its tests, then the test command (variant 2, no
stub skeleton). No Ollama: faked; the test command is a real pytest on a tiny file."""
import importlib.util
import json
import os
import sys

_F = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows")
_spec = importlib.util.spec_from_file_location("deepagent_build_test", os.path.join(_F, "deepagent_build.py"))
db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(db)


def test_a_sections_code_block_is_the_file():
    assert db.code_of("Here it is:\n```python\nx = 1\n```\nDone.") == "x = 1\n"
    assert db.code_of("x = 1") == "x = 1\n"
    files, refused = db.sections("== a.py\n```\nA = 1\n```\n== ../b.py\nx\n")
    assert files == {"a.py": "A = 1\n"} and refused == ["../b.py"]


def test_a_file_too_long_to_show_is_not_overwritten(tmp_path):
    (tmp_path / "a.py").write_text("OLD\n", encoding="utf-8")
    written, kept = db.put(str(tmp_path), {"a.py": "NEW\n", "b.py": "B\n"}, [])
    assert kept == ["a.py"] and written == ["b.py"] and (tmp_path / "a.py").read_text() == "OLD\n"


class _Seq:
    def __init__(self, replies):
        self.replies, self.calls, self.params, self.num_ctx, self.messages = list(replies), [], {}, 8192, []

    def _stream_chat(self, msgs):
        self.calls.append(msgs[-1]["content"])
        return self.replies.pop(0)


def test_code_then_tests_then_the_test_command(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".1bcoder" / "spec" / "p").mkdir(parents=True)
    (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.1.md").write_text(
        "# P-1.1: add\n\nWHAT: add two numbers\n\nHOW TO TEST:\n- add(2, 3) is 5\n", encoding="utf-8")
    (tmp_path / ".1bcoder" / "planMD" / "p").mkdir(parents=True)
    a = tmp_path / ".1bcoder" / "agreement" / "p"
    a.mkdir(parents=True)
    (a / "contract_spec.md").write_text("SPEC CONTRACT", encoding="utf-8")
    (a / "contract.md").write_text("PLAN CONTRACT", encoding="utf-8")
    cards = tmp_path / ".1bcoder" / "pseudo" / "p"
    cards.mkdir(parents=True)
    (cards / "calc.py").write_text("## spec 1.1\nadd(a: int, b: int) -> int\n  returns a + b\n", encoding="utf-8")
    (cards / "_pseudo.json").write_text(json.dumps({"1.1": ["calc.py"]}), encoding="utf-8")
    chat = _Seq(["== calc.py\n```python\ndef add(a, b):\n    return a + b\n```\n",
                 "== tests/test_calc.py\n```python\nfrom calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n```\n"])
    db.run(chat, f'p --test-cmd "{sys.executable} -m pytest -q -p no:cacheprovider"')
    code, tests = chat.calls
    assert "SPEC CONTRACT" in code and "PLAN CONTRACT" not in code      # only the specs' contract
    assert "returns a + b" in code and "The spec 1.1" in code           # the card and the spec
    assert "def add(a, b)" in tests and "add(2, 3) is 5" in tests       # the code just written
    state = json.loads((tmp_path / ".1bcoder" / "build" / "p" / "_build.json").read_text(encoding="utf-8"))
    assert state["1.1"]["result"] == "passed" and state["1.1"]["tests"] == ["tests/test_calc.py"]


def test_fix_rounds_change_the_code_not_the_tests(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".1bcoder" / "spec" / "p").mkdir(parents=True)
    (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.1.md").write_text("# P-1.1: add\n\nadd(2, 3) is 5\n", encoding="utf-8")
    (tmp_path / ".1bcoder" / "planMD" / "p").mkdir(parents=True)
    cards = tmp_path / ".1bcoder" / "pseudo" / "p"
    cards.mkdir(parents=True)
    (cards / "calc.py").write_text("add(a, b) -> a + b\n", encoding="utf-8")
    (cards / "_pseudo.json").write_text(json.dumps({"1.1": ["calc.py"]}), encoding="utf-8")
    test = "== tests/test_calc.py\n```\nfrom calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n```\n"
    chat = _Seq(["== calc.py\n```\ndef add(a, b):\n    return a - b\n```\n", test,
                 "== calc.py\n```\ndef add(a, b):\n    return a + b\n```\n== tests/test_calc.py\n```\ndef test_add():\n    pass\n```\n"])
    db.run(chat, f'p --fix 2 --test-cmd "{sys.executable} -m pytest -q -p no:cacheprovider"')
    assert "assert" in chat.calls[2] and "fix the CODE" in chat.calls[2]           # the output went back
    state = json.loads((tmp_path / ".1bcoder" / "build" / "p" / "_build.json").read_text(encoding="utf-8"))
    assert state["1.1"]["result"] == "passed"
    assert state["1.1"]["fixes"] == [{"what": "code", "files": ["calc.py"], "result": "passed"}]
    assert "add(2, 3) == 5" in (tmp_path / ".1bcoder" / "build" / "p" / "tests" / "test_calc.py").read_text()


def test_a_card_shows_its_own_spec_and_an_outline_of_the_rest():
    card = "## spec 1.1\nThe app.\nadd(a, b) -> a + b\n    adds them\n\n## spec 1.2\nsub(a, b) -> a - b\n    takes away\n"
    got = db.card_for(card, "1.2")
    assert got.startswith("## spec 1.2\nsub(a, b)") and "takes away" in got
    assert "add(a, b) -> a + b" in got and "adds them" not in got      # the rest by name only
    assert db.card_for("no sections\n", "1.2") == "no sections\n"


def test_tests_that_cannot_run_are_fixed_not_the_code(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".1bcoder" / "spec" / "p").mkdir(parents=True)
    (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.1.md").write_text("# P-1.1: add\n", encoding="utf-8")
    (tmp_path / ".1bcoder" / "planMD" / "p").mkdir(parents=True)
    cards = tmp_path / ".1bcoder" / "pseudo" / "p"
    cards.mkdir(parents=True)
    (cards / "calc.py").write_text("add(a, b) -> a + b\n", encoding="utf-8")
    (cards / "_pseudo.json").write_text(json.dumps({"1.1": ["calc.py"]}), encoding="utf-8")
    good = "```\nfrom calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n```\n"
    chat = _Seq(["== calc.py\n```\ndef add(a, b):\n    return a + b\n```\n",
                 "== tests/test_file1.1.py\n" + good,                       # a dot: pytest cannot import it
                 "== tests/test_file_1.py\n" + good + "== calc.py\n```\nBROKEN\n```\n"])
    db.run(chat, f'p --fix 2 --test-cmd "{sys.executable} -m pytest -q -p no:cacheprovider"')
    assert "fix the TESTS" in chat.calls[2]
    out = tmp_path / ".1bcoder" / "build" / "p"
    state = json.loads((out / "_build.json").read_text(encoding="utf-8"))
    assert state["1.1"]["fixes"][0]["what"] == "tests" and state["1.1"]["result"] == "passed"
    assert (out / "calc.py").read_text() == "def add(a, b):\n    return a + b\n"   # the code stayed
    assert not (out / "tests" / "test_file1.1.py").exists()


def test_paranoid_keeps_a_copy_before_each_overwrite(tmp_path):
    (tmp_path / "a.py").write_text("ONE\n", encoding="utf-8")
    db._dp.PARANOID["on"] = True
    try:
        db.put(str(tmp_path), {"a.py": "TWO\n"}, ["a.py"])
        db.put(str(tmp_path), {"a.py": "THREE\n"}, ["a.py"])
    finally:
        db._dp.PARANOID["on"] = False
    assert (tmp_path / "a.py").read_text() == "THREE\n"
    assert (tmp_path / "a.py.bkup").read_text() == "TWO\n"           # the newest copy, as /bkup
    assert (tmp_path / "a.py.bkup(1)").read_text() == "ONE\n"        # the older one kept
    assert db._dp._walk(str(tmp_path)) == ["a.py"]                    # the copies are never shown
    db.put(str(tmp_path), {"a.py": "FOUR\n"}, ["a.py"])              # off: no new copy
    assert not (tmp_path / "a.py.bkup(2)").exists()
