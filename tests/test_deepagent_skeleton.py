"""deepagent_skeleton: structure (stop with HOW when the platform's structure is missing,
checked on disk), the skeleton per spec (plan -> path checks -> one file per call ->
marker / additive checks -> SKELETON_FILES before SOURCE, registry, created.txt),
resume, undo. No Ollama: chat._stream_chat is faked."""
import importlib.util
import os

_P = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows",
                  "deepagent_skeleton.py")
_spec = importlib.util.spec_from_file_location("deepagent_skeleton", _P)
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)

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


M = sk.MARKER
STUB = f'raise NotImplementedError("{M}")'


class _Chat:
    """Answers by what the system prompt is: structure / build file / plan / file."""

    def __init__(self, structure="", build="", plans=None, files=None):
        self.structure, self.build = structure, build
        self.plans, self.files = dict(plans or {}), dict(files or {})
        self.calls = []

    def _stream_chat(self, msgs):
        system, user = msgs[0]["content"], msgs[-1]["content"]
        self.calls.append(user)
        if "Folder listing" in user:
            return self.structure
        if "BUILD_REQUIRED" in user:
            return self.build
        if "List the numbered steps" in user:
            return "1. Open start.spring.io\n2. Generate, unzip into backend/"
        if system.startswith("You plan the SKELETON"):
            sid = user.split("Spec ", 1)[1].split(" ", 1)[0]
            v = self.plans[sid]
            return v.pop(0) if isinstance(v, list) else v
        path = next(l.split(":", 1)[1].strip() for l in user.splitlines() if l.startswith("Path:"))
        v = self.files[path]
        return v.pop(0) if isinstance(v, list) else v


PY_STRUCTURE = f"""NEEDS_STRUCTURE: no
MARKERS: none
SOURCE_DIR: src
TEST_DIR: tests
TEST_LIBS: pytest
COMPILE_CMD: none
TEST_CMD: python -m pytest {{test}}
STUB: {STUB}
HOW:
1. none"""

SPRING_STRUCTURE = """NEEDS_STRUCTURE: yes
MARKERS: pom.xml
SOURCE_DIR: src/main/java
TEST_DIR: src/test/java
TEST_LIBS: junit, mockito
COMPILE_CMD: mvnw compile
TEST_CMD: mvnw test -Dtest={test_class}
STUB: throw new UnsupportedOperationException("TDD_STUB_NOT_IMPLEMENTED");
HOW:
1. Open https://start.spring.io, choose Maven, Java 21, Spring Web, Spring Data JPA
2. Unzip it into backend/"""


def _write_spec(root, sid, body, depends="none"):
    d = root / ".1bcoder" / "spec" / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"spec_{sid}.md").write_text(
        f"# PROJ-{sid}: spec {sid}\n\nWHO: dev\nWHAT: {body}\nDEPENDS ON: {depends}\n\n"
        f"ACCEPTANCE CRITERIA:\n- works\n\nSOURCE: [src: item_1.md#1]\n", encoding="utf-8")


def _py_cfg(root):
    (root / ".1bcoder" / "tdd" / "p").mkdir(parents=True, exist_ok=True)
    sk._save_cfg("p", {"plan": "p", "modules": {"main": {
        "lang": "python", "root": ".", "source": "src", "test": "tests",
        "compile_cmd": "", "stub": STUB}}})


# ── structure ────────────────────────────────────────────────────────────────

def test_structure_stops_and_writes_nothing_when_spring_has_no_project(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    chat = _Chat(SPRING_STRUCTURE, "BUILD_REQUIRED: yes\nBUILD_FILE: pom.xml")
    assert not sk.run_structure(chat, "p", "java-spring", "backend", "backend")
    out = capsys.readouterr().out
    assert "STOP" in out and "start.spring.io" in out and "pom.xml" in out
    assert not os.path.exists(sk._yaml_path("p"))


def test_structure_goes_on_once_the_marker_exists(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "pom.xml").write_text("<dependency>junit</dependency>")
    chat = _Chat(SPRING_STRUCTURE, "BUILD_REQUIRED: yes\nBUILD_FILE: pom.xml")
    assert sk.run_structure(chat, "p", "java-spring", "backend", "backend")
    mod = sk._load_cfg("p")["modules"]["backend"]
    assert mod["source"] == "backend/src/main/java" and mod["test"] == "backend/src/test/java"
    assert M in mod["stub"] and mod["test_cmd"].startswith("mvnw test")
    assert "does not mention: mockito" in capsys.readouterr().out


def test_a_named_build_file_that_is_absent_stops_even_if_the_model_said_no(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    no_struct = SPRING_STRUCTURE.replace("NEEDS_STRUCTURE: yes", "NEEDS_STRUCTURE: no")
    chat = _Chat(no_struct, "BUILD_REQUIRED: yes\nBUILD_FILE: build.gradle.kts")
    assert not sk.run_structure(chat, "p", "kotlin-android")
    assert "build.gradle.kts" in capsys.readouterr().out
    assert sk.run_structure(chat, "p", "kotlin-android", structure_ok=True)   # the person overrides


def test_a_missing_how_is_asked_apart(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    cut = SPRING_STRUCTURE.split("HOW:")[0]           # granite4.1:3b stopped after STUB
    chat = _Chat(cut, "BUILD_REQUIRED: no\nBUILD_FILE: none")
    assert not sk.run_structure(chat, "p", "java-spring", "backend", "backend")
    assert "Generate, unzip into backend/" in capsys.readouterr().out


def test_python_needs_no_structure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    chat = _Chat(PY_STRUCTURE, "BUILD_REQUIRED: no\nBUILD_FILE: none")
    assert sk.run_structure(chat, "p", "python")
    mod = sk._load_cfg("p")["modules"]["main"]
    assert mod["source"] == "src" and mod["stub"] == STUB and "syntax_cmd" not in mod


def test_a_bare_marker_is_not_a_stub():
    assert sk.stub_ok(STUB) and sk.stub_ok('TODO("TDD_STUB_NOT_IMPLEMENTED")')
    assert not sk.stub_ok(M) and not sk.stub_ok(f'"{M}"') and not sk.stub_ok("raise NotImplementedError")


def test_listing_leaves_out_dot_folders(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "src" / "app").mkdir(parents=True)
    (tmp_path / "src" / "app" / "deep").mkdir()
    (tmp_path / "src" / "app" / "deep" / "x.py").write_text("")
    text = sk._listing(str(tmp_path))
    assert ".git" not in text and "src/" in text and "  app/" in text and "x.py" not in text


# ── plan parsing and checks ──────────────────────────────────────────────────

PLAN_11 = """FILE: src/app/alert.py
MODULE: main
ACTION: create
KIND: class
DEFINES: Alert
USES: none
PURPOSE: an animal sighting
METHODS:
  score(self) -> int  # how dangerous

FILE: src/app/alert_repository.py
MODULE: main
ACTION: create
KIND: interface
DEFINES: AlertRepository
USES: Alert
PURPOSE: storage of alerts
METHODS:
  save(alert: Alert) -> None  # store one
"""

ALERT_PY = f'''```python
class Alert:
    """An animal sighting. Spec 1.1."""

    def score(self) -> int:
        """How dangerous the sighting is."""
        {STUB}
```'''

REPO_PY = '''```python
from typing import Protocol

from app.alert import Alert


class AlertRepository(Protocol):
    def save(self, alert: Alert) -> None: ...
```'''


def test_parse_plan_blocks_and_none():
    blocks, none = sk.parse_plan(PLAN_11)
    assert none == "" and [b["file"] for b in blocks] == ["src/app/alert.py", "src/app/alert_repository.py"]
    assert blocks[0]["methods"] == ["score(self) -> int  # how dangerous"]
    assert blocks[1]["uses"] == ["Alert"] and blocks[1]["kind"] == "interface"
    assert sk.parse_plan("NONE: a rule about the code, not a file") == ([], "a rule about the code, not a file")


def test_check_plan_rejects_tests_dots_and_outside(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    mods = {"main": {"source": "src", "test": "src/tests"}}
    bad = [{"file": f, "module": "main", "action": "create", "kind": "class",
            "defines": ["X"], "uses": [], "purpose": "", "methods": []}
           for f in ("src/tests/test_x.py", "src/.hidden/x.py", "lib/x.py", "../x.py")]
    errs = sk.check_plan(bad, mods)
    assert len(errs) == 4 and "test folder" in errs[0] and "dot" in errs[1]
    assert "source folder" in errs[2] and ".." in errs[3]


def test_a_file_in_another_language_is_rejected(tmp_path, monkeypatch):
    # granite4.1:3b, AnimalAlert spec 2.2.1.1 (Spring Boot) for a python module: UserService.java
    monkeypatch.chdir(tmp_path)
    assert sk.extensions(["py", "*.KT", ".kts", "none!"]) == [".py", ".kt", ".kts"]
    mods = {"main": {"lang": "python", "source": "src", "extensions": [".py"]}}
    b = [{"file": "src/UserService.java", "module": "main", "action": "create", "kind": "class",
          "defines": ["UserService"], "uses": [], "purpose": "", "methods": []},
         {"file": "src/schema.sql", "module": "main", "action": "create", "kind": "migration",
          "defines": [], "uses": [], "purpose": "", "methods": []}]
    errs = sk.check_plan(b, mods)
    assert len(errs) == 1 and ".java is not a python file" in errs[0]


def test_templates_and_other_files_may_be_any_type(tmp_path, monkeypatch):
    # qwen3.6, Example plan1 spec 1.1.1: app/templates/create_item.html was refused, the
    # model then answered NONE for the whole spec
    monkeypatch.chdir(tmp_path)
    mods = {"main": {"lang": "python-flask", "source": ".", "extensions": [".py"]}}
    b = [{"file": "app/templates/create_item.html", "module": "main", "action": "create",
          "kind": "template", "defines": [], "uses": [], "purpose": "", "methods": []},
         {"file": "app/routes/__init__.py", "module": "main", "action": "create",
          "kind": "other", "defines": [], "uses": [], "purpose": "", "methods": []}]
    assert sk.check_plan(b, mods) == []


def test_uses_records_existing_members_and_writes_nothing(tmp_path, monkeypatch):
    # qwen3.6, Example spec 1.1.3: "only logic inside create_item_route" -> NONE, no tests
    monkeypatch.chdir(tmp_path)
    _py_cfg(tmp_path)
    _write_spec(tmp_path, "1.1", "store an alert")
    _write_spec(tmp_path, "1.2", "redirect after storing")
    uses = """FILE: src/app/alert.py
ACTION: uses
KIND: class
DEFINES: Alert
METHODS:
  score(self) -> int  # the redirect reads it
"""
    missing = uses.replace("src/app/alert.py", "src/app/nothing.py")
    assert "does not exist yet" in sk.check_plan(sk.parse_plan(missing)[0],
                                                 {"main": {"source": "src"}})[0]
    chat = _Chat(plans={"1.1": PLAN_11, "1.2": uses},
                 files={"src/app/alert.py": ALERT_PY, "src/app/alert_repository.py": REPO_PY})
    sk.run(chat, "p --yes")
    spec = (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.2.md").read_text()
    assert "- src/app/alert.py  [uses] score" in spec
    assert sk._load_registry("p")["files"]["src/app/alert.py"]["specs"] == ["1.1", "1.2"]
    assert len(open(sk._created_log("p")).read().splitlines()) == 2   # nothing written for 1.2


def test_check_plan_fixes_module_and_action(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "backend" / "src").mkdir(parents=True)
    (tmp_path / "backend" / "src" / "A.java").write_text("class A {}")
    mods = {"backend": {"source": "backend/src"}, "android": {"source": "app/src"}}
    b = [{"file": "backend/src/A.java", "module": "Backend-API", "action": "create", "kind": "class",
          "defines": ["A"], "uses": [], "purpose": "", "methods": []}]
    assert sk.check_plan(b, mods) == []
    assert b[0]["module"] == "backend" and b[0]["action"] == "extend"


def test_additive_only():
    old = "class A:\n    x = 1\n"
    assert sk.additive_only(old, "class A:\n    x = 1\n    y = 2\n") == []
    assert sk.additive_only(old, "class A:\n    x = 2\n") == ["x = 1"]


def test_order_follows_depends_on_ids(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_spec(tmp_path, "1.1", "a", depends="1.2 (the user model)")
    _write_spec(tmp_path, "1.2", "b")
    _write_spec(tmp_path, "2.1", "c", depends="Alert Entity Model")   # free text: id order
    assert sk.order_specs("p", sk.list_specs("p")) == ["1.2", "1.1", "2.1"]


# ── the skeleton, end to end ─────────────────────────────────────────────────

def test_skeleton_writes_files_records_them_and_resumes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _py_cfg(tmp_path)
    _write_spec(tmp_path, "1.1", "store an alert")
    _write_spec(tmp_path, "1.2", "rank alerts")
    _write_spec(tmp_path, "1.3", "no raw SQL in services")
    plan_12 = """FILE: src/app/alert.py
ACTION: create
KIND: class
DEFINES: Alert
USES: none
PURPOSE: add rank
METHODS:
  rank(self) -> int  # place in the list
"""
    alert_12 = ALERT_PY.replace(
        f"        {STUB}\n```",
        f"        {STUB}\n\n    def rank(self) -> int:\n        {STUB}\n```")
    chat = _Chat(plans={"1.1": PLAN_11, "1.2": plan_12, "1.3": "NONE: a rule about the code"},
                 files={"src/app/alert.py": [ALERT_PY, alert_12],
                        "src/app/alert_repository.py": REPO_PY})
    sk.run(chat, "p --yes")

    alert = (tmp_path / "src" / "app" / "alert.py").read_text()
    assert alert.count(M) == 2 and "def rank" in alert
    assert (tmp_path / "src" / "app" / "alert_repository.py").is_file()
    spec11 = (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.1.md").read_text()
    assert "SKELETON_FILES:\n- src/app/alert.py  [created] Alert" in spec11
    assert spec11.rstrip().splitlines()[-1].startswith("SOURCE:")       # alkonost reads it last
    spec12 = (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.2.md").read_text()
    assert "- src/app/alert.py  [extended] rank" in spec12
    assert "- none: a rule about the code" in (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.3.md").read_text()
    reg = sk._load_registry("p")
    assert reg["files"]["src/app/alert.py"]["specs"] == ["1.1", "1.2"]
    assert reg["specs"]["1.3"]["status"] == "none"
    # the plan of 1.2 saw what 1.1 made
    plan_call = next(c for c in chat.calls if c.startswith("Spec 1.2 "))
    assert "src/app/alert.py  [main]  defines: Alert" in plan_call
    # the extend call got the current file
    assert any("Current content of src/app/alert.py" in c for c in chat.calls)
    log = open(sk._created_log("p"), encoding="utf-8").read().splitlines()
    assert [l.split("\t")[1:] for l in log] == [["src/app/alert.py", "1.1", "create"],
                                                ["src/app/alert_repository.py", "1.1", "create"],
                                                ["src/app/alert.py", "1.2", "extend"]]
    n = len(chat.calls)
    sk.run(chat, "p --yes")                        # resume: nothing left to do
    assert len(chat.calls) == n

    sk.run(chat, "undo p --spec 1.2")              # 1.2's extension rolled back
    assert (tmp_path / "src" / "app" / "alert.py").read_text().count(M) == 1
    assert "SKELETON_FILES" not in (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.2.md").read_text()
    (tmp_path / "src" / "app" / "alert_repository.py").write_text("# edited by a person\n")
    sk.run(chat, "undo p")
    assert not (tmp_path / "src" / "app" / "alert.py").exists()
    assert (tmp_path / "src" / "app").is_dir()          # still holds the person's edited file
    assert (tmp_path / "src" / "app" / "alert_repository.py").read_text() == "# edited by a person\n"
    assert "SKELETON_FILES" in spec11                # kept: one of its files was edited


def test_rejected_files_are_retried_with_the_reason(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _py_cfg(tmp_path)
    _write_spec(tmp_path, "1.1", "store an alert")
    no_marker = "```python\nclass Alert:\n    def score(self) -> int:\n        return 3\n```"
    chat = _Chat(plans={"1.1": PLAN_11},
                 files={"src/app/alert.py": [no_marker, ALERT_PY],
                        "src/app/alert_repository.py": REPO_PY})
    sk.run(chat, "p --yes")
    retries = [c for c in chat.calls if c.startswith("Language:") and "Path: src/app/alert.py" in c]
    assert len(retries) == 2
    assert M in retries[1]
    assert (tmp_path / "src" / "app" / "alert.py").read_text().count(M) == 1


def test_a_file_that_keeps_failing_is_marked_failed_and_removed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _py_cfg(tmp_path)
    _write_spec(tmp_path, "1.1", "store an alert")
    no_marker = "```python\nclass Alert:\n    def score(self) -> int:\n        return 3\n```"
    chat = _Chat(plans={"1.1": PLAN_11},
                 files={"src/app/alert.py": no_marker, "src/app/alert_repository.py": REPO_PY})
    sk.run(chat, "p --yes --retries 1")
    assert not (tmp_path / "src" / "app" / "alert.py").exists()
    assert (tmp_path / "src" / "app").is_dir()          # the repository file was written there
    assert not list(tmp_path.rglob("__pycache__"))
    spec = (tmp_path / ".1bcoder" / "spec" / "p" / "spec_1.1.md").read_text()
    assert "- src/app/alert.py  [failed: " in spec


def test_a_bad_plan_is_asked_again_with_the_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _py_cfg(tmp_path)
    _write_spec(tmp_path, "1.1", "store an alert")
    bad = PLAN_11.replace("src/app/alert_repository.py", "tests/test_alert.py")
    chat = _Chat(plans={"1.1": [bad, PLAN_11]},
                 files={"src/app/alert.py": ALERT_PY, "src/app/alert_repository.py": REPO_PY})
    sk.run(chat, "p --yes")
    second = [c for c in chat.calls if c.startswith("Spec 1.1 ")][1]
    assert "tests/test_alert.py: is in the test folder" in second
    assert (tmp_path / "src" / "app" / "alert_repository.py").is_file()


def test_no_tdd_yaml_no_skeleton(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _write_spec(tmp_path, "1.1", "x")
    sk.run(_Chat(), "p")
    assert "structure p --lang" in capsys.readouterr().out


def test_no_syntax_check_of_any_language(tmp_path, monkeypatch):
    """The flow runs no language's tools: a file that passes its checks is written as it is."""
    monkeypatch.chdir(tmp_path)
    _py_cfg(tmp_path)
    _write_spec(tmp_path, "1.1", "store an alert")
    odd = ALERT_PY.replace("def score(self) -> int:", "def score(self) -> int")
    chat = _Chat(plans={"1.1": PLAN_11},
                 files={"src/app/alert.py": odd, "src/app/alert_repository.py": REPO_PY})
    sk.run(chat, "p --yes")
    assert "def score(self) -> int\n" in (tmp_path / "src" / "app" / "alert.py").read_text()
    assert not hasattr(sk, "_syntax")
