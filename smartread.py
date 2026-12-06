"""smartread — the part of a file worth reading for a task, within N tokens, with no LLM call.

A file over the budget is cut to lines chosen by the same three ideas /ctx window uses for
messages, here over lines, and by their agreement:

  bm25   lines most relevant to the query (the task text), taken best first
  dp     the same BM25 values packed by a 0/1 knapsack (the most relevance that fits)
  tr     TextRank over the lines: the most central lines, no query at all
  rs     a random sample — the control, never voted with

Each of bm25, dp, tr gives a set of lines within the budget; a line gets one vote per set
it is in. Then a mode chooses what is shown:

  votes    lines with >= 2 votes (by votes, then by place), the budget filled with 1-vote lines
  block    the one run of consecutive lines with the most votes that fits the budget
  blocks2  two such runs, each in half the budget;  blocks3 — three, in a third each
  bm25 | dp | tr | rs   one selector alone

A file within the budget is returned whole. Tokens are counted as len(text) // 4, as
everywhere in 1bcoder. Pure functions; chat.py's /smartread renders and adds to context.
"""
import random
import re
import sqlite3

MODES = ("votes", "block", "blocks2", "blocks3", "bm25", "dp", "tr", "rs")
_WORD = re.compile(r"[A-Za-z0-9]+")
_STOP = frozenset("""a an the and or of to in on for with by is are be it its this that as at
from not no if then else when which what how do does can must should will into than all any
each every new old file files""".split())


def tokens(line: str) -> int:
    return max(1, len(line) // 4)


def query_terms(text: str) -> list:
    """Words of the query: identifiers split at _ and . (FTS5 splits them the same way)."""
    seen = []
    for w in _WORD.findall((text or "").lower()):
        if len(w) > 1 and w not in _STOP and w not in seen:
            seen.append(w)
    return seen


def bm25_scores(lines: list, terms: list) -> dict:
    """{line index: relevance > 0} for the lines that hold any query term."""
    if not terms:
        return {}
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE VIRTUAL TABLE t USING fts5(content)")
        db.executemany("INSERT INTO t(rowid, content) VALUES (?, ?)",
                       [(i + 1, l) for i, l in enumerate(lines)])
        q = " OR ".join(f'"{t}"' for t in terms)
        rows = db.execute("SELECT rowid, rank FROM t WHERE t MATCH ? ORDER BY rank", (q,)).fetchall()
    finally:
        db.close()
    return {rid - 1: -float(rank) for rid, rank in rows}


def _take(order: list, lines: list, budget: int) -> set:
    picked, used = set(), 0
    for i in order:
        w = tokens(lines[i])
        if used + w > budget:
            continue
        picked.add(i)
        used += w
    return picked


def sel_bm25(lines, terms, budget) -> set:
    s = bm25_scores(lines, terms)
    return _take(sorted(s, key=lambda i: -s[i]), lines, budget)


def sel_dp(lines, terms, budget) -> set:
    """0/1 knapsack over the matching lines only (a line with no term adds nothing)."""
    s = bm25_scores(lines, terms)
    cand = sorted(s)
    if not cand:
        return set()
    cap = int(budget)
    best = [0.0] * (cap + 1)
    keep = [[False] * (cap + 1) for _ in cand]
    for k, i in enumerate(cand):
        w, v = tokens(lines[i]), s[i]
        for c in range(cap, w - 1, -1):
            if best[c - w] + v > best[c]:
                best[c] = best[c - w] + v
                keep[k][c] = True
    picked, c = set(), cap
    for k in range(len(cand) - 1, -1, -1):
        if keep[k][c]:
            picked.add(cand[k])
            c -= tokens(lines[cand[k]])
    return picked


def sel_tr(lines, budget, iters: int = 30) -> set:
    """TextRank over lines, sparse: two lines are linked by the words they share (Jaccard);
    words in more than a tenth of the lines link everything and are left out."""
    n = len(lines)
    words = [set(w for w in _WORD.findall(l.lower()) if len(w) > 2) for l in lines]
    df = {}
    for ws in words:
        for w in ws:
            df[w] = df.get(w, 0) + 1
    limit = max(2, n // 10)
    words = [set(w for w in ws if df[w] <= limit) for ws in words]
    by_word = {}
    for i, ws in enumerate(words):
        for w in ws:
            by_word.setdefault(w, []).append(i)
    nbr = [dict() for _ in range(n)]
    for idx in by_word.values():
        for a in idx:
            for b in idx:
                if a < b and b not in nbr[a]:
                    inter = len(words[a] & words[b])
                    sim = inter / len(words[a] | words[b])
                    nbr[a][b] = sim
                    nbr[b][a] = sim
    scores = [1.0 / n] * n if n else []
    for _ in range(iters):
        new = [0.15 / n] * n
        for i in range(n):
            tot = sum(nbr[i].values())
            if tot:
                for j, sim in nbr[i].items():
                    new[j] += 0.85 * scores[i] * sim / tot
        scores = new
    return _take(sorted(range(n), key=lambda i: -scores[i]), lines, budget)


def sel_rs(lines, budget, seed: int = 0) -> set:
    order = list(range(len(lines)))
    random.Random(seed).shuffle(order)
    return _take(order, lines, budget)


def votes(lines, terms, budget) -> list:
    v = [0] * len(lines)
    for s in (sel_bm25(lines, terms, budget), sel_dp(lines, terms, budget), sel_tr(lines, budget)):
        for i in s:
            v[i] += 1
    return v


def best_block(v: list, lines: list, budget: int, taken=frozenset()) -> tuple:
    """(start, end) of the run of consecutive lines (none of them taken) with the most votes
    that fits the budget; ties: the shorter run. (0, -1) when nothing has a vote."""
    best, best_rng = 0, (0, -1)
    start, used, total = 0, 0, 0
    for end in range(len(lines)):
        if end in taken:
            start, used, total = end + 1, 0, 0
            continue
        used += tokens(lines[end])
        total += v[end]
        while used > budget and start <= end:
            used -= tokens(lines[start])
            total -= v[start]
            start += 1
        if total > best:
            best, best_rng = total, (start, end)
    if best_rng[1] >= 0:                               # trim lines with no vote off both ends
        s, e = best_rng
        while s < e and v[s] == 0:
            s += 1
        while e > s and v[e] == 0:
            e -= 1
        best_rng = (s, e)
    return best_rng


def select(lines: list, query: str, budget: int, mode: str = "votes") -> list:
    """Indexes of the lines to show, in order."""
    if sum(tokens(l) for l in lines) <= budget:
        return list(range(len(lines)))
    terms = query_terms(query)
    if mode == "bm25":
        return sorted(sel_bm25(lines, terms, budget))
    if mode == "dp":
        return sorted(sel_dp(lines, terms, budget))
    if mode == "tr":
        return sorted(sel_tr(lines, budget))
    if mode == "rs":
        return sorted(sel_rs(lines, budget))
    v = votes(lines, terms, budget)
    if mode == "votes":
        order = sorted((i for i in range(len(lines)) if v[i]), key=lambda i: (-v[i], i))
        return sorted(_take(order, lines, budget))
    k = {"block": 1, "blocks2": 2, "blocks3": 3}[mode]
    picked = set()
    for _ in range(k):
        s, e = best_block(v, lines, budget // k, frozenset(picked))
        if e < 0:
            break
        picked.update(range(s, e + 1))
    return sorted(picked)


def render_files(results: list, budget: int, mode: str) -> str:
    """Several files in one block, in the order given (magura's order = the most relevant
    first): the file, then its chosen lines indented, in the file's own order, each with its
    number — the numbers show the gaps, no gap lines. results: [(path, lines, chosen)]."""
    out = [f"[smartread: {len(results)} file(s), ~{budget} tokens each, {mode}]"]
    for path, lines, chosen in results:
        whole = len(chosen) == len(lines)
        out.append(f"{path} ({'whole, ' if whole else ''}{len(lines)} lines)")
        width = len(str(len(lines)))
        out += [f"  {i + 1:>{width}}| {lines[i]}" for i in chosen]
    return "\n".join(out)


def render(path: str, lines: list, chosen: list, budget: int, mode: str) -> str:
    """The chosen lines with their numbers, a gap line where lines were left out."""
    whole = len(chosen) == len(lines)
    head = (f"[smartread: {path} — whole, {len(lines)} lines]" if whole else
            f"[smartread: {path} — {len(chosen)} of {len(lines)} lines, ~{budget} tokens, {mode}]")
    out, prev = [head], -1
    for i in chosen:
        if i > prev + 1:
            out.append(f"     … lines {prev + 2}-{i} left out")
        out.append(f"{i + 1:5}| {lines[i]}")
        prev = i
    if prev < len(lines) - 1 and chosen:
        out.append(f"     … lines {prev + 2}-{len(lines)} left out")
    return "\n".join(out)
