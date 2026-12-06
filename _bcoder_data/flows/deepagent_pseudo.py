"""deepagent_pseudo — the idea of a plan's files, spec by spec: text mixed with code (the author,
2026-11-10/11). Not meant to compile: meant to be understood -- later a model rewrites the idea in
the target language (Java, Rust, Go, ...).

After deepagent_spec, for every spec in order, TWO calls:
  1. the plan of the spec (deepagent_tdd/pseudo_plan.txt): TREE: the folders and files this spec
     adds or changes; READ: the files already there it must see (a file it changes, a file whose
     functions it calls) -- written so far, or of the existing project;
  2. the files (deepagent_tdd/pseudo_files.txt): Python shows every READ file and every TREE file
     already written -- whole, or as an outline (its headings and the lines that name a definition)
     when too long; the model writes, for each file of the TREE, only what THIS spec adds or changes,
     in words and code as it sees fit, one "== <path>" section per file.

Each spec gets its own section in each file (variant 1, the author, 2026-11-11): Python writes the
answer under a line "## spec <id>" -- appended to a file already there, or as the start of a new
file; nothing is parsed or merged (merging definitions by name broke text mixed with code). A file
is the story of its unit: what each spec added; a definition a spec changes appears again in that
spec's section, the later one counts. --redo of a spec replaces its own section only.

Both calls read: the plan's contract and facts, the specs' contract and facts
(_agreement.spec_context), the existing project's tree (--project, read only; else the folder saved
by alkonost / deepagent_spec), the tree of what was written so far (/tree), any --read file, and the
spec itself.

    TREE:
    template/
     - a1.html
    model/
     - order.py
    config.py

    == template/a1.html
    The main page and the user's profile ...

Rules Python keeps:
  - a path is relative, inside the output folder, with no ".." and no part starting with "." (the
    pantheon's no-dot-paths rule); a section naming only a file name ("== a1.html") is matched to
    the one tree / written file of that name;
  - a file of the tree with no section is created empty (an __init__.py), never emptied;
  - an answer that only copies what a file already holds adds nothing: asked once more (NOTHING);
  - --paranoid: before a file is overwritten its copy is kept as 1bcoder's /bkup keeps one --
    <file>.bkup, an older copy moved to <file>.bkup(1), (2) ... nothing deleted; the copies are not
    shown (not in /tree, not to the model);
  - --check: the old call check ("calls <file>: <name>(" against that file) -- off by default, the
    author does not trust it on text mixed with code;
  - the files go to .1bcoder/pseudo/<plan>/ (--out DIR to choose; a real project's files are never
    written: --project is only read).

State: .1bcoder/pseudo/<plan>/_pseudo.json {spec id: [files]} -- resumable; --redo writes a spec again.
Prompts: deepagent_tdd/pseudo_plan.txt, pseudo_files.txt (a copy in .1bcoder/ or ~/.1bcoder/ wins).

Usage:
  /flow deepagent_pseudo <plan> [--spec ID] [--max N] [--redo] [--out DIR] [--project DIR]
                         [--read FILE ...] [--check] [--paranoid] [--noagreement]
  <plan>  the plan's name (its specs in .1bcoder/spec/<plan>/); last = the newest plan
"""
import json as _json
import os as _os
import re as _re


def _load(name: str):
    import importlib.util as _iu
    here = _os.path.dirname(_os.path.abspath(__file__))
    spec = _iu.spec_from_file_location("_dps_" + name, _os.path.join(here, name + ".py"))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_ds = _load("deepagent_spec")
_ag = _ds._ag
STATE_FILE = "_pseudo.json"
PLAN_SYSTEM = "You name the files a part of a project adds or changes. Output only TREE and READ."
SYSTEM = "You write the files of a project in pseudocode. Output only the files."
# the prompt's own example: never a file of the project
# the prompts' example is abstract now (folder1/folder1.1/my_file1.1.1.py): a model copying its shape
# does no harm (the author, 2026-11-11), so no path is refused for being the example's. The concrete
# one before it (library/loan.py) was refused here; qwen3:1.7b still put a stock app into library/.
_EXAMPLE_PATHS = set()


# ── the answer ───────────────────────────────────────────────────────────────

_SEC_RE = _re.compile(r"^\s*(?:#+\s*)?==+\s*`?\s*([^`=]+?)\s*`?\s*=*\s*$")
_TREE_RE = _re.compile(r"^\s*(?:#+\s*)?[*_]*TREE[*_]*\s*:?\s*[*_]*\s*$", _re.IGNORECASE)   # **TREE:** too
_READ_RE = _re.compile(r"^\s*(?:#+\s*)?[*_]*READ[*_]*\s*(?::[*_]*\s*(.*?))?\s*$", _re.IGNORECASE)   # not README.md


def safe_path(p: str) -> str:
    """'' when the path may not be written: absolute, '..', a dot part, empty."""
    p = (p or "").strip().strip("`'\"*").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or p.startswith("/") or _re.match(r"^[A-Za-z]:", p):
        return ""
    parts = [x for x in p.split("/") if x]
    if any(x == ".." or x.startswith(".") for x in parts) or _re.search(r'[<>:"|?*\s]', p):
        return ""
    return "/".join(parts) + ("/" if p.endswith("/") else "")


def parse_tree(lines: list) -> tuple:
    """(folders, files) of a TREE block: 'name/' a folder, '- name' a file under the folder above it
    (by indentation), 'a/b.py' a path as written."""
    folders, files, stack = [], [], []   # stack: [[indent, folder path, indent of its children]]
    for raw in lines:
        if not raw.strip():
            continue
        # the indent counts spaces and tree-drawing marks ("│   ├── a.py"), not the bullet
        indent = len(_re.match(r"^[\s│├└─|`]*", raw).group(0))
        text = raw[indent:]
        bullet = bool(_re.match(r"^[-*+]\s+", text))
        text = _re.sub(r"^[-*+]\s+", "", text).strip().strip("`")
        text = text.split("  #", 1)[0].split(" -- ", 1)[0].strip()
        if not text:
            continue
        # "a1.html  (the main page)" -> a1.html; a line of prose is no file
        first, _, rest = text.partition(" ")
        if rest and not ("." in first or first.endswith("/")):
            continue
        text = first.rstrip(":,;")
        # a "- name" at a folder's own indent belongs to it ("template/" then "- a.html"), unless
        # that folder's children were indented deeper (then it is the folder's sibling)
        while stack and (stack[-1][0] > indent or (stack[-1][0] == indent and (
                not bullet or (stack[-1][2] is not None and stack[-1][2] > indent)))):
            stack.pop()
        base = stack[-1][1] if stack else ""
        if stack and stack[-1][2] is None:
            stack[-1][2] = indent
        path = safe_path(base + text if base and "/" not in text.rstrip("/") else text)
        if not path:
            continue
        if path.endswith("/"):
            folders.append(path.rstrip("/"))
            stack.append([indent, path, None])
        else:
            files.append(path)
    return folders, files


def parse(reply: str) -> tuple:
    """(folders, tree files, {path as written: content}, refused paths)."""
    lines = (reply or "").splitlines()
    tree_lines, sections, order, cur, in_tree, refused = [], {}, [], None, False, []
    for line in lines:
        m = _SEC_RE.match(line)
        if m and not _TREE_RE.match(line):
            name = m.group(1).strip()
            p = safe_path(name)
            if not p or p.endswith("/"):
                refused.append(name)
                cur = None
                continue
            cur = p
            if cur not in sections:
                sections[cur] = []
                order.append(cur)
            in_tree = False
            continue
        if _TREE_RE.match(line):
            in_tree, cur = True, None
            continue
        if in_tree and _READ_RE.match(line):
            in_tree = False
            continue
        if in_tree:
            tree_lines.append(line)
        elif cur is not None:
            sections[cur].append(line)
    folders, files = parse_tree(tree_lines)
    out = {}
    for p in order:
        body = "\n".join(sections[p]).strip("\n")
        m = _re.match(r"^\s*```[^\n]*\n(.*?)\n?```\s*$", body, _re.S)     # one fence around a file
        out[p] = (m.group(1) if m else body).rstrip() + "\n"
    return folders, files, out, refused


def parse_plan(reply: str) -> tuple:
    """The first call's answer -> (folders, tree files, files to read)."""
    lines = (reply or "").splitlines()
    tree, reads, where = [], [], None
    for line in lines:
        if _TREE_RE.match(line):
            where = "tree"
            continue
        m = _READ_RE.match(line)
        if m:
            where = "read"
            rest = (m.group(1) or "").strip()
            if rest:
                reads.append(rest)
            continue
        if _SEC_RE.match(line):                # the files themselves began: the plan is over
            where = None
            continue
        if where == "tree":
            tree.append(line)
        elif where == "read" and line.strip():
            reads.append(line)
    folders, files = parse_tree(tree)
    # READ may come as a list of paths or as a tree of its own (ministral-3:3b wrote one)
    reads = [r for r in reads if not _re.fullmatch(r"(?i)\s*(?:[-*+]\s+)?(?:none\.?|n/a)\s*", r)]
    got = []
    for p in parse_tree(reads)[1]:
        if p not in got:
            got.append(p)
    return folders, files, got


# ── backups (--paranoid): the same copies as 1bcoder's /bkup save ────────────

_BKUP_RE = _re.compile(r"\.bkup(?:\(\d+\))?$")
PARANOID = {"on": False}


def bkup(full: str) -> str:
    """A copy of the file before it is overwritten, as /bkup save makes one: <file>.bkup, an older
    copy moved to <file>.bkup(n); nothing deleted. '' when there is no file."""
    import shutil as _sh
    if not _os.path.isfile(full):
        return ""
    b = full + ".bkup"
    if _os.path.isfile(b):
        n = 1
        while _os.path.isfile(f"{b}({n})"):
            n += 1
        _os.rename(b, f"{b}({n})")
    _sh.copy2(full, b)
    return b


def keep(full: str) -> None:
    """--paranoid: back the file up before it is written over or removed."""
    if PARANOID["on"]:
        bkup(full)


# ── what the model reads ─────────────────────────────────────────────────────

def _walk(out_dir: str) -> list:
    got = []
    if not _os.path.isdir(out_dir):
        return got
    for d, dirs, fs in _os.walk(out_dir):
        dirs[:] = sorted(x for x in dirs if not x.startswith("."))
        for f in sorted(fs):
            if f.startswith(".") or (d == out_dir and f == STATE_FILE) or _BKUP_RE.search(f):
                continue
            got.append(_os.path.relpath(_os.path.join(d, f), out_dir).replace("\\", "/"))
    return got


def tree_text(out_dir: str) -> str:
    files = _walk(out_dir)
    if not files:
        return "(nothing written yet)"
    lines, seen = [], set()
    for f in files:
        parts = f.split("/")
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            if d not in seen:
                seen.add(d)
                lines.append("  " * (i - 1) + parts[i - 1] + "/")
        lines.append("  " * (len(parts) - 1) + parts[-1])
    return "\n".join(lines)


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def files_to_show(out_dir: str, project_dir: str, tree_files: list, reads: list, chars: int) -> tuple:
    """([(path, text)] written so far, [(path, text)] of the existing project, [left out]): the TREE
    files already written (the model changes them: it must see them) first, then the READ files --
    written so far, else of the project; a bare file name matched to the one file of that name."""
    written = _walk(out_dir)
    project = []
    if project_dir and _os.path.isdir(project_dir):
        project = _walk(project_dir)
    ours, theirs, left, size = [], [], [], 0
    wanted = [f for f in tree_files if f in written] + reads
    for name in dict.fromkeys(wanted):
        path, base = _match(name, written), None
        if path in written:
            base, box = out_dir, ours
        else:
            path = _match(name, project)
            if path in project:
                base, box = project_dir, theirs
        if base is None or any(p == path for p, _t in ours + theirs):
            continue
        text = _read(_os.path.join(base, path))
        if size + len(text) + len(path) + 8 > chars:
            text = outline(text)               # too long: what it holds, by name
            left.append(path)
            if size + len(text) + len(path) + 8 > chars:
                continue
        box.append((path, text))
        size += len(text) + len(path) + 8
    return ours, theirs, left


_DEF_LINE = _re.compile(r"^(?:#|==|@|<[A-Za-z/]|(?:async\s+)?(?:def|class|function|func|fn|interface|struct|"
                        r"enum|type|const|let|var|public|private|protected|static)\b|"
                        r"[A-Za-z_][\w.]*\s*(?:\(|=(?!=)))")


def outline(text: str, max_lines: int = 80) -> str:
    """A file too long to show whole: its first line, its headings ("## spec ..." too) and the
    lines at the outer indent that name a definition -- what is there and how it is called. Words
    only, no parser of any language."""
    lines = (text or "").splitlines()
    keep = [lines[0]] if lines else []
    for line in lines[1:]:
        if line[:1] not in " \t" and _DEF_LINE.match(line.strip()):
            keep.append(line.rstrip())
        if len(keep) >= max_lines:
            keep.append("...")
            break
    return "(an outline: the file is too long to show whole)\n" + "\n".join(keep)


def _spec_files(spec_dir: str) -> list:
    """[(spec id, path)] in id order."""
    if not _os.path.isdir(spec_dir):
        return []
    got = []
    for f in _os.listdir(spec_dir):
        m = _re.match(r"^spec_([\d.]+)\.md$", f)
        if m:
            got.append((m.group(1), _os.path.join(spec_dir, f)))
    got.sort(key=lambda x: tuple(int(p) for p in x[0].split(".") if p))
    return got


def _common(spec_text: str, out_dir: str, adir: str, budget: int, project_dir: str, reads: list) -> list:
    parts = []
    agreed = _ag.spec_context(adir, spec_text[:800], int(budget * 0.25)) if adir else ""
    if agreed:
        parts.append(agreed)
    if project_dir:
        parts.append("The existing project (read only, already there):\n" + _ds._project_tree(project_dir))
    for r in reads or []:
        if _os.path.isfile(r):
            parts.append(f"A file of the project, {r}:\n{_read(r)[:int(budget * 0.1)]}")
    parts.append("The files written so far (/tree):\n" + tree_text(out_dir))
    return parts


def plan_prompt(spec_id: str, spec_text: str, out_dir: str, adir: str, budget: int,
                project_dir: str = "", reads: list = None) -> str:
    """The first call: which files, which to read."""
    parts = _common(spec_text, out_dir, adir, budget, project_dir, reads)
    parts.append(_ds._prompt_text("pseudo_plan"))
    parts.append(f"The spec {spec_id}:\n{spec_text[:int(budget * 0.3)]}")
    return "\n\n".join(parts)


def files_prompt(spec_id: str, spec_text: str, out_dir: str, adir: str, budget: int,
                 tree_files: list, to_read: list, project_dir: str = "", reads: list = None) -> tuple:
    """The second call. -> (prompt, the written files shown, the files shown only as an outline)."""
    parts = _common(spec_text, out_dir, adir, budget, project_dir, reads)
    ours, theirs, left = files_to_show(out_dir, project_dir, tree_files, to_read, int(budget * 0.35))
    if ours:
        parts.append("Written so far (write only what this spec adds or changes in them):\n\n" +
                     "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in ours))
    if theirs:
        parts.append("Of the existing project (read only):\n\n" +
                     "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in theirs))
    parts.append("The files of this spec (write every one):\n" + "\n".join(f"- {f}" for f in tree_files))
    parts.append(_ds._prompt_text("pseudo_files"))
    parts.append(f"The spec {spec_id}:\n{spec_text[:int(budget * 0.25)]}")
    return "\n\n".join(parts), [p for p, _t in ours], left


# ── writing ──────────────────────────────────────────────────────────────────

def _match(name: str, known: list) -> str:
    """A section naming only a file name -> the one known path of that name."""
    if name in known or "/" in name:
        return name
    hits = [k for k in known if _os.path.basename(k) == name]
    return hits[0] if len(hits) == 1 else name


def _section_re(spec_id: str):
    return _re.compile(r"^## spec " + _re.escape(spec_id) + r"\s*$", _re.MULTILINE)


def put_section(old: str, spec_id: str, body: str) -> str:
    """The file with the spec's own section: replaced when it is there already (--redo), else
    appended; a new file starts with it."""
    head = f"## spec {spec_id}"
    block = f"{head}\n{body.strip()}\n"
    if not (old or "").strip():
        return block
    m = _section_re(spec_id).search(old)
    if m:
        nxt = _re.compile(r"^## spec \S+\s*$", _re.MULTILINE).search(old, m.end())
        end = nxt.start() if nxt else len(old)
        return (old[:m.start()] + block + ("\n" + old[end:] if nxt else "")).rstrip() + "\n"
    return old.rstrip() + "\n\n" + block


def _norm(text: str) -> str:
    return " ".join((text or "").split())


def _copied(old: str, body: str) -> bool:
    """The answer only holds what the file holds already (a copy of what was shown)."""
    b = _norm(body)
    return bool(b) and b in _norm(old)


def write(out_dir: str, spec_id: str, reply: str, shown: list, spec_text: str = "",
          plan: tuple = None) -> dict:
    """Make the folders, put each file's section under "## spec <id>" (`plan` = the first call's
    (folders, files): its TREE counts with the reply's own). -> {"written", "added", "unchanged",
    "created", "refused"}: written = a new file, added = a section in a file already there,
    unchanged = the answer only copied the file."""
    folders, tree_files, sections, refused = parse(reply)
    if plan:
        folders = list(dict.fromkeys(plan[0] + folders))
        tree_files = list(dict.fromkeys(plan[1] + tree_files))
    before = set(_walk(out_dir))
    known = list(dict.fromkeys(tree_files + sorted(before)))
    low = (spec_text or "").lower()
    res = {"written": [], "added": [], "unchanged": [], "created": [], "refused": refused}
    for d in folders:
        _os.makedirs(_os.path.join(out_dir, d), exist_ok=True)
    for name, body in sections.items():
        path = _match(name, known)
        if path in _EXAMPLE_PATHS and "loan" not in low:
            res["refused"].append(f"{path} (the prompt's own example)")
            continue
        if not body.strip():
            continue
        full = _os.path.join(out_dir, path)
        _os.makedirs(_os.path.dirname(full) or out_dir, exist_ok=True)
        old = _read(full) if path in before else ""
        mine = _section_re(spec_id).search(old)
        if old.strip() and not mine and _copied(old, body):
            res["unchanged"].append(path)
            continue
        keep(full)
        with open(full, "w", encoding="utf-8") as f:
            f.write(put_section(old, spec_id, body))
        res["added" if old.strip() else "written"].append(path)
    for path in tree_files:
        full = _os.path.join(out_dir, path)
        if path not in sections and not _os.path.exists(full) and path not in _EXAMPLE_PATHS:
            _os.makedirs(_os.path.dirname(full) or out_dir, exist_ok=True)
            open(full, "w", encoding="utf-8").close()
            res["created"].append(path)
    return res
# ── the call check: "calls <file>: <name>(" against that file ────────────────

CALL_TRIES = 2
BROKEN_FILE = "_broken.json"
_CALL_RE = _re.compile(r"\bcalls?\s+`?([\w./\\-]+\.\w+)`?\s*[:>-]+\s*`?(?:[A-Za-z_]\w*\.)?([A-Za-z_]\w*)\s*\(",
                       _re.IGNORECASE)
WRONG_CALL = ("WRONG CALL: CHECK IT AGAINST THE FILE IT CALLS. Write the definitions that make these "
              "calls again, each whole, with the calls fixed -- call only what the file defines, by its "
              "own name (or add the missing definition to the file it calls):")
NOTHING = ("NOTHING CHANGED: your answer only copied what the files hold already, but this spec asks for "
           "more. Read the spec again and write only what it adds or changes in each file.")


def defines(text: str, name: str) -> bool:
    """Does a pseudocode file define `name`: a line that starts with it (after list marks and up to
    two words such as def / function / async / static, or Class.) and opens a bracket; a constant
    `NAME =` too. Words only -- no parser of any language."""
    rx = _re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:[A-Za-z_]\w*\s+){0,2}(?:[A-Za-z_]\w*\.)?"
                     + _re.escape(name) + r"\s*(?:\(|=|:)", _re.MULTILINE)
    return bool(rx.search(text or ""))


def check_calls(out_dir: str, project_dir: str, files: list) -> list:
    """[{caller, target, name, raw, why}] of the calls in these files that the file they name does
    not define. A file not written yet (a later spec) is not judged."""
    written = _walk(out_dir)
    project = _walk(project_dir) if project_dir and _os.path.isdir(project_dir) else []
    wrong = []
    for caller in files:
        full = _os.path.join(out_dir, caller)
        if not _os.path.isfile(full):
            continue
        for m in _CALL_RE.finditer(_read(full)):
            target, name = safe_path(m.group(1)), m.group(2)
            if not target:
                continue
            path, base = _match(target, written), out_dir
            if path not in written:
                path, base = _match(target, project), project_dir
                if path not in project:
                    continue
            if not defines(_read(_os.path.join(base, path)), name):
                wrong.append({"caller": caller, "target": path, "name": name, "raw": m.group(0).rstrip("("),
                              "why": f"{path} defines no {name}"})
    return wrong


def fix_prompt(spec_id: str, spec_text: str, out_dir: str, adir: str, budget: int,
               project_dir: str, wrong: list) -> tuple:
    """The callers and the files they call, whole, and the wrong calls. -> (prompt, callers shown)."""
    callers = list(dict.fromkeys(w["caller"] for w in wrong))
    targets = list(dict.fromkeys(w["target"] for w in wrong if w["target"] not in callers))
    parts = _common(spec_text, out_dir, adir, budget, project_dir, [])
    ours, theirs, _left = files_to_show(out_dir, project_dir, callers, targets, int(budget * 0.45))
    if ours:
        parts.append("Written so far, whole:\n\n" + "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in ours))
    if theirs:
        parts.append("Of the existing project (read only):\n\n" +
                     "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in theirs))
    parts.append(WRONG_CALL + "\n" + "\n".join(f"- {w['caller']}: {w['raw']}( -- {w['why']}" for w in wrong))
    parts.append("Answer with the fixed definitions, each file under its line \"== <path>\":\n"
                 + "\n".join(f"- {c}" for c in callers))
    return "\n\n".join(parts), callers


# ── the flow ─────────────────────────────────────────────────────────────────

def _flags(args: str):
    def take(rx, default=None):
        nonlocal args
        m = _re.search(rx, args)
        if not m:
            return default
        args = (args[:m.start()] + args[m.end():]).strip()
        return next((g for g in m.groups() if g), "") if m.groups() else True
    check = bool(take(r"--check\b"))
    PARANOID["on"] = bool(take(r"--paranoid\b"))
    spec = take(r"--spec\s+(\S+)")
    mx = take(r"--max\s+(\d+)")
    redo = bool(take(r"--redo\b"))
    out = take(r'--out\s+(?:"([^"]+)"|(\S+))')
    project = take(r'--project\s+(?:"([^"]+)"|(\S+))')
    reads = []
    while True:
        r = take(r'--read\s+(?:"([^"]+)"|(\S+))')
        if not r:
            break
        reads.append(r)
    args = _re.sub(r"--yes\b|(?<!\S)-y\b", "", args).strip()
    return args, spec, int(mx) if mx else 0, redo, out, project, reads, check


def run(chat, args: str):
    args = _ag.configure((args or "").strip(), chat)
    name, only, mx, redo, out, project, reads, check = _flags(args)
    if not name:
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_pseudo <plan> [--spec ID] [--max N] "
              "[--redo] [--out DIR] [--project DIR] [--read FILE]")
        return
    plan_dir = _ag.plan_path(name)
    plan = _os.path.basename(plan_dir.rstrip("/\\"))
    root = _os.path.join(_os.getcwd(), ".1bcoder")
    spec_dir = _os.path.join(root, "spec", plan)
    specs = _spec_files(spec_dir)
    if not specs:
        print(f"[deepagent_pseudo] no specs in {spec_dir} -- /flow deepagent_spec {plan} first")
        return
    out_dir = _os.path.abspath(out or _os.path.join(root, "pseudo", plan))
    _os.makedirs(out_dir, exist_ok=True)
    adir = _ag.dir_for(plan_dir) if _ag.STATE["on"] else ""
    if not project and adir:                       # the folder alkonost / deepagent_spec saved
        try:
            with open(_os.path.join(adir, "spec_inputs.json"), encoding="utf-8") as f:
                project = (_json.load(f) or {}).get("project_dir") or ""
        except (OSError, ValueError, AttributeError):
            project = ""
    state_path = _os.path.join(out_dir, STATE_FILE)
    broken_path = _os.path.join(out_dir, BROKEN_FILE)
    done, broken = {}, {}
    for path_, box in ((state_path, done), (broken_path, broken)):
        try:
            with open(path_, encoding="utf-8") as f:
                box.update(_json.load(f) or {})
        except (OSError, ValueError, TypeError):
            pass
    budget = int((int(getattr(chat, "num_ctx", 0) or 8192)) * 3.5 * 0.7)
    print(f"[deepagent_pseudo] plan {plan}: {len(specs)} spec(s) -> {out_dir}")
    n = 0
    for sid, path in specs:
        if only and sid != only:
            continue
        if sid in done and not redo:
            continue
        if mx and n >= mx:
            print(f"[deepagent_pseudo] --max {mx} reached")
            break
        n += 1
        text = _read(path)
        prompt = plan_prompt(sid, text, out_dir, adir, budget, project, reads)
        print(f"\n[deepagent_pseudo] === spec {sid}: its files ({len(prompt)} chars of prompt) ===")
        answer = chat._stream_chat([{"role": "system", "content": PLAN_SYSTEM},
                                    {"role": "user", "content": prompt}]) or ""
        folders, tree_files, to_read = parse_plan(answer)
        tree_files = [f for f in tree_files if f not in _EXAMPLE_PATHS or "loan" in text.lower()]
        if not tree_files:
            print(f"  [{sid}] no TREE in the answer -- skipped, not marked done")
            continue
        prompt, shown, left = files_prompt(sid, text, out_dir, adir, budget, tree_files, to_read,
                                           project, reads)
        print(f"[deepagent_pseudo] === spec {sid}: {len(tree_files)} file(s), {len(shown)} shown"
              f"{', as an outline (too long): ' + ', '.join(left) if left else ''} ({len(prompt)} chars) ===")
        reply = chat._stream_chat([{"role": "system", "content": SYSTEM},
                                   {"role": "user", "content": prompt}]) or ""
        if not reply.strip():
            print(f"  [{sid}] empty answer -- skipped")
            continue
        res = write(out_dir, sid, reply, shown, text, (folders, tree_files))
        if not (res["written"] or res["added"] or res["created"]) and res["unchanged"]:
            # it gave back the files as they were: the spec added nothing -- once more, told so
            print(f"  [{sid}] nothing changed in {', '.join(res['unchanged'])} -- asked again")
            reply = chat._stream_chat([{"role": "system", "content": SYSTEM},
                                       {"role": "user", "content": prompt + "\n\n" + NOTHING}]) or ""
            res2 = write(out_dir, sid, reply, shown, text, (folders, tree_files))
            for key in ("written", "added", "created", "refused"):
                res[key] += res2[key]
            res["unchanged"] = res2["unchanged"]
        for key in ("written", "added", "unchanged", "created"):
            for p in res[key]:
                print(f"  {key:9s} {p}")
        for p in res["refused"]:
            print(f"  refused   {p}  (absolute, '..', a dot part, or the example)")
        if not (res["written"] or res["added"] or res["created"]):
            print(f"  [{sid}] nothing written -- not marked done")
            continue
        mine = sorted(set(res["written"] + res["added"]))
        for attempt in range(1, (CALL_TRIES if check else 0) + 1):
            wrong = check_calls(out_dir, project, mine)
            if not wrong:
                break
            for w in wrong:
                print(f"  WRONG CALL ({attempt}/{CALL_TRIES}) {w['caller']}: {w['raw']} -- {w['why']}")
            prompt, fix_shown = fix_prompt(sid, text, out_dir, adir, budget, project, wrong)
            reply = chat._stream_chat([{"role": "system", "content": SYSTEM},
                                       {"role": "user", "content": prompt}]) or ""
            fixed = write(out_dir, sid, reply, fix_shown, text)
            for p in fixed["written"] + fixed["added"]:
                print(f"  fixed     {p}")
        else:
            wrong = check_calls(out_dir, project, mine) if check else []
        if wrong:
            broken[sid] = [f"{w['caller']}: {w['raw']} -- {w['why']}" for w in wrong]
        else:
            broken.pop(sid, None)
        with open(broken_path, "w", encoding="utf-8") as f:
            _json.dump(broken, f, ensure_ascii=False, indent=1)
        done[sid] = sorted(set(res["written"] + res["added"] + res["created"]))
        with open(state_path, "w", encoding="utf-8") as f:
            _json.dump(done, f, ensure_ascii=False, indent=1)
    print(f"\n[deepagent_pseudo] {n} spec(s) this run; {len(done)} of {len(specs)} done -> {out_dir}")
