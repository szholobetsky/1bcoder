"""deepagent_cards_code — technical cards instead of stub files: what will be built, in plain
words and pseudocode, for any language, before any file of the project exists. A person can
read them; a model reads them when it implements. Nothing is compiled or run.

Usage:
  /flow deepagent_cards_code <plan> [--spec ID] [--max N] [--yes] [--redo] [--budget T]

  --spec ID     one spec            --redo    write a spec's sections again
  --max N       at most N specs     --yes     do not stop to show a spec's cards
  --budget T    a prompt in about T tokens (a model slow past ~3k tokens)
  The agreement's flags too: --agreement N, --noagreement, --nocontract, --contract FILE.

Where (.1bcoder/cards/<plan>/):
  code/PAYMENT.md   a card: its head (what it is, common notes), then what each spec adds:
                      # PAYMENT
                      <what it is>

                      ## spec_1.1.1.1.md
                      method create_payment ...
                      LOGIC: ...
  test/PAYMENT.md   its test cases (/flow deepagent_card_test)
  _map.md           spec -> its cards, rebuilt after every spec

The spec gains CARDS: before SOURCE:, the list of its cards. Resumable: a spec with the section
is skipped. A contract is written first, and every call reads the contract and the ontology
(_agreement.py). Python checks nothing about the cards' content. The test cards come next:
/flow deepagent_card_test.
"""
import os as _os
import re as _re
import sys as _sys


def _load(name: str, filename: str):
    import importlib.util as _iu
    here = _os.path.dirname(_os.path.abspath(__file__))
    spec = _iu.spec_from_file_location(name, _os.path.join(here, filename))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_sk = _load("_skeleton_cards_code", "deepagent_skeleton.py")
_ag = _sk._ag
_TAG = "[deepagent_cards_code]"
_SECTION = _re.compile(r"^## spec_[0-9.]+\.md\s*$", _re.M)


def cards_dir(plan: str) -> str:
    return _os.path.join(_os.getcwd(), ".1bcoder", "cards", plan)


def code_dir(plan: str) -> str:
    return _os.path.join(cards_dir(plan), "code")


def test_dir(plan: str) -> str:
    return _os.path.join(cards_dir(plan), "test")


def card_name(raw: str) -> str:
    """The name from a model's line, safe as a file name: letters of any alphabet, digits, _."""
    name = _re.sub(r"\.md$", "", raw.strip().strip("`*\"' "), flags=_re.I)
    name = _re.sub(r"[^\w]+", "_", name, flags=_re.U).strip("_")
    return name.upper()


def existing(folder: str) -> list:
    if not _os.path.isdir(folder):
        return []
    return sorted(n[:-3] for n in _os.listdir(folder)
                  if n.endswith(".md") and not n.startswith("_"))


def parse_cards(reply: str) -> list:
    """[(name, head, what it adds)] from one answer: a block per CARD: line, the head above its
    ADDS: line, the spec's part under it. A block with no ADDS: is all the spec's part.
    "Nothing to do" is not an answer: give a model that way out and it takes it."""
    cards, cur = [], None
    for line in (reply or "").splitlines():
        m = _re.match(r"^\W*CARD\W*?:\W*(.+)$", line.strip(), _re.I)
        if m:
            cur = {"name": card_name(m.group(1).split("|")[0]), "head": [], "adds": [], "in_adds": False}
            cards.append(cur)
        elif cur is not None:
            if not cur["in_adds"] and _re.match(r"^\W*ADDS\W*$", line.strip(), _re.I):
                cur["in_adds"] = True
            else:
                (cur["adds"] if cur["in_adds"] else cur["head"]).append(line)
    out, seen = [], {}
    for c in cards:
        head, adds = "\n".join(c["head"]).strip(), "\n".join(c["adds"]).strip()
        if not c["in_adds"]:
            head, adds = "", head
        if not c["name"]:
            continue
        if c["name"] in seen:                      # one card named twice: its parts together
            k = seen[c["name"]]
            out[k] = (c["name"], out[k][1] or head, (out[k][2] + "\n\n" + adds).strip())
        elif adds or head:
            seen[c["name"]] = len(out)
            out.append((c["name"], head, adds))
    return out


def _plain(reply: str) -> str:
    """The reply without a fence around all of it and without a repeated section heading."""
    text = (reply or "").strip()
    m = _re.fullmatch(r"```[^\n]*\n(.*?)\n?```", text, _re.S)
    if m:
        text = m.group(1).strip()
    return _SECTION.sub("", text).strip()


def set_section(path: str, title: str, head: str, sid: str, text: str):
    """Put or replace `## spec_<sid>.md` in a card; the sections stay in the order written."""
    heading = f"## spec_{sid}.md"
    if _os.path.isfile(path):
        raw = _sk._read(path)
    else:
        raw = f"# {title}\n\n{head.strip()}\n"
    marks = list(_SECTION.finditer(raw))
    block = f"{heading}\n{text.strip()}\n"
    for i, m in enumerate(marks):
        if m.group(0).strip() == heading:
            end = marks[i + 1].start() if i + 1 < len(marks) else len(raw)
            raw = raw[:m.start()] + block + ("\n" if i + 1 < len(marks) else "") + raw[end:]
            break
    else:
        raw = raw.rstrip("\n") + "\n\n" + block
    _os.makedirs(_os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(raw)


def section_of(path: str, sid: str) -> str:
    if not _os.path.isfile(path):
        return ""
    raw = _sk._read(path)
    marks = list(_SECTION.finditer(raw))
    for i, m in enumerate(marks):
        if m.group(0).strip() == f"## spec_{sid}.md":
            end = marks[i + 1].start() if i + 1 < len(marks) else len(raw)
            return raw[m.end():end].strip()
    return ""


def write_map(plan: str):
    """spec -> its cards, from the cards themselves."""
    specs = {}
    for name in existing(code_dir(plan)):
        for m in _SECTION.finditer(_sk._read(_os.path.join(code_dir(plan), name + ".md"))):
            specs.setdefault(m.group(0).strip()[3:], []).append(f"code/{name}.md")
    if not specs:
        return
    key = lambda s: tuple(int(p) for p in s[5:-3].split(".") if p)
    with open(_os.path.join(cards_dir(plan), "_map.md"), "w", encoding="utf-8") as f:
        f.write("# spec -> cards\n\n")
        for s in sorted(specs, key=key):
            f.write(f"{s}: {', '.join(specs[s])}\n")


def _rows(raw: str, name: str) -> list:
    out, inside = [], False
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith(name + ":"):
            inside = True
            continue
        if inside and (s.startswith("SOURCE:") or _sk._SECTION_RE.match(s)):
            break
        if inside and s.startswith("- "):
            out.append(s[2:].strip())
    return out


def spec_for_model(raw: str) -> str:
    text = _sk.spec_text(raw)
    for name in ("CARDS", "TEST_CARDS", "TDD_TESTS"):
        text = _sk._drop_section(text, name)
    return text.strip()


def _agreed(plan: str, focus: str, stage: str, share: float = 0.25) -> str:
    text = _ag.context(_sk._agdir(plan), focus[:800],
                       _sk._cap(_ag.STATE["chars"] or 4000, share), stage)
    return "\n\n" + text if text else ""


def _stage_task(plan: str, ids: list, what: str) -> str:
    head = _ag.task_with_levels(_os.path.join(_os.getcwd(), ".1bcoder", "planMD", plan))
    titles = [(_sk._read(_sk._spec_file(plan, s)).splitlines() or [s])[0].lstrip("#").strip() for s in ids]
    return (f"{head}\n\nThe specs {what}:\n" + "\n".join(f"- {t}" for t in titles))[:len(head) + 3000]


def _show(chat, lines: list, yes: bool) -> str:
    print("\n".join(lines))
    if yes or not _sys.stdin.isatty():
        return ""
    return _sk._input(chat, "[Enter] write  [s] skip spec  [q] quit: ").lower()[:1]


# ── the cards ────────────────────────────────────────────────────────────────

def run_card_spec(chat, plan: str, sid: str, k: int, n: int, yes: bool = False) -> str:
    """One call: all the cards of this spec, whole. -> done | skipped | quit"""
    path = _sk._spec_file(plan, sid)
    raw = _sk._read(path)
    print(f"\n{_TAG} === spec {sid} ({k}/{n}): {raw.splitlines()[0].lstrip('# ')[:90]} ===")
    body = spec_for_model(raw)
    have = existing(code_dir(plan))
    listed = "\n".join(f"- {c}: {_head_line(plan, c)}" for c in have) or "(none yet)"
    reply = _sk._ask(chat, _sk._prompt_text("card_write"),
                     f"The cards so far:\n{listed}\n\nThe spec {sid}:\n{body[:_sk._cap(5000, 0.4)]}"
                     + _agreed(plan, body, "cards"), f"{sid} cards")
    if not reply:
        return "skipped"
    cards = parse_cards(reply)
    if not cards:
        # nothing recorded: the next run asks again
        print(f"{_TAG} no card in the reply -- spec skipped: {reply[:120]!r}")
        return "skipped"
    by_lower = {c.lower(): c for c in have}
    cards = [(by_lower.get(c.lower(), c), h, a) for c, h, a in cards]
    ans = _show(chat, [f"  code/{c}.md{'' if c in have else '  [new]'}" for c, _h, _a in cards], yes)
    if ans == "q":
        return "quit"
    if ans == "s":
        return "skipped"
    for name, head, adds in cards:
        set_section(_os.path.join(code_dir(plan), name + ".md"), name, _plain(head), sid, _plain(adds))
        print(f"{_TAG}   code/{name}.md")
    _ag.take(_sk._agdir(plan), f"cards:{sid}", "\n\n".join(a for _n, _h, a in cards), stage="cards")
    _sk.write_section(path, "CARDS", [f"- code/{n}.md" for n, _h, _a in cards])
    write_map(plan)
    return "done"


def _head_line(plan: str, name: str) -> str:
    raw = _sk._read(_os.path.join(code_dir(plan), name + ".md"))
    for line in raw.splitlines()[1:]:
        if line.strip():
            return "" if _SECTION.match(line) else line.strip()[:120]
    return ""


# ── the run ──────────────────────────────────────────────────────────────────

def run_all(chat, plan: str, stage: str, stages: dict, tag: str, only: str = "", max_specs: int = 0,
            redo: bool = False, yes: bool = False):
    ids = _sk.list_specs(plan)
    if not ids:
        print(f"{tag} no specs in {_os.path.relpath(_sk._spec_dir(plan))} -- run "
              f"/flow deepagent_spec {plan} first")
        return
    if only:
        if only not in ids:
            print(f"{tag} no spec_{only}.md")
            return
        ids = [only]
    section, step, what = stages[stage]
    ordered = _sk.order_specs(plan, ids)
    todo = [s for s in ordered if redo or not _sk.has_section(_sk._spec_file(plan, s), section)]
    print(f"{tag} plan {plan}: {len(ordered)} spec(s), {len(todo)} to do; {_os.path.relpath(cards_dir(plan))}")
    if todo:
        _ag.ensure_contract(_sk._agdir(plan), _stage_task(plan, ordered, what), stage)
    count, done = 0, {}
    for k, sid in enumerate(todo, 1):
        if max_specs and count >= max_specs:
            print(f"{tag} --max {max_specs} reached")
            break
        try:
            status = step(chat, plan, sid, k, len(todo), yes)
        except _sk._dcode._StopGeneration:
            status = "quit"
        if status == "quit":
            print(f"{tag} stopped -- run the same command to go on")
            return
        done[status] = done.get(status, 0) + 1
        count += 1
    print(f"\n{tag} {count} spec(s) this run: {done}; code cards: {len(existing(code_dir(plan)))}, "
          f"test cards: {len(existing(test_dir(plan)))}")


def run_flow(chat, args: str, stage: str, stages: dict, tag: str, doc: str):
    args = (args or "").strip()
    if not args:
        print(doc)
        return
    args = _ag.configure(args, chat)
    take = _sk._take
    only, args = take(args, r'--spec\s+(\S+)')
    mx, args = take(args, r'--max\s+(\d+)')
    budget, args = take(args, r'--budget\s+(\d+)')
    _sk.set_budget(int(budget or 0))
    redo, args = take(args, r'--redo\b')
    yes, args = take(args, r'--yes\b|(?<!\S)-y\b')
    words = args.split()
    if len(words) != 1:
        print(doc)
        return
    try:
        run_all(chat, words[0], stage, stages, tag, only or "", int(mx or 0), bool(redo), bool(yes))
    except _sk._dcode._StopGeneration:
        print(f"{tag} stopped -- partial progress saved")


def run(chat, args: str):
    """Technical cards of the specs: what will be built, in plain words and pseudocode."""
    run_flow(chat, args, "cards", {"cards": ("CARDS", run_card_spec, "the cards are for")}, _TAG, __doc__)
