"""Where one definition (function, method, class, tag, …) starts and ends in a
source file of any language — without a parser, for /replace_def and /add_def.

The start is the line that defines the name, as svitovyd finds definitions
(a keyword like def/fn/func/sub/procedure, a C-style `type name(`, a
`const name =`, a tag's id). The end follows the shape of the block:
  braces  { … }            C, Java, Go, Rust, JS, Kotlin, C#, PHP, CSS …
  parens  ( … )            Lisp, Clojure
  tags    <x> … </x>       HTML, XML, Vue
  indent  (+ an `end` line) Python, Ruby, Lua, Pascal, Basic, SQL, Elixir …
The check is the brackets: the new text must open and close as many
{ } ( ) [ ] (and tags in markup files) as the text it replaces.
"""
import os
import re

_MARKUP = {".html", ".htm", ".xhtml", ".xml", ".vue", ".svelte", ".jsp", ".xsl",
           ".xslt", ".svg", ".xaml", ".cshtml", ".razor"}
_HASH_COMMENT_OFF = {".css", ".scss", ".less", ".c", ".h", ".cpp", ".hpp", ".cc",
                     ".cs", ".rs"}              # '#' is a selector / preprocessor there

_KEYWORD = re.compile(
    r'(?i)(?:^|[\s(])(?:async\s+)?'
    r'(?:def|class|function|func|fn|fun|sub|procedure|interface|struct|enum|record|'
    r'trait|impl|module|object|macro|defun|defmacro|defn|union|namespace|'
    r'table|view|trigger|package(?:\s+body)?)\s+'
    r'(?:\([^)]*\)\s*)?'                        # Go receiver: func (r *T) Name(
    r'([A-Za-z_$][\w$]*(?:(?:\.|::)[A-Za-z_$][\w$]*)*)')
_ASSIGN = re.compile(r'^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=')
_C_STYLE = re.compile(r'^\s*(?:[\w<>\[\],.*&?:]+\s+)+[*&]*((?:[A-Za-z_$][\w$]*(?:::|\.))*[A-Za-z_$][\w$]*)\s*\(')
_CONTROL = {"if", "for", "while", "switch", "return", "new", "else", "catch", "do",
            "throw", "sizeof", "elif", "when", "using", "lock", "foreach", "await",
            "yield", "case", "print", "assert", "with", "except", "raise", "not",
            "and", "or", "in", "is", "echo", "puts", "call", "go", "defer", "delete",
            "lambda"}
_TAG = re.compile(r'^\s*<([A-Za-z][\w:.-]*)')
_ID_ATTR = re.compile(r'\b(?:id|name)\s*=\s*["\']([^"\']+)["\']')
_PRELUDE = re.compile(r'^\s*(?:@|#\[|//|///|/\*|\*|#|--|;|\'|"""|rem\b)', re.I)
# Pascal / SQL / Ada: var, begin … stand as shallow as the header and the body goes on
_GOES_ON = re.compile(r'(?i)^(?:var|const|type|label|begin|is|as|declare|returns)(?:\s*$|\s+(?![=:]))')
# a line that is only an end statement: end, end;, End Sub, END IF, endfunction, end Foo;
_END = re.compile(r'(?i)^end[a-z]*(?:\s+[\w.]+){0,2}\s*[;.]?\s*(?:(?://|--|#|\').*)?$')


def def_name(line: str, ext: str = ""):
    """The name a line defines, or None. A tag (markup files) gives its id/name
    attribute, else the tag; a qualified name (TForm.Foo, A::b) gives its last part."""
    m = _TAG.match(line)
    if m and (ext in _MARKUP or not ext):
        if line.lstrip().startswith("</"):
            return None
        a = _ID_ATTR.search(line)
        return a.group(1) if a else m.group(1)
    if _PRELUDE.match(line):
        return None                             # a comment or a decorator
    m = _KEYWORD.search(line)
    if m:
        return re.split(r'\.|::', m.group(1))[-1]
    m = _ASSIGN.match(line)
    if m:
        return m.group(1)
    m = _C_STYLE.match(line)
    if m and line.split()[0] not in _CONTROL and m.group(1) not in _CONTROL:
        return re.split(r'\.|::', m.group(1))[-1]
    return None


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def _code(line: str, ext: str, state: dict) -> str:
    """The line without strings and comments (crude, shared by all languages).
    state carries an open /* */ comment or a triple-quoted string over lines."""
    out, i, n = [], 0, len(line)
    while i < n:
        if state.get("block"):
            j = line.find(state["block"], i)
            if j < 0:
                return "".join(out)
            i, state["block"] = j + len(state["block"]), None
            continue
        c, two, three = line[i], line[i:i + 2], line[i:i + 3]
        if three in ('"""', "'''"):
            state["block"], i = three, i + 3
            continue
        if two == "/*":
            state["block"], i = "*/", i + 2
            continue
        if two == "//" or (two == "--" and line[i + 2:i + 3] in (" ", "")) or (
                c == "#" and ext not in _HASH_COMMENT_OFF and (i == 0 or line[i - 1] in " \t")
                and line[i + 1:i + 2] not in ("[", "{")):
            break
        if c in "\"'`":
            j = i + 1
            while j < n and line[j] != c:
                j += 2 if line[j] == "\\" else 1
            if j >= n and c != '"':            # an unclosed ' or ` is no string ('a, VB comment)
                out.append(c); i += 1
                continue
            i = j + 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def balance(text: str, ext: str = "") -> dict:
    """How many { ( [ (and tags in markup) the text leaves open (negative =
    closes more than it opens). Zero values are left out."""
    st, bal = {}, {}
    for line in text.splitlines():
        code = _code(line, ext, st) if ext not in _MARKUP else line
        for o, c in ("{}", "()", "[]"):
            bal[o] = bal.get(o, 0) + code.count(o) - code.count(c)
        if ext in _MARKUP:
            for m in re.finditer(r'<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>', line):
                if m.group(3):
                    continue                    # <br/>
                k = "<" + m.group(2).lower() + ">"
                bal[k] = bal.get(k, 0) + (-1 if m.group(1) else 1)
    return {k: v for k, v in bal.items() if v}


def _close_by_count(lines, h, ext, opener, closer):
    """Index of the line where the brackets opened from line h close again."""
    st, depth, opened = {}, 0, False
    for i in range(h, len(lines)):
        code = _code(lines[i], ext, st)
        for ch in code:
            if ch == opener:
                depth, opened = depth + 1, True
            elif ch == closer:
                depth -= 1
                if opened and depth == 0:
                    return i
    return None


def _close_tag(lines, h, tag):
    depth = 0
    for i in range(h, len(lines)):
        for m in re.finditer(r'<(/?)' + re.escape(tag) + r'\b[^<>]*?(/?)>', lines[i], re.I):
            if m.group(2):
                if depth == 0:
                    return i
                continue
            depth += -1 if m.group(1) else 1
            if depth == 0:
                return i
    return None


def _next_code(lines, i):
    """The next non-blank line after i, stripped ('' at the end)."""
    return next((l.strip() for l in lines[i + 1:] if l.strip()), "")


def _body_kind(lines, h, ext):
    """'brace', 'indent' or None (a declaration only, e.g. a C prototype)."""
    st, paren = {}, 0
    for i in range(h, min(len(lines), h + 12)):
        for ch in _code(lines[i], ext, st):
            if ch in "([":
                paren += 1
            elif ch in ")]":
                paren -= 1
            elif paren <= 0 and ch == "{":
                return "brace"
            elif paren <= 0 and ch == ";":      # Pascal `procedure Foo;` goes on, a C prototype not
                nxt = _next_code(lines, i)
                return "brace" if nxt.startswith("{") else "indent" if _GOES_ON.match(nxt) else None
        if paren <= 0:                          # Allman: the brace on the next line
            return "brace" if _next_code(lines, i).startswith("{") else "indent"
    return "indent"


def def_end(lines, h, ext=""):
    """Index of the last line of the definition whose header is line h, or None."""
    head = lines[h]
    m = _TAG.match(head)
    if m and (ext in _MARKUP or not ext):
        return _close_tag(lines, h, m.group(1))
    if head.lstrip().startswith("("):
        return _close_by_count(lines, h, ext, "(", ")")
    kind = _body_kind(lines, h, ext)
    if kind == "brace":
        return _close_by_count(lines, h, ext, "{", "}")
    if kind is None:
        return None
    # indent: the signature (until its brackets close), then every deeper line;
    # a line as shallow as the header that says `end…` closes it, var/begin go on
    st, paren, i = {}, 0, h
    while True:
        for ch in _code(lines[i], ext, st):
            paren += 1 if ch in "([" else -1 if ch in ")]" else 0
        if paren <= 0 or i + 1 >= len(lines):
            break
        i += 1
    last, base = i, _indent(head)
    goes_on = not lines[i].rstrip().endswith(":")    # Python / Nim blocks have no var/begin
    for j in range(i + 1, len(lines)):
        s = lines[j].strip()
        if not s:
            continue
        if _indent(lines[j]) > base:
            last = j
            continue
        if _END.match(s):
            return j
        if goes_on and _GOES_ON.match(s):
            last = j
            continue
        break
    if last == i and not goes_on:
        # `def f():` with no deeper line: the body lost its indentation (the
        # file is broken) — take the paragraph, up to a blank line or the next definition
        for j in range(i + 1, len(lines)):
            if not lines[j].strip() or def_name(lines[j], ext):
                break
            last = j
    return last


def definitions(lines, ext=""):
    """[(line index, name)] of every line that looks like a definition."""
    return [(i, n) for i, l in enumerate(lines) if (n := def_name(l, ext))]


def _prelude_start(lines, h):
    """First line of the decorators / annotations / doc comment right above h."""
    s = h
    while s > 0 and lines[s - 1].strip() and _PRELUDE.match(lines[s - 1]) \
            and _indent(lines[s - 1]) == _indent(lines[h]):
        s -= 1
    return s


def header_index(block_lines):
    """Index of the header line of a code block (after its decorators/comments)."""
    for i, l in enumerate(block_lines):
        if l.strip() and not _PRELUDE.match(l):
            return i
    return None


def reindent(block_lines, prefix):
    """The block moved so that its header line starts with prefix."""
    h = header_index(block_lines)
    cut = _indent(block_lines[h]) if h is not None else 0
    out = []
    for l in block_lines:
        if not l.strip():
            out.append("")
            continue
        drop = min(cut, _indent(l))
        out.append(prefix + l[drop:])
    return out


_CLASSY = re.compile(r'(?i)\b(?:class|interface|struct|enum|record|trait|impl|object|module|'
                     r'namespace|package)\b')


def last_function(lines, ext=""):
    """Line index of the last function / method at the outermost level that has
    one (classes left out: in a Java file that is the class's last method), or None."""
    funcs = [i for i, _n in definitions(lines, ext)
             if not _CLASSY.search(lines[i]) and def_end(lines, i, ext) is not None]
    if not funcs:
        return None
    top = min(_indent(lines[i]) for i in funcs)
    return [i for i in funcs if _indent(lines[i]) == top][-1]


class SpanError(Exception):
    """What went wrong, worded for the model that sent the edit."""


def _list_defs(lines, ext="", limit=30):
    seen = [f"{n} ({i + 1})" for i, n in definitions(lines, ext)]
    more = f", … {len(seen) - limit} more" if len(seen) > limit else ""
    return ", ".join(seen[:limit]) + more if seen else "none found"


def find(lines, name, ext="", head_line=None, at_line=None):
    """(start, end) — inclusive line indexes of definition `name`.
    at_line (1-based) picks one of several; head_line (the new header) picks
    the one whose header reads the same."""
    if at_line is not None:
        h = at_line - 1
        if not (0 <= h < len(lines)) or not def_name(lines[h], ext):
            raise SpanError(f"line {at_line} does not start a definition. Definitions: {_list_defs(lines, ext)}")
        cands = [h]
    else:
        cands = [i for i, n in definitions(lines, ext) if n == name]
        if not cands and head_line is not None:
            cands = [i for i, l in enumerate(lines) if l.strip() == head_line.strip()]
    if not cands:
        raise SpanError(f"no definition named {name!r}. Definitions: {_list_defs(lines, ext)}")
    if len(cands) > 1 and head_line is not None:
        same = [i for i in cands if lines[i].strip() == head_line.strip()]
        cands = same or cands
    if len(cands) > 1:
        where = ", ".join(f"line {i + 1}: {lines[i].strip()[:60]}" for i in cands[:6])
        raise SpanError(f"{name!r} is defined {len(cands)} times ({where}) — "
                        f"add the line number after the file name")
    h = cands[0]
    end = def_end(lines, h, ext)
    if end is None:
        raise SpanError(f"could not find where {name!r} (line {h + 1}) ends")
    return h, end


def _code_block(block: str):
    lines = block.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    h = header_index(lines)
    if h is None:
        raise SpanError("the code block is empty")
    return lines, h


def _trim(blines, ext, file_lines, many=False):
    """The block cut to its definition(s): the lines before the first one (but
    its decorators/comments) and after the last one go, when the file already
    has them (models paste the whole file around the function: imports, the
    __main__ block). A line the file lacks is refused — that is a whole-file edit."""
    first = next((i for i, l in enumerate(blines) if def_name(l, ext)), None)
    if first is None:
        return blines
    start = first
    while start > 0 and blines[start - 1].strip() and _PRELUDE.match(blines[start - 1]):
        start -= 1
    end, i = first, first
    while i is not None:
        e = def_end(blines, i, ext)
        if e is None:
            return blines
        end = e
        if not many:
            break
        i = next((j for j in range(e + 1, len(blines)) if blines[j].strip()
                  and _indent(blines[j]) <= _indent(blines[first]) and def_name(blines[j], ext)), None)
        if i is not None and any(blines[k].strip() and not _PRELUDE.match(blines[k])
                                 for k in range(e + 1, i)):
            break                               # top-level code between two definitions: stop at it
    have = {l.strip() for l in file_lines}
    extra = [l.strip() for l in blines[:start] + blines[end + 1:] if l.strip()]
    new = [l for l in extra if l not in have]
    if new:
        raise SpanError(f"the code block has code outside the definition that the file does not have "
                        f"({new[0][:50]!r}) — /replace_def and /add_def take only definitions; "
                        f"to change other code write the whole file, then /save_code")
    return blines[start:end + 1]


def _nl(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _check(old_text, new_text, ext, what):
    a, b = balance(old_text, ext), balance(new_text, ext)
    if a != b:
        diff = {k: b.get(k, 0) - a.get(k, 0) for k in set(a) | set(b) if b.get(k, 0) != a.get(k, 0)}
        words = ", ".join(f"{'+' if v > 0 else ''}{v} {k}" for k, v in sorted(diff.items()))
        raise SpanError(f"brackets do not match: the new {what} opens/closes {words} "
                        f"compared with the old one — write the whole definition, first line to last")


def replace_def(text: str, block: str, path: str = "", target=None):
    """(new file text, start, end, name) — the definition named by the block's
    header (or by target: a name or a 1-based line) replaced by the block."""
    ext = os.path.splitext(path)[1].lower()
    nl = _nl(text)
    lines = text.splitlines()
    blines, _bh = _code_block(block)
    blines = _trim(blines, ext, lines)
    bh = header_index(blines)
    name = def_name(blines[bh], ext)
    at_line = int(target) if str(target).isdigit() else None
    if target and at_line is None:
        name = target
    if not name and at_line is None:
        raise SpanError(f"the first line of the code block does not define a name: {blines[bh].strip()[:60]!r}")
    h, end = find(lines, name, ext, head_line=blines[bh], at_line=at_line)
    start = _prelude_start(lines, h) if bh > 0 else h
    old = lines[start:end + 1]
    new = reindent(blines, lines[h][:_indent(lines[h])])
    _check("\n".join(old), "\n".join(new), ext, "code")
    out = lines[:start] + new + lines[end + 1:]
    tail = nl if text.endswith(("\n", "\r")) else ""
    return nl.join(out) + tail, start, end, def_name(lines[h], ext) or name


def add_def(text: str, block: str, path: str = "", after=None):
    """(new file text, inserted at line index, name) — the block put right
    after definition `after` (a name or a 1-based line), at its indentation;
    without `after`, after the last outermost function (last_function), and
    with no function in the file, at its end. An empty or missing file becomes
    the whole block, imports and all (a model creating expr.py "adds" to it)."""
    ext = os.path.splitext(path)[1].lower()
    nl = _nl(text) if text else "\n"
    lines = text.splitlines()
    blines, _bh = _code_block(block)
    if not text.strip():
        _check("", "\n".join(blines), ext, "code")
        return nl.join(blines) + nl, 0, def_name(blines[_bh], ext)
    blines = _trim(blines, ext, lines, many=True)
    bh = header_index(blines)
    name = def_name(blines[bh], ext)
    have = {n for _i, n in definitions(lines, ext)}
    again = [n for _i, n in definitions(blines, ext) if n in have]
    if again:
        raise SpanError(f"{', '.join(repr(n) for n in again)} already in the file — add only new "
                        f"definitions; use /replace_def to change an existing one")
    _check("", "\n".join(blines), ext, "code")
    if not after and (lf := last_function(lines, ext)) is not None:
        after = str(lf + 1)
    if after:
        at_line = int(after) if str(after).isdigit() else None
        h, end = find(lines, None if at_line else after, ext, at_line=at_line)
        new = reindent(blines, lines[h][:_indent(lines[h])])
        out = lines[:end + 1] + [""] + new + lines[end + 1:]
        at = end + 2
    else:
        last = next((l.strip() for l in reversed(lines) if l.strip()), "")
        if last and (last[0] in "})]" or last.startswith("</") or _END.match(last)):
            raise SpanError("the file ends with a closing line, so the end of the file may be inside "
                            "a class or block — name the definition to add it after. "
                            f"Definitions: {_list_defs(lines, ext)}")
        new = reindent(blines, "")
        out = lines + ([""] if lines and lines[-1].strip() else []) + new
        at = len(out) - len(new)
    return nl.join(out) + nl, at, name
