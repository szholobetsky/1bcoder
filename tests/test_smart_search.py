"""smart_search stages 1-3: every tool's own top, the neighbours, a card per file."""
import importlib.util
import os

_P = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows", "smart_search.py")
_spec = importlib.util.spec_from_file_location("smart_search_flow", _P)
ss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ss)


def _tree(root, files):
    for rel, text in files.items():
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)


def test_candidates_keep_a_single_tools_hit():
    got = ss.candidates({"simargl": ["a.py", "b.py"], "magura": ["c/__init__.py", "a.py"]}, k=10)
    assert got["c/__init__.py"] == [("magura", 1)]
    assert got["a.py"] == [("simargl", 1), ("magura", 2)]


def test_neighbours_package_siblings_and_same_name(tmp_path):
    root = str(tmp_path)
    _tree(root, {"rules/aliasing/__init__.py": "", "rules/aliasing/AL01.py": "", "rules/aliasing/AL06.py": "",
                 "test/cases/AL06.yml": "", "dialects/__init__.py": ""})
    for i in range(20):                      # a pile, not a family: no siblings from it
        _tree(root, {f"dialects/d{i}.py": ""})
    got = ss.neighbours(["rules/aliasing/__init__.py", "rules/aliasing/AL01.py", "dialects/d3.py"], root)
    assert got["rules/aliasing/AL06.py"].startswith("beside ")
    assert "dialects/d4.py" not in got and got["dialects/__init__.py"] == "the package of dialects/d3.py"
    assert "rules/aliasing/__init__.py" not in got     # a candidate itself is not its own neighbour


def test_same_name_elsewhere(tmp_path):
    root = str(tmp_path)
    _tree(root, {"src/rules/AL06.py": "x", "test/cases/AL06.yml": "y"})
    got = ss.neighbours(["src/rules/AL06.py"], root)
    assert got["test/cases/AL06.yml"] == "same name as src/rules/AL06.py"


def test_card_is_the_head_not_the_file(tmp_path):
    root = str(tmp_path)
    body = '"""Rule AL06."""\nimport os\nclass Rule_AL06:\n    """Enforce table alias lengths."""\n' + "x = 1\n" * 500
    _tree(root, {"AL06.py": body})
    c = ss.card("AL06.py", root, ["Rule_AL06", "_eval"])
    assert "Enforce table alias lengths" in c["head"] and "import os" not in c["head"]
    assert len(c["head"]) <= 301 and c["defines"] == ["Rule_AL06", "_eval"]
