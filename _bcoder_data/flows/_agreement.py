"""_agreement — two ways to keep the parts of a plan in agreement, shared by the
deepagent flows. A small model writing part 7 does not see parts 1-6.

The contract: BEFORE the work. A free text (a description, an example, rules -- whatever
helps) the model writes from the task, so that whoever writes one part remembers what we
are building and how. A person reads or edits it, then every call of the loop reads it.
No form and no check: whether prose or a list of principles works better is to be
studied. One per stage: <.1bcoder>/agreement/<plan>/contract.md (plan: the tree and the
specs), contract_skeleton.md, contract_tdd.md; a later stage sees the earlier ones only
to write its own.

The ontology: AFTER each generation. The model states the facts of the text just written
as SUBJECT :: RELATION :: OBJECT lines (one short extra call by default; --agreement-mode
inline: at the end of the reply itself); Python only keeps them: ontology.txt, one line
each with the ids of the parts that stated it, a part written again replaces its own. That
is their one place, the part's own file stays without them (a model would read them twice;
a "## 7. Agreement" heading would also become a child node of the tree). Python judges
nothing.

What a prompt reads: the contract whole; the ontology grouped by subject while it fits
the budget, else the subjects named in the part's own text and their neighbours in both
directions of a triple, then the most used ones, then only the remaining names.

Questions (--question, 2026-11-10, the author): a plan's node may end with a QUESTIONS:
section -- what only the customer can decide -- written in the same reply as the node (one
call, no extra one). It stays in the node's own file; deepagent_clarify asks a person and
writes ANSWER: under each question there; deepagent_spec reads a leaf's answers.

One call, every section at once (the author, 2026-11-10): the default mode is inline -- the
facts are written at the end of the reply itself; --agreement-mode separate keeps the old
extra call. The specs keep their own facts (ontology_spec.txt) beside the plan's.

Flows load this file by path; a leading underscore keeps it out of /flow list.
"""
import os as _os
import re as _re
import sys as _sys

ONTOLOGY = "ontology.txt"
ONTOLOGY_SPEC = "ontology_spec.txt"

# one switch per process: the flow's run() configures it from its flags.
# mode "inline" (default since 2026-11-10, the author: the whole document in one call): the
#   part's prompt also asks for the section at its end (no extra call).
# mode "separate": the part's prompt only READS; one short extra call after the part writes its
#   facts (granite-code:8b, 2026-11-07: told to end its article with the section, it copied the
#   placeholder line and broke the article itself -- the reason it was the default before).
STATE = {"on": True, "chars": 0, "plan_dir": None, "mode": "inline", "call": None,
         "contract": True, "contract_file": "", "yes": False, "editor": None, "auto": False,
         "questions": False}

# an abstract example (AGENTS.md: examples in prompts are abstract); the example lines
# themselves are dropped if echoed
_EXAMPLE = [("ENTITY_1", "HAS", "FIELD_1"), ("ENTITY_2", "BELONGS_TO", "ENTITY_1"),
            ("RULE_1", "MEANS", "FIELD_1 < LIMIT_1")]
_EXAMPLE_TEXT = "\n".join(f"- {s} :: {p} :: {o}" for s, p, o in _EXAMPLE)
_RULES = """\
3 to 12 lines, each exactly NAME :: RELATION :: VALUE -- the most important facts of the
text: what it names, how those things relate, its rules and limits. NAME and RELATION are
one UPPER_CASE_WORD each; VALUE is a name or a short value written as in the text. Use a
name agreed so far exactly as it is written; a new name only for something really new.
The shape of such lines (the names are only placeholders):
""" + _EXAMPLE_TEXT

INSTRUCTION = ("At the very end, after everything else, write the line AGREEMENT: and "
               "under it the facts of THIS text.\n" + _RULES)

EXTRACT_SYSTEM = "You write down the facts of a text as short lines. Output only the lines."

_HEAD_RE = _re.compile(r"^\s*(?:#+\s*)?(?:\d+[.)]\s*)?[*_]*\s*AGREEMENT\s*[*_]*\s*:?\s*[*_]*\s*$",
                       _re.IGNORECASE)
_TRIPLE_RE = _re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?`?([^:`]{1,60}?)\s+::\s+([^:`]{1,60}?)\s+::\s+(.{1,100}?)`?\s*$")


# ── configuration ────────────────────────────────────────────────────────────

def configure(args: str, chat=None, share: float = 0.3):
    """Read the flags out of a flow's args; returns the args without them.
    --noagreement, --agreement N (tokens; default `share` of the chat's num_ctx, 3.5 chars a
    token), --agreement-mode inline|separate (default inline), --nocontract, --contract FILE
    (a person's own text), --question / --questions (a plan's node ends with QUESTIONS:). --yes is only read (the flows have it too): no question about the contract."""
    STATE["on"] = not bool(_re.search(r"--noagreement\b", args))
    args = _re.sub(r"--noagreement\b", "", args)
    m = _re.search(r"--agreement-mode\s+(inline|separate)", args)
    STATE["mode"] = m.group(1) if m else "inline"
    if m:
        args = args[:m.start()] + args[m.end():]
    m = _re.search(r"--agreement\s+(\d+)", args)
    tokens = 0
    if m:
        tokens = int(m.group(1))
        args = args[:m.start()] + args[m.end():]
    if not tokens:
        ctx = int(getattr(chat, "num_ctx", 0) or 0) if chat is not None else 0
        tokens = int((ctx or 4096) * share)
    STATE["chars"] = int(tokens * 3.5)
    STATE["contract"] = not bool(_re.search(r"--nocontract\b", args))
    args = _re.sub(r"--nocontract\b", "", args)
    m = _re.search(r'--contract\s+(?:"([^"]+)"|(\S+))', args)
    STATE["contract_file"] = (m.group(1) or m.group(2)) if m else ""
    if m:
        args = args[:m.start()] + args[m.end():]
    STATE["questions"] = bool(_re.search(r"--questions?\b", args))
    args = _re.sub(r"--questions?\b", "", args)
    STATE["index_stop"] = bool(_re.search(r"--index-stop\b", args))
    args = _re.sub(r"--index-stop\b", "", args)
    STATE["yes"] = bool(_re.search(r"--yes\b|(?<!\S)-y\b", args))
    STATE["call"] = STATE["editor"] = None
    STATE["auto"] = False
    if chat is not None and hasattr(chat, "_stream_chat"):
        def _call(system, user, _chat=chat):
            return _chat._stream_chat([{"role": "system", "content": system},
                                       {"role": "user", "content": user}]) or ""
        STATE["call"] = _call
        # the same editor and the same rule as an agent's --preplan
        mod = _sys.modules.get(type(chat).__module__)
        STATE["editor"] = getattr(mod, "_multiline_input", None)
        STATE["auto"] = bool(getattr(chat, "_script_auto", False))
    return _re.sub(r"\s{2,}", " ", args).strip()


def use(plan_dir: str):
    """Remember the plan the next prompts belong to (tree flows call it from
    their path helpers, so every subcommand gets it)."""
    if plan_dir:
        STATE["plan_dir"] = plan_dir
    return plan_dir


def dir_for(plan_dir: str) -> str:
    """.1bcoder/planMD/<plan>, .1bcoder/spec/<plan>, .1bcoder/tdd/<plan>
    -> .1bcoder/agreement/<plan>."""
    p = _os.path.abspath(plan_dir)
    return _os.path.join(_os.path.dirname(_os.path.dirname(p)), "agreement", _os.path.basename(p))


def plan_path(name: str, base: str = "") -> str:
    """A plan's folder from its name: absolute as is, else under .1bcoder/planMD/; "last" = the
    newest plan there (the highest planN, else the newest folder) -- what a script that just
    made a plan names next (deepagent_tree_md picks planN itself)."""
    base = base or _os.path.join(_os.getcwd(), ".1bcoder", "planMD")
    name = (name or "").strip().strip("\"'")
    if name.lower() in ("last", "latest") and _os.path.isdir(base):
        dirs = [d for d in _os.listdir(base) if _os.path.isdir(_os.path.join(base, d))]
        numbered = [(int(m.group(1)), d) for d in dirs for m in [_re.fullmatch(r"plan(\d+)", d)] if m]
        if numbered:
            return _os.path.join(base, max(numbered)[1])
        if dirs:
            return _os.path.join(base, max(dirs, key=lambda d: _os.path.getctime(_os.path.join(base, d))))
    return name if _os.path.isabs(name) else _os.path.join(base, name)


def dir_named(bcoder_dir: str, plan: str) -> str:
    return _os.path.join(bcoder_dir, "agreement", plan)


# ── names ────────────────────────────────────────────────────────────────────

def norm(part: str) -> str:
    part = part.strip().strip("`'\"*_ ").strip()
    part = _re.sub(r"\s+", "_", part)
    return part.upper()


def obj(part: str) -> str:
    """The object of a triple: a name is normalized like a subject; a value (anything but
    letters, digits, _ and spaces) is kept as written, only its spaces collapsed.
    Normalized, "POST /stock/update" became POST_/STOCK/UPDATE and the model copied that
    into its prose."""
    raw = part.strip().strip("`*").strip()
    if _re.fullmatch(r"[A-Za-z0-9_ ]+", raw):
        return norm(raw)
    return _re.sub(r"\s+", " ", raw.strip("'\"")).strip()


def _parts(name: str) -> list:
    return [p for p in _re.split(r"[^A-Z0-9]+", name) if p]


def _sing(word: str) -> str:
    if len(word) > 4 and word.endswith("IES"):
        return word[:-3] + "Y"
    if len(word) > 3 and word.endswith("S") and not word.endswith("SS"):
        return word[:-1]
    return word


def _is_name(token: str) -> bool:
    return bool(_re.fullmatch(r"[A-Z][A-Z0-9_]{1,59}", token))


_PLACEHOLDERS = {"SUBJECT", "RELATION", "OBJECT"}
_TEMPLATE = ("NAME", "RELATION", "VALUE")


def _a_fact(s: str, p: str, o: str) -> bool:
    """Is this line a fact at all: subject and relation are short names (a sentence is not a
    name), not the instruction's own template or example."""
    for part, words in ((s, 4), (p, 4), (o, 8)):
        if len(part.split()) > words or not part.strip():
            return False
    ns, np_, no = norm(s), norm(p), obj(o)
    if not (_is_name(ns) and _is_name(np_)) or len(no) > 60:
        return False
    if {ns, np_, no} & _PLACEHOLDERS or (ns, np_, no) == _TEMPLATE:
        return False
    return (ns, np_, no) not in _EXAMPLE


# ── the reply ────────────────────────────────────────────────────────────────

def split(text: str):
    """(body without the facts, [(s, p, o)]). Fact lines are taken from anywhere; the
    AGREEMENT heading itself is dropped."""
    body, triples = [], []
    for line in (text or "").splitlines():
        if _HEAD_RE.match(line):
            continue
        m = _TRIPLE_RE.match(line)
        if m:
            s, p, o = norm(m.group(1)), norm(m.group(2)), obj(m.group(3))
            if _a_fact(m.group(1), m.group(2), m.group(3)) and (s, p, o) not in triples:
                triples.append((s, p, o))
            continue
        body.append(line)
    while body and not body[-1].strip():
        body.pop()
    return "\n".join(body), triples


# ── the ontology file ────────────────────────────────────────────────────────

def load(adir: str, name: str = ONTOLOGY) -> list:
    """[[s, p, o, [ids]]] in the order first stated."""
    path = _os.path.join(adir, name)
    rows = []
    if not _os.path.isfile(path):
        return rows
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if not line.strip() or line.startswith("#"):
            continue
        trip, _, ids = line.partition("\t")
        m = _TRIPLE_RE.match(trip)
        if not m:
            continue
        rows.append([norm(m.group(1)), norm(m.group(2)), obj(m.group(3)),
                     [i for i in ids.split(",") if i]])
    return rows


def save(adir: str, rows: list, name: str = ONTOLOGY):
    _os.makedirs(adir, exist_ok=True)
    with open(_os.path.join(adir, name), "w", encoding="utf-8") as f:
        f.write("# the facts of the plan: SUBJECT :: RELATION :: OBJECT <tab> ids of the parts\n")
        for s, p, o, ids in rows:
            f.write(f"{s} :: {p} :: {o}\t{','.join(ids)}\n")


def _same(o: str) -> str:
    return " ".join((o or "").lower().split())


def add(adir: str, node_id: str, triples: list, name: str = ONTOLOGY):
    """Replace node_id's facts with these. The same fact stated again gets one more id."""
    rows = load(adir, name)
    for r in rows:
        if node_id in r[3]:
            r[3].remove(node_id)
    rows = [r for r in rows if r[3]]
    index = {(r[0], r[1], _same(r[2])): r for r in rows}
    for s, p, o in triples:
        r = index.get((s, p, _same(o)))
        if r:
            if node_id not in r[3]:
                r[3].append(node_id)
        else:
            r = [s, p, o, [node_id]]
            rows.append(r)
            index[(s, p, _same(o))] = r
    save(adir, rows, name)


def extract(adir: str, text: str, hint: str = "", call=None, stage: str = "plan") -> list:
    """mode separate: one short call -- what is agreed so far + the text just written -> its
    facts."""
    call = call or STATE.get("call")
    if call is None or not text.strip():
        return []
    chars = STATE["chars"] or 3500
    agreed = context(adir, text[:800], int(chars * 0.6), stage)
    user = ((agreed + "\n\n") if agreed else "") + \
        "Text:\n" + text[:max(1500, int(chars * 1.5))] + \
        "\n\nWrite the facts of this text.\n" + _RULES + ("\n" + hint if hint else "")
    return split(call(EXTRACT_SYSTEM, user) or "")[1]


def _store(adir: str, node_id: str, triples: list, quiet: bool = False, name: str = ONTOLOGY):
    if not triples:
        if not quiet:
            print(f"  [agreement] {node_id}: no fact lines")
        return
    add(adir, node_id, triples, name)
    if not quiet:
        print(f"  [agreement] {node_id}: {len(triples)} line(s) -> {_os.path.join(adir, name)}")


def _gather(adir: str, text: str, hint: str, stage: str = "plan"):
    body, triples = split(text)
    if STATE["mode"] == "separate":
        for t in extract(adir, body, hint, stage=stage):
            if t not in triples:
                triples.append(t)
    return body, triples


def record(adir: str, node_id: str, text: str, quiet: bool = False, hint: str = "",
           onto: str = ONTOLOGY) -> str:
    """Store the part's facts in the ontology (`onto`: the plan's, or the specs' own); return
    the text without them. Off -> the text unchanged. A QUESTIONS: section stays in the text."""
    if not STATE["on"]:
        return text
    body, triples = _gather(adir, text, hint)
    _store(adir, node_id, triples, quiet, onto)
    return body


# the words of a skeleton / tests plan's own answer form are not facts
# (plan2's ontology got TESTABILITY :: ... :: INTEGRATION, CASES :: ...)
_FORM_FIELDS = {"TESTABILITY", "TEST", "MODULE", "TARGETS", "CASES", "CASE", "MANUAL", "FILE",
                "ACTION", "KIND", "DEFINES", "USES", "PURPOSE", "METHODS", "NONE"}


def take(adir: str, node_id: str, text: str, hint: str = "", stage: str = "plan") -> str:
    """For replies Python parses itself (a skeleton or tests plan): store the facts, return
    the reply WITHOUT them."""
    if not STATE["on"]:
        return text
    body, triples = _gather(adir, text, hint, stage)
    triples = [t for t in triples if t[0] not in _FORM_FIELDS and t[1] not in _FORM_FIELDS]
    _store(adir, node_id, triples)
    return body


# ── the prompt ───────────────────────────────────────────────────────────────

def _render(subject: str, rows: list) -> str:
    rels = {}
    for s, p, o, _ids in rows:
        if s == subject:
            rels.setdefault(p, []).append(o)
    return f"{subject}: " + "; ".join(f"{p} {', '.join(os_)}" for p, os_ in rels.items())


def context(adir: str, focus: str = "", chars: int = 0, stage: str = "plan") -> str:
    """What a prompt reads: the stage's contract (whole) and the ontology, together within
    `chars` (0 = STATE's)."""
    if not STATE["on"] or not adir:
        return ""
    chars = chars or STATE["chars"] or 4000
    con = contract_block(adir, stage)
    onto = _ontology_context(adir, focus, max(400, chars - len(con)))
    return "\n\n".join(x for x in (con, onto) if x)


def _ontology_context(adir: str, focus: str, chars: int, name: str = ONTOLOGY,
                      head: str = "") -> str:
    rows = load(adir, name)
    if not rows:
        return ""
    head = head or ("Agreed so far (facts of the earlier parts -- keep these exact names, "
                    "never invent a synonym for one of them):")
    subjects = []
    for s, _p, _o, _ids in rows:
        if s not in subjects:
            subjects.append(s)
    lines = [_render(s, rows) for s in subjects]
    whole = head + "\n" + "\n".join(lines)
    if len(whole) <= chars:
        return whole

    # too big: the part's own subjects, their neighbours, the most used
    words = {_sing(w) for w in _parts(norm(focus or ""))} if focus else set()

    def named(tok):
        ps = [_sing(x) for x in _parts(tok)]
        return bool(ps) and all(x in words for x in ps if len(x) > 2) and any(len(x) > 2 for x in ps)
    first = [s for s in subjects if named(s)]
    near = []
    for s, _p, o, _ids in rows:
        if s in first and o in subjects and o not in first and o not in near:
            near.append(o)
        if o in first and s not in first and s not in near:
            near.append(s)
        if _is_name(o) and named(o) and s not in first and s not in near:
            near.append(s)
    used = {}
    for s, _p, _o, ids in rows:
        used[s] = used.get(s, 0) + len(ids)
    rest = sorted((s for s in subjects if s not in first and s not in near),
                  key=lambda s: -used[s])
    out, size, left = [head], len(head), []
    for s in first + near + rest:
        line = _render(s, rows)
        if size + len(line) + 1 <= chars * 0.85:
            out.append(line)
            size += len(line) + 1
        else:
            left.append(s)
    if left:
        names, tail = [], "Other agreed names: "
        for s in left:
            if size + len(tail) + sum(len(n) + 2 for n in names) + len(s) > chars:
                break
            names.append(s)
        if names:
            out.append(tail + ", ".join(names) + (f" (+{len(left) - len(names)} more)" if len(left) > len(names) else ""))
    return "\n".join(out)


CODE_HINT = ("Also link each name to its code, in this shape (placeholders): "
             "ENTITY_1 :: CODE :: module_1.Class1, RULE_1 :: CODE :: Class1.method_1.")
TEST_HINT = ("Also link each thing tested to its test, in this shape (placeholders): "
             "RULE_1 :: TESTED_BY :: test_rule_1.")
_EXAMPLE += [("ENTITY_1", "CODE", "module_1.Class1"), ("RULE_1", "CODE", "Class1.method_1"),
             ("RULE_1", "TESTED_BY", "TEST_RULE_1")]


def block(adir: str, focus: str = "", chars: int = 0, extra: str = "", stage: str = "plan") -> str:
    """What goes at the end of a prompt: the contract and the facts (always) + the instruction
    to write the section (mode inline only; in mode separate the extra call asks for it)."""
    if not STATE["on"]:
        return ""
    ctx = context(adir, focus, chars, stage)
    out = "\n\n" + ctx if ctx else ""
    if STATE["mode"] == "inline":
        out += "\n\n" + INSTRUCTION + ("\n" + extra if extra else "")
    return out


def block_plan(focus: str = "", task: str = "") -> str:
    """The tree flows' prompts: the contract is written before the first one, then the
    contract + the facts go on every one; with --question the node also ends with its
    QUESTIONS (asked before the facts: the reply's own last sections, in this order)."""
    pd = STATE.get("plan_dir")
    out = ""
    if pd:
        ensure_contract(dir_for(pd), task_with_levels(pd, task), "plan")
        out = block(dir_for(pd), focus)
    elif STATE["on"] and STATE["mode"] == "inline":
        out = "\n\n" + INSTRUCTION
    if STATE.get("questions"):
        if out.endswith(INSTRUCTION):
            out = out[:-len(INSTRUCTION)] + QUESTIONS_INSTRUCTION + "\n\n" + INSTRUCTION
        else:
            out += "\n\n" + QUESTIONS_INSTRUCTION
    return out


# ── questions: what only the customer can decide (--question) ────────────────

# abstract examples (AGENTS.md: examples in prompts are abstract); the example lines
# themselves are dropped if echoed
_Q_EXAMPLE = ["Can input_1 be larger than LIMIT_1?",
              "Who may change ENTITY_1: ROLE_1 or ROLE_2?"]
QUESTIONS_INSTRUCTION = (
    "Near the end, write the line QUESTIONS: and under it, one per line, each question about "
    "THIS part that only the customer can answer: a choice you had to guess (a name, a number, "
    "a limit, a rule, who may do what). Write NONE under it when nothing is unclear. The shape "
    "of such lines (the names are only placeholders):\n" + "\n".join(f"- {q}" for q in _Q_EXAMPLE))

_Q_WORD_RE = _re.compile(r"^\s*(?:#+\s*)?(?:\d+[.)]\s*)?[*_]*\s*QUESTIONS?\s*[*_]*\s*(?::\s*[*_]*\s*(.*))?$",
                         _re.IGNORECASE)
_ANSWER_RE = _re.compile(r"^\s*(?:[-*+]\s+)?[*_]*ANSWER[*_]*\s*:\s*[*_]*\s*(.*)$", _re.IGNORECASE)
_Q_ITEM_RE = _re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+|Q\d+[.):]\s*)?(.+?)\s*$")


def _q_head(line: str):
    """The QUESTIONS heading line -> what follows it on the same line ('' or NONE or a
    question); not a heading -> None. Only the word itself, with or without a colon
    (a sentence that begins with "Questions" is not one)."""
    m = _Q_WORD_RE.match(line)
    if not m:
        return None
    return (m.group(1) or "").strip().strip("*_ ").strip()


def _q_span(lines: list):
    """(start, end) of the QUESTIONS section in the lines: from its heading to the next
    heading, the AGREEMENT heading, or the end. None when there is none."""
    start = None
    for i, line in enumerate(lines):
        if start is None:
            if _q_head(line) is not None:
                start = i
            continue
        if _HEAD_RE.match(line) or _re.match(r"^\s*#", line):
            return start, i
    return (start, len(lines)) if start is not None else None


def _none(text: str) -> bool:
    return _re.fullmatch(r"[\s*_\-.]*(?:none|n/a|no questions?)[\s*_.]*", text or "",
                         _re.IGNORECASE) is not None


def questions(text: str) -> list:
    """[{"q", "answer" (None when open), "line" (index of the question line)}] of a text's
    QUESTIONS section; NONE and the instruction's own examples are no questions."""
    lines = (text or "").splitlines()
    span = _q_span(lines)
    if not span:
        return []
    out = []
    start, end = span
    first = _q_head(lines[start])
    items = ([(start, first)] if first and not _none(first) else []) + \
        [(i, lines[i]) for i in range(start + 1, end)]
    for i, line in items:
        if not line.strip():
            continue
        a = _ANSWER_RE.match(line)
        if a:
            if out and out[-1]["answer"] is None:
                out[-1]["answer"] = a.group(1).strip()
            continue
        q = _Q_ITEM_RE.match(line).group(1).strip().strip("*_").strip()
        if not q or _none(q) or q in _Q_EXAMPLE:
            continue
        out.append({"q": q, "answer": None, "line": i})
    return out


def strip_questions(text: str) -> str:
    """The text without its QUESTIONS section (what a child node or a spec is written from)."""
    lines = (text or "").splitlines()
    span = _q_span(lines)
    if not span:
        return text
    start, end = span
    rest = lines[:start] + lines[end:]
    while rest and not rest[-1].strip():
        rest.pop()
    return "\n".join(rest) + ("\n" if (text or "").endswith("\n") else "")


def set_answer(text: str, n: int, answer: str) -> str:
    """The text with ANSWER: <answer> right under its n-th question (0-based), replacing an
    answer already there."""
    qs = questions(text)
    lines = (text or "").splitlines()
    i = qs[n]["line"]
    if _q_head(lines[i]) is not None:          # "QUESTIONS: the question" on one line
        lines[i:i + 1] = ["QUESTIONS:", qs[n]["q"]]
        i += 1
    line = f"ANSWER: {answer.strip()}"
    if i + 1 < len(lines) and _ANSWER_RE.match(lines[i + 1]):
        lines[i + 1] = line
    else:
        lines.insert(i + 1, line)
    return "\n".join(lines) + ("\n" if (text or "").endswith("\n") else "")


# ── the contract: a free text, written before the stage acts ─────────────────

STAGES = {
    "plan": dict(file="contract.md", what="this work",
                 goal="what we are building, for whom, and how it is meant to work",
                 head="What we are building and how (written before the work -- every part keeps to it):"),
    "spec": dict(file="contract_spec.md", what="the specs",
                 goal="how the system is built: its technologies, tests, principles, names",
                 head="How the system is built (written before the specs -- every spec keeps to it):"),
    "cards": dict(file="contract_cards.md", what="the technical cards",
                  goal="what the system is made of and how those things work together",
                  head="What the system is made of (written before the cards -- every card keeps to it):"),
    "card_tests": dict(file="contract_card_tests.md", what="the test cards",
                       goal="how this system is tested: what the tests set up and what they must show",
                       head="How it is tested (written before the test cards -- every case keeps to it):"),
    "skeleton": dict(file="contract_skeleton.md", what="the skeleton",
                     goal="how the code of this system is laid out and how its parts fit together",
                     head="How the code is laid out (written before the skeleton -- every file keeps to it):"),
    "tdd": dict(file="contract_tdd.md", what="the tests",
                goal="how this system is tested: what the tests set up and what they must show",
                head="How it is tested (written before the tests -- every test keeps to it):"),
}

CONTRACT_PROMPT = """\
Before the work on {what} starts, write a short text that will be shown at the start of \
every step of it, to someone who sees only their own small part and not the others. It must \
help them remember {goal}, and keep to the decisions all the parts have to share.

Your own words and your own form: a description, an example, a few principles -- whatever \
says it best. Only what the task needs. Up to about 200 words.

Task:
{task}
{earlier}
Output only the text."""

META = "_deepagent_meta.yaml"


def task_with_levels(plan_dir: str, task: str = "") -> str:
    """The task a contract is written from: the plan's task AND the focus of each level of its
    tree (the `plan:` labels, in the tree's _deepagent_meta.yaml). Example plan3: the HTML page
    was asked for only in level 2's label; seeing only the task the model chose JSON."""
    meta = {}
    path = _os.path.join(plan_dir, META) if plan_dir else ""
    if path and _os.path.isfile(path):
        try:
            import yaml as _yaml
            meta = _yaml.safe_load(open(path, encoding="utf-8")) or {}
        except Exception:
            meta = {}
    task = (task or meta.get("task") or "").strip()
    labels = [str(l).strip() for l in (meta.get("plan_labels") or []) if str(l).strip()]
    aspects = [str(a).strip() for a in (meta.get("aspects") or []) if str(a).strip()]
    out = task
    if labels:
        out += ("\n\nThe plan goes through these levels -- what each level must name "
                "(requirements of the task too):\n"
                + "\n".join(f"{i}) {l}" for i, l in enumerate(labels, 1)))
    if aspects:
        out += "\n\nAspects every part covers:\n" + "\n".join(f"- {a}" for a in aspects)
    return out


def contract_path(adir: str, stage: str = "plan") -> str:
    return _os.path.join(adir, STAGES[stage]["file"])


def read_contract(adir: str, stage: str = "plan") -> str:
    p = contract_path(adir, stage) if adir else ""
    if not p or not _os.path.isfile(p):
        return ""
    return open(p, encoding="utf-8").read().strip()


def contract_block(adir: str, stage: str = "plan") -> str:
    text = read_contract(adir, stage)
    return STAGES[stage]["head"] + "\n" + text if text else ""


def save_contract(adir: str, text: str, stage: str = "plan"):
    _os.makedirs(adir, exist_ok=True)
    with open(contract_path(adir, stage), "w", encoding="utf-8") as f:
        f.write(text.strip() + "\n")


def _agree(adir: str, stage: str):
    """A person reads the text: the same [1] go on [2] edit [3] as an agent's --preplan, the
    same editor (Ctrl+D to go on, Ctrl+C keeps it). A script, --yes or no console: it stands
    as written, and can be edited in its file. -> False: go on without one."""
    path = contract_path(adir, stage)
    print(f"\n[agreement] the contract of {STAGES[stage]['what']} ({path}):\n"
          f"{read_contract(adir, stage)}\n")
    if STATE.get("auto") or STATE.get("yes") or not _sys.stdin.isatty():
        return True
    try:
        ans = input("  [1] go on   [2] edit   [3] no contract: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return True
    if ans == "3":
        _os.remove(path)
        print("[agreement] no contract -- the work goes on without one")
        return False
    if ans == "2":
        editor = STATE.get("editor")
        if editor is None:
            print(f"[agreement] no editor here -- edit {path} by hand")
            return True
        print("[agreement] Ctrl+D to go on, Ctrl+C to keep it as it is")
        try:
            text, _ = editor(default=read_contract(adir, stage))
        except (Exception, KeyboardInterrupt) as e:
            print(f"[agreement] kept as it is ({type(e).__name__})")
            return True
        if (text or "").strip():
            save_contract(adir, text, stage)
    return True


agree = _agree      # a flow that writes its own contract (deepagent_spec) asks the same way


def check_index(index_path: str, content: str, flow: str, plan_dir: str):
    """The tree's root, just written: a wrong index.md (placeholder headings, the level's own words
    as titles -- exp18 plan4 / plan5) spoils every node grown from it, so a person sees it first
    (the author, 2026-11-12): [1] approve [2] edit [3] stop -- as the contract and an agent's
    pre-plan. --index-stop: stop right after it (a page that asks itself -- alkonost -- or a person
    editing it elsewhere); `<flow> resume <plan>` then grows the tree from the file on disk. A
    script, --yes or no console: it goes on as written. -> the index's content (without its
    "# task" line) to grow from, or None = stop."""
    name = _os.path.basename(plan_dir.rstrip("/\\"))
    resume = f"/flow {flow} resume {name}"
    if STATE.get("index_stop"):
        print(f"\n[agreement] index.md written ({index_path}) -- stopped to be checked; then: {resume}")
        return None
    if STATE.get("auto") or STATE.get("yes") or not _sys.stdin.isatty():
        return content
    print(f"\n[agreement] the plan's root ({index_path}) -- every level-1 item grows from its "
          f"\"## N.\" sections:\n{open(index_path, encoding='utf-8').read()}\n")
    try:
        ans = input("  [1] approve   [2] edit   [3] stop: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return content
    if ans == "3":
        print(f"[agreement] stopped -- fix {index_path}, then: {resume}")
        return None
    if ans == "2":
        editor = STATE.get("editor")
        if editor is None:
            print(f"[agreement] no editor here -- stopped: fix {index_path}, then: {resume}")
            return None
        print("[agreement] Ctrl+D to go on, Ctrl+C to keep it as it is")
        try:
            text, _ = editor(default=open(index_path, encoding="utf-8").read())
        except (Exception, KeyboardInterrupt) as e:
            print(f"[agreement] kept as it is ({type(e).__name__})")
            return content
        if (text or "").strip():
            with open(index_path, "w", encoding="utf-8") as f:
                f.write(text.rstrip() + "\n")
    text = open(index_path, encoding="utf-8").read()
    lines = text.splitlines()
    return "\n".join(lines[1:]).lstrip("\n") if lines and lines[0].startswith("# ") else text


def spec_context(adir: str, focus: str = "", chars: int = 0) -> str:
    """What a spec's prompt reads: the plan's contract and the specs' contract (whole), then
    the plan's facts and the specs' own facts, within `chars` (0 = STATE's)."""
    if not STATE["on"] or not adir:
        return ""
    chars = chars or STATE["chars"] or 4000
    cons = [b for b in (contract_block(adir, "plan"), contract_block(adir, "spec")) if b]
    left = max(800, chars - sum(len(c) for c in cons))
    plan = _ontology_context(adir, focus, int(left * 0.4), ONTOLOGY,
                             "Agreed in the plan (keep these exact names, never a synonym):")
    spec = _ontology_context(adir, focus, int(left * 0.6), ONTOLOGY_SPEC,
                             "Agreed in the specs so far (keep these exact names, never a synonym):")
    return "\n\n".join(x for x in cons + [plan, spec] if x)


def ensure_contract(adir: str, task: str, stage: str = "plan", call=None) -> str:
    """The stage's contract: there already, or the model writes it and a person reads it. A
    later stage sees the earlier ones to write its own. -> the text ("" when off / refused)."""
    if not STATE["on"] or not STATE.get("contract", True) or not adir:
        return ""
    have = read_contract(adir, stage)
    if have:
        return have
    own = STATE.get("contract_file") if stage == "plan" else ""
    if own:
        save_contract(adir, open(own, encoding="utf-8").read(), stage)
        print(f"[agreement] contract taken from {own}")
        return read_contract(adir, stage)
    call = call or STATE.get("call")
    if call is None or not (task or "").strip():
        return ""
    order = list(STAGES)
    earlier = "\n\n".join(b for b in (contract_block(adir, s) for s in order[:order.index(stage)]) if b)
    st = STAGES[stage]
    print(f"[agreement] the contract of {st['what']}")
    text = call(f"You write a short text that keeps the parts of {st['what']} together. "
                "Output only the text.",
                CONTRACT_PROMPT.format(what=st["what"], goal=st["goal"], task=task.strip(),
                                       earlier=f"\n{earlier}\n" if earlier else "")) or ""
    if not text.strip():
        print("[agreement] no contract written -- going on without one")
        return ""
    save_contract(adir, text, stage)
    if not _agree(adir, stage):
        STATE["contract"] = False
        return ""
    return read_contract(adir, stage)
