"""deepagent_card_test — the cards of the tests, after deepagent_cards_code: for each spec's part of
each card, its test cases in plain words or pseudocode. Nothing is written as real tests and nothing
is run; the real tests come when the code is implemented.

Usage:
  /flow deepagent_card_test <plan> [--spec ID] [--max N] [--yes] [--redo] [--budget T]

  Same flags as deepagent_cards_code, and the agreement's.

Where (.1bcoder/cards/<plan>/):
  test/PAYMENT.md   the same shape as code/PAYMENT.md: under `## spec_1.1.1.1.md` the test cases of
                    what that spec adds to PAYMENT

The spec gains TEST_CARDS: before SOURCE:. Resumable: a spec with the section is skipped. A contract
is written first, and every call reads the contract and the ontology (_agreement.py). Python checks
nothing about the content.
"""
import os as _os
import re as _re


def _load(name: str, filename: str):
    import importlib.util as _iu
    here = _os.path.dirname(_os.path.abspath(__file__))
    spec = _iu.spec_from_file_location(name, _os.path.join(here, filename))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_cc = _load("_cards_code_ct", "deepagent_cards_code.py")
_sk, _ag = _cc._sk, _cc._ag
_TAG = "[deepagent_card_test]"


def run_test_spec(chat, plan: str, sid: str, k: int, n: int, yes: bool = False) -> str:
    """-> done | none | skipped | quit"""
    path = _sk._spec_file(plan, sid)
    raw = _sk._read(path)
    print(f"\n{_TAG} === tests of spec {sid} ({k}/{n}): {raw.splitlines()[0].lstrip('# ')[:80]} ===")
    names = [_os.path.basename(c)[:-3] for c in _cc._rows(raw, "CARDS") if c.endswith(".md")]
    if not names:
        print(f"{_TAG} no cards in the spec -- run /flow deepagent_cards_code {plan} first, or it has none")
        return "none"
    body = _cc.spec_for_model(raw)
    ans = _cc._show(chat, [f"  test/{c}.md" for c in names], yes)
    if ans == "q":
        return "quit"
    if ans == "s":
        return "skipped"
    written = []
    for name in names:
        part = _cc.section_of(_os.path.join(_cc.code_dir(plan), name + ".md"), sid)
        reply = _sk._ask(chat, _sk._prompt_text("card_tests"),
                         f"What spec {sid} adds to {name}:\n{part[:_sk._cap(3000, 0.3)]}\n\n"
                         f"The spec {sid}:\n{body[:_sk._cap(3500, 0.3)]}\n\n"
                         f"Write the test cases of this part of {name}." + _cc._agreed(plan, body, "card_tests"),
                         f"{sid} {name} tests")
        text = _cc._plain(reply)
        if not text or _re.match(r"^\W*NONE\b", text, _re.I):
            # nothing recorded: the next run asks again
            print(f"{_TAG}   {name}: no test cases -- {text or 'no answer'}"[:160])
            continue
        _cc.set_section(_os.path.join(_cc.test_dir(plan), name + ".md"), f"Tests of {name}",
                        f"The test cases of code/{name}.md, by spec.", sid, text)
        written.append((name, text))
        print(f"{_TAG}   test/{name}.md")
    if not written:
        return "skipped"
    _sk.write_section(path, "TEST_CARDS", [f"- test/{c}.md" for c, _t in written])
    if written:
        _ag.take(_sk._agdir(plan), f"card_tests:{sid}", "\n\n".join(t for _n, t in written), stage="card_tests")
    return "done"


def run(chat, args: str):
    """Test cards of the specs: the test cases of each spec's part of each card, in plain words."""
    _cc.run_flow(chat, args, "card_tests",
                 {"card_tests": ("TEST_CARDS", run_test_spec, "the tests are for")}, _TAG, __doc__)
