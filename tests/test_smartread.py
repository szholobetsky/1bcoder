"""/smartread: the lines of a file worth reading for a query, within N tokens, no LLM —
bm25, dp, tr and their votes; blocks of consecutive lines."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402
import smartread as sr  # noqa: E402

CFG = (["# a config"] + [f"[sqlfluff:rules:rule{i}]\noption_{i} = {i}" for i in range(60)]
       + ["[sqlfluff:rules:aliasing.length]", "min_alias_length = None", "max_alias_length = None"]
       + [f"[sqlfluff:rules:other{i}]\nvalue_{i} = x" for i in range(60)])
LINES = "\n".join(CFG).splitlines()


def test_a_small_file_is_read_whole():
    assert sr.select(["a", "b"], "anything", 100) == [0, 1]


def test_query_terms_split_identifiers():
    assert sr.query_terms("AL06 (aliasing.length) max_alias_length = None; the rule") == \
        ["al06", "aliasing", "length", "max", "alias", "none", "rule"]


def test_every_mode_stays_in_the_budget_and_bm25_finds_the_section():
    q = "the default max_alias_length of aliasing.length"
    for mode in sr.MODES:
        chosen = sr.select(LINES, q, 40, mode)
        assert sum(sr.tokens(LINES[i]) for i in chosen) <= 40, mode
    want = {LINES.index("max_alias_length = None"), LINES.index("[sqlfluff:rules:aliasing.length]")}
    for mode in ("votes", "bm25", "dp", "block"):
        assert want <= set(sr.select(LINES, q, 40, mode)), mode


def test_a_block_is_consecutive():
    chosen = sr.select(LINES, "aliasing length alias", 30, "block")
    assert chosen == list(range(chosen[0], chosen[-1] + 1))


def test_render_marks_the_gaps():
    text = sr.render("c.cfg", LINES, [5, 6, 50], 40, "votes")
    assert text.splitlines()[0] == f"[smartread: c.cfg — 3 of {len(LINES)} lines, ~40 tokens, votes]"
    assert "     … lines 1-5 left out" in text and "    6| " in text and "     … lines 8-50 left out" in text


def test_the_command_puts_the_cut_into_context(tmp_path, monkeypatch):
    monkeypatch.setattr(chat, "WORKDIR", str(tmp_path))
    (tmp_path / "c.cfg").write_text("\n".join(LINES), encoding="utf-8")
    c = object.__new__(chat.CoderCLI)
    c.messages, c._capturing, c._in_agent = [], False, False
    c._stats = {"files_read": 0}
    (tmp_path / "small.yml").write_text("a: 1\nb: 2\n", encoding="utf-8")
    c._cmd_smartread("/smartread small.yml c.cfg missing.txt 40 bm25 -- max_alias_length")
    assert len(c.messages) == 1                                  # all files in one block
    text = c.messages[0]["content"].splitlines()
    assert text[0] == "[smartread: 2 file(s), ~40 tokens each, bm25]"
    assert text[1:4] == ["small.yml (whole, 2 lines)", "  1| a: 1", "  2| b: 2"]   # the order given
    assert text[4] == f"c.cfg ({len(LINES)} lines)"
    nums = [int(l.split("|")[0]) for l in text[5:]]
    assert nums == sorted(nums) and all(l.startswith("  ") for l in text[5:])     # the file's order
    assert any("max_alias_length = None" in l for l in text[5:])
