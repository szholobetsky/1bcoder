"""/? : word search (BM25) over HELP_TEXT and the help of flows, procs, agents,
scripts — help_search.py helpers and chat.py's /? command."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402
import help_search as hs  # noqa: E402


HELP = """\
Commands

/read <file>
    Read a file into the context.

/patch <file>
    Replace a block of code: search/replace.

/? <words>
    Search the help.
    e.g.  /? read file patch
"""


def _base(tmp_path):
    base = tmp_path / "data"
    (base / "flows").mkdir(parents=True)
    (base / "flows" / "scan.py").write_text(
        '"""scan — shorten a large file into a summary."""\n', encoding="utf-8")
    (base / "scripts").mkdir()
    (base / "scripts" / "Split.txt").write_text(
        "# split a big task into small tasks\n# Usage: /script apply Split.txt\n/read x\n", encoding="utf-8")
    return str(base)


def test_collect_reads_help_paragraphs_flows_and_scripts(tmp_path):
    arts = hs.collect(HELP, [_base(tmp_path)])
    kinds = {(a["kind"], a["name"]) for a in arts}
    assert ("help", "/read") in kinds and ("help", "/patch") in kinds
    assert ("flow", "scan") in kinds and ("script", "Split") in kinds
    assert ("help", "/?") not in kinds                     # its examples would match every query


def test_first_copy_of_a_name_wins(tmp_path):
    proj = tmp_path / "proj" / "flows"
    proj.mkdir(parents=True)
    (proj / "scan.py").write_text('"""scan — the project copy."""\n', encoding="utf-8")
    arts = hs.collect("", [str(tmp_path / "proj"), _base(tmp_path)])
    scans = [a for a in arts if a["name"] == "scan"]
    assert len(scans) == 1 and "project copy" in scans[0]["text"]


def test_search_ranks_by_words(tmp_path):
    arts = hs.collect(HELP, [_base(tmp_path)])
    assert hs.search(arts, "shorten large file")[0]["name"] == "scan"
    assert hs.search(arts, "how to split tasks")[0]["name"] == "Split"
    assert hs.search(arts, "the a of") == []


@pytest.fixture
def cli(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "HELP_TEXT", HELP)
    base = _base(tmp_path)
    monkeypatch.setattr(chat, "BCODER_DIR", base)
    monkeypatch.setattr(chat, "HOME_BCODER_DIR", str(tmp_path / "none1"))
    monkeypatch.setattr(chat, "INSTALL_BCODER_DIR", str(tmp_path / "none2"))
    c = object.__new__(chat.CoderCLI)
    c.messages = []
    c._last_output = ""
    c._in_agent = False
    return c


def _keys(monkeypatch, *answers):
    it = iter(answers)
    monkeypatch.setattr(chat, "_input", lambda *a, **k: next(it))


def test_qhelp_ctx_adds_only_the_picked_articles(cli, capsys, monkeypatch):
    _keys(monkeypatch, "1")
    cli._cmd_qhelp("/? search replace code ctx")
    assert "/patch" in capsys.readouterr().out
    assert len(cli.messages) == 1 and "search/replace" in cli.messages[0]["content"]


def test_qhelp_picks_several_by_space_and_comma(cli, monkeypatch):
    _keys(monkeypatch, "1 2,1")                              # 1 twice: taken once
    cli._cmd_qhelp("/? file ctx")
    text = cli.messages[0]["content"]
    assert len(cli._qhelp_last) >= 2
    for a in cli._qhelp_last[:2]:
        assert a["text"] in text
    assert text.count(cli._qhelp_last[0]["text"]) == 1


def test_qhelp_enter_opens_nothing(cli, capsys, monkeypatch):
    _keys(monkeypatch, "")
    cli._cmd_qhelp("/? file ctx")
    assert cli.messages == []


def test_qhelp_numbers_reopen_the_last_search(cli, capsys, monkeypatch):
    _keys(monkeypatch, "")
    cli._cmd_qhelp("/? file")
    capsys.readouterr()
    cli._cmd_qhelp("/? 1 ctx")
    assert len(cli.messages) == 1
    cli._cmd_qhelp("/? 99")
    assert "no article 99" in capsys.readouterr().out


def test_qhelp_without_keyboard_takes_the_top(cli, monkeypatch):
    def no_keyboard(*a, **k):
        raise AssertionError("asked the keyboard")
    monkeypatch.setattr(chat, "_input", no_keyboard)
    cli._script_auto = True
    cli._cmd_qhelp("/? file ctx")
    assert len(cli.messages) == 1


def test_an_article_the_query_names_comes_first(tmp_path):
    base = tmp_path / "d"
    (base / "flows").mkdir(parents=True)
    (base / "flows" / "glossary.py").write_text(
        '"""glossary — LLM-wiki knowledge base builder.\n\n' + "Builds articles from sources. " * 40 + '"""\n',
        encoding="utf-8")
    (base / "rubrics").mkdir()
    (base / "rubrics" / "fact.yaml").write_text('description: "Glossary: is the fact new"\n', encoding="utf-8")
    (base / "scripts").mkdir()
    (base / "scripts" / "s.txt").write_text("# POS:16\n# run the glossary twice\n/flow x\n", encoding="utf-8")
    arts = hs.collect("", [str(base)])
    assert hs.search(arts, "how to create glossary?")[0]["name"] == "glossary"
    assert [a["title"] for a in arts if a["name"] == "s"] == ["run the glossary twice"]


def test_search_code_cleans_the_words_and_calls_simargl_without_a_shell(monkeypatch, tmp_path):
    """/search_code = simargl triangulate on this folder; quotes and -flags a model adds are
    dropped, the words go as one argument (an alias put them into a shell line and broke it)."""
    import shutil
    import subprocess
    q = chat.CoderCLI._search_code_query
    assert q(' "dbt templater settings identifier length"') == "dbt templater settings identifier length"
    assert q(' "templater" -c --ext=".dbt"') == "templater"
    calls = []

    class R:
        stdout, stderr, returncode = "Files for the task — svitovyd (1 of 3 tools, fused):\n  1. a.py", "", 0

    (tmp_path / ".gamayun").mkdir()                                  # an index here: triangulate
    monkeypatch.setattr(chat, "WORKDIR", str(tmp_path))
    monkeypatch.setattr(shutil, "which", lambda name: name)           # magura installed: it answers
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: calls.append(args) or R())
    c = object.__new__(chat.CoderCLI)
    c.messages, c._last_output, c._in_agent = [], "", True
    c._cmd_search_code('/search_code "dbt templater" -c')
    assert calls == [["magura", "triangulate", "dbt templater"]]
    assert "1. a.py" in c._last_output and c.messages == []        # an agent takes it from the output
    for tools in (chat.DEFAULT_AGENT_TOOLS_ASK, chat.DEFAULT_AGENT_TOOLS_ADVANCED):
        assert "search_code" in tools and not any(t.startswith("map") for t in tools)
    assert chat.get_help_list(["search_code"]).startswith("/search_code <task text>")


def test_agents_see_no_find_and_a_flagless_grep(monkeypatch):
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "aliases.txt")
    monkeypatch.setattr(chat, "GLOBAL_ALIASES_FILE", path)
    monkeypatch.setattr(chat, "ALIASES_FILE", path + ".none")
    c = object.__new__(chat.CoderCLI)
    c._aliases = c._load_aliases()
    assert c._expand_alias("/find_file config") == "/find config -f -i"
    for tools in (chat.DEFAULT_AGENT_TOOLS, chat.DEFAULT_AGENT_TOOLS_ASK, chat.DEFAULT_AGENT_TOOLS_ADVANCED):
        assert "find" not in tools and "find_file" in tools
    shown = chat.get_help_list(["grep", "find_file", "search_code"])
    assert "/grep <pattern> [path ...]" in shown and "-c" not in shown
    assert "/find_file <part of a name>" in shown
    agents = os.path.join(os.path.dirname(path), "agents")
    for fn in os.listdir(agents):
        cfg = c._load_agent_def(os.path.join(agents, fn))
        assert "find" not in (cfg["tools"] or []), fn
        assert "/find " not in cfg["system"] and "/map " not in cfg["system"], fn


def test_search_code_falls_back_to_the_own_map(monkeypatch, tmp_path):
    """No simargl / gamayun / svitovyd index here: the code map is built once and searched
    word → identifier → file, as svitovyd does (map_query.files_for_text)."""
    import shutil
    (tmp_path / "billing").mkdir()
    (tmp_path / "billing" / "repo.py").write_text(
        "class InvoiceRepository:\n    def find_overdue_invoices(self):\n        pass\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("def main():\n    pass\n", encoding="utf-8")
    monkeypatch.setattr(chat, "WORKDIR", str(tmp_path))
    monkeypatch.setattr(chat, "BCODER_DIR", str(tmp_path / ".1bcoder"))
    monkeypatch.setattr(shutil, "which", lambda name: None)          # no simargl
    c = object.__new__(chat.CoderCLI)
    c.messages, c._last_output, c._in_agent = [], "", True
    c._cmd_search_code('/search_code "list overdue invoices" -c')
    assert (tmp_path / ".1bcoder" / "map.txt").is_file()
    assert "code map" in c._last_output
    assert "1. billing/repo.py" in c._last_output and "find_overdue_invoices" in c._last_output
    assert "app.py" not in c._last_output
