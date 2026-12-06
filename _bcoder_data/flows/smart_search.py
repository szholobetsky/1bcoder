"""smart_search — the long search, for when /search_code was not enough.

    /flow smart_search <task> [--k N] [--glossary DIR] [--save]

/search_code fuses simargl + gamayun + svitovyd into one list (RRF), and a file only one
tool found sinks below what two tools half agree on. Here every tool's own top-k is a
candidate, Magura's too (task -> glossary terms -> the code names that carry them ->
files), and so are their neighbours: the package __init__.py, the files beside them, a
file of the same name elsewhere (rules/aliasing/AL06.py <-> std_rule_cases/AL06.yml).
Each candidate gets a card — who found it, what it defines (the svitovyd map), its first
lines — printed and, in an agent, put into the agent's context.

Concept: simrgl concepts/SMART_SEARCH.md. Stage 4 there (a judgement per file from a
clean context, jev or 0-5) is not built yet.
"""
import json
import os
import re
import subprocess

_SKIP_DIRS = {".git", ".1bcoder", ".simargl", ".gamayun", ".svitovyd", ".mokosh", "node_modules",
              "__pycache__", "venv", ".venv", ".tox", "build", "dist"}
_TEXT_EXT = {".py", ".java", ".js", ".ts", ".tsx", ".go", ".rs", ".rb", ".cs", ".cpp", ".c", ".h", ".kt",
             ".sql", ".yml", ".yaml", ".toml", ".cfg", ".ini", ".json", ".md", ".rst", ".txt", ".xml"}
_MAX_SIBLINGS = 15      # a folder with more files than this is a pile (dialects), not a family



def find_map(root="."):
    """The svitovyd map of a folder: <root>/.svitovyd/<name>/map.txt — the one named like the folder, else
    the first by name; a map written before the .<tool>/<name>/ rule (.svitovyd/map.txt) still read.
    (A copy of svitovyd.layout.find_map: this tool does not import svitovyd for it.) None when there is none."""
    import os as _os
    import re as _re
    d = _os.path.join(_os.path.abspath(root), ".svitovyd")
    if not _os.path.isdir(d):
        return None
    found = [_os.path.join(d, n, "map.txt") for n in sorted(_os.listdir(d)) if _os.path.isfile(_os.path.join(d, n, "map.txt"))]
    own = _re.sub(r"[^A-Za-z0-9._-]", "_", _os.path.basename(_os.path.abspath(root))).strip("._-")
    for p in found:
        if _os.path.basename(_os.path.dirname(p)) == own:
            return p
    if found:
        return found[0]
    old = _os.path.join(d, "map.txt")
    return old if _os.path.isfile(old) else None

def _exists(root, rel):
    return os.path.isfile(os.path.join(root, rel))


def triangulate_lists(task, root, top=20):
    """Each tool's own ranked list (magura triangulate --format json; simargl's forwards to it): {tool: [files]}."""
    data = None
    for exe in ("magura", "simargl"):
        try:
            p = subprocess.run([exe, "triangulate", task, "--top-n", str(top), "--format", "json"], cwd=root,
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
            data = json.loads(p.stdout)
            break
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    if not data:
        return {}
    out = {}
    for tool, rows in (data.get("tools") or {}).items():
        files = []
        for r in rows:
            f = (r.get("now") or r.get("file") or "").replace("\\", "/")
            if f and f not in files and _exists(root, f):        # a file gone from the history: out
                files.append(f)
        out[tool] = files
    out["fused"] = [f for f in (_paths(data.get("fused_files") or []) or []) if _exists(root, f)]
    return out


def _paths(rows):
    return [(r.get("file") if isinstance(r, dict) else r).replace("\\", "/") for r in rows if r]


def magura_list(task, root, glossary=None, top=20):
    """Magura's files for the task, [] when Magura, a glossary or a svitovyd map is missing."""
    try:
        from magura import glossary as gl
        from magura.codemap import CodeMap
        from magura.image import search
    except ImportError:
        return []
    mp = find_map(root) or ""
    if not glossary:
        groot = os.path.join(root, ".1bcoder", "glossary")
        found = [os.path.join(groot, d) for d in sorted(os.listdir(groot))] if os.path.isdir(groot) else []
        found = [d for d in found if os.path.isdir(d)]
        glossary = found[0] if len(found) == 1 else None
    if not (glossary and os.path.isdir(glossary) and os.path.isfile(mp)):
        return []
    _, files = search(task, gl.load(glossary), CodeMap.load(mp), top)
    return [f for f, _, _ in files if _exists(root, f)]


def candidates(lists, k=10):
    """{file: [(source, rank)]} from the top-k of every list."""
    out = {}
    for src, files in lists.items():
        for i, f in enumerate(files[:k], 1):
            out.setdefault(f, []).append((src, i))
    return out


def _stem_index(root):
    idx = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            stem, ext = os.path.splitext(fn)
            if ext.lower() in _TEXT_EXT and stem != "__init__":
                rel = os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/")
                idx.setdefault(stem.lower(), []).append(rel)
    return idx


def neighbours(files, root, stems=None):
    """{neighbour: why} for the given files: the package __init__.py, the files beside them
    (a small folder only), files of the same name elsewhere."""
    stems = stems if stems is not None else _stem_index(root)
    out = {}
    for f in files:
        folder, name = os.path.split(f)
        stem, ext = os.path.splitext(name)
        init = f"{folder}/__init__.py" if folder else "__init__.py"
        if init != f and _exists(root, init):
            out.setdefault(init, f"the package of {f}")
        full = os.path.join(root, folder)
        try:
            sibs = sorted(fn for fn in os.listdir(full)
                          if os.path.splitext(fn)[1] == ext and fn != name and fn != "__init__.py"
                          and os.path.isfile(os.path.join(full, fn)))
        except OSError:
            sibs = []
        if 0 < len(sibs) <= _MAX_SIBLINGS:
            for fn in sibs:
                out.setdefault(f"{folder}/{fn}" if folder else fn, f"beside {f}")
        same = [p for p in stems.get(stem.lower(), []) if p != f]
        if 0 < len(same) <= 3:
            for p in same:
                out.setdefault(p, f"same name as {f}")
    return {p: why for p, why in out.items() if p not in files}


def card(path, root, defines=None, lines=6, width=300):
    """Who it is: what it defines (svitovyd map) and its first lines — not the whole file."""
    head = []
    try:
        with open(os.path.join(root, path), encoding="utf-8", errors="replace") as f:
            for raw in f:
                s = raw.strip()
                if s and not s.startswith(("import ", "from ", "#!", "# -*-")):
                    head.append(s)
                if len(head) >= lines:
                    break
    except OSError:
        pass
    text = " ".join(head)
    return {"path": path, "defines": list(defines or [])[:12], "head": text[:width] + ("…" if len(text) > width else "")}


def _defines_of(root):
    mp = find_map(root) or ""
    if not os.path.isfile(mp):
        return {}
    out, cur = {}, None
    with open(mp, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            if not line[0].isspace():
                cur = line.strip().replace("\\", "/")
            elif cur and line.strip().startswith("defines"):
                out[cur] = re.findall(r"([^\s,(][^,(]*?)\(ln:\d+\)", line.partition(":")[2])
    return out


def magura_candidates(task, root, glossary=None, top=10, singles=3):
    """The fused top of every source Magura has (simargl, gamayun, svitovyd, glossary) and each
    source's `singles` best files outside it: {file: [found_by]}, or None without Magura.
    About 22 files — as many as one agent run reads (exp15.1: 5 of the 6 files a sqlfluff rule
    needs; the registration file only through the glossary)."""
    try:
        from magura.triangulate import find_sources, triangulate
    except ImportError:
        return None
    src = find_sources(root)
    if glossary:
        src["glossary"] = glossary
    try:
        r = triangulate(task, root, top=top, singles=singles, sources=src)
    except ValueError:
        return None
    out = {}
    for x in r["fused"][:top]:
        out[x["file"]] = [f"{t} #{rk}" for t, rk in x["ranks"].items()]
    for t, fs in r["singles"].items():
        for f in fs:
            out.setdefault(f, []).append(f"{t} alone")
    return out


def smart_search(task, root, k=10, glossary=None, kn=5, neighbours_too=False, top=10, singles=3):
    """The candidates with their sources (and, asked for, their neighbours), a card for each.
    Candidates: Magura's fused top + each source's singles (~22 files); without Magura, every
    tool's own top-k. Neighbours (off by default): the files beside a candidate — they found
    AL06 for sqlfluff but made 98–136 files; a judgement costs ~15 s a file on a CPU."""
    lists = {}
    found = magura_candidates(task, root, glossary, top, singles)
    if found is None:
        lists = triangulate_lists(task, root)
        lists["magura"] = magura_list(task, root, glossary)
        found = {f: [f"{s} #{r}" for s, r in srcs] for f, srcs in candidates(lists, k).items()}
    near = {}
    if neighbours_too:
        near = neighbours(list(found), root)
        near = {f: why for f, why in near.items() if f not in found}
    defs = _defines_of(root)
    rows = []
    for f, srcs in found.items():
        rows.append(dict(card(f, root, defs.get(f)), found_by=list(srcs)))
    for f, why in near.items():
        rows.append(dict(card(f, root, defs.get(f)), found_by=[why]))
    return {"lists": {s: fs[:k] for s, fs in lists.items()}, "files": rows}


ROLES = {"change": "the file to change", "copy_from": "a similar existing piece to copy from",
         "register": "where new parts are registered", "config": "configuration defaults",
         "tests": "tests of similar parts", "unrelated": "not needed for the task"}


def judge(rows, task, settings, threshold=None, progress=None):
    """Stage 4: one closed question pair per file, each from a clean context (jev: a decision
    model answers with probabilities, Python decides). It ORDERS, it does not drop: every file
    stays, the judged relevance puts it higher or lower — a model that calls everything
    "unrelated" (kev:4b on six files) must not empty the list. threshold (opt-in) drops below
    it. On sqlfluff, 98 files: tev1:0.8b put CHANGELOG first; tev1:4b (72 min) kept base.py,
    config_info.py, default_config.cfg and dropped AL06 and aliasing/__init__.py."""
    import jev
    qs = {"rel": {"type": "noul",
                  "instructions": f"Would a developer doing this task need to read or change this file? Task: {task}"},
          "role": {"type": "choice", "instructions": f"What is this file for the task '{task}'?",
                   "criteria": dict(ROLES)}}
    kept = []
    for i, r in enumerate(rows, 1):
        state = f"File: {r['path']}\nDefines: {', '.join(r['defines'])}\nStart: {r['head']}"
        try:
            a = jev.call_systemone(state, qs, settings)
        except jev.JevError as e:
            r = dict(r, error=str(e))
            kept.append(r)
            continue
        rel = a.get("rel") or {}
        p = rel.get("noul", rel.get("value"))
        role = (a.get("role") or {}).get("choice")
        r = dict(r, relevance=round(float(p), 3) if p is not None else None, role=role)
        if progress:
            progress(i, len(rows), r)
        if threshold is None or (r["relevance"] is not None and r["relevance"] >= threshold):
            kept.append(r)
    # judged relevance first; an error (not judged) keeps its place among the rest
    return sorted(kept, key=lambda x: -(x.get("relevance") if x.get("relevance") is not None else 0.5))


def _format_judged(rows, task):
    out = [f"[smart_search] {task} — every candidate, ordered by a decision model's judgement (none dropped)"]
    for r in rows:
        if r.get("error"):
            out.append(f"  ?           {r['path']}   (not judged: {r['error'][:80]})")
            continue
        out.append(f"  {(r.get('role') or '?'):11} {r['path']}   [{r['relevance']:.2f}; {'; '.join(r['found_by'])}]")
        if r["defines"]:
            out.append(f"      defines: {', '.join(r['defines'])}")
        if r["head"]:
            out.append(f"      {r['head'][:200]}")
    return "\n".join(out)


def _format(res, task):
    out = [f"[smart_search] {task}",
           "  " + ", ".join(f"{s}: {len(fs)}" for s, fs in res["lists"].items()) + " — each tool's own top"]
    for r in res["files"]:
        out.append(f"  {r['path']}   [{'; '.join(r['found_by'])}]")
        if r["defines"]:
            out.append(f"      defines: {', '.join(r['defines'])}")
        if r["head"]:
            out.append(f"      {r['head']}")
    return "\n".join(out)


def run(chat, args: str):
    k = 10
    m = re.search(r"--k\s+(\d+)", args)
    if m:
        k, args = int(m.group(1)), (args[:m.start()] + args[m.end():])
    glossary = None
    m = re.search(r"--glossary\s+(\S+)", args)
    if m:
        glossary, args = m.group(1), (args[:m.start()] + args[m.end():])
    model = None
    m = re.search(r"--model\s+(\S+)", args)
    if m:
        model, args = m.group(1), (args[:m.start()] + args[m.end():])
    save = "--save" in args
    nojudge = "--no-judge" in args
    task = args.replace("--save", "").replace("--no-judge", "").strip().strip('"')
    if not task:
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow smart_search <task> [--k N] [--glossary DIR] [--model M] [--no-judge] [--save]")
        return
    root = os.getcwd()
    print(f"[smart_search] searching every tool apart, then the neighbours … (k={k})")
    res = smart_search(task, root, k, glossary)
    text = None
    if not nojudge:
        import jev
        settings = jev.load_settings()
        if model:
            settings["model"] = model
        settings["host"] = jev.resolve_host(settings, getattr(chat, "base_url", "") or "http://localhost:11434")
        n = len(res["files"])
        print(f"[smart_search] {n} file(s) to judge with {settings.get('model')} …")
        try:
            judged = judge(res["files"], task, settings,
                           progress=lambda i, total, r: print(f"  {i}/{total} {r.get('relevance')} {r.get('role')} {r['path']}"))
            text = _format_judged(judged, task)
        except Exception as e:                       # no decision model: the cards unjudged
            print(f"[smart_search] no judgement ({e}) — the cards as found")
    if text is None:
        text = _format(res, task)
    print(text)
    if save:
        d = os.path.join(root, ".1bcoder", "smart_search")
        os.makedirs(d, exist_ok=True)
        name = re.sub(r"[^\w-]+", "_", task.lower())[:60].strip("_") or "search"
        with open(os.path.join(d, name + ".md"), "w", encoding="utf-8") as f:
            f.write(text + "\n")
    if getattr(chat, "_in_agent", False):
        return text
    chat.messages.append({"role": "user", "content": text})
