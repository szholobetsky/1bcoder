"""deepagent_pseudo: one call per spec writes a TREE and "== path" sections in pseudocode; Python makes
the folders and cuts the answer into files; only the paths are checked. No Ollama: faked."""
import importlib.util
import json
import os

import pytest

_F = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows")
_spec = importlib.util.spec_from_file_location("deepagent_pseudo_test", os.path.join(_F, "deepagent_pseudo.py"))
dp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dp)

REPLY = """TREE:
template/
 - a1.html
 - a2.html
asset/
 - main.css
model/
 - __init__.py
 - order.py
config.py

== a1.html
The main page and the user's profile.

== template/a2.html
<form onClick=submit>
  the order form's controls
</form>

== model/order.py
```
place(order: Order) -> Order
  1. calls model/entity.py: save(order)
```

== config.py
DATABASE = "shop.db"
"""


def test_the_tree_forms():
    assert dp.parse_tree(["template/", " - a1.html", "asset/", "- main.css", "config.py"]) == (
        ["template", "asset"], ["template/a1.html", "asset/main.css", "config.py"])
    assert dp.parse_tree(["app/", "  models/", "    - order.py", "  - main.py", "  views/", "    list.html"]) == (
        ["app", "app/models", "app/views"], ["app/models/order.py", "app/main.py", "app/views/list.html"])
    assert dp.parse_tree(["├── src/", "│   ├── a.py"])[1] == ["src/a.py"]


def test_unsafe_paths_are_refused():
    for p in ("../x.py", "/etc/passwd", "C:/x.py", ".env", "a/.git/config", ""):
        assert dp.safe_path(p) == ""
    assert dp.safe_path("./model\\order.py") == "model/order.py"


def test_write_cuts_the_answer_into_files(tmp_path):
    res = dp.write(str(tmp_path), "1.1", REPLY + "\n== ../evil.py\nx\n", [])
    assert (tmp_path / "template" / "a1.html").read_text(encoding="utf-8").startswith("## spec 1.1\nThe main page")
    assert "<form onClick=submit>" in (tmp_path / "template" / "a2.html").read_text(encoding="utf-8")
    order = (tmp_path / "model" / "order.py").read_text(encoding="utf-8")
    assert order.startswith("## spec 1.1\nplace(order") and "```" not in order   # one fence around a file dropped
    assert (tmp_path / "model" / "__init__.py").read_text(encoding="utf-8") == ""
    assert (tmp_path / "asset" / "main.css").exists() and "../evil.py" in res["refused"]
    assert not (tmp_path.parent / "evil.py").exists()


ADD_STOCK = """The endpoint that adds stock.
ITEM_ID = "item_id"
add_stock(item_id: int, quantity: int) -> None
  1. if not whole numbers -> show ERROR
  2. calls inventory.py: update_quantity(item_id, quantity)
  3. redirect to /
"""


def test_each_spec_gets_its_own_section(tmp_path):
    dp.write(str(tmp_path), "1.1", REPLY, [])
    res = dp.write(str(tmp_path), "1.2", "TREE:\nconfig.py\n\n== config.py\nSESSION_SECONDS = 900  # how long a login lives\n", [])
    text = (tmp_path / "config.py").read_text(encoding="utf-8")
    assert res["added"] == ["config.py"]
    assert text == '## spec 1.1\nDATABASE = "shop.db"\n\n## spec 1.2\nSESSION_SECONDS = 900  # how long a login lives\n'
    # --redo of 1.1: its own section replaced, 1.2 stays
    dp.write(str(tmp_path), "1.1", "== config.py\nDATABASE = \"stock.db\"\n", ["config.py"])
    text = (tmp_path / "config.py").read_text(encoding="utf-8")
    assert '"stock.db"' in text and '"shop.db"' not in text and text.index("spec 1.1") < text.index("spec 1.2")
    assert "SESSION_SECONDS" in text


def test_text_mixed_with_code_is_kept_as_written(tmp_path):
    mixed = "**add_stock function:**\n\nIt adds stock.\n```python\ndef add_stock(item_id, qty):\n    ...\n```\n---\n"
    dp.write(str(tmp_path), "1.1", "== app.py\nThe app.\n", [])
    dp.write(str(tmp_path), "1.2", "== app.py\n" + mixed, [])
    text = (tmp_path / "app.py").read_text(encoding="utf-8")
    assert text.startswith("## spec 1.1\nThe app.") and "## spec 1.2\n**add_stock function:**" in text
    assert "def add_stock(item_id, qty):" in text


def test_a_copy_adds_nothing(tmp_path):
    dp.write(str(tmp_path), "1.1", "== app.py\nThe app.\nstart() -> None\n", [])
    res = dp.write(str(tmp_path), "1.2", "== app.py\nThe app.\n\nstart() -> None\n", ["app.py"])
    assert res["unchanged"] == ["app.py"] and "spec 1.2" not in (tmp_path / "app.py").read_text(encoding="utf-8")


def test_a_long_file_is_shown_as_an_outline(tmp_path):
    body = "The app.\n" + "\n".join(f"step_{i}(x) -> y\n    does thing {i} " + "with words " * 20 for i in range(40))
    (tmp_path / "app.py").write_text(body, encoding="utf-8")
    ours, _theirs, left = dp.files_to_show(str(tmp_path), "", ["app.py"], [], 2000)
    assert left == ["app.py"] and ours[0][1].startswith("(an outline")
    assert "step_39(x) -> y" in ours[0][1] and "does thing" not in ours[0][1]


def test_an_empty_tree_file_never_empties_a_written_one(tmp_path):
    dp.write(str(tmp_path), "1.1", REPLY, [])
    dp.write(str(tmp_path), "1.2", "TREE:\nconfig.py\n", [])
    assert 'DATABASE' in (tmp_path / "config.py").read_text(encoding="utf-8")


class _Chat:
    def __init__(self, reply):
        self.reply, self.calls, self.params, self.num_ctx, self.messages = reply, [], {}, 8192, []

    def _stream_chat(self, msgs):
        self.calls.append(msgs[-1]["content"])
        return self.reply


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    d = tmp_path / ".1bcoder" / "spec" / "p"
    d.mkdir(parents=True)
    for s in ("1.1", "1.2"):
        (d / f"spec_{s}.md").write_text(f"# P-{s}: orders\n\nWHAT: place an order\n\nSOURCE: [src: x]\n", encoding="utf-8")
    (tmp_path / ".1bcoder" / "planMD" / "p").mkdir(parents=True)
    a = tmp_path / ".1bcoder" / "agreement" / "p"
    a.mkdir(parents=True)
    (a / "contract.md").write_text("PLAN CONTRACT", encoding="utf-8")
    (a / "contract_spec.md").write_text("SPEC CONTRACT", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("print(1)\n", encoding="utf-8")
    return tmp_path


def test_run_spec_by_spec_with_contracts_tree_and_files(project):
    chat = _Chat(REPLY)
    dp.run(chat, f"p --max 1 --project {project / 'app'}")
    out = project / ".1bcoder" / "pseudo" / "p"
    assert json.loads((out / "_pseudo.json").read_text(encoding="utf-8"))["1.1"]
    plan, files = chat.calls[0], chat.calls[1]               # two calls a spec
    for part in ("PLAN CONTRACT", "SPEC CONTRACT", "main.py", "(nothing written yet)", "The spec 1.1", "READ:"):
        assert part in plan
    assert "- template/a1.html" in files and "== model/order.py" not in files
    chat.reply = REPLY + "\n== model/order.py\ncancel(order: Order) -> Order\n  1. mark it cancelled\n"
    dp.run(chat, "p")                                         # resumes: only 1.2
    assert len(chat.calls) == 4 and "The spec 1.2" in chat.calls[2]
    assert "## spec 1.2\n" in (out / "model" / "order.py").read_text(encoding="utf-8")
    # the TREE files already written are shown in the second call
    assert "Written so far" in chat.calls[3] and "== model/order.py" in chat.calls[3]
    assert not (project / "app" / "template").exists()                   # the project is only read


def test_plan_answer_and_readme_is_not_read():
    folders, files, reads = dp.parse_plan("TREE:\nREADME.md\nmodel/\n - order.py\nREAD:\n- model/entity.py\nNONE\n")
    assert files == ["README.md", "model/order.py"] and reads == ["model/entity.py"]
    assert dp.parse_plan("TREE:\nconfig.py\nREAD: NONE\n")[2] == []


def test_defines_by_words():
    text = "save(order: Order) -> Order\n  1. calls db.py: insert(row)\nclass Order\n  def total(self)\nMAX = 3\n"
    assert dp.defines(text, "save") and dp.defines(text, "total") and dp.defines(text, "MAX")
    assert not dp.defines(text, "insert") and not dp.defines(text, "create")


class _Seq(_Chat):
    def __init__(self, replies):
        super().__init__("")
        self.replies = list(replies)

    def _stream_chat(self, msgs):
        self.calls.append(msgs[-1]["content"])
        return self.replies.pop(0) if self.replies else ""


def test_a_wrong_call_is_sent_back_with_the_file_it_calls(project):
    out = project / ".1bcoder" / "pseudo" / "p"
    (out / "model").mkdir(parents=True)
    (out / "model" / "order.py").write_text("save(order: Order) -> Order\n  stores it\n", encoding="utf-8")
    chat = _Seq(["TREE:\napi.py\nREAD:\nNONE\n",
                 "== api.py\npost_order(form)\n  1. calls model/order.py: create(order)\n",
                 "== api.py\npost_order(form)\n  1. calls model/order.py: save(order)\n"])
    dp.run(chat, "p --spec 1.1 --check")
    fix = chat.calls[2]
    assert "WRONG CALL" in fix and "model/order.py defines no create" in fix
    assert "== model/order.py\nsave(order: Order)" in fix                # the file it calls, whole
    assert "calls model/order.py: save(order)" in (out / "api.py").read_text(encoding="utf-8")
    assert json.loads((out / "_broken.json").read_text(encoding="utf-8")) == {}


def test_a_copy_of_the_shown_file_is_asked_again(project):
    out = project / ".1bcoder" / "pseudo" / "p"
    (out / "server").mkdir(parents=True)
    (out / "server" / "add_stock.py").write_text(ADD_STOCK, encoding="utf-8")
    chat = _Seq(["TREE:\nserver/\n - add_stock.py\nREAD:\nserver/add_stock.py\n",
                 "== server/add_stock.py\n" + ADD_STOCK,
                 "== server/db.py\nadd_quantity(item_id: int, quantity: int) -> None\n  1. UPDATE items\n"])
    dp.run(chat, "p --spec 1.1")
    assert "NOTHING CHANGED" in chat.calls[2]
    assert (out / "server" / "db.py").exists()
    assert json.loads((out / "_pseudo.json").read_text(encoding="utf-8"))["1.1"] == ["server/db.py"]


def test_a_bold_plan_with_fences_and_a_read_tree():
    answer = "**TREE:**\n```\nproject/\n - routes/\n   - add_stock.py\n - inventory.db\n```\n\n**READ:**\n```\nproject/\n - routes/\n   - __init__.py\n```\n"
    folders, files, reads = dp.parse_plan(answer)
    assert files == ["project/routes/add_stock.py", "project/inventory.db"]
    assert reads == ["project/routes/__init__.py"]
