"""help_search — pure helpers of /? : word search (BM25) over everything 1bcoder
knows about itself.

Articles: the paragraphs of HELP_TEXT (one per command), the docstrings of
flows and procs, the leading '#' lines of agents, scripts and commands, the
description of rubrics, team files and the sections of doc/*.md. They are
read from the project (.1bcoder), the home (~/.1bcoder) and the wheel defaults
(_bcoder_data) — the first copy of a name wins, as everywhere in 1bcoder.

No index on disk: a few hundred short texts are read and ranked in an
in-memory SQLite FTS5 table in well under a second.
"""
import ast
import os
import re
import sqlite3

# kind → (subfolder, file extension)
_SOURCES = [
    ("flow",    "flows",    ".py"),
    ("proc",    "proc",     ".py"),
    ("agent",   "agents",   ".txt"),
    ("script",  "scripts",  ".txt"),
    ("command", "command",  ".txt"),
    ("rubric",  "rubrics",  ".yaml"),
    ("team",    "teams",    ".yaml"),
    ("doc",     "doc",      ".md"),
]

_STOP = frozenset("""a an and are as at be by can do does for from how i in is it
of on or that the this to what when which with you my me we our""".split())


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _hash_lines(text: str) -> str:
    """The leading '#' lines of a script / agent / command — its help."""
    out = []
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"#\s*POS:\s*\d+\s*$", s):      # /script's resume mark, not help
            continue
        if s.startswith("#"):
            out.append(s.lstrip("#").strip())
        elif s and out:
            break
        elif s:
            break
    return "\n".join(out).strip()


def help_articles(help_text: str) -> list:
    """HELP_TEXT → one article per command: a block starts at a line that begins
    with '/' in column 0 and runs to the next unindented line."""
    arts, cur = [], None
    for line in help_text.splitlines():
        if line[:1] == "/":
            if cur:
                arts.append(cur)
            cur = [line]
        elif line[:1] not in ("", " ", "\t") and cur:
            arts.append(cur)
            cur = None
        elif cur is not None:
            cur.append(line)
    if cur:
        arts.append(cur)
    out = []
    for lines in arts:
        name = lines[0].split()[0]
        if name == "/?":                           # its examples hold every query's words
            continue
        out.append({"kind": "help", "name": name, "title": lines[0].strip(),
                    "text": "\n".join(lines).rstrip(), "path": "HELP_TEXT"})
    return out


def _file_article(kind: str, path: str) -> list:
    name = os.path.splitext(os.path.basename(path))[0]
    raw = _read(path)
    if not raw:
        return []
    if kind in ("flow", "proc"):
        try:
            text = ast.get_docstring(ast.parse(raw)) or ""
        except SyntaxError:
            text = ""
    elif kind in ("agent", "script", "command"):
        text = _hash_lines(raw)
        if kind == "agent":
            m = re.search(r"(?mi)^description\s*[=:]\s*(.+)$", raw)
            if m:
                text = (m.group(1).strip() + "\n" + text).strip()
        if not text:                               # no help lines: the first lines say what it does
            text = "\n".join(raw.splitlines()[:8])
    elif kind == "rubric":
        m = re.search(r'(?m)^description:\s*"?(.+?)"?\s*$', raw)
        text = m.group(1) if m else "\n".join(raw.splitlines()[:8])
    elif kind == "team":
        text = "\n".join(raw.splitlines()[:20])
    else:                                          # doc: one article per section
        return _doc_sections(name, path, raw)
    text = text.strip()
    if not text:
        return []
    title = text.splitlines()[0]
    return [{"kind": kind, "name": name, "title": title, "text": text, "path": path}]


def _doc_sections(name: str, path: str, raw: str) -> list:
    parts = re.split(r"(?m)^(?=#{1,3} )", raw)
    out = []
    for i, part in enumerate(parts):
        part = part.strip()
        if not part:
            continue
        head = part.splitlines()[0].lstrip("#").strip() if part.startswith("#") else name
        out.append({"kind": "doc", "name": f"{name}#{i}", "title": f"{name}: {head}",
                    "text": part, "path": path})
    return out


def collect(help_text: str, bases: list) -> list:
    """All articles. bases = 1bcoder data folders in priority order
    (project .1bcoder, ~/.1bcoder, _bcoder_data); the first copy of a name wins."""
    arts = help_articles(help_text)
    for kind, sub, ext in _SOURCES:
        seen = set()
        for base in bases:
            d = os.path.join(base, sub)
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if not fn.endswith(ext) or fn.startswith(("_", ".")) or fn in seen:
                    continue
                seen.add(fn)
                arts += _file_article(kind, os.path.join(d, fn))
    return arts


def signature(bases: list) -> tuple:
    """Changes when a help file is added or removed (folder mtimes) — for a cache."""
    sig = []
    for base in bases:
        for _, sub, _ in _SOURCES:
            try:
                sig.append(os.stat(os.path.join(base, sub)).st_mtime)
            except OSError:
                sig.append(0)
    return tuple(sig)


def query_terms(query: str) -> list:
    words = re.findall(r"\w+", query.lower())
    return [w for w in words if len(w) > 1 and w not in _STOP]


# among the articles a query names, what a person usually means first
_KIND_ORDER = {k: i for i, k in enumerate(
    ["help", "flow", "command", "script", "agent", "proc", "team", "rubric", "doc"])}


def _names_term(article: dict, terms: list) -> bool:
    """The query names the article: a word of the query is its name or a part of it
    (glossary → flow glossary, deepagent → deepagent_md, fix → /fix)."""
    name = article["name"].split("#")[0].lstrip("/").lower()
    parts = set(re.split(r"[_\-.\s]+", name)) | {name}
    return any(t in parts or t.rstrip("s") in parts for t in terms)


def search(articles: list, query: str, top_k: int = 10) -> list:
    """BM25 over name (weight 10), title (5) and text (1); then the articles whose
    name the query says go first. BM25 alone puts a two-line rubric that mentions
    "glossary" above the glossary flow itself — it favours short texts."""
    terms = query_terms(query)
    if not terms or not articles:
        return []
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE t USING fts5(name, title, body, tokenize='porter unicode61')")
        db.executemany("INSERT INTO t(rowid, name, title, body) VALUES (?, ?, ?, ?)",
                       [(i, a["name"], a["title"], a["text"]) for i, a in enumerate(articles)])
        fts = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
        rows = db.execute("SELECT rowid FROM t WHERE t MATCH ? "
                          "ORDER BY bm25(t, 10.0, 5.0, 1.0) LIMIT ?", (fts, max(top_k, 50))).fetchall()
    finally:
        db.close()
    ranked = [articles[r[0]] for r in rows]
    named = [a for a in ranked if _names_term(a, terms)]
    named.sort(key=lambda a: _KIND_ORDER.get(a["kind"], 99))     # stable: BM25 order within a kind
    rest = [a for a in ranked if not _names_term(a, terms)]
    return (named + rest)[:top_k]
