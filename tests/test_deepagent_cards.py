"""deepagent_cards_code, deepagent_card_test: technical cards and test cards in files that follow the specs; the spec lists
them; resumable; Python checks nothing about their content. No Ollama: _stream_chat is faked."""
import importlib.util
import os

import pytest

_F = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "flows")
_spec = importlib.util.spec_from_file_location("deepagent_cards_code", os.path.join(_F, "deepagent_cards_code.py"))
dc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dc)
_spec = importlib.util.spec_from_file_location("deepagent_card_test", os.path.join(_F, "deepagent_card_test.py"))
ct = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ct)


class _Chat:
    """Answers by the system prompt: which step asks."""

    def __init__(self, plans):
        self.plans, self.calls = plans, []

    def _stream_chat(self, msgs):
        system, user = msgs[0]["content"], msgs[-1]["content"]
        self.calls.append((system, user))
        if system.startswith("You write the technical cards"):
            sid = user.split("The spec ", 1)[1].split(":", 1)[0]
            return self.plans[sid]
        if system.startswith("You write the test cases"):
            return "test it_works\n  GIVEN a\n  WHEN b\n  THEN c"
        if system.startswith("You write down the facts"):
            return "- PAYMENT :: HAS :: AMOUNT"
        return "A short description of the work."       # a contract


def _specs(root, *ids):
    d = root / ".1bcoder" / "spec" / "p"
    d.mkdir(parents=True)
    for s in ids:
        (d / f"spec_{s}.md").write_text(f"# P-{s}: title {s}\n\nWHAT: something\n\nSOURCE: [src: x]\n", encoding="utf-8")


def _read(root, *parts):
    return (root.joinpath(".1bcoder", *parts)).read_text(encoding="utf-8")


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _specs(tmp_path, "1.1", "2.1")
    return tmp_path


def _card(name, sid, head=""):
    return f"CARD: {name}\n{head}ADDS:\nmethod do_{sid.replace('.', '_')}\nLOGIC: does it\n"


HEAD = "FILE: a/payment.py\nNAME: Payment\n"
PLANS = {"1.1": _card("PAYMENT", "1.1", HEAD) + "\n" + _card("Customer table.md", "1.1", "FILE: a/c.py\n"),
         "2.1": _card("payment", "2.1")}


def test_cards_follow_the_specs(project):
    chat = _Chat(PLANS)
    dc.run(chat, "p --yes")
    pay = _read(project, "cards", "p", "code", "PAYMENT.md")
    assert pay.startswith("# PAYMENT\n\nFILE: a/payment.py\nNAME: Payment\n")
    assert "## spec_1.1.md\nmethod do_1_1\nLOGIC: does it\n" in pay
    assert "## spec_2.1.md\nmethod do_2_1\n" in pay          # the same card: named in another case
    assert pay.count("FILE:") == 1                           # the head is written once
    assert os.path.isfile(project / ".1bcoder" / "cards" / "p" / "code" / "CUSTOMER_TABLE.md")
    spec = _read(project, "spec", "p", "spec_1.1.md")
    assert "CARDS:\n- code/PAYMENT.md\n- code/CUSTOMER_TABLE.md\n" in spec
    assert spec.rstrip().endswith("SOURCE: [src: x]")        # alkonost reads it as the last line
    the_map = _read(project, "cards", "p", "_map.md")
    assert "spec_1.1.md: code/CUSTOMER_TABLE.md, code/PAYMENT.md" in the_map and "spec_2.1.md: code/PAYMENT.md" in the_map


def test_a_spec_is_one_call(project):
    """All its cards at once: one thought of the model, not three cut apart."""
    chat = _Chat(PLANS)
    dc.run(chat, "p --yes --noagreement")
    writes = [s for s, _u in chat.calls]
    assert len(writes) == 2 and all(s.startswith("You write the technical cards") for s in writes)


def test_a_spec_reads_the_cards_so_far(project):
    chat = _Chat(PLANS)
    dc.run(chat, "p --yes")
    asked = [u for s, u in chat.calls if s.startswith("You write the technical cards")]
    assert "(none yet)" in asked[0]
    assert "- PAYMENT: FILE: a/payment.py" in asked[1]


def test_any_content_stands(project):
    """Python judges nothing: a card about a static site, in any language, in any form."""
    dc.run(_Chat({"1.1": "CARD: ПТАХИ\nСторінка про птахів: заголовок, опис, дата.", "2.1": "CARD: ПТАХИ\nще"}), "p --yes")
    assert "Сторінка про птахів" in _read(project, "cards", "p", "code", "ПТАХИ.md")


def test_parse_cards():
    got = dc.parse_cards("Here they are:\n**CARD:** A\nFILE: x\nADDS:\nm1\n\nCARD: B | a thing\nm2\nCARD: a\nADDS:\nm3\n")
    assert got == [("A", "FILE: x", "m1\n\nm3"), ("B", "", "m2")]
    assert dc.parse_cards("NONE: nothing to do") == []
    assert dc.parse_cards("Here is my answer: some work") == []


@pytest.mark.parametrize("reply", ["I think this one is about adding stock.", "NONE: it is done already"])
def test_nothing_to_do_is_not_an_answer(project, capsys, reply):
    dc.run(_Chat({"1.1": reply, "2.1": "CARD: PAYMENT\nx"}), "p --yes --max 1")
    assert "no card in the reply" in capsys.readouterr().out
    assert "CARDS:" not in _read(project, "spec", "p", "spec_1.1.md")     # the next run asks again


def test_resumable_and_redo_replaces_only_its_section(project):
    chat = _Chat(PLANS)
    dc.run(chat, "p --yes --max 1")
    assert "CARDS:" not in _read(project, "spec", "p", "spec_2.1.md")
    n = len(chat.calls)
    dc.run(chat, "p --yes")
    assert "CARDS:" in _read(project, "spec", "p", "spec_2.1.md")
    assert not [u for s, u in chat.calls[n:] if "The spec 1.1" in u and s.startswith("You write the technical")]
    before = _read(project, "cards", "p", "code", "PAYMENT.md")
    dc.run(_Chat({"1.1": "CARD: PAYMENT\nADDS:\nmethod other\nLOGIC: new"}), "p --yes --redo --spec 1.1")
    after = _read(project, "cards", "p", "code", "PAYMENT.md")
    assert "method do_1_1" not in after and "method other" in after
    assert "method do_2_1" in after and before.index("## spec_1.1.md") == after.index("## spec_1.1.md")


def test_test_cards_follow_the_cards(project):
    chat = _Chat(PLANS)
    dc.run(chat, "p --yes")
    ct.run(chat, "p --yes")
    tests = _read(project, "cards", "p", "test", "PAYMENT.md")
    assert tests.startswith("# Tests of PAYMENT")
    assert "## spec_1.1.md\ntest it_works\n" in tests and "## spec_2.1.md\n" in tests
    assert "TEST_CARDS:\n- test/PAYMENT.md\n- test/CUSTOMER_TABLE.md\n" in _read(project, "spec", "p", "spec_1.1.md")
    asked = [u for s, u in chat.calls if s.startswith("You write the test cases")]
    assert "method do_1_1" in asked[0] and "method do_2_1" not in asked[0]     # only this spec's part
    # code and test side by side, the map above them
    assert sorted(os.listdir(project / ".1bcoder" / "cards" / "p")) == ["_map.md", "code", "test"]


def test_tests_before_cards_say_so(project, capsys):
    ct.run(_Chat(PLANS), "p --yes")
    assert "no cards in the spec" in capsys.readouterr().out


def test_the_contract_is_written_and_read(project):
    chat = _Chat(PLANS)
    # the scripted replies include the extra facts call: mode separate (inline is the default)
    dc.run(chat, "p --yes --max 1 --agreement-mode separate")
    d = project / ".1bcoder" / "agreement" / "p"
    assert (d / "contract_cards.md").read_text(encoding="utf-8").startswith("A short description")
    plans = [u for s, u in chat.calls if s.startswith("You write the technical cards")]
    assert "A short description of the work." in plans[0]
    assert "PAYMENT :: HAS :: AMOUNT" in (d / "ontology.txt").read_text(encoding="utf-8")


def test_nocontract_noagreement(project):
    chat = _Chat(PLANS)
    dc.run(chat, "p --yes --noagreement")
    assert not (project / ".1bcoder" / "agreement").exists()
    assert (project / ".1bcoder" / "cards" / "p" / "code" / "PAYMENT.md").is_file()


def test_card_name_is_safe():
    assert dc.card_name("../../etc/passwd") == "ETC_PASSWD"
    assert dc.card_name(" stock items.md ") == "STOCK_ITEMS"
    assert dc.card_name("`Сторінка`") == "СТОРІНКА"


def test_a_test_card_saying_none_is_not_recorded(project):
    class Refuses(_Chat):
        def _stream_chat(self, msgs):
            if msgs[0]["content"].startswith("You write the test cases"):
                return "NONE: nothing to test"
            return super()._stream_chat(msgs)
    chat = Refuses(PLANS)
    dc.run(chat, "p --yes")
    ct.run(chat, "p --yes")
    assert "TEST_CARDS:" not in _read(project, "spec", "p", "spec_1.1.md")
