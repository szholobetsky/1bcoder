"""deepagent_build — the real code and its tests, spec by spec, from the idea cards (the author,
2026-11-11, variant 2: no stub skeleton -- the code first, whole, then the tests, then they are run).

After deepagent_pseudo (the idea cards in .1bcoder/pseudo/<plan>/, which spec touched which card in
its _pseudo.json), for every spec in order, TWO calls:
  1. the code (deepagent_tdd/build_code.txt): the spec, the specs' contract, the idea cards this
     spec touched (whole), the code of those files written so far (whole) -> every file whole, one
     "== <path>" section with one code block each;
  2. the tests (deepagent_tdd/build_tests.txt): the spec (its ACCEPTANCE CRITERIA and HOW TO TEST),
     the specs' contract, the code just written -> the test files.
Then the test command runs in the output folder (--test-cmd, the person's; nothing is run without
it) and its result is kept: passed / failed / error, the last lines of its output. No red check:
a test that passes is not proved to test the spec (variant 2, chosen knowing it).
--fix N: while the tests fail, up to N more calls: the code and the tests whole + their output ->
when they failed (deepagent_tdd/build_fix.txt) the model fixes the CODE, the tests stay; when they could
not even run -- an error, e.g. a test file name Python cannot import -- (build_fix_tests.txt) it fixes
the TESTS, the code stays; the tests run again; each try kept in _build.json "fixes". The author: do not
push for green -- a poor model's small slips are for a person to see and fix; the ideas come first.

--paranoid: before a code or test file is overwritten or removed its copy is kept as 1bcoder's
/bkup keeps one (<file>.bkup, older ones <file>.bkup(n), nothing deleted); a test file another spec
wrote may be written over -- that is allowed (the author), the copy is the guard.

Of an idea card the model sees only this spec's own section ("## spec <id>") whole and the rest as an
outline (the author, 2026-11-11: the less a small model is shown the better); a card with no sections
whole.

What the model reads is only the spec, the specs' contract and the files (the author: the plan's
contract and ontology are not needed any more here).

Rules Python keeps: the same paths as deepagent_pseudo (relative, inside the output folder, no "..",
no dot part); a section's single code block is the file (the text around it dropped); a code file
written before but too long to show is not overwritten (left as it is, said in the log).

State: .1bcoder/build/<plan>/_build.json {spec: {code, tests, result, output}} -- resumable; --redo.

Usage:
  /flow deepagent_build <plan> [--spec ID] [--max N] [--redo] [--cards DIR] [--out DIR]
                        [--test-cmd "python -m pytest -q"] [--fix N] [--paranoid]
  <plan>  the plan's name; last = the newest plan
"""
import json as _json
import os as _os
import re as _re
import subprocess as _sp


def _load(name: str):
    import importlib.util as _iu
    here = _os.path.dirname(_os.path.abspath(__file__))
    spec = _iu.spec_from_file_location("_dbd_" + name, _os.path.join(here, name + ".py"))
    mod = _iu.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_dp = _load("deepagent_pseudo")
_ds, _ag = _dp._ds, _dp._ag
STATE_FILE = "_build.json"
CODE_SYSTEM = "You write the real code of a project's files. Output only the files."
TEST_SYSTEM = "You write the automated tests of a project. Output only the test files."


def code_of(body: str) -> str:
    """A section's file: its one code block when it has one (the words around it dropped), else
    the section as it is."""
    blocks = _re.findall(r"^\s*```[^\n]*\n(.*?)\n\s*```\s*$", body or "", _re.S | _re.M)
    return (blocks[0] if len(blocks) == 1 else (body or "")).rstrip() + "\n"


def sections(reply: str) -> tuple:
    """({path: file text}, refused paths) of an answer of "== <path>" sections."""
    _f, _t, raw, refused = _dp.parse(reply)
    return {p: code_of(b) for p, b in raw.items() if b.strip()}, refused


def _show(base: str, paths: list, chars: int) -> tuple:
    """([(path, text)] shown whole, [paths too long]) of the files that exist under base."""
    shown, long_, size = [], [], 0
    for p in paths:
        full = _os.path.join(base, p)
        if not _os.path.isfile(full):
            continue
        text = _dp._read(full)
        if size + len(text) > chars:
            long_.append(p)
            continue
        shown.append((p, text))
        size += len(text) + len(p) + 8
    return shown, long_


def _contract(adir: str) -> str:
    return _ag.contract_block(adir, "spec") if adir else ""


def card_for(text: str, spec_id: str) -> str:
    """What a small model sees of an idea card: this spec's own section ("## spec <id>") whole and
    the rest as an outline (the author: the less shown the better); a card with no sections (made
    before them) whole."""
    m = _re.search(r"^## spec " + _re.escape(spec_id) + r"\s*$", text or "", _re.M)
    if not m:
        return text
    nxt = _re.compile(r"^## spec \S+\s*$", _re.M).search(text, m.end())
    own = text[m.start():nxt.start() if nxt else len(text)].rstrip()
    rest = (text[:m.start()] + (text[nxt.start():] if nxt else "")).strip()
    if not rest:
        return own + "\n"
    return own + "\n\n" + _dp.outline(rest).replace("(an outline: the file is too long to show whole)",
                                                     "(the other specs' parts, as an outline)") + "\n"


def code_prompt(spec_id, spec_text, cards_dir, out_dir, adir, files, budget) -> tuple:
    parts = [c for c in (_contract(adir),) if c]
    cards, _l = _show(cards_dir, files, int(budget * 0.35))
    cards = [(p, card_for(t, spec_id)) for p, t in cards]
    if cards:
        parts.append("The idea cards of this spec's files:\n\n" +
                     "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in cards))
    code, long_ = _show(out_dir, files, int(budget * 0.3))
    if code:
        parts.append("The code of these files written so far (write each again whole):\n\n" +
                     "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in code))
    parts.append("The files of this spec:\n" + "\n".join(f"- {f}" for f in files))
    parts.append(_ds._prompt_text("build_code"))
    parts.append(f"The spec {spec_id}:\n{spec_text[:int(budget * 0.25)]}")
    return "\n\n".join(parts), [p for p, _t in code], long_


def test_prompt(spec_id, spec_text, out_dir, adir, code_files, budget) -> str:
    parts = [c for c in (_contract(adir),) if c]
    code, _l = _show(out_dir, code_files, int(budget * 0.5))
    if code:
        parts.append("The code of this spec, as written:\n\n" +
                     "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in code))
    parts.append(_ds._prompt_text("build_tests"))
    parts.append(f"The spec {spec_id}:\n{spec_text[:int(budget * 0.3)]}")
    return "\n\n".join(parts)


def fix_prompt(spec_id, spec_text, out_dir, adir, code_files, test_files, output, budget,
               what: str = "build_fix") -> str:
    """--fix: the code and the tests of the spec (whole), the tests' output; the code is fixed
    (build_fix) -- or the tests, when they could not even run (build_fix_tests)."""
    parts = [c for c in (_contract(adir),) if c]
    code, _l = _show(out_dir, code_files, int(budget * 0.4))
    tests, _l = _show(out_dir, test_files, int(budget * 0.2))
    parts.append("The code:\n\n" + "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in code))
    parts.append("The tests:\n\n" + "\n\n".join(f"== {p}\n{t.rstrip()}" for p, t in tests))
    parts.append("Their output:\n" + (output or "")[-int(budget * 0.15):])
    parts.append(_ds._prompt_text(what))
    parts.append(f"The spec {spec_id}:\n{spec_text[:int(budget * 0.15)]}")
    return "\n\n".join(parts)


def put(out_dir: str, files: dict, may_replace: list) -> tuple:
    """Write the files. A file already there is replaced only when it was shown (in may_replace).
    -> (written, kept)."""
    written, kept = [], []
    for p, text in files.items():
        full = _os.path.join(out_dir, p)
        if _os.path.isfile(full) and p not in may_replace:
            kept.append(p)
            continue
        _os.makedirs(_os.path.dirname(full) or out_dir, exist_ok=True)
        _dp.keep(full)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)
        written.append(p)
    return written, kept


def run_tests(out_dir: str, cmd: str, tests: list, timeout: int = 300) -> tuple:
    """(passed | failed | error, the last lines of the output)."""
    line = cmd.replace("{tests}", " ".join(f'"{t}"' for t in tests)) if "{tests}" in cmd \
        else cmd + " " + " ".join(f'"{t}"' for t in tests)
    try:
        r = _sp.run(line, shell=True, cwd=out_dir, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=timeout)
    except _sp.TimeoutExpired:
        return "error", f"timed out after {timeout} s: {line}"
    out = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    tail = "\n".join(out[-25:])
    return ("passed" if r.returncode == 0 else "failed" if r.returncode == 1 else "error"), tail


def _flags(args: str):
    def take(rx):
        nonlocal args
        m = _re.search(rx, args)
        if not m:
            return None
        args = (args[:m.start()] + args[m.end():]).strip()
        return next((g for g in m.groups() if g), "") if m.groups() else True
    spec = take(r"--spec\s+(\S+)")
    mx = take(r"--max\s+(\d+)")
    redo = bool(take(r"--redo\b"))
    cards = take(r'--cards\s+(?:"([^"]+)"|(\S+))')
    out = take(r'--out\s+(?:"([^"]+)"|(\S+))')
    cmd = take(r'--test-cmd\s+(?:"([^"]+)"|(\S+))')
    fix = take(r"--fix\s+(\d+)")
    _dp.PARANOID["on"] = bool(take(r"--paranoid\b"))
    args = _re.sub(r"--yes\b|(?<!\S)-y\b", "", args).strip()
    return args, spec, int(mx) if mx else 0, redo, cards, out, cmd, int(fix) if fix else 0


def run(chat, args: str):
    args = _ag.configure((args or "").strip(), chat)
    name, only, mx, redo, cards, out, cmd, fix = _flags(args)
    if not name:
        print('NOT DONE - WRONG COMMAND FORMAT\nusage: /flow deepagent_build <plan> [--spec ID] [--max N] '
              '[--redo] [--cards DIR] [--out DIR] [--test-cmd "..."]')
        return
    plan_dir = _ag.plan_path(name)
    plan = _os.path.basename(plan_dir.rstrip("/\\"))
    root = _os.path.join(_os.getcwd(), ".1bcoder")
    specs = _dp._spec_files(_os.path.join(root, "spec", plan))
    cards_dir = _os.path.abspath(cards or _os.path.join(root, "pseudo", plan))
    out_dir = _os.path.abspath(out or _os.path.join(root, "build", plan))
    try:
        with open(_os.path.join(cards_dir, _dp.STATE_FILE), encoding="utf-8") as f:
            touched = _json.load(f)
    except (OSError, ValueError):
        print(f"[deepagent_build] no idea cards in {cards_dir} -- /flow deepagent_pseudo {plan} first")
        return
    _os.makedirs(out_dir, exist_ok=True)
    adir = _ag.dir_for(plan_dir)
    if not _ag.read_contract(adir, "spec"):
        print(f"[deepagent_build] no contract of the specs -- /flow deepagent_spec contract {plan} first is advised")
    state_path = _os.path.join(out_dir, STATE_FILE)
    try:
        with open(state_path, encoding="utf-8") as f:
            done = _json.load(f)
    except (OSError, ValueError):
        done = {}
    budget = int((int(getattr(chat, "num_ctx", 0) or 8192)) * 3.5 * 0.7)
    if not cmd:
        print("[deepagent_build] no --test-cmd: the tests are written, not run")
    print(f"[deepagent_build] plan {plan}: cards {cards_dir} -> {out_dir}")
    n = 0
    for sid, path in specs:
        if (only and sid != only) or sid not in touched or (sid in done and not redo):
            continue
        if mx and n >= mx:
            print(f"[deepagent_build] --max {mx} reached")
            break
        n += 1
        text = _dp._read(path)
        files = list(touched[sid])
        prompt, shown, long_ = code_prompt(sid, text, cards_dir, out_dir, adir, files, budget)
        print(f"\n[deepagent_build] === spec {sid}: code of {len(files)} file(s) ({len(prompt)} chars) ===")
        if long_:
            print(f"  too long to show, kept as they are: {', '.join(long_)}")
        code, refused = sections(chat._stream_chat([{"role": "system", "content": CODE_SYSTEM},
                                                    {"role": "user", "content": prompt}]) or "")
        written, kept = put(out_dir, code, shown)
        for p in written:
            print(f"  code     {p}")
        for p in kept + refused:
            print(f"  not written {p}")
        prompt = test_prompt(sid, text, out_dir, adir, written or files, budget)
        print(f"[deepagent_build] === spec {sid}: tests ({len(prompt)} chars) ===")
        tests, refused = sections(chat._stream_chat([{"role": "system", "content": TEST_SYSTEM},
                                                     {"role": "user", "content": prompt}]) or "")
        twritten, _k = put(out_dir, tests, list(tests))
        for p in twritten:
            print(f"  test     {p}")
        result, output, fixes = ("not run", "", [])
        if cmd and twritten:
            result, output = run_tests(out_dir, cmd, twritten)
            print(f"  tests: {result}\n" + "\n".join("    " + l for l in output.splitlines()[-8:]))
            code_files = sorted(set(written or files) | set(code))
            for k in range(1, fix + 1):
                if result == "passed":
                    break
                # failed: the code is fixed, the tests stay; error (the tests could not even run --
                # a bad file name, an import): the tests are fixed, the code stays
                tests_turn = result == "error"
                what = "build_fix_tests" if tests_turn else "build_fix"
                prompt = fix_prompt(sid, text, out_dir, adir, code_files, twritten, output, budget, what)
                print(f"[deepagent_build] === spec {sid}: fix {k}/{fix}, the {'tests' if tests_turn else 'code'}"
                      f" ({len(prompt)} chars) ===")
                fixed, _r = sections(chat._stream_chat(
                    [{"role": "system", "content": TEST_SYSTEM if tests_turn else CODE_SYSTEM},
                     {"role": "user", "content": prompt}]) or "")
                if tests_turn:
                    fixed = {p: t for p, t in fixed.items() if p not in code_files}
                    for old in twritten:                       # a test renamed replaces the old one
                        if old not in fixed and _os.path.isfile(_os.path.join(out_dir, old)) and fixed:
                            _dp.keep(_os.path.join(out_dir, old))
                            _os.remove(_os.path.join(out_dir, old))
                    twritten = sorted(fixed) if fixed else twritten
                else:
                    fixed = {p: t for p, t in fixed.items() if p not in twritten}     # the tests stay
                fw, _k = put(out_dir, fixed, list(fixed))
                for p in fw:
                    print(f"  fixed    {p}")
                result, output = run_tests(out_dir, cmd, twritten)
                fixes.append({"what": "tests" if tests_turn else "code", "files": fw, "result": result})
                print(f"  tests: {result}\n" + "\n".join("    " + l for l in output.splitlines()[-8:]))
        done[sid] = {"code": written, "tests": twritten, "result": result, "output": output, "fixes": fixes}
        with open(state_path, "w", encoding="utf-8") as f:
            _json.dump(done, f, ensure_ascii=False, indent=1)
    print(f"\n[deepagent_build] {n} spec(s) this run -> {out_dir}")
