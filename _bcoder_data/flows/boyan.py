"""boyan — narrow a task down to its files in the project's own words: you give it a word, it gives you ten.

    /flow boyan <task> [--steps N] [--project NAME]

boyan (the project's vocabulary, `pip install boyan`, an index in .boyan/<name>) gives the words of the
project for the task; the model picks the 1-3 closest; boyan details them — narrower words, or, once few
files are left, the files themselves and their own words (max_alias_length, test_fail_alias_too_long);
the model picks again or says DONE. With few files boyan also says where a NEW file of such a task would
go (`GAP: <folder>/<name>.sql + .yml (like: …)` — the past's rules, a name from the task, simrgl exp17.15). Every step is a fresh, short prompt: the task, the path so far and
the words of this step only — a closed choice, never the whole map. The model may only pick words it was
shown. The result (the path, the files, their words) is printed and put into the context.

    /flow boyan long alias names should warn
    -> boyan terms "long alias names should warn"     TERMS: length lt05 function_name max_line_length …
    model: length alias
    -> boyan detail length alias                      FILES (6) … WORDS: min_alias_length max_alias_length …
    model: DONE

Why a choice, not an expansion (simrgl exp17.11, exp17.12): adding every narrower word of a broad one
(postgres -> psql, pgvector, postgis …) or ten guessed words to the query did not help the search — a
poor query needs to be understood (pgvector or postgis?), and that is a choice a language model can make.
"""
import re
import shutil
import subprocess

STEPS = 6
SYSTEM = ("You narrow a programming task down to the files of one project, using only that project's own "
          "words. Answer only as asked: the chosen words, or DONE, or NONE - nothing else.")


def _boyan(args, project):
    exe = shutil.which("boyan")
    if not exe:
        return None, "boyan is not installed (pip install boyan)"
    cmd = [exe] + args + (["--project", project] if project else [])
    print("-> boyan " + " ".join(f'"{a}"' if " " in a else a for a in cmd[1:]))
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, str(e)
    out = "\n".join(l for l in p.stdout.splitlines() if l.strip())
    if p.returncode:
        return None, (p.stderr or out).strip()[-400:]
    print(out)
    return out, ""


def _section(out, name):
    m = re.search(rf"^{name}[^:\n]*:\s*(.*)$", out, re.M)
    return m.group(1).split() if m else []


def _files(out):
    m = re.search(r"^FILES \((\d+)\):[ \t]*$((?:\n  .*)*)", out, re.M)
    return [l.strip() for l in m.group(2).splitlines() if l.strip()] if m else []


def _pick(chat, prompt, allowed, n=3):
    """The model's answer: the allowed words it named (<= n, in its order), or "DONE" / "NONE" / []."""
    reply = chat._stream_chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]) or ""
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S)
    low = {a.lower(): a for a in allowed}
    got = []
    toks = [t.lower() for t in re.findall(r"[A-Za-z0-9_]+", reply)]
    i = 0
    while i < len(toks):                           # a word as shown; else "symbol segment" for symbolsegment
        hit, step = low.get(toks[i]), 1
        if not hit:
            for m in (3, 2):
                if i + m <= len(toks):
                    hit = low.get("".join(toks[i:i + m])) or low.get("_".join(toks[i:i + m]))
                    if hit:
                        step = m
                        break
        if hit and hit not in got:
            got.append(hit)
        i += step
    if got:
        return got[:n]
    up = reply.upper()
    if "DONE" in up:
        return "DONE"
    if "NONE" in up:
        return "NONE"
    return []


def _ask_terms(task, path, terms):
    return (f"Task: {task}\n"
            f"Chosen so far: {' -> '.join(' '.join(p) for p in path) or '(nothing yet)'}\n\n"
            f"Words of this project (choose only from these):\n{' '.join(terms)}\n\n"
            "Which 1-3 of these words are closest to what the task is about? Reply with the words only, "
            "separated by spaces, exactly as written. If none fits, reply NONE.")


def _ask_files(task, path, files, words):
    return (f"Task: {task}\n"
            f"Chosen so far: {' -> '.join(' '.join(p) for p in path)}\n\n"
            "These words lead to the files:\n" + "\n".join(f"  {f}" for f in files) + "\n\n"
            f"Their own words:\n{' '.join(words)}\n\n"
            "If these files are where the task's change belongs, reply DONE. Otherwise reply with 1-3 of "
            "their words to look at more closely (exactly as written), or NONE if none of this fits.")


def boyan_flow(chat, task, steps=STEPS, project=None):
    """-> {"path": [[words]], "files": [...], "words": [...], "note": str}"""
    out, err = _boyan(["terms", task], project)
    if out is None:
        return {"path": [], "files": [], "words": [], "note": err}
    path, files, words, note = [], [], [], ""
    back, rejected = [], set()                     # the earlier choices, to go back to once a choice led nowhere
    seen, confirmed = [], False                    # every set of files reached and not confirmed: [(path, files)]
    for _ in range(steps):
        if path and back and re.search(r"^FILES: none", out, re.M):   # the chosen words lead to no file
            rejected.update(w.lower() for w in path.pop())
            out = back.pop()
            print("<- back: " + " ".join(sorted(rejected)) + " led to no file")
        leaf = _files(out) if path else []
        if leaf:                                    # few files: done, or look closer at their words
            files, words = leaf, _section(out, "WORDS")
            seen.append((" -> ".join(" ".join(p) for p in path), leaf))
            used = {w.lower() for p in path for w in p}
            allowed = [w for w in words + sorted({w for f in leaf for w in re.split(r"[/._-]+", f.lower()) if len(w) >= 3})
                       if w.lower() not in used]
            chat._sep("boyan: these files?")
            pick = _pick(chat, _ask_files(task, path, leaf, words), allowed)
        else:
            used = {w.lower() for p in path for w in p}          # chosen already: not offered again (no circles)
            terms = [t for t in _section(out, "TERMS") + _section(out, "GROUPS")
                     if t.lower() not in rejected and t.lower() not in used]
            m = re.search(r"^FILES \(\d+, the first \d+\):\s*(.*)$", out, re.M)
            if m:
                files = m.group(1).split()          # the broad answer, should the model stop here
            if not terms:
                note = "boyan has no narrower words here"
                break
            chat._sep("boyan: choose")
            pick = _pick(chat, _ask_terms(task, path, terms), terms)
        if pick == "DONE":
            confirmed = bool(leaf)
            seen = [x for x in seen if x[1] != files]
            break
        if (pick == "NONE" or not pick) and back:   # a dead end: back to the last choice, without what led here
            rejected.update(w.lower() for w in path.pop())
            out = back.pop()
            files, words = [], []
            print("<- back: " + " ".join(sorted(rejected)) + " led nowhere")
            continue
        if pick == "NONE" or not pick:
            note = "the model chose none of the words shown" + ("; the last files kept" if files else "")
            break
        if path and pick == path[-1]:
            break
        path.append(pick)
        back.append(out)
        out, err = _boyan(["detail"] + pick + ["--query", task], project)
        if out is None:
            note = err
            break
    else:
        note = f"stopped after {steps} steps"
    if path and not files:
        leaf = _files(out)
        files, words = leaf, _section(out, "WORDS")
    gap = re.findall(r"^GAP: .*$", out, re.M) if files else []   # the place of a file the task may create
    if confirmed:
        pass
    elif seen and files == seen[-1][1]:
        seen = seen[:-1]                           # the last reached files are shown as the answer
    return {"path": path, "files": files, "words": words, "note": note, "confirmed": confirmed, "seen": seen,
            "gap": gap}


def _format(task, r):
    lines = [f"[boyan] {task}"]
    if r["path"]:
        lines.append("path: " + " -> ".join(" ".join(p) for p in r["path"]))
    if r["files"]:
        lines.append("files:")
        lines += [f"  {f}" for f in r["files"]]
    if r["words"]:
        lines.append("their words: " + " ".join(r["words"]))
    if r["path"] and r["files"]:
        lines.insert(2, "the model " + ("confirmed these files" if r.get("confirmed") else
                                        "did not confirm these files - candidates only"))
    if r.get("gap"):
        lines += r["gap"]
    if r.get("seen"):
        lines.append("also reached on the way (not confirmed):")
        for p, fs in r["seen"]:
            lines.append(f"  [{p}] " + " ".join(fs[:6]) + (" ..." if len(fs) > 6 else ""))
    if r["note"]:
        lines.append(f"({r['note']})")
    return "\n".join(lines)


def run(chat, args: str):
    m = re.search(r"--steps\s+(\d+)", args)
    steps = int(m.group(1)) if m else STEPS
    if m:
        args = args[:m.start()] + args[m.end():]
    m = re.search(r"--project\s+(\S+)", args)
    project = m.group(1) if m else None
    if m:
        args = args[:m.start()] + args[m.end():]
    task = args.strip().strip('"')
    if not task:
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow boyan <task> [--steps N] [--project NAME]")
        return
    r = boyan_flow(chat, task, steps, project)
    v = getattr(chat, "_vars", None)
    if isinstance(v, dict):                    # for a script: {{boyan_words}} (the path + the leaf's first words), {{boyan_files}}
        v["boyan_words"] = " ".join(dict.fromkeys([w for p in r["path"] for w in p] + r["words"][:5]))
        v["boyan_files"] = " ".join(r["files"])
    text = _format(task, r)
    chat._sep("boyan")
    print(text)
    if getattr(chat, "_in_agent", False):
        return text
    chat.messages.append({"role": "user", "content": text})
