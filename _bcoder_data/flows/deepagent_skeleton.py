"""deepagent_skeleton — specs -> a program skeleton: files in their places, every
type and function declared, comments saying what each must do, no logic.

Steps 1-2 of the TDD chain (simrgl concepts/DEEPAGENT_TDD.md):
deepagent_tree_md -> deepagent_spec -> [structure -> skeleton] -> deepagent_tdd
-> red check -> deepagent_coder.

Every body is the module's STUB statement carrying the fixed marker
TDD_STUB_NOT_IMPLEMENTED: the red check later tells "fails because the code is
not written yet" (marker in the runner's output) from "the test is broken" (no
marker) in any language, without knowing the language.

Python holds NO table of languages. What a language needs (does it need a
generated project structure, where sources and tests go, how to check a file,
the not-implemented idiom) is asked of the model through the reminder texts in
_bcoder_data/deepagent_tdd/*.txt (a copy in .1bcoder/deepagent_tdd/ or
~/.1bcoder/deepagent_tdd/ wins), answered in a fixed form, and checked by Python
on disk. A new language needs no code change.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 STRUCTURE — may we start in this folder?
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  /flow deepagent_skeleton structure <plan> --lang <language> [--module NAME]
                           [--root DIR] [--structure-ok]

  --lang       required, free text: python, kotlin-android, java-spring, swift-ios…
  --module     module name in tdd.yaml (default "main"); run once per module of a
               polyglot project (android + backend + db)
  --root       the module's folder inside the project (default ".")
  --structure-ok  the person says the structure is fine — no stop

  Two questions, asked apart (structure.txt, build_file.txt). The run STOPS and
  writes nothing when the model says a structure is needed and none of its MARKERS
  is on disk, or when a build file is required and absent — it prints HOW to make
  the structure; run it again when done. Otherwise the module goes into
  .1bcoder/tdd/<plan>/tdd.yaml: lang, root, source, test, markers, test_libs,
  compile_cmd, test_cmd, stub. Read and correct it — the commands
  especially; every later step uses them as written.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 SKELETON — the files, spec by spec
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  /flow deepagent_skeleton <plan> [--spec ID] [--max N] [--redo] [--yes]
                           [--research] [--retries N] [--nocompile] [--budget T]

  Reads .1bcoder/spec/<plan>/spec_*.md (deepagent_spec) in id order (an id named
  in DEPENDS ON goes first). Per spec:
    1. plan  — one call (skeleton_plan.txt): FILE / MODULE / ACTION / KIND /
               DEFINES / USES / PURPOSE / METHODS blocks, or NONE. Python checks
               every path: relative, no "..", no dot part, inside its module's
               source folder, not in the test folder; "create" of an existing file
               becomes "extend". One retry with the errors named.
       gate  — the plan is shown: [Enter] write · [e] edit · [s] skip spec ·
               [q] quit (--yes: no gate).
    2. write — one call per file (skeleton_file.txt): the whole file. Checked:
               every DEFINES name is in it; a class / function file has a
               TDD_STUB_NOT_IMPLEMENTED per method; an extended file only GAINS
               lines (difflib — no old line changed or removed). A failed check
               writes nothing and retries with the error, ≤ --retries (default 2).
               No syntax check: the flow runs no language's tools here; a broken
               file shows when the tests run.
    3. compile_cmd of every touched module (--nocompile: no), reported, recorded.
    4. record — the spec gains a SKELETON_FILES: section (before SOURCE:, which
               alkonost reads as the last line); .1bcoder/tdd/<plan>/created.txt
               (sha, path, spec, action) and skeleton.json (the registry the
               next spec's plan sees: path -> defines, specs).
  --research   run the read-only `research` agent first (deepagent_architect's,
               tool-allowlist-gate) — worth it in a project that already has code
  --redo       re-plan a spec that already has SKELETON_FILES
  --budget T   keep each prompt near T tokens (the spec, the files shown are cut to
               shares of it) -- for a model that slows down past ~3k tokens
  A spec with SKELETON_FILES (or recorded as NONE) is skipped — re-running the
  same command resumes.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 UNDO
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  /flow deepagent_skeleton undo <plan> [--spec ID]

  Created files are deleted, extended ones restored from the backup — only when
  the file is still exactly what the flow wrote (a file someone edited is kept and
  named). The spec's SKELETON_FILES section is removed.

Examples:
  /flow deepagent_skeleton structure plan5 --lang java-spring --module backend --root backend
  /flow deepagent_skeleton structure plan5 --lang kotlin-android --module android --root app
  /flow deepagent_skeleton plan5 --spec 1.1.2.1
  /flow deepagent_skeleton plan5 --max 3 --yes
"""
import difflib as _difflib
import fnmatch as _fnmatch
import glob as _glob
import hashlib as _hashlib
import json as _json
import os as _os
import re as _re
import shlex as _shlex
import subprocess as _sp
import sys as _sys
import time as _time

import yaml as _yaml


def _load(name: str, filename: str):
    import importlib.util as _iu
    here = _os.path.dirname(_os.path.abspath(__file__))
    spec = _iu.spec_from_file_location(name, _os.path.join(here, filename))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_dcode = _load("_dcode_sk", "deepagent_code.py")


def _load_agreement():
    """The plan's agreement (_agreement.py), one instance per process."""
    import sys as _sys
    if "_bcoder_agreement" not in _sys.modules:
        _sys.modules["_bcoder_agreement"] = _load("_bcoder_agreement", "_agreement.py")
    return _sys.modules["_bcoder_agreement"]


_ag = _load_agreement()


def _agdir(plan: str) -> str:
    return _ag.dir_named(_os.path.join(_os.getcwd(), ".1bcoder"), plan)

MARKER = "TDD_STUB_NOT_IMPLEMENTED"
_TAG = "[deepagent_skeleton]"
_SKIP_DIRS = {"node_modules", "__pycache__", "venv", "build", "target", "dist", "out"}
# kinds whose members have bodies -> one marker per listed method is required
# --budget T: the prompt in about T tokens (a model that slows down past ~3k tokens of
# context). 0 = the defaults below. Shares of the budget per part of a prompt.
BUDGET = {"chars": 0}


def set_budget(tokens: int):
    BUDGET["chars"] = int(tokens * 3.5) if tokens else 0


def _cap(default: int, share: float) -> int:
    return default if not BUDGET["chars"] else max(400, int(BUDGET["chars"] * share))


_BODY_KINDS = {"class", "function", "object", "service", "component", "module", "other"}
# files of the module's language (extension + DEFINES checked); anything else
# (template, static, config, migration, other) may be any file type
_CODE_KINDS = {"interface", "abstract", "class", "data", "enum", "function", "object",
               "service", "component", "module"}


# ── reminder texts ───────────────────────────────────────────────────────────

def _prompt_text(name: str) -> str:
    """deepagent_tdd/<name>.txt: project .1bcoder/ -> ~/.1bcoder/ -> _bcoder_data/.
    Leading '#' lines are help for people, not for the model."""
    here = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    bases = [_os.path.join(_os.getcwd(), ".1bcoder"),
             _os.path.join(_os.path.expanduser("~"), ".1bcoder"), here]
    try:                       # the package's own copy: a text added after the last deploy
        import _bcoder_data
        bases.append(_os.path.dirname(_os.path.abspath(_bcoder_data.__file__)))
    except Exception:
        pass
    for base in bases:
        path = _os.path.join(base, "deepagent_tdd", f"{name}.txt")
        if _os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            while lines and lines[0].startswith("#"):
                lines.pop(0)
            return "\n".join(lines).strip()
    raise FileNotFoundError(f"deepagent_tdd/{name}.txt not found")


def _fill(text: str, **values) -> str:
    """Only the named {keys} — the texts hold {file} / {test} / code braces meant
    for the model, which str.format would choke on."""
    for k, v in values.items():
        text = text.replace("{" + k + "}", str(v))
    return text


# ── the model ────────────────────────────────────────────────────────────────

def _ask(chat, system: str, user: str, label: str) -> str:
    """One call, the deepagent_* retry/skip/quit convention on Ctrl+C or failure."""
    while True:
        out = (chat._stream_chat([{"role": "system", "content": system},
                                  {"role": "user", "content": user}]) or "").strip()
        if out:
            return out
        action = _dcode._on_interrupt(label)
        if action == "quit":
            raise _dcode._StopGeneration()
        if action == "skip":
            return ""
        note = action.split(":", 1)[1]
        if note:
            user += f"\n\nAdditional instruction: {note}"


def _input(chat, prompt: str) -> str:
    mod = _sys.modules.get(chat.__class__.__module__)
    fn = getattr(mod, "_input", None) or input
    try:
        return (fn(prompt) or "").strip()
    except (EOFError, KeyboardInterrupt):
        return "q"


def _field(text: str, name: str) -> str:
    for line in text.splitlines():
        s = line.strip().lstrip("*").strip()
        if s.upper().startswith(name.upper() + ":"):
            return s[len(name) + 1:].strip().strip("*").strip().strip("`").strip()
    return ""


def _list_field(text: str, name: str) -> list:
    v = _field(text, name)
    if not v or v.lower() in ("none", "n/a", "-"):
        return []
    return [p.strip().strip("`") for p in v.split(",") if p.strip()]


def _none(v: str) -> str:
    return "" if (v or "").strip().lower() in ("none", "n/a", "-", "") else v.strip()


# ── paths, state ─────────────────────────────────────────────────────────────

def _hidden(path: str) -> bool:
    """The pantheon rule: a path with any part starting with '.' is not project content."""
    return any(p.startswith(".") and p not in (".", "..")
               for p in _re.split(r"[\\/]+", path) if p)


def _norm(path: str) -> str:
    p = (path or "").strip().strip("`'\"").replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return _re.sub(r"/+", "/", p).rstrip("/")


def _under(path: str, folder: str) -> bool:
    folder = _norm(folder)
    return folder in ("", ".") or path == folder or path.startswith(folder + "/")


def _state_dir(plan: str) -> str:
    return _os.path.join(_os.getcwd(), ".1bcoder", "tdd", plan)


def _spec_dir(plan: str) -> str:
    return _os.path.join(_os.getcwd(), ".1bcoder", "spec", plan)


def _yaml_path(plan: str) -> str:
    return _os.path.join(_state_dir(plan), "tdd.yaml")


def _load_cfg(plan: str) -> dict:
    p = _yaml_path(plan)
    if not _os.path.isfile(p):
        return {}
    with open(p, encoding="utf-8") as f:
        return _yaml.safe_load(f) or {}


def _save_cfg(plan: str, cfg: dict):
    _os.makedirs(_state_dir(plan), exist_ok=True)
    with open(_yaml_path(plan), "w", encoding="utf-8") as f:
        _yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)


def _registry_path(plan: str) -> str:
    return _os.path.join(_state_dir(plan), "skeleton.json")


def _load_registry(plan: str) -> dict:
    p = _registry_path(plan)
    if _os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return _json.load(f)
    return {"files": {}, "specs": {}}


def _save_registry(plan: str, reg: dict):
    _os.makedirs(_state_dir(plan), exist_ok=True)
    with open(_registry_path(plan), "w", encoding="utf-8") as f:
        _json.dump(reg, f, indent=1, ensure_ascii=False)


def _sha(path: str) -> str:
    with open(path, "rb") as f:
        return _hashlib.sha256(f.read()).hexdigest()


def _created_log(plan: str) -> str:
    return _os.path.join(_state_dir(plan), "created.txt")


def _backup_path(plan: str, spec_id: str, rel: str) -> str:
    return _os.path.join(_state_dir(plan), "backup", spec_id, rel)


# ── STRUCTURE ────────────────────────────────────────────────────────────────

def _listing(root: str, depth: int = 2, limit: int = 80) -> str:
    out = []

    def walk(folder: str, level: int):
        try:
            names = sorted(_os.listdir(folder))
        except OSError:
            return
        for name in names:
            if len(out) > limit or name.startswith(".") or name in _SKIP_DIRS:
                continue
            full = _os.path.join(folder, name)
            is_dir = _os.path.isdir(full)
            out.append("  " * level + name + ("/" if is_dir else ""))
            if is_dir and level + 1 < depth:
                walk(full, level + 1)

    walk(root or ".", 0)
    if len(out) > limit:
        out = out[:limit] + ["  …"]
    return "\n".join(out) or "(empty folder)"


def _find_glob(root: str, pattern: str) -> list:
    pattern = _norm(pattern)
    if not pattern:
        return []
    hits = _glob.glob(_os.path.join(root, pattern), recursive=True)
    if not hits and "/" not in pattern:   # a bare name: anywhere 3 levels down
        for cur, dirs, files in _os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SKIP_DIRS]
            if _os.path.relpath(cur, root).count(_os.sep) >= 3:
                dirs[:] = []
            hits += [_os.path.join(cur, n) for n in files if _fnmatch.fnmatch(n, pattern)]
    return [h for h in hits if not _hidden(_os.path.relpath(h, root))]


def _parse_how(text: str) -> str:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip().upper().startswith("HOW:"):
            rest = [line.split(":", 1)[1].strip()] + lines[i + 1:]
            return "\n".join(l for l in rest if l.strip()).strip()
    return ""


def _root_task(plan: str) -> str:
    meta = _os.path.join(_os.getcwd(), ".1bcoder", "planMD", plan, "_deepagent_meta.yaml")
    if _os.path.isfile(meta):
        try:
            with open(meta, encoding="utf-8") as f:
                task = (_yaml.safe_load(f) or {}).get("task", "")
            if task:
                return str(task)
        except Exception:
            pass
    index = _os.path.join(_os.getcwd(), ".1bcoder", "planMD", plan, "index.md")
    if _os.path.isfile(index):
        with open(index, encoding="utf-8") as f:
            first = f.readline().strip().lstrip("#").strip()
        if first:
            return first
    return plan


def stub_ok(stub: str) -> bool:
    """The marker inside a statement: something besides it and the quotes."""
    rest = (stub or "").replace(MARKER, "")
    return MARKER in (stub or "") and bool(_re.search(r"[A-Za-z]", rest))


def run_structure(chat, plan: str, lang: str, module: str = "main", root: str = ".",
                  structure_ok: bool = False) -> bool:
    root = _norm(root) or "."
    root_abs = _os.path.join(_os.getcwd(), root)
    task = _root_task(plan)
    print(f"{_TAG} structure: plan {plan}, module {module} ({lang}), folder {root}")

    answer = _ask(chat, "You answer questions about project setup exactly in the form asked.",
                  _fill(_prompt_text("structure"), lang=lang, task=task,
                        listing=_listing(root_abs)), "structure")
    build = _ask(chat, "You answer questions about project setup exactly in the form asked.",
                 _fill(_prompt_text("build_file"), lang=lang), "build file")
    if not answer:
        print(f"{_TAG} no answer from the model -- nothing written")
        return False

    needs = _field(answer, "NEEDS_STRUCTURE").lower().startswith("y")
    markers = _list_field(answer, "MARKERS")
    build_required = _field(build, "BUILD_REQUIRED").lower().startswith("y")
    build_file = _none(_field(build, "BUILD_FILE")).split(",")[0].strip()
    how = _parse_how(answer)

    found_markers = [m for m in markers if _find_glob(root_abs, m)]
    build_hits = _find_glob(root_abs, build_file) if build_file else []

    problems = []
    if needs and markers and not found_markers:
        problems.append(f"the model says {lang} needs a project structure; none of "
                        f"{', '.join(markers)} is in {root}")
    if needs and not markers:
        problems.append(f"the model says {lang} needs a project structure but named no "
                        f"file that shows it exists")
    if build_required and build_file and not build_hits:
        problems.append(f"a standard {lang} project has {build_file}; it is not in {root}")

    if problems and not structure_ok and not _none(how):
        # a small model often stops after STUB (granite4.1:3b, java-spring) -- ask apart
        how = _ask(chat, "You explain project setup in short numbered steps.",
                   _fill(_prompt_text("how"), lang=lang, task=task, root=root), "how")
    if problems and not structure_ok:
        print(f"\n{_TAG} STOP -- do not write a skeleton yet:")
        for p in problems:
            print(f"  - {p}")
        print("\nCreate the project structure first:")
        print("  " + (how.replace("\n", "\n  ") if _none(how) else
                      f"create a {lang} project with its own generator / IDE in {root}"))
        print(f"\nThen run again:  /flow deepagent_skeleton structure {plan} --lang {lang}"
              f" --module {module} --root {root}")
        print(f"(--structure-ok if the structure is there and this is wrong)")
        return False
    if problems:
        print(f"{_TAG} --structure-ok: going on despite: " + "; ".join(problems))

    stub = _field(answer, "STUB")
    if not stub_ok(stub):
        # gemma3:4b answered "STUB: TDD_STUB_NOT_IMPLEMENTED" -- the marker, not a statement
        print(f"{_TAG} STUB `{stub}` is not a statement carrying {MARKER} -- set `stub` in "
              f"tdd.yaml by hand (e.g. the language's not-implemented error with that text)")
        stub = ""
    mod = {
        "lang": lang,
        "root": root,
        "source": _norm(_none(_field(answer, "SOURCE_DIR"))) or root,
        "extensions": extensions(_list_field(answer, "EXTENSIONS")),
        "test": _norm(_none(_field(answer, "TEST_DIR"))),
        "markers": markers,
        "build_file": build_file,
        "test_libs": _list_field(answer, "TEST_LIBS"),
        "compile_cmd": _none(_field(answer, "COMPILE_CMD")),
        "test_cmd": _none(_field(answer, "TEST_CMD")),
        "stub": stub,
    }
    # paths the model gave relative to the module folder -> relative to the project
    for key in ("source", "test"):
        v = mod[key]
        if v and root not in (".", "") and not _under(v, root):
            mod[key] = _norm(f"{root}/{v}")

    missing_libs = []
    if mod["test_libs"] and build_hits:
        try:
            with open(build_hits[0], encoding="utf-8", errors="ignore") as f:
                build_text = f.read().lower()
            missing_libs = [lib for lib in mod["test_libs"] if lib.lower() not in build_text]
        except OSError:
            pass

    cfg = _load_cfg(plan)
    cfg.setdefault("plan", plan)
    cfg.setdefault("modules", {})[module] = mod
    _save_cfg(plan, cfg)
    print(f"\n{_TAG} wrote {_os.path.relpath(_yaml_path(plan))} -- module {module}:")
    print("  " + _yaml.safe_dump({module: mod}, sort_keys=False,
                                 allow_unicode=True).replace("\n", "\n  ").rstrip())
    if missing_libs:
        print(f"\n{_TAG} the build file {_os.path.relpath(build_hits[0])} does not mention: "
              f"{', '.join(missing_libs)} -- add them before the tests are written")
    print(f"\nCheck the commands (compile_cmd, test_cmd) and the folders; "
          f"edit tdd.yaml if wrong. Next: /flow deepagent_skeleton {plan}")
    return True


# ── specs ────────────────────────────────────────────────────────────────────

_SPEC_RE = _re.compile(r"^spec_([0-9]+(?:\.[0-9]+)*)\.md$")
_SECTION_RE = _re.compile(r"^([A-Z][A-Z _]{2,}):")


def _id_key(sid: str):
    return tuple(int(p) for p in sid.split("."))


def list_specs(plan: str) -> list:
    d = _spec_dir(plan)
    if not _os.path.isdir(d):
        return []
    ids = [m.group(1) for n in _os.listdir(d) for m in [_SPEC_RE.match(n)] if m]
    return sorted(ids, key=_id_key)


def _spec_file(plan: str, sid: str) -> str:
    return _os.path.join(_spec_dir(plan), f"spec_{sid}.md")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def order_specs(plan: str, ids: list) -> list:
    """Id order, except that a spec id named in another's DEPENDS ON goes first.
    deepagent_spec's DEPENDS ON is free text ("Alert Entity Model, User Entity
    Model") — ids are honoured when they are there, names are left to the plan
    step (it sees the files made so far)."""
    known = set(ids)
    deps = {}
    for sid in ids:
        text = _field(_read(_spec_file(plan, sid)), "DEPENDS ON")
        deps[sid] = [d for d in _re.findall(r"\b[0-9]+(?:\.[0-9]+)+\b", text)
                     if d in known and d != sid]
    out, seen, busy = [], set(), set()

    def visit(s):
        if s in seen or s in busy:
            return               # a cycle: keep the id order
        busy.add(s)
        for d in sorted(deps.get(s, []), key=_id_key):
            visit(d)
        busy.discard(s)
        seen.add(s)
        out.append(s)

    for sid in ids:
        visit(sid)
    return out


def spec_text(raw: str) -> str:
    """The spec without its SOURCE line, a SKELETON_FILES section, and the AGREEMENT section
    specs written before 2026-11-08 still hold: the prompt reads the ontology anyway."""
    lines = [l for l in raw.splitlines() if not l.strip().startswith("SOURCE:")]
    return _drop_section(_drop_section("\n".join(lines), "SKELETON_FILES"), "AGREEMENT").strip()


def _drop_section(text: str, name: str) -> str:
    out, skipping = [], False
    for line in text.splitlines():
        m = _SECTION_RE.match(line.strip())
        if line.strip().startswith(name + ":"):
            skipping = True
            continue
        if skipping and (m or line.strip().startswith("SOURCE:")):
            skipping = False
        if not skipping:
            out.append(line)
    return "\n".join(out)


def write_section(path: str, name: str, body_lines: list):
    """Put (or replace) `NAME:` + lines before the last SOURCE: line — alkonost's
    parse_spec reads SOURCE: as the last non-empty line, so it must stay last."""
    raw = _drop_section(_read(path), name).rstrip("\n")
    lines = raw.splitlines()
    block = [f"{name}:"] + body_lines + [""] if body_lines is not None else []
    idx = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].strip():
            idx = i if lines[i].strip().startswith("SOURCE:") else None
            break
    if idx is None:
        lines += [""] + block if block else []
    else:
        head = lines[:idx]
        while head and not head[-1].strip():
            head.pop()
        lines = head + [""] + block + lines[idx:]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip("\n") + "\n")


def has_section(path: str, name: str) -> bool:
    return any(l.strip().startswith(name + ":") for l in _read(path).splitlines())


# ── the plan of one spec ─────────────────────────────────────────────────────

def parse_plan(text: str) -> tuple:
    """-> (blocks, none_reason). A block = dict file/module/action/kind/defines/
    uses/purpose/methods (method = the raw signature line)."""
    m = _re.search(r"^\s*\**NONE\**\s*:\s*(.*)$", text, _re.MULTILINE)
    if m and "FILE:" not in text.upper():
        return [], m.group(1).strip() or "no files"
    text = _dcode._extract_code(text)[0] if text.strip().startswith("```") else text
    blocks, cur, in_methods = [], None, False
    for line in text.splitlines():
        s = line.strip().lstrip("-*").strip()
        key = s.split(":", 1)[0].strip().upper() if ":" in s else ""
        if key == "FILE":
            cur = {"file": _norm(s.split(":", 1)[1]), "module": "", "action": "create",
                   "kind": "other", "defines": [], "uses": [], "purpose": "", "methods": []}
            blocks.append(cur)
            in_methods = False
            continue
        if cur is None:
            continue
        if key in ("MODULE", "ACTION", "KIND", "PURPOSE"):
            cur[key.lower()] = s.split(":", 1)[1].strip().strip("`").lower() \
                if key != "PURPOSE" else s.split(":", 1)[1].strip()
            in_methods = False
        elif key in ("DEFINES", "USES"):
            v = s.split(":", 1)[1].strip()
            cur[key.lower()] = [] if _none(v) == "" else \
                [p.strip().strip("`") for p in v.split(",") if p.strip()]
            in_methods = False
        elif key == "METHODS":
            in_methods = True
            rest = s.split(":", 1)[1].strip()
            if rest and "(" in rest:
                cur["methods"].append(rest)
        elif in_methods and "(" in s:
            cur["methods"].append(s)
    for b in blocks:
        b["module"] = b["module"].strip()
        a = b["action"]
        b["action"] = "extend" if a.startswith("ext") else "uses" if a.startswith("use") else "create"
        b["kind"] = (b["kind"].split()[0] if b["kind"] else "other").strip("|,")
    return [b for b in blocks if b["file"]], ""


def extensions(items: list) -> list:
    """'.py', 'py', '*.kt' -> ['.py', '.kt']"""
    out = []
    for x in items:
        x = x.strip().lstrip("*").strip()
        if x and _re.match(r"^\.?[A-Za-z0-9_+-]+$", x):
            x = (x if x.startswith(".") else "." + x).lower()
            if x not in out:
                out.append(x)
    return out


def is_code(kind: str) -> bool:
    """A file of the module's language: it declares types or functions. Templates,
    static files, config, migrations, `other` are not code (a Flask app needs its
    .html templates: qwen3.6 planned app/templates/create_item.html, the extension
    check refused it and the model answered NONE for the whole spec)."""
    return kind in _CODE_KINDS


def wrong_extension(path: str, module: dict, kind: str = "class") -> str:
    """An error when a CODE file's extension is not one of the module's language
    (a Spring spec planned as .java for a python module: granite4.1:3b). A module
    without `extensions` is not checked."""
    exts = module.get("extensions") or []
    if not exts or not is_code(kind):
        return ""
    ext = _os.path.splitext(path)[1].lower()
    if ext in exts:
        return ""
    return (f"{path}: {ext or 'no extension'} is not a {module.get('lang')} file "
            f"({', '.join(exts)}) -- write it in the module's language, "
            f"whatever technology the spec names")


def check_plan(blocks: list, modules: dict) -> list:
    """Fix what is unambiguous (module from the path, create -> extend for an
    existing file), return the errors that need the model."""
    errors = []
    for b in blocks:
        p = b["file"]
        if b["module"] not in modules:
            by_name = {n.lower(): n for n in modules}
            hits = sorted((n for n, m in modules.items()
                           if _under(p, m.get("source") or m.get("root", "."))),
                          key=lambda n: -len(_norm(modules[n].get("source") or "")))
            if b["module"].lower() in by_name:
                b["module"] = by_name[b["module"].lower()]
            elif hits:
                b["module"] = hits[0]
            elif len(modules) == 1:
                b["module"] = next(iter(modules))
            else:
                errors.append(f"{p}: MODULE must be one of {', '.join(modules)}")
                continue
        m = modules[b["module"]]
        if _os.path.isabs(p) or p.startswith("../") or "/../" in f"/{p}/":
            errors.append(f"{p}: the path must be relative to the project, without ..")
        elif _hidden(p):
            errors.append(f"{p}: no path part may start with a dot")
        elif m.get("test") and _norm(m["test"]) not in ("", ".") and _under(p, m["test"]):
            errors.append(f"{p}: is in the test folder {m['test']} -- the skeleton has no tests")
        elif not _under(p, m.get("source") or m.get("root", ".")):
            errors.append(f"{p}: must be inside the source folder {m.get('source')} of {b['module']}")
        elif wrong_extension(p, m, b["kind"]):
            errors.append(wrong_extension(p, m, b["kind"]))
        exists = _os.path.isfile(_os.path.join(_os.getcwd(), p))
        if b["action"] == "uses":
            if not exists:
                errors.append(f"{p}: ACTION uses, but the file does not exist yet -- create it")
            continue
        if exists:
            b["action"] = "extend"
        elif b["action"] == "extend":
            b["action"] = "create"
        if not b["defines"] and is_code(b["kind"]):
            errors.append(f"{p}: DEFINES is empty")
    return errors


def _registry_summary(reg: dict, limit: int = 60) -> str:
    limit = limit if not BUDGET['chars'] else max(10, BUDGET['chars'] // 400)
    rows = []
    for path, info in sorted(reg.get("files", {}).items()):
        rows.append(f"- {path}  [{info.get('module', '')}]  defines: "
                    f"{', '.join(info.get('defines', [])) or '-'}  (spec {', '.join(info.get('specs', []))})")
    if len(rows) > limit:
        rows = rows[:limit] + [f"- … {len(rows) - limit} more"]
    return "\n".join(rows) or "(none yet)"


def _modules_table(modules: dict) -> str:
    return "\n".join(f"- {n}: language {m.get('lang')}"
                     + (f" (files {', '.join(m['extensions'])})" if m.get("extensions") else "")
                     + f", source folder {m.get('source')}, "
                     f"test folder {m.get('test') or '-'} (no files there)"
                     for n, m in modules.items())


def _plan_user(sid: str, k: int, n: int, text: str, modules: dict, reg: dict,
               research: str = "", errors: list = None) -> str:
    parts = [f"Spec {sid} (spec {k} of {n} in this plan).",
             f"Modules:\n{_modules_table(modules)}",
             f"Files made so far (by earlier specs):\n{_registry_summary(reg)}"]
    if research:
        parts.append(f"What the research found in the existing code:\n{research[:_cap(4000, 0.2)]}")
    parts.append(f"The spec:\n{text[:_cap(6000, 0.4)]}")
    if errors:
        parts.append("Your previous answer had these problems -- answer again, fixed:\n"
                     + "\n".join(f"- {e}" for e in errors))
    parts.append("Now list the files, exactly in the form described.")
    return "\n\n".join(parts)


def _show_plan(blocks: list) -> str:
    out = []
    for b in blocks:
        out.append(f"  {b['action']:6} {b['file']}  [{b['module']}, {b['kind']}]  "
                   f"defines: {', '.join(b['defines']) or '-'}")
        for meth in b["methods"]:
            out.append(f"           {meth}")
    return "\n".join(out)


def _plan_to_text(blocks: list) -> str:
    out = []
    for b in blocks:
        out += [f"FILE: {b['file']}", f"MODULE: {b['module']}", f"ACTION: {b['action']}",
                f"KIND: {b['kind']}", f"DEFINES: {', '.join(b['defines']) or 'none'}",
                f"USES: {', '.join(b['uses']) or 'none'}", f"PURPOSE: {b['purpose']}",
                "METHODS:"] + [f"  {m}" for m in b["methods"]] + [""]
    return "\n".join(out)


def _edit_plan(chat, blocks: list) -> list:
    mod = _sys.modules.get(chat.__class__.__module__)
    editor = getattr(mod, "_multiline_input", None)
    if not editor:
        print(f"{_TAG} no editor here -- plan kept as it is")
        return blocks
    res = editor(default=_plan_to_text(blocks))
    text = res[0] if isinstance(res, tuple) else res
    if not text or not text.strip():
        return blocks
    new, _ = parse_plan(text)
    return new or blocks


# ── writing one file ─────────────────────────────────────────────────────────

def additive_only(old: str, new: str) -> list:
    """Old non-empty lines (stripped) that the new text dropped or changed."""
    a = [l.strip() for l in old.splitlines() if l.strip()]
    b = [l.strip() for l in new.splitlines() if l.strip()]
    lost = []
    for tag, i1, i2, _j1, _j2 in _difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag in ("delete", "replace"):
            lost += a[i1:i2]
    return lost


def check_file(content: str, block: dict, old: str = None) -> list:
    errors = []
    if not content.strip():
        return ["the file is empty"]
    for name in block["defines"]:
        if not _re.search(r"(?<![A-Za-z0-9_])" + _re.escape(name) + r"(?![A-Za-z0-9_])", content):
            errors.append(f"{name} is not declared in the file")
    if block["kind"] in _BODY_KINDS and block["methods"]:
        need = len(block["methods"]) + (_marker_count(old) if old else 0)
        have = _marker_count(content)
        if have < need:
            errors.append(f"{have} body/bodies carry {MARKER}, {need} expected -- every "
                          f"method body is the stub statement, nothing else")
    if old is not None:
        lost = additive_only(old, content)
        if lost:
            errors.append("existing lines were changed or removed (keep every line as it is): "
                          + " | ".join(lost[:5]))
    return errors


def _marker_count(text: str) -> int:
    return (text or "").count(MARKER)


def _run_cmd(cmd: str, timeout: int = 600) -> tuple:
    """-> (ok, error text). A missing program is not a failed check."""
    try:
        r = _sp.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout,
                    cwd=_os.getcwd(), env=quiet_env())
    except _sp.TimeoutExpired:
        return False, f"timed out after {timeout} s: {cmd}"
    if r.returncode == 0:
        return True, ""
    out = (r.stderr or "") + (r.stdout or "")
    if program_missing(out):
        print(f"{_TAG} command not found, check skipped: {cmd}")
        return True, ""
    return False, out.strip()[-1500:] or f"exit code {r.returncode}"


def quiet_env() -> dict:
    """The tests' runs write no bytecode."""
    env = dict(_os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def remove_empty_parents(path: str):
    """After deleting a file: its empty folders, up to (not including) the project."""
    top = _os.path.abspath(_os.getcwd())
    d = _os.path.dirname(_os.path.abspath(path))
    while d.startswith(top) and d != top:
        try:
            _os.rmdir(d)
        except OSError:
            break
        d = _os.path.dirname(d)


_MISSING_RE = _re.compile(
    r"is not recognized as an internal or external command"     # Windows cmd (exit 1 or 9009)
    r"|^\S*:\s*(?:line \d+:\s*)?\S+:\s*(?:command )?not found\s*$"  # sh / bash (exit 127)
    r"|^\S+: command not found\s*$",
    _re.MULTILINE)


def program_missing(output: str) -> bool:
    """The shell could not find the program at all. Read from the text, not the exit
    code: cmd.exe through subprocess gives 1 as often as 9009."""
    return bool(_MISSING_RE.search(output or ""))


def _file_user(sid: str, text: str, block: dict, module: dict, reg: dict, old: str) -> str:
    parts = [f"Language: {module.get('lang')}",
             f"Path: {block['file']}",
             f"Spec id: {sid}",
             f"Kind: {block['kind']}",
             f"Declares: {', '.join(block['defines']) or '-'}",
             f"Purpose: {block['purpose']}",
             "Members:\n" + ("\n".join(f"  {m}" for m in block["methods"]) or "  (none listed)")]
    used = []
    for name in block["uses"]:
        for path, info in reg.get("files", {}).items():
            if name in info.get("defines", []) and path not in used and path != block["file"]:
                used.append(path)
    for path in used[:4]:
        full = _os.path.join(_os.getcwd(), path)
        if _os.path.isfile(full):
            parts.append(f"File it uses, {path}:\n```\n{_read(full)[:_cap(3000, 0.15)]}\n```")
    parts.append(f"The spec:\n{text[:_cap(3500, 0.3)]}")
    if old is not None:
        parts.append(f"Current content of {block['file']} (ACTION extend -- keep every line):\n"
                     f"```\n{old}\n```")
    return "\n\n".join(parts)


def write_file(chat, plan: str, sid: str, text: str, block: dict, module: dict,
               reg: dict, retries: int = 2) -> tuple:
    """-> (status, note). status: created | extended | failed."""
    rel = block["file"]
    full = _os.path.join(_os.getcwd(), rel)
    old = _read(full) if block["action"] == "extend" and _os.path.isfile(full) else None
    system = _fill(_prompt_text("skeleton_file"),
                   stub=module.get("stub") or f'<the not-implemented statement with "{MARKER}">')
    user = _file_user(sid, text, block, module, reg, old)
    agreed = _ag.context(_agdir(plan), text[:800], _cap(_ag.STATE["chars"] or 4000, 0.15),
                         "skeleton")
    if agreed:
        user += "\n\n" + agreed
    errors = []
    for attempt in range(retries + 1):
        prompt = user
        if errors:
            prompt += ("\n\nYour previous version was rejected:\n"
                       + "\n".join(f"- {e}" for e in errors)
                       + "\nWrite the whole file again, fixed.")
        reply = _ask(chat, system, prompt, f"{sid} {rel}")
        if not reply:
            return "failed", "no answer"
        content = _dcode._extract_code(reply)[0].rstrip() + "\n"
        errors = check_file(content, block, old)
        if not errors:
            _os.makedirs(_os.path.dirname(full) or ".", exist_ok=True)
            with open(full, "w", encoding="utf-8", newline="") as f:
                f.write(content)
            return ("extended" if old is not None else "created"), ""
        print(f"{_TAG}   {rel}: attempt {attempt + 1} rejected -- {errors[0][:160]}")
    return "failed", errors[0][:200] if errors else "rejected"


# ── one spec ─────────────────────────────────────────────────────────────────

def _research(chat, sid: str, text: str, modules: dict) -> str:
    arch = _load("_arch_sk", "deepagent_architect.py")
    q = (f"We are about to create the skeleton source files for this spec ({sid}):\n"
         f"{text[:3000]}\n\nModules:\n{_modules_table(modules)}\n\n"
         "Search the existing code for types, interfaces and files that already cover "
         "what this spec needs, and the package / naming conventions used. Report exact "
         "file paths, type names and signatures. If nothing exists, say so.")
    return arch._run_research_agent(chat, q)


def run_spec(chat, plan: str, sid: str, k: int, n: int, cfg: dict, reg: dict,
             yes: bool = False, research: bool = False, retries: int = 2,
             compile_: bool = True) -> str:
    """-> done | none | skipped | quit"""
    path = _spec_file(plan, sid)
    text = spec_text(_read(path))
    modules = cfg["modules"]
    title = _read(path).splitlines()[0].lstrip("#").strip() if _read(path).strip() else sid
    print(f"\n{_TAG} === spec {sid} ({k}/{n}): {title[:90]} ===")

    found = _research(chat, sid, text, modules) if research else ""
    system = _prompt_text("skeleton_plan")
    blocks, none_reason, errors = [], "", None
    for _attempt in range(2):
        reply = _ask(chat, system, _plan_user(sid, k, n, text, modules, reg, found, errors)
                     + _ag.block(_agdir(plan), text[:800],
                                 _cap(_ag.STATE["chars"] or 4000, 0.25), _ag.CODE_HINT, "skeleton"),
                     f"{sid} plan")
        if not reply:
            return "skipped"
        reply = _ag.take(_agdir(plan), f"skeleton:{sid}", reply, hint=_ag.CODE_HINT, stage="skeleton")
        blocks, none_reason = parse_plan(reply)
        if none_reason:
            break
        errors = check_plan(blocks, modules) if blocks else ["no FILE: block found"]
        if not errors:
            break
        print(f"{_TAG} plan rejected: " + "; ".join(errors)[:300])
    if none_reason:
        print(f"{_TAG} no files: {none_reason}")
        reg["specs"][sid] = {"status": "none", "reason": none_reason}
        _save_registry(plan, reg)
        write_section(path, "SKELETON_FILES", [f"- none: {none_reason}"])
        return "none"
    if errors:
        print(f"{_TAG} spec {sid}: the plan still has problems, skipped: " + "; ".join(errors)[:300])
        return "skipped"

    while not yes:
        print(_show_plan(blocks))
        ans = _input(chat, "[Enter] write  [e] edit  [s] skip spec  [q] quit: ").lower()
        if ans.startswith("q"):
            return "quit"
        if ans.startswith("s"):
            return "skipped"
        if ans.startswith("e"):
            blocks = _edit_plan(chat, blocks)
            errs = check_plan(blocks, modules)
            if errs:
                print(f"{_TAG} the edited plan has problems: " + "; ".join(errs))
            continue
        break
    if yes:
        print(_show_plan(blocks))

    rows, touched = [], set()
    for b in blocks:
        rel = b["file"]
        full = _os.path.join(_os.getcwd(), rel)
        if b["action"] == "uses":
            # nothing written: the spec only adds behaviour to members that exist --
            # recorded so deepagent_tdd knows what its tests run against
            names = [m.split("(")[0].strip() for m in b["methods"]] or b["defines"]
            rows.append(f"- {rel}  [uses] {', '.join(names)}")
            print(f"{_TAG}   uses {rel}")
            info = reg["files"].get(rel)
            if info is not None and sid not in info["specs"]:
                info["specs"].append(sid)
            continue
        # decided by the disk now: a file an earlier block of this spec wrote is extended
        b["action"] = "extend" if _os.path.isfile(full) else "create"
        if b["action"] == "extend":
            bak = _backup_path(plan, sid, rel)
            _os.makedirs(_os.path.dirname(bak), exist_ok=True)
            with open(full, "rb") as src, open(bak, "wb") as dst:
                dst.write(src.read())
        status, note = write_file(chat, plan, sid, text, b, modules[b["module"]], reg, retries)
        if status == "failed":
            rows.append(f"- {rel}  [failed: {note[:120]}]")
            print(f"{_TAG}   FAILED {rel}: {note[:160]}")
            continue
        touched.add(b["module"])
        names = ", ".join(b["defines"] if status == "created" else
                          [m.split("(")[0].strip() for m in b["methods"]] or b["defines"])
        rows.append(f"- {rel}  [{status}] {names}")
        print(f"{_TAG}   {status} {rel}")
        info = reg["files"].setdefault(rel, {"module": b["module"], "kind": b["kind"],
                                             "defines": [], "specs": []})
        for d in b["defines"]:
            if d not in info["defines"]:
                info["defines"].append(d)
        if sid not in info["specs"]:
            info["specs"].append(sid)
        with open(_created_log(plan), "a", encoding="utf-8") as f:
            f.write(f"{_sha(full)}\t{rel}\t{sid}\t{'create' if status == 'created' else 'extend'}\n")

    if compile_:
        for mname in sorted(touched):
            cmd = modules[mname].get("compile_cmd")
            if not cmd:
                continue
            print(f"{_TAG} compile {mname}: {cmd}")
            ok, err = _run_cmd(cmd)
            rows.append(f"- compile {mname}: {'ok' if ok else 'FAILED'}")
            if not ok:
                print(f"{_TAG} compile {mname} FAILED:\n" + "\n".join(err.splitlines()[-30:]))

    write_section(path, "SKELETON_FILES", rows)
    reg["specs"][sid] = {"status": "done", "files": [b["file"] for b in blocks], "at": _time.time()}
    _save_registry(plan, reg)
    return "done"


def stage_task(plan: str, ids: list, modules: dict, cap: int = 3000) -> str:
    """What a stage's contract is written from: the modules and the specs' titles."""
    titles = []
    for sid in ids:
        first = (_read(_spec_file(plan, sid)).splitlines() or [sid])[0].lstrip("#").strip()
        titles.append(f"- {first}")
    # the plan's own task and the levels of its tree first: step 0 of a later stage
    # must know what the system is (plan2's skeleton contract chose main.py, the task
    # says `python app.py`)
    levels = getattr(_ag, "task_with_levels", None)
    head = levels(_os.path.join(_os.getcwd(), ".1bcoder", "planMD", plan)) if levels else ""
    text = (f"The system:\n{head}\n\n" if head else "") + \
        f"Modules:\n{_modules_table(modules)}\n\nThe specs of plan {plan}:\n" + "\n".join(titles)
    return text[:cap + len(head)]


def run_skeleton(chat, plan: str, only: str = "", max_specs: int = 0, redo: bool = False,
                 yes: bool = False, research: bool = False, retries: int = 2,
                 compile_: bool = True):
    cfg = _load_cfg(plan)
    if not cfg.get("modules"):
        print(f"{_TAG} no {_os.path.relpath(_yaml_path(plan))} -- run first:\n"
              f"  /flow deepagent_skeleton structure {plan} --lang <language>")
        return
    ids = list_specs(plan)
    if not ids:
        print(f"{_TAG} no specs in {_os.path.relpath(_spec_dir(plan))} -- run "
              f"/flow deepagent_spec {plan} first")
        return
    if only:
        if only not in ids:
            print(f"{_TAG} no spec_{only}.md in {_os.path.relpath(_spec_dir(plan))}")
            return
        ids = [only]
    ordered = order_specs(plan, ids)
    reg = _load_registry(plan)
    todo = [s for s in ordered if redo or not (
        has_section(_spec_file(plan, s), "SKELETON_FILES") or s in reg["specs"])]
    print(f"{_TAG} plan {plan}: {len(ordered)} spec(s), {len(todo)} to do; modules: "
          + ", ".join(f"{n} ({m.get('lang')})" for n, m in cfg["modules"].items()))
    if todo:
        # the skeleton's own contract, written having seen the plan's
        _ag.ensure_contract(_agdir(plan), stage_task(plan, ordered, cfg["modules"]), "skeleton")
    count = 0
    for k, sid in enumerate(todo, 1):
        if max_specs and count >= max_specs:
            print(f"{_TAG} --max {max_specs} reached")
            break
        try:
            status = run_spec(chat, plan, sid, k, len(todo), cfg, reg, yes=yes,
                              research=research, retries=retries, compile_=compile_)
        except _dcode._StopGeneration:
            status = "quit"
        if status == "quit":
            print(f"{_TAG} stopped -- run the same command to go on")
            return
        count += 1
    print(f"\n{_TAG} done: {count} spec(s); files: {len(reg['files'])} in "
          f"{_os.path.relpath(_registry_path(plan))}")


# ── UNDO ─────────────────────────────────────────────────────────────────────

def run_undo(plan: str, only: str = ""):
    """Newest write first. A write is undone only when it is still the newest
    write of its file and the file is byte for byte what the flow wrote; then an
    earlier write of the same file (an earlier spec) becomes the newest."""
    log = _created_log(plan)
    if not _os.path.isfile(log):
        print(f"{_TAG} nothing to undo for {plan}")
        return
    with open(log, encoding="utf-8") as f:
        rows = [l.rstrip("\n").split("\t") for l in f if l.strip()]
    alive = list(range(len(rows)))
    undone, kept = 0, {}            # kept: spec -> [(path, why)]
    for i in range(len(rows) - 1, -1, -1):
        sha, rel, sid, action = rows[i]
        if only and sid != only:
            continue
        full = _os.path.join(_os.getcwd(), rel)
        newest = max(j for j in alive if rows[j][1] == rel)
        if newest != i:
            kept.setdefault(sid, []).append((rel, f"spec {rows[newest][2]} wrote it later"))
            continue
        if not _os.path.isfile(full) or _sha(full) != sha:
            kept.setdefault(sid, []).append((rel, "changed since the flow wrote it"))
            continue
        if action == "create":
            _os.remove(full)
            remove_empty_parents(full)
        else:
            bak = _backup_path(plan, sid, rel)
            if not _os.path.isfile(bak):
                kept.setdefault(sid, []).append((rel, "no backup"))
                continue
            with open(bak, "rb") as src, open(full, "wb") as dst:
                dst.write(src.read())
        alive.remove(i)
        undone += 1
    with open(log, "w", encoding="utf-8") as f:
        for j in alive:
            f.write("\t".join(rows[j]) + "\n")

    reg = _load_registry(plan)
    specs = [only] if only else sorted({r[2] for r in rows} | set(reg.get("specs", {})))
    clean = [s for s in specs if s not in kept]
    for sid in clean:
        reg["specs"].pop(sid, None)
        p = _spec_file(plan, sid)
        if _os.path.isfile(p) and has_section(p, "SKELETON_FILES"):
            write_section(p, "SKELETON_FILES", None)
    live = {rows[j][1] for j in alive}
    for rel in list(reg.get("files", {})):
        info = reg["files"][rel]
        info["specs"] = [s for s in info["specs"] if s not in clean]
        if rel not in live:
            del reg["files"][rel]
    _save_registry(plan, reg)
    print(f"{_TAG} undo: {undone} file(s) removed or restored")
    for sid, items in kept.items():
        for rel, why in items:
            print(f"{_TAG}   kept {rel} (spec {sid}) -- {why}")


# ── entry ────────────────────────────────────────────────────────────────────

def _take(args: str, pattern: str):
    m = _re.search(pattern, args)
    if not m:
        return None, args
    return (m.group(1) if m.groups() else True), (args[:m.start()] + args[m.end():]).strip()


def run(chat, args: str):
    args = (args or "").strip()
    if not args:
        print(__doc__)
        return
    args = _ag.configure(args, chat)
    lang, args = _take(args, r'--lang\s+(\S+)')
    module, args = _take(args, r'--module\s+(\S+)')
    root, args = _take(args, r'--root\s+(\S+)')
    sok, args = _take(args, r'--structure-ok\b')
    only, args = _take(args, r'--spec\s+(\S+)')
    mx, args = _take(args, r'--max\s+(\d+)')
    retries, args = _take(args, r'--retries\s+(\d+)')
    budget, args = _take(args, r'--budget\s+(\d+)')
    set_budget(int(budget or 0))
    redo, args = _take(args, r'--redo\b')
    yes, args = _take(args, r'--yes\b|(?<!\S)-y\b')
    research, args = _take(args, r'--research\b')
    nocompile, args = _take(args, r'--nocompile\b')
    words = args.split()
    try:
        if words and words[0] == "structure":
            if len(words) < 2 or not lang:
                print("usage: /flow deepagent_skeleton structure <plan> --lang <language> "
                      "[--module NAME] [--root DIR] [--structure-ok]\n"
                      "--lang is required: python, kotlin-android, java-spring, swift-ios, …")
                return
            run_structure(chat, words[1], lang, module or "main", root or ".", bool(sok))
        elif words and words[0] == "undo":
            if len(words) < 2:
                print("usage: /flow deepagent_skeleton undo <plan> [--spec ID]")
                return
            run_undo(words[1], only or "")
        elif len(words) == 1:
            run_skeleton(chat, words[0], only or "", int(mx or 0), bool(redo), bool(yes),
                         bool(research), int(retries if retries is not None else 2),
                         not nocompile)
        else:
            print(__doc__)
    except _dcode._StopGeneration:
        print(f"{_TAG} stopped -- partial progress saved")
