"""/flow boyan: the model picks among boyan's words, boyan details them, a dead end goes back."""
import importlib.util
import os

_P = os.path.join(os.path.dirname(__file__), "..", "_bcoder_data", "flows", "boyan.py")
_spec = importlib.util.spec_from_file_location("_flow_boyan", _P)
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)


class Chat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []
        self.messages = []

    def _sep(self, t):
        pass

    def _stream_chat(self, msgs):
        self.prompts.append(msgs[-1]["content"])
        return self.replies.pop(0)


def test_pick_reads_only_the_words_shown():
    allowed = ["symbolsegment", "string", "postgres", "table_alias"]
    assert F._pick(Chat(["string, postgres and nonsense"]), "", allowed) == ["string", "postgres"]
    assert F._pick(Chat(["symbol segment"]), "", allowed) == ["symbolsegment"]        # a joined word split
    assert F._pick(Chat(["table alias"]), "", allowed) == ["table_alias"]
    assert F._pick(Chat(["<think>postgres?</think>DONE"]), "", allowed) == "DONE"
    assert F._pick(Chat(["no idea"]), "", allowed) == []
    assert F._pick(Chat(["a b c d"]), "", list("abcd")) == ["a", "b", "c"]            # at most three


def test_flow_goes_back_from_a_dead_end_and_stops_on_done(monkeypatch):
    calls = []
    answers = {
        ("terms",): "TERMS: alias length table",
        ("detail", "table"): "UNKNOWN: table\nFILES: none",
        ("detail", "alias", "length"): "FILES (2):\n  src/rules/AL06.py\n  test/AL06.yml\nWORDS: max_alias_length\n"
                                       "GAP: test/<alias_names>.yml  (like: AL05)  - no such file yet; the task may create it",
    }

    def fake(args, project):
        args = args[:args.index("--query")] if "--query" in args else args
        calls.append(args)
        key = ("terms",) if args[0] == "terms" else tuple(args)
        return answers[key], ""
    monkeypatch.setattr(F, "_boyan", fake)
    chat = Chat(["table", "alias length", "DONE"])
    r = F.boyan_flow(chat, "long alias names should warn")
    assert calls[1] == ["detail", "table"] and calls[2] == ["detail", "alias", "length"]
    assert "table" not in chat.prompts[1].split("Words of this project")[1]          # the dead end is not offered again
    assert r["path"] == [["alias", "length"]] and r["confirmed"]
    assert r["files"] == ["src/rules/AL06.py", "test/AL06.yml"] and r["words"] == ["max_alias_length"]
    text = F._format("long alias names should warn", r)
    assert "confirmed these files" in text and "src/rules/AL06.py" in text
    assert r["gap"] and "GAP: test/<alias_names>.yml" in text


def test_flow_keeps_what_it_reached_when_nothing_is_confirmed(monkeypatch):
    answers = {"terms": "TERMS: postgis string",
               "detail postgis": "FILES (1):\n  test/postgis.sql\nWORDS: st_point",
               "detail string": "FILES (1):\n  src/string.py\nWORDS: quote"}
    monkeypatch.setattr(F, "_boyan", lambda args, project: (answers[" ".join(args[:args.index("--query")]) if args[0] == "detail" else "terms"], ""))
    r = F.boyan_flow(Chat(["postgis", "NONE", "string", "NONE"]), "degree symbol in angles")
    assert not r["confirmed"]
    reached = [fs for _, fs in r["seen"]] + [r["files"]]
    assert ["test/postgis.sql"] in reached and ["src/string.py"] in reached
