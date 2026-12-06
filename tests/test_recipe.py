"""A context's recipe: the session's commands AND questions as a script (/ctx save and
/proj save write it beside the context), and a script rebuilt from a saved context
(/script create ctx <name> --from <ctx>) — what the context does not tell is marked."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


def test_recipe_lines_keep_questions_and_commands():
    lines = chat.recipe_lines([
        "/ctx load linters",
        "what does a lint rule consist of?",
        "/read src/sqlfluff/rules/aliasing/AL06.py",
        "where is the default\nof max_alias_length?",          # a question of two lines
        "# not a comment",                                       # a script would skip it
        "/var set p = one\n  two",                               # a command of two lines
    ])
    assert lines == [
        "/ctx load linters",
        "what does a lint rule consist of?",
        "/read src/sqlfluff/rules/aliasing/AL06.py",
        "<<<", "where is the default", "of max_alias_length?", ">>>",
        "<<<", "# not a comment", ">>>",
        "/var set p = one \\", "  two",
    ]


def test_a_saved_context_gives_back_its_script():
    ctx = ("=== user ===\nwhat does a lint rule consist of?\n\n"
           "=== assistant ===\nA rule class, a registration…\n\n"
           "=== user ===\n[file: src/rules/AL06.py (120 lines)]\n```\nclass Rule_AL06: ...\n```\n\n"
           "=== user ===\n[ls: src/rules]\n```\nAL06.py\n```\n\n"
           "=== user ===\n[grep alias_length src]\nsrc/x.py:1: max_alias_length\n\n"
           "=== user ===\n[tool result: /read secret.py]\n...\n\n"
           "=== user ===\n[ask result]\nthe rules are registered in __init__.py\n\n"
           "=== user ===\nsrc/\n├── rules/\n└── core/\n\n"
           "=== user ===\n[proc:summary]\nok\n\n")
    lines = chat.recipe_from_ctx(ctx)
    body = [l for l in lines if not l.startswith("# rebuilt") and not l.startswith("# they left")]
    assert body == [
        "what does a lint rule consist of?",
        "/read src/rules/AL06.py",
        "/ls src/rules",
        "/grep alias_length src",
        "# here the agent 'ask' ran — its /agent line is not in the context",
        "# here a /tree was added (its arguments are not in the context)", "/tree",
        "# here the context had [proc:summary] — no command for it",
    ]
    assert not any("secret.py" in l for l in lines)                 # an agent's own command


def test_save_recipe_beside_the_context(tmp_path):
    c = object.__new__(chat.CoderCLI)
    c.model = "granite4.1:3b"
    c.cmd_history = ["what is a linter rule?", "/read a.py"]
    ctx = tmp_path / "k_granite.txt"
    ctx.write_text("=== user ===\nx\n", encoding="utf-8")
    c._save_recipe(str(ctx))
    text = (tmp_path / "k_granite.script.txt").read_text(encoding="utf-8")
    assert text.startswith("# recipe of k_granite.txt — granite4.1:3b")
    assert text.splitlines()[-2:] == ["what is a linter rule?", "/read a.py"]
