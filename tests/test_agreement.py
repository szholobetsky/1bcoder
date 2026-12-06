"""The plan's ontology (_bcoder_data/flows/_agreement.py): the facts the model writes, kept by
Python and shown in the next prompts. Python judges nothing."""
import importlib.util
import os

import pytest

_PATH = os.path.join(os.path.dirname(__file__), "..", "_bcoder_data", "flows", "_agreement.py")


@pytest.fixture()
def ag():
    spec = importlib.util.spec_from_file_location("_agreement_test", _PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.STATE.update(on=True, chars=4000, plan_dir=None, mode="separate", call=None)
    return mod


REPLY = """## 1. Items
Each item has a quantity.

## 2. Low stock
An item is low when its quantity reaches the minimum.

## 3. Agreement
- ITEMS :: HAS_COLUMN :: QUANTITY
- items :: has column :: min quantity
* `LOW_STOCK :: RULE :: QUANTITY <= MIN_QUANTITY`
"""


def test_split_takes_the_facts_out_and_keeps_the_text(ag):
    body, triples = ag.split(REPLY)
    assert "## 3. Agreement" not in body and "::" not in body
    assert "## 2. Low stock" in body
    assert triples == [("ITEMS", "HAS_COLUMN", "QUANTITY"),
                       ("ITEMS", "HAS_COLUMN", "MIN_QUANTITY"),
                       ("LOW_STOCK", "RULE", "QUANTITY <= MIN_QUANTITY")]


def test_the_file_stays_without_the_facts_the_ontology_has_them(ag, tmp_path):
    ag.STATE["mode"] = "inline"
    text = ag.record(str(tmp_path), "1", REPLY, quiet=True)
    assert "::" not in text and "AGREEMENT" not in text
    # the tree flows read children from "## N." headings: a "## 3. Agreement" is not one
    assert [l for l in text.splitlines() if l.startswith("## ")] == ["## 1. Items", "## 2. Low stock"]
    # which part gave which fact stays known
    assert ["LOW_STOCK", "RULE", "QUANTITY <= MIN_QUANTITY", ["1"]] in ag.load(str(tmp_path))


def test_code_lines_are_not_facts(ag):
    _body, triples = ag.split("use std::vector here\nfoo::bar::baz()\n")
    assert triples == []


def test_a_part_written_again_replaces_its_own_lines(ag, tmp_path):
    d = str(tmp_path)
    ag.STATE["mode"] = "inline"
    ag.record(d, "1.1", REPLY, quiet=True)
    ag.record(d, "1.2", "- ITEMS :: HAS_COLUMN :: QUANTITY\n", quiet=True)
    rows = ag.load(d)
    assert ["ITEMS", "HAS_COLUMN", "QUANTITY", ["1.1", "1.2"]] in rows
    ag.record(d, "1.1", "- ITEMS :: STORED_IN :: SQLITE\n", quiet=True)
    triples = {tuple(r[:3]) for r in ag.load(d)}
    assert ("ITEMS", "HAS_COLUMN", "QUANTITY") in triples and ("ITEMS", "STORED_IN", "SQLITE") in triples
    assert ("LOW_STOCK", "RULE", "QUANTITY <= MIN_QUANTITY") not in triples


def test_python_judges_nothing_differing_facts_both_stay(ag, tmp_path):
    d = str(tmp_path)
    ag.add(d, "2.1", [("LOW_STOCK", "RULE", "QUANTITY <= MIN")])
    ag.add(d, "2.2", [("LOW_STOCK", "RULE", "QUANTITY < MIN")])
    # the same fact in another case is one line with two ids
    ag.add(d, "2.3", [("LOW_STOCK", "RULE", "quantity <  min")])
    rows = ag.load(d)
    assert ["LOW_STOCK", "RULE", "QUANTITY <= MIN", ["2.1"]] in rows
    assert ["LOW_STOCK", "RULE", "QUANTITY < MIN", ["2.2", "2.3"]] in rows
    assert sorted(os.listdir(d)) == ["ontology.txt"]        # no checks file


def test_same_as_is_nothing_special(ag):
    assert "SAME_AS" not in ag._RULES and "SAME_AS" not in ag.INSTRUCTION
    assert not hasattr(ag, "checks")


def test_context_whole_then_neighbourhood(ag, tmp_path):
    d = str(tmp_path)
    ag.add(d, "1", [("ORDER", "HAS", "CLIENT"), ("CLIENT", "HAS_COLUMN", "NAME")])
    ag.add(d, "2", [("WAREHOUSE", "HAS_COLUMN", "ADDRESS_LINE_" + str(i)) for i in range(40)])
    whole = ag.context(d, "", 100000)
    assert "ORDER: HAS CLIENT" in whole and "WAREHOUSE:" in whole
    small = ag.context(d, "the order screen", 400)
    assert "ORDER: HAS CLIENT" in small
    assert "CLIENT: HAS_COLUMN NAME" in small          # a neighbour of ORDER
    assert "WAREHOUSE: HAS_COLUMN" not in small
    assert "Other agreed names: WAREHOUSE" in small


def test_configure_and_off(ag, tmp_path):
    class Chat:
        num_ctx = 4096
    rest = ag.configure("plan1 --agreement 1000 --yes", Chat())
    assert rest == "plan1 --yes" and ag.STATE["chars"] == 3500 and ag.STATE["on"]
    ag.configure("plan1", Chat())
    assert ag.STATE["chars"] == int(int(4096 * 0.3) * 3.5)
    rest = ag.configure("plan1 --noagreement", Chat())
    assert rest == "plan1" and not ag.STATE["on"]
    assert ag.block(str(tmp_path), "x") == ""
    assert ag.record(str(tmp_path), "1", REPLY) == REPLY


def test_dir_for(ag, tmp_path):
    p = os.path.join(str(tmp_path), ".1bcoder", "planMD", "plan2")
    assert ag.dir_for(p) == os.path.join(str(tmp_path), ".1bcoder", "agreement", "plan2")
    p = os.path.join(str(tmp_path), ".1bcoder", "spec", "plan2")
    assert ag.dir_for(p) == os.path.join(str(tmp_path), ".1bcoder", "agreement", "plan2")


def test_separate_mode_asks_one_extra_call_and_drops_echoes(ag, tmp_path):
    asked = []

    def call(system, user):
        asked.append(user)
        return ("- SUBJECT :: RELATION :: OBJECT\n- ENTITY_1 :: HAS :: FIELD_1\n"
                "- ITEMS :: HAS_COLUMN :: QUANTITY\n"
                "- It starts with pip install :: MANAGE :: things\n")
    ag.STATE.update(mode="separate", call=call)
    text = ag.record(str(tmp_path), "1", "## 1. Items\nEach item has a quantity.\n", quiet=True)
    assert len(asked) == 1 and "Each item has a quantity." in asked[0]
    assert text == "## 1. Items\nEach item has a quantity."
    assert [r[:3] for r in ag.load(str(tmp_path))] == [["ITEMS", "HAS_COLUMN", "QUANTITY"]]
    # the part's prompt only reads in this mode
    assert "AGREEMENT:" not in ag.block(str(tmp_path), "items")
    assert "ITEMS: HAS_COLUMN QUANTITY" in ag.block(str(tmp_path), "items")


def test_values_kept_as_written(ag, tmp_path):
    _b, t = ag.split("- STOCK_UPDATE :: ROUTE :: POST /stock/update\n"
                     "- LOW :: RULE :: `quantity < low_stock_threshold`\n"
                     "- ITEMS :: CODE :: models.StockItem\n- ITEMS :: HAS_COLUMN :: min quantity\n")
    assert t == [("STOCK_UPDATE", "ROUTE", "POST /stock/update"),
                 ("LOW", "RULE", "quantity < low_stock_threshold"),
                 ("ITEMS", "CODE", "models.StockItem"), ("ITEMS", "HAS_COLUMN", "MIN_QUANTITY")]
    # a column may be called NAME
    assert ag.split("- CLIENT :: HAS_COLUMN :: NAME\n")[1] == [("CLIENT", "HAS_COLUMN", "NAME")]


def test_the_fields_of_a_plans_form_are_not_facts(ag, tmp_path):
    d = str(tmp_path)
    ag.STATE["mode"] = "inline"
    body = ag.take(d, "tdd:1.1", "TESTABILITY: unit\n- TESTABILITY :: IS :: INTEGRATION\n"
                                 "- CASES :: IS :: TEST_X\n- X :: TARGETS :: Y\n"
                                 "- LOW_STOCK :: TESTED_BY :: test_low\n")
    assert "TESTABILITY: unit" in body
    assert [r[0] for r in ag.load(d)] == ["LOW_STOCK"]
