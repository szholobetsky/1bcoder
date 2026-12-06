"""deepagent_tdd — tests first: for every spec, test files against the skeleton that
FAIL now and for the right reason (the red phase of TDD).

Step 3-4 of the chain (simrgl concepts/DEEPAGENT_TDD.md §4.4-4.5):
deepagent_tree_md -> deepagent_spec -> deepagent_skeleton (structure + skeleton)
-> [deepagent_tdd: tests + red check] -> deepagent_coder (green).

Needs what deepagent_skeleton left: .1bcoder/tdd/<plan>/tdd.yaml (modules: lang,
test folder, test_cmd, stub) and a SKELETON_FILES: section in each spec. Every
stub body carries TDD_STUB_NOT_IMPLEMENTED, so the red check is the same for any
language — Python reads only the runner's exit code and output:

  fails, output has the marker      red OK    keep
  fails, no marker                  broken    import / compile / wrong name -> fix, retry
  passes                            vacuous   tests nothing -> rewrite, retry
  the runner is not installed       not run   (the file stays, run it later)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 TESTS — spec by spec
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  /flow deepagent_tdd <plan> [--spec ID] [--max N] [--yes] [--redo] [--agent]
                      [--retries N] [--norun] [--budget T]

  Per spec (id order, DEPENDS ON ids first — deepagent_skeleton's order):
    1. plan  — one call (tests_plan.txt): TESTABILITY unit | integration |
               arch-rule | manual, then TEST / MODULE / TARGETS / CASES blocks.
               Python checks: a path inside its module's test folder, no "..",
               no dot part, not a test file of another spec; every TARGET a name
               the skeleton declares (skeleton.json). One retry with the errors.
               manual -> recorded, no tests.
       gate  — [Enter] write · [e] edit · [s] skip spec · [q] quit (--yes: none).
    2. write — one call per file (tests_file.txt) with the full text of the
               spec's skeleton files and the files they use. Checked before
               running: the spec id is in it, every TARGET is used, the stub is
               never expected (the stub statement's own exception name, the
               marker).
    3. red   — the module's test_cmd ({test} = the path, {test_class} = the file
               name without extension), classified as above; broken / vacuous ->
               the output goes back to the model, <= --retries (default 2). The
               last version stays on disk with its verdict.
    4. record — TESTABILITY: line and TDD_TESTS: section in the spec (before
               SOURCE:), a person's `comment:` lines under a test kept;
               .1bcoder/tdd/<plan>/tests.json (path -> spec, status, sha).
  --agent  first run the read-only `research` agent (deepagent_architect's) to
           find the module's existing tests, fixtures and conventions — the
           skeleton files themselves are known already (SKELETON_FILES), no agent
           needed for them
  --norun  write only, no red check (status "written")
  --redo   plan the tests of a spec that already has TDD_TESTS again
  --budget T  keep each prompt near T tokens (deepagent_skeleton's --budget)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 REDO ONE TEST — the [redo] button
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  /flow deepagent_tdd redo <plan> <test path> [--comment "<what is wrong>"]

  The test is written again from the spec + the comment (given here, or the
  `comment:` lines under it in TDD_TESTS — a given one is saved there first),
  the old version kept in .1bcoder/tdd/<plan>/prev/<path>, then the red check.
  A test redone loses any green status: the coder must run it again.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 RED — run again, UNDO
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  /flow deepagent_tdd red <plan> [--spec ID]     the red check alone, no model
  /flow deepagent_tdd undo <plan> [--spec ID]    delete the test files still
                                                 exactly as written; TDD_TESTS out

Examples:
  /flow deepagent_tdd plan5 --spec 2.2.1.2
  /flow deepagent_tdd plan5 --max 3 --yes
  /flow deepagent_tdd redo plan5 backend/src/test/java/aa/AlertServiceTest.java --comment "radius 500 m is inclusive"
"""
import json as _json
import os as _os
import re as _re
import shutil as _shutil
import subprocess as _sp
import sys as _sys
import time as _time


def _load(name: str, filename: str):
    import importlib.util as _iu
    here = _os.path.dirname(_os.path.abspath(__file__))
    spec = _iu.spec_from_file_location(name, _os.path.join(here, filename))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_sk = _load("_skeleton_td", "deepagent_skeleton.py")
_dcode = _sk._dcode

MARKER = _sk.MARKER
_TAG = "[deepagent_tdd]"
_VERDICTS = ("red OK", "broken", "vacuous", "not run", "written", "failed")
_TESTABILITY = ("unit", "integration", "arch-rule", "manual")


# ── state ────────────────────────────────────────────────────────────────────

def _tests_path(plan: str) -> str:
    return _os.path.join(_sk._state_dir(plan), "tests.json")


def load_tests(plan: str) -> dict:
    p = _tests_path(plan)
    if _os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            return _json.load(f)
    return {"tests": {}, "specs": {}}


def save_tests(plan: str, reg: dict):
    _os.makedirs(_sk._state_dir(plan), exist_ok=True)
    with open(_tests_path(plan), "w", encoding="utf-8") as f:
        _json.dump(reg, f, indent=1, ensure_ascii=False)


def _prev_path(plan: str, rel: str) -> str:
    return _os.path.join(_sk._state_dir(plan), "prev", rel)


# ── the spec file: TESTABILITY line, TDD_TESTS section ───────────────────────

def read_tdd_section(raw: str) -> list:
    """TDD_TESTS: entries -> [{path, status, extra: [indented lines]}]."""
    out, inside = [], False
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("TDD_TESTS:"):
            inside = True
            continue
        if not inside:
            continue
        if s.startswith("SOURCE:") or (_sk._SECTION_RE.match(s) and not line.startswith(" ")):
            break
        if s.startswith("- "):
            m = _re.match(r"^- (\S+)\s*(?:\[([^\]]*)\])?", s)
            if m:
                out.append({"path": m.group(1), "status": m.group(2) or "", "extra": []})
        elif s and out and line.startswith((" ", "\t")):
            out[-1]["extra"].append(s)
    return out


def write_tdd_section(path: str, entries: list):
    lines = []
    for e in entries:
        lines.append(f"- {e['path']}  [{e['status']}]")
        lines += [f"  {x}" for x in e.get("extra", [])]
    _sk.write_section(path, "TDD_TESTS", lines)


def set_testability(path: str, value: str):
    """One line `TESTABILITY: x`, before SKELETON_FILES / TDD_TESTS / SOURCE."""
    lines = [l for l in _sk._read(path).splitlines()
             if not l.strip().startswith("TESTABILITY:")]
    idx = len(lines)
    for i, l in enumerate(lines):
        if l.strip().startswith(("SKELETON_FILES:", "TDD_TESTS:", "SOURCE:")):
            idx = i
            break
    head = lines[:idx]
    while head and not head[-1].strip():
        head.pop()
    lines = head + ["", f"TESTABILITY: {value}", ""] + lines[idx:]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).rstrip("\n") + "\n")


def spec_body(raw: str) -> str:
    """The spec for the model: no SOURCE, no SKELETON_FILES, no TDD_TESTS, no TESTABILITY."""
    text = _sk.spec_text(raw)
    text = _sk._drop_section(text, "TDD_TESTS")
    return "\n".join(l for l in text.splitlines()
                     if not l.strip().startswith("TESTABILITY:")).strip()


def skeleton_files(raw: str) -> list:
    """Paths of the spec's SKELETON_FILES it stands on: written by it (created /
    extended) or made by an earlier spec and only used (uses) -- not failed / none."""
    out, inside = [], False
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("SKELETON_FILES:"):
            inside = True
            continue
        if inside and (s.startswith("SOURCE:") or _sk._SECTION_RE.match(s)):
            break
        m = _re.match(r"^- (\S+)\s+\[(created|extended|uses)\]", s) if inside else None
        if m:
            out.append(m.group(1))
    return out


# ── the plan ─────────────────────────────────────────────────────────────────

def parse_tests_plan(text: str) -> tuple:
    """-> (testability, blocks, manual_reason). block = test/module/targets/cases."""
    testability = _sk._field(text, "TESTABILITY").lower().split()[0].strip("|,.") \
        if _sk._field(text, "TESTABILITY") else ""
    manual = _sk._field(text, "MANUAL")
    blocks, cur, in_cases = [], None, False
    for line in text.splitlines():
        s = line.strip().lstrip("*").strip()
        key = s.split(":", 1)[0].strip().upper() if ":" in s else ""
        if key == "TEST":
            cur = {"test": _sk._norm(s.split(":", 1)[1]), "module": "", "targets": [], "cases": []}
            blocks.append(cur)
            in_cases = False
        elif cur is None:
            continue
        elif key == "MODULE":
            cur["module"] = s.split(":", 1)[1].strip().strip("`")
            in_cases = False
        elif key == "TARGETS":
            v = s.split(":", 1)[1].strip()
            cur["targets"] = [p.strip().strip("`") for p in v.split(",") if _sk._none(p)]
            in_cases = False
        elif key == "CASES":
            in_cases = True
        elif in_cases and s.startswith("-"):
            cur["cases"].append(s.lstrip("-").strip())
    if testability not in _TESTABILITY:
        testability = "manual" if manual and not blocks else (testability or "")
    return testability, [b for b in blocks if b["test"]], manual


def check_tests_plan(blocks: list, modules: dict, known_names: set, sid: str,
                     owners: dict) -> list:
    """owners: test path -> spec id (tests.json). Fixes the module from the path."""
    errors, seen = [], set()
    for b in blocks:
        p = b["test"]
        if b["module"] not in modules:
            by_name = {n.lower(): n for n in modules}
            hits = sorted((n for n, m in modules.items() if m.get("test") and _sk._under(p, m["test"])),
                          key=lambda n: -len(modules[n]["test"]))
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
        tdir = _sk._norm(m.get("test") or "")
        if _os.path.isabs(p) or p.startswith("../") or "/../" in f"/{p}/":
            errors.append(f"{p}: the path must be relative to the project, without ..")
        elif _sk._hidden(p):
            errors.append(f"{p}: no path part may start with a dot")
        elif not tdir:
            errors.append(f"module {b['module']} has no test folder in tdd.yaml -- set `test` there")
        elif not _sk._under(p, tdir):
            errors.append(f"{p}: must be inside the test folder {tdir} of {b['module']}")
        elif _sk.wrong_extension(p, m):
            errors.append(_sk.wrong_extension(p, m))
        if owners.get(p) and owners[p] != sid:
            errors.append(f"{p}: is already the test of spec {owners[p]} -- choose another file name")
        if p in seen:
            errors.append(f"{p}: listed twice -- one TEST block per file")
        seen.add(p)
        unknown = [t for t in b["targets"]
                   if not all(part in known_names for part in _re.split(r"[.#:]+", t) if part)]
        if not b["targets"]:
            errors.append(f"{p}: TARGETS is empty")
        elif known_names and unknown:
            errors.append(f"{p}: TARGETS not declared in the skeleton: {', '.join(unknown)} "
                          f"(declared: {', '.join(sorted(known_names))[:300]})")
        if not b["cases"]:
            errors.append(f"{p}: no CASES")
    return errors


def _show(testability: str, blocks: list) -> str:
    out = [f"  TESTABILITY: {testability}"]
    for b in blocks:
        out.append(f"  {b['test']}  [{b['module']}]  targets: {', '.join(b['targets'])}")
        out += [f"      - {c}" for c in b["cases"]]
    return "\n".join(out)


def _plan_text(testability: str, blocks: list) -> str:
    out = [f"TESTABILITY: {testability}", ""]
    for b in blocks:
        out += [f"TEST: {b['test']}", f"MODULE: {b['module']}",
                f"TARGETS: {', '.join(b['targets'])}", "CASES:"]
        out += [f"  - {c}" for c in b["cases"]] + [""]
    return "\n".join(out)


# ── context: the skeleton the tests are written against ──────────────────────

def _skeleton_context(paths: list, skreg: dict, budget: int = 0) -> str:
    """The spec's own skeleton files whole, then the files they use (registry
    neighbours: a file whose defines appear in them), within a char budget."""
    budget = budget or _sk._cap(9000, 0.45)
    root = _os.getcwd()
    chosen = [p for p in paths if _os.path.isfile(_os.path.join(root, p))]
    texts = {p: _sk._read(_os.path.join(root, p)) for p in chosen}
    for path, info in sorted(skreg.get("files", {}).items()):
        if path in texts or not _os.path.isfile(_os.path.join(root, path)):
            continue
        if any(_re.search(r"(?<![A-Za-z0-9_])" + _re.escape(d) + r"(?![A-Za-z0-9_])", t)
               for d in info.get("defines", []) for t in list(texts.values())[:len(chosen)]):
            texts[path] = _sk._read(_os.path.join(root, path))
    parts, used = [], 0
    for p, t in texts.items():
        block = f"File {p}:\n```\n{t}\n```"
        if used + len(block) > budget and parts:
            parts.append(f"(more files left out: {', '.join(k for k in texts if k not in ''.join(parts))[:300]})")
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts) or "(no skeleton files)"


def _tree_axis(plan: str) -> str:
    meta = _os.path.join(_os.getcwd(), ".1bcoder", "planMD", plan, "_deepagent_meta.yaml")
    if not _os.path.isfile(meta):
        return ""
    try:
        with open(meta, encoding="utf-8") as f:
            labels = (_sk._yaml.safe_load(f) or {}).get("plan_labels") or []
    except Exception:
        return ""
    return " -> ".join(str(l)[:80] for l in labels)


def _modules_table(modules: dict) -> str:
    return "\n".join(f"- {n}: language {m.get('lang')}"
                     + (f" (files {', '.join(m['extensions'])})" if m.get("extensions") else "")
                     + f", test folder {m.get('test') or '-'}, "
                     f"test libraries {', '.join(m.get('test_libs') or []) or '-'}, "
                     f"test command `{m.get('test_cmd') or '-'}`"
                     for n, m in modules.items())


# ── the red check ────────────────────────────────────────────────────────────

def stub_name(stub: str) -> str:
    """The exception / call of the module's stub statement: NotImplementedError,
    UnsupportedOperationException, TODO, fatalError, unimplemented …"""
    m = _re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*!?\s*\(", stub or "")
    return m.group(1) if m else ""


def _test_cmd(module: dict, rel: str) -> str:
    cmd = module.get("test_cmd") or ""
    stem = _os.path.splitext(_os.path.basename(rel))[0]
    return cmd.replace("{test}", f'"{rel}"').replace("{test_class}", stem)


def run_test(cmd: str, timeout: int = 900) -> tuple:
    """-> (exit code or None when the program is missing, output)."""
    try:
        r = _sp.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout,
                    cwd=_os.getcwd(), encoding="utf-8", errors="replace",
                    env=_sk.quiet_env())
    except _sp.TimeoutExpired:
        return 1, f"timed out after {timeout} s"
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    if r.returncode and _sk.program_missing(out):
        return None, out
    return r.returncode, out


def classify(code, output: str) -> str:
    if code is None:
        return "not run"
    if code == 0:
        return "vacuous"
    return "red OK" if MARKER in output else "broken"


def static_check(content: str, sid: str, block: dict, module: dict) -> list:
    errors = []
    if not content.strip():
        return ["the file is empty"]
    if sid not in content:
        errors.append(f"the spec id {sid} is not in the file (first line: a comment with it)")
    for t in block["targets"]:
        name = t.split(".")[-1]
        if not _re.search(r"(?<![A-Za-z0-9_])" + _re.escape(name) + r"(?![A-Za-z0-9_])", content):
            errors.append(f"{t} is never used -- the test must call the code under test")
    sname = stub_name(module.get("stub", ""))
    if MARKER in content:
        errors.append(f"the test mentions {MARKER} -- never expect the stub")
    # an all-capitals call (Kotlin TODO) only as a call -- "// TODO" in a comment is fine
    tail = r"\s*\(" if sname.isupper() else r"(?![A-Za-z0-9_])"
    if sname and _re.search(r"(?<![A-Za-z0-9_])" + _re.escape(sname) + tail, content):
        errors.append(f"the test mentions {sname} -- never catch or expect the stub; "
                      f"assert what the spec says the code returns or raises")
    return errors


def _tail(text: str, n: int = 40) -> str:
    lines = [l for l in (text or "").splitlines() if l.strip()]
    return "\n".join(lines[-n:])[-3000:]


# ── writing one test file ────────────────────────────────────────────────────

def _file_user(sid: str, body: str, block: dict, module: dict, context: str,
               conventions: str = "", comment: str = "", previous: str = "") -> str:
    parts = [f"Language: {module.get('lang')}",
             f"Test framework / libraries: {', '.join(module.get('test_libs') or []) or 'the usual one'}",
             f"Test file: {block['test']}",
             f"It is run with: {_test_cmd(module, block['test'])}",
             f"Spec id: {sid}",
             f"Under test: {', '.join(block['targets'])}",
             "Cases:\n" + "\n".join(f"  - {c}" for c in block["cases"]),
             f"The skeleton (the code under test, bodies are stubs):\n{context}",
             f"The spec:\n{body[:_sk._cap(4000, 0.3)]}"]
    if conventions:
        parts.append(f"Existing tests and conventions found in the project:\n{conventions[:_sk._cap(3000, 0.15)]}")
    if previous:
        parts.append(f"The previous version of this test:\n```\n{previous[:_sk._cap(4000, 0.25)]}\n```")
    if comment:
        parts.append(f"A person reviewed the previous version and says -- follow it:\n{comment}")
    return "\n\n".join(parts)


def write_test(chat, plan: str, sid: str, body: str, block: dict, module: dict,
               context: str, retries: int = 2, norun: bool = False,
               conventions: str = "", comment: str = "", previous: str = "") -> tuple:
    """-> (verdict, note). The last version stays on disk unless it never got there."""
    rel = block["test"]
    full = _os.path.join(_os.getcwd(), rel)
    system = _sk._fill(_sk._prompt_text("tests_file"),
                       stub_name=stub_name(module.get("stub", "")) or "the stub's exception")
    user = _file_user(sid, body, block, module, context, conventions, comment, previous)
    agreed = _sk._ag.context(_sk._agdir(plan), body[:800],
                             _sk._cap(_sk._ag.STATE["chars"] or 4000, 0.15), "tdd")
    if agreed:
        user += "\n\n" + agreed
    errors, verdict, note, written = [], "failed", "", False
    for attempt in range(retries + 1):
        prompt = user
        if errors:
            prompt += ("\n\nYour previous version was rejected:\n"
                       + "\n".join(f"- {e}" for e in errors)
                       + "\nWrite the whole test file again, fixed.")
        reply = _sk._ask(chat, system, prompt, f"{sid} {rel}")
        if not reply:
            return ("failed", "no answer") if not written else (verdict, note)
        content = _dcode._extract_code(reply)[0].rstrip() + "\n"
        errors = static_check(content, sid, block, module)
        if errors:
            print(f"{_TAG}   {rel}: attempt {attempt + 1} rejected -- {errors[0][:160]}")
            continue
        _os.makedirs(_os.path.dirname(full) or ".", exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        written = True
        if norun:
            return "written", ""
        if not module.get("test_cmd"):
            return "not run", "no test_cmd in tdd.yaml"
        code, out = run_test(_test_cmd(module, rel))
        verdict = classify(code, out)
        print(f"{_TAG}   {rel}: {verdict}")
        if verdict in ("red OK", "not run"):
            return verdict, "" if verdict == "red OK" else "the test runner is not installed"
        if verdict == "vacuous":
            note = "passes against the stubs"
            errors = ["the test PASSES while every body is still a stub -- it checks nothing. "
                      "Call the code under test and assert the result the spec asks for."]
        else:
            note = _tail(out, 3)[:200]
            errors = [f"the test fails, but NOT because of the stub ({MARKER} is not in the "
                      f"output) -- an import, a name, a signature or the setup is wrong. "
                      f"Runner output:\n{_tail(out)}"]
    return (verdict if written else "failed"), (note or (errors[0][:200] if errors else ""))


# ── one spec ─────────────────────────────────────────────────────────────────

def _conventions(chat, module_names: list, modules: dict, body: str) -> str:
    arch = _load("_arch_td", "deepagent_architect.py")
    dirs = ", ".join(f"{modules[n].get('test')} ({modules[n].get('lang')})" for n in module_names)
    q = (f"We are about to write tests for this spec:\n{body[:2000]}\n\n"
         f"Look in the test folders {dirs}: which test files, fixtures, helpers, base "
         f"classes and naming conventions exist already? Report exact paths and a short "
         f"example of how an existing test is written. If there are none, say so.")
    return arch._run_research_agent(chat, q)


def run_spec(chat, plan: str, sid: str, k: int, n: int, cfg: dict, skreg: dict, treg: dict,
             yes: bool = False, agent: bool = False, retries: int = 2, norun: bool = False) -> str:
    """-> done | manual | skipped | quit"""
    path = _sk._spec_file(plan, sid)
    raw = _sk._read(path)
    modules = cfg["modules"]
    title = raw.splitlines()[0].lstrip("#").strip() if raw.strip() else sid
    print(f"\n{_TAG} === spec {sid} ({k}/{n}): {title[:90]} ===")
    files = skeleton_files(raw)
    if not files:
        print(f"{_TAG} no skeleton files in the spec -- run /flow deepagent_skeleton {plan} first"
              if not _sk.has_section(path, "SKELETON_FILES") else
              f"{_TAG} the skeleton has no files for this spec -- nothing to test against")
        return "skipped"
    body = spec_body(raw)
    context = _skeleton_context(files, skreg)
    # a TARGET must be a word of the skeleton: a type (registry) or a member (file text)
    known = set(_re.findall(r"[A-Za-z_][A-Za-z0-9_]*", context))
    for info in skreg.get("files", {}).values():
        known.update(info.get("defines", []))
    owners = {p: t.get("spec") for p, t in treg["tests"].items()}
    axis = _tree_axis(plan)

    system = _sk._prompt_text("tests_plan")
    testability, blocks, manual, errors = "", [], "", None
    for _attempt in range(2):
        parts = [f"Spec {sid} (spec {k} of {n} in this plan).",
                 f"Modules:\n{_modules_table(modules)}"]
        if axis:
            parts.append(f"The plan tree this spec came from had the levels: {axis}")
        parts += [f"The skeleton of this spec:\n{context}", f"The spec:\n{body[:_sk._cap(5000, 0.35)]}"]
        if errors:
            parts.append("Your previous answer had these problems -- answer again, fixed:\n"
                         + "\n".join(f"- {e}" for e in errors))
        parts.append("TARGETS are names of the code under test, never names of tests. "
                     "Now plan the tests, exactly in the form described.")
        prompt = "\n\n".join(parts) + _sk._ag.block(
            _sk._agdir(plan), body[:800], _sk._cap(_sk._ag.STATE["chars"] or 4000, 0.2),
            _sk._ag.TEST_HINT, "tdd")
        reply = _sk._ask(chat, system, prompt, f"{sid} tests plan")
        if not reply:
            return "skipped"
        reply = _sk._ag.take(_sk._agdir(plan), f"tdd:{sid}", reply, hint=_sk._ag.TEST_HINT, stage="tdd")
        testability, blocks, manual = parse_tests_plan(reply)
        if testability == "manual":
            break
        errors = check_tests_plan(blocks, modules, known, sid, owners) if blocks else \
            ["no TEST: block found (or TESTABILITY: manual with MANUAL: <why>)"]
        if testability not in _TESTABILITY:
            errors.append(f"TESTABILITY must be one of {', '.join(_TESTABILITY)}")
        if not errors:
            break
        print(f"{_TAG} plan rejected: " + "; ".join(errors)[:300])

    if testability == "manual":
        reason = manual or "no program can check it"
        print(f"{_TAG} manual: {reason}")
        set_testability(path, "manual")
        write_tdd_section(path, [{"path": "none", "status": "manual", "extra": [f"why: {reason}"]}])
        treg["specs"][sid] = {"status": "manual", "reason": reason}
        save_tests(plan, treg)
        return "manual"
    if errors:
        print(f"{_TAG} spec {sid}: the plan still has problems, skipped: " + "; ".join(errors)[:300])
        return "skipped"

    while not yes:
        print(_show(testability, blocks))
        ans = _sk._input(chat, "[Enter] write  [e] edit  [s] skip spec  [q] quit: ").lower()
        if ans.startswith("q"):
            return "quit"
        if ans.startswith("s"):
            return "skipped"
        if ans.startswith("e"):
            mod = _sys.modules.get(chat.__class__.__module__)
            editor = getattr(mod, "_multiline_input", None)
            if editor:
                res = editor(default=_plan_text(testability, blocks))
                text = res[0] if isinstance(res, tuple) else res
                if text and text.strip():
                    t2, b2, _m = parse_tests_plan(text)
                    if b2:
                        testability, blocks = t2 or testability, b2
                errs = check_tests_plan(blocks, modules, known, sid, owners)
                if errs:
                    print(f"{_TAG} the edited plan has problems: " + "; ".join(errs))
            else:
                print(f"{_TAG} no editor here -- plan kept as it is")
            continue
        break
    if yes:
        print(_show(testability, blocks))

    conventions = _conventions(chat, sorted({b["module"] for b in blocks}), modules, body) \
        if agent else ""
    old = {e["path"]: e for e in read_tdd_section(raw)}
    entries = []
    for b in blocks:
        rel = b["test"]
        full = _os.path.join(_os.getcwd(), rel)
        previous = ""
        if _os.path.isfile(full):              # --redo over an existing test: keep the old one
            prev = _prev_path(plan, rel)
            _os.makedirs(_os.path.dirname(prev), exist_ok=True)
            _shutil.copyfile(full, prev)
            previous = _sk._read(full)
        verdict, note = write_test(chat, plan, sid, body, b, modules[b["module"]], context,
                                   retries, norun, conventions, "", previous)
        extra = [x for x in old.get(rel, {}).get("extra", []) if not x.startswith("note:")]
        if note and verdict != "red OK":
            extra.append(f"note: {note.splitlines()[0][:160]}")
        entries.append({"path": rel, "status": verdict, "extra": extra})
        _record(plan, treg, rel, sid, b, verdict)

    set_testability(path, testability)
    write_tdd_section(path, entries)
    treg["specs"][sid] = {"status": "done", "testability": testability,
                          "tests": [b["test"] for b in blocks], "at": _time.time()}
    save_tests(plan, treg)
    return "done"


def _record(plan: str, treg: dict, rel: str, sid: str, block: dict, verdict: str):
    full = _os.path.join(_os.getcwd(), rel)
    treg["tests"][rel] = {"spec": sid, "module": block["module"], "targets": block["targets"],
                          "cases": block["cases"], "status": verdict,
                          "sha": _sk._sha(full) if _os.path.isfile(full) else ""}


def run_tests(chat, plan: str, only: str = "", max_specs: int = 0, redo: bool = False,
              yes: bool = False, agent: bool = False, retries: int = 2, norun: bool = False):
    cfg = _sk._load_cfg(plan)
    if not cfg.get("modules"):
        print(f"{_TAG} no {_os.path.relpath(_sk._yaml_path(plan))} -- run first:\n"
              f"  /flow deepagent_skeleton structure {plan} --lang <language>\n"
              f"  /flow deepagent_skeleton {plan}")
        return
    ids = _sk.list_specs(plan)
    if not ids:
        print(f"{_TAG} no specs in {_os.path.relpath(_sk._spec_dir(plan))}")
        return
    if only:
        if only not in ids:
            print(f"{_TAG} no spec_{only}.md")
            return
        ids = [only]
    ordered = _sk.order_specs(plan, ids)
    skreg = _sk._load_registry(plan)
    treg = load_tests(plan)
    todo = [s for s in ordered if redo or not (
        _sk.has_section(_sk._spec_file(plan, s), "TDD_TESTS") or s in treg["specs"])]
    print(f"{_TAG} plan {plan}: {len(ordered)} spec(s), {len(todo)} to do")
    if todo:
        # the tests' own contract, written having seen the earlier ones
        _sk._ag.ensure_contract(_sk._agdir(plan), _sk.stage_task(plan, ordered, cfg["modules"]), "tdd")
    count, verdicts = 0, {}
    for k, sid in enumerate(todo, 1):
        if max_specs and count >= max_specs:
            print(f"{_TAG} --max {max_specs} reached")
            break
        try:
            status = run_spec(chat, plan, sid, k, len(todo), cfg, skreg, treg, yes=yes,
                              agent=agent, retries=retries, norun=norun)
        except _dcode._StopGeneration:
            status = "quit"
        if status == "quit":
            print(f"{_TAG} stopped -- run the same command to go on")
            break
        count += 1
    for t in treg["tests"].values():
        verdicts[t["status"]] = verdicts.get(t["status"], 0) + 1
    print(f"\n{_TAG} {count} spec(s) this run; tests of the plan: "
          + (", ".join(f"{v} {n}" for v, n in sorted(verdicts.items())) or "none"))


# ── redo one test ────────────────────────────────────────────────────────────

def run_redo(chat, plan: str, rel: str, comment: str = "", retries: int = 2) -> str:
    rel = _sk._norm(rel)
    cfg = _sk._load_cfg(plan)
    treg = load_tests(plan)
    info = treg["tests"].get(rel)
    if not info or not cfg.get("modules"):
        print(f"{_TAG} {rel} is not a test of plan {plan} (tests.json)")
        return "failed"
    sid = info["spec"]
    path = _sk._spec_file(plan, sid)
    raw = _sk._read(path)
    entries = read_tdd_section(raw)
    entry = next((e for e in entries if e["path"] == rel), None)
    if entry is None:
        entry = {"path": rel, "status": info.get("status", ""), "extra": []}
        entries.append(entry)
    if comment:
        entry["extra"].append(f"comment: {comment} -- {_time.strftime('%Y-%m-%d')}")
        write_tdd_section(path, entries)
    said = "\n".join(x.split(":", 1)[1].strip() for x in entry["extra"]
                     if x.startswith("comment:"))
    if not said:
        print(f"{_TAG} no comment for {rel} -- give --comment \"<what is wrong>\" "
              f"(or write `comment:` under it in the spec's TDD_TESTS)")
        return "failed"
    module = cfg["modules"].get(info["module"]) or next(iter(cfg["modules"].values()))
    block = {"test": rel, "module": info["module"], "targets": info.get("targets", []),
             "cases": info.get("cases", [])}
    full = _os.path.join(_os.getcwd(), rel)
    previous = ""
    if _os.path.isfile(full):
        prev = _prev_path(plan, rel)
        _os.makedirs(_os.path.dirname(prev), exist_ok=True)
        _shutil.copyfile(full, prev)
        previous = _sk._read(full)
    skreg = _sk._load_registry(plan)
    context = _skeleton_context(skeleton_files(raw), skreg)
    print(f"{_TAG} redo {rel} (spec {sid}) with: {said[:160]}")
    verdict, note = write_test(chat, plan, sid, spec_body(raw), block, module, context,
                               retries, False, "", said, previous)
    entry["status"] = verdict
    entry["extra"] = [x for x in entry["extra"] if not x.startswith(("note:", "green"))]
    if note and verdict != "red OK":
        entry["extra"].append(f"note: {note.splitlines()[0][:160]}")
    write_tdd_section(path, entries)
    _record(plan, treg, rel, sid, block, verdict)
    treg["tests"][rel]["redone_at"] = _time.time()
    save_tests(plan, treg)
    print(f"{_TAG} {rel}: {verdict}  (old version: {_os.path.relpath(_prev_path(plan, rel))})")
    return verdict


# ── red alone, undo ──────────────────────────────────────────────────────────

def run_red(plan: str, only: str = "") -> dict:
    cfg = _sk._load_cfg(plan)
    treg = load_tests(plan)
    counts, by_spec = {}, {}
    for rel, info in sorted(treg["tests"].items()):
        if only and info["spec"] != only:
            continue
        module = cfg.get("modules", {}).get(info["module"])
        full = _os.path.join(_os.getcwd(), rel)
        if not module or not _os.path.isfile(full):
            verdict = "failed"
        elif not module.get("test_cmd"):
            verdict = "not run"
        else:
            verdict = classify(*run_test(_test_cmd(module, rel)))
        info["status"] = verdict
        counts[verdict] = counts.get(verdict, 0) + 1
        by_spec.setdefault(info["spec"], {})[rel] = verdict
        print(f"{_TAG} {verdict:8} {rel}")
    for sid, tests in by_spec.items():
        path = _sk._spec_file(plan, sid)
        if not _os.path.isfile(path):
            continue
        entries = read_tdd_section(_sk._read(path))
        for e in entries:
            if e["path"] in tests:
                e["status"] = tests[e["path"]]
        write_tdd_section(path, entries)
    save_tests(plan, treg)
    print(f"{_TAG} red: " + (", ".join(f"{v} {n}" for v, n in sorted(counts.items())) or "no tests"))
    return counts


def run_undo(plan: str, only: str = ""):
    treg = load_tests(plan)
    removed, kept = 0, []
    for rel, info in list(treg["tests"].items()):
        if only and info["spec"] != only:
            continue
        full = _os.path.join(_os.getcwd(), rel)
        if _os.path.isfile(full) and info.get("sha") and _sk._sha(full) != info["sha"]:
            kept.append(rel)
            continue
        if _os.path.isfile(full):
            _os.remove(full)
            _sk.remove_empty_parents(full)
            removed += 1
        del treg["tests"][rel]
    specs = [only] if only else list(treg["specs"])
    left = {i["spec"] for i in treg["tests"].values()}
    for sid in specs:
        if sid in left:
            continue
        treg["specs"].pop(sid, None)
        p = _sk._spec_file(plan, sid)
        if _os.path.isfile(p) and _sk.has_section(p, "TDD_TESTS"):
            _sk.write_section(p, "TDD_TESTS", None)
    save_tests(plan, treg)
    print(f"{_TAG} undo: {removed} test file(s) removed")
    for rel in kept:
        print(f"{_TAG}   kept {rel} -- changed since the flow wrote it")


# ── entry ────────────────────────────────────────────────────────────────────

def run(chat, args: str):
    args = (args or "").strip()
    if not args:
        print(__doc__)
        return
    args = _sk._ag.configure(args, chat)
    take = _sk._take
    comment, args = take(args, r'--comment\s+"([^"]*)"')
    only, args = take(args, r'--spec\s+(\S+)')
    mx, args = take(args, r'--max\s+(\d+)')
    retries, args = take(args, r'--retries\s+(\d+)')
    budget, args = take(args, r'--budget\s+(\d+)')
    _sk.set_budget(int(budget or 0))
    redo, args = take(args, r'--redo\b')
    yes, args = take(args, r'--yes\b|(?<!\S)-y\b')
    agent, args = take(args, r'--agent\b')
    norun, args = take(args, r'--norun\b')
    words = args.split()
    r = int(retries) if retries is not None else 2
    try:
        if words and words[0] == "redo":
            if len(words) < 3:
                print('usage: /flow deepagent_tdd redo <plan> <test path> [--comment "..."]')
                return
            run_redo(chat, words[1], words[2], comment or "", r)
        elif words and words[0] == "red":
            if len(words) < 2:
                print("usage: /flow deepagent_tdd red <plan> [--spec ID]")
                return
            run_red(words[1], only or "")
        elif words and words[0] == "undo":
            if len(words) < 2:
                print("usage: /flow deepagent_tdd undo <plan> [--spec ID]")
                return
            run_undo(words[1], only or "")
        elif len(words) == 1:
            run_tests(chat, words[0], only or "", int(mx or 0), bool(redo), bool(yes),
                      bool(agent), r, bool(norun))
        else:
            print(__doc__)
    except _dcode._StopGeneration:
        print(f"{_TAG} stopped -- partial progress saved")
