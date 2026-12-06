"""deepagent_clarify — the customer's answers to a plan's QUESTIONS, between the plan and the specs.

A plan written with --question (deepagent_md / deepagent_tree_md / deepagent_tree) ends each
node with a QUESTIONS: section: what only the customer can decide. This flow goes through the
plan's files in the tree's order (index.md, then item_<id>.md), finds the questions with no
answer, proposes 2-3 answers for each (one call per file: all its open questions at once),
asks the person, and writes the answer right under its question, in the plan file itself:

    QUESTIONS:
    How is the users table named?
    ANSWER: T_USER

Nothing is gathered into a separate list (the author, 2026-11-10): the answers live where the
questions were born. deepagent_spec reads a leaf's answers into that leaf's specs (and copies
them into the spec as CLARIFIED:), and every answer of the plan into the contract of the specs.

Usage:
  /flow deepagent_clarify <plan_name> [--all] [--noproposals]
  /flow deepagent_clarify list <plan_name>
  /flow deepagent_clarify propose <plan_name>

  <plan_name>     a plan under .1bcoder/planMD/ (or an absolute path); last = the newest
  --all           ask the answered questions again too (Enter keeps the answer)
  --noproposals   no model call: the person types every answer
  list            the open questions, each with its file; no model, no input
  propose         no input: the proposals of every open question go to
                  .1bcoder/agreement/<plan>/proposals.json ({node: {question: [answers]}}),
                  for a page that asks the person itself (alkonost)

At each question: a number = that proposal, the last number = your own words, any other text =
the answer as typed, Enter = skip (stays open), q = stop (what was answered is saved).
Without a console (a script, piped input) the flow only lists the open questions.
"""
import os as _os
import re as _re
import sys as _sys


def _load(name: str):
    import importlib.util as _iu
    here = _os.path.dirname(_os.path.abspath(__file__))
    spec = _iu.spec_from_file_location("_dcl_" + name.strip("_"), _os.path.join(here, name + ".py"))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ag = _load("_agreement")

_PROPOSE_SYSTEM = "You propose short answers to a customer's questions. Output only the lines."

# an abstract example (AGENTS.md: examples in prompts are abstract)
_PROPOSE_PROMPT = """\
The questions below came up while this part of a plan was written; only the customer can \
decide them. For each question propose 2 or 3 short, concrete answers the customer could choose \
from, the most likely first. One line per question: its number, then the answers separated \
by " | ". The shape of such lines (the values are only placeholders):
1: VALUE_1 | VALUE_2 | VALUE_3
2: VALUE_4 | VALUE_5

Task:
{task}

The part of the plan:
{text}

Questions:
{questions}"""


def _plan_dir(name: str) -> str:
    return _ag.plan_path(name)          # "last" = the newest plan


def _files(plan_dir: str) -> list:
    """[(node id or "index", path)] in the tree's order."""
    ids = []
    for f in _os.listdir(plan_dir):
        m = _re.match(r"^item_([\d.]+)\.md$", f)
        if m:
            ids.append(m.group(1))
    ids.sort(key=lambda x: tuple(int(p) for p in x.split(".") if p))
    out = [("index", _os.path.join(plan_dir, "index.md"))] + \
        [(i, _os.path.join(plan_dir, f"item_{i}.md")) for i in ids]
    return [(i, p) for i, p in out if _os.path.isfile(p)]


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write(path: str, text: str):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def parse_proposals(reply: str, n: int) -> dict:
    """{question number (1-based): [answers]} from "N: a | b | c" lines."""
    out = {}
    for line in (reply or "").splitlines():
        m = _re.match(r"^\s*(?:[-*]\s*)?(?:Q)?(\d+)\s*[:.)\-]\s*(.+)$", line.strip(), _re.IGNORECASE)
        if not m:
            continue
        k = int(m.group(1))
        if not 1 <= k <= n or k in out:
            continue
        opts = [o.strip().strip("*_`\"").strip() for o in m.group(2).split("|")]
        opts = [o for o in opts if o and o.lower() not in ("none", "n/a")]
        if opts:
            out[k] = opts[:3]
    return out


def _task(plan_dir: str) -> str:
    try:
        return _ag.task_with_levels(plan_dir)
    except Exception:
        return ""


def _propose(chat, plan_dir: str, text: str, qs: list) -> dict:
    body = _ag.strip_questions(text)
    prompt = _PROPOSE_PROMPT.format(task=_task(plan_dir) or "(none)", text=body[:4000],
                                    questions="\n".join(f"{k}. {q['q']}" for k, q in enumerate(qs, 1)))
    reply = chat._stream_chat([{"role": "system", "content": _PROPOSE_SYSTEM},
                               {"role": "user", "content": prompt}]) or ""
    return parse_proposals(reply, len(qs))


def _list(plan_dir: str) -> int:
    n = 0
    for nid, path in _files(plan_dir):
        for q in _ag.questions(_read(path)):
            if q["answer"] is None:
                n += 1
                print(f"  [{nid}] {q['q']}")
    print(f"[deepagent_clarify] {n} open question(s) in {plan_dir}")
    return n


def _ask(q: str, opts: list, old: str = None):
    """-> the answer, "" (skip), or None (stop)."""
    print(f"\n{q}")
    if old:
        print(f"  now: {old}")
    for k, o in enumerate(opts, 1):
        print(f"  {k}. {o}")
    own = len(opts) + 1
    print(f"  {own}. your own words")
    while True:
        try:
            raw = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if raw.lower() == "q":
            return None
        if not raw:
            return ""
        if raw.isdigit():
            k = int(raw)
            if 1 <= k <= len(opts):
                return opts[k - 1]
            if k == own:
                try:
                    return input("  your answer: ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return None
            print(f"  1-{own}, your own text, Enter = skip, q = stop")
            continue
        return raw


PROPOSALS = "proposals.json"


def _propose_all(chat, plan_dir: str):
    """Every open question's proposals into the agreement folder; nobody is asked."""
    import json as _json
    out, n = {}, 0
    for nid, path in _files(plan_dir):
        text = _read(path)
        qs = [q for q in _ag.questions(text) if q["answer"] is None]
        if not qs:
            continue
        opts = _propose(chat, plan_dir, text, qs)
        out[nid] = {q["q"]: opts.get(k, []) for k, q in enumerate(qs, 1)}
        n += len(qs)
        print(f"  [{nid}] {len(qs)} question(s)")
    adir = _ag.dir_for(plan_dir)
    _os.makedirs(adir, exist_ok=True)
    with open(_os.path.join(adir, PROPOSALS), "w", encoding="utf-8") as f:
        _json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"[deepagent_clarify] proposals for {n} open question(s) -> {_os.path.join(adir, PROPOSALS)}")


def run(chat, args: str):
    args = (args or "").strip()
    proposing = args.startswith("propose")
    if proposing:
        args = "list " + args[len("propose"):].strip()
    listing = args.startswith("list")
    if listing:
        args = args[4:].strip()
    again = bool(_re.search(r"--all\b", args))
    proposals = not _re.search(r"--noproposals\b", args)
    name = _re.sub(r"--all\b|--noproposals\b", "", args).strip()
    if not name:
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_clarify <plan_name> "
              "[--all] [--noproposals]\n       /flow deepagent_clarify list <plan_name>")
        return
    plan_dir = _plan_dir(name)
    if not _os.path.isdir(plan_dir):
        print(f"[deepagent_clarify] not found: {plan_dir}")
        return
    if proposing:
        _propose_all(chat, plan_dir)
        return
    if listing:
        _list(plan_dir)
        return
    if getattr(chat, "_script_auto", False) or not _sys.stdin.isatty():
        print("[deepagent_clarify] no console to ask in -- the open questions:")
        _list(plan_dir)
        return

    asked = answered = 0
    for nid, path in _files(plan_dir):
        text = _read(path)
        qs = _ag.questions(text)
        todo = [k for k, q in enumerate(qs) if again or q["answer"] is None]
        if not todo:
            continue
        print(f"\n[deepagent_clarify] [{nid}] {_os.path.basename(path)}: {len(todo)} question(s)")
        opts = _propose(chat, plan_dir, text, [qs[k] for k in todo]) if proposals else {}
        for j, k in enumerate(todo, 1):
            asked += 1
            ans = _ask(qs[k]["q"], opts.get(j, []), qs[k]["answer"])
            if ans is None:
                print(f"\n[deepagent_clarify] stopped: {answered} answer(s) written")
                return
            if not ans:
                continue
            text = _ag.set_answer(_read(path), k, ans)   # the file as it is now, answer by answer
            _write(path, text)
            answered += 1
            print(f"  -> ANSWER: {ans}")
    left = sum(1 for _nid, p in _files(plan_dir) for q in _ag.questions(_read(p)) if q["answer"] is None)
    print(f"\n[deepagent_clarify] {answered} of {asked} answered; {left} still open")
