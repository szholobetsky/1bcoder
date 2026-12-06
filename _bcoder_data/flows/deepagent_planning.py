"""deepagent_planning — a hierarchical plan written in prose; only the leaves read the code.

The levels above the leaves are prose from a model with no tools: each node is a plan
of its own subtree (WHY / WHAT / CHECK, and STEPS when it is not a leaf). Reading the
code on the first level would tie the plan to how things are done now; an abstract level
may say "the rule has to be registered" before anyone knows where — "where" is a leaf's
question. A leaf is the read-only `ask` agent with --preplan (its pre-plan is a search
strategy, not a second plan; --preplan implies --done, so every DONE: conclusion comes
after something was read).

The levels are abstract (no files, no paths); the leaf is where the plan becomes concrete:
it reads the code and writes its step's concrete plan, plus facts — DONE: what it found,
UNDETECTED: what it looked for and did not find. It never judges the plan.

Back up:
  the verdict                   after its sub-steps, a node answers one closed question over
                                its leaves' facts: VERDICT: yes / missing N / wrong N. missing
                                inserts a sub-step after N, wrong plans sub-step N again
                                (--replan N times per node, default 2; then a note)
  a pre-plan of changes         the leaf's pre-plan lists changes to make, not things to
                                look up — the leaf is too big: it is expanded one more
                                level (when --depth allows), with what was read as facts

The tree is flattened into plan.md in the format the agent's plan iterator reads:
the root's WHY / WHAT / CHECK and the outline as context, one '## N.' step per leaf.
Run it with:  /agent <task> file: .1bcoder/planMD/<name>/plan.md   (or /advance, /coder)

Design: concepts/DEEPAGENT_PLANNING.md (simrgl repo).

Usage:
  /flow deepagent_planning <task> [--name NAME] [--depth N] [--replan N] [--ctx K] [--no-leaves]
  /flow deepagent_planning compose <name>        flatten the tree again into plan.md

  --name NAME     folder .1bcoder/planMD/<NAME>/ (deepagent_md's layout: index.md + item_<id>.md) (default: from the task words)
  --depth N       levels of prose under the root (default 3); the model only decides
                  whether to expand a node, how deep it may go is this flag
  --replan N      changes of one node's sub-steps after its verdict (default 2)
  --ctx K         the bedding: a context that explains the project (what it does, its main
                  parts and how they connect), put under every call — the levels, the judge
                  and the leaves. K = a file, a /ctx save name, or a file in a /proj folder;
                  a saved context is its own conversation, any other file one message
  --no-leaves     prose only: no agent in the leaves (a quick look at the decomposition)

  A task of several lines: put it in a file and pass @file.txt.
  Resumable: run the same command again — nodes and leaves already written are kept.

Examples:
  /flow deepagent_planning "add a lint rule that reports identifiers longer than 8 characters" --name long-ids
  /flow deepagent_planning @task.txt --depth 2
  /flow deepagent_planning compose long-ids
"""
import json as _json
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


_dcode = _load("_dcode", "deepagent_code.py")       # _on_interrupt, _StopGeneration

_TAG = "[deepagent_planning]"
_LEAF_TOOLS = "read,readln,tree,ls,grep,find_file,search_code"
_TOO_BIG = 3            # change items in a leaf's pre-plan that make it "not a leaf"

_EXPAND_SYSTEM = """You plan a change to a software project, one level of a plan tree at a time.
You write an abstract, conceptual plan. You do not see the code and you must not guess it:
no file names, no folder paths, no class or function names that are not in the goal.
Write what has to happen and what has to be found out, never where it is —
finding where is done later, by someone who reads the code.
A step that needs knowledge of the project says what to find out
(e.g. "find out how the existing rules are registered"), not where to look.

Write exactly these sections:
WHY: why this step is needed for the goal above it (one or two lines)
WHAT: what will be different when it is done (one or two lines)
CHECK: how to see that it is done — a test or command to run, or what to look at
STEPS:
1. <sub-step>
2. <sub-step>

Write 2 to 6 STEPS, in the order they are done, one line each.
Together the STEPS must reach the CHECK: if the CHECK runs or tests something,
the last steps make it and run it.
If this step is already one concrete change, or one fact to find in the code,
write no STEPS section at all."""

_LAST_LEVEL = "\nThis is the last level: write no STEPS section."

# The levels above are abstract on purpose; the leaf is where the plan becomes concrete:
# it reads the code and writes the step with real files, names and commands.
_LEAF_QUESTION = """Read this project's code and write a CONCRETE plan for one step of a plan.
The plan above this step was written without seeing the code; you make it real.

Goal of the whole plan: {goal}
Where this step sits: {path}
Step: {title}
WHAT: {what}
CHECK: {check}

First find, in the code, what this step needs. Each time a tool result shows you
something this step needs, write it once as a line:
DONE: <file> — <what it shows>

When you know enough, write your final answer with no ACTION — the concrete plan of this step:
- the files to change or create (real paths you saw), and what exactly changes in each
  (which class or function, what to add, where)
- the existing file to copy the pattern from, if there is one
- the command that checks the step
If you looked for something this step needs and did not find it, add a line:
UNDETECTED: <what you looked for>
Do not judge the plan — write only what you found and what you did not."""

# The judgement is not the leaf's: a small model cannot tell "the plan does not fit" from
# "I have not found it yet" (granite4.1:3b wrote MISFIT for both). The node above, which
# sees all its sub-steps, answers one closed question over its leaves' facts.
_JUDGE_SYSTEM = """You check one step of a plan against facts found in the code.
The step and its sub-steps were planned without seeing the code; the readers of the
sub-steps have now read it. Answer with exactly one line, one of:
VERDICT: yes
VERDICT: missing <N> — <the missing sub-step>
VERDICT: wrong <N> — <sub-step N as it should be>

yes      = the sub-steps, with these facts, reach the CHECK
missing  = a sub-step is missing; it goes after sub-step N (0 = before the first)
wrong    = sub-step N cannot work as written here
Write a new sub-step in plain abstract words like the others: what to do or to find out,
no file names."""

_VERDICT_RE = _re.compile(r'VERDICT\s*:\s*\**\s*(yes|missing|wrong)\b\**\s*(\d+)?\s*[—–:\-]*\s*(.*)',
                          _re.IGNORECASE)
_DONE_RE = _re.compile(r'^\s*\**DONE\**\s*:\s*(.+)$', _re.IGNORECASE | _re.MULTILINE)
_UNDETECTED_RE =_re.compile(r'^\s*\**UNDETECTED\**\s*:\s*(.+)$', _re.IGNORECASE | _re.MULTILINE)

_SECTION_RE = _re.compile(r'^\s*\**(WHY|WHAT|CHECK|STEPS)\**\s*:\s*(.*)$', _re.IGNORECASE)
_STEP_RE = _re.compile(r'^\s*(?:\d+[.)]|[-*])\s+(.+)$')
_LOOK_WORDS = _re.compile(r'\b(find|search|locate|look|read|open|grep|list|see|check|inspect|'
                          r'identify|understand|explore|review|where|which|how)\b|/\w', _re.IGNORECASE)
_CHANGE_WORDS = _re.compile(r'\b(write|add|create|implement|modify|change|update|edit|refactor|'
                            r'delete|remove|rename|register|insert|replace|fix|move)\b', _re.IGNORECASE)


# ── files ────────────────────────────────────────────────────────────────────

def _root(name: str) -> str:
    return _os.path.join(_os.getcwd(), ".1bcoder", "planMD", name)


def _node_path(root: str, nid: str) -> str:
    """deepagent_md's layout, so alkonost's plan tree reads it as it is: the root is
    index.md, the steps item_1.md, item_1.2.md …, the first line '# <title>'."""
    return _os.path.join(root, "index.md" if nid == "0" else f"item_{nid}.md")


def _leaf_path(root: str, nid: str) -> str:
    return _os.path.join(root, f"item_{nid}-leaf.md")


def _slug(text: str) -> str:
    words = _re.findall(r'[A-Za-z0-9]+', text.lower())[:5]
    return "-".join(words) or "plan"


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _write(path: str, text: str):
    _os.makedirs(_os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.rstrip() + "\n")


def _state(root: str) -> dict:
    try:
        return _json.loads(_read(_os.path.join(root, "_state.json")) or "{}")
    except ValueError:
        return {}


def _save_state(root: str, st: dict):
    _write(_os.path.join(root, "_state.json"), _json.dumps(st, ensure_ascii=False, indent=1))


def _erase_below(root: str, nid: str):
    """Every node and leaf file under nid (its children, grandchildren …), not nid itself.
    The root is 0, its children 1, 2 …"""
    for fn in _os.listdir(root):
        m = _re.match(r'^item_([\d.]+)(?:-leaf)?\.md$', fn)
        if m and m.group(1) != nid and (nid == "0" or m.group(1).startswith(nid + ".")):
            _os.remove(_os.path.join(root, fn))


# ── a node: parse and write ─────────────────────────────────────────────────

def parse_node(text: str) -> dict:
    """WHY / WHAT / CHECK (text) and STEPS (list) from a model's reply or a node file.
    A line under no section is ignored; a section may run over several lines."""
    node = {"why": "", "what": "", "check": "", "steps": []}
    cur = None
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = _SECTION_RE.match(line)
        if m:
            cur = m.group(1).lower()
            rest = m.group(2).strip()
            if cur == "steps":
                sm = _STEP_RE.match(rest)
                if sm:
                    node["steps"].append(sm.group(1).strip())
            elif rest:
                node[cur] = rest
            continue
        if cur == "steps":
            sm = _STEP_RE.match(line)
            if sm:
                node["steps"].append(sm.group(1).strip().strip("*").strip())
        elif cur and line.strip():
            node[cur] = (node[cur] + " " + line.strip()).strip()
    return node


def _node_text(nid: str, title: str, node: dict) -> str:
    out = [f"# {title}", f"WHY: {node['why']}", f"WHAT: {node['what']}", f"CHECK: {node['check']}"]
    if node["steps"]:
        out.append("STEPS:")
        out += [f"{i}. {s}" for i, s in enumerate(node["steps"], 1)]
    return "\n".join(out)


def _title_of(text: str) -> str:
    return (text.splitlines() or [""])[0].lstrip("#").strip()


# ── the model ───────────────────────────────────────────────────────────────

def _ask(chat, system: str, user: str, label: str, bed=()) -> str:
    """One prose call, on the bedding (--ctx) when there is one.
    Ctrl+C or an empty reply: the deepagent retry / skip / quit choice."""
    while True:
        reply = (chat._stream_chat([{"role": "system", "content": system}, *bed,
                                    {"role": "user", "content": user}]) or "").strip()
        if reply:
            return reply
        action = _dcode._on_interrupt(label)
        if action == "quit":
            raise _dcode._StopGeneration()
        if action == "skip":
            return ""
        note = action.split(":", 1)[1]
        if note:
            user += f"\n\nAdditional instruction: {note}"


def _expand(chat, goal: str, path: list, title: str, depth: int, max_depth: int, facts: list,
            bed=()) -> dict:
    system = _EXPAND_SYSTEM + (_LAST_LEVEL if depth >= max_depth else "")
    lines = [f"Goal of the whole plan: {goal}"]
    if path:
        lines.append("Where this step sits (from the top):")
        lines += [f"- {t}" + (f" — why: {w}" if w else "") for t, w in path]
    lines.append(f"Step to plan now: {title}")
    lines.append(f"Level {depth} of {max_depth}.")
    if facts:
        lines.append("Facts found in the code (plan with them in mind):")
        lines += [f"- {f}" for f in facts]
    node = parse_node(_ask(chat, system, "\n".join(lines), f"plan {title[:40]}", bed))
    if depth >= max_depth:
        node["steps"] = []
    return node


# ── a leaf: the ask agent with a pre-plan ───────────────────────────────────

def _run_leaf_agent(chat, question: str, bed=()):
    """The read-only `ask` agent with --preplan (so --done), headless: the plan prompt goes
    on, nothing goes into the main context, the rest of the prompts reach the terminal.
    -> (DONE conclusions, the pre-plan items, the last reply)."""
    path = chat._find_agent_def("ask")
    if not path:
        print(f"{_TAG} the 'ask' agent was not found — leaf skipped")
        return [], [], ""
    mod = _sys.modules[chat.__class__.__module__]
    cfg = chat._load_agent_def(path)
    tpl = cfg["system"]
    system = tpl.format(tool_list=mod.get_help_list(cfg["tools"] or [])) if "{tool_list}" in tpl else tpl
    msgs = [{"role": "system", "content": system}, *bed, {"role": "user", "content": question}]

    saved = (list(chat._proc_active), list(chat._proc_before), list(chat._proc_gates),
             list(chat._proc_gates_post), dict(chat._aliases))
    chat._proc_active, chat._proc_before, chat._proc_gates_post = [], [], []
    chat._proc_gates = [f'tool-allowlist-gate "{_LEAF_TOOLS}"']
    chat._aliases.update(cfg["aliases"])
    orig_input, quit_requested = mod._input, []

    def _headless(prompt: str = "") -> str:
        p = prompt.strip()
        if p.startswith("Add to main context?"):
            return "n"
        if p.startswith("[1] go on"):
            return "1"
        ans = orig_input(prompt)
        if p.startswith("Response interrupted") and ans.strip().lower().startswith("q"):
            quit_requested.append(True)
        return ans

    mod._input = _headless
    chat._agent_step_log = []
    try:
        chat._run_agent_loop("leaf", msgs, cfg["max_turns"], auto_exec=True, auto_apply=True,
                             use_procs=True, preplan=True)
    finally:
        mod._input = orig_input
        (chat._proc_active, chat._proc_before, chat._proc_gates,
         chat._proc_gates_post, chat._aliases) = saved
    if quit_requested:
        raise _dcode._StopGeneration()

    done = [c for _n, _s, c in getattr(chat, "_agent_step_log", []) if c and not c.startswith("[not finished")]
    replies = [m["content"] for m in msgs[1 + len(bed):] if m["role"] == "assistant"]
    # the step log is empty when the model wrote no numbered pre-plan (granite4.1:3b never did):
    # the DONE lines are then read from the replies — not the first one, written before
    # anything was read
    for r in replies[1:]:
        done += [m.strip().strip("*").strip() for m in _DONE_RE.findall(r)]
    done = list(dict.fromkeys(d for d in done if d))
    preplan = [m.group(1) for m in (_STEP_RE.match(l) for l in (replies[0] if replies else "").splitlines()) if m]
    return done, preplan, (replies[-1] if replies else "")


def too_big(preplan: list) -> bool:
    """A leaf whose pre-plan lists changes to make rather than things to look up."""
    changes = [p for p in preplan if _CHANGE_WORDS.search(p) and not _LOOK_WORDS.search(p)]
    return len(changes) >= _TOO_BIG


def undetected(texts: list) -> list:
    out = []
    for t in texts:
        out += [m.strip() for m in _UNDETECTED_RE.findall(t or "")]
    return list(dict.fromkeys(out))


def leaf_sections(text: str) -> dict:
    """The bullets of a leaf file's FOUND: and UNDETECTED: sections."""
    out, cur = {"FOUND": [], "UNDETECTED": []}, None
    for line in text.splitlines():
        head = line.strip().rstrip(":")
        if line.strip().endswith(":") and head in ("CONCRETE PLAN", "FOUND", "UNDETECTED"):
            cur = head
        elif cur in out and line.startswith("- "):
            out[cur].append(line[2:].strip())
    return out


def parse_verdict(reply: str):
    """-> ("yes" | "missing" | "wrong", N or None, step text). A reply with no VERDICT line
    counts as yes: nothing is changed on a guess."""
    m = _VERDICT_RE.search(reply or "")
    if not m:
        return "yes", None, ""
    n = int(m.group(2)) if m.group(2) else None
    return m.group(1).lower(), n, m.group(3).strip().strip("*").strip()


def _child_id(nid: str, k: int) -> str:
    return str(k) if nid == "0" else f"{nid}.{k}"


def _in_subtree(xid: str, cid: str) -> bool:
    return xid == cid or xid.startswith(cid + ".")


# ── the walk ────────────────────────────────────────────────────────────────

class _Run:
    def __init__(self, chat, root, goal, max_depth, replan_cap, leaves, bed=()):
        self.chat, self.root, self.goal, self.bed = chat, root, goal, list(bed)
        self.max_depth, self.replan_cap, self.leaves = max_depth, replan_cap, leaves
        self.state = _state(root)

    def _count(self, kind: str, nid: str) -> int:
        return self.state.setdefault(kind, {}).get(nid, 0)

    def _bump(self, kind: str, nid: str):
        self.state.setdefault(kind, {})[nid] = self._count(kind, nid) + 1
        _save_state(self.root, self.state)

    # files and state of a subtree, when a step is inserted or replaced
    def _drop(self, cid: str):
        for fn in _os.listdir(self.root):
            m = _re.match(r'^item_([\d.]+)(?:-leaf)?\.md$', fn)
            if m and _in_subtree(m.group(1), cid):
                _os.remove(_os.path.join(self.root, fn))
        for kind in ("judged", "replan", "split"):
            for k in [k for k in self.state.get(kind, {}) if _in_subtree(k, cid)]:
                del self.state[kind][k]

    def _move(self, old: str, new: str):
        for fn in sorted(_os.listdir(self.root)):
            m = _re.match(r'^item_([\d.]+)((?:-leaf)?\.md)$', fn)
            if m and _in_subtree(m.group(1), old):
                _os.rename(_os.path.join(self.root, fn),
                           _os.path.join(self.root, f"item_{new}{m.group(1)[len(old):]}{m.group(2)}"))
        for kind in ("judged", "replan", "split"):
            d = self.state.get(kind, {})
            for k in [k for k in d if _in_subtree(k, old)]:
                d[new + k[len(old):]] = d.pop(k)

    def node(self, nid: str, title: str, path: list, depth: int):
        """Plan nid and its subtree, then judge it against what its leaves found."""
        npath = _node_path(self.root, nid)
        text = _read(npath)
        if text:
            node = parse_node(text)
        else:
            print(f"{_TAG} plan {nid} {title}")
            node = _expand(self.chat, self.goal, path, title, depth, self.max_depth, [], self.bed)
            _write(npath, _node_text(nid, title, node))
        if not node["steps"]:
            self.leaf(nid, title, node, path, depth)
            return
        here = path + [(title, node["why"])]
        for k, step in enumerate(node["steps"], 1):
            self.node(_child_id(nid, k), step, here, depth + 1)
        self.judge(nid, title, node, path, depth)

    def _facts(self, nid: str, node: dict) -> str:
        """What the leaves under each sub-step found and did not find, for the judge."""
        out = []
        for k, step in enumerate(node["steps"], 1):
            cid = _child_id(nid, k)
            out.append(f"{k}. {step}")
            leaf = _read(_leaf_path(self.root, cid))
            if leaf:
                sec = leaf_sections(leaf)
                out += [f"   found: {f[:200]}" for f in sec["FOUND"][:8]]
                out += [f"   not found: {u[:200]}" for u in sec["UNDETECTED"]]
            elif _child_ids(self.root, cid):
                out.append(f"   (its own sub-steps: {self.state.get('judged', {}).get(cid, 'not judged')})")
        return "\n".join(out)

    def judge(self, nid: str, title: str, node: dict, path: list, depth: int):
        """One closed question to the planner over the leaves' facts: yes / missing N / wrong N.
        missing inserts a sub-step after N, wrong replans sub-step N; --replan times per node."""
        if not self.leaves or self.state.get("judged", {}).get(nid):
            return
        npath, here = _node_path(self.root, nid), path + [(title, node["why"])]
        while True:
            user = (f"Goal of the whole plan: {self.goal}\nStep: {title}\nCHECK: {node['check']}\n"
                    f"Sub-steps and what the readers of the code found:\n{self._facts(nid, node)}")
            verdict, n, new = parse_verdict(_ask(self.chat, _JUDGE_SYSTEM, user, f"judge {nid}", self.bed))
            steps = node["steps"]
            if verdict == "yes" or not new or n is None or not 0 <= n <= len(steps) \
                    or (verdict == "wrong" and n == 0):
                self.state.setdefault("judged", {})[nid] = "yes"
                break
            if self._count("replan", nid) >= self.replan_cap:
                self.state.setdefault("judged", {})[nid] = "not confirmed"
                self.state.setdefault("notes", {}).setdefault(nid, []).append(f"{verdict} {n}: {new}")
                break
            self._bump("replan", nid)
            print(f"{_TAG} judge {nid}: {verdict} {n} — {new}")
            if verdict == "missing":
                for k in range(len(steps), n, -1):           # make room: n+1 … → n+2 …
                    self._move(_child_id(nid, k), _child_id(nid, k + 1))
                steps.insert(n, new)
                k = n + 1
            else:
                self._drop(_child_id(nid, n))
                steps[n - 1] = new
                k = n
            _save_state(self.root, self.state)
            _write(npath, _node_text(nid, title, node))
            self.node(_child_id(nid, k), new, here, depth + 1)
        _save_state(self.root, self.state)

    def leaf(self, nid: str, title: str, node: dict, path: list, depth: int):
        lpath = _leaf_path(self.root, nid)
        if not self.leaves or _read(lpath):
            return
        print(f"{_TAG} leaf {nid} {title} — reading the code")
        q = _LEAF_QUESTION.format(goal=self.goal, path=" › ".join(t for t, _ in path) or "(top)",
                                  title=title, what=node["what"], check=node["check"])
        done, preplan, last = _run_leaf_agent(self.chat, q, self.bed)
        missed = undetected(done + [last])
        concrete = [l for l in (last or "").splitlines()
                    if not _UNDETECTED_RE.match(l) and not l.lstrip().startswith("ACTION:")]
        body = ["CONCRETE PLAN:"] + concrete if "\n".join(concrete).strip() else []
        body += ["FOUND:"] + [f"- {d}" for d in done if not _UNDETECTED_RE.match(d)]
        if missed:
            body += ["UNDETECTED:"] + [f"- {u}" for u in missed]
        _write(lpath, "\n".join([f"# {title}"] + body))
        if too_big(preplan) and depth < self.max_depth and self._count("split", nid) < 1:
            self._bump("split", nid)
            print(f"{_TAG} leaf {nid} is bigger than one step — expanding it")
            _os.remove(lpath)
            facts = [d for d in done if d] or [f"pre-plan: {p}" for p in preplan]
            node2 = _expand(self.chat, self.goal, path, title, depth, self.max_depth, facts, self.bed)
            if node2["steps"]:
                _write(_node_path(self.root, nid), _node_text(nid, title, node2))
                self.node(nid, title, path, depth)


# ── the bedding (--ctx) ─────────────────────────────────────────────────────

_ROLE_RE = _re.compile(r'^=== (user|assistant|system) ===\n', _re.MULTILINE)


def find_bedding(name: str) -> str:
    """A file as given, else .1bcoder/ctx/<name>[.txt|.md], else a /proj folder's <name>."""
    cands = [name]
    for d in [_os.path.join(".1bcoder", "ctx")] + sorted(
            _os.path.join(".1bcoder", "projects", k) for k in
            (_os.listdir(_os.path.join(".1bcoder", "projects"))
             if _os.path.isdir(_os.path.join(".1bcoder", "projects")) else [])):
        cands += [_os.path.join(d, name + ext) for ext in ("", ".txt", ".md")]
    return next((c for c in cands if _os.path.isfile(c)), "")


def load_bedding(path: str) -> list:
    """The bedding as messages: a saved context (=== user === / === assistant === blocks) as
    its own conversation, any other file (a markdown write-up) as one user message. A system
    block is kept as a user message: the flow's own system prompt stays the only one."""
    text = _read(path)
    parts = _ROLE_RE.split(text)
    if len(parts) < 3:
        return [{"role": "user", "content": f"[project context]\n{text.strip()}"}] if text.strip() else []
    msgs = []
    for role, body in zip(parts[1::2], parts[2::2]):
        if body.strip():
            msgs.append({"role": "assistant" if role == "assistant" else "user", "content": body.strip()})
    return msgs


# ── flatten ─────────────────────────────────────────────────────────────────

def _child_ids(root: str, nid: str) -> list:
    pre = "" if nid == "0" else nid + "."
    ids = []
    for fn in _os.listdir(root):
        m = _re.match(r'^item_([\d.]+)\.md$', fn)
        if m and m.group(1).startswith(pre):
            rest = m.group(1)[len(pre):]
            if rest and "." not in rest:
                ids.append(m.group(1))
    return sorted(ids, key=lambda s: [int(x) for x in s.split(".")])


def compose(root: str) -> str:
    """The tree -> plan.md: the root's WHY / WHAT / CHECK and the outline as context,
    one '## N.' step per leaf (its place, WHAT, CHECK and what the leaf found)."""
    top = _read(_node_path(root, "0"))
    if not top:
        return ""
    rnode, st = parse_node(top), _state(root)
    out = [f"# Plan: {_title_of(top)}", "### Why", rnode["why"], "### What", rnode["what"],
           "### Check", rnode["check"], "### Outline"]
    leaves = []

    def walk(nid, trail, indent):
        for cid in _child_ids(root, nid):
            text = _read(_node_path(root, cid))
            title, node = _title_of(text), parse_node(text)
            out.append(f"{'  ' * indent}- {cid} {title}")
            if _child_ids(root, cid):
                walk(cid, trail + [f"{cid} {title}"], indent + 1)
            else:
                leaves.append((cid, title, node, trail))
    walk("0", [], 0)
    if not leaves:                                   # a root with no STEPS: the plan is one step
        leaves.append(("0", _title_of(top), rnode, []))
    notes = st.get("notes", {})
    if notes:
        out.append("### Notes")
        out += [f"- {nid}: {n}" for nid, ns in notes.items() for n in ns]
    for n, (cid, title, node, trail) in enumerate(leaves, 1):
        out.append(f"## {n}. {title}")
        if trail:
            out.append("Part of: " + " › ".join(trail))
        out += [f"What: {node['what']}", f"Check: {node['check']}"]
        found = _read(_leaf_path(root, cid))
        if found:
            # a heading in the leaf's own text would cut the step in two for the iterator
            out += [_re.sub(r'^\s*#+\s*(.*)$', r'**\1**', l) for l in found.splitlines()[1:]]
    text = "\n".join(out) + "\n"
    _write(_os.path.join(root, "plan.md"), text)
    return text


# ── entry ───────────────────────────────────────────────────────────────────

def _flag(args: str, name: str, default=None):
    m = _re.search(rf'--{name}\s+(\S+)', args)
    if not m:
        return args, default
    return (args[:m.start()] + args[m.end():]).strip(), m.group(1)


def run(chat, args: str):
    args = (args or "").strip()
    if not args:
        print(__doc__)
        return
    if args.startswith("compose"):
        name = args[len("compose"):].strip()
        root = _root(name)
        if not name or not _os.path.isfile(_node_path(root, "0")):
            print(f"{_TAG} no plan named {name!r} under .1bcoder/planMD/")
            return
        compose(root)
        print(f"{_TAG} written {_os.path.join(root, 'plan.md')}")
        return

    args, name = _flag(args, "name")
    args, depth = _flag(args, "depth", "3")
    args, cap = _flag(args, "replan", "2")
    args, ctx_name = _flag(args, "ctx")
    bed = []
    if ctx_name:
        ctx_path = find_bedding(ctx_name)
        if not ctx_path:
            print(f"{_TAG} no bedding {ctx_name!r} (a file, .1bcoder/ctx/, or a /proj folder)")
            return
        bed = load_bedding(ctx_path)
        size = sum(len(m["content"]) for m in bed) // 4
        budget = int(getattr(chat, "num_ctx", 8192) or 8192)
        print(f"{_TAG} bedding: {ctx_path}  (~{size} tokens, {len(bed)} message(s))")
        if size > budget // 3:
            print(f"{_TAG} warning: the bedding takes over a third of the context ({budget}) — "
                  f"little room is left for the plan")
    leaves = not _re.search(r'--no-leaves\b', args)
    goal = _re.sub(r'--no-leaves\b', '', args).strip().strip('"').strip()
    if goal.startswith("@"):
        goal = _read(goal[1:]).strip()
        if not goal:
            print(f"{_TAG} cannot read the task file {args.strip()[1:]!r}")
            return
    if not goal or not str(depth).isdigit() or not str(cap).isdigit():
        print(__doc__)
        return
    root = _root(name or _slug(goal))
    _os.makedirs(root, exist_ok=True)
    print(f"{_TAG} plan: {root}  depth {depth}  replan {cap}" + ("" if leaves else "  (no leaves)"))

    r = _Run(chat, root, goal, int(depth), int(cap), leaves, bed)
    try:
        r.node("0", goal.splitlines()[0], [], 0)
    except _dcode._StopGeneration:
        print(f"{_TAG} stopped — run the same command again to go on")
        return
    compose(root)
    print(f"{_TAG} done: {_os.path.join(root, 'plan.md')}")
    print(f"{_TAG} run it:  /agent <task> file: {_os.path.relpath(_os.path.join(root, 'plan.md'))}")
