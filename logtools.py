"""logtools - a log as a person and a small model can read it, with no model call.

Shared by the commands /tail and /drain and by /flow keep (one copy of the code).

  lines(path)                     the log as lines: ANSI codes out, a progress bar's \\r rewrites -> its last state
  tail(path, n)                   the last n lines with their numbers, runs of one line squeezed ("x37")
  Drain-lite templates            a line -> its template (quoted strings, hex, N/M, paths, numbers masked);
                                  lines with as many tokens and the same first token join a template when
                                  >= SIM of their tokens agree, a differing token becomes a slot <*>; a slot
                                  with few distinct values keeps them counted ("hit@<n>=<n> x39 | skipped x1").
                                  Drain: He et al., ICWS 2017; log parsing benchmark Loghub: Zhu et al., 2019.
  rare(state, total)              templates seen once or twice, and rare values of a common template's slot -
                                  by frequency alone, no word list
  gaps(times)                     the usual and the longest wait between new lines (from (time, lines) pulses)

No word is searched for (no "ERROR" list): what a line means is for whoever reads it - a person or a model.
"""
import json
import os
import re
import time

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MASKS = [(re.compile(r"'[^'\n]*'|\"[^\"\n]*\""), "<s>"),
         (re.compile(r"\b0x[0-9a-fA-F]+\b|\b[0-9a-f]{8,}\b"), "<h>"),
         (re.compile(r"\d+\s*/\s*\d+"), "<n>/<n>"),
         (re.compile(r"[\w.:~-]*[/\\][\w./\\:~-]+"), "<p>"),
         (re.compile(r"\d+(?:\.\d+)?"), "<n>")]
SIM = 0.6
MAX_GROUPS = 400
MAX_VALUES = 6          # a slot with more distinct values is just <*>
TPL_VERSION = 1


# ── reading ──────────────────────────────────────────────────────────────────

def lines(path):
    """The log as lines: ANSI codes out, a progress bar's \\r rewrites -> its last state."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return []
    text = ANSI.sub("", raw.decode("utf-8", errors="replace"))
    rows = text.split("\n")
    if rows and rows[-1] == "":
        rows.pop()
    return [next((seg.rstrip() for seg in reversed(l.split("\r")) if seg.strip()), "") for l in rows]


def squeeze(numbered, width=300):
    """[(n, line)] -> text; a run of identical lines shown once with its count."""
    out, prev, rep = [], None, 0
    for n, l in numbered:
        if l == prev:
            rep += 1
            continue
        if rep:
            out.append(f"       (the line above x{rep + 1})")
        out.append(f"{n:6d}  {l[:width]}")
        prev, rep = l, 0
    if rep:
        out.append(f"       (the line above x{rep + 1})")
    return "\n".join(out)


def tail_of(rows, n):
    start = max(0, len(rows) - n)
    return squeeze([(i + 1, rows[i]) for i in range(start, len(rows))])


def tail(path, n=40):
    return tail_of(lines(path), n)


def span(rows, a, b, most=60):
    a, b = max(1, a), min(len(rows), b, a + most - 1)
    return squeeze([(i, rows[i - 1]) for i in range(a, b + 1)])


# ── the structure: Drain-lite ────────────────────────────────────────────────

def mask(line):
    for rx, rep in MASKS:
        line = rx.sub(rep, line)
    return line.split()


def new_state(stamp=""):
    return {"version": TPL_VERSION, "stamp": stamp, "done": 0, "groups": [], "phases": [], "index": {}}


def mine(state, rows, first_no):
    """Add rows (numbered from first_no) to the templates of state, in place."""
    groups, index = state["groups"], state.setdefault("index", {})
    for k, line in enumerate(rows):
        n = first_no + k
        toks = mask(line)
        if not toks:
            continue
        key = f"{len(toks)}|{toks[0]}"
        best = None
        for gi in index.get(key, []):
            g = groups[gi]
            agree = sum(1 for a, b in zip(g["t"], toks) if a == b or a == "<*>")
            if agree / len(toks) >= SIM:
                best = g
                break
        new = best is None
        if new:
            if len(groups) >= MAX_GROUPS:
                state["other"] = state.get("other", 0) + 1
                continue
            best = {"id": len(groups), "t": toks, "n": 0, "a": n, "b": n, "v": {}}
            groups.append(best)
            index.setdefault(key, []).append(best["id"])
        else:
            for i, (a, b) in enumerate(zip(best["t"], toks)):
                if a != "<*>" and a != b:                       # a token becomes a slot: its values so far
                    best["v"][str(i)] = {a: [best["n"], best["a"]]}
                    best["t"][i] = "<*>"
            for i, vals in best["v"].items():
                if vals is None:
                    continue
                v = toks[int(i)]
                if v in vals:
                    vals[v][0] += 1
                elif len(vals) >= MAX_VALUES:
                    best["v"][i] = None
                else:
                    vals[v] = [1, n]
        best["n"] += 1
        best["b"] = n
        ph = state["phases"]                                    # a phase starts where new templates start
        if not ph or (new and not state.get("prev_new")):
            ph.append({"a": n, "b": n, "c": {}})
        ph[-1]["b"] = n
        ph[-1]["c"][str(best["id"])] = ph[-1]["c"].get(str(best["id"]), 0) + 1
        state["prev_new"] = new
    return state


def templates(rows, state_path=None, final=True):
    """The templates of rows; with state_path, mined incrementally (only the lines not read before). Not
    final (the program still writes): the last line waits, a progress bar may still grow it."""
    stamp = rows[0][:200] if rows else ""
    st = None
    if state_path:
        try:
            with open(state_path, encoding="utf-8") as fh:
                st = json.load(fh)
            if st.get("version") != TPL_VERSION or st.get("stamp") != stamp or st["done"] > len(rows):
                st = None                                       # rewritten or rotated: start again
        except (OSError, ValueError, KeyError):
            st = None
    st = st or new_state(stamp)
    upto = len(rows) if final else max(0, len(rows) - 1)
    if upto > st["done"]:
        mine(st, rows[st["done"]:upto], st["done"] + 1)
        st["done"] = upto
        if state_path and os.path.isdir(os.path.dirname(state_path) or "."):
            with open(state_path, "w", encoding="utf-8") as fh:
                json.dump(st, fh)
    return st


def tpl_text(g, width=150):
    """A template with its few-valued slots spelled out: task <n>/<n> {hit@<n>=<n> x39 | skipped x1}."""
    out = []
    for i, t in enumerate(g["t"]):
        vals = g["v"].get(str(i)) if t == "<*>" else None
        if vals:
            out.append("{" + " | ".join(f"{v} x{c}" for v, (c, _) in
                                         sorted(vals.items(), key=lambda kv: -kv[1][0])) + "}")
        else:
            out.append(t)
    s = " ".join(out)
    return s if len(s) <= width else s[:width - 3] + "..."


def rare(st, total):
    """[(line, text)] - templates seen once or twice, and rare values of a common template's slot."""
    out = []
    if total < 20:
        return out
    for g in st["groups"]:
        if g["n"] <= 2:
            out.append((g["a"], f"line {g['a']}: a kind of line seen {'once' if g['n'] == 1 else 'twice'}: "
                                f"{' '.join(g['t'])[:120]}"))
        elif g["n"] >= 10:
            for vals in g["v"].values():
                for v, (c, first) in (vals or {}).items():
                    if c <= 2 and c * 10 <= g["n"]:
                        out.append((first, f"line {first}: value '{v}' only {c} of {g['n']} times in "
                                           f"T{g['id']} ({tpl_text(g, 80)})"))
    return sorted(out)


def fits(g, toks):
    """A masked line belongs to template g: as many tokens, and every token but a slot the same."""
    return len(toks) == len(g["t"]) and all(a == "<*>" or a == b for a, b in zip(g["t"], toks))


def template_lines(rows, g, most=20):
    hits = [(i + 1, l) for i, l in enumerate(rows) if fits(g, mask(l))]
    return f"T{g['id']}: {len(hits)} line(s)" + (f", the last {most}" if len(hits) > most else "") + ":\n" + \
        squeeze(hits[-most:])


def report(st, top=20, rare_most=10, phases_most=6, total=None):
    """The structure as text: templates (the most frequent, in log order), phases, rare things."""
    total = st["done"] if total is None else total
    out = []
    gs = sorted(st["groups"], key=lambda g: -g["n"])[:top]
    out.append(f"structure: {st['done']} lines -> {len(st['groups'])} templates"
               + (f", the {len(gs)} most frequent" if len(gs) < len(st["groups"]) else "") + ":")
    out += [f"  T{g['id']:<3} x{g['n']:<6} lines {g['a']}-{g['b']}  {tpl_text(g)}" for g in sorted(gs, key=lambda g: g["a"])]
    ph = st["phases"]
    if len(ph) > 1 and phases_most:
        show = ph if len(ph) <= phases_most else ph[:2] + [None] + ph[-(phases_most - 3):]
        out.append(f"phases (a phase starts where new templates start): {len(ph)}")
        for p in show:
            out.append("  ..." if p is None else f"  lines {p['a']}-{p['b']}: " + ", ".join(
                f"T{t} x{c}" for t, c in sorted(p["c"].items(), key=lambda kv: -kv[1])[:5]))
    rr = rare(st, total)
    if rr and rare_most:
        out.append(f"rare: {len(rr)} thing(s) seen once or twice" + (f", the last {rare_most}" if len(rr) > rare_most else "") + ":")
        out += [f"  {t}" for _, t in rr[-rare_most:]]
    return "\n".join(out)


# ── the rhythm: waits between new lines ──────────────────────────────────────

def gaps(times):
    """times: [(unix time, lines so far)], in order, a pulse each few seconds while the log grew.
    -> {"mean": s per new line over the run, "longest": the longest wait seen between two pulses that
    brought new lines, "pulses": n} or None when there is too little to tell."""
    pts = [(t, n) for t, n in times if n is not None]
    if len(pts) < 2 or pts[-1][1] <= pts[0][1]:
        return None
    mean = (pts[-1][0] - pts[0][0]) / (pts[-1][1] - pts[0][1])
    longest, last_t, last_n = 0.0, pts[0][0], pts[0][1]
    for t, n in pts[1:]:
        if n > last_n:
            longest = max(longest, t - last_t)
            last_t, last_n = t, n
    return {"mean": mean, "longest": longest, "pulses": len(pts)}


def read_pulses(path):
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for l in fh:
                p = l.split()
                if len(p) == 2:
                    out.append((float(p[0]), int(p[1])))
    except (OSError, ValueError):
        pass
    return out


def now_line():
    return f"now: {time.strftime('%Y-%m-%d %H:%M:%S (%a)')}"
