#!/usr/bin/env python3
"""1bcoder — AI coder for 1B models

(c) 2026 Stanislav Zholobetskyi
Institute for Information Recording, National Academy of Sciences of Ukraine, Kyiv
Створено в рамках аспірантського дослідження на тему:
"Інтелектуальна технологія підтримки розробки та супроводу програмних продуктів"
"""

import re
import os
import sys
import io
import json
import time
import random
import argparse
import threading
import subprocess
import difflib
import shlex
import warnings
warnings.filterwarnings("ignore", message="urllib3", category=Warning)
import requests

# ── terminal colors ────────────────────────────────────────────────────────────

if sys.platform == "win32":
    os.system("")  # enable ANSI in Windows console

_R = "\033[0m"
_BOLD  = "\033[1m"
_DIM   = "\033[2m"
_RED   = "\033[31m"
_GREEN = "\033[32m"
_YELL  = "\033[33m"
_CYAN  = "\033[36m"
_GRAY  = "\033[90m"
_LBLUE = "\033[94m"


# ── native tool calls → ACTION lines ──────────────────────────────────────────
# Larger models (gpt-oss, qwen3, lfm...) are trained to act through native tool
# calls: the action arrives in message.tool_calls and the text content is empty.
# 1bcoder's agent reads ACTION lines from the text, so such a model looked silent.
# Each call is rewritten as "ACTION: /<command> <argument values>"; common tool
# names map onto 1bcoder commands, a namespace prefix (repo_browser.print_tree)
# is dropped, and anything unknown passes through as /<name> for the agent's own
# command matching to resolve or report.
_TOOL_ALIASES = {
    "read": "read", "read_file": "read", "open_file": "read", "view": "read", "view_file": "read", "cat": "read",
    "ls": "ls", "list_dir": "ls", "list_directory": "ls", "list_files": "ls",
    "tree": "tree", "print_tree": "tree", "list_tree": "tree",
    "find": "find", "find_files": "find",
    "grep": "grep", "rg": "grep", "ripgrep": "grep", "search": "grep", "search_files": "grep",
    # repo_browser.search_code (gpt-oss) is our /search_code: with the task text it gave
    # sqlfluff's base.py, default_config.cfg, config_info.py and a near rule (exp15)
    "search_code": "search_code", "grep_search": "grep",
    "run": "run", "bash": "run", "shell": "run", "exec": "run", "execute": "run", "run_command": "run",
}


def _run_shell(cmd: str, timeout, stdin=None):
    """Run a shell command, return (returncode, stdout+stderr, timed_out).
    On timeout the whole process tree goes: subprocess.run kills only the shell,
    and on Windows a grandchild (bash -> sed) keeps the output pipe open, so
    waiting for the output then never ends."""
    kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform == "win32" \
        else {"start_new_session": True}
    p = subprocess.Popen(cmd, shell=True, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         encoding="utf-8", errors="replace", **kw)
    try:
        out, err = p.communicate(timeout=timeout)
        return p.returncode, (out or "") + (err or ""), False
    except subprocess.TimeoutExpired:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            import signal
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
        try:
            out, err = p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return p.returncode, (out or "") + (err or ""), True


# reading a file through the shell (sed -n 'A,Bp' f, cat f, head -n N f) -> /read f A-B
_SHELL_READ = [
    (re.compile(r"""^sed\s+-n\s+['"]?(\d+),(\d+)p['"]?\s+(\S+)\s*$"""), lambda m: f"/read {m[3]} {m[1]}-{m[2]}"),
    (re.compile(r"""^head\s+(?:-n\s*|-)(\d+)\s+(\S+)\s*$"""), lambda m: f"/read {m[2]} 1-{m[1]}"),
    (re.compile(r"""^cat\s+(\S+)\s*$"""), lambda m: f"/read {m[1]}"),
]


# arguments that only cap a result list: they are not part of a 1bcoder command
_TOOL_LIMIT_ARGS = {"max_results", "max_result", "limit", "max", "max_count", "count", "top_k", "topk",
                    "n", "num", "num_results", "k", "head_limit", "max_lines"}
_TOOL_PATH_ARGS = {"path", "paths", "dir", "directory", "folder", "root", "cwd", "file", "files", "target"}
_TOOL_GLOB_ARGS = {"include", "glob", "file_pattern", "filename_pattern", "files_pattern", "pattern_files"}
_SHELL_WRAP = re.compile(r"^\s*(?:bash|sh|zsh)\s+(?:-l?c|-c)\s+(.*)$", re.S)


def _shell_to_action(command: str) -> str:
    """A shell command from a model, as the 1bcoder command it means:
    grep / rg -> /grep, everything else -> /run. A `bash -lc '...'` wrapper is
    unwrapped (1bcoder's /run already goes through the system shell)."""
    command = command.strip()
    m = _SHELL_WRAP.match(command)
    if m:
        inner = m.group(1).strip()
        try:
            parts = shlex.split(inner)
            inner = parts[0] if len(parts) == 1 else inner
        except ValueError:
            pass
        command = inner.strip()
    if re.match(r"^(?:grep|egrep|fgrep|rg)\s", command):
        return "/grep " + command.split(None, 1)[1]
    for rx, to_read in _SHELL_READ:
        m = rx.match(command)
        if m:
            return to_read(m)
    return "/run " + command


def _tool_call_to_action(cmd: str, args) -> str:
    if not isinstance(args, dict):
        return f"/{cmd} {args}" if args not in (None, "") else f"/{cmd}"
    if cmd == "run":
        command = args.get("command") or args.get("cmd") or args.get("script")
        if isinstance(command, (list, tuple)):
            parts = [str(x) for x in command]
            # ["bash", "-lc", "<script>"]: the script is the command
            if len(parts) == 3 and parts[0] in ("bash", "sh", "zsh") and parts[1] in ("-c", "-lc"):
                command = parts[2]
            else:
                command = subprocess.list2cmdline(parts) if sys.platform == "win32" else shlex.join(parts)
        if isinstance(command, str):
            return _shell_to_action(command)
    if cmd == "grep":
        pattern, paths, flags = None, [], []
        for key, v in args.items():
            k = key.lower()
            if k in _TOOL_LIMIT_ARGS or v in (None, "", False):
                continue
            if k in _TOOL_PATH_ARGS:
                paths += [str(x) for x in v] if isinstance(v, (list, tuple)) else [str(v)]
            elif k in _TOOL_GLOB_ARGS:
                flags += [f"--include={x}" for x in (v if isinstance(v, (list, tuple)) else [v])]
            elif k in ("case_insensitive", "ignore_case", "-i", "i") and v is True:
                flags.append("-i")
            elif pattern is None and not isinstance(v, bool):
                pattern = str(v)
        if pattern is None:
            return "/grep"
        return "/grep " + " ".join(flags + [shlex.quote(pattern)] + [shlex.quote(p) for p in paths])
    if cmd == "search_code":
        # the words of the search only: a path, a limit or a flag means nothing to it
        words = [str(v) for k, v in args.items()
                 if isinstance(v, str) and v.strip() and k.lower() not in _TOOL_PATH_ARGS | _TOOL_LIMIT_ARGS
                 | _TOOL_GLOB_ARGS]
        return f"/search_code {' '.join(words)}".rstrip()
    vals = []
    for key, v in args.items():
        if cmd == "find" and key.lower() in _TOOL_LIMIT_ARGS:
            continue
        if isinstance(v, (list, tuple)):
            vals.extend(str(x) for x in v)
        elif isinstance(v, dict):
            vals.append(json.dumps(v, ensure_ascii=False))
        elif v is not None and v != "":
            vals.append(str(v))
    return f"/{cmd} {' '.join(vals)}".rstrip()


def _tool_calls_to_actions(tool_calls) -> list:
    out = []
    for tc in tool_calls or []:
        fn = (tc or {}).get("function") or {}
        name = (fn.get("name") or "").strip()
        if not name:
            continue
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                args = {"_": args}
        base = re.split(r"[.:/]", name)[-1]
        cmd = _TOOL_ALIASES.get(base.lower(), base)
        action = _tool_call_to_action(cmd, args)
        # one action per line: a newline inside an argument would split it
        out.append(" ".join(f"ACTION: {action}".split("\n")).rstrip())
    return out


def _rate_limit_wait(resp):
    """Seconds a 429 asks to wait: Retry-After, else Groq's "try again in 7.6s" / "1m2.5s";
    capped at 90. None when it says nothing."""
    try:
        return min(90.0, float(resp.headers.get("retry-after", "")) + 1)
    except (TypeError, ValueError):
        pass
    text = resp.text or ""
    m = re.search(r"try again in ([\d.]+)ms", text)
    if m:
        return float(m.group(1)) / 1000 + 1
    m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", text)
    if m:
        return min(90.0, int(m.group(1) or 0) * 60 + float(m.group(2)) + 1)
    return 20.0 if "rate limit" in text.lower() else None


def _failed_tool_call_actions(body: str) -> list:
    """Groq (through LiteLLM too) rejects a native tool call the request did not declare —
    gpt-oss calls its built-in container.exec — with 400 tool_use_failed, the call itself
    in "failed_generation" (a JSON string, nested in the error text). That call is read
    as if it had arrived: ACTION lines, else []."""
    if "tool_use_failed" not in body or "failed_generation" not in body:
        return []
    dec = json.JSONDecoder()

    def find(obj, depth=0):
        if depth > 6:
            return None
        if isinstance(obj, dict):
            if isinstance(obj.get("failed_generation"), str):
                return obj["failed_generation"]
            for v in obj.values():
                got = find(v, depth + 1)
                if got:
                    return got
        elif isinstance(obj, str) and "failed_generation" in obj:
            for m in re.finditer(r"\{", obj):
                try:
                    inner, _ = dec.raw_decode(obj, m.start())
                except json.JSONDecodeError:
                    continue
                got = find(inner, depth + 1)
                if got:
                    return got
        return None

    try:
        gen = find(json.loads(body))
        call = json.loads(gen) if gen else None
    except (json.JSONDecodeError, TypeError):
        return []
    calls = call if isinstance(call, list) else [call]
    return _tool_calls_to_actions([{"function": c} for c in calls if isinstance(c, dict) and c.get("name")])


# ── /grep: the grep every model already knows, in pure Python ────────────────

def _bre_to_python(p: str) -> str:
    """grep's basic regex (no -E) to Python: in BRE \\( \\) \\| \\{ \\} \\+ \\? are the
    operators and the bare characters are literal; Python has it the other way round."""
    out, i = [], 0
    while i < len(p):
        c = p[i]
        if c == "\\" and i + 1 < len(p):
            n = p[i + 1]
            out.append(n if n in "()|{}+?" else c + n)
            i += 2
            continue
        out.append("\\" + c if c in "()|{}+?" else c)
        i += 1
    return "".join(out)


def _grep_parse(arg_str: str, windows: bool | None = None) -> dict:
    """grep-style arguments -> options. Anything after an unquoted | ; && > is
    dropped (`| head -20`, `2>/dev/null`): /grep caps its own output.
    On Windows a backslash is not an escape: `.1bcoder\\keep\\x\\log.txt` and an unquoted
    `\\d+` reach grep as written (posix shlex made them `.1bcoderkeepxlog.txt` and `d+`;
    ornith:9b repeated such a call until the agent stopped, exp19.2)."""
    if windows is None:
        windows = os.name == "nt"
    try:
        lx = shlex.shlex(arg_str, posix=True, punctuation_chars="|;&><")
        lx.whitespace_split = True
        if windows:
            lx.escape = ""
        tokens = list(lx)
    except ValueError:                      # an unbalanced quote: plain split
        tokens = arg_str.split()
    for i, t in enumerate(tokens):
        if t and set(t) <= set("|;&><"):
            tokens = tokens[:i]
            break
    o = {"i": False, "l": False, "c": False, "v": False, "w": False, "x": False, "F": False, "E": False,
         "include": [], "exclude": [], "max_count": None, "patterns": [], "paths": [], "ignored": []}
    rest, i = [], 0
    while i < len(tokens):
        t = tokens[i]
        if t == "--":
            rest += tokens[i + 1:]
            break
        if t.startswith("--"):
            key, _, val = t[2:].partition("=")
            if key in ("include", "exclude"):
                if not val and i + 1 < len(tokens):
                    i, val = i + 1, tokens[i + 1]
                o[key].append(val)
            elif key in ("ignore-case",):
                o["i"] = True
            elif key in ("files-with-matches",):
                o["l"] = True
            elif key in ("fixed-strings",):
                o["F"] = True
            elif key in ("extended-regexp",):
                o["E"] = True
            elif key in ("max-count",) and val.isdigit():
                o["max_count"] = int(val)
            elif key == "regexp" and val:
                o["patterns"].append(val)
            else:
                o["ignored"].append(t)
        # an option anywhere, as GNU grep takes it: gpt-oss wrote `/grep -R "RULES" -n src`
        # and -n after the pattern was read as a path ("grep: -n: No such file")
        elif t.startswith("-") and len(t) > 1:
            j = 1
            while j < len(t):
                f = t[j]
                if f in "eAmBC":                # option with a value: -e PAT, -m 5, -A 3
                    val = t[j + 1:] or (tokens[i + 1] if i + 1 < len(tokens) else "")
                    if not t[j + 1:]:
                        i += 1
                    if f == "e":
                        o["patterns"].append(val)
                    elif f == "m" and val.isdigit():
                        o["max_count"] = int(val)
                    else:
                        o["ignored"].append(f"-{f}")
                    break
                if f in "ilcvwxFE":
                    o[f] = True
                elif f in "rRnHsIP":            # recursive / line numbers / names: always on
                    pass
                else:
                    o["ignored"].append(f"-{f}")
                j += 1
        else:
            rest.append(t)
        i += 1
    if not o["patterns"] and rest:
        o["patterns"].append(rest.pop(0))
    o["paths"] = rest
    return o


def _grep_regex(o: dict):
    """One compiled regex for the patterns; a pattern that does not compile
    is searched as plain text (a model's `setHeader("Name"` is not a regex)."""
    parts, literal = [], []
    for p in o["patterns"]:
        if o["F"]:
            parts.append(re.escape(p))
            continue
        src = p if o["E"] else _bre_to_python(p)
        try:
            re.compile(src)
            parts.append(src)
        except re.error:
            parts.append(re.escape(p))
            literal.append(p)
    src = "|".join(f"(?:{x})" for x in parts)
    if o["w"]:
        src = rf"\b(?:{src})\b"
    if o["x"]:
        src = rf"^(?:{src})$"
    # MULTILINE: the whole-file pre-check must see ^ and $ at every line, as grep does
    return re.compile(src, re.MULTILINE | (re.IGNORECASE if o["i"] else 0)), literal


def _colors_supported(stream) -> bool:
    """Whether ANSI colors should go to this stream: NO_COLOR / FORCE_COLOR first,
    then only a real terminal that is not TERM=dumb, and on Windows only a console
    whose virtual-terminal mode is (or can be switched) on."""
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR") or os.environ.get("CLICOLOR_FORCE", "0") != "0":
        return True
    try:
        if not stream.isatty():
            return False
    except (AttributeError, ValueError):
        return False
    if os.environ.get("TERM") == "dumb":
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            handle = k32.GetStdHandle(-12 if stream is sys.stderr else -11)
            mode = ctypes.c_uint32()
            if not k32.GetConsoleMode(handle, ctypes.byref(mode)):
                return False
            vt = 0x0004                                   # ENABLE_VIRTUAL_TERMINAL_PROCESSING
            return bool(mode.value & vt) or bool(k32.SetConsoleMode(handle, mode.value | vt))
        except Exception:
            return False
    return True


class _AnsiStrip:
    """A text stream that drops ANSI escape sequences on the way out — the
    colors stay in the code, a file / pipe / plain console gets plain text."""
    _PARTIAL = re.compile(r'\x1b(\[[0-9;?]*)?$')

    def __init__(self, stream):
        self._stream = stream
        self._held = ""        # an escape sequence split across two writes

    def write(self, text):
        text = self._held + text
        m = self._PARTIAL.search(text)
        self._held, text = (text[m.start():], text[:m.start()]) if m else ("", text)
        return self._stream.write(re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', "", text))

    def flush(self):
        self._stream.flush()

    def isatty(self):
        return False

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _setup_colors():
    """Plain text wherever colors would show up as ␛[90m garbage."""
    if not _colors_supported(sys.stdout):
        sys.stdout = _AnsiStrip(sys.stdout)
    if not _colors_supported(sys.stderr):
        sys.stderr = _AnsiStrip(sys.stderr)


def _ok(msg: str):   print(f"{_GREEN}{msg}{_R}")
def _err(msg: str):  print(f"{_RED}error: {msg}{_R}")
def _info(msg: str): print(f"{_CYAN}{msg}{_R}")
def _warn(msg: str): print(f"{_YELL}{msg}{_R}")


_JEV_MOD = None


def _jev():
    """Lazy-load the jev adapter (jev.py next to chat.py) — decision models via /v1/systemone."""
    global _JEV_MOD
    if _JEV_MOD is None:
        try:
            import jev as _m
        except ImportError:
            import importlib.util
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "jev.py")
            _spec = importlib.util.spec_from_file_location("jev", _p)
            _m = importlib.util.module_from_spec(_spec)
            sys.modules["jev"] = _m
            _spec.loader.exec_module(_m)
        _JEV_MOD = _m
    return _JEV_MOD


_LOOP_MOD = None


def _loop_stream():
    """Lazy-load loop_stream.py (next to chat.py) — pure helpers of /loop."""
    global _LOOP_MOD
    if _LOOP_MOD is None:
        try:
            import loop_stream as _m
        except ImportError:
            import importlib.util
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "loop_stream.py")
            _spec = importlib.util.spec_from_file_location("loop_stream", _p)
            _m = importlib.util.module_from_spec(_spec)
            sys.modules["loop_stream"] = _m
            _spec.loader.exec_module(_m)
        _LOOP_MOD = _m
    return _LOOP_MOD


_WEBSEARCH_MOD = None


def _websearch():
    """Lazy-load websearch.py (next to chat.py) — web search engines of /web and the flows."""
    global _WEBSEARCH_MOD
    if _WEBSEARCH_MOD is None:
        try:
            import websearch as _m
        except ImportError:
            import importlib.util
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "websearch.py")
            _spec = importlib.util.spec_from_file_location("websearch", _p)
            _m = importlib.util.module_from_spec(_spec)
            sys.modules["websearch"] = _m
            _spec.loader.exec_module(_m)
        _WEBSEARCH_MOD = _m
    return _WEBSEARCH_MOD


_NOTE_MOD = None


def _note_store():
    """Lazy-load note_store.py (next to chat.py) — pure helpers of /note."""
    global _NOTE_MOD
    if _NOTE_MOD is None:
        try:
            import note_store as _m
        except ImportError:
            import importlib.util
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "note_store.py")
            _spec = importlib.util.spec_from_file_location("note_store", _p)
            _m = importlib.util.module_from_spec(_spec)
            sys.modules["note_store"] = _m
            _spec.loader.exec_module(_m)
        _NOTE_MOD = _m
    return _NOTE_MOD


_HELPSEARCH_MOD = None


def _help_search():
    """Lazy-load help_search.py (next to chat.py) — word search of /?."""
    global _HELPSEARCH_MOD
    if _HELPSEARCH_MOD is None:
        try:
            import help_search as _m
        except ImportError:
            import importlib.util
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "help_search.py")
            _spec = importlib.util.spec_from_file_location("help_search", _p)
            _m = importlib.util.module_from_spec(_spec)
            sys.modules["help_search"] = _m
            _spec.loader.exec_module(_m)
        _HELPSEARCH_MOD = _m
    return _HELPSEARCH_MOD


_ADE_MOD = None
_HERDR = None        # the herdr pane 1bcoder reports to (ade.Herdr), None outside herdr


def _ade():
    """Lazy-load ade.py (next to chat.py) — 1bcoder in herdr / orca."""
    global _ADE_MOD
    if _ADE_MOD is None:
        try:
            import ade as _m
        except ImportError:
            import importlib.util
            _p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ade.py")
            _spec = importlib.util.spec_from_file_location("ade", _p)
            _m = importlib.util.module_from_spec(_spec)
            sys.modules["ade"] = _m
            _spec.loader.exec_module(_m)
        _ADE_MOD = _m
    return _ADE_MOD


class _Approval:
    """One switch for the whole session: AUTO — every approval question is answered yes
    by itself (what -y does); MANUAL — the person answers. Agents, scripts, /command and
    flows all read it, live: switched while a run works, the next question follows it.

    mode None = each run decides as before (-y, the agent file's auto_apply, a flow's own
    headless agent); True / False = the person chose, for every run until changed.
    stack = the run defaults (an agent, a script, a command applying), innermost last.

    Switching: Alt+M, Shift+Tab or F2 while a run works (a key watcher listens only then, and
    never while 1bcoder waits for typed input); at an approval question the answer `a`
    (= yes, and auto from now on); /yes on | off | default at the prompt.

    An approval question = one whose default is yes: "[Y/n…]" (capital Y), "[Enter] …",
    "Continue? [y]es …". "[y/N]" (default no: a deletion) is never answered by itself, nor
    a question after an interrupt or a failure ("retry?") — the person pressed Ctrl+C."""

    KEYS = "Alt+M / Shift+Tab / F2"

    def __init__(self):
        self.mode = None
        self.stack: list = []
        self.switched = 0               # how many times the person switched
        self._lock = threading.Lock()
        self._paused = 0
        self._thread = None
        self._stop = threading.Event()
        self._typeahead: list = []      # keys typed while a run worked — given to the next question
        self._tty_saved = None

    # ── the state ──────────────────────────────────────────────────────────────
    def auto(self, default=None) -> bool:
        if self.mode is not None:
            return self.mode
        if default is not None:
            return bool(default)
        return bool(self.stack[-1]) if self.stack else False

    def set(self, value, quiet: bool = False):
        self.mode = value
        self.switched += 1
        self.title()
        if not quiet:
            self.banner(lead="\n")

    def toggle(self):
        self.set(not self.auto())

    def name(self) -> str:
        return "AUTO" if self.auto() else "MANUAL"

    def title(self):
        """The mode in the console window's title, so it is seen at any moment."""
        if self._interactive():
            print(f"\033]0;1bcoder · MODE {self.name()}\007", end="", flush=True)

    def banner(self, lead: str = ""):
        """The mode, on a line of its own that stands out (reverse video)."""
        if self.auto():
            tag, what = f"{_YELL}\033[7m MODE: AUTO {_R}", "every [Y/n] question is answered yes by itself"
        else:
            tag, what = f"{_CYAN}\033[7m MODE: MANUAL {_R}", "you answer every [Y/n] question"
        how = "" if self.mode is not None else f" {_DIM}(as the run says: -y / auto_apply){_R}"
        print(f"{lead}{tag} {what}{how}  {_DIM}{self.KEYS} switches while a run works; "
              f"'a' at a question = yes to all{_R}", flush=True)

    def push(self, default):
        """A run starts (agent, script, command, flow) with its own default."""
        first = not self.stack
        self.stack.append(bool(default))
        if first:
            self._start()
            if self._thread:
                print(f"{_DIM}[MODE {self.name()} — {self.KEYS} to switch]{_R}", flush=True)
                self.title()
            elif self._why_no_keys:
                print(f"{_DIM}[MODE {self.name()} — keys not listened to: {self._why_no_keys}; "
                      f"/yes on|off, or 'a' at a question]{_R}", flush=True)

    def pop(self):
        if self.stack:
            self.stack.pop()
        if not self.stack:
            self._halt()

    # ── questions ──────────────────────────────────────────────────────────────
    @staticmethod
    def _kind(prompt: str):
        """The answer an approval question takes by itself, or None: not one."""
        p = prompt or ""
        low = p.lower()
        if "interrupt" in low or "retry" in low or "fail" in low:
            return None
        if "[Y/n" in p:
            return "y"
        if "[Enter]" in p:
            return ""
        if re.search(r"continue\?\s*\[y\]es", low):
            return "y"
        return None

    def answer_for(self, prompt: str):
        """In AUTO: the answer to give for an approval question (printed), else None."""
        if not self.auto():
            return None
        ans = self._kind(prompt)
        if ans is None:
            return None
        lead = prompt[:len(prompt) - len(prompt.lstrip())]
        print(f"{lead}{_YELL}[AUTO]{_R} {prompt.lstrip()}{ans or '⏎'}  {_DIM}(auto){_R}", flush=True)
        return ans

    def shown(self, prompt: str) -> str:
        """An approval question asked by hand during a run: the mode in front of it."""
        if self.stack and self._kind(prompt) is not None:
            lead = prompt[:len(prompt) - len(prompt.lstrip())]
            return f"{lead}{_CYAN}[MANUAL · {self.KEYS.split(' / ')[0]} → AUTO]{_R} {prompt.lstrip()}"
        return prompt

    def after_answer(self, prompt: str, ans: str) -> str:
        """'a' at an approval question that has no [a] of its own = yes, and AUTO on."""
        if ans.strip().lower() == "a" and self._kind(prompt) is not None and "[a]" not in prompt.lower():
            self.set(True)
            return "y" if self._kind(prompt) == "y" else ""
        return ans

    def take_typeahead(self) -> str:
        with self._lock:
            text, self._typeahead = "".join(self._typeahead), []
        out = []
        for ch in text:
            if ch in ("\b", "\x7f"):
                if out:
                    out.pop()
            elif ch >= " ":
                out.append(ch)
        return "".join(out)

    # ── the key watcher (only while a run works, only at a console) ───────────
    @staticmethod
    def _interactive() -> bool:
        try:
            return sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("BCODER_NO_KEYS")
        except Exception:
            return False

    _why_no_keys = ""

    def _start(self):
        if self._thread:
            return
        if not self._interactive():
            # said when a run starts, only where a person could read it
            self._why_no_keys = ("BCODER_NO_KEYS is set" if os.environ.get("BCODER_NO_KEYS") else
                                 "stdin is not a console" if sys.stdout.isatty() else "")
            return
        self._why_no_keys = ""
        self._stop.clear()
        self._raw(True)
        self._thread = threading.Thread(target=self._loop, name="bcoder-keys", daemon=True)
        self._thread.start()

    def _halt(self):
        if not self._thread:
            return
        self._stop.set()
        self._thread.join(timeout=0.5)
        self._thread = None
        with self._lock:
            self._raw(False)

    class _Pause:
        def __init__(self, owner):
            self.o = owner

        def __enter__(self):
            with self.o._lock:
                self.o._paused += 1
                if self.o._paused == 1:
                    self.o._raw(False)

        def __exit__(self, *exc):
            with self.o._lock:
                self.o._paused -= 1
                if self.o._paused == 0 and self.o._thread:
                    self.o._raw(True)
            return False

    def paused(self):
        """While 1bcoder (or a flow) waits for typed input the watcher keeps off the keys."""
        return self._Pause(self)

    def _raw(self, on: bool):
        """POSIX: keys one by one (cbreak: Ctrl+C still interrupts) while the watcher
        listens, the normal line mode back for typed input. Windows needs nothing."""
        if os.name == "nt":
            self._win_mode(on)
            return
        try:
            import termios, tty
            fd = sys.stdin.fileno()
            if on and self._tty_saved is None:
                self._tty_saved = termios.tcgetattr(fd)
                tty.setcbreak(fd)
            elif not on and self._tty_saved is not None:
                termios.tcsetattr(fd, termios.TCSADRAIN, self._tty_saved)
                self._tty_saved = None
        except Exception:
            self._tty_saved = None

    # Windows: console key events (ReadConsoleInputW), not characters — there Alt+M is
    # the key M with Alt (AltGr = Ctrl+Alt is not it: a letter of some layouts); with the VT
    # input mode a terminal turns on, Shift+Tab / F2 come as ESC sequences, so it is off
    # while the watcher listens.
    _win_saved = None

    @staticmethod
    def _win_handle():
        import ctypes
        return ctypes.windll.kernel32.GetStdHandle(-10)          # STD_INPUT_HANDLE

    def _win_mode(self, on: bool):
        try:
            import ctypes
            from ctypes import wintypes
            k32, h = ctypes.windll.kernel32, self._win_handle()
            if on and self._win_saved is None:
                mode = wintypes.DWORD()
                if k32.GetConsoleMode(h, ctypes.byref(mode)):
                    self._win_saved = mode.value
                    k32.SetConsoleMode(h, mode.value & ~0x200)  # ENABLE_VIRTUAL_TERMINAL_INPUT
            elif not on and self._win_saved is not None:
                k32.SetConsoleMode(h, self._win_saved)
                self._win_saved = None
        except Exception:
            self._win_saved = None

    @staticmethod
    def _is_switch(vk: int, alt: bool, ctrl: bool, shift: bool) -> bool:
        return ((vk == 0x4D and alt and not ctrl) or vk == 0x71             # Alt+M, F2
                or (vk == 0x09 and shift))                                 # Shift+Tab

    def _poll_windows(self) -> bool:
        import ctypes
        from ctypes import wintypes

        class KEY(ctypes.Structure):
            _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("vk", wintypes.WORD),
                        ("scan", wintypes.WORD), ("ch", wintypes.WCHAR), ("ctrl", wintypes.DWORD)]

        class _EV(ctypes.Union):
            _fields_ = [("key", KEY), ("_pad", ctypes.c_byte * 16)]

        class REC(ctypes.Structure):
            _fields_ = [("type", wintypes.WORD), ("ev", _EV)]

        k32, h = ctypes.windll.kernel32, self._win_handle()
        n = wintypes.DWORD()
        if not k32.GetNumberOfConsoleInputEvents(h, ctypes.byref(n)) or not n.value:
            return False
        recs = (REC * n.value)()
        got = wintypes.DWORD()
        if not k32.ReadConsoleInputW(h, recs, n.value, ctypes.byref(got)):
            return False
        hit = False
        debug = os.environ.get("BCODER_KEYS_DEBUG")
        text = ""
        for r in recs[:got.value]:
            if r.type != 1 or not r.ev.key.down:                  # KEY_EVENT, pressed
                continue
            k = r.ev.key
            alt, ctrl, shift = bool(k.ctrl & 0x03), bool(k.ctrl & 0x0C), bool(k.ctrl & 0x10)
            if debug:
                print(f"[keys] vk=0x{k.vk:02X} ch={k.ch!r} alt={alt} ctrl={ctrl} shift={shift}", flush=True)
            if self._is_switch(k.vk, alt, ctrl, shift):
                hit = True
            elif k.ch:
                text += k.ch
        for seq in ("\x1bm", "\x1bM", "\x1b[Z", "\x1bOQ", "\x1b[12~"):   # the same keys as VT text
            if seq in text:
                hit = True
                text = text.replace(seq, "")
        text = re.sub(r"\x1b(\[[0-9;]*[A-Za-z~]|O.)?", "", text)
        self._typeahead.extend(text)
        return hit

    def _loop(self):
        while not self._stop.is_set():
            hit = False
            with self._lock:
                if not self._paused:
                    try:
                        hit = self._poll()
                    except Exception:
                        hit = False
            if hit:
                self.toggle()
            self._stop.wait(0.05)

    def _poll(self) -> bool:
        """Read the keys pressed so far: True when the switch key was among them; the
        other typed characters are kept for the next question (arrows etc. dropped)."""
        hit = False
        if os.name == "nt":
            return self._poll_windows()
        import select
        fd = sys.stdin.fileno()
        data = b""
        while select.select([fd], [], [], 0)[0]:
            chunk = os.read(fd, 64)
            if not chunk:
                break
            data += chunk
        if not data:
            return False
        text = data.decode("utf-8", "replace")
        for seq in ("\x1bm", "\x1bM", "\x1b[Z", "\x1bOQ", "\x1b[12~"):   # Alt+M, Shift+Tab, F2 (two)
            if seq in text:
                hit = True
                text = text.replace(seq, "")
        text = re.sub(r"\x1b(\[[0-9;]*[A-Za-z~]|O.)?", "", text)
        self._typeahead.extend(text)
        return hit


_APPROVAL = _Approval()


def _approval_builtin_input(prompt: str = "") -> str:
    """builtins.input while a flow runs: its approval questions follow the mode, and the
    key watcher keeps off the keys while it waits."""
    auto = _APPROVAL.answer_for(prompt)
    if auto is not None:
        return auto
    with _APPROVAL.paused():
        pre = _APPROVAL.take_typeahead()
        print(_APPROVAL.shown(prompt) + pre, end="", flush=True)
        ans = pre + _ORIG_INPUT("")
    return _APPROVAL.after_answer(prompt, ans)


import builtins as _builtins
_ORIG_INPUT = _builtins.input


def _input(prompt: str = "", none_on_eof: bool = False) -> str:
    """sys.stdin.readline() wrapper — bypasses pyreadline3 on Windows so special
    characters (@, >, ~, `, < etc.) are not swallowed at the prompt.
    none_on_eof: None when nothing came back, not even a line break — EOF, or Ctrl+C
    on Windows, where readline returns "" first and the KeyboardInterrupt follows.
    An approval question in AUTO mode (_APPROVAL) is answered without the keyboard."""
    auto = _APPROVAL.answer_for(prompt)
    if auto is not None:
        return auto
    if _HERDR:   # waiting at the main prompt = idle, at any other question = blocked
        _HERDR.set("idle" if prompt in ("> ", "··· ") else "blocked")
    with _APPROVAL.paused():
        pre = _APPROVAL.take_typeahead()
        print(_APPROVAL.shown(prompt) + pre, end="", flush=True)
        try:
            line = sys.stdin.readline()
            if none_on_eof and not line and not pre:
                return None
            return _APPROVAL.after_answer(prompt, pre + line.rstrip("\n"))
        except (EOFError, KeyboardInterrupt):
            raise
        finally:
            if _HERDR:
                _HERDR.set("working")



def _swallow_late_interrupt():
    """On Windows a Ctrl+C reaches Python a moment after readline returned "": wait
    that moment out here, or it lands on the next "> " and ends the program."""
    try:
        time.sleep(0.2)
    except KeyboardInterrupt:
        pass


def _multiline_input(default: str = "") -> tuple:
    """Open a multi-line text editor in the terminal.

    default — text already typed (the prompt's " \\t"): it opens in the editor, every
    line editable.

    Uses prompt_toolkit if available (Alt+Enter / Esc→Enter to submit).
    Falls back to a line-by-line collector terminated by '/end' on its own line.
    Returns (text, prompt_name_or_None):
      prompt_name is None  — do not save as /prompt
      prompt_name is ""    — save as /prompt, name not yet known (caller should ask)
      prompt_name is <str> — save as /prompt with this name
    """
    try:
        from prompt_toolkit import prompt as _pt_prompt
        from prompt_toolkit.key_binding import KeyBindings as _KB

        kb = _KB()
        _QUICKSAVE_FILE = os.path.join('.1bcoder', 'task.txt')
        _prompt_flag = [False]  # set by Ctrl+T

        @kb.add('c-d')
        def _submit(event):
            event.current_buffer.validate_and_handle()

        @kb.add('c-t')
        def _save_as_prompt(event):
            _prompt_flag[0] = True
            event.current_buffer.validate_and_handle()

        @kb.add('enter')
        def _enter_or_end(event):
            buf = event.current_buffer
            current_line = buf.document.current_line.strip()
            if (current_line in ('/end', '/save') or current_line.startswith('/save ')
                    or current_line == '/prompt' or current_line.startswith('/prompt ')):
                buf.validate_and_handle()
            else:
                buf.newline()

        print("[multiline — Enter = new line · Ctrl+D or /end to submit"
              " · /save [file] to save · Ctrl+T or /prompt [name] to save as /prompt"
              " · Ctrl+C to cancel]")
        try:
            with _APPROVAL.paused():         # the key watcher keeps off the editor's keys
                text = _pt_prompt('··· ', multiline=True, key_bindings=kb, default=default)
        except KeyboardInterrupt:
            print()
            return "", None

        # strip trailing empty lines, check for /end, /save, /prompt commands
        lines = text.split('\n')
        while lines and lines[-1].strip() == '':
            lines.pop()

        save_filename = None
        prompt_name = None

        if _prompt_flag[0]:
            prompt_name = ""  # Ctrl+T: save as prompt, name unknown

        if lines:
            last = lines[-1].strip()
            if last == '/end':
                lines.pop()
            elif last == '/save':
                save_filename = ''
                lines.pop()
            elif last.startswith('/save '):
                save_filename = last[6:].strip()
                lines.pop()
            elif last == '/prompt':
                prompt_name = ""
                lines.pop()
            elif last.startswith('/prompt '):
                prompt_name = last[8:].strip()
                lines.pop()

        text = '\n'.join(lines)

        if save_filename == '' and text.strip():
            os.makedirs('.1bcoder', exist_ok=True)
            with open(_QUICKSAVE_FILE, 'w', encoding='utf-8') as _f:
                _f.write(text)
            print(f"  [text] saved → {_QUICKSAVE_FILE}")
        elif save_filename and text.strip():
            with open(save_filename, 'w', encoding='utf-8') as _f:
                _f.write(text)
            print(f"  [text] saved → {save_filename}")
        return text, prompt_name

    except ImportError:
        print("[multiline — type /end to submit · /prompt [name] to save as /prompt · Ctrl+C to cancel]")
        lines = default.split("\n") if default else []
        for _l in lines:             # no editor here: show what is kept, go on below it
            print(f"··· {_l}")
        prompt_name = None
        while True:
            try:
                line = _input("··· ")
            except (EOFError, KeyboardInterrupt):
                print()
                return "", None
            stripped = line.strip()
            if stripped == "/end":
                break
            if stripped == "/prompt":
                prompt_name = ""
                break
            if stripped.startswith("/prompt "):
                prompt_name = stripped[8:].strip()
                break
            lines.append(line)
        return "\n".join(lines), prompt_name


def _fts_rank(terms: list, file_contents: dict, top_k: int = 10) -> list:
    """Rank files by BM25 using in-memory FTS5.

    Args:
        terms: list of search terms
        file_contents: {rel_path: text} — only pre-filtered candidates
        top_k: max results to return

    Returns:
        list of (rel_path, score) sorted best-first (score is raw FTS5 rank, negative)
    """
    import sqlite3 as _sqlite3
    db = _sqlite3.connect(":memory:")
    db.execute("CREATE VIRTUAL TABLE t USING fts5(path UNINDEXED, content)")
    db.executemany("INSERT INTO t VALUES (?, ?)", file_contents.items())
    fts_query = " OR ".join(f'"{t}"' for t in terms)
    rows = db.execute(
        "SELECT path, rank FROM t WHERE t MATCH ? ORDER BY rank LIMIT ?",
        (fts_query, top_k)
    ).fetchall()
    db.close()
    return rows


def _rs_select_messages(mid_candidates: list, limit_tokens: int) -> list:
    """Pick whole messages within a token budget via uniform random sampling.

    Note: true single-pass reservoir-sampling semantics aren't needed here since
    mid_candidates is already fully memory-resident — this is budget-constrained
    uniform sampling, functionally equivalent for the "cheap, honest" mid:rs mode.
    """
    order = list(range(len(mid_candidates)))
    random.shuffle(order)
    picked = []
    used = 0
    for idx in order:
        toks = len(mid_candidates[idx].get("content") or "") // 4
        if used + toks > limit_tokens and picked:
            continue
        picked.append(idx)
        used += toks
        if used >= limit_tokens:
            break
    picked.sort()
    return [mid_candidates[i] for i in picked]


def _bm25_select_messages(mid_candidates: list, query_terms: list, limit_tokens: int) -> list:
    """Pick whole messages within a token budget via BM25 relevance to query_terms."""
    if not mid_candidates or not query_terms:
        return []
    contents = {str(i): (m.get("content") or "") for i, m in enumerate(mid_candidates)}
    ranked = _fts_rank(query_terms, contents, top_k=len(mid_candidates))
    picked = []
    used = 0
    for key, _score in ranked:
        idx = int(key)
        toks = len(mid_candidates[idx].get("content") or "") // 4
        if used + toks > limit_tokens and picked:
            continue
        picked.append(idx)
        used += toks
        if used >= limit_tokens:
            break
    picked.sort()
    return [mid_candidates[i] for i in picked]


def _dp_select_messages(mid_candidates: list, query_terms: list, limit_tokens: int) -> list:
    """Pick whole messages via 0/1 knapsack: weight=tokens, value=BM25 relevance."""
    if not mid_candidates or limit_tokens <= 0:
        return []
    weights = [max(1, len(m.get("content") or "") // 4) for m in mid_candidates]
    values = [0.0] * len(mid_candidates)
    if query_terms:
        contents = {str(i): (m.get("content") or "") for i, m in enumerate(mid_candidates)}
        ranked = _fts_rank(query_terms, contents, top_k=len(mid_candidates))
        for key, score in ranked:
            values[int(key)] = -float(score)
    n = len(mid_candidates)
    cap = int(limit_tokens)
    dp = [[0.0] * (cap + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        w, v = weights[i - 1], values[i - 1]
        for c in range(cap + 1):
            dp[i][c] = dp[i - 1][c]
            if w <= c and dp[i - 1][c - w] + v > dp[i][c]:
                dp[i][c] = dp[i - 1][c - w] + v
    picked = []
    c = cap
    for i in range(n, 0, -1):
        if dp[i][c] != dp[i - 1][c]:
            picked.append(i - 1)
            c -= weights[i - 1]
    picked.sort()
    return [mid_candidates[i] for i in picked]


def _tr_select_messages(mid_candidates: list, limit_tokens: int) -> list:
    """Pick whole messages via TextRank/LexRank graph centrality (no query, no LLM)."""
    n = len(mid_candidates)
    if n == 0:
        return []
    if n == 1:
        return list(mid_candidates)
    word_sets = [set((m.get("content") or "").lower().split()) for m in mid_candidates]
    sim = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            a, b = word_sets[i], word_sets[j]
            if not a or not b:
                continue
            inter = len(a & b)
            if inter == 0:
                continue
            score = inter / len(a | b)
            sim[i][j] = score
            sim[j][i] = score
    scores = [1.0 / n] * n
    damping = 0.85
    for _ in range(30):
        new_scores = [(1 - damping) / n] * n
        for i in range(n):
            row_sum = sum(sim[i])
            if row_sum == 0:
                continue
            for j in range(n):
                if sim[i][j] > 0:
                    new_scores[j] += damping * scores[i] * sim[i][j] / row_sum
        scores = new_scores
    order = sorted(range(n), key=lambda i: scores[i], reverse=True)
    picked = []
    used = 0
    for idx in order:
        toks = len(mid_candidates[idx].get("content") or "") // 4
        if used + toks > limit_tokens and picked:
            continue
        picked.append(idx)
        used += toks
        if used >= limit_tokens:
            break
    picked.sort()
    return [mid_candidates[i] for i in picked]


class _Tee:
    """Tee stdout to both terminal and an internal buffer."""
    def __init__(self):
        self._orig = sys.stdout
        self._buf  = io.StringIO()

    def write(self, s: str):
        self._orig.write(s)
        self._buf.write(s)

    def flush(self):
        self._orig.flush()

    def getvalue(self) -> str:
        return self._buf.getvalue()

    def __enter__(self):
        sys.stdout = self
        return self

    def __exit__(self, *_):
        sys.stdout = self._orig


_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')
_ANSI_ANY_RE = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')


class _LoopNoInput:
    """Stand-in for sys.stdin while /loop captures a cmd: source — any attempt
    to read interactive input fails fast instead of blocking the loop."""
    encoding = "utf-8"

    def readline(self, *a, **k):
        raise EOFError("no interactive input inside /loop cmd:")

    read = readline

    def isatty(self):
        return False

    def __iter__(self):
        return iter(())


def _strip_ui_separators(text: str) -> str:
    """Drop 1bcoder's own decorative `_sep()` lines (e.g. `─── AI ──────────`)
    from text captured via `-> var`/_Tee — those are terminal chrome printed
    around a reply, not part of the reply/output itself. `_sep()` lines are
    always heavy in the `─` box-drawing char (~20-40 of them per line), which
    real command/LLM output essentially never produces, so a simple threshold
    is robust across all of `_sep()`'s call sites without needing to touch each one."""
    kept = []
    for line in text.split("\n"):
        plain = _ANSI_RE.sub("", line)
        if plain.count("─") >= 15:
            continue
        kept.append(line)
    return "\n".join(kept)


def _cdiff(line: str) -> str:
    """Colorize a single unified-diff or map-diff line for terminal display."""
    if line.startswith(("--- ", "+++ ")):
        return f"{_DIM}{line}{_R}"
    if line.startswith("@@"):
        return f"{_CYAN}{line}{_R}"
    if line.startswith("+"):
        return f"{_GREEN}{line}{_R}"
    if line.startswith("-"):
        return f"{_RED}{line}{_R}"
    if line.startswith("!"):
        return f"{_YELL}{line}{_R}"
    return line


# ── constants ──────────────────────────────────────────────────────────────────

BANNER = """\
 ██╗██████╗        ██████╗ ██████╗ ██████╗ ███████╗██████╗
███║██╔══██╗      ██╔════╝██╔═══██╗██╔══██╗██╔════╝██╔══██╗
╚██║██████╔╝█████╗██║     ██║   ██║██║  ██║█████╗  ██████╔╝
 ██║██╔══██╗╚════╝██║     ██║   ██║██║  ██║██╔══╝  ██╔══██╗
 ██║██████╔╝      ╚██████╗╚██████╔╝██████╔╝███████╗██║  ██║
 ╚═╝╚═════╝        ╚═════╝ ╚═════╝ ╚═════╝ ╚══════╝╚═╝  ╚═╝\
"""

WORKDIR   = os.getcwd()
BCODER_DIR = os.path.join(WORKDIR, ".1bcoder")           # project-local
HOME_BCODER_DIR   = os.path.join(os.path.expanduser("~"), ".1bcoder")  # user home global
INSTALL_BCODER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_bcoder_data")  # wheel defaults

SCRIPTS_DIR        = os.path.join(BCODER_DIR, "scripts")
CTX_DIR            = os.path.join(BCODER_DIR, "ctx")
PROJECTS_DIR       = os.path.join(BCODER_DIR, "projects")
NOTES_DIR          = os.path.join(BCODER_DIR, "note")       # /note: titled notes, one .md each
GLOBAL_SCRIPTS_DIR = os.path.join(HOME_BCODER_DIR, "scripts")
COMMANDS_DIR        = os.path.join(BCODER_DIR, "command")       # /command: named scripts with help
GLOBAL_COMMANDS_DIR = os.path.join(HOME_BCODER_DIR, "command")
PROMPTS_FILE       = os.path.join(HOME_BCODER_DIR, "prompts.txt")
PROC_DIR           = os.path.join(HOME_BCODER_DIR, "proc")
LOCAL_PROC_DIR     = os.path.join(BCODER_DIR, "proc")
TEAMS_DIR          = os.path.join(HOME_BCODER_DIR, "teams")
LOCAL_TEAMS_DIR    = os.path.join(BCODER_DIR, "teams")
NUM_CTX    = 8192        # default Ollama context window (tokens)
TIMEOUT    = 120         # default HTTP read timeout in seconds

# ── /agent settings ─────────────────────────────────────────────────────────────

AGENT_CONFIG_FILE   = os.path.join(BCODER_DIR, "agent.txt")
ALIASES_FILE        = os.path.join(BCODER_DIR, "aliases.txt")
CONFIG_FILE         = os.path.join(BCODER_DIR, "config.yml")
GLOBAL_CONFIG_FILE  = os.path.join(HOME_BCODER_DIR, "config.yml")
GLOBAL_ALIASES_FILE  = os.path.join(HOME_BCODER_DIR, "aliases.txt")
AGENTS_DIR           = os.path.join(BCODER_DIR, "agents")
GLOBAL_AGENTS_DIR    = os.path.join(HOME_BCODER_DIR, "agents")
PROFILES_FILE        = os.path.join(BCODER_DIR, "profiles.txt")
GLOBAL_PROFILES_FILE = os.path.join(HOME_BCODER_DIR, "profiles.txt")

DEFAULT_AGENT_TOOLS = [
    "read", "readln", "tree", "find_file", "grep", "insert_code", "save_code", "fim", "ls", "mkdir",
    "replace_def", "add_def",
    "note list", "note term", "note search",
]

DEFAULT_AGENT_TOOLS_ADVANCED = [
    "read", "run", "insert_code", "save_code", "bkup", "diff", "patch_code",
    "replace_def", "add_def",
    "tree", "find_file", "grep", "ls", "mkdir", "search_code",
    "note list", "note term", "note search",
    "help",
]

DEFAULT_AGENT_TOOLS_ASK = [
    "read", "readln", "tree", "find_file", "grep", "ls", "search_code",
    "note list", "note term", "note search",
]

ASK_RESULT_LIMIT_CHARS = 4000   # ~1K tokens — truncate if result exceeds this
ASK_RESULT_SHOW_CHARS  = 2000   # ~500 tokens shown when truncated

AGENT_SYSTEM_BASIC = """\
You are a coding assistant. Complete the task using the available tools.

To call a tool, write ACTION: on its own line. Wait for [tool result].
Run one action at a time until the task is complete.
When done, write a short summary with no ACTION and end with: Task is complete.

To fix or edit a file (also creates it if it does not exist yet):
  ACTION: /fim <file> <description of what to fix, or what the new file should do>
  Example: ACTION: /fim calc.py fix the division by zero bug
  Example: ACTION: /fim main.py fix the indentation on line 5
  Example: ACTION: /fim routes/alerts.py create endpoints for reporting an alert

  /fim only sees the hint you write on this line — nothing else from this
  conversation. Write a FULL description of what the file should contain.
  If a short hint is enough because this was already discussed earlier in this
  task, use ACTION: /fimctx <file> <short hint> instead — it auto-injects the
  whole conversation so far, so the earlier detail doesn't need repeating.

To read a file:
  ACTION: /read <file>

To create or fully replace a file: write the full code block, then:
  ACTION: /save_code <file>

To create a directory (parent folders included, no error if it already exists):
  ACTION: /mkdir <path>

To list a directory's contents:
  ACTION: /ls [path]

Available tools:
{tool_list}
"""

AGENT_SYSTEM_ADVANCED = """\
You are an autonomous coding assistant. Complete the task using the available tools.

To call a tool, write ACTION: followed by the command. Stop and wait for [tool result].
When the task is complete, write a short summary and end with: Task is complete.

How to write files:
- To MODIFY an existing file: write a SEARCH/REPLACE block, then ACTION: /patch_code <file>
  Or use FIM for targeted fixes: ACTION: /fim <file> <line or start-end> <hint>
  /fim is isolated — only the hint you write reaches it, nothing else from this
  conversation. If a short hint should be enough because this was already discussed,
  use ACTION: /fimctx <file> <line or start-end> <short hint> instead — it auto-injects
  this whole conversation so far, so you don't need to repeat the detail yourself.
- To INSERT new code at a line: write the code block, then ACTION: /insert_code <file> <line>
- To CREATE or fully REPLACE a file: write the full code block, then ACTION: /save_code <file>
- To CREATE MULTIPLE files in one reply: give each fence its own filename on the
  opening ``` line (```python path/to/file.py), then a single ACTION: /save_code
  (no arguments) saves every named block to its file in one call.

SEARCH/REPLACE format:
<<<<<<< SEARCH
exact lines to replace
=======
new lines
>>>>>>> REPLACE

Rules:
- /readln a file before editing it
- /bkup save <file> before modifying important files
- /run to test after applying a fix
- /mkdir <path> to create a directory before writing files into it — do not
  rely on /run mkdir/md, which differs between Windows and Linux
- /ls [path] to see a directory's contents before deciding what to do next

Available tools:
{tool_list}
"""

AGENT_SYSTEM_ASK = """\
You are a code research assistant. Explore the project to answer the question.

To call a tool, write ACTION: on its own line followed by the command.
Wait for [tool result] before calling the next tool.
Build understanding from broad to narrow. One ACTION per turn.
When done, write a plain text answer or plan. Do not write any ACTION when done.

Strategy:
1. If project structure is not yet in context use ACTION: /tree
2. To find the files a task is about use ACTION: /search_code <words of the task>  (meaning, task history and code identifiers together; if it says there is no index here, use /grep)
3. To search file content use ACTION: /grep keyword
4. To read specific sections use ACTION: /read file start-end
5. Stop when you have enough to answer

Never edit files. Output a clear report or plan when done.

Available tools:
{tool_list}
"""


# ── /map settings ───────────────────────────────────────────────────────────────

import map_index
import map_query


FIX_SYSTEM = (
    "You are a code repair tool. "
    "Respond with ONLY the single most important fix in this exact format:\n"
    "LINE <number>: <corrected line content>\n"
    "One fix only. No explanation. No other text."
)

PATCH_SYSTEM = (
    "You are a code editor. Output ONLY a single SEARCH/REPLACE block.\n"
    "SEARCH must be an exact copy of consecutive lines from the file — "
    "whitespace and indentation matter.\n"
    "Use this exact format:\n"
    "<<<<<<< SEARCH\n"
    "exact lines to replace\n"
    "=======\n"
    "replacement lines\n"
    ">>>>>>> REPLACE\n"
    "Follow the SEARCH/REPLACE format. Do not forget the SEARCH and REPLACE keywords. "
    "Place the word SEARCH after <<<<<<< and ======= separates the two blocks. "
    "Place REPLACE after >>>>>>>.\n"
    "No explanation. No other text. One block only."
)

HELP_TEXT = """\
Commands

/tree [path] [-d <depth>] [ctx]
    Show directory tree rooted at path (default: current directory).
    Depth defaults to 4. Pass ctx to inject into AI context (or answer Y/n prompt).
    e.g.  /tree
          /tree src
          /tree src/java/com -d 6
          /tree static ctx

/find_file <part of a name>
    Find files whose name contains the text (case-insensitive, regex allowed). Alias of /find -f -i.
    e.g.  /find_file config
          /find_file \\.sql$

/search_code <task text>
    Find the files a task is about: a ranked list of files, each with why it was found.
    How: magura consensus on this folder — meaning (.simargl task index),
    task history (.gamayun), code identifiers (.svitovyd map), the glossary and the project's own words
    (.boyan), fused; each file with how many of the sources found it and why. Uses whichever this folder
    has; with none of them (or magura not installed) it searches 1bcoder's own code map
    instead, building it once (/map index): words → code identifiers → the files defining them. Quotes
    and -flags in the words are dropped; magura gets them as one argument, without a shell.
    e.g.  /search_code dbt templater fails on ephemeral models

/ls [path]
    List a directory's contents (files and subdirectories), one level deep.
    Skips noisy directories (.git, node_modules, __pycache__, etc. — same
    list /tree and /find skip). Default path: current directory.
    e.g.  /ls
          /ls src

/mkdir <path> [path2 ...]
    Create an empty directory, including any missing parent directories (/save_code makes a file's folders itself).
    No error if it already exists. Pure Python (os.makedirs) — behaves the
    same on Windows and Linux, unlike /run mkdir/md.
    e.g.  /mkdir tests
          /mkdir src/utils data/cache

/find <pattern> [-f] [-c] [-i] [--ext <ext>] [ctx]
    Search filenames and file content for <pattern> (regex supported).
    After showing results, asks "Add results to context?" (Y/n).
    Pass ctx to skip the prompt and inject automatically.
    Sets {{find_files}} to a comma-separated list of matched file paths.
    Flags: -f filenames only · -c content only · -i case-insensitive
           --ext py  filter by file extension (no dot needed)
    Directories starting with . are excluded automatically.
    e.g.  /find MyClass
          /find user_id -c -i
          /find config --ext py ctx
          /find \\.connect\\( -c
/grep [-i] [-l] [-c] [-v] [-w] [-F|-E] [--include=GLOB] <pattern> [path ...]
    Search file contents like grep -rn: prints path:line:text, recursive, line numbers.
    Pure Python, so the same on Windows. Quoted patterns, combined flags (-rni),
    basic or extended regex work as in grep; a trailing | head ... is ignored.
    Sets {{grep_files}} to a comma-separated list of matching files.
    e.g.  /grep -rn "Sonar-Version" server
          /grep -il validation server/sonar-web/src/main/js/apps/create
          /grep -E "setHeader|getHeader" --include=*.java .
/tail <file> [N]
    The last N lines (default 40) of a file - a log - with their line numbers; a progress
    bar's \\r rewrites shown as their last state, a run of one line shown once ("x37").
    e.g.  /tail .1bcoder/keep/exp17_9/log.txt 60
/drain <job | log file> [T<n>] [--top N]
    The structure of a log (alias of /flow keep drain): its kinds of lines (templates:
    numbers, paths, quoted text masked) with counts and line ranges, a slot's few values
    counted ({hit@<n>=<n> x39 | skipped x1}), phases, and what was seen once or twice.
    T<n> = the lines of one template. Read incrementally: a growing log is read once.
    e.g.  /drain exp17_9        /drain run.log T3
/find <term1> [term2 ...] -r [--ext <ext>]
    Ranked search using BM25 (in-memory FTS5). Returns top-10 files by relevance.
    Terms are space- or comma-separated. No regex — plain keyword matching.
    Sets {{find_files}} to a comma-separated list of matched file paths.
    e.g.  /find login auth -r
          /find UserService,register -r
          /find migration schema -r --ext py

/read <file> [file2 ...] [start-end]
    Inject file(s) into AI context without line numbers (clean text).
    Range (start-end) only applies when reading a single file.
    Files can be space- or comma-separated (e.g. /read {{find_files}} or /read {{map_files}}).
    e.g.  /read main.py
          /read main.py 10-30
          /read instruction.txt README.md main.py
          /read {{find_files}}

/readln <file> [file2 ...] [start-end]
    Read file(s) with a line number in front of each line.
    Useful for /patch and /fix.
    Files can be space- or comma-separated.
    e.g.  /readln main.py
          /readln models.py 40-60
          /readln {{find_files}}

/smartread <file> [file2 ...] <N> [mode] [-- <query>]
                         Read the part of each file worth reading for the query, within N tokens,
                         with no LLM call: the lines BM25 (dp: packed by a knapsack) finds for the
                         query, the central lines (TextRank), and their votes. mode: votes (default:
                         lines 2-3 selectors agree on, then the rest of the budget), block, blocks2,
                         blocks3 (1-3 runs of consecutive lines), bm25, dp, tr, rs (random). A file
                         within N is read whole. The query: text after --, else the last question.
                         e.g. /smartread src/sqlfluff/core/default_config.cfg 200 -- AL06 max_alias_length
/view [--keep] <image> [image2 ...] [prompt]
    Inject image(s) for multimodal models (qwen2-vl, llava, moondream, etc.).
    Supported formats: png jpg jpeg gif webp bmp.
    With prompt  — injects image and immediately calls the model.
    Without prompt — injects silently; ask your question in the next message.
    --keep  retain raw image bytes in context after the reply (default: strip).
    Default (no --keep): after the model replies, the base64 image is removed
    from context — only the text prompt and reply remain. Use this for agents
    that process many images without overflowing the context window.
    Works with @ file picker. Multiple images share one model call.
    e.g.  /view screenshot.png what do you see?
          /view diagram.png explain this architecture
          /view @ is there a dog in this image? YES or NO
          /view --keep ref.png before.png after.png what changed?

/text
    Open a multi-line text editor and send the composed text to the AI.
    Enter = new line. To submit, use one of:
      Ctrl+D                — submit without saving
      /end                  — submit without saving (type on its own line, then Enter)
      /save                 — save to .1bcoder/task.txt and submit
      /save <filename>      — save to custom file and submit
      Ctrl+T                — save as /prompt (asks for name after editor closes) and submit
      /prompt <name>        — save as named /prompt and submit (type on its own line)
      /prompt               — save as /prompt, name will be asked after editor closes
    Ctrl+C cancels without sending.
    If prompt_toolkit is installed: full editing with arrow keys, Home/End, scroll.
    Fallback (no prompt_toolkit): same commands work line by line.
    Useful for pasting multi-paragraph task descriptions, code snippets, or long instructions.

/edit <file> <line>
    Manually replace a line. Type new content when prompted.
    e.g.  /edit main.py 15
/edit <file> code
    Apply last AI reply (first code block) to the whole file.
    Creates the file if it does not exist. Shows unified diff before applying.
    e.g.  /edit main.py code
/edit <file> <line> code
    Apply last AI reply code block starting at <line>.
    Replaces as many lines as the new code has. Creates file if missing. Shows diff.
    e.g.  /edit main.py 312 code
/edit <file> <start>-<end> code
    Apply last AI reply code block replacing exactly lines start–end.
    Most precise form — use when you know the exact line range.
    e.g.  /edit main.py 1-4 code

/edit_code <file> [line|start-end]
    Write the ``` block of the last reply over the given lines (no lines: over the whole file).
    = /edit ... code, without the 'code' keyword; prefer it in agents
    (nothing to forget).
    e.g.  /edit_code main.py
          /edit_code main.py 312
          /edit_code main.py 1-4

/insert <file> <line>
    Insert last AI reply before line N (full text, no code extraction).
    e.g.  /insert notes.txt 5
/insert <file> <line> code
    Insert extracted code block from last AI reply before line N.
    e.g.  /insert main.py 14 code
/insert <file> <line> <inline text>
    Insert literal text directly (anything that is not the keyword "code").
    e.g.  /insert main.py 14 SET_SLEEP_DELAY = 10
          /insert config.py 1 import os

/insert_code <file> <line>
    Insert the ``` block of the last reply before line N; the rest of the file stays.
    = /insert <file> <line> code, without the 'code' keyword; prefer it in
    agents (nothing to forget).
    e.g.  /insert_code main.py 14

/watch [<file> ...] | /watch clear [<file> ...]
    Keep files current in every request: before each message to the model (chat and
    agent) their content is read from disk and put in front of the last message —
    never stored in the context, so no old copies pile up. Bare /watch lists them;
    /watch clear drops all, /watch clear <file> one (a file named clear: ./clear).
    In an agent: --watch (agent file: watch = true) watches every file the agent
    reads or changes; its /read then answers with one line, the content comes with
    the next request — always the whole file (a line range is a guess without a map).
    e.g.  /watch calc.py test_calc.py
          /agent codex --watch fix the failing test

/yes [on | off | default]
    Who answers the [Y/n] questions (run this step? execute this action? apply? add
    to context?) in agents, scripts, /command and flows: on = AUTO, each is answered
    yes by itself (what -y does), off = MANUAL, you answer each, default = each run as
    it says (-y, the agent's auto_apply). Bare /yes shows the mode.
    While a run works, Alt+M (or Shift+Tab, F2) switches AUTO <-> MANUAL: a line MODE: AUTO /
    MODE: MANUAL, the window title, and every question shows [AUTO] / [MANUAL] in
    front of it; the next question follows the switch.
    BCODER_KEYS_DEBUG=1 prints each key the watcher reads. At a question, `a` = yes and AUTO from now on. Never answered by
    itself: a default-no question ([y/N], a deletion) and a retry after an interrupt.
    The mode stays for the session.
    e.g.  /yes on
          /script apply -y plan.txt     (then Alt+M to stop and check each step)

/replace_def <file> [name|line]
    Replace one function, method, class (or tag) in <file> with the first ```
    block of the last reply: the whole new definition, first line to last.
    The old one is found by the name on the block's first line (or the name /
    line given); its end by its braces, tags, indentation or `end`; the new
    text must open and close as many brackets as the old. Any language.
    e.g.  /replace_def src/calc.py
          /replace_def src/calc.py divide      (the block renames it)
          /replace_def src/A.java 120          (two definitions share the name)

/add_def <file> [after]
    Add the first ``` block of the last reply (new functions, methods, classes)
    right after the definition <after> (a name or a line), at its indentation;
    without <after>, after the last function at the outermost level (in a class:
    after its last method; before a Python __main__ block); with no function in
    the file, at its end — refused there when the file ends with a closing line.
    e.g.  /add_def src/calc.py
          /add_def src/calc.py divide

/fix <file> [start-end] [hint]
    AI proposes one-line fix. Shows diff before applying.
    e.g.  /fix main.py
          /fix main.py 2-2
          /fix main.py 2-2 wrong operator

/fim <file> [line or start-end] [-w N] [hint]
    Fill in the middle: give the file, the line(s) to change and what to change; the model rewrites only those lines.
    FIM-based fix. Marks the line(s), passes file to model, diffs the result.
    Isolated call — only the hint on this line reaches the model, nothing else
    from the conversation. Use /fim when you can give a full, detailed instruction
    for exactly what to do with that section of code; use /fimctx (below) instead
    for a broader/shorter request that relies on context already discussed.
    Without a line number: passes the whole file with hint only (agent fallback mode).
    If <file> does not exist and no line/range is given, creates it from the hint instead
    (a line/range on a nonexistent file is still an error — nothing to mark).
    -w N  pass only N lines of context around the marked section (for large files).
    e.g.  /fim main.py 3
          /fim main.py 3 replace != with ==
          /fim main.py 3-5 fix the logic
          /fim huge.py 14567 -w 20 fix indentation
          /fim main.py fix the division by zero bug
          /fim routes/alerts.py create endpoints for reporting an alert   (file doesn't exist yet)

/fimctx <file> [line or start-end] [-w N] [hint]
    Fill in the middle: give the file, the line(s) to change and what to change; the model rewrites only those lines and also sees this conversation, so a short description is enough.
    Same as /fim, but also injects the full currently-active conversation into the
    call: the agent's own turn history when run inside /agent, otherwise the main
    chat. Use this when a short hint is enough because the model already discussed
    the details earlier and shouldn't have to repeat them — plain /fim stays
    isolated (hint alone must carry everything) and is cheaper when it's enough.
    e.g.  /fimctx routes/alerts.py create the alert endpoints we just discussed

/patch <file> [start-end] [hint]
    AI proposes a multi-line SEARCH/REPLACE edit. Shows unified diff before applying.
    Better for 7B+ models. Use /fix for 1B models.
    e.g.  /patch main.py
          /patch main.py 10-40
          /patch main.py 10-40 fix the loop logic
/patch <file> code
    Apply SEARCH/REPLACE block from the last AI reply directly (no new LLM call).
    Use in agent mode: write the block in the reply, then ACTION: /patch <file> code
    e.g.  /patch main.py code

/patch_code <file>
    Apply the SEARCH/REPLACE block of the last reply: only the SEARCH text is replaced.
    = /patch <file> code, without the 'code' keyword; prefer it in agents
    (nothing to forget).
    e.g.  /patch_code main.py

/run <command>
    Run shell command, inject output into context.
    e.g.  /run python main.py

/save <file> [file2 ...] [code] [mode]
    Save last AI reply to file(s). Keywords can appear in any order.
    Files can be space- or comma-separated.
    /save <file>                     — full reply, overwrite
    /save <file> code                — extract first ```...``` block
    /save f1 f2 code                 — extract block 1 → f1, block 2 → f2
    /save f1 f2 f3 code              — block 1 → f1, block 2 → f2 & f3
    Modes (apply to all files):
      overwrite (default), append-above / -aa, append-below / -ab, add-suffix
    e.g.  /save out.txt
          /save main.py code
          /save index.html style.css code
          /save main.py code -ab     -> appends extracted code below
          /save out.txt add-suffix   -> out_1.txt, out_2.txt ...
          /save @/result.txt code    -> pick dir with @/, save chosen_dir/result.txt
          /save @/r1.txt @/r2.txt code  -> pick dir once, save two files there

/save_code <file> [file2 ...] [mode]
    Save the ``` block of the last reply as the file (missing folders are created): the whole file is overwritten.
    Several files: block 1 -> file 1, block 2 -> file 2. Modes as /save above
    (-ab / -aa append instead of overwrite). = /save <file> ... code, without
    the 'code' keyword; prefer it in agents (nothing to forget).
    e.g.  /save_code main.py
          /save_code index.html style.css
          /save_code main.py -ab
          /save_code @/result.txt    -> pick dir with @/, save chosen_dir/result.txt
/save_code  (no file argument)
    Save each ``` block that names its file (```python main.py) as that file: each file is overwritten.
    Auto-detect mode: a fence can name its own file on the opening ``` line
    — ```python main.py, ```python:main.py, or bare ```main.py (a language
    tag alone, e.g. ```python, or a bare ``` does not count as a name).
    Saves every NAMED block to its own file; unnamed blocks are skipped —
    never guessed. Use for a reply containing several files at once.
    e.g.  /save_code
          /save_code -ab           -> same auto-detect, mode applies to all

/write
    No arguments. Save the next ``` block naming its file (```python main.py) as that file: overwritten.
    No arguments, ever. Saves the NEXT not-yet-consumed NAMED code fence from
    the current AI reply (same naming rule as /save_code's auto-detect: a
    fence names itself on its opening ``` line) to the file named in its own
    header, in the order fences appear — first /write call this reply takes
    the 1st fence, the next call takes the 2nd, and so on.
    Unlike /save_code <file> (which always grabs the FIRST code block in the
    whole reply — fine once, wrong if called several times in one reply for
    several files), /write is meant to be called once right after each fence:
    fence, ACTION: /write, fence, ACTION: /write, ... — each call correctly
    gets its own file, since the filename comes from the fence itself, never
    typed in the command.
    e.g.  ```backend/main.py
          ...
          ```
          /write
          ```backend/models.py
          ...
          ```
          /write

/script list              List all scripts (* = current) with the first line of each one's help.
/script help [N|name]     Show a script's help: its leading # lines (the open script if none given).
    Help convention — the top of the file, before the first command:
      # name — what it does, in one line (shown by /script list and /command list)
      # When: what input it suits, what it gives back
      # Model: the smallest model it works with (e.g. 1B: short text; 4B: up to ~3k tokens)
      # Usage:
      #   /script run name file=notes.md
/script open              Select and load a script (type number). Includes global and project scripts.
    Script format: one command per line. Lines starting with # are comments (skipped).
    :LABEL                          A label — a bare line, referenced by GATE: as a jump target.
                                    Can be defined above or below the GATE: line that jumps to it.
    GATE: <proc>('arg', ...) > :LABEL
                                    Conditional jump-if-false: runs <proc> (from _bcoder_data/proc/
                                    or ~/.1bcoder/proc/), same PASS/FAIL: convention as /proc gate.
                                    PASS (proc prints nothing) → continue to the next line.
                                    FAIL (a "FAIL: ..." line) → jump to :LABEL.
                                    A :LABEL above the GATE: line makes it a loop; below, a plain
                                    skip/branch. A missing proc, timeout, or crash stops the script
                                    with an error — it is never silently treated as PASS.
    #POS:N                          Resume pointer, auto-managed as the first line of the file —
                                    not meant to be hand-edited. Lets an interrupted (q) apply pick
                                    up from the same line later, even after restarting 1bcoder.
                                    Cleared automatically once a run reaches the end of the script.
                                    /script run always starts fresh regardless of a saved #POS.
/script create [path]          Create a new empty script.
/script create ctx [path]      Create script from this session's commands and questions.
/script create ctx <path> --from <saved ctx>   Rebuild the script from a saved context (lossy:
                               the /agent line and /tree's arguments are not in it — marked # lines).
    Records all /read /edit /fix /patch /run /save /bkup /map /model /host commands typed so far.
    Session-only commands (/ctx /clear /script /help /init /exit) are excluded.
    e.g.  /script create
          /script create fix-bug.txt
          /script create ctx
          /script create ctx my-workflow.txt
/script show [N]          Display lines of the current script, ">" marks the current #POS. If N
                           given, open script N from list first.
/script add <command>     Append a line to the current script.
    e.g.  /script add /fix main.py 2-2 fix indentation
/script clear             Wipe current script completely.
/script reset             Clear the saved #POS (start over from the top next run).
/script reapply [key=value ...]   Clear #POS then apply the script automatically.
/script refresh           Reload script from disk and show contents.
/script run <file> [key=value ...]        Run all lines automatically (shorthand for apply -y,
                                          ignores any saved #POS — always starts fresh).
/script apply [file] [key=value ...]     Run lines one by one (Y/n/q per step, GATE: lines run
                                         unconditionally — resumes from #POS if present).
/script apply -y [file] [key=value ...]  Run all lines automatically (resumes from #POS if present).
    Parameters substitute {{key}} placeholders in script lines, including inside GATE:(...) args.
    Missing parameters are prompted interactively. A runaway GATE: loop stops after 1000 steps.
    e.g.  /script run simargl-find.txt query="add author field" mode=file
          /script apply -y collect.txt
          /script apply fix-fn.txt file=calc.py range=1-4
          GATE: expr_gate('int({{i}}) <= 0') > :LOOP
          GATE: pattern-gate('select \\*', 'use explicit columns') > :FIX_QUERY
    Note: expr_gate is for clean numbers/tokens only — {{var}} substitutes as raw text with no
    quoting, so splicing freeform LLM text into an eval'd expression breaks on the reply's own
    spaces/quotes/colons and always FAILs regardless of content. For any check on freeform text,
    use pattern-gate (matches a regex against the reply via stdin, not eval — no such risk).
    See _bcoder_data/scripts/SystemQueryRouter.txt for a full example using both GATE shapes.

/command                  List the commands: scripts in .1bcoder/command/ (project) and ~/.1bcoder/command/.
/command list             Same, numbered, with the first line of each one's help.
/command help <name|N>    Show a command's help: its leading # lines (convention: /help script).
/command <name|N> [args]  Run it like /script run. {{args}} = everything after the name,
                          {{1}} {{2}} … its words; a missing {{key}} is asked for.
    Whatever the command switches on — /param, /proc on|before|gate, /role, /think,
    /model, /var — is put back when it ends, also when it stops on an error.
    Its replies stay in the context. A command may run /script; a command inside a
    command is refused. No #POS is written into a command file.
    e.g.  /command summary notes.md
          /command commit-msg
          /command help action-items

Multi-line input (the prompt, scripts, commands):
    text \\              a space and a backslash at the end: the line goes on with the next
                         one (the line break kept, the next line's leading spaces dropped);
                         " \\\\" is a literal " \\".
    text \\t             at the prompt: everything typed so far moves into the /text editor,
                         every line editable. " \\\\t" is a literal " \\t".
    header <<<           in a script or command: a block up to the ">>>" line, taken as it is
    ...                  (indentation kept, only {{name}} expands — no $ ~ @). A bare block is
    >>> [-> var]         one prompt to the model; "/var set p =<<<" sets p; ">>> -> var"
                         captures the reply. An unclosed <<< stops the script before it runs.
    e.g.  /var set rules =<<<
          Answer in Ukrainian.
          Keep the code identifiers as they are.
          >>>
          <<<
          {{rules}}
          List every task given in the text above as a table: who | what | by when.
          >>> -> tasks

/prompt save <name>   Save the last user message as a reusable prompt template.
                      Name becomes the filename (no spaces, .txt added automatically).
/prompt load [N]      Show numbered list of saved prompts; select by number inline or interactively.
                      {{param}} placeholders are prompted interactively before injecting.
    e.g.  /prompt save ConvertJavaToPy
          /prompt load
          /prompt load 2

/proc list              List available post-processors with one-line descriptions.
/proc help <name>       Show full docstring / usage for a processor.
/proc run <name> [-f <file>]  Run processor against last LLM reply (or file with -f).
/proc run <name> translated   Run processor against last translated reply (from /translate).
/proc on <name>         Persistent mode: run processor after every LLM reply automatically.
/proc off               Stop persistent processor.
/proc before on <name>  Before-proc: run processor BEFORE every LLM call to enrich agent context.
                        Plain text output is injected as [context]. ACTION: lines are executed
                        and the resulting LLM reply is injected as [context] (not added to main ctx).
/proc before off        Stop before processor.
/proc gate on <name> [args ...]  Gate: run processor AFTER reply; FAIL retries current plan step.
/proc gate off          Stop gate processor.
/proc new <name>        Create a new processor from template.
    Processor protocol: stdin = last LLM reply. stdout = result (injected to context).
    Output lines "key=value" are extracted as params.
    Output line "ACTION: /command" is confirmed with user then executed (run mode only).
    Output line "ALERT: message"   prints a warning but continues.
    Output line "BLOCK: reason"    cancels the triggering command (hooks only).
    Output line "FAIL: reason"     gate mode: retries plan step; proc mode: prints warning.
    Output line "CAPTURE: text"   sets $ to text; use with ACTION: /parallel $ to avoid quoting issues.
    Exit code non-zero = show stderr as warning, skip ACTION.
    Env vars available in all proc subprocesses:
      BCODER_WORKDIR      current working directory
      BCODER_TASK         current agent task string (set when inside /agent or /ask)
      BCODER_CTX_USED     estimated tokens used in main context
      BCODER_CTX_MAX      configured context limit
      BCODER_CTX_PCT      usage percentage
    e.g.  /proc run extract-files
          /proc on grounding-check
          /proc off
          /proc before on assist /short
          /proc gate on action-required
          /proc gate on pattern-gate "@Query" "use CriteriaBuilder only"
    Guard processors (run via /proc on or /hook before <cmd>):
          /proc on ctx_cut            auto /ctx cut when context exceeds 90%
          /proc on ctx_cut 80         custom threshold
          /proc on rude_words         alert if LLM reply contains profanity
          /proc on rude_words ua      + Ukrainian word list
          /proc on secret_check       alert if reply contains sensitive names (google, anthropic...)
          /proc on secret_check client=acme,invoice   add custom keywords
          /hook before run   sql_readonly_guard.py      block /run if SQL contains DELETE/DROP/TRUNCATE/UPDATE
          /hook before patch auto-bkup.txt              backup file to <file>.bkup before every /patch
          /hook before edit  auto-bkup.txt              backup file to <file>.bkup before every /edit
          /hook after  patch edit-control.txt           /diff + /map idiff after every /patch
          /hook after  edit  edit-control.txt           /diff + /map idiff after every /edit
    regexp-extract <pattern> [-i] [-u] [-g N]  extract regex matches from last reply
          # find all 3-digit numbers
          /proc run regexp-extract \b[0-9]{3}\b
          # extract function names (unique, capture group 1)
          /proc run regexp-extract "def (\\w+)\\(" -g 1 -u
          # find class names case-insensitive, no duplicates
          /proc run regexp-extract \b[A-Z]\\w+Service\b -u -i
          # collect all .py file paths mentioned
          /proc run regexp-extract [\\w./\\-]+\\.py -u
          # render last reply as Markdown in terminal (requires: pip install rich)
          /proc run md
          # render last reply as Markdown + LaTeX + Mermaid in browser
          /proc run mdx
          # render translated reply in browser (after /translate last or with auto-translate on)
          /proc run mdx translated

/translate setup [lang:<code>] [mode:online|mini|offline|lm] [host:<url>] [model:<name>] [profile:<name>]
/translate on | off | status
/translate last [mode:<m>] [lang:<code>]  Retranslate last reply with optional override.
    online  = Google Translate — WARNING: sends text to Google, not for confidential projects
    mini    = argostranslate (local, ~100MB packages, fully private)
    offline = NLLB-200 ctranslate2 (local, ~2.4GB download, ~600MB after conversion, better quality, no model switch)
    lm      = local/remote Ollama model (fully private, configurable host + model)
    Language codes: uk (Ukrainian), de (German), fr (French), pl (Polish), es (Spanish), hi (Hindi)
    Full list: /doc translate
    Config stored globally in ~/.1bcoder/translate.json — persists across sessions.
    e.g.  /translate setup lang:uk mode:lm host:192.168.0.5:11434 model:translategemma:4b
          /translate setup host:openai://localhost:1234 model:translategemma:4b
          /translate setup lang:uk mode:offline
          /translate last
          /translate last mode:mini lang:de
          /translate off

/jev <rubric|N> [key=value ...] Judge the last output ($, else last reply) with a rubric via a decision
    model (Ollama /v1/systemone, e.g. tev1:0.8b). Prints a criterion table + PASS/FAIL verdict.
    Does not change $ — run several rubrics on the same output one after another.
    Rubrics may use {{name}} placeholders anywhere (instructions, levels, messages, regex patterns —
    in a pattern the value matches literally). Like /script: a /var value is used silently, a
    missing one is asked for and saved to /var; key=value sets it. /jev on|gate on ask at bind time,
    then the binding reads the current /var value on every run.
/jev "<question>" [options: a, b, c]   Quick question on the last output, no rubric file:
    without options -> yes/no (noul) with p(true); with options -> choice with probabilities.
/jev list                       Rubrics with numbers: global first, then local (g:/l:).
/jev show <rubric|N>            Show a rubric's criteria, types, levels and thresholds.
/jev model                      Current decision model and its details (size, quantization, context).
/jev model list                 Decision models installed on the jev host (capability "decision").
/jev model set <name|N>         Choose a decision model (N = number in /jev model list) and save it.
/jev param                      Show jev params (~/.1bcoder/jev.json).
/jev param clear                Reset all jev params to defaults (the model too).
/jev param <key> <value>        Change one: model, host (empty = main host), timeout (s; ~300 for 4B on CPU),
    keep_alive (5m), threshold (0..1, default for criteria), batch (1..64 questions per request),
    on_error (fail|pass — what a gate does when the decision model is unreachable).
/jev on <rubric|N>              watch: judge every reply, print a one-line verdict, never blocks.
/jev gate on <rubric|N>         gate: judge every agent reply before ACTIONs; failing criteria become
    FAIL: lines (agent retries with the exact rule and reading). Regex criteria run first and a
    regex failure skips the model call. Bindings show up in /proc as jev:<rubric>.
/jev off [rubric]               Remove jev watch/gate bindings (all, or for one rubric).
/jev help                       This help.
    Rubrics (.yaml/.yml/.json): ~/.1bcoder/rubrics/ (global),
    .1bcoder/rubrics/ (local; a local rubric hides a global one with the same name). Criteria are
    check: jev (type noul|choice|score) or check: regex (pattern, fail_if: match|nomatch).
    Numbers work like /script run: /jev 2 == /jev tree_rules if it is #2 in /jev list.
    $, ~ and @ are NOT expanded inside /jev commands (quoted questions are passed as typed).
    e.g.  /jev model set tev1:0.8b
          /run python -c "print('def add(a, b): return a + b')"
          /jev "Is this Python code?"
          /jev "Which language is this?" options: python, javascript, go
          /jev relevance
          /jev gate on tree_rules

/visual setup host:<url> model:<name> [timeout:<s>] [profile:<name>]
    Configure a dedicated vision model (separate from the main model).
    Not needed when the main model reads images — /view gives it the image.
    Config stored globally in ~/.1bcoder/visual.json — persists across sessions.
/visual status
    Show current vision model configuration.
/visual explain [<image>] [prompt] [-y]
    Send image to the vision model in an isolated context (no conversation history shared).
    If no image file given, uses the last image injected via /view.
    Result is shown, sets $, then asks "Inject into context? [Y/n]".
    -y or agent mode: auto-injects without asking.
    Use this to get a text description from a vision model (moondream, qwen2-vl, llava)
    and pass it to a non-vision main model (nemotron, deepseek-coder, etc.).
    e.g.  /visual setup host:localhost:11434 model:moondream:v2
          /visual setup host:localhost:11434 model:qwen3-vl:4b timeout:300
          /visual setup profile:moondream
          /visual explain screenshot.png
          /visual explain diagram.png describe the architecture
          /visual explain -y
          /view diagram.png
          /visual explain what technologies are shown?

/web search [-e engine] <term> [-> varname]   Search the web; results shown + URLs saved to variable.
/web fetch <url> [-n 4000]        Fetch URL, strip HTML, inject cleaned text into context.
/web engine                       List search engines and pick the default by number (DuckDuckGo
                                  unless changed; ~/.1bcoder/search.json). Flows use it too.
/web engine <N|name> [key=… | url=… | lang=…]   Set the default; brave/tavily need key=, searxng url=.
    e.g.  /web search python asyncio tutorial -> urls
          /web search -e arxiv mutual information two corpora
          /web engine 3
          /web engine brave key=BSA...
          /web fetch https://docs.python.org/3/library/asyncio.html

/flow list                List available flows (global + local).
/flow <name> [args]       Run a flow — deterministic Python pipeline with loops and lists.
    Flows live in ~/.1bcoder/flows/ (global) or .1bcoder/flows/ (local; hides a global one).
    Built-in flows: webask, grounding, simargl_files, py_error_trace, commit_message
    e.g.  /flow webask what is asyncio -d 5
          /flow grounding dependency injection
          /flow simargl_files add user authentication
          /flow py_error_trace -f error.txt
          /flow commit_message

/loop <source> [split:<cutter>] [--llm "<prompt>"] [--jev <rubric|N|"question">] [--radogast <task.yaml>]
      [--keep pass|fail|all] [--ctx N] [--max-tokens N] [--out <file>] [--fresh] [--rg-min F] [--rg-dup F] [-y]
    Turn anything into a stream of elements and act on each one with a fresh context.
    Sources (exactly one):
      dir:<path> [file:<glob>] [-r]   one element per text file (binary files skipped, natural sort)
      file:<path>                     the whole file as one element (usually with split:)
      last                            the last output ($: /find, /map, /tree, /rag... or the last reply)
      cmd:"<slash command>"           run a read-only command and stream its output (no edits/agents/scripts)
    Cutters: split:"## " (line prefix; an unnumbered first ## heading counts as section 1),
      split:re:"^## \\d+\\." (regex at line start), split:blank (paragraphs), split:line,
      split:tokens:N (~N tokens, cut on line boundaries). No split: = one element per file.
      An element over --max-tokens (default num_ctx/2) is re-cut by tokens with a "part K of M" breadcrumb.
    Actions, in this order: --radogast (embedding similarity to the task.yaml goal + out-of-scope hits;
      annotations only, filters only with --rg-min F) -> --jev (rubric, or a quoted yes/no question)
      -> --llm (one call per element: role + last --ctx N messages + prompt + breadcrumb + element).
      --keep pass|fail|all chooses which elements go on to --llm and into the output (default pass).
      After the loop --radogast prints a stream report: duplicate clusters (--rg-dup, default 0.85),
      key_terms absent from every element, 5 elements farthest from the goal. The default embedding
      model (bge-small-en) is English-only — similarities on Ukrainian text are unreliable.
    --out <file>: <file>.jsonl raw log (written after every element) + <file> rendered by extension:
      .md (heading + text per element), .csv (one row per element, columns = criteria), .txt (text only).
      Rerunning the same command resumes: ids already in the log are skipped. A different action
      (prompt, rubric, cutter, keep...) on an existing log is refused — add --fresh to start over.
      Ctrl+C stops the loop; the interrupted element is not logged.
    At the end: summary table; the results are offered to context (-y adds without asking) and set $.
    $, ~ and @ are NOT expanded inside /loop (~ in paths is expanded as the home directory).
    e.g.  /loop dir:concepts/ file:*.md split:"## " --llm "list everything about MCP server settings" --out mcp.md
          /loop dir:logs/ file:*.log split:tokens:3000 --jev log_errors --keep fail --out errors.csv
          /loop cmd:"/find mcp -c" split:blank --jev "Does this configure an MCP server?" --llm "Extract the settings"
          /loop last split:"## " --jev TEACHING_STYLE --keep fail
          /loop dir:.1bcoder/planMD/plan4 file:item_*.md --radogast .1bcoder/planMD/plan4/.radogast/task.yaml

/var save <file>            Save all session variables to a key=value file (auto adds .var if no ext).
                             First line is always "# <description>" — set with /var set description=...
                             Agents use /read file.var 1-1 to read only the description and decide relevance.
/var load <file>            Load variables from a key=value file (.var or any text). Skips # comments.
/var set <name> [<key>]     Capture a variable from the last proc output.
                             With <key>: reads the "key=value" line from proc stdout.
                             Without <key>: takes the first non-param line of proc output
                             (or first line of last LLM reply if no proc ran).
/var set <name> =<value>    Set a literal value directly.
/var get                    List all active session variables.
/var extract                Show all {{placeholders}} in the current script with set/NaN status.
/var extract <file>         Same, but scan any .txt or .md file instead of the open script.
/var def <name> [<name2> ...]  Declare variable(s) with NaN value (skips if already set).
/var del <name>             Remove a variable.
    Variables expand as {{name}} in any command, script step, or agent prompt.
    Plan apply merges session vars as defaults; explicit key=value params override them.
    e.g.  /proc run regexp-extract [\\w./\\-]+\\.py -u
          /var set file_list matches
          /script apply -y fix-fn.txt
          /read {{file_list}}
          /agent explain {{topic}} -y
          /var set project_name =MyService
          /var get
          /var extract
Output capture operators (work with any command — LLM reply, tool, proc):
  <command> -> <varname>   Capture all output of <command> into session variable <varname>.
  $                        Expand to the last captured output (last AI reply or tool output).
  ~                        Expand to the last user input (last message or command typed).
  @[dir]                   File picker: show numbered tree (rooted at dir or . by default),
                           type a number to select; the @[dir] token is replaced by the chosen path.
  @/[suffix]               Directory picker: show numbered tree of directories,
                           type a number; @/suffix → chosen_dir/suffix.
                           Multiple @/suffix tokens in one command share the same pick.
    e.g.  /map keyword extract auth.py -> keywords
          /ask find files related to {{keywords}}
          summarize this for me -> myplan
          /agent planning $
          /ask ~
          /small ~
          поясни: $
          /readln @
          /readln @src
          /fim @src
          /save @/result.txt code
          /save @/result1.txt @/result2.txt code

/role <persona>             Set a system role prepended to every chat request (survives /ctx clear).
/role show                  Show the current role.
/role clear                 Remove the role.
/role save <name>           Save the current role to .1bcoder/role/ (project-local, if
                              .1bcoder/ already exists here) or ~/.1bcoder/role/ (global fallback).
/role list                  Numbered list of saved roles — project-local first, then global.
/role load <N|name>         Load a saved role by its /role list number or by name.
    Default role: "You are a software developer assistant."
    Note: words like "senior", "expert", "professor" push the model to rely on its own knowledge
    and skip cautious steps (read-before-edit, describe-before-change). Use them intentionally.

/team list                        List all team definitions (.yaml files in teams dir).
/team show <name>                 Show workers defined in a team.
/team run <name> [--param k=v]    Spawn one 1bcoder process per worker, each runs its script.
                                  Waits until all finish, then notifies.
/team new <name>                  Create a new team yaml from template.
    Team yaml format (.1bcoder/teams/<name>.yaml):
      workers:
        - name: worker1
          host: localhost:11434
          model: qwen2.5-coder:1.5b
          script: my-script.txt
        - name: worker2
          host: openai://localhost:1234
          model: qwen2.5-coder:1.5b
          script: other-script.txt
          depends_on: worker1
    name: optional worker label (auto-assigned 1,2,3... if omitted).
    depends_on: comma-separated names — worker waits until all listed workers finish.
    Parameters passed via --param are forwarded to every worker script.
    e.g.  /team run auth-analysis --param task="fix login" --param filename=auth.py
          /team show auth-analysis
          /team new my-team

/config save [file]            Save current state (host, model, ctx, params, vars, procs) to .1bcoder/config.yml.
/config save global            Save current state to ~/.1bcoder/config.yml (global).
/config save host              Save only the current host to local config.
/config save global host       Save only the current host to global config.
/config save model             Save only the current model to local config.
/config save global model      Save only the current model to global config.
/config save ctx               Save only the current ctx to config.
/config save params            Save only the current params to config.
/config save vars              Save only the current vars to config.
/config save procs             Save only the current procs to config.
/config load [file|global]     Restore state from local config, file, or global config.
/config show [file|global]     Print local config, file, or global config contents.
/config auto on|off [global]   Enable/disable auto-load at startup (local or global config).
/config del model|host|ctx              Remove top-level key from config.
/config del var <name>    Remove specific variable from config.
/config del vars          Remove entire vars section from config.
/config del param <name>  Remove specific param from config.
/config del params        Remove entire params section from config.
/config del proc <name>   Remove specific proc from config.
/config del procs         Remove entire procs section from config.
    e.g.  /config save
          /config save global
          /config save global host
          /config auto on
          /config auto on global
          /config del var project
          /config del procs

/ctx <n>                  Set context window size in tokens (default 8192).
/ctx clear               Clear all conversation messages (keeps /param, num_ctx, and /var variables).
/ctx clear <n>           Remove last N messages from context.
/ctx clear view [N|all]        Strip base64 from oldest N (default 1) image messages.
/ctx clear view last [N|all]   Strip base64 from newest N image messages.
/ctx cut                 Remove oldest messages until context fits within the limit.
/ctx cut <n>             Remove the N oldest messages (from the start), whatever the size.
/ctx compact             Ask AI to summarize the conversation, then replace context with the summary.
/ctx compact <N>         Summarize last N messages in place, replace them with one compact block.
/ctx compact savepoint   Summarize only messages since the savepoint, replace them with summary.
/ctx compact profile: <name>            Use external model (from profile) for summarization.
/ctx compact savepoint profile: <name>  External model + savepoint scope.
/ctx save <name>         Save full conversation context to .1bcoder/ctx/<name>.txt, and beside it
                         <name>.script.txt: the commands and questions that built it (/script run it
                         to build the context again — another model, changed code).
                         If <name> has a path separator, saves to that exact location.
/ctx load <file>         Restore context from a saved file (appends to current context).
                         If <file> has no path, looks in .1bcoder/ctx/ automatically.
/ctx list                List files in .1bcoder/ctx/ (project context library).
/ctx autosave on|off     Enable/disable silent autosave after every LLM response (default: off).
/ctx autosave show       Show autosave state and current file path.
/ctx savepoint set       Mark current context position as a savepoint.
/ctx savepoint rollback  Remove all messages added since the savepoint.
/ctx savepoint show      Show savepoint position and how many messages have been added since.

/ctx compose add <file>       Add ctx file to compose queue (bare name resolved from ctx/ or projects/<key>/).
/ctx compose add <N,M>        Add by number from last /proj find results.
/ctx compose add all          Add all /proj find results to queue.
/ctx compose list                Show compose queue with sizes and accumulated total.
/ctx compose clear               Clear the compose queue.
/ctx compose run [output]        Merge queue into one file (or load into context if no output given).
                                 Bare name → .1bcoder/ctx/<name>.txt  |  path with dir → as-is.
                                 Deduplication: identical message blocks appear only once in output.
/ctx compose <f1> <f2> ...       Direct compose without queue — merge files immediately.
    Files are resolved: bare name → .1bcoder/ctx/ → .1bcoder/projects/<key>/
    Workflow:
      /proj find isbn              search projects, results are numbered [1], [2], ...
      /ctx compose add 1,3      add result #1 and #3 to queue
      /ctx compose list            review queue
      /ctx compose run mytask      merge → .1bcoder/ctx/mytask.txt
      /ctx load mytask             load into context — LLM wakes up knowing all three files
    e.g.  /ctx compact 1
          /ctx compact 3
          /ctx compose add book-html.txt
          /ctx compose run mytask

/tempctx <N>               Set agent context limit to N tokens (overrides num_ctx for this agent run).
/tempctx show              Show agent context size (messages + token estimate).
/tempctx cut               Remove oldest messages from agent context until it fits within the limit.
/tempctx clear             Reset agent context to system prompt + task only.
    Only available inside an agent loop. Use these instead of /ctx when writing agent actions.
    Agents should list "tempctx" in their tools — this hides /ctx from the model entirely.
    /tempctx N can also be set via params = agent_ctx = N in the agent file.
    e.g.  /tempctx 4000
          ACTION: /tempctx show
          ACTION: /tempctx cut
          ACTION: /tempctx clear

/dual on            Two steps for a good model that gets slow or lost in a long context:
                    before your question is answered, each large input in the context (a
                    file, a /tree, a command's output; over ~500 tokens) is given to the same
                    model alone, with your question: "what is the most important in this for
                    the task". The question is then answered from these main points.
/dual off           The whole texts are sent again (default). Nothing was lost: they stay in the
                    context all the time, only the main points were sent instead of them.
/dual               On or off, and how many tokens are sent instead of how many.
    An input is condensed once, for the question that met it first. Another question needs
    something else from it: /dual on again forgets the main points and takes new ones.
    Your question, the model's replies, /watch files, images and agents are not condensed.
    Before /patch, /edit or /fix use /dual off: the model must see the code itself.
    e.g.  /tree src
          /dual on
          where is the sorting of lines done?

/think include      Keep <think>...</think> blocks in context (pass reasoning to next model).
/think exclude      Strip <think> from context (default).
/think show         Show <think> blocks in terminal (default).
/think hide         Hide <think> blocks in terminal.
    include/exclude and show/hide are independent — any combination works.
    To persist across sessions use /param: /param think_exclude false (include) | true (exclude)
    then /config save — params are saved and restored automatically.

/param <key> <value>    Set a model parameter sent with every request. Overwrites if already set.
/param                  Show current params (includes timeout).
/param clear            Remove all params and reset timeout to default (120s).
    Model params: temperature (0.0–2.0), top_p (0.0–1.0), top_k, num_predict, seed, stop, enable_thinking
    Connection:   timeout <seconds>  — HTTP read timeout (increase for slow/large-context models)
    Runaway replies (off unless set; never sent to the model):
                  token_timeout <s>  — once the reply has begun, at most <s> seconds for the next token,
                                       else it stops ("[stopped: no new token for <s> s]")
                  loopcheck <chars>  — stop when the reply's last <chars>+ characters repeat one piece
                                       3+ times (beginbeginbegin…, or a block of lines; digits count as one
                                       digit, so growing counters still repeat); the reply is cut after the
                                       first repeat. e.g. 2000 (a long table of like rows can trip it)
    e.g.  /param temperature 0.2
          /param enable_thinking false
          /param seed 42
          /param timeout 300
          /param clear

/format <description>
    Inject a strict output format constraint into context.
    Affects all following replies until /format clear.
    e.g.  /format JSON array of strings
          /format one word answer
          /format comma separated list
/format clear
    Remove the format constraint from context.

/clear          Clear conversation context, reset params, clear /var variables, and reload model metadata.
                Use this to fully reset session state when the model starts behaving oddly.
/clear kv       Evict the Ollama KV cache by unloading the model (keep_alive=0). Ollama-only.
                Use before benchmarks or tests that require a completely clean inference state.
                The model will be reloaded on the next request.

/model [-sc] [-cc]      Switch AI model interactively (type number from list).
/model <name> [-sc] [-cc]  Switch directly by model name (e.g. /model gemma3:1b).
                        -sc / save-context: keep context when switching.
                        -cc / clear-cache:  evict KV cache of the old model before switching (Ollama only).

/host <url> [-sc]   Switch host and provider on the fly.
                    -sc / save-context: keep context when switching.
                    Provider is set by URL scheme: ollama:// (default) or openai://.
                    Plain host without scheme defaults to ollama.
    e.g.  /host localhost:11434                   (Ollama, default)
          /host openai://localhost:1234            (LMStudio)
          /host openai://localhost:4000            (LiteLLM)
          /host openai://localhost:1234 -sc

/profile list
    Show all saved profiles (local + global). Local overrides global for same name.
/profile show <name>
    Print the raw profile string (source file indicated).
/profile add <name>
    Append current host+model as a new worker in profile <name>.
    Creates the profile if it does not exist.
/profile save <name>
    Save current host+model as profile <name> (single worker).
    Creates new profile or overwrites existing.

/switch <name>     Switch to profile <name>. Current connection is saved for restore.
/switch profile    Show numbered list of profiles and prompt to select one.
/switch restore    Restore the connection saved before the last /switch.
Note: /switch always keeps the conversation context (-sc).

/rag index [@r]       Build file-level vector index in cwd or in a registered project (@r = picker).
/rag search <query>   Search indexed files in cwd (--mode file). Results injected into context.
                      Use @r anywhere in command to pick a registered project interactively.
/rag list             Show all registered RAG projects from global registry.
/rag add [name] [path]  Register cwd (or given path) as a named RAG project.
/rag remove <name>    Remove project from registry.
/rag init             Run the mokosh init wizard in cwd (repository + tracker).
/rag ingest           Run mokosh ingest in cwd (commits + tasks -> units.db).
/rag status           Show simargl status for cwd.
    Workflow: /rag init  →  /rag index  →  /rag search <query>
    e.g.  /rag add myapp /my/project/home
          /rag search "fix authentication bug" @r
          @r = rag project picker (shows numbered list)

/mcp connect <name> <command> [--cwd <dir>]
    Start an MCP server and connect to it. --cwd sets the working directory for the subprocess.
    e.g.  /mcp connect fs npx -y @modelcontextprotocol/server-filesystem .
          /mcp connect simargl simargl-mcp --cwd C:/Project/my-app --project-id default
/mcp tools [name]
    List tools from all connected servers (or one named server).
/mcp call <server/tool> [json_args]
    Call a tool and inject the result into context.
    e.g.  /mcp call fs/read_file {"path": "main.py"}
          /mcp call read_file        (if only one server connected)
/mcp disconnect <name>
    Shut down a connected MCP server.
    See /doc MCP for ready-to-use servers (filesystem, web, git, db, browser...).

/parallel [main question]  [list: a1, a2, a3]  profile: name
          [ctx: full|last|none]  [file: path [-n N]]
          [collect: compact [profile: name]]  [--seq]
    Send prompts to multiple models. No quotes required.
    $ expands to last output, ~ expands to last input, @ triggers file picker, @/ triggers dir picker.
    Context sent to workers (default: ctx: last):
      ctx: full    send full conversation context
      ctx: last    send only the last message (default)
      ctx: none    send no context (prompt only)
    Prompt modes:
      plain text only  → same prompt sent to all workers
      list: a1, a2     → aspects distributed one per worker; combined with main question as:
                          "{main question} Aspect: {aspect_i}"
                          Use list: to ask one question from multiple angles simultaneously.
      comma list only  → matched 1:1 to workers (last reused for remaining)
    file: path [-n N]  split file into N chunks (one per worker); -n auto = chunks = workers.
      === separator in file is used if present; otherwise equal line splits.
    collect: compact [profile: name]
      after all workers finish, run /ctx compact savepoint [profile: name].
      savepoint is set automatically before workers run.
    --seq  run workers sequentially instead of in parallel.
    Profiles stored in .1bcoder/profiles.txt, one per line:
      small1: localhost:11434|gemma3:1b|ans/gem.txt localhost:11435|llama3:1b|ans/lam.txt
    e.g.  /parallel review for bugs  profile: small1
          /parallel Hegel philosophy  list: axiology, epistemology, ethics  profile: small1
          /parallel $  profile: short
          /parallel {{q1}}, {{q2}}, {{q3}}  profile: three-machines
          /parallel file: bigfile.txt -n auto  profile: cluster  collect: compact profile: small
          /parallel what is this  list: pros, cons  profile: small1  collect: compact
          /parallel what does this do  localhost:11434|llama3.2:1b|ans/a.txt
/parallel profile create <name> [host|model|file ...]
    Inline: workers supplied as space-separated host|model|file specs.
    Interactive: omit workers — wizard prompts host/model/file one by one.
/parallel profile list
    Show all saved profiles (local + global). Local overrides global for same name.
/parallel profile show <name>
    Print the raw profile string (source file indicated).
/parallel profile add <name>
    Append current host+model to an existing profile (prompts for output file).

/map index [path] [depth]
    Scan project and extract definitions, cross-references into a searchable map.
    Saves to .1bcoder/map.txt. Does NOT inject into context. Run once per session (or after big changes).
    Directories starting with . are excluded automatically.
    depth 2 (default) — classes, functions, endpoints, tables
    depth 3           — also variables, function parameters, module assignments
    Partial indexing: if path is a subfolder, saves a segment file
    (.1bcoder/map_<slug>.txt) and patches map.txt in-place — only that
    subtree is replaced. Use for large codebases where full scan is slow.
    e.g.  /map index .
          /map index src/ 3
          /map index sonar_core/src/main/java/org/sonar/core/util
/map find [query] [-d N] [-y]
    Search map.txt and inject matching file blocks into context.
    No query → inject full map (asks confirmation).
    -d 1  filenames only   -d 2  filenames + defines/vars   -d 3  full (default)
    -y skips the "add to context?" prompt (useful in scripts).
    Sets {{map_files}} to a comma-separated list of matched file paths.
    Token syntax:
      term    filename contains term
      !term   exclude if filename contains term
      \\term  include block if any child line contains term
      \\!term exclude entire block if any child contains term
      -term   show ONLY child lines containing term
      -!term  hide child lines containing term
      +term   like -term but also hides files with no matching children
    e.g.  /map find register
          /map find \\register !mock
          /map find auth \\UserService -!deprecated -y
          /map find register|email     (OR: either term)
/map trace <identifier> [-d N] [-y]
    Follow the call chain backwards from a defined identifier.
    Shows which files reference it, then which files reference those, etc. (BFS).
    -d N  max depth (default 8)
    -y    skips the "add to context?" prompt.
    e.g.  /map trace insertEmail
          /map trace register -d 2
          /map trace UserService -d 3 -y
/map trace deps <identifier> [-d N] [-leaf] [-y]
    Forward dependency tree: what does this identifier's file depend on?
    -d N    max depth (default 8)
    -leaf   show only leaf files (deepest dependencies, no further outgoing links)
    e.g.  /map trace deps UserService
          /map trace deps UserService -d 3
          /map trace deps UserService -leaf
/map trace <start> <end> [-y]
    Find the shortest dependency path between two identifiers or file substrings.
    Each argument can be an identifier name (resolved to its defining file) or
    a substring of a file path.  Tries both directions (forward and reverse graph).
    After each path: [Y] add + next  [s] skip + next  [l] loop N (auto-collect N paths)  [n] stop.
    -y adds the first path and stops (non-interactive).
    e.g.  /map trace AccountNumber UserController
          /map trace firstName /users
          /map trace UserEntity.java UserController.java
/map diff
    Compare map.txt vs map.prev.txt without re-indexing.
    Safe to run multiple times — does not overwrite the snapshot.
/map idiff [path] [depth]
    Re-index the project, then diff vs the previous snapshot. One step.
    Use this after making code changes. Tell the agent to use idiff.
    e.g.  /map idiff
          /map idiff src/ 3
/map keyword index
    Build a keyword vocabulary index from the project map.
    Reads .1bcoder/map.txt, saves result to .1bcoder/keyword.txt (CSV format).
    CSV format: word, count, semicolon-separated list of line numbers in map.txt.
    Sorted alphabetically. Run once after /map index (or whenever map changes).
    e.g.  /map keyword index
/map keyword extract <text or file> [-a] [-s] [-f] [-l] [-n] [-c] [-o]
    Extract real identifiers from keyword.txt matching words in the given text or file.
    Output is always real identifiers from keyword.txt — never synthetic splits.
    Default (exact): query word must exactly match a keyword.txt entry.
        "rule" matches "rule" only — does NOT match "RuleIndex".
    -f  fuzzy subword match: splits both query and keyword into subwords,
        matches if ALL query subwords (≥5 chars) are present in the keyword's subwords.
        Short words (<5 chars: is, in, for, main, pull...) are skipped as stopwords.
        "rule"      → skipped (4 chars) — use exact match instead
        "RuleIndex" → matches RuleIndex only (needs both 'rule' AND 'index')
        "coverage"  → matches CoverageMetric, LineCoverage, BranchCoverage
        "RuleIndex" → does NOT match Rule (missing 'index') or Index (missing 'rule')
    -l  like match (%token%): any keyword containing the query token as substring
        "rule" → RuleIndex, rule_validator, parseRule, getRuleSet
    -a  alphabetical order
    -s  sort by codebase count descending (most frequent first)
    -n  show codebase count next to each word: RuleIndex(25) RuleName(12)
        (-n implies -s)
    -c  comma-separated output instead of one per line
    -o  show origin: which files each keyword appears in: keyword -> file1, file2
    e.g.  /map keyword extract notes.txt
          /map keyword extract notes.txt -f
          /map keyword extract notes.txt -l
          /map keyword extract notes.txt -f -n -c
          /map keyword extract "add isbn field to the Book class" -f -a
          /map keyword extract "fix rule search" -l -o

/hook before|after <cmd> <script>
    Run a script before or after a command (edit, patch, fix, insert).
    Script runs from the scripts dir. {{file}} and {{range}} are injected automatically.
    before hook: if script not found, the command is cancelled.
    after hook:  runs unconditionally after the command completes.
/hook list
    Show all active hooks.
/hook clear
    Remove all hooks.
/hook clear before|after [<cmd>]
    Remove specific hook(s).
    Hooks are saved in config.yml and loaded automatically when auto: true.
    e.g.  /hook before edit   pre-edit.txt
          /hook after patch   post-patch.txt
          /hook list
          /hook clear before edit

/ade
    1bcoder in an agent workspace app. In a herdr pane 1bcoder registers itself as
    agent '1bcoder' (idle at the prompt, blocked at a question, working otherwise) —
    nothing to install. orca: add a Quick command `1bcoder` (Settings -> Terminal).
    /ade shows what herdr and orca see.

/bkup save <file>
    Save a backup copy as <file>.bkup (overwrites existing).
    e.g.  /bkup save calc.py
/bkup restore <file>
    Delete <file> and replace it with <file>.bkup.
    e.g.  /bkup restore calc.py

/diff <file_a> <file_b> [-y]
    Show colored unified diff between two files.
    -y: skip confirmation and inject diff into context automatically.
    e.g.  /diff main.py main.py.bkup
          /diff v1/calc.py v2/calc.py -y

/alias                        List all active aliases.
/alias /name = expansion      Define an alias. {{args}} in expansion is replaced by everything after the name.
/alias clear /name            Remove an alias (session only).
/alias save /name             Persist an alias to .1bcoder/aliases.txt.
    Aliases are loaded from global then local aliases.txt at startup and survive /clear.
    Agents can also define aliases in their .txt file (agent-scoped, applied during that run).
    e.g.  /alias /sql = /run python db.py "{{args}}"
          /alias /ask = /agent ask
          /alias save /sql

/agent list
    List all named agents from .1bcoder/agents/ (* = local project) and ~/.1bcoder/agents/ (g = global).
    Shows name and description for each agent.
/agent help <name>
    Show full details for a named agent: description, notes, tools, gates, hooks, examples.
/agent <name> [-t N] [-y] <task> [plan: step1, step2, ...] [file: steps.md]
    Run a named agent defined in .1bcoder/agents/<name>.txt (local overrides global).
    Agent file defines: system prompt, tools, max_turns, auto_exec, aliases, params, before, gates, hooks, examples.
    e.g.  /agent list
          /agent help coder
          /agent ask what does this project do
          /agent advance refactor the auth module
          /agent dbsearcher find all users created this week
    Direct command syntax also works: /dbsearcher find all users created this week
/agent ... --preplan / --done      (also /ask; in an agent file: preplan = true, done = true)
    --done     a plan step stays until the reply has a line "DONE: <conclusion>" (capitals,
               line start; not counted in a reply that also has an ACTION — it would be a
               guess made before the result); at most 4 turns per step, then the loop moves on. Without ACTION
               and without DONE the agent is reminded of the step. The conclusions are listed
               at the end and go into [s]ummary.
               A DONE also needs an ACTION run since the last DONE (a conclusion from a look,
               not from the model's head); without one the step stays.
    --soft     with --done: a DONE without any ACTION is taken, marked [no evidence].
    --preplan  turn 1: the agent writes a numbered pre-plan (3-5 items) and may start with
               ACTION; its items become the first steps, the given plan follows. Implies --done.
               The plan is then shown with  [1] go on  [2] edit  [3] no plan  (Enter = 1): 2 opens
               it in the /text editor (Ctrl+D to go on, Ctrl+C keeps it), 3 drops the steps;
               turn 1's ACTION runs after that.
    [p]lan     edit the steps still to do: at every agent stop (next to [s]/[a]/[n]/[c]: it goes
               on with the new steps) and after Ctrl+C during a reply ([Y/n/q] or [p]lan). Done
               steps show as # lines. Not for plans whose steps span several lines (file chunks).
    e.g.  /ask --preplan how is the port configured
          /agent coder --done fix the login bug plan: reproduce, find the cause, fix, test
/agent [-t N] [-y] <task> [plan: step1, step2, ...] [file: steps.md]
    Run the default agent. The model uses tools to complete the task.
    The agent prompt instructs the model to emit one ACTION per turn.
    If the model emits multiple ACTION lines, all are executed in order.
    Stops when the model outputs plain text with no ACTION.
    Configure via .1bcoder/agent.txt (max_turns, auto_apply, tools, advanced_tools).
    -t N  override max_turns for this run only.
    -y    skip per-action confirmation (execute all actions automatically).
    Without -y: each action shows [Y/n/e/f/q]:
      Y / Enter  execute the action
      n          skip this action
      e          edit the command before executing (copies to clipboard on Windows)
      f          send feedback to the AI and skip the action (redirect the model)
      q          stop the agent
    Ctrl+C interrupts at any turn.
    plan: comma-separated list of hints, one injected per turn.
    file: path to a .md/.txt file — steps extracted from numbered/bulleted list or === sections.
          For .md: numbered/bulleted items → steps; === separator → one step per section.
                   ### Example/Summary → injected as context before step 1.
          For .txt: each non-comment, non-label, non-gate line → one step.
          If a turn returns empty or no ACTION, the agent continues to the next step.
          Gate FAIL on a plan step retries that step (re-injects hint, removes old one).
    e.g.  /agent find and fix the divide by zero bug in calc.py
          /agent -t 1 read models.py and explain the User class
          /agent -y -t 5 refactor utils.py
          /agent read files plan: models.py, views.py, urls.py
          /agent fix the book model file: steps.md
          /agent implement sharepoint file: plan.md

/proj set <key>              Set active project — creates .1bcoder/projects/<key>/ with project.txt.
/proj status                 Show active project name and project.txt contents.
/proj list                   List all projects (newest first). Active project marked with *.
/proj save <file>            Save current ctx to .1bcoder/projects/<key>/<file> (+ its .script.txt recipe).
/proj load <file>            Load ctx file from active project (resolves path automatically).
/proj show                   List ctx files in active project (newest first).
/proj find <term> [-f|-c]    Search all projects. -f fast: project.txt + filenames (default).
                             -c content: also grep inside ctx files with line numbers.
/proj keyword add <k1,k2>    Add keywords to project.txt of active project.
/proj file add <f1,f2>       Add file paths to project.txt of active project.
/proj index                  Extract file paths from /read /edit /patch etc. in ctx files → project.txt.
    project.txt format:
      Description: <text>
      Keywords: k1, k2, k3
      Files:
      path/to/file.py
      path/to/other.py
    Active project is saved in config via /config save and auto-restored on next startup.
    e.g.  /proj set ABC-123
          /proj keyword add ppcon, payment, legacy
          /proj file add models.py, views.py
          /proj save session1.txt
          /proj find payment -f
          /proj find payment -c
          /config save

/note def <term> <text|$>    Add a definition to the note <term> (.1bcoder/note/<term>.md, made if new).
                             $ alone = the last reply/output, tagged [llm: <model> · date]; text = [user · date].
/note fact <term> <text|$>   Add a fact to the note <term>. Same $ rule.
/note keyword <term> <k1,k2> Add keywords: a search for any of them finds the note.
/note list                   List all notes with their number of definitions and facts.
    Read the list of notes to see what is already written down.
/note term <term> [ctx]      Show the whole note; ctx also adds it to the context.
    Read one note: all its definitions, keywords and facts.
/note search <words> [ctx]   Notes holding every word (name, keywords, definitions, facts); "a phrase" is one word.
    Search the notes: definitions in full, only the facts with the words. No match -> how many notes exist.
/note load <N,M>             Add the Nth and Mth notes of the last search (whole notes) to the context.
    In an agent, list/term/search/load print into the agent's own context, never the main one.
    e.g.  what does booklify do?          -> /note def booklify $
          which database does it use?     -> /note fact booklify $
          /note fact booklify "booklify has 4 types of users"
          /note keyword booklify books, exchange
          /note search sqlite             -> /note load 1,3

/stats                  Show session statistics: LLM calls, tokens, speed (pp/tg), commands.
/stats reset            Reset all counters for the current session.
/stats save [file]      Save stats snapshot as Markdown. Default: .1bcoder/stats_<timestamp>.md
/stats save json [file] Save stats snapshot as JSON.  Default: .1bcoder/stats_<timestamp>.json
                        JSON is machine-readable — use for health checks or script monitoring.
    e.g.  /stats save
          /stats save json
          /stats save json /tmp/health.json

/init           Create .1bcoder/ scaffold in current directory (safe to re-run).

/help                   Show full help.
/help <command>         Show help for one command (e.g. /help map, /help fix).
/help <command> ctx     Same but also inject the text into AI context.
/help all ctx           Inject the entire help reference into AI context — then ask the model anything about available commands.

/? <words> [ctx]        Search all help by words (BM25, no LLM call): this reference, flows, procs,
                        agents, scripts, commands, rubrics, teams, doc/*.md. Lists the top 10 and
                        asks which to open: numbers by space or comma (2 3,5), Enter for none;
                        ctx adds the opened articles to the context.
/? <N ...> [ctx]        Open articles of the last search again.
    e.g.  /? how to split a big file into tasks
          /? gate retry ctx
          /? 2,5 ctx

/doc list              List documentation articles in doc/.
/doc <name>             Show article rendered as Markdown.
/doc <name> raw         Show article as plain text.
/doc <name> ctx         Add article to AI context.

/exit           Quit.

Ctrl+C      - interrupt AI response mid-stream.
Enter       - submit message.
"""


# What an agent's tool list shows for a command instead of its HELP_TEXT line: a list of
# flags is copied by small models onto every other search command ("/search_code x -c").
_AGENT_HELP = {
    "grep": ["/grep <pattern> [path ...]",
             "    Standard grep: recursive, with line numbers; the usual grep options work."],
    "replace_def": ["/replace_def <file>",
                    "    Rewrite one function: write the whole new function in a ``` block, then this."],
    "add_def": ["/add_def <file>",
                "    Add a new function: write it in a ``` block, then this."],
    # only the form with a file name: qwen3.5 wrote /save_code with no name seven times after
    # seeing "/save_code (no file argument)" in its tools (exp15.3); the no-name form stays for people
    # the log tools of /agent keep_process (the commands themselves are for people too)
    "tail": ["/tail <file> [N]",
             "    The last N lines of a log file (default 40), with line numbers."],
    "drain": ["/drain <job or log file> [T<n>]",
              "    The kinds of lines in a log, how often and where (T<n>: the lines of one kind); "
              "a kind seen once or twice is listed as rare."],
    # keep_status / keep_list: aliases of /flow keep status / list, declared in the agent file
    # (a one-word tool: a small model copies "/flow keep status" badly, and splits it)
    "keep_status": ["/keep_status <job>",
                    "    What Python measured about a job: running or ended (exit code), progress and "
                    "time left, how long it has been quiet, the log's structure, the last lines."],
    "keep_list": ["/keep_list",
                  "    Every job: its name, state, progress, how long it has been quiet."],
    "save_code": ["/save_code <file>",
                  "    Save the ``` block of the last reply as the file (missing folders are created): "
                  "the whole file is overwritten. Always give the file name."],
}


_DIGIT_RUN = re.compile(r"\d+")


def _loop_cut(text: str, min_len: int, repeats: int = 3, max_period: int = 2500):
    """Where a reply began repeating itself: the index in `text` to cut at (the end of the repeated
    unit's first time), or None. The unit is any text - 'begin' in beginbeginbegin, or a block of
    lines; the stretch must be >= min_len characters and >= `repeats` units long. A run of digits
    counts as one character: a counter that grows (/readln 1-10 ... 111-120) still repeats."""
    if not min_len or len(text) < min_len:
        return None
    parts, orig, i = [], [], 0                # the masked text, and each masked char's place in text
    for mo in _DIGIT_RUN.finditer(text):
        s, e = mo.span()
        parts.append(text[i:s])
        orig.extend(range(i, s))
        parts.append("0")
        orig.append(s)
        i = e
    parts.append(text[i:])
    orig.extend(range(i, len(text)))
    orig.append(len(text))
    m = "".join(parts)
    n = len(m)
    if n < min_len:
        return None
    for p in range(1, min(max_period, n // repeats) + 1):
        need = max(min_len, repeats * p)
        if need > n:
            break
        if m[n - need:n - p] == m[n - need + p:n]:      # the last `need` characters have period p
            k = n - need
            while k > 0 and m[k - 1] == m[k - 1 + p]:     # back to where the repeating began
                k -= 1
            return orig[k + p]
    return None


def _guarded_lines(resp, gap: float, state: dict):
    """resp.iter_lines(), but once a line has come, at most `gap` seconds for the next one; then
    the response is closed (the server stops generating), state["stopped"] = "gap" and the lines
    end. gap falsy = resp.iter_lines() as it is. The first line still waits by the request's own
    timeout (prompt processing can be long)."""
    if not gap:
        yield from resp.iter_lines()
        return
    import queue
    import threading
    q: "queue.Queue" = queue.Queue()
    end = object()

    def pump():
        try:
            for line in resp.iter_lines():
                q.put(line)
        except Exception as e:                      # noqa: BLE001 - handed to the reader
            q.put(e)
        finally:
            q.put(end)
    threading.Thread(target=pump, daemon=True).start()
    first = True
    while True:
        try:
            item = q.get(timeout=None if first else gap)
        except queue.Empty:
            state["stopped"] = "gap"
            try:
                resp.close()
            except Exception:                       # noqa: BLE001
                pass
            return
        if item is end:
            return
        if isinstance(item, Exception):
            raise item
        first = False
        yield item


def _overwrite_diff(path: str, old: str, new: str, limit: int = 60) -> str:
    """The unified diff of an overwritten file: every removed line in full (what was lost),
    then the added ones up to `limit` lines in all."""
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), fromfile=f"{path} (before)",
                                      tofile=f"{path} (now)", lineterm="", n=1))
    if len(lines) <= limit:
        return "\n".join(lines)
    kept, extra = [], 0
    for l in lines:
        if l.startswith("-") or len(kept) < limit:
            kept.append(l)
        else:
            extra += 1
    return "\n".join(kept) + f"\n... {extra} more line(s) of the diff"


def get_help_list(tools_list: list) -> str:
    """Return 2-line summaries for each tool, extracted from HELP_TEXT.

    For each line in HELP_TEXT that starts with /<tool>, outputs:
      - that line  (the command signature, may include inline description)
      - next indented line if present  (first description line)

    Compound commands (map, script, mcp, ctx) produce one entry per subcommand.
    Always in sync with HELP_TEXT — no separate maintenance needed.

    Example:
        get_help_list(["read", "fix", "bkup"])  →

        /read <file> [start-end]
            Inject file into AI context.

        /fix <file> [start-end] [hint]
            AI proposes one-line fix. Shows diff before applying.

        /bkup save <file>
            Save a backup copy as <file>.bkup (overwrites existing).

        /bkup restore <file>
            Delete <file> and replace it with <file>.bkup.
    """
    all_lines = HELP_TEXT.splitlines()
    result    = []
    seen      = set()

    for tool in tools_list:
        if tool in _AGENT_HELP:                    # a short agent signature instead of every flag
            result += _AGENT_HELP[tool] + [""]
            continue
        pat = re.compile(r'^/' + re.escape(tool.lstrip('/')) + r'(\s|$)')
        for i, line in enumerate(all_lines):
            if not pat.match(line) or line in seen:
                continue
            seen.add(line)
            result.append(line)
            # grab next non-empty indented line as description
            j = i + 1
            while j < len(all_lines) and not all_lines[j].strip():
                j += 1
            if j < len(all_lines) and all_lines[j].startswith('    '):
                result.append(all_lines[j])
            result.append("")

    return '\n'.join(result).strip()


def get_cmd_list(tools_list: list) -> str:
    """Like get_help_list but returns only the command signature line — no descriptions."""
    all_lines = HELP_TEXT.splitlines()
    result    = []
    seen      = set()
    for tool in tools_list:
        pat = re.compile(r'^/' + re.escape(tool.lstrip('/')) + r'(\s|$)')
        for line in all_lines:
            if pat.match(line) and line not in seen:
                seen.add(line)
                result.append(line)
    return '\n'.join(result)


# ── core helpers ───────────────────────────────────────────────────────────────

def parse_host(host_str):
    """Parse 'ollama://host:port' or 'openai://host:port' or plain 'host:port'.
    Returns (http_url, provider).  Default provider is 'ollama'."""
    s = host_str.rstrip("/")
    if s.startswith("ollama://"):
        return "http://" + s[len("ollama://"):], "ollama"
    if s.startswith("openai://"):
        return "http://" + s[len("openai://"):], "openai"
    if not s.startswith(("http://", "https://")):
        s = "http://" + s
    return s, "ollama"


def list_models(base_url, provider="ollama"):
    if provider == "openai":
        resp = requests.get(f"{base_url}/v1/models", timeout=5)
        resp.raise_for_status()
        return [m["id"] for m in resp.json().get("data", [])]
    resp = requests.get(f"{base_url}/api/tags", timeout=5)
    resp.raise_for_status()
    return [m["name"] for m in resp.json().get("models", [])]


# ── model metadata helpers ──────────────────────────────────────────────────

# Known context limits for OpenAI models (tokens).  Matched by prefix.
_OPENAI_CTX = {
    "gpt-4.1":       1_047_576,
    "gpt-4o":          128_000,
    "gpt-4-turbo":     128_000,
    "gpt-4":             8_192,
    "gpt-3.5-turbo":    16_385,
    "o1":              200_000,
    "o3":              200_000,
    "o4-mini":         200_000,
}


def _fmt_size(n_bytes: int) -> str:
    """Convert bytes → compact string: 815000000 → '815M', 3800000000 → '3.8G'."""
    if n_bytes >= 1_000_000_000:
        return f"{n_bytes / 1e9:.1f}G"
    return f"{n_bytes // 1_000_000}M"


def _fmt_ctx(n: int) -> str:
    """Convert token count → compact string: 32768 → '32K', 512 → '512'."""
    if n >= 1000:
        return f"{n // 1024}K"
    return str(n)


def read_file(path, start=None, end=None, line_numbers=True):
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except UnicodeDecodeError:
        raise ValueError(f"[read] {path}: binary file, cannot read as text")
    total = len(lines)
    if start is not None:
        start = max(1, start)
        end = min(end or total, total)
        lines = lines[start - 1:end]
        offset = start
    else:
        offset = 1
    if line_numbers:
        return "".join(f"{offset + i:4}: {line}" for i, line in enumerate(lines)), total
    else:
        return "".join(lines), total


# ── /sec helpers ─────────────────────────────────────────────────────────────

def _sec_find_start(lines: list, pattern: str):
    """Return 0-based index of first line matching pattern. 'line N' → line N-1."""
    pat = pattern.strip()
    if pat.lower().startswith("line "):
        try:
            return int(pat.split()[1]) - 1
        except (IndexError, ValueError):
            return None
    pat_lower = pat.lower()
    for i, line in enumerate(lines):
        if pat_lower in line.lower():
            return i
    return None


def _sec_md(lines: list, start: int):
    """md mode: # heading hierarchy. Returns (start, end) 0-based inclusive."""
    # if start line isn't a heading, walk back to enclosing heading
    while start >= 0 and not lines[start].strip().startswith('#'):
        start -= 1
    if start < 0:
        return None, None
    stripped = lines[start].strip()
    level = len(stripped) - len(stripped.lstrip('#'))
    for i in range(start + 1, len(lines)):
        s = lines[i].strip()
        if s.startswith('#') and (len(s) - len(s.lstrip('#'))) <= level:
            return start, i - 1
    return start, len(lines) - 1


def _sec_ind(lines: list, start: int):
    """ind mode: leading-spaces depth."""
    base = len(lines[start]) - len(lines[start].lstrip())
    for i in range(start + 1, len(lines)):
        ln = lines[i]
        if not ln.strip():
            continue
        if (len(ln) - len(ln.lstrip())) <= base:
            return start, i - 1
    return start, len(lines) - 1


def _sec_brace(lines: list, start: int):
    """brace mode: balanced {, [, ( counting."""
    balance = 0
    opened = False
    for i in range(start, len(lines)):
        for ch in lines[i]:
            if ch in '{[(':
                balance += 1
                opened = True
            elif ch in '}])':
                balance -= 1
        if opened and balance <= 0:
            return start, i
    return start, len(lines) - 1


def _sec_plan(lines: list, prefix: str):
    """plan mode: 1.2.3 dot-notation prefix. Collect all matching lines."""
    import re as _re
    p = prefix.strip()
    start = end = None
    for i, line in enumerate(lines):
        s = line.strip()
        if s == p or s.startswith(p + '.') or s.startswith(p + ' '):
            if start is None:
                start = i
            end = i
    return start, end


def _sec_mplan(lines: list, start: int):
    """mplan mode: markdown numbered list with indented sub-bullets.
    Top-level: lines matching /^\\d+[.)]/  Sub-levels: deeper indentation."""
    import re as _re
    ln = lines[start]
    base_indent = len(ln) - len(ln.lstrip())
    is_numbered = bool(_re.match(r'^\d+[.)]\s', ln.strip()))
    for i in range(start + 1, len(lines)):
        l = lines[i]
        if not l.strip():
            continue
        indent = len(l) - len(l.lstrip())
        s = l.strip()
        if indent <= base_indent and s:
            if is_numbered and _re.match(r'^\d+[.)]\s', s):
                return start, i - 1
            elif not is_numbered and indent < base_indent:
                return start, i - 1
    return start, len(lines) - 1


def edit_line(path, lineno, new_content):
    with open(path, "r", encoding="utf-8") as f:
        lines = f.readlines()
    if not 1 <= lineno <= len(lines):
        raise ValueError(f"line {lineno} out of range (file has {len(lines)} lines)")
    lines[lineno - 1] = new_content if new_content.endswith("\n") else new_content + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


def _parse_openai_stream(resp, on_chunk, chunks):
    """Parse SSE stream from OpenAI-compatible endpoint."""
    for line in resp.iter_lines():
        if not line:
            continue
        text = line.decode() if isinstance(line, bytes) else line
        if text.startswith("data: "):
            text = text[6:]
        if text == "[DONE]":
            break
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            continue
        chunk = (data.get("choices") or [{}])[0].get("delta", {}).get("content") or ""
        if chunk:
            if on_chunk:
                on_chunk(chunk)
            chunks.append(chunk)


def ai_fix(base_url, model, content, label, hint="", on_chunk=None, provider="ollama"):
    user_msg = f"Fix the bug in this code ({label}):\n```\n{content}```"
    if hint:
        user_msg = f"{hint}\n\n{user_msg}"
    msgs = [
        {"role": "system", "content": FIX_SYSTEM},
        {"role": "user", "content": user_msg},
    ]
    chunks = []
    if provider == "openai":
        with requests.post(
            f"{base_url}/v1/chat/completions",
            json={"model": model, "messages": msgs, "stream": True},
            stream=True, timeout=120,
        ) as resp:
            resp.raise_for_status()
            _parse_openai_stream(resp, on_chunk, chunks)
    else:
        with requests.post(
            f"{base_url}/api/chat",
            json={"model": model, "messages": msgs, "stream": True},
            stream=True, timeout=120,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                data = json.loads(line)
                chunk = data.get("message", {}).get("content", "")
                if chunk:
                    if on_chunk:
                        on_chunk(chunk)
                    chunks.append(chunk)
                if data.get("done"):
                    break
    raw = "".join(chunks)
    m = re.search(r'LINE\s+(\d+)\s*: ?(.*)', raw, re.IGNORECASE)
    if m:
        return int(m.group(1)), m.group(2).rstrip()
    return None, raw


def ai_fill(base_url, model, file_lines, start, end, hint="", on_chunk=None, provider="ollama", params=None, creating=False, context_msgs=None):
    """FIM-based fix: marks line range in the whole file, asks model for corrected file.
    If start is None: no marker — whole file passed with hint only (agent fallback mode).
    If creating: file does not exist yet — ask for new content instead of a fix.
    If context_msgs: full currently-active conversation (agent or main chat, caller's
    choice) — prepended so the call isn't isolated from what's already been discussed.
    This is the /fimctx path; plain /fim never passes this (hint alone must be enough)."""
    if creating:
        user_msg = "The file does not exist yet. Create its complete content. Output the complete file."
    elif start is None:
        file_content = "".join(file_lines)
        user_msg = file_content + "\nFix the issue. Output the complete corrected file."
    else:
        marked = list(file_lines)
        if start == end:
            marked[start - 1] = f"<<<{file_lines[start - 1].rstrip()}>>>\n"
        else:
            marked[start - 1] = "<<<\n" + file_lines[start - 1]
            marked[end - 1]   = file_lines[end - 1].rstrip() + "\n>>>\n"
        file_content = "".join(marked)
        user_msg = file_content + "\nFix the <<<...>>> section. Output the complete corrected file."
    if hint:
        user_msg = f"{hint}\n\n{user_msg}"
    if context_msgs:
        rendered = "\n".join(f"[{m.get('role', '?')}] {m.get('content', '')}" for m in context_msgs)
        user_msg = f"Conversation context so far:\n{rendered}\n\n---\n\n{user_msg}"
    msgs = [{"role": "user", "content": user_msg}]
    chunks = []
    # num_predict: use file size * 1.5 as ceiling so model can output the corrected file,
    # but ignore the agent's tight num_predict (e.g. 300) which would cut off mid-file.
    file_tokens   = max(len("".join(file_lines)) // 4, 256)
    fim_predict   = max(file_tokens + file_tokens // 2, 512)
    fim_options   = {k: v for k, v in (params or {}).items()
                     if k not in ("num_predict", "agent_ctx")}
    fim_options["num_predict"] = fim_predict
    if provider == "openai":
        oa_body = {"model": model, "messages": msgs, "stream": True,
                   "max_tokens": fim_predict}
        oa_body.update({k: v for k, v in fim_options.items()
                        if k in ("temperature", "top_p", "seed")})
        with requests.post(
            f"{base_url}/v1/chat/completions",
            json=oa_body,
            stream=True, timeout=120,
        ) as resp:
            resp.raise_for_status()
            _parse_openai_stream(resp, on_chunk, chunks)
    else:
        with requests.post(
            f"{base_url}/api/chat",
            json={"model": model, "messages": msgs, "stream": True,
                  "options": fim_options},
            stream=True, timeout=120,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line:
                    continue
                data = json.loads(line)
                chunk = data.get("message", {}).get("content", "")
                if chunk:
                    if on_chunk:
                        on_chunk(chunk)
                    chunks.append(chunk)
                if data.get("done"):
                    break
    return "".join(chunks)


def _parse_patch(text):
    """Extract (search_text, replace_text) from a SEARCH/REPLACE block, or (None, None)."""
    m = re.search(
        r'<{6,}\s*SEARCH\s*\n(.*?)\n={6,}[^\n]*\n(.*?)\n>{6,}\s*REPLACE',
        text, re.DOTALL | re.IGNORECASE,
    )
    if m:
        return m.group(1), m.group(2)
    return None, None


def _strip_line_numbers(lines):
    """Remove /read line-number prefixes like '   1: ' from a list of strings."""
    stripped = []
    for l in lines:
        m = re.match(r'^\s*\d+: ?', l)
        stripped.append(l[m.end():] if m else l)
    return stripped


def _find_in_lines(lines, search_text):
    """Return (start_idx, end_idx) 0-based exclusive end, or (None, None).
    Tries three strategies: exact → indent-tolerant → strip /read line numbers."""
    slines = [l.rstrip('\n') for l in search_text.splitlines()]
    while slines and not slines[0].strip():
        slines.pop(0)
    while slines and not slines[-1].strip():
        slines.pop()
    n = len(slines)
    if not n:
        return None, None
    flines = [l.rstrip('\n') for l in lines]
    # 1. exact
    for i in range(len(flines) - n + 1):
        if flines[i:i + n] == slines:
            return i, i + n
    # 2. fuzzy: ignore leading whitespace differences
    sls = [l.lstrip() for l in slines]
    for i in range(len(flines) - n + 1):
        if [l.lstrip() for l in flines[i:i + n]] == sls:
            return i, i + n
    # 3. model echoed /read line numbers (e.g. "   1: import random")
    sls_no_num = [l.lstrip() for l in _strip_line_numbers(slines)]
    for i in range(len(flines) - n + 1):
        if [l.lstrip() for l in flines[i:i + n]] == sls_no_num:
            return i, i + n
    return None, None


def _extract_code_block(text):
    """Return content of the first ```...``` block, or the full text if none found."""
    m = re.search(r'```[^\n]*\n(.*?)```', text, re.DOTALL)
    return m.group(1) if m else text


def _fence_filename(info: str):
    """Parse a filename out of a fence's info string (the text right after
    the opening ``` on the same line), or None if it doesn't name one.

    Accepted forms — last whitespace/colon-separated token, if it looks like
    a real filename (has an extension, no spaces):
      ```python main.py      -> main.py   (language + filename)
      ```python:main.py      -> main.py   (language:filename)
      ```main.py             -> main.py   (bare filename, no language)
      ```python               -> None      (language tag only, no dot)
      ```                     -> None      (nothing at all)
    """
    info = info.strip()
    if not info:
        return None
    parts = [p for p in re.split(r'[\s:]+', info) if p]
    if not parts:
        return None
    candidate = parts[-1]
    if candidate.startswith('.'):
        return None
    if re.match(r'^[\w./\\-]+\.[A-Za-z0-9_]{1,10}$', candidate):
        return candidate
    return None


def _extract_named_code_blocks(text):
    """Return [(filename_or_None, content), ...] for every ```...``` block
    in text, in order. filename comes from _fence_filename on the fence's
    info string — the one place fence-filename parsing lives, so /save_code
    (bare, auto-detect) and anything else that needs it stays in sync with
    what a plain _extract_all_code_blocks call sees."""
    return [(_fence_filename(m.group(1)), m.group(2))
            for m in re.finditer(r'```([^\n]*)\n(.*?)```', text, re.DOTALL)]


def _extract_all_code_blocks(text):
    """Return list of all ```...``` block contents found in text."""
    return [content for _fn, content in _extract_named_code_blocks(text)]


def _blocks_before_action(reply: str, user_input: str):
    """The code blocks a command means: those written before its own ACTION line in the
    reply (``ACTION: /replace_def calc.py``) — a model quotes the old code first and
    writes the new code right before the ACTION (exp15.3: qwen3.5 quoted the broken
    calc.py, then the fixed one; /replace_def took the quote). (blocks, True) when the
    ACTION line was found, else (every block of the reply, False)."""
    words = user_input.split()
    if words:
        pat = re.compile(r"(?m)^[ \t]*(?i:ACTION):[ \t]*" + re.escape(words[0])
                         + (r"[ \t]+" + re.escape(words[1]) if len(words) > 1 else "") + r"(?=\s|$)")
        m = pat.search(reply or "")
        if m:
            before = _extract_all_code_blocks(reply[:m.start()])
            if before:
                return before, True
    return _extract_all_code_blocks(reply or ""), False


def _copy_to_clipboard(text: str) -> None:
    """Copy text to system clipboard (Windows / macOS / Linux)."""
    import subprocess, sys
    try:
        if sys.platform == "win32":
            subprocess.Popen(["clip"], stdin=subprocess.PIPE,
                             close_fds=True).communicate(input=text.encode("utf-16"))
        elif sys.platform == "darwin":
            subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE).communicate(input=text.encode("utf-8"))
        else:
            subprocess.Popen(["xclip", "-selection", "clipboard"],
                             stdin=subprocess.PIPE).communicate(input=text.encode("utf-8"))
    except Exception:
        pass


def _next_suffix_path(path):
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    m = re.match(r'^(.*?)_(\d+)$', base)
    stem = m.group(1) if m else base
    n = int(m.group(2)) + 1 if m else 1
    while True:
        candidate = f"{stem}_{n}{ext}"
        if not os.path.exists(candidate):
            return candidate
        n += 1


def _get_package_version() -> str:
    """Return installed package version string, or '0' if not installed via pip."""
    try:
        from importlib.metadata import version
        return version("1bcoder")
    except Exception:
        return "0"


def _merge_text_file(src: str, dst: str) -> list[str]:
    """Append lines from src to dst that are not already present (by key prefix).
    For aliases.txt: key = '/name'. For profiles.txt: key = 'name:'.
    Returns list of added keys."""
    with open(src, encoding="utf-8") as f:
        src_lines = f.readlines()
    with open(dst, encoding="utf-8") as f:
        dst_content = f.read()

    added = []
    pending = []
    for line in src_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            pending.append(line)
            continue
        # extract key: '/name' for aliases, 'name:' for profiles
        key = stripped.split("=")[0].strip() if "=" in stripped else stripped.split(":")[0].strip()
        if key and key not in dst_content:
            pending.append(line)
            added.append(key)
        else:
            pending = []  # reset comment buffer if key exists

    if added:
        with open(dst, "a", encoding="utf-8") as f:
            if not dst_content.endswith("\n"):
                f.write("\n")
            f.write("# ── new in this version (uncomment to enable) ──\n")
            for line in pending:
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    f.write("# " + line if not line.startswith("#") else line)
                else:
                    f.write(line)
    return added


def _copy_missing_files(src_root: str, dst_root: str) -> list:
    """Copy every file under src_root that does not exist under dst_root (recursive).
    Existing files are never overwritten. Returns copied paths relative to src_root."""
    import shutil
    copied = []
    for root, dirs, files in os.walk(src_root):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        rel_dir = os.path.relpath(root, src_root)
        for fname in files:
            if fname.endswith(".pyc"):
                continue
            rel = os.path.normpath(os.path.join(rel_dir, fname))
            dst = os.path.join(dst_root, rel)
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy2(os.path.join(root, fname), dst)
                copied.append(rel.replace(os.sep, "/"))
    return copied


def _bootstrap_global_dir():
    """Copy missing items from wheel's _bcoder_data/ to ~/.1bcoder/.
    On upgrade: copies files that are new in the wheel into existing folders and
    merges new entries in aliases.txt and profiles.txt — never overwrites user data.
    Tracks last bootstrapped version in ~/.1bcoder/.version to detect upgrades."""
    import shutil
    if not os.path.isdir(INSTALL_BCODER_DIR):
        return  # running from source without bundled defaults

    os.makedirs(HOME_BCODER_DIR, exist_ok=True)
    current_ver = _get_package_version()
    version_file = os.path.join(HOME_BCODER_DIR, ".version")
    last_ver = open(version_file, encoding="utf-8").read().strip() if os.path.isfile(version_file) else ""

    # ── first run: copy everything missing ───────────────────────────────────
    bootstrapped = []
    for item in os.listdir(INSTALL_BCODER_DIR):
        src = os.path.join(INSTALL_BCODER_DIR, item)
        dst = os.path.join(HOME_BCODER_DIR, item)
        if not os.path.exists(dst):
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            bootstrapped.append(item)
    if bootstrapped:
        print(f"[1bcoder] initialized ~/.1bcoder/ — copied: {', '.join(sorted(bootstrapped))}")

    # ── upgrade: merge new entries in text files ──────────────────────────────
    if current_ver and current_ver != last_ver and last_ver:
        new_files = _copy_missing_files(INSTALL_BCODER_DIR, HOME_BCODER_DIR)
        if new_files:
            print(f"[1bcoder] updated ~/.1bcoder/ — new files: {', '.join(new_files)}")
        merge_files = ["aliases.txt", "profiles.txt"]
        merged = []
        for fname in merge_files:
            src = os.path.join(INSTALL_BCODER_DIR, fname)
            dst = os.path.join(HOME_BCODER_DIR, fname)
            if os.path.isfile(src) and os.path.isfile(dst):
                added = _merge_text_file(src, dst)
                if added:
                    merged.extend(f"{fname}:{k}" for k in added)
        if merged:
            print(f"[1bcoder] updated ~/.1bcoder/ — new entries: {', '.join(merged)}")

    # ── save current version ──────────────────────────────────────────────────
    if current_ver and current_ver != last_ver:
        with open(version_file, "w", encoding="utf-8") as f:
            f.write(current_ver)


def _load_profile(name):
    """Return list of (host, model, filename) for the named profile, or None if not found.
    Local .1bcoder/profiles.txt takes precedence over global."""
    for profiles_file in (PROFILES_FILE, GLOBAL_PROFILES_FILE):
        if not os.path.exists(profiles_file):
            continue
        with open(profiles_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                pname, _, rest = line.partition(":")
                if pname.strip() != name:
                    continue
                rest = rest.split("#")[0]
                workers = []
                for spec in rest.split():
                    parts = spec.split("|", 2)
                    if len(parts) == 3:
                        workers.append(tuple(parts))
                if workers:
                    return workers
    return None


def _list_profiles():
    """Return list of (name, workers, comment, source) for all profiles.
    Local overrides global for same name. source is 'local' or 'global'."""
    seen = {}
    result = []
    for profiles_file, source in ((PROFILES_FILE, "local"), (GLOBAL_PROFILES_FILE, "global")):
        if not os.path.exists(profiles_file):
            continue
        with open(profiles_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                pname, _, rest = line.partition(":")
                pname = pname.strip()
                comment = ""
                if "#" in rest:
                    rest, comment = rest.split("#", 1)
                    comment = comment.strip()
                workers = []
                for spec in rest.split():
                    parts = spec.split("|", 2)
                    if len(parts) == 3:
                        workers.append(tuple(parts))
                if pname not in seen:
                    seen[pname] = True
                    result.append((pname, workers, comment, source))
    return result


def _save_profile(name, workers, comment=""):
    """Append or replace a profile entry in local profiles.txt."""
    os.makedirs(BCODER_DIR, exist_ok=True)
    profiles_file = PROFILES_FILE
    # read existing lines, replace if name already exists
    lines = []
    replaced = False
    if os.path.exists(profiles_file):
        with open(profiles_file, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped and not stripped.startswith("#"):
                    pname, _, _ = stripped.partition(":")
                    if pname.strip() == name:
                        replaced = True
                        continue          # drop old entry
                lines.append(line)
    specs = " ".join(f"{h}|{m}|{fn}" for h, m, fn in workers)
    entry = f"{name}: {specs}"
    if comment:
        entry += f"  # {comment}"
    lines.append(entry + "\n")
    with open(profiles_file, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return replaced


def _load_script(path):
    if not path or not os.path.exists(path):
        return []
    # utf-8-sig: a BOM (PowerShell, Notepad) would hide the first line's "/" and
    # send the command to the model as chat
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.readlines()


def _save_script(lines, path):
    if not path:
        return
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)


# ── /script control flow: labels, GATE:, #POS resume pointer ──────────────────
# Replaces the old per-line [v] "done forever" markers, which are incompatible
# with loops (a loop body must be allowed to re-execute). #POS is a single
# resume-pointer line instead — same "interrupt, /model swap, resume" workflow,
# but loop-safe since it just means "next line to run", not "never run again".

_LABEL_RE = re.compile(r'^:(\w+)$')
_GATE_RE  = re.compile(r'^GATE:\s*([\w-]+)\((.*)\)\s*>\s*:(\w+)\s*$')
_POS_RE   = re.compile(r'^#POS:(\d+)\s*$')


def _content_lines(lines: list) -> list:
    """Strip a leading #POS:N header line, if present. pc always indexes into
    this content-only list, independent of whether #POS is present, so line
    numbers don't shift depending on run history."""
    if lines and _POS_RE.match(lines[0].rstrip("\n")):
        return lines[1:]
    return lines


def _load_pos(lines: list) -> int:
    """Read the resume pointer from a script's raw lines; 0 if absent."""
    if lines:
        m = _POS_RE.match(lines[0].rstrip("\n"))
        if m:
            return int(m.group(1))
    return 0


def _save_pos(content_lines: list, pc: int, path: str) -> None:
    """Persist content_lines back to path with a fresh #POS:{pc} header."""
    _save_script([f"#POS:{pc}\n"] + content_lines, path)


def _clear_pos(lines: list, path: str) -> None:
    """Strip any #POS header — script finished a full pass, ready to reuse
    (same intent as the old auto-reset-after-completion behavior)."""
    _save_script(_content_lines(lines), path)


def _build_label_map(content_lines: list) -> dict:
    """One pass over a script's content lines -> {label_name: line_index}.
    Labels may be referenced both forward and backward in the same script.
    A ":word" line inside a <<< … >>> block is prompt text, not a label."""
    label_map = {}
    i = 0
    while i < len(content_lines):
        line = content_lines[i].rstrip("\r\n")
        if _opens_block(line):
            close = _block_close(content_lines, i)
            i = (close if close is not None else len(content_lines)) + 1
            continue
        m = _LABEL_RE.match(line.strip())
        if m:
            label_map[m.group(1)] = i
        i += 1
    return label_map


# ── multi-line input: " \" goes on, " \t" opens the editor, <<< … >>> is a block ──
# Everywhere a line is read (the prompt, a script, a /command):
#   text \          a space and a backslash at the end: the line goes on with the
#                   next one (the backslash dropped, the line break kept; the next
#                   line's leading spaces dropped).  " \\" is a literal " \".
#   text \t         typed at the prompt: the text so far moves into the editor
#                   (/text), where every line can be edited.  " \\t" is literal.
#   header <<<      in a script: a block running to a ">>>" line (">>> -> var"
#   …               captures the result).  Its lines are taken as they are, with
#   >>>             their indentation; only {{name}} expands — no $ ~ @.  A bare
#                   block is one prompt to the model; "/var set p =<<<" sets p.

_BLOCK_OPEN     = "<<<"
_BLOCK_CLOSE_RE = re.compile(r'^\s*>>>\s*(?:->\s*(\w+))?\s*$')


def _continues(line: str) -> tuple:
    """(text, mode) of one line: mode None = complete, "cont" = goes on with the
    next line (" \\"), "edit" = move into the editor (" \\t")."""
    s = line.rstrip()
    if s == "\\":
        return "", "cont"
    if s == "\\t":
        return "", "edit"
    if s.endswith(" \\\\"):            # " \\" -> a literal " \"
        return s[:-1], None
    if s.endswith(" \\\\t"):           # " \\t" -> a literal " \t"
        return s[:-3] + "\\t", None
    if s.endswith(" \\"):
        return s[:-2].rstrip(), "cont"
    if s.endswith(" \\t"):
        return s[:-3].rstrip(), "edit"
    return s, None


def recipe_lines(entries: list) -> list:
    """Session history -> script lines. A command as it is (one of several lines goes on
    with " \\"); a question as it is, or as a <<< … >>> block when it spans lines or a script
    would read it as something else (a # comment, a :LABEL, a GATE:, a line that goes on)."""
    out = []
    for e in entries:
        e = e.rstrip()
        if not e.strip():
            continue
        if e.startswith("/"):
            lines = e.split("\n")
            out += [l + " \\" for l in lines[:-1]] + [lines[-1]]
        elif ("\n" in e or e.lstrip().startswith(("#", ":")) or _GATE_RE.match(e.strip())
              or _continues(e)[1] or _opens_block(e)):
            out += ["<<<"] + e.split("\n") + [">>>"]
        else:
            out.append(e)
    return out


_CTX_ROLE_RE = re.compile(r'^=== (user|assistant|system) ===\n', re.MULTILINE)
_CTX_TO_CMD = (
    (re.compile(r'^\[file: (.+?)(?: \(\d+ lines?\))?(?: — [^\]]*)?\]$'), "/read {}"),
    (re.compile(r'^\[ls: (.*)\]$'), "/ls {}"),
    (re.compile(r'^\[grep (.*)\]$'), "/grep {}"),
    (re.compile(r'^\[search_code: (.*)\]$'), "/search_code {}"),
    (re.compile(r'^\[diff: (.+) vs (.+)\]$'), "/diff {} {}"),
)


def recipe_from_ctx(text: str) -> list:
    """A saved context (/ctx save, /proj save) -> the script that builds it again, as far as
    the context tells: the questions as they were, a command from the header it left
    ([file: x] -> /read x, [ls: …], [grep …], [search_code: …], [diff: …]). Lost on the way,
    and marked with # lines: the /agent line (only its result is in the context; the agent's
    own commands are its own and are not replayed), /tree's arguments, any other header."""
    parts = _CTX_ROLE_RE.split(text)
    out = ["# rebuilt from a saved context — the questions as they were, the commands from what",
           "# they left in it; the # lines below mark what the context does not tell"]
    for role, body in zip(parts[1::2], parts[2::2]):
        body = body.strip()
        if role != "user" or not body:
            continue
        first = body.splitlines()[0].strip()
        if first.startswith(("[tool result:", "[tool skipped:")):
            continue                                   # an agent's own command
        for rx, cmd in _CTX_TO_CMD:
            m = rx.match(first)
            if m:
                out.append(cmd.format(*m.groups()))
                break
        else:
            m = re.match(r'^\[([\w-]+) result\]$', first)
            if m:
                out.append(f"# here the agent '{m.group(1)}' ran — its /agent line is not in the context")
            elif first.startswith("[") and first.endswith("]"):
                out.append(f"# here the context had {first} — no command for it")
            elif "├──" in body or "└──" in body:
                out += ["# here a /tree was added (its arguments are not in the context)", "/tree"]
            else:
                out += recipe_lines([body])
    return out


def _opens_block(line: str) -> bool:
    s = line.strip()
    return s.endswith(_BLOCK_OPEN) and not s.startswith("#")


def _block_close(content_lines: list, start: int):
    """Index of the ">>>" line closing the block opened at start, or None."""
    for j in range(start + 1, len(content_lines)):
        if _BLOCK_CLOSE_RE.match(content_lines[j].rstrip("\r\n")):
            return j
    return None


def _unclosed_block(content_lines: list):
    """1-based line number of a <<< never closed by >>>, or None."""
    i = 0
    while i < len(content_lines):
        if _opens_block(content_lines[i]):
            close = _block_close(content_lines, i)
            if close is None:
                return i + 1
            i = close
        i += 1
    return None


def _script_step(content_lines: list, pc: int) -> tuple:
    """The step starting at line pc -> (text, next_pc, literal, capture_var).
    One line, a run of " \\" lines joined, or a whole <<< … >>> block (literal)."""
    first = content_lines[pc].rstrip("\r\n")
    if _opens_block(first):
        close = _block_close(content_lines, pc)
        if close is None:
            raise ValueError(f"line {pc + 1}: {_BLOCK_OPEN} is never closed by >>>")
        header = first.rstrip()[:-len(_BLOCK_OPEN)].rstrip()
        body = "\n".join(l.rstrip("\r\n") for l in content_lines[pc + 1:close])
        text = f"{header}\n{body}" if header else body
        return text, close + 1, True, _BLOCK_CLOSE_RE.match(
            content_lines[close].rstrip("\r\n")).group(1)
    parts, j = [], pc
    while j < len(content_lines):
        line = content_lines[j].rstrip("\r\n")
        text, mode = _continues(line)
        if mode == "edit":              # the editor is for the prompt, not a script
            text = line.rstrip()
        parts.append(text if j == pc else text.lstrip())
        j += 1
        if mode != "cont":
            break
    return "\n".join(parts), j, False, None


def _script_header(path: str) -> list:
    """The help of a script or command: its leading # lines, without the "# "."""
    lines = []
    for raw in _content_lines(_load_script(path)):
        s = raw.rstrip("\r\n")
        if not s.startswith("#"):
            break
        lines.append(s[2:] if s.startswith("# ") else s[1:])
    return lines


def _split_gate_args(raw: str) -> list:
    """Quote-aware comma-split for a GATE(...) argument list — a comma inside
    a quoted argument does not split it, e.g. "'{{a}} in [1,2,3]'" stays one
    argument, not three. Each argument's outer matching quotes are stripped."""
    args, buf, quote = [], "", None
    for ch in raw:
        if quote:
            buf += ch
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf += ch
        elif ch == ",":
            args.append(buf.strip())
            buf = ""
        else:
            buf += ch
    if buf.strip():
        args.append(buf.strip())
    cleaned = []
    for a in args:
        if len(a) >= 2 and a[0] == a[-1] and a[0] in ("'", '"'):
            cleaned.append(a[1:-1])
        else:
            cleaned.append(a)
    return cleaned


def _apply_params(cmd_str: str, params: dict) -> str:
    """Replace {{key}} placeholders in a script step with param values.
    Empty-string values (unset /var sentinels) are skipped.
    """
    for key, value in params.items():
        if value:
            cmd_str = cmd_str.replace(f"{{{{{key}}}}}", value)
    return cmd_str


def _find_template_keys(steps: list) -> list:
    """Return sorted list of unique {{key}} placeholders found in script steps."""
    keys = set()
    for _, cmd in steps:
        keys.update(re.findall(r'\{\{(\w+)\}\}', cmd))
    return sorted(keys)


def _parse_script_apply_args(rest: str):
    """Parse /script apply arguments: returns (auto_yes, filename, params dict)."""
    import shlex
    try:
        tokens = shlex.split(rest)
    except ValueError:
        tokens = rest.split()
    auto_yes = False
    filename = None
    params = {}
    for token in tokens:
        if token == "-y":
            auto_yes = True
        elif "=" in token:
            key, _, value = token.partition("=")
            params[key.strip()] = value.strip()
        elif filename is None:
            filename = token
    return auto_yes, filename, params


def _list_command_files():
    """[(name, path)] of /command files — project .1bcoder/command/ over ~/.1bcoder/command/."""
    found = {}
    for d in (GLOBAL_COMMANDS_DIR, COMMANDS_DIR):          # project last: it wins
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".txt") and not f.startswith("_"):
                    found[f[:-4]] = os.path.join(d, f)
    return sorted(found.items())


def _list_script_files():
    """Return (global_plans, local_plans) — each a sorted list of (label, abs_path)."""
    def _scan(directory):
        if not os.path.isdir(directory):
            return []
        result = []
        for root, _, files in os.walk(directory):
            for f in sorted(files):
                if f.endswith(".txt"):
                    abs_path = os.path.join(root, f)
                    label = os.path.relpath(abs_path, directory)
                    result.append((label, abs_path))
        return result
    global_plans = _scan(GLOBAL_SCRIPTS_DIR)
    local_plans  = _scan(SCRIPTS_DIR)
    # hide global scripts that are overridden locally
    local_labels = {label for label, _ in local_plans}
    global_plans = [(l, p) for l, p in global_plans if l not in local_labels]
    return global_plans, local_plans


def _load_agent_script_file(path: str):
    """Parse .md or .txt file into (steps, context_text) for /agent plan <file>.

    === markers (alone on a line): text between consecutive === → one step each.
    .txt: each non-empty, non-comment, non-label, non-gate line → one step; no context.
          A leading #POS header and any :LABEL / GATE: lines are stripped first —
          agent plans don't support script branching, so those lines carry no step.
    .md:  numbered/bulleted list items → steps;
          ### Example / ### Summary sections (and other non-list ## headings) → context_text.

    Returns:
        steps        — list[str] of step strings
        context_text — str with Example/Summary sections (empty if none found)
    """
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except OSError as e:
        return [], ""

    # === separator — takes priority over all other parsing
    _STEP_MARKER = re.compile(r'^===\s*$', re.MULTILINE)
    if _STEP_MARKER.search(raw):
        parts = _STEP_MARKER.split(raw)
        steps = [p.strip() for p in parts if p.strip()]
        return steps, ""

    ext = os.path.splitext(path)[1].lower()

    if ext == ".txt":
        steps = []
        for line in _content_lines(raw.splitlines()):
            line = line.rstrip()
            stripped = line.strip()
            if not line or stripped.startswith("#") or _LABEL_RE.match(stripped) or _GATE_RE.match(stripped):
                continue
            steps.append(line)
        return steps, ""

    # .md — separate list items from context sections
    _MD_BOLD  = re.compile(r'\*\*(.+?)\*\*')
    _MD_CODE  = re.compile(r'`([^`]+)`')
    _HEADING  = re.compile(r'^#{1,6}\s+(.*)')
    _LIST_NUM = re.compile(r'^\d+\.\s+(.*)')
    _LIST_BUL = re.compile(r'^[-*]\s+(.*)')

    def _strip_md(text: str) -> str:
        text = _MD_BOLD.sub(r'\1', text)
        text = _MD_CODE.sub(r'\1', text)
        return text.strip()

    steps: list[str] = []
    context_parts: list[str] = []

    lines = raw.splitlines()
    i = 0
    in_code_fence = False
    current_section: str | None = None   # "step" | "context" | None
    current_buf: list[str] = []

    def _flush():
        nonlocal current_buf
        if not current_buf:
            return
        if current_section == "step":
            text = " ".join(s for s in current_buf if s).strip()
            if text:
                steps.append(_strip_md(text))
        elif current_section == "context":
            text = "\n".join(current_buf).rstrip()
            if text.strip():
                context_parts.append(text)
        current_buf = []

    while i < len(lines):
        line = lines[i]

        # track fenced code blocks
        if line.strip().startswith("```"):
            in_code_fence = not in_code_fence
            if current_section == "context":
                current_buf.append(line)
            i += 1
            continue

        if in_code_fence:
            if current_section == "context":
                current_buf.append(line)
            i += 1
            continue

        # heading line
        hm = _HEADING.match(line)
        if hm:
            _flush()
            heading = hm.group(1).strip().lower()
            if any(kw in heading for kw in ("example", "summary", "note", "result")):
                current_section = "context"
                current_buf = [line]   # keep heading in context
            else:
                current_section = None   # other headings: neither step nor context
            i += 1
            continue

        # numbered list item — always starts a new step (even inside context heading)
        nm = _LIST_NUM.match(line)
        if nm:
            _flush()
            current_section = "step"
            current_buf = [nm.group(1)]
            i += 1
            continue

        # bulleted list item
        bm = _LIST_BUL.match(line)
        if bm:
            if current_section == "context":
                # bullets inside context section (e.g. Summary) stay in context
                current_buf.append(line)
            elif current_section == "step":
                # sub-bullet: append to current step
                current_buf.append(bm.group(1))
            else:
                _flush()
                current_section = "step"
                current_buf = [bm.group(1)]
            i += 1
            continue

        # blank line ends a step but keeps context sections open
        if not line.strip():
            if current_section == "step":
                _flush()
                current_section = None
            elif current_section == "context":
                current_buf.append("")
            i += 1
            continue

        # regular text line
        if current_section in ("step", "context"):
            current_buf.append(line.strip())

        i += 1

    _flush()

    context_text = "\n".join(context_parts).strip()
    return steps, context_text


def _parse_plan_arg(raw: str):
    """Parse 'plan:' argument — comma-separated inline step list."""
    return [s.strip() for s in raw.split(',') if s.strip()], ""


def _parse_path_arg(raw: str) -> list:
    """Parse 'path:' argument — expand to sorted list of matching file paths."""
    import glob as _glob
    pattern = raw.strip()
    if os.path.isdir(pattern):
        files = []
        for root, _, fnames in os.walk(pattern):
            for fn in sorted(fnames):
                files.append(os.path.join(root, fn).replace("\\", "/"))
        return files
    files = sorted(_glob.glob(pattern, recursive=True))
    return [f.replace("\\", "/") for f in files]


def _parse_file_arg(raw: str):
    """Parse 'file:' argument — load plan steps from a file (=== separator required).

    Steps must be explicitly separated with === markers (alone on a line).
    If none are found, the file is returned as a single step after a warning —
    the user should review, add === markers between steps, and re-run.
    """
    token = raw.strip()
    path = token if os.path.isabs(token) else os.path.join(WORKDIR, token)
    if not os.path.isfile(path):
        print(f"[agent] file not found: {token}")
        return [], ""
    try:
        content = open(path, encoding="utf-8").read()
    except OSError as e:
        print(f"[agent] could not read {token}: {e}")
        return [], ""
    if re.search(r'^===\s*$', content, re.MULTILINE):
        steps, ctx = _load_agent_script_file(path)
        if not steps:
            print(f"[agent] warning: no steps found in {token}")
        return steps, ctx
    # no === markers — a plan the planning agent wrote: one step per "## N." heading;
    # a weaker model that wrote a plain "1." list instead still gets its steps
    steps, ctx = _split_numbered_headings(content)
    if not steps:
        steps, ctx = _split_numbered_headings(content, _STEP_LINE)
    if steps:
        return steps, ctx
    print(f"[agent] warning: {token} has no === separators and no numbered steps ('## 1.' or '1.').")
    print(f"        Mark the steps with '## 1.', '## 2.' … or put === between them")
    print(f"        before running. Proceeding with the whole file as a single step.")
    return [content.strip()], ""


# "## 1. step", and "## Step 1" / "## Step 1: step" — how qwen3 and granite head their steps
_STEP_HEADING = re.compile(r'^#{2,3}\s*(?:\d+[.)]\s+\S|step\s+\d+\b)', re.IGNORECASE)
_STEP_LINE = re.compile(r'^(?:\*\*)?\d+[.)]\s+\S')        # "1. step" at the line start
_OTHER_HEADING = re.compile(r'^#{1,6}\s')


def _split_numbered_headings(content: str, step_re=_STEP_HEADING):
    """Plan text → (steps, context) by '## N.' headings (the planning agent's format),
    or by plain '1.' lines at the line start with step_re=_STEP_LINE.

    A step is its heading and every line up to the next heading. The rest — text before
    the first step (goal, why, files, how to check) and any other heading after it
    (### Summary, ## Verification) — is context, given to the agent once as [plan context].
    No '## N.' heading at all → ([], "")."""
    steps, ctx, buf, in_step, fence = [], [], [], False, False

    def _flush():
        text = "\n".join(buf).strip()
        if text:
            (steps if in_step else ctx).append(text)
        buf.clear()

    for line in content.splitlines():
        if line.strip().startswith("```"):
            fence = not fence
        elif not fence and (_OTHER_HEADING.match(line) or step_re.match(line)):
            _flush()
            in_step = bool(step_re.match(line))
        buf.append(line)
    _flush()
    # a step written twice (qwen3:1.7b wrote its 4 steps under "Steps" and again under
    # "Implementation Plan") runs once: the same name after the number = the same step
    seen, unique = set(), []
    for s in steps:
        key = " ".join(re.sub(r'^[#*\s]*(?:step\s+)?\d+[.):]?\s*', '', s.splitlines()[0],
                              flags=re.IGNORECASE).lower().split())
        if not key:                                    # "## Step 2" with no name: its text is the step
            key = " ".join(s.splitlines()[1:]).lower()
        if key not in seen:
            seen.add(key)
            unique.append(s)
    return (unique, "\n\n".join(ctx)) if unique else ([], "")


# ── MCP client ─────────────────────────────────────────────────────────────────

class MCPClient:
    """Minimal MCP client over stdio using LSP-style Content-Length framing."""

    def __init__(self, cmd: str, cwd: str | None = None):
        self.proc = subprocess.Popen(
            cmd, shell=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
        )
        self._id = 0
        self._lock = threading.Lock()
        self._stderr_buf: list[str] = []
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        # give the process a moment to start, then check it's alive
        import time; time.sleep(0.5)
        if self.proc.poll() is not None:
            raise RuntimeError(
                f"process exited immediately (code {self.proc.returncode}): "
                f"{self._last_err() or 'command not found or crashed'}"
            )
        self._rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "1bcoder", "version": "1.0"},
        })
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _drain_stderr(self):
        for line in self.proc.stderr:
            self._stderr_buf.append(line.decode(errors="replace").rstrip())

    def _last_err(self) -> str:
        return "\n".join(self._stderr_buf[-5:]) if self._stderr_buf else ""

    def _send(self, msg: dict):
        line = json.dumps(msg) + "\n"
        self.proc.stdin.write(line.encode())
        self.proc.stdin.flush()

    def _recv(self) -> dict:
        while True:
            raw = self.proc.stdout.readline()
            if not raw:
                raise RuntimeError(self._last_err() or "server process exited")
            line = raw.decode().strip()
            if line:
                return json.loads(line)

    def _rpc(self, method: str, params=None) -> dict:
        self._id += 1
        req_id = self._id
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params:
            msg["params"] = params
        with self._lock:
            self._send(msg)
            while True:
                data = self._recv()
                if data.get("id") == req_id:
                    if "error" in data:
                        raise RuntimeError(data["error"].get("message", "MCP error"))
                    return data.get("result", {})

    def list_tools(self) -> list:
        return self._rpc("tools/list").get("tools", [])

    def call_tool(self, name: str, arguments: dict = None) -> str:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        return "\n".join(
            c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"
        )

    def close(self):
        try:
            self.proc.terminate()
        except Exception:
            pass


# ── map partial-index helpers ──────────────────────────────────────────────────

def _split_identifier(name: str) -> list:
    """Split any identifier form into lowercase subwords.

    Handles: camelCase, PascalCase, snake_case, UPPER_SNAKE_CASE, kebab-case,
    and mixed forms like RuleINDEX or HTTP2Request.

    Examples:
        RuleIndex     → ['rule', 'index']
        rule_index    → ['rule', 'index']
        RULE_INDEX    → ['rule', 'index']
        HTTPRequest   → ['http', 'request']
        rule-index    → ['rule', 'index']
    Returns deduplicated list preserving order.
    """
    # split on _ and -
    parts = re.split(r'[_\-]+', name)
    result = []
    for part in parts:
        if not part:
            continue
        # insert boundary before a run of uppercase followed by uppercase+lowercase
        # e.g. HTTPRequest → HTTP_Request
        s = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1_\2', part)
        # insert boundary between lowercase/digit and uppercase
        # e.g. ruleIndex → rule_Index
        s = re.sub(r'([a-z\d])([A-Z])', r'\1_\2', s)
        result.extend(w.lower() for w in s.split('_') if len(w) >= 2)
    # deduplicate preserving order
    seen: dict = {}
    for w in result:
        seen.setdefault(w, None)
    return list(seen)


def _path_to_seg_name(rel_path: str) -> str:
    """Convert a relative path to a segment map filename.
    'sonar_core/src/it/java/org/sonar/core/util' → 'map_sonar_core_src_it_java_org_sonar_core_util.txt'
    """
    safe = rel_path.replace("\\", "/").strip("/")
    safe = re.sub(r"[/\\]+", "_", safe)
    safe = re.sub(r"[^a-zA-Z0-9_]", "_", safe)
    return f"map_{safe}.txt"


def _adjust_map_paths(map_text: str, rel_prefix: str) -> str:
    """Prepend rel_prefix to all file paths in a partial map.

    Adjusts:
    - non-indented block header lines (the file paths)
    - 'links  → target' paths inside indented lines
    Leaves the comment header line unchanged.
    """
    prefix = rel_prefix.replace("\\", "/").rstrip("/")
    links_re = re.compile(r"^(  links\s+→\s+)(\S+)(.*)", re.DOTALL)
    result = []
    for line in map_text.splitlines(keepends=True):
        s = line.rstrip("\r\n")
        if not s or s.startswith("#"):
            result.append(line)
        elif not s[0].isspace():
            result.append(f"{prefix}/{s}\n")
        else:
            m = links_re.match(s)
            if m:
                result.append(f"{m.group(1)}{prefix}/{m.group(2)}{m.group(3)}\n")
            else:
                result.append(line)
    return "".join(result)


def _map_patch_remove(map_path: str, rel_prefix: str) -> int:
    """Remove all file blocks from map.txt whose path starts with rel_prefix.
    Returns the number of file blocks removed.
    """
    prefix = rel_prefix.replace("\\", "/").rstrip("/")
    with open(map_path, "r", encoding="utf-8") as f:
        content = f.read()
    # Split on the double-newline that separates file blocks.
    # Format: "# header\n\nfile1.py\n  defines...\n\nfile2.py\n..."
    sep = "\n\n"
    first_sep = content.find(sep)
    if first_sep == -1:
        return 0
    header = content[: first_sep + len(sep)]
    body   = content[first_sep + len(sep):]
    blocks = body.split(sep)
    kept, removed = [], 0
    for block in blocks:
        if not block.strip():
            continue
        first_line = block.split("\n")[0].replace("\\", "/").strip()
        if first_line == prefix or first_line.startswith(prefix + "/"):
            removed += 1
        else:
            kept.append(block)
    new_content = header + sep.join(kept)
    if kept and not new_content.endswith("\n"):
        new_content += "\n"
    with open(map_path, "w", encoding="utf-8") as f:
        f.write(new_content)
    return removed


# ── command fixer ──────────────────────────────────────────────────────────────

_KNOWN_CMDS = [
    "/read", "/readln", "/smartread", "/sec", "/view", "/insert", "/insert_code", "/edit", "/edit_code",
    "/replace_def", "/add_def", "/watch",
    "/save", "/save_code", "/write", "/run", "/script", "/mcp",
    "/parallel", "/patch", "/patch_code", "/fix", "/fim", "/fimctx", "/bkup", "/diff", "/agent", "/tree",
    "/ls", "/mkdir",
    "/find", "/grep", "/tail", "/map", "/ctx", "/dual", "/think", "/format", "/param", "/model",
    "/host", "/help", "/?", "/search_code", "/init", "/clear", "/stats", "/exit",
    "/prompt", "/proc", "/team", "/var", "/config", "/alias",
    "/doc", "/tempctx", "/proj", "/note", "/command", "/text", "/role", "/ask", "/translate",
    "/web", "/flow", "/visual", "/profile", "/switch", "/rag", "/jev", "/loop", "/ade",
]

# file_idx : position of the file-path argument (None = no file arg)
# kw_idx   : position of the subcommand / keyword token (None = no keyword check)
# keywords : valid values for that token
#
# The plain (non-"_code") entries below keep their historic 'code' keyword
# spec unchanged — legacy syntax stays supported, see chat.py's _cmd_save /
# _cmd_insert / _cmd_edit / _cmd_patch. Each "_code" sibling has no keyword
# to fix (the command name itself replaces it) and MUST be listed here as
# its own exact entry in _KNOWN_CMDS — without it, _fuzzy_fix's difflib step
# (cutoff=0.65) mis-"corrects" e.g. "/save_code" back to "/save" (ratio
# 2*5/15 = 0.667), silently breaking the command.
_CMD_SPEC = {
    "/read":     dict(file_idx=1, kw_idx=None, keywords=[]),
    "/readln":   dict(file_idx=1, kw_idx=None, keywords=[]),
    "/smartread": dict(file_idx=1, kw_idx=None, keywords=[]),
    "/view":     dict(file_idx=1, kw_idx=None, keywords=[]),
    "/insert":   dict(file_idx=1, kw_idx=3,    keywords=["code"]),
    "/insert_code": dict(file_idx=1, kw_idx=None, keywords=[]),
    "/replace_def": dict(file_idx=1, kw_idx=None, keywords=[]),
    "/add_def":  dict(file_idx=1, kw_idx=None, keywords=[]),
    "/edit":     dict(file_idx=1, kw_idx=None, keywords=[]),
    "/edit_code": dict(file_idx=1, kw_idx=None, keywords=[]),
    "/save":     dict(file_idx=1, kw_idx=None, keywords=["code", "overwrite",
                      "append-above", "append-below", "add-suffix"]),
    "/save_code": dict(file_idx=1, kw_idx=None, keywords=["overwrite",
                      "append-above", "append-below", "add-suffix"]),
    "/patch":    dict(file_idx=1, kw_idx=None, keywords=["code"]),
    "/patch_code": dict(file_idx=1, kw_idx=None, keywords=[]),
    "/ls":       dict(file_idx=1, kw_idx=None, keywords=[]),
    "/mkdir":    dict(file_idx=1, kw_idx=None, keywords=[]),
    "/fix":      dict(file_idx=1, kw_idx=None, keywords=[]),
    "/bkup":     dict(file_idx=2, kw_idx=1,    keywords=["save", "restore"]),
    "/diff":     dict(file_idx=1, kw_idx=None, keywords=[]),
    "/agent":    dict(file_idx=None, kw_idx=1, keywords=["advance", "ask", "fill", "planning"]),
    "/ctx":      dict(file_idx=None, kw_idx=1, keywords=["clear", "cut", "compact", "save", "load", "savepoint", "compose", "list"]),
    "/tempctx":      dict(file_idx=None, kw_idx=1, keywords=["clear", "cut", "compact"]),    
    "/think":    dict(file_idx=None, kw_idx=1, keywords=["include", "exclude", "show", "hide"]),
    "/dual":     dict(file_idx=None, kw_idx=1, keywords=["on", "off"]),
    "/script":     dict(file_idx=None, kw_idx=1, keywords=[
                      "list", "help", "open", "create", "show", "run", "add",
                      "clear", "reset", "reapply", "refresh", "apply"]),
    "/map":      dict(file_idx=None, kw_idx=1, keywords=["index", "find", "trace", "deps", "diff", "idiff", "keyword"]),
    "/prompt":   dict(file_idx=None, kw_idx=1, keywords=["save", "load", "list", "delete"]),
    "/proc":     dict(file_idx=None, kw_idx=1, keywords=["list", "run", "help", "on", "off", "new"]),
    "/team":     dict(file_idx=None, kw_idx=1, keywords=["list", "show", "new", "run"]),
    "/var":      dict(file_idx=None, kw_idx=1, keywords=["set", "get", "del", "def", "extract", "save", "load"]),
    "/config":   dict(file_idx=None, kw_idx=1, keywords=["save", "load", "show", "auto", "del"]),
    "/proj":     dict(file_idx=None, kw_idx=1, keywords=["set", "status", "list", "save", "load", "show", "find", "keyword", "file", "index"]),
    "/alias":    dict(file_idx=None, kw_idx=1, keywords=["save", "clear"]),
    "/note":     dict(file_idx=None, kw_idx=1, keywords=["def", "fact", "keyword", "list", "term", "search", "load"]),
    "/doc":      dict(file_idx=None, kw_idx=1, keywords=["list"]),
    "/translate": dict(file_idx=None, kw_idx=1, keywords=["setup", "on", "off", "status", "last"]),
    "/visual":    dict(file_idx=None, kw_idx=1, keywords=["setup", "status", "explain"]),
    "/web":       dict(file_idx=None, kw_idx=1, keywords=["search", "fetch", "engine"]),
    "/flow":      dict(file_idx=None, kw_idx=1, keywords=["list"]),
    "/profile":   dict(file_idx=None, kw_idx=1, keywords=["list", "show", "add", "save"]),
    "/switch":    dict(file_idx=None, kw_idx=1, keywords=["restore", "profile"]),
    "/rag":       dict(file_idx=None, kw_idx=1, keywords=["index", "search", "list", "add", "remove", "init", "ingest", "status"]),
    "/stats":     dict(file_idx=None, kw_idx=1, keywords=["reset", "save"]),
    # /role also accepts freeform persona text as its argument (like /ask), not
    # just these five subcommands — cutoff=0.6 in _fuzzy_fix keeps this from
    # misfiring on ordinary persona openers ("You are…", "Act as…").
    "/role":      dict(file_idx=None, kw_idx=1, keywords=["show", "clear", "save", "list", "load"]),
}


def _fuzzy_fix(token: str, candidates: list, cutoff: float = 0.65) -> str | None:
    """Return best match from candidates, or None if nothing close enough."""
    # 1. exact
    if token in candidates:
        return None
    # 2. prefix (unambiguous)
    prefix = [c for c in candidates if c.startswith(token)]
    if len(prefix) == 1:
        return prefix[0]
    # 3. edit distance
    matches = difflib.get_close_matches(token, candidates, n=1, cutoff=cutoff)
    return matches[0] if matches else None


_FIX_SKIP_DIRS = {"node_modules", "__pycache__", "venv", "target", "build", "dist"}
_FIX_SUFFIX_DEPTH = 4


def _find_below(start: str, parts: list) -> str | None:
    """parts (a/b) found deeper under start (src/a/b): the shallowest such path, relative to start."""
    hits = []
    base_depth = os.path.normpath(start).count(os.sep)
    for root, dirs, files in os.walk(start):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _FIX_SKIP_DIRS]
        if os.path.normpath(root).count(os.sep) - base_depth >= _FIX_SUFFIX_DEPTH:
            dirs[:] = []
        if (parts[0] in dirs or parts[0] in files) and os.path.exists(os.path.join(root, *parts)):
            hits.append(os.path.relpath(os.path.join(root, *parts), start).replace("\\", "/"))
    hits.sort(key=lambda p: (p.count("/"), p))
    return hits[0] if hits else None


def _fix_path(path: str) -> str | None:
    """A missing path fixed segment by segment; None when it exists or cannot be fixed.

    The part that exists stays as it is. The first missing segment is fixed alone:
    first the rest of the path is looked for deeper under the last existing folder
    (sqlfluff/rules → src/sqlfluff/rules), else that one segment is fuzzy-matched
    among the names in its folder, and so on for each segment after it. One segment
    that matches nothing → no fix at all (a whole path is never swapped for a look-alike:
    sqlfluff/rules once became sqlfluffrs)."""
    if not path or os.path.exists(path):
        return None
    p = path.replace("\\", "/")
    lead = "/" if p.startswith("/") else ""
    parts = [s for s in p.split("/") if s not in ("", ".")]
    if not parts or ".." in parts:
        return None
    start = lead or "."
    i = 0
    while i < len(parts) and os.path.exists(os.path.join(start, *parts[:i + 1])):
        i += 1
    kept = parts[:i]
    here = os.path.join(start, *kept)
    deeper = _find_below(here, parts[i:])
    if deeper:
        return lead + "/".join(kept + [deeper])
    fixed = list(kept)
    for seg in parts[i:]:
        try:
            names = [e.name for e in os.scandir(here)]
        except OSError:
            return None
        new = seg if seg in names else _fuzzy_fix(seg, names, cutoff=0.65)
        if not new:
            return None
        fixed.append(new)
        here = os.path.join(here, new)
    return lead + "/".join(fixed)


def fix_command(cmd: str, auto: bool = False, extra_cmds: list | None = None,
                dynamic_kw: dict | None = None) -> str:
    """Check a 1bcoder command for common typos and fix them.

    Checks: command name, file path, subcommand/keyword, dynamic names (flows/procs/scripts/hooks).
    auto=True  — fix silently with a yellow warning (agent mode).
    auto=False — show the fix and ask Y/n (human mode).
    extra_cmds — additional command names to consider (e.g. active aliases).
    dynamic_kw — {cmd_root: [valid_names]} for /flow, /proc, /script, /hook.
    Returns the (possibly corrected) command string.
    """
    if not cmd.startswith("/"):
        return cmd

    tokens = cmd.split()
    fixes  = {}   # token_index → (original, corrected)

    # 1. command name
    cmd_name  = tokens[0]
    all_cmds  = _KNOWN_CMDS + (extra_cmds or [])
    fixed_name = _fuzzy_fix(cmd_name, all_cmds, cutoff=0.65)
    if fixed_name:
        fixes[0] = (tokens[0], fixed_name)
        tokens[0] = fixed_name
    cmd_root = tokens[0]

    spec = _CMD_SPEC.get(cmd_root)
    if spec:
        # 2. file path — skip for output commands where file need not exist yet
        #    also skip @ picker tokens (they are not real paths yet)
        fi = spec["file_idx"]
        if fi is not None and len(tokens) > fi and cmd_root not in ("/save", "/save_code"):
            if not tokens[fi].startswith("@"):
                fixed_path = _fix_path(tokens[fi])
                if fixed_path:
                    fixes[fi] = (tokens[fi], fixed_path)
                    tokens[fi] = fixed_path

        # 3. keyword / subcommand
        ki = spec["kw_idx"]
        kws = spec["keywords"]
        if ki is not None and kws and len(tokens) > ki:
            tok = tokens[ki].lower()
            if tokens[ki].startswith("@"):
                pass  # @ picker token — not a keyword
            # For /insert kw_idx=3: only fix if it looks like "code" (short word),
            # not if it's inline content like "SET_SLEEP_DELAY = 10"
            elif cmd_root == "/insert" and ki == 3 and len(tokens[ki]) > 6:
                pass  # long token → treat as inline text, not a keyword
            else:
                fixed_kw = _fuzzy_fix(tok, kws, cutoff=0.6)
                if fixed_kw and fixed_kw != tok:
                    fixes[ki] = (tokens[ki], fixed_kw)
                    tokens[ki] = fixed_kw

        # 4. for /save and /patch: also check LAST token for "code" keyword
        # (/save_code shares this slot to typo-fix its mode flag, e.g.
        # "owerwrite" -> "overwrite" — it has no "code" keyword to fix, its
        # keywords list is mode flags only, see _CMD_SPEC above)
        # Use prefix-only matching (no difflib) to avoid false positives on hint words
        # e.g. "model" would fuzzy-match "code" — prefix won't trigger on it
        if cmd_root in ("/save", "/save_code", "/patch") and len(tokens) > 2:
            last_i = len(tokens) - 1
            if last_i not in fixes and last_i != spec.get("file_idx"):
                if not tokens[last_i].startswith("@"):
                    tok = tokens[last_i].lower()
                    prefix_matches = [k for k in kws if k.startswith(tok)]
                    if len(prefix_matches) == 1 and prefix_matches[0] != tok:
                        fixes[last_i] = (tokens[last_i], prefix_matches[0])
                        tokens[last_i] = prefix_matches[0]

    # 5. dynamic names: /flow <name>, /proc run/on <name>, /script run <name>, /hook before/after <cmd> <script>
    if dynamic_kw and cmd_root in dynamic_kw:
        names = dynamic_kw[cmd_root]
        name_idx = None
        if cmd_root == "/flow":
            # index 1 is the flow name, unless it's a meta-subcommand
            if len(tokens) > 1 and tokens[1] not in ("list", "help"):
                name_idx = 1
        elif cmd_root in ("/proc", "/script"):
            if len(tokens) > 3 and tokens[1] == "gate" and tokens[2] in ("on", "off"):
                name_idx = 3
            elif len(tokens) > 2 and tokens[1] in ("run", "on", "before", "help", "show", "open"):
                name_idx = 2
        elif cmd_root == "/hook":
            if len(tokens) > 3 and tokens[1] in ("before", "after"):
                name_idx = 3
        elif cmd_root == "/command":
            if len(tokens) > 2 and tokens[1] == "help":
                name_idx = 2
            elif len(tokens) > 1 and not tokens[1].isdigit():
                name_idx = 1
        if name_idx is not None and name_idx not in fixes and len(tokens) > name_idx:
            tok = tokens[name_idx]
            if not tok.startswith("-") and not tok.startswith("@"):
                fixed_name = _fuzzy_fix(tok, names, cutoff=0.65)
                if fixed_name:
                    fixes[name_idx] = (tok, fixed_name)
                    tokens[name_idx] = fixed_name

    if not fixes:
        return cmd

    # Rebuild command, preserving inline text after token[2] for /insert
    if cmd_root == "/insert":
        m = re.match(r"(\S+\s+\S+\s+\S+)(.*)", cmd, re.DOTALL)
        if m:
            prefix = " ".join(tokens[:3])
            fixed_cmd = prefix + m.group(2)
        else:
            fixed_cmd = " ".join(tokens)
    elif "\n" in cmd:
        # a multi-line command (" \" or <<< … >>>): swap the fixed words in place,
        # keeping every line break and indentation
        pieces = re.split(r'(\s+)', cmd)
        for i, (_, new) in fixes.items():
            if 2 * i < len(pieces):
                pieces[2 * i] = new
        fixed_cmd = "".join(pieces)
    else:
        fixed_cmd = " ".join(tokens)

    # Report
    label = "[fix]" if auto else "[fix?]"
    summary = "  |  ".join(f"{o} → {n}" for _, (o, n) in sorted(fixes.items()))
    _warn(f"{label} {summary}")
    _info(f"       {fixed_cmd}")

    if not auto:
        try:
            ans = _input("  apply? [Y/n]: ").strip().lower()
            if ans in ("n", "no"):
                return cmd
        except (EOFError, KeyboardInterrupt):
            return cmd

    return fixed_cmd


# ── CLI (--cli mode) ───────────────────────────────────────────────────────────


class CoderCLI:
    """Plain terminal REPL — no Textual, no widgets. Works in any shell or IDE terminal."""

    SEP = "─" * 40

    def _load_model_meta(self) -> None:
        """Fetch and cache model disk size, quantization, and native context window.

        Ollama  → /api/tags (size + quant) + /api/show (native num_ctx)
        OpenAI  → static lookup table for context; size stays None
        """
        self._meta_size: str | None = None
        self._meta_quant: str | None = None
        self._meta_ctx: int | None = None

        if self.provider == "ollama":
            try:
                resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
                resp.raise_for_status()
                for m in resp.json().get("models", []):
                    if m.get("name") == self.model:
                        if m.get("size"):
                            self._meta_size = _fmt_size(m["size"])
                        det = m.get("details", {})
                        q = det.get("quantization_level", "")
                        self._meta_quant = q[:6] or None
                        break
            except Exception:
                pass
            try:
                resp = requests.post(
                    f"{self.base_url}/api/show",
                    json={"model": self.model}, timeout=5,
                )
                resp.raise_for_status()
                data = resp.json()
                # model_info key varies by architecture; find any *context_length key
                ctx = None
                for key, val in data.get("model_info", {}).items():
                    if "context_length" in key:
                        ctx = int(val)
                        break
                # fallback: parse modelfile for PARAMETER num_ctx
                if ctx is None:
                    for line in data.get("modelfile", "").splitlines():
                        parts = line.split()
                        if len(parts) >= 3 and parts[0] == "PARAMETER" and parts[1] == "num_ctx":
                            ctx = int(parts[2])
                            break
                self._meta_ctx = ctx
            except Exception:
                pass

        elif self.provider == "openai":
            # static lookup for known OpenAI models (matched by prefix)
            for prefix, ctx in _OPENAI_CTX.items():
                if self.model.startswith(prefix):
                    self._meta_ctx = ctx
                    break
            # OpenAI-compatible local servers (LMStudio etc.) may expose extra fields
            if self._meta_ctx is None:
                try:
                    resp = requests.get(f"{self.base_url}/v1/models", timeout=5)
                    resp.raise_for_status()
                    for m in resp.json().get("data", []):
                        if m.get("id") == self.model:
                            ctx = m.get("context_length") or m.get("max_context_length")
                            if ctx:
                                self._meta_ctx = int(ctx)
                            break
                except Exception:
                    pass

        if self._meta_ctx:
            self.num_ctx = self._meta_ctx

    def _evict_kv_cache(self) -> None:
        """Unload the model from Ollama to evict the KV cache.

        Sends keep_alive=0 with no prompt — Ollama unloads the model immediately.
        The next request will reload the model with a completely clean KV cache.
        Ollama-only; prints a warning for other providers.
        """
        if self.provider != "ollama":
            print("[kv] KV eviction is Ollama-only (current provider: openai)")
            return
        try:
            resp = requests.post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "keep_alive": 0},
                timeout=10,
            )
            resp.raise_for_status()
            print(f"[kv] model '{self.model}' unloaded — KV cache cleared")
        except Exception as e:
            print(f"[kv] failed to evict: {e}")

    def _short_model(self) -> str:
        """Truncate model name to fit a narrow terminal.

        lucasmg/deepseek-r1-8b:latest  → deepseek-r1:lates
        deepseek-coder:6.7b-instruct   → deepseek-c:6.7b-
        gemma3:1b                       → gemma3:1b
        """
        name = self.model
        if "/" in name:
            name = name.rsplit("/", 1)[1]
        if ":" in name:
            left, right = name.split(":", 1)
        else:
            left, right = name, ""
        left  = left[:10]
        right = right[:5]
        return f"{left}:{right}" if right else left

    def _file_picker(self, subdir: str = ".") -> dict:
        """Walk directory tree, number files only. Returns {n: path}."""
        mapping = {}
        counter = [1]
        SKIP = {'.git', '__pycache__', 'node_modules', '.venv', 'venv', '.mypy_cache'}

        def walk(path: str, prefix: str = ""):
            try:
                entries = sorted(os.scandir(path), key=lambda e: (e.is_file(), e.name.lower()))
            except PermissionError:
                return
            entries = [e for e in entries if e.name not in SKIP]
            for i, entry in enumerate(entries):
                last = i == len(entries) - 1
                connector = "└── " if last else "├── "
                ext       = "    " if last else "│   "
                if entry.is_dir():
                    print(f"  {prefix}{connector}{_DIM}{entry.name}/{_R}")
                    walk(entry.path, prefix + ext)
                else:
                    n = counter[0]
                    mapping[n] = entry.path
                    counter[0] += 1
                    print(f"  {prefix}{connector}[{n}] {entry.name}")

        walk(subdir)
        return mapping

    def _resolve_at(self, user_input: str) -> str | None:
        """Replace the first @[dir] token (not @/) with a file path chosen from a tree picker."""
        m = re.search(r'@(?!/)(\S*)', user_input)
        if not m:
            return user_input
        subdir = m.group(1) or "."
        if not os.path.isdir(subdir):
            print(f"[picker] not a directory: {subdir}")
            return None
        mapping = self._file_picker(subdir)
        if not mapping:
            print("[picker] no files found")
            return None
        try:
            raw = _input("pick: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not raw:
            return None
        try:
            n = int(raw)
        except ValueError:
            print(f"[picker] expected a number, got: {raw}")
            return None
        path = mapping.get(n)
        if path is None:
            print(f"[picker] no file #{n}")
            return None
        return user_input[:m.start()] + path + user_input[m.end():]

    def _dir_picker(self, subdir: str = ".") -> dict:
        """Print a numbered tree of directories under subdir. Returns {n: dir_path}."""
        mapping: dict = {0: subdir}
        counter = [1]
        SKIP = {'.git', '__pycache__', 'node_modules', '.venv', 'venv', '.mypy_cache'}
        print(f"  [0] {_DIM}./{_R}  (current directory)")

        def walk(path: str, prefix: str = ""):
            try:
                entries = sorted(os.scandir(path), key=lambda e: e.name.lower())
            except PermissionError:
                return
            dirs = [e for e in entries if e.is_dir() and e.name not in SKIP]
            for i, entry in enumerate(dirs):
                last = i == len(dirs) - 1
                connector = "└── " if last else "├── "
                ext       = "    " if last else "│   "
                n = counter[0]
                mapping[n] = entry.path.replace("\\", "/")
                counter[0] += 1
                print(f"  {prefix}{connector}[{n}] {_DIM}{entry.name}/{_R}")
                walk(entry.path, prefix + ext)

        walk(subdir)
        return mapping

    def _resolve_at_dir(self, user_input: str) -> str | None:
        """Replace all @/suffix tokens with chosen_dir/suffix using a directory picker."""
        matches = list(re.finditer(r'@/(\S*)', user_input))
        if not matches:
            return user_input
        mapping = self._dir_picker(".")
        try:
            raw = _input("pick dir: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not raw:
            return None
        try:
            n = int(raw)
        except ValueError:
            print(f"[picker] expected a number, got: {raw}")
            return None
        chosen = mapping.get(n)
        if chosen is None:
            print(f"[picker] no directory #{n}")
            return None
        chosen = chosen.rstrip("/")
        result = user_input
        for m in reversed(matches):
            suffix = m.group(1)
            replacement = (chosen + "/" + suffix) if suffix else chosen
            result = result[:m.start()] + replacement + result[m.end():]
        return result

    def _resolve_at_profile(self, user_input: str) -> str | None:
        """Replace @p token with a profile name chosen from a picker."""
        m = re.search(r'@p\b', user_input)
        if not m:
            return user_input
        profiles = _list_profiles()
        if not profiles:
            print("[picker] no profiles found")
            return None
        for i, (pname, wlist, comment, source) in enumerate(profiles, 1):
            tag = f"  # {comment}" if comment else ""
            print(f"  {i}. {pname} ({source}){tag}")
            for host, model, outfile in wlist:
                print(f"        {host}  |  {model}  |  {outfile}")
        try:
            raw = _input("pick profile: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not raw:
            return None
        try:
            n = int(raw)
        except ValueError:
            print(f"[picker] expected a number, got: {raw}")
            return None
        if not (1 <= n <= len(profiles)):
            print(f"[picker] no profile #{n}")
            return None
        chosen = profiles[n - 1][0]
        return user_input[:m.start()] + chosen + user_input[m.end():]

    def _resolve_at_rag(self, user_input: str) -> str | None:
        """Replace @r token with a RAG project path chosen from a picker."""
        m = re.search(r'@r\b', user_input)
        if not m:
            return user_input
        rag_file = os.path.join(os.path.expanduser("~"), ".1bcoder", "rag_projects.txt")
        local_file = os.path.join(".1bcoder", "rag_projects.txt")
        projects: list[tuple[str, str]] = []
        for pfile in [local_file, rag_file]:
            if not os.path.exists(pfile):
                continue
            with open(pfile, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "#" in line:
                        line = line.partition("#")[0].strip()
                    if ":" not in line:
                        continue
                    name, _, path = line.partition(":")
                    name, path = name.strip(), path.strip()
                    if name and path:
                        projects.append((name, path))
            break
        if not projects and os.path.exists(rag_file):
            with open(rag_file, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "#" in line:
                        line = line.partition("#")[0].strip()
                    if ":" not in line:
                        continue
                    name, _, path = line.partition(":")
                    name, path = name.strip(), path.strip()
                    if name and path:
                        projects.append((name, path))
        if not projects:
            print("[picker] no RAG projects registered. Use: /rag add <name>")
            return None
        for i, (name, path) in enumerate(projects, 1):
            exists = "[ok]" if os.path.isdir(path) else "[!]"
            print(f"  {i}. {name}  {exists}  {path}")
        try:
            raw = _input("pick project: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if not raw:
            return None
        try:
            n = int(raw)
        except ValueError:
            print(f"[picker] expected a number, got: {raw}")
            return None
        if not (1 <= n <= len(projects)):
            print(f"[picker] no project #{n}")
            return None
        _, chosen_path = projects[n - 1]
        return user_input[:m.start()] + f'--path {chosen_path}' + user_input[m.end():]

    def _autosave_prompt(self) -> None:
        """Ask user whether to save context; save to .1bcoder/autosave/ if confirmed."""
        if not self.messages:
            return
        try:
            ans = _input("Save context before action? [Y/n] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if ans == "n":
            return
        import datetime as _dt
        stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        save_dir = os.path.join(
            BCODER_DIR if os.path.isdir(BCODER_DIR) else HOME_BCODER_DIR,
            "autosave"
        )
        os.makedirs(save_dir, exist_ok=True)
        fpath = os.path.join(save_dir, f"{stamp}.txt")
        with open(fpath, "w", encoding="utf-8") as f:
            for msg in self.messages:
                f.write(f"=== {msg['role']} ===\n{msg['content']}\n\n")
        print(f"[autosave] context saved → {fpath}")

    def _do_autosave(self) -> None:
        """Silently save context after every response. Creates autosave file if no path set."""
        if not self._ctx_autosave_enabled or not self.messages:
            return
        if self._ctx_autosave_path is None:
            import datetime as _dt
            stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            save_dir = os.path.join(
                BCODER_DIR if os.path.isdir(BCODER_DIR) else HOME_BCODER_DIR,
                "autosave"
            )
            os.makedirs(save_dir, exist_ok=True)
            self._ctx_autosave_path = os.path.join(save_dir, f"{stamp}.txt")
        try:
            with open(self._ctx_autosave_path, "w", encoding="utf-8") as f:
                for msg in self.messages:
                    f.write(f"=== {msg['role']} ===\n{msg['content']}\n\n")
        except OSError:
            pass  # silent — don't interrupt the session

    def _stats_save(self, path: str | None, fmt: str = "md") -> None:
        import datetime as _dt
        s = self._stats
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        ext   = "json" if fmt == "json" else "md"
        if path:
            fpath = os.path.expanduser(path)
            if not os.path.splitext(fpath)[1]:
                fpath += f".{ext}"
            elif not fpath.endswith(f".{ext}"):
                fpath += f".{ext}"
        else:
            save_dir = BCODER_DIR if os.path.isdir(BCODER_DIR) else HOME_BCODER_DIR
            fpath = os.path.join(save_dir, f"stats_{stamp}.{ext}")

        elapsed = time.time() - self._session_start
        h, rem = divmod(int(elapsed), 3600)
        m, sec = divmod(rem, 60)
        dur = f"{h}h {m:02d}m" if h else (f"{m}m {sec:02d}s" if m else f"{sec}s")

        def _spd_row(d, label):
            n = d.get(f"{label}_n", 0)
            if not n:
                return None
            avg = d.get(f"{label}_sum", 0.0) / n
            lo  = d.get(f"{label}_min", 0.0)
            hi  = d.get(f"{label}_max", 0.0)
            src = "Ollama native" if label == "pp" else ""
            return f"| {label.upper()} | {lo:.0f} | {avg:.0f} | {hi:.0f} | {n} |"

        lines = [
            f"# 1bcoder stats — {stamp}",
            f"",
            f"Session duration: **{dur}**  |  Model: `{self.model}`  |  Host: `{self.base_url}`",
            f"",
            f"## Totals",
            f"",
            f"| metric | value |",
            f"|--------|-------|",
            f"| LLM calls | {s['requests']:,} |",
            f"| tokens generated | {s['tokens_gen']:,} |",
            f"| tokens prompt | {s['tokens_prompt']:,} |",
            f"| tokens cached (KV) | {s['tokens_cached']:,} |",
            f"| files read | {s['files_read']} |",
            f"| /run calls | {s['run_calls']} |",
            f"| ctx clear | {s['ctx_clear']} |",
            f"| ctx compact | {s['ctx_compact']} |",
            f"| MCP calls | {s['mcp_calls']} |",
        ]

        # global speed
        spd_rows = [_spd_row(s, lbl) for lbl in ("pp", "tg") if _spd_row(s, lbl)]
        if spd_rows:
            lines += [
                f"",
                f"## Speed (t/s)",
                f"",
                f"| metric | min | avg | max | samples |",
                f"|--------|-----|-----|-----|---------|",
            ] + spd_rows

        # by model
        if s.get("by_model"):
            lines += ["", "## By model", ""]
            for model, m in s["by_model"].items():
                cache_str = f"  cached: {m.get('tokens_cached', 0):,}" if m.get("tokens_cached") else ""
                lines += [
                    f"### `{model}`",
                    f"",
                    f"| metric | value |",
                    f"|--------|-------|",
                    f"| requests | {m['requests']:,} |",
                    f"| tokens gen | {m['tokens_gen']:,} |",
                    f"| tokens prompt | {m['tokens_prompt']:,} |",
                ]
                if m.get("tokens_cached"):
                    lines.append(f"| tokens cached | {m['tokens_cached']:,} |")
                spd_rows = [_spd_row(m, lbl) for lbl in ("pp", "tg") if _spd_row(m, lbl)]
                if spd_rows:
                    lines += [
                        f"",
                        f"| speed | min | avg | max | samples |",
                        f"|-------|-----|-----|-----|---------|",
                    ] + spd_rows
                lines.append("")

        # by host
        if s.get("by_host"):
            lines += ["## By host", ""]
            for host, h in s["by_host"].items():
                lines += [
                    f"### `{host}`",
                    f"",
                    f"| metric | value |",
                    f"|--------|-------|",
                    f"| requests | {h['requests']:,} |",
                    f"| tokens gen | {h['tokens_gen']:,} |",
                ]
                spd_rows = [_spd_row(h, lbl) for lbl in ("pp", "tg") if _spd_row(h, lbl)]
                if spd_rows:
                    lines += [
                        f"",
                        f"| speed | min | avg | max | samples |",
                        f"|-------|-----|-----|-----|---------|",
                    ] + spd_rows
                lines.append("")

        if fmt == "json":
            import json as _json
            import datetime as _dt2

            def _spd_dict(d, label):
                n = d.get(f"{label}_n", 0)
                if not n:
                    return None
                return {"min": round(d[f"{label}_min"], 1),
                        "avg": round(d[f"{label}_sum"] / n, 1),
                        "max": round(d[f"{label}_max"], 1),
                        "samples": n}

            def _model_entry(m):
                # by_host buckets count only requests and generated tokens
                e = {"requests": m["requests"], "tokens_gen": m["tokens_gen"],
                     "tokens_prompt": m.get("tokens_prompt", 0), "tokens_cached": m.get("tokens_cached", 0)}
                for lbl in ("pp", "tg"):
                    sd = _spd_dict(m, lbl)
                    if sd:
                        e[f"speed_{lbl}"] = sd
                return e

            elapsed = time.time() - self._session_start
            payload = {
                "timestamp": _dt2.datetime.now().isoformat(timespec="seconds"),
                "session_seconds": int(elapsed),
                "model": self.model,
                "host": self.base_url,
                "requests": s["requests"],
                "tokens_gen": s["tokens_gen"],
                "tokens_prompt": s["tokens_prompt"],
                "tokens_cached": s["tokens_cached"],
                "files_read": s["files_read"],
                "run_calls": s["run_calls"],
                "ctx_clear": s["ctx_clear"],
                "ctx_compact": s["ctx_compact"],
                "mcp_calls": s["mcp_calls"],
            }
            for lbl in ("pp", "tg"):
                sd = _spd_dict(s, lbl)
                if sd:
                    payload[f"speed_{lbl}"] = sd
            payload["by_model"] = {m: _model_entry(v) for m, v in s.get("by_model", {}).items()}
            payload["by_host"]  = {h: _model_entry(v) for h, v in s.get("by_host",  {}).items()}

            try:
                os.makedirs(os.path.dirname(os.path.abspath(fpath)), exist_ok=True)
                with open(fpath, "w", encoding="utf-8") as f:
                    _json.dump(payload, f, ensure_ascii=False, indent=2)
                print(f"[stats] saved → {fpath}")
            except OSError as e:
                print(f"[stats] save failed: {e}")
            return

        try:
            os.makedirs(os.path.dirname(os.path.abspath(fpath)), exist_ok=True)
            with open(fpath, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            print(f"[stats] saved → {fpath}")
        except OSError as e:
            print(f"[stats] save failed: {e}")

    def _cmd_stats(self, user_input: str = "") -> None:
        s = self._stats
        parts = user_input.split()
        if len(parts) > 1 and parts[1] == "reset":
            self._stats = self._new_stats()
            print("[stats] reset")
            return
        if len(parts) > 1 and parts[1] == "save":
            fmt  = "json" if len(parts) > 2 and parts[2] == "json" else "md"
            path = parts[3] if fmt == "json" and len(parts) > 3 else \
                   parts[2] if fmt == "md"   and len(parts) > 2 else None
            self._stats_save(path, fmt=fmt)
            return

        W = 54
        DIM, R, BOLD = "\033[2m", "\033[0m", "\033[1m"

        def _fmt(n): return f"{n:,}"

        def _dur(secs):
            secs = int(secs)
            h, m, s2 = secs // 3600, (secs % 3600) // 60, secs % 60
            if h:   return f"{h}h {m:02d}m"
            if m:   return f"{m}m {s2:02d}s"
            return  f"{s2}s"

        def _cmd_table(cmd_dict, bucket):
            rows = sorted(((v.get(bucket, 0), k) for k, v in cmd_dict.items()
                           if v.get(bucket, 0) > 0), reverse=True)
            if not rows:
                return
            line, col = "  ", 0
            for count, cmd in rows:
                entry = f"{cmd}  {count}   "
                if col and col + len(entry) > W - 2:
                    print(line.rstrip())
                    line, col = "  ", 0
                line += entry
                col += len(entry)
            if line.strip():
                print(line.rstrip())

        elapsed = time.time() - self._session_start
        total_cmds = sum(v.get("manual", 0) + v.get("auto", 0)
                         for v in s["cmds"].values())
        manual_cmds = sum(v.get("manual", 0) for v in s["cmds"].values())
        auto_cmds   = sum(v.get("auto",   0) for v in s["cmds"].values())

        print(f"{DIM}{'─'*W}{R}")
        print(f"{BOLD} Session  {_dur(elapsed)}{R}"
              + (f"  {DIM}│  {_fmt(total_cmds)} commands{R}" if total_cmds else ""))
        print(f"{DIM}{'─'*W}{R}")

        if total_cmds:
            print(f"  commands   {_fmt(total_cmds)}"
                  f"  {DIM}(manual {manual_cmds}  │  auto {auto_cmds}){R}")

        llm_line = f"  LLM calls  {_fmt(s['requests'])}"
        if s['tokens_gen']:
            approx = "  " + DIM + "≈" + R if s['requests'] and not s['tokens_prompt'] else ""
            llm_line += f"  │  gen {_fmt(s['tokens_gen'])} t{approx}"
        if s['tokens_prompt']:
            llm_line += f"  │  prompt {_fmt(s['tokens_prompt'])} t"
        print(llm_line)

        if s['tokens_cached']:
            cache_pct = s['tokens_cached'] * 100 // max(s['tokens_prompt'] + s['tokens_cached'], 1)
            print(f"  cached     {_fmt(s['tokens_cached'])} t  {DIM}({cache_pct}%  Ollama KV){R}")

        extras = []
        if s['files_read']: extras.append(f"files read {s['files_read']}")
        if s['run_calls']:  extras.append(f"/run {s['run_calls']}")
        if s['ctx_clear']:  extras.append(f"ctx clear {s['ctx_clear']}")
        if s['ctx_compact']:extras.append(f"compact {s['ctx_compact']}")
        if s['mcp_calls']:  extras.append(f"MCP {s['mcp_calls']} ({_fmt(s['mcp_bytes'])}b)")
        if extras:
            print(f"  {('  │  ').join(extras)}")

        if manual_cmds:
            print(f"\n{DIM}{'─'*4} manual  {manual_cmds} {'─'*(W-14)}{R}")
            _cmd_table(s["cmds"], "manual")

        if auto_cmds:
            print(f"\n{DIM}{'─'*4} auto  {auto_cmds} {'─'*(W-12)}{R}")
            _cmd_table(s["cmds"], "auto")

        def _spd_line(d, label):
            n = d.get(f"{label}_n", 0)
            if not n:
                return ""
            avg = d.get(f"{label}_sum", 0.0) / n
            lo  = d.get(f"{label}_min", 0.0)
            hi  = d.get(f"{label}_max", 0.0)
            return f"    {label}  min {lo:6.0f}  avg {avg:6.0f}  max {hi:6.0f}  t/s"

        if s['by_model']:
            print(f"\n{DIM}{'─'*4} by model {'─'*(W-11)}{R}")
            for model, m in s['by_model'].items():
                cache_part = f"  │  cached {_fmt(m['tokens_cached'])}" if m.get('tokens_cached') else ""
                print(f"  {model}")
                print(f"    {_fmt(m['requests'])} req"
                      f"  │  gen {_fmt(m['tokens_gen'])}"
                      f"  │  prompt {_fmt(m['tokens_prompt'])}{cache_part}")
                for lbl in ("pp", "tg"):
                    ln = _spd_line(m, lbl)
                    if ln:
                        print(ln)

        if s['by_host']:
            print(f"\n{DIM}{'─'*4} by host {'─'*(W-11)}{R}")
            for host, h in s['by_host'].items():
                print(f"  {host}")
                print(f"    {_fmt(h['requests'])} req  │  gen {_fmt(h['tokens_gen'])}")
                for lbl in ("pp", "tg"):
                    ln = _spd_line(h, lbl)
                    if ln:
                        print(ln)

        print(f"{DIM}{'─'*W}{R}")

    @staticmethod
    def _new_stats() -> dict:
        return {
            "requests":      0,   # LLM calls
            "tokens_gen":    0,   # tokens generated (eval_count / estimated)
            "tokens_prompt": 0,   # prompt tokens evaluated (Ollama: prompt_eval_count)
            "tokens_cached": 0,   # prompt tokens served from KV cache (Ollama only)
            "files_read":    0,   # /read calls (per file)
            "run_calls":     0,   # /run calls
            "mcp_calls":     0,   # /mcp call
            "mcp_bytes":     0,   # total bytes in mcp call results
            "ctx_clear":     0,   # /ctx clear (full or partial)
            "ctx_compact":   0,   # /ctx compact
            "cmds":          {},  # cmd → {"manual": N, "auto": N}
            # speed registers: Ollama = native timing; OpenAI = TTFT-based estimate
            "pp_n": 0, "pp_sum": 0.0, "pp_min": float("inf"), "pp_max": 0.0,
            "tg_n": 0, "tg_sum": 0.0, "tg_min": float("inf"), "tg_max": 0.0,
            "by_model":      {},  # model → {requests, tokens_gen, tokens_prompt, tokens_cached, pp_*, tg_*}
            "by_host":       {},  # host  → {requests, tokens_gen, pp_*, tg_*}
        }

    @staticmethod
    def _new_speed_bucket() -> dict:
        return {"pp_n": 0, "pp_sum": 0.0, "pp_min": float("inf"), "pp_max": 0.0,
                "tg_n": 0, "tg_sum": 0.0, "tg_min": float("inf"), "tg_max": 0.0}

    @staticmethod
    def _upd_speed(d: dict, pp_tps: float | None, tg_tps: float | None) -> None:
        if pp_tps and pp_tps > 0:
            d["pp_n"]   = d.get("pp_n", 0) + 1
            d["pp_sum"] = d.get("pp_sum", 0.0) + pp_tps
            d["pp_min"] = min(d.get("pp_min", float("inf")), pp_tps)
            d["pp_max"] = max(d.get("pp_max", 0.0), pp_tps)
        if tg_tps and tg_tps > 0:
            d["tg_n"]   = d.get("tg_n", 0) + 1
            d["tg_sum"] = d.get("tg_sum", 0.0) + tg_tps
            d["tg_min"] = min(d.get("tg_min", float("inf")), tg_tps)
            d["tg_max"] = max(d.get("tg_max", 0.0), tg_tps)

    def _print_status(self) -> None:
        """Print a single status line showing model, size, quant, native ctx, and usage."""
        est_tokens = sum(len(m["content"]) for m in self.messages) // 4
        pct = min(100, est_tokens * 100 // self.num_ctx)
        model_str = self._short_model()
        parts = [p for p in (self._meta_size, self._meta_quant) if p]
        if self._meta_ctx:
            parts.append(_fmt_ctx(self._meta_ctx))
        meta = f" [{' '.join(parts)}]" if parts else ""
        if self._last_tps and self._last_pp_tps:
            tps_str = f"  │  pp {self._last_pp_tps:.0f}  tg {self._last_tps:.1f}  t/s"
        elif self._last_tps:
            tps_str = f"  │  tg {self._last_tps:.1f} t/s"
        else:
            tps_str = ""
        print(f"\033[2m {model_str}{meta}  │  ctx {est_tokens} / {self.num_ctx} ({pct}%){tps_str}\033[0m")
        print()

    def __init__(self, base_url, model, models, provider="ollama"):
        self.base_url = base_url
        self.provider = provider
        self.model = model
        self.models = models
        self.messages = []
        self.last_reply = ""
        self._write_reply_ref = None   # identity of the reply /write is currently consuming fences from
        self._write_idx = 0            # how many named fences /write has already consumed for it
        self.last_translated_reply = ""
        self.think_in_ctx = False  # False = strip <think> from context (default)
        self.think_show   = True   # True = show <think> blocks in terminal (default)
        self.num_ctx = NUM_CTX
        self.timeout = TIMEOUT     # HTTP read timeout in seconds (/param timeout N)
        self.params: dict = {}     # extra model params injected into every request
        self._meta_size: str | None = None
        self._meta_quant: str | None = None
        self._meta_ctx: int | None = None
        self._load_model_meta()
        self._auto_apply  = False   # True while agent is running with auto_apply
        self._in_agent    = False   # True while inside any agent loop (/agent, /ask)
        # Commands append their output to self.messages unless _in_agent: an agent's
        # own tee captures what they print. A script run with -y sets _auto_apply but
        # stays a normal session, so /run, /find, /tree ... still reach the context.
        self._capturing   = False   # True while "<cmd> -> var" captures printed output
        self._script_auto = False   # True while /script apply -y runs: no keyboard questions
        self._agent_msgs: list = [] # reference to active agent_msgs list (set in _run_agent_loop)
        self._agent_ctx:  int  = 0  # agent context limit (0 = use num_ctx); set via /tempctx N
        self._watched: list = []    # /watch: files read from disk into every request, never stored
        self._agent_watch = None    # agent --watch: the files the agent read or changed (None = off)
        self._current_task: str = ""  # current agent task string — exposed as BCODER_TASK to procs
        self._proc_before:      list = []  # procs that run BEFORE each LLM call
        self._proc_gates:       list = []  # procs that run after reply, PASS/FAIL gate (pre-action)
        self._proc_gates_post:  list = []  # procs that run after ACTIONs executed (post-action)
        self._savepoint  = None    # index into self.messages set by /ctx savepoint
        self._ctx_autosave_path: str | None = None   # set by /ctx load|save; auto on first message
        self._ctx_autosave_enabled: bool = False
        self._ctx_window: dict = {"enabled": False, "first": 0, "last": 0, "mid_algo": None, "mid_limit": 0}
        self._switch_saved: dict | None = None  # saved by /switch for /switch restore
        self._aliases    = self._load_aliases()  # global + local aliases.txt
        self._script_file = None
        self._proc_active: list[str] = []  # persistent procs (run after every reply)
        self._vars: dict = {}              # /var store — {{name}} placeholders
        self._role: str = "You are a software developer assistant."  # /role — system persona prepended to every chat request
        self._role_list_cache: list = []   # [(name, (scope, path))] from last /role list, for /role load N
        self._last_proc_stdout: str = ""   # saved last proc output for /var set
        self._last_output: str = ""        # universal last output (LLM, tool, proc) — $ and -> capture
        self._last_tps: float | None = None     # TG speed from last _stream_chat call
        self._last_pp_tps: float | None = None  # PP (prefill) speed from last _stream_chat call
        self._last_input:  str = ""        # last user message or command — ~ expansion
        self._hooks: dict = {}             # /hook — before/after command triggers
        self._mcp: dict = {}
        self._proj_key: str = ""       # active project key (/proj set)
        self._compose_queue: list = [] # /ctx compose queue (full resolved paths)
        self._last_find_results: list = []  # numbered results from last /proj find
        self._history: list[str] = []
        self.cmd_history: list[str] = []   # all /commands typed this session
        self.log_requests: bool = False    # /param log true — print request body + error detail
        self._stats: dict = self._new_stats()
        self._session_start: float = time.time()
        # enable readline history if available
        try:
            import readline
            readline.set_history_length(200)
        except ImportError:
            pass

    # ── output / input helpers ─────────────────────────────────────────────────

    def _log(self, text: str = ""):
        print(text)

    def _sep(self, label: str = ""):
        if label:
            print(f"{_LBLUE}─── {label} " + "─" * (36 - len(label)) + _R)
        else:
            print(f"{_DIM}{self.SEP}{_R}")

    def _note_offered(self, ctx_add: str = ""):
        """Remember text a command offered for context, whatever the answer —
        so $, /jev and /loop last see /find, /map, /tree, /diff output."""
        if ctx_add:
            self._last_output = ctx_add

    def _agent_result_choice(self, can_continue: bool = False) -> str:
        """What to carry from a finished agent into the main context: s / a / n,
        or c (continue) when can_continue — the caller then asks for feedback
        and goes on with the same loop.
        A script run with -y never stops for the keyboard (a headless run started
        from a console would hang here). It takes the summary: the agent's final
        reply joins the context, so the script's next steps can work with it."""
        if getattr(self, "_script_auto", False):
            print("  Add to main context? [s]ummary / [a]ll / [n]one: s  (script -y)")
            return "s"
        cont = " / [c]ontinue / [p]lan" if can_continue else ""
        return _input(f"  Add to main context? [s]ummary / [a]ll / [n]one{cont}: ").strip().lower()

    def _save_recipe(self, ctx_path: str):
        """Beside a saved context: <name>.script.txt — this session's commands and questions,
        the recipe that built it. /script run it to build the context again (another model,
        changed code); a context and its recipe are kept together (/proj save too)."""
        if not self.cmd_history:
            return
        path = os.path.splitext(ctx_path)[0] + ".script.txt"
        head = [f"# recipe of {os.path.basename(ctx_path)} — {self.model}, "
                f"{time.strftime('%Y-%m-%d %H:%M')}, {len(self.cmd_history)} step(s)",
                "# /script run this file to build the context again"]
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(head + recipe_lines(self.cmd_history)) + "\n")
            print(f"[recipe saved to {path}]")
        except OSError as e:
            _err(e)

    def _plan_editor(self, label: str, done_log: list, todo: list):
        """[p]lan: the steps still to do in the /text editor, one per line; the done ones
        shown as # lines (kept as they are). -> the new steps, or None to keep the plan
        (Ctrl+C, or nothing left). A plan whose steps span several lines (file chunks,
        === blocks) is not edited here."""
        if not sys.stdin.isatty():                 # piped in, no person at a keyboard
            return None
        if any("\n" in s for s in todo):
            print(f"{_DIM}[{label}] this plan's steps span several lines — not editable here{_R}")
            return None
        lines = [f"# {n}. {s} → {c}" for n, s, c in done_log]
        lines += [f"{i}. {s}" for i, s in enumerate(todo, len(done_log) + 1)]
        print(f"{_CYAN}[{label}] plan — one step per line, # lines are done steps; "
              f"Ctrl+D to go on, Ctrl+C to keep it as it is{_R}")
        try:
            text, _ = _multiline_input(default="\n".join(lines))
        except Exception as e:                     # a console the editor cannot open
            print(f"{_DIM}[{label}] plan editor unavailable ({type(e).__name__}) — plan kept{_R}")
            return None
        steps = [re.sub(r'^\d+[.)]\s*', '', ln.strip()) for ln in text.splitlines()
                 if ln.strip() and not ln.strip().startswith("#")]
        steps = [s for s in steps if s]
        return steps or None

    def _agent_feedback(self, label: str, agent_msgs: list) -> str:
        """[c]ontinue: ask for feedback and put it into the agent's own context; returns it."""
        try:
            note = _input("  Feedback: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            note = ""
        agent_msgs.append({"role": "user", "content":
            "[user feedback — the task is not finished yet]\n"
            + (note or "Continue the task.")
            + "\nWrite a line like ACTION: /tree to act, or answer without ACTION when done."})
        print(f"{_DIM}[{label}] continuing{_R}")
        return note

    def _confirm(self, prompt: str, ctx_add: str = "") -> bool:
        self._note_offered(ctx_add)
        if self._in_agent and _APPROVAL.auto() and _APPROVAL._kind(prompt) is not None:
            return True              # AUTO inside an agent: as the old -y did, without a line
        # (elsewhere _input answers it in AUTO and prints the question with "(auto)")
        if ctx_add:
            new_toks  = len(ctx_add) // 4
            cur_toks  = sum(len(m["content"]) for m in self.messages) // 4
            after_tok = cur_toks + new_toks
            pct       = min(100, after_tok * 100 // self.num_ctx)
            print(f"  {_DIM}+{_fmt_ctx(new_toks)} tok → {_fmt_ctx(after_tok)}/{_fmt_ctx(self.num_ctx)} ({pct}%){_R}")
        try:
            ans = _input(prompt + " ").strip().lower()
            return ans in ("", "y", "yes")
        except (EOFError, KeyboardInterrupt):
            print()
            return False

    def _prompt_input(self, prompt: str) -> str:
        try:
            return _input(prompt + " ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return ""

    @staticmethod
    def _to_openai_messages(messages: list) -> list:
        """Convert internal message list to OpenAI format, expanding image messages."""
        result = []
        for m in messages:
            if "images" in m:
                content: list = []
                if m.get("content"):
                    content.append({"type": "text", "text": m["content"]})
                for b64 in m["images"]:
                    content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    })
                result.append({"role": m["role"], "content": content})
            else:
                result.append(m)
        return result

    # /param keys 1bcoder reads itself; never sent to a provider (Groq via LiteLLM
    # answered 400 "property 'autoexit' is unsupported" — an agent file's autoexit)
    _LOCAL_PARAMS = {"autoexit", "ask_limit", "ask_show", "retry_cap", "run_timeout",
                     "token_timeout", "loopcheck"}

    def _request_params(self) -> dict:
        return {k: v for k, v in self.params.items() if k not in self._LOCAL_PARAMS}

    def _refused_tool_call_retry(self, body: dict) -> list:
        """The request again, not streamed: a refused native tool call comes back in the
        400's failed_generation (→ ACTION lines), or this time an ordinary answer
        (its text and tool calls). [] when neither."""
        for attempt in range(4):
            try:
                resp = requests.post(f"{self.base_url}/v1/chat/completions",
                                     json=dict(body, stream=False), timeout=self.timeout)
            except requests.exceptions.RequestException as e:
                print(f"\n{_DIM}[retry without streaming: {e}]{_R}")
                return []
            if attempt < 3 and resp.status_code == 400 and "Parsing failed" in resp.text:
                # Groq could not parse what gpt-oss generated (its own format): a fresh try
                print(f"\n{_DIM}[the provider could not parse the model's output — asking again]{_R}")
                continue
            wait = _rate_limit_wait(resp) if resp.status_code == 429 and attempt < 3 else None
            if wait is None:
                break
            print(f"\n{_DIM}[rate limit — waiting {wait:.0f}s]{_R}")
            time.sleep(wait)
        if resp.status_code != 200:
            got = _failed_tool_call_actions(resp.text)
            if not got:
                print(f"\n{_DIM}[retry without streaming: {resp.status_code} {resp.text[:300]}]{_R}")
            return got
        try:
            msg = (resp.json().get("choices") or [{}])[0].get("message") or {}
        except ValueError:
            return []
        out = [msg["content"]] if (msg.get("content") or "").strip() else []
        out += _tool_calls_to_actions(msg.get("tool_calls"))
        if not out:
            print(f"\n{_DIM}[retry without streaming: an answer with no text and no tool call]{_R}")
        return out

    def _stream_chat(self, messages, hint: str = "") -> str:
        """POST to active provider, stream chunks to stdout. Returns full reply."""
        if self._role and not (messages and messages[0].get("role") == "system"):
            messages = [{"role": "system", "content": self._role}] + list(messages)
        chunks = []
        tool_calls = []                   # native tool calls (Ollama: whole; OpenAI: by index, in fragments)
        oa_calls: dict = {}
        stream_error = ""                 # an error event inside a 200 stream
        # why the last request failed ("" = it did not): a failed request returns "" like an empty
        # reply, so a flow (glossary) tells the two apart by this
        self.last_error = ""
        self._last_tps = None
        self._last_pp_tps = None
        _t_start = time.time()
        _t_first: float | None = None   # time of first output token (TTFT)
        _stat_gen    = 0     # tokens generated
        _stat_prompt = 0     # prompt tokens evaluated
        _stat_cached = 0     # prompt tokens from KV cache
        _stat_pp_tps: float | None = None
        _stat_tg_tps: float | None = None
        # /param token_timeout N: once the reply has begun, at most N s for the next token;
        # /param loopcheck N: stop when the last N+ characters repeat one piece >= 3 times
        _guard = {"stopped": ""}
        _gap = float(self.params.get("token_timeout") or 0)
        _lc = int(self.params.get("loopcheck") or 0)
        _lc_seen = [0, 0, 0]                 # chunks counted, characters so far, characters at the last check

        def _looping() -> bool:
            if not _lc:
                return False
            for c in chunks[_lc_seen[0]:]:
                _lc_seen[1] += len(c)
            _lc_seen[0] = len(chunks)
            if _lc_seen[1] - _lc_seen[2] < 512:      # look again every 512 new characters
                return False
            _lc_seen[2] = _lc_seen[1]
            if _loop_cut("".join(chunks), _lc) is not None:
                _guard["stopped"] = "loop"
                return True
            return False

        def _print(c):
            nonlocal _t_first
            if c and _t_first is None:
                _t_first = time.time()
            sys.stdout.write(c); sys.stdout.flush()
        try:
            if self.provider == "openai":
                body = {"model": self.model, "messages": self._to_openai_messages(messages), "stream": True}
                body.update(self._request_params())
                if self.log_requests:
                    print(f"  [log] POST {self.base_url}/v1/chat/completions")
                    print(f"  [log] model={self.model} messages={len(messages)} params={self.params}")
                if getattr(self, "_no_stream", False):
                    # this provider refused a native tool call before: streamed, each turn
                    # was two requests (the stream it broke off, then this one)
                    stream_error = "model called a tool (asked without streaming from now on)"
                else:
                    with requests.post(
                        f"{self.base_url}/v1/chat/completions",
                        json=body, stream=True, timeout=self.timeout,
                    ) as resp:
                        resp.raise_for_status()
                        in_think = False
                        _had_thinking = False
                        _sep_done = False
                        for line in _guarded_lines(resp, _gap, _guard):
                            if _looping():
                                break
                            if not line:
                                continue
                            text = line.decode() if isinstance(line, bytes) else line
                            if text.startswith("data: "):
                                text = text[6:]
                            if text == "[DONE]":
                                break
                            try:
                                data = json.loads(text)
                            except json.JSONDecodeError:
                                continue
                            if isinstance(data, dict) and data.get("error"):
                                # an error inside a 200 stream (LiteLLM): it was dropped unseen
                                err = data["error"]
                                stream_error = str(err.get("message") if isinstance(err, dict) else err)
                                break
                            delta = (data.get("choices") or [{}])[0].get("delta", {})
                            for tc in delta.get("tool_calls") or []:
                                slot = oa_calls.setdefault(tc.get("index", len(oa_calls)), {"name": "", "arguments": ""})
                                fn = tc.get("function") or {}
                                slot["name"] += fn.get("name") or ""
                                slot["arguments"] += fn.get("arguments") or ""
                            # reasoning_content field (DeepSeek, LM Studio reasoning models)
                            reasoning = delta.get("reasoning_content") or ""
                            if reasoning and self.think_show:
                                _print(f"\033[90m{reasoning}\033[0m")
                                _had_thinking = True
                            chunk = delta.get("content") or ""
                            if chunk:
                                # apply <think>...</think> state machine (same as Ollama path)
                                while chunk:
                                    if in_think:
                                        end = chunk.find('</think>')
                                        if end == -1:
                                            if self.think_show:
                                                _print(f"\033[90m{chunk}\033[0m")
                                            chunk = ""
                                        else:
                                            if self.think_show and end > 0:
                                                _print(f"\033[2m{chunk[:end]}\033[0m")
                                            in_think = False
                                            chunk = chunk[end + 8:]
                                    else:
                                        start = chunk.find('<think>')
                                        if start == -1:
                                            if _had_thinking and not _sep_done:
                                                _print("\n")
                                                _sep_done = True
                                            _print(chunk)
                                            chunks.append(chunk)
                                            chunk = ""
                                        else:
                                            if start > 0:
                                                _print(chunk[:start])
                                                chunks.append(chunk[:start])
                                            in_think = True
                                            _had_thinking = True
                                            chunk = chunk[start + 7:]
                if stream_error:
                    # Groq refuses a native tool call the request did not declare (gpt-oss's
                    # built-in container.exec); mid-stream the call itself is not in the
                    # error, so the same request again without streaming, where it is
                    recovered = []
                    if "called a tool" in stream_error:
                        self._no_stream = True
                        recovered = self._refused_tool_call_retry(body)
                    if recovered:
                        text = ("\n" if chunks else "") + "\n".join(recovered)
                        print(f"\n{_DIM}[native tool call refused by the provider → ACTION]{_R}")
                        _print(text)
                        chunks.append(text)
                    else:
                        self.last_error = stream_error
                        print(f"\nerror: {stream_error[:500]}")
            else:
                opts = {"num_ctx": self.num_ctx}
                opts.update(self._request_params())
                keep_alive = opts.pop("keep_alive", None)
                think = opts.pop("think", None)
                ollama_body = {"model": self.model, "messages": messages, "stream": True,
                               "options": opts}
                if keep_alive is not None:
                    ollama_body["keep_alive"] = keep_alive
                if think is not None:
                    ollama_body["think"] = think
                if self.log_requests:
                    print(f"  [log] POST {self.base_url}/api/chat")
                    print(f"  [log] model={self.model} messages={len(messages)} options={opts}"
                          + (f" keep_alive={keep_alive}" if keep_alive is not None else "")
                          + (f" think={think}" if think is not None else ""))
                with requests.post(
                    f"{self.base_url}/api/chat",
                    json=ollama_body,
                    stream=True, timeout=self.timeout,
                ) as resp:
                    resp.raise_for_status()
                    in_think = False
                    _had_thinking = False
                    _sep_done = False
                    for line in _guarded_lines(resp, _gap, _guard):
                        if _looping():
                            break
                        if not line:
                            continue
                        data = json.loads(line)
                        msg = data.get("message", {})
                        tool_calls.extend(msg.get("tool_calls") or [])
                        # Ollama native thinking field (Qwen3, some models)
                        thinking = msg.get("thinking", "")
                        if thinking and self.think_show:
                            _print(f"\033[90m{thinking}\033[0m")
                            _had_thinking = True
                        chunk = msg.get("content", "")
                        if chunk:
                            # State machine: track <think>...</think> across tokens
                            while chunk:
                                if in_think:
                                    end = chunk.find('</think>')
                                    if end == -1:
                                        if self.think_show:
                                            _print(f"\033[90m{chunk}\033[0m")
                                        chunk = ""
                                    else:
                                        if self.think_show and end > 0:
                                            _print(f"\033[2m{chunk[:end]}\033[0m")
                                        in_think = False
                                        chunk = chunk[end + len('</think>'):]
                                else:
                                    start = chunk.find('<think>')
                                    if start == -1:
                                        if _had_thinking and not _sep_done:
                                            _print("\n")
                                            _sep_done = True
                                        _print(chunk)
                                        chunks.append(chunk)
                                        chunk = ""
                                    else:
                                        if start > 0:
                                            _print(chunk[:start])
                                            chunks.append(chunk[:start])
                                        in_think = True
                                        _had_thinking = True
                                        chunk = chunk[start + len('<think>'):]
                        if data.get("done"):
                            _ec  = data.get("eval_count", 0)
                            _ed  = data.get("eval_duration", 0)
                            _pc  = data.get("prompt_eval_count", 0)
                            _pd  = data.get("prompt_eval_duration", 0)
                            if _ec and _ed:
                                _stat_tg_tps = _ec / (_ed / 1e9)
                                self._last_tps = _stat_tg_tps
                            if _pc and _pd:
                                _stat_pp_tps = _pc / (_pd / 1e9)
                            _stat_gen    = _ec or 0
                            _stat_prompt = _pc or 0
                            # estimated total prompt tokens; cached = total - evaluated
                            _est_prompt = sum(len(m.get("content") or "") for m in messages) // 4
                            _stat_cached = max(0, _est_prompt - _stat_prompt)
                            break
            if _guard["stopped"]:
                # the reply ends here: a loop is cut after its first repeat (else an agent would run
                # every ACTION of every repeat); the note stays in the reply - the model and the
                # person both see why it ended
                text = "".join(chunks)
                if _guard["stopped"] == "loop":
                    cut = _loop_cut(text, _lc)
                    if cut is not None:
                        text = text[:cut]
                    note = "[stopped by loopcheck: the reply began repeating itself - cut after its first repeat]"
                else:
                    note = f"[stopped: no new token for {_gap:g} s]"
                chunks[:] = [text, "\n" + note]
                print(f"\n{_DIM}{note}{_R}")
            tool_calls += [{"function": c} for _, c in sorted(oa_calls.items())]
            actions = _tool_calls_to_actions(tool_calls)
            if actions:
                text = ("\n" if chunks else "") + "\n".join(actions)
                # the call as it came (screen only, not the context): a model's broken call
                # ("/parameter" with no arguments) shows what it really sent
                raw = "; ".join(f"{(tc.get('function') or {}).get('name')!s}"
                                f"({json.dumps((tc.get('function') or {}).get('arguments'), ensure_ascii=False)})"
                                for tc in tool_calls if isinstance(tc, dict))
                print(f"\n{_DIM}[native tool call → ACTION]  as sent: {raw[:300]}{_R}")
                _print(text)
                chunks.append(text)
        except KeyboardInterrupt:
            print("\n[interrupted]")
            return None  # sentinel: interrupted (vs "" which means empty reply)
        except requests.exceptions.RequestException as e:
            body = ""
            if hasattr(e, "response") and e.response is not None:
                body = e.response.text.strip()
            # a native tool call the provider refused (not declared) is still the model's move
            recovered = _failed_tool_call_actions(body) if body else []
            if recovered:
                text = ("\n" if chunks else "") + "\n".join(recovered)
                print(f"\n{_DIM}[native tool call refused by the provider → ACTION]{_R}")
                _print(text)
                chunks.append(text)
            else:
                self.last_error = str(e)
                print(f"\nerror: {e}")
                if body:
                    print(f"  detail: {body[:500]}")
                if self.log_requests and getattr(e, "response", None) is not None:
                    print(f"  [log] status: {e.response.status_code}")
                    print(f"  [log] headers: {dict(e.response.headers)}")
                return ""
        print()
        reply = "".join(chunks)
        if not self.think_in_ctx:
            reply = re.sub(r'<think>.*?</think>', '', reply, flags=re.DOTALL).strip()
        # OpenAI: derive pp/tg from TTFT (Ollama already set these from native timing above)
        if self.provider == "openai" and _t_first is not None:
            _ttft = _t_first - _t_start
            _tg_time = time.time() - _t_first
            _est_p = sum(len(m.get("content") or "") for m in messages) // 4
            if _ttft > 0.01 and _est_p > 0:
                _stat_pp_tps = _est_p / _ttft
            _gen_est = _stat_gen or (len(reply) // 4 if reply else 0)
            if _tg_time > 0.01 and _gen_est > 0:
                _stat_tg_tps = _gen_est / _tg_time
                self._last_tps = _stat_tg_tps
        elif self._last_tps is None and reply:
            _elapsed = time.time() - _t_start
            if _elapsed > 0.01:
                self._last_tps = (len(reply) / 4) / _elapsed
        self._last_pp_tps = _stat_pp_tps
        # a call that only thought (or failed to answer) still cost its tokens
        if reply or _stat_gen or _stat_prompt:
            if _stat_gen == 0 and reply:
                _stat_gen = len(reply) // 4   # fallback estimate for OpenAI
            self._stats["requests"]      += 1
            self._stats["tokens_gen"]    += _stat_gen
            self._stats["tokens_prompt"] += _stat_prompt
            self._stats["tokens_cached"] += _stat_cached
            bm = self._stats["by_model"].setdefault(
                self.model, {"requests": 0, "tokens_gen": 0, "tokens_prompt": 0, "tokens_cached": 0})
            bh = self._stats["by_host"].setdefault(
                self.base_url, {"requests": 0, "tokens_gen": 0})
            bm["requests"]      += 1
            bm["tokens_gen"]    += _stat_gen
            bm["tokens_prompt"] += _stat_prompt
            bm["tokens_cached"] += _stat_cached
            bh["requests"]      += 1
            bh["tokens_gen"]    += _stat_gen
            self._upd_speed(self._stats, _stat_pp_tps, _stat_tg_tps)
            self._upd_speed(bm, _stat_pp_tps, _stat_tg_tps)
            self._upd_speed(bh, _stat_pp_tps, _stat_tg_tps)
        return reply

    # ── REPL ──────────────────────────────────────────────────────────────────

    def run(self, _resumed: bool = False):
        if not _resumed:
            print()
            print(BANNER)
            print()
            print(f"  model    : {self.model}")
            print(f"  host     : {self.base_url}")
            print(f"  provider : {self.provider}")
            print(f"  dir   : {os.getcwd()}")
            print()
            print("  /help for all commands   /init to create .1bcoder/ folder")
            print("  /? <words>  search all help (commands, flows, procs, agents, scripts, docs)")
            print("  Ctrl+C interrupts stream   /exit to quit")
            print("  <cmd> -> var  capture output into variable   $ = last output   ~ = last input")
            print("  @ = file picker   @/ = dir prefix picker   @p = profile picker   @r = rag project picker")
            print("  tip: /agent ask <question> to analyze code   /read <file> to load   /tree to explore")
            print()
            _auto_cfg = {}
            for _cfg_path in (CONFIG_FILE, GLOBAL_CONFIG_FILE):
                if os.path.isfile(_cfg_path):
                    _c = self._load_config_file(_cfg_path)
                    if _c.get("auto"):
                        _auto_cfg = _c
                        break
            if _auto_cfg:
                # host/model already applied at startup — only apply remaining settings
                _session_cfg = {k: v for k, v in _auto_cfg.items() if k not in ("host", "model")}
                self._apply_config(_session_cfg)
                print()
            self._translate_autoload()
        self._print_status()
        while True:
            try:
                user_input = _input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not user_input:
                continue
            try:
                user_input = self._read_more(user_input)
            except (KeyboardInterrupt, EOFError):
                # Ctrl+C in a " \" continuation: drop what was typed, back to "> "
                # (not out of 1bcoder, as Ctrl+C at "> " itself does)
                _swallow_late_interrupt()
                print("\n[cancelled]")
                continue
            if not user_input:
                continue
            if user_input not in self._history or (self._history and self._history[-1] != user_input):
                self._history.append(user_input)
            _msg_count_before = len(self.messages)
            try:
                self._route(user_input)
            except Exception as _exc:
                # This whole block must never itself be able to raise past this
                # point: confirmed live (2026-08-21, AnimalAlert/log.txt) that a
                # print()/console write while handling a subprocess.TimeoutExpired
                # inside a nested /run raised a SECOND, uncaught exception that
                # killed the entire process ("During handling of the above
                # exception, another exception occurred") despite this same
                # except Exception already being here — the reporting code
                # itself was the escape route, not the original exception.
                try:
                    import traceback as _tb
                    import datetime as _dt
                    print(f"\n[crash] {type(_exc).__name__}: {_exc}")
                    _tb.print_exc()
                    if self.messages:
                        _save_dir = os.path.join(
                            BCODER_DIR if os.path.isdir(BCODER_DIR) else HOME_BCODER_DIR,
                            "autosave"
                        )
                        _stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
                        _fpath = os.path.join(_save_dir, f"{_stamp}.txt")
                        try:
                            os.makedirs(_save_dir, exist_ok=True)
                            with open(_fpath, "w", encoding="utf-8") as _f:
                                for _m in self.messages:
                                    _f.write(f"=== {_m['role']} ===\n{_m['content']}\n\n")
                            print(f"[crash] context auto-saved → {_fpath}")
                        except OSError as _e:
                            print(f"[crash] could not save context: {_e}")
                except Exception as _inner_exc:
                    try:
                        sys.stderr.write(f"[crash] (secondary error while reporting the above: {_inner_exc!r})\n")
                    except Exception:
                        pass
            self._print_status()
            if len(self.messages) > _msg_count_before:
                self._do_autosave()
            if user_input.startswith("/"):
                import shlex as _shlex
                _args = user_input.split(None, 1)[1] if " " in user_input else ""
                try:
                    _parts = _shlex.split(_args)
                    self._last_input = _parts[0] if len(_parts) == 1 else _args
                except ValueError:
                    self._last_input = _args
            else:
                self._last_input = user_input

    def _read_more(self, first: str):
        """The prompt's line endings: " \\" reads one more line (the line break kept),
        " \\t" moves everything typed so far into the editor (/text). None = cancelled."""
        text, mode = _continues(first)
        if mode is None:
            return first
        lines = [text]
        while mode == "cont":
            line = _input("··· ", none_on_eof=True)    # Ctrl+C here raises, or gives None
            if line is None:
                raise KeyboardInterrupt
            text, mode = _continues(line)
            lines.append(text.lstrip())
        joined = "\n".join(lines).strip()
        if mode == "edit":
            joined, prompt_name = _multiline_input(default=joined)
            joined = joined.strip()
            if joined and prompt_name is not None:
                if not prompt_name:
                    prompt_name = self._prompt_input("  prompt name:").strip().replace(" ", "-")
                if prompt_name:
                    self._save_prompt(prompt_name, joined)
        return joined or None

    # ── command routing ────────────────────────────────────────────────────────

    # commands excluded from cmd_history (session management, not reusable work)
    _HISTORY_SKIP = frozenset({
        "/exit", "/help", "/init", "/clear",
        "/model", "/host", "/ctx", "/script",
    })

    # commands whose arguments are taken literally: no $ / ~ / @ expansion in _route
    _NO_EXPAND_CMDS = frozenset({"/jev", "/loop", "/grep",    # $ ~ @ are regex / Java text there
                                 "/note"})   # /note expands a bare $ itself: a reply may hold ~ and @

    # shorthand aliases expanded before fix_command and routing
    _ALIASES = {
        }

    def _route(self, user_input: str, auto: bool = False, literal: bool = False,
               capture: str | None = None):
        # literal: the text of a <<< … >>> block — no $ ~ @ expansion, no suffix
        # operators read out of it (its last line may well say "a -> b");
        # capture: the variable of its closing ">>> -> var" line
        # ── /prompt save <name> suffix — works appended to any text ───────────
        _ps = None if literal else re.search(r'\s+/prompt\s+save\s+(\S+)\s*$', user_input)
        if _ps:
            name = _ps.group(1).replace(" ", "-")
            text = user_input[:_ps.start()].strip()
            if text:
                self._save_prompt(name, text)
            else:
                print("[prompt] nothing to save — text was empty")
            return

        # ── capture suffix:  command -> varname ───────────────────────────────
        capture_var = capture
        m = None if literal else re.search(r'\s+->\s*(\w+)\s*$', user_input)
        if m:
            capture_var = m.group(1)
            user_input  = user_input[:m.start()].strip()

        if user_input.startswith("/"):
            user_input = self._ALIASES.get(user_input.split()[0], user_input)  # hardcoded shorthands
            user_input = self._expand_alias(user_input)                         # user-defined aliases
            _dyn_roots = {"/flow", "/proc", "/script", "/hook", "/command"}
            _cmd0 = user_input.split()[0]
            _dyn_target = _cmd0 if _cmd0 in _dyn_roots else _fuzzy_fix(_cmd0, list(_dyn_roots), cutoff=0.7)
            _dyn_kw = {_dyn_target: self._list_names(_dyn_target)} if _dyn_target else None
            user_input = fix_command(user_input, auto=auto, extra_cmds=list(self._aliases.keys()),
                                     dynamic_kw=_dyn_kw)
            if self._vars and "{{" in user_input:
                user_input = _apply_params(user_input, self._vars)
            # expand $ to last output, ~ to last input, @ to file picker
            # (skipped for commands that take free text / regex literally, e.g. /jev)
            _no_expand = literal or user_input.split()[0] in self._NO_EXPAND_CMDS
            if "$" in user_input and not _no_expand:
                user_input = user_input.replace("$", self._last_output)
            if "~" in user_input and not _no_expand:
                user_input = user_input.replace("~", self._last_input)
            if "@p" in user_input and not _no_expand:
                resolved = self._resolve_at_profile(user_input)
                if resolved is None:
                    return
                user_input = resolved
            if "@r" in user_input and not _no_expand:
                resolved = self._resolve_at_rag(user_input)
                if resolved is None:
                    return
                user_input = resolved
            if "@/" in user_input and not _no_expand:
                resolved = self._resolve_at_dir(user_input)
                if resolved is None:
                    return
                user_input = resolved
            if "@" in user_input and not _no_expand:
                resolved = self._resolve_at(user_input)
                if resolved is None:
                    return
                user_input = resolved
            cmd_root = user_input.split()[0]
            # /ctx load and /ctx compose build the context a recipe stands on: they stay in it
            if cmd_root not in self._HISTORY_SKIP or user_input.split()[:2] in (["/ctx", "load"], ["/ctx", "compose"]):
                self.cmd_history.append(user_input)
        else:
            # a question is part of the recipe too: /script create ctx and /ctx save write it
            # as it was typed ($ and ~ are the last output / input of the run that replays it)
            if user_input.strip():
                self.cmd_history.append(user_input)
            # expand $ and ~ in plain chat messages too
            if "$" in user_input and not literal:
                user_input = user_input.replace("$", self._last_output)
            if "~" in user_input and not literal:
                user_input = user_input.replace("~", self._last_input)

        if capture_var:
            was_capturing, self._capturing = self._capturing, True
            calls_before = self._stats.get("requests", 0)
            try:
                with _Tee() as tee:
                    if literal:
                        self._route(user_input, auto=auto, literal=True)
                    else:
                        self._route(user_input, auto=auto)
            finally:
                self._capturing = was_capturing
            captured = _strip_ui_separators(tee.getvalue()).strip()
            if not user_input.startswith("/") and self._stats.get("requests", 0) != calls_before:
                # a question to the model: the variable gets its answer, not the printed
                # stream (which carries the <think> reasoning and the UI around it)
                captured = re.sub(r'<think>.*?</think>', '', self.last_reply or "", flags=re.DOTALL).strip()
            self._last_output = captured
            self._vars[capture_var] = captured
            _ok(f"[var] {capture_var} captured ({len(captured)} chars)")
            return

        if user_input.startswith("/"):
            _e = self._stats["cmds"].setdefault(cmd_root, {"manual": 0, "auto": 0})
            _e["auto" if auto else "manual"] += 1

        if user_input == "/exit":
            self._autosave_prompt()
            sys.exit(0)
        elif user_input.startswith("/stats"):
            self._cmd_stats(user_input)
        elif user_input == "/about":
            self._cmd_about()
        elif user_input.startswith("/help"):
            self._cmd_help(user_input)
        elif user_input == "/?" or user_input.startswith("/? "):
            self._cmd_qhelp(user_input)
        elif user_input == "/init":
            self._cmd_init()
        elif user_input.startswith("/ctx"):
            self._cmd_ctx(user_input)
        elif user_input == "/dual" or user_input.startswith("/dual "):
            self._cmd_dual(user_input)
        elif user_input.startswith("/think"):
            parts = user_input.split()
            sub = parts[1] if len(parts) > 1 else ""
            if sub == "include":
                self.think_in_ctx = True
                _ok("[think] <think> blocks kept in context")
            elif sub == "exclude":
                self.think_in_ctx = False
                _ok("[think] <think> blocks stripped from context")
            elif sub == "show":
                self.think_show = True
                _ok("[think] <think> blocks visible in terminal")
            elif sub == "hide":
                self.think_show = False
                _ok("[think] <think> blocks hidden in terminal")
            else:
                ctx_state  = "include" if self.think_in_ctx  else "exclude"
                show_state = "show"    if self.think_show     else "hide"
                print(f"[think] ctx:{ctx_state}  terminal:{show_state}  usage: /think include|exclude|show|hide")
        elif user_input.startswith("/format"):
            self._cmd_format(user_input)
        elif user_input.startswith("/param"):
            self._cmd_param(user_input)
        elif user_input in ("/clear", "/clear kv"):
            kv = user_input == "/clear kv"
            if kv:
                self._evict_kv_cache()
            else:
                self.messages.clear()
                self.last_reply = ""
                self.params.clear()
                self._vars.clear()
                self._last_proc_stdout = ""
                self._load_model_meta()   # re-detect num_ctx, forces Ollama model reload
                print("[context cleared]")
        elif user_input.startswith("/model"):
            self._cmd_model(user_input)
        elif user_input.startswith("/host"):
            self._cmd_host(user_input)
        elif user_input.startswith("/profile"):
            self._cmd_profile(user_input)
        elif user_input.startswith("/switch"):
            self._cmd_switch(user_input)
        elif user_input.startswith("/map"):
            self._cmd_map(user_input)
        elif user_input.startswith("/smartread"):
            self._cmd_smartread(user_input)
        elif user_input.startswith("/readln") or user_input.startswith("/read"):
            self._cmd_read(user_input)
        elif user_input.startswith("/sec"):
            self._cmd_sec(user_input)
        elif user_input.startswith("/view"):
            self._cmd_view(user_input)
        elif user_input == "/watch" or user_input.startswith("/watch "):
            self._cmd_watch(user_input)
        elif user_input == "/yes" or user_input.startswith("/yes "):
            self._cmd_yes(user_input)
        elif user_input.startswith(("/replace_def", "/add_def")):
            self._cmd_def(user_input)
        elif user_input.startswith("/insert_code"):
            _ha = self._extract_hook_args(user_input)
            if self._run_hook("before_insert", _ha):
                self._cmd_insert_code(user_input)
                self._run_hook("after_insert", _ha)
        elif user_input.startswith("/insert"):
            _ha = self._extract_hook_args(user_input)
            if self._run_hook("before_insert", _ha):
                self._cmd_insert(user_input)
                self._run_hook("after_insert", _ha)
        elif user_input.startswith("/edit_code"):
            _ha = self._extract_hook_args(user_input)
            if self._run_hook("before_edit", _ha):
                self._cmd_edit_code(user_input)
                self._run_hook("after_edit", _ha)
        elif user_input.startswith("/edit"):
            _ha = self._extract_hook_args(user_input)
            if self._run_hook("before_edit", _ha):
                self._cmd_edit(user_input)
                self._run_hook("after_edit", _ha)
        elif user_input.startswith("/save_code"):
            self._cmd_save_code(user_input)
        elif user_input.startswith("/save"):
            self._cmd_save(user_input)
        elif user_input.startswith("/write"):
            self._cmd_write(user_input)
        elif user_input.startswith("/run"):
            parts = user_input.split(None, 1)
            if len(parts) < 2:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /run <command>")
            else:
                if self._run_hook("before_run", {"content": parts[1]}):
                    self._cmd_run(parts[1])
                    self._run_hook("after_run", {"content": parts[1]})
        elif user_input.startswith("/script"):
            self._cmd_script(user_input)
        elif user_input.startswith("/prompt"):
            self._cmd_prompt(user_input)
        elif user_input.startswith("/translate"):
            self._cmd_translate(user_input)
        elif user_input.startswith("/jev"):
            self._cmd_jev(user_input)
        elif user_input.startswith("/visual"):
            self._cmd_visual(user_input)
        elif user_input.startswith("/web"):
            self._cmd_web(user_input)
        elif user_input.startswith("/flow"):
            self._cmd_flow(user_input)
        elif user_input == "/loop" or user_input.startswith("/loop "):
            self._cmd_loop(user_input)
        elif user_input.startswith("/proc"):
            self._cmd_proc(user_input)
        elif user_input.startswith("/mcp"):
            self._cmd_mcp(user_input)
        elif user_input.startswith("/parallel"):
            self._cmd_parallel(user_input)
        elif user_input.startswith("/patch_code"):
            _ha = self._extract_hook_args(user_input)
            if self._run_hook("before_patch", _ha):
                self._cmd_patch_code(user_input)
                self._run_hook("after_patch", _ha)
        elif user_input.startswith("/patch"):
            _ha = self._extract_hook_args(user_input)
            if self._run_hook("before_patch", _ha):
                self._cmd_patch(user_input)
                self._run_hook("after_patch", _ha)
        elif user_input.startswith("/fimctx"):
            self._cmd_fill(user_input, use_ctx=True)
        elif user_input.startswith("/fim"):
            self._cmd_fill(user_input)
        elif user_input.startswith("/fix"):
            _ha = self._extract_hook_args(user_input)
            if self._run_hook("before_fix", _ha):
                self._cmd_fix(user_input)
                self._run_hook("after_fix", _ha)
        elif user_input.startswith("/hook"):
            self._cmd_hook(user_input)
        elif user_input.startswith("/ade"):
            print(_ade().status(_HERDR))
        elif user_input.startswith("/bkup"):
            self._cmd_bkup(user_input)
        elif user_input.startswith("/diff"):
            self._cmd_diff(user_input)
        elif user_input.startswith("/alias"):
            self._cmd_alias(user_input)
        elif user_input.startswith("/tempctx"):
            self._cmd_tempctx(user_input)
        elif user_input.startswith("/ask"):  # keep /ask before generic named-agent fallthrough
            self._cmd_ask(user_input)
        elif user_input.startswith("/agent"):
            self._cmd_agent(user_input)
        elif user_input.startswith("/tree"):
            self._cmd_tree(user_input)
        elif user_input.startswith("/ls"):
            self._cmd_ls(user_input)
        elif user_input.startswith("/mkdir"):
            self._cmd_mkdir(user_input)
        elif user_input.startswith("/find"):
            self._cmd_find(user_input)
        elif user_input.startswith("/grep"):
            self._cmd_grep(user_input)
        elif user_input == "/tail" or user_input.startswith("/tail "):
            self._cmd_tail(user_input)
        elif user_input == "/search_code" or user_input.startswith("/search_code "):
            self._cmd_search_code(user_input)
        elif user_input.startswith("/team"):
            self._cmd_team(user_input)
        elif user_input.startswith("/var"):
            self._cmd_var(user_input)
        elif user_input.startswith("/text"):
            self._cmd_text()
        elif user_input.startswith("/role"):
            self._cmd_role(user_input)
        elif user_input.startswith("/config"):
            self._cmd_config(user_input)
        elif user_input.startswith("/proj"):
            self._cmd_proj(user_input)
        elif user_input.startswith("/note"):
            self._cmd_note(user_input)
        elif user_input.startswith("/command"):
            self._cmd_command(user_input)
        elif user_input.startswith("/doc"):
            self._cmd_doc(user_input)
        elif user_input.startswith("/"):
            # check if it's a named agent (e.g. /dbsearcher task)
            name = user_input.split()[0][1:]   # strip leading /
            task = user_input[len(name) + 1:].strip()
            agent_path = self._find_agent_def(name)
            if agent_path:
                self._run_named_agent(name, task, agent_path)
            else:
                _err(f"unknown command: /{name}  (type /help for commands)")
        else:
            _tr_cfg = self._translate_load_cfg() if os.path.isfile(self._TRANSLATE_CFG) else {}
            _tr_on  = _tr_cfg.get("enabled") and _tr_cfg.get("lang") and _tr_cfg.get("lang") != "en"
            _tr_lang = _tr_cfg.get("lang", "en") if _tr_on else "en"
            msg_content = user_input
            if _tr_on:
                _translated_input = self._translate_run(user_input, _tr_lang, "en")
                if _translated_input:
                    msg_content = _translated_input
                    print(f"  [{_tr_lang}→en] {msg_content}")
                else:
                    print(f"  [{_tr_lang}→en] [translation failed — sending original]")
            self.messages.append({"role": "user", "content": msg_content})
            self._sep("AI")
            reply = self._ask_model()
            if reply:
                self.last_reply = reply
                self._last_output = reply
                self.messages.append({"role": "assistant", "content": reply})
                if _tr_on:
                    print(f"\n[translating en → {_tr_lang}...]", end="", flush=True)
                    translated_reply = self._translate_run(reply, "en", _tr_lang)
                    print(f"\r\033[K{_LBLUE}─── {_tr_lang.upper()} ───{_R}")
                    if translated_reply:
                        print(translated_reply)
                        self._last_output = translated_reply
                        self.last_translated_reply = translated_reply
                    else:
                        print("[translation failed]")
                else:
                    for _proc in self._proc_active:
                        proc_out = self._run_proc(_proc, auto=True)
                        if proc_out:
                            for _line in proc_out.splitlines():
                                if _line.startswith("ACTION:"):
                                    self._route(_line[7:].strip(), auto=True)
            elif self.messages:
                self.messages.pop()

    # ── commands ───────────────────────────────────────────────────────────────

    def _cmd_init(self):
        existed = os.path.isdir(BCODER_DIR)
        os.makedirs(SCRIPTS_DIR, exist_ok=True)
        os.makedirs(AGENTS_DIR, exist_ok=True)

        agent_path = os.path.join(BCODER_DIR, "agent.txt")
        if not os.path.exists(agent_path):
            with open(agent_path, "w", encoding="utf-8") as f:
                f.write("""\
# 1bcoder agent configuration
# max_turns     : max tool calls per /agent session
# auto_apply    : apply edits without confirmation prompts
# tools         : tools for /agent (one per line, indented) — minimal set for small models
# advanced_tools: tools for /agent advance — full set for larger models

max_turns = 10
auto_apply = true

tools =
    read
    insert
    save
    patch

advanced_tools =
    read
    run
    insert
    save
    bkup
    diff
    patch
    tree
    find
    map index
    map find
    map idiff
    map diff
    map trace
    map keyword
    help
""")
            print(f"  created  agent.txt")

        profiles_path = os.path.join(BCODER_DIR, "profiles.txt")
        if not os.path.exists(profiles_path):
            with open(profiles_path, "w", encoding="utf-8") as f:
                f.write("""\
# 1bcoder parallel profiles
# Format: name: host|model|outfile host|model|outfile  # optional comment
# Use /parallel profile create to add profiles interactively.
#
# Example:
# review: localhost:11434|ministral3:3b|ans/review.txt localhost:11435|cogito:3b|ans/tests.txt  # code review + unit tests
""")
            print(f"  created  profiles.txt")

        if existed:
            print(f"[init] .1bcoder already existed — missing files created if any")
        else:
            print(f"[init] created .1bcoder/ in {WORKDIR}")

    _FORMAT_MARKER = "Return ONLY text in the requested format."

    def _cmd_format(self, user_input: str):
        fmt = user_input[7:].strip()
        if not fmt:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /format <description>  |  /format clear")
            return
        if fmt == "clear":
            before = len(self.messages)
            self.messages = [m for m in self.messages
                             if not m.get("content", "").startswith(self._FORMAT_MARKER)]
            removed = before - len(self.messages)
            _ok(f"[format] cleared ({removed} message(s) removed)")
            return
        constraint = (
            f"{self._FORMAT_MARKER}\n"
            f"Format: {fmt}\n"
            f"No explanation. No preamble. No repetition of the task. "
            f"No markdown (no headers, no bold, no bullet points, no numbered lists). "
            f"No code fences. No emojis. No <think> blocks. Answer only."
        )
        self.messages.append({"role": "user", "content": constraint})
        _ok(f"[format] applied: {fmt}")

    def _cmd_param(self, user_input: str):
        tokens = user_input.split(None, 2)
        if len(tokens) == 1:
            print(f"  timeout        = {self.timeout}s")
            print(f"  num_ctx        = {self.num_ctx}")
            print(f"  think_exclude  = {not self.think_in_ctx}  (strip <think> blocks from context)")
            print(f"  think_show     = {self.think_show}  (show <think> blocks in terminal)")
            print(f"  log            = {self.log_requests}  (print request body + error detail)")
            print(f"  run_timeout    = {self.params.get('run_timeout', 30)}s  (0 = no timeout, for /run commands)")
            print(f"  ask_limit      = {self.params.get('ask_limit', ASK_RESULT_LIMIT_CHARS)}  (chars, /ask truncation limit)")
            print(f"  ask_show       = {self.params.get('ask_show',  ASK_RESULT_SHOW_CHARS)}  (chars shown when truncated)")
            model_params = {k: v for k, v in self.params.items() if k not in ("ask_limit", "ask_show")}
            if model_params:
                print("  ── model params ──")
                for k, v in model_params.items():
                    print(f"  {k} = {v}")
            return
        if tokens[1] == "clear":
            self.params.clear()
            self.timeout = TIMEOUT
            _ok(f"[params cleared — timeout reset to {TIMEOUT}s]")
            return
        if len(tokens) < 3:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /param <key> <value>  |  /param  |  /param clear")
            return
        key, raw_val = tokens[1], tokens[2]
        # auto-cast: bool → Python bool, number → float/int, else str
        if raw_val.lower() == "true":
            val = True
        elif raw_val.lower() == "false":
            val = False
        else:
            try:
                val = int(raw_val)
            except ValueError:
                try:
                    val = float(raw_val)
                except ValueError:
                    val = raw_val
        if key == "timeout":
            try:
                self.timeout = int(val)
                _ok(f"[param] timeout = {self.timeout}s")
            except (ValueError, TypeError):
                _err("timeout must be an integer number of seconds")
            return
        if key == "think_exclude":
            self.think_in_ctx = not bool(val)
            _ok(f"[param] think_exclude = {not self.think_in_ctx}")
            return
        if key == "think_show":
            self.think_show = bool(val)
            _ok(f"[param] think_show = {self.think_show}")
            return
        if key == "log":
            self.log_requests = bool(val)
            _ok(f"[param] log = {self.log_requests}")
            return
        self.params[key] = val
        _ok(f"[param] {key} = {val}")

    def _cmd_ctx(self, user_input: str):
        parts = user_input.split()
        if len(parts) < 2:
            est = sum(len(m["content"]) for m in self.messages) // 4
            print(f"[ctx limit: {self.num_ctx}  current: ~{est:,}]  usage: /ctx <n> | clear [N] | cut [N] | compact | save <f> | load <f> | savepoint [set|rollback|compact|show] | window [off|first:M last:N mid:rs|bm25|dp|tr limit:K]")
            return
        if parts[1] == "cut" and len(parts) > 2:
            # /ctx cut N — the N oldest messages go, whatever the size
            if not parts[2].isdigit() or int(parts[2]) < 1:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx cut [N]   (N = how many of the oldest messages to remove)")
                return
            n = min(int(parts[2]), len(self.messages))
            del self.messages[:n]
            if self._savepoint is not None:          # an index into messages: it moves with them
                self._savepoint = max(0, self._savepoint - n)
            est = sum(len(m["content"]) for m in self.messages) // 4
            print(f"[ctx cut: removed {n} oldest message(s) — {len(self.messages)} left, ~{est:,} tokens]")
            return
        if parts[1] == "cut":
            est = sum(len(m["content"]) for m in self.messages) // 4
            if est <= self.num_ctx:
                print(f"[ctx: ~{est:,} / {self.num_ctx} — within limit, nothing to cut]")
                return
            removed = 0
            while self.messages and sum(len(m["content"]) for m in self.messages) // 4 > self.num_ctx:
                self.messages.pop(0)
                removed += 1
            print(f"[ctx cut: removed {removed} oldest message(s)]")
            return
        if parts[1] == "save":
            if len(parts) < 3:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx save <name>  (saves to .1bcoder/ctx/<name>.txt)")
                return
            if not self.messages:
                print("[context is empty]")
                return
            save_path = parts[2]
            if not os.path.dirname(save_path):
                if not save_path.endswith(".txt") and not save_path.endswith(".md"):
                    save_path += ".txt"
                os.makedirs(CTX_DIR, exist_ok=True)
                save_path = os.path.join(CTX_DIR, save_path)
            try:
                with open(save_path, "w", encoding="utf-8") as f:
                    for msg in self.messages:
                        f.write(f"=== {msg['role']} ===\n{msg['content']}\n\n")
                self._ctx_autosave_path = save_path
                print(f"[context saved to {save_path} ({len(self.messages)} messages)]")
                self._save_recipe(save_path)
            except OSError as e:
                _err(e)
            return
        if parts[1] == "load":
            if len(parts) < 3:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx load <file>")
                return
            load_path = parts[2]
            if not os.path.dirname(load_path) and not os.path.isfile(load_path):
                candidate = os.path.join(CTX_DIR, load_path)
                if os.path.isfile(candidate):
                    load_path = candidate
            try:
                with open(load_path, "r", encoding="utf-8") as f:
                    text = f.read()
                loaded = []
                current_role = "user"
                for block in re.split(r'=== (user|assistant|system) ===\n', text):
                    block = block.strip()
                    if not block:
                        continue
                    if block in ("user", "assistant", "system"):
                        current_role = block
                    else:
                        loaded.append({"role": current_role, "content": block})
                if not loaded:
                    print(f"[no messages found in {load_path}]")
                    return
                self.messages.extend(loaded)
                self._ctx_autosave_path = load_path
                last_a = next((m["content"] for m in reversed(loaded) if m["role"] == "assistant"), "")
                if last_a:
                    self.last_reply = last_a
                    self._last_output = last_a
                print(f"[loaded {len(loaded)} messages from {load_path}]")
            except FileNotFoundError:
                print(f"file not found: {load_path}")
            except OSError as e:
                _err(e)
            return
        if parts[1] == "savepoint":
            sub = parts[2] if len(parts) > 2 else "set"
            if sub == "set":
                self._savepoint = len(self.messages)
                est = sum(len(m["content"]) for m in self.messages) // 4
                _ok(f"[ctx savepoint] set at message {self._savepoint} (~{est:,} tokens)")
            elif sub == "rollback":
                if self._savepoint is None:
                    print("[ctx savepoint] no savepoint set — use /ctx savepoint set first")
                    return
                removed = len(self.messages) - self._savepoint
                del self.messages[self._savepoint:]
                self._savepoint = None
                _ok(f"[ctx savepoint] rolled back {removed} message(s)")
            elif sub == "compact":
                print("[ctx savepoint compact] use /ctx compact savepoint instead")
            elif sub == "show":
                if self._savepoint is None:
                    print("[ctx savepoint] not set")
                else:
                    since = len(self.messages) - self._savepoint
                    est   = sum(len(m["content"]) for m in self.messages[self._savepoint:]) // 4
                    print(f"[ctx savepoint] at message {self._savepoint}, {since} message(s) since (~{est:,} tokens)")
            else:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx savepoint [set|rollback|compact|show]")
            return
        if parts[1] == "clear":
            if len(parts) > 2 and parts[2] == "view":
                # /ctx clear view [last] [N|all]
                rest = parts[3:]
                from_end = rest and rest[0] == "last"
                if from_end:
                    rest = rest[1:]
                if rest and rest[0] == "all":
                    n = None  # all
                elif rest and rest[0].isdigit():
                    n = int(rest[0])
                else:
                    n = 1
                img_indices = [i for i, m in enumerate(self.messages) if "images" in m]
                if not img_indices:
                    print("[ctx clear view] no images in context")
                    return
                targets = img_indices if n is None else (
                    img_indices[-n:] if from_end else img_indices[:n]
                )
                for i in targets:
                    del self.messages[i]["images"]
                direction = "last" if from_end else "oldest"
                count_label = "all" if n is None else str(len(targets))
                print(f"[ctx clear view] stripped images from {count_label} {direction} message(s)")
                return
            if len(parts) > 2 and parts[2].isdigit():
                n = int(parts[2])
                if n <= 0:
                    print(f"[ctx clear] n must be positive")
                    return
                actual = min(n, len(self.messages))
                del self.messages[-actual:]
                self.last_reply = ""
                self._stats["ctx_clear"] += 1
                print(f"[ctx clear] removed last {actual} message(s), {len(self.messages)} remaining")
                return
            self.messages.clear()
            self.last_reply = ""
            self._stats["ctx_clear"] += 1
            print(f"[context cleared — params and num_ctx ({self.num_ctx}) preserved]")
            return
        if parts[1] == "compose":
            self._ctx_compose(user_input)
            return
        if parts[1] == "compact":
            # /ctx compact N — compact last N messages in place
            if len(parts) > 2 and parts[2].isdigit():
                n = int(parts[2])
                if n <= 0 or n > len(self.messages):
                    print(f"[ctx compact] N must be 1..{len(self.messages)}")
                    return
                to_compact = self.messages[-n:]
                compact_prompt = (
                    f"Summarize these {n} message(s) into a concise context block. "
                    "Include: files read, changes made, decisions, key findings. "
                    "Plain text only. No code fences."
                )
                print(f"[ctx compact] summarizing last {n} message(s)...")
                summary = self._stream_chat(to_compact + [{"role": "user", "content": compact_prompt}])
                print()
                if not summary:
                    print("[ctx compact] failed — context unchanged")
                    return
                del self.messages[-n:]
                self.messages.append({"role": "assistant", "content": f"[compact of {n} message(s)]\n{summary}"})
                self._stats["ctx_compact"] += 1
                _ok(f"[ctx compact] {n} message(s) → 1 summary")
                self._last_output = summary
                return
            # parse: /ctx compact [savepoint] [profile: <name>]
            rest_parts  = parts[2:]
            use_savepoint = "savepoint" in rest_parts
            profile_name  = None
            for idx, p in enumerate(rest_parts):
                if p == "profile:" and idx + 1 < len(rest_parts):
                    profile_name = rest_parts[idx + 1]
                    break
                if p.startswith("profile:") and len(p) > 8:
                    profile_name = p[8:]
                    break

            if use_savepoint:
                if self._savepoint is None:
                    print("[ctx compact] no savepoint set — use /ctx savepoint set first")
                    return
                to_compact = self.messages[self._savepoint:]
                scope_label = "since savepoint"
            else:
                to_compact = list(self.messages)
                scope_label = "full context"

            if not to_compact:
                print(f"[ctx compact] nothing to compact ({scope_label})")
                return

            compact_prompt = (
                "Summarize the above into a concise but complete context block. "
                "Include: files read, changes made, decisions, key findings, current state. "
                "Plain text only. No code fences."
            ) if use_savepoint else (
                "Summarize this entire conversation into a concise but complete context block. "
                "Include: files read, changes made, decisions, key findings, current state of the code. "
                "Plain text only. No code fences. Be thorough — this summary replaces the full history."
            )
            summary_msgs = to_compact + [{"role": "user", "content": compact_prompt}]

            if profile_name:
                # use external model via profile
                workers = _load_profile(profile_name)
                if not workers:
                    print(f"[ctx compact] profile '{profile_name}' not found")
                    return
                host, model, _ = workers[0]
                url, prov = parse_host(host)
                print(f"[ctx compact] summarizing {scope_label} via {model}...")
                try:
                    if prov == "openai":
                        resp = requests.post(f"{url}/v1/chat/completions",
                                             json={"model": model, "messages": summary_msgs, "stream": False},
                                             timeout=300)
                        resp.raise_for_status()
                        summary = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
                    else:
                        resp = requests.post(f"{url}/api/chat",
                                             json={"model": model, "messages": summary_msgs,
                                                   "stream": False, "options": {"num_ctx": self.num_ctx}},
                                             timeout=300)
                        resp.raise_for_status()
                        summary = resp.json().get("message", {}).get("content", "")
                except Exception as e:
                    print(f"[ctx compact] error calling {model}: {e}")
                    return
            else:
                print(f"[ctx compact] summarizing {scope_label}...")
                self._sep("AI")
                summary = self._stream_chat(summary_msgs)

            if not summary:
                print("[ctx compact] failed — context unchanged")
                return

            self._autosave_prompt()
            if use_savepoint:
                del self.messages[self._savepoint:]
                self.messages.append({"role": "user", "content": f"[summary since savepoint]\n{summary}"})
                self._savepoint = None
                _ok(f"[ctx compact] {len(to_compact)} message(s) → summary ({scope_label})")
            else:
                self.messages.clear()
                self.messages.append({"role": "user", "content": f"[session summary]\n{summary}"})
                _ok(f"[ctx compact] context replaced with summary ({len(summary)} chars)")
            self._stats["ctx_compact"] += 1
            self._last_output = summary
            return
        if parts[1] == "list":
            if not os.path.isdir(CTX_DIR):
                print(f"[ctx] no ctx folder found — create .1bcoder/ctx/ and save context files there")
                return
            files = sorted(f for f in os.listdir(CTX_DIR)
                           if os.path.isfile(os.path.join(CTX_DIR, f)))
            if not files:
                print(f"[ctx] .1bcoder/ctx/ is empty")
                return
            print(f"[ctx] .1bcoder/ctx/  ({len(files)} file(s)):")
            for fname in files:
                size = os.path.getsize(os.path.join(CTX_DIR, fname))
                print(f"  {fname}  ({size:,} bytes)")
            return
        if parts[1] == "autosave":
            sub = parts[2] if len(parts) > 2 else "show"
            if sub == "on":
                self._ctx_autosave_enabled = True
                path_note = f" → {self._ctx_autosave_path}" if self._ctx_autosave_path else " (new file on next message)"
                _ok(f"[ctx autosave] enabled{path_note}")
            elif sub == "off":
                self._ctx_autosave_enabled = False
                _ok("[ctx autosave] disabled")
            else:
                state = "on" if self._ctx_autosave_enabled else "off"
                path_note = self._ctx_autosave_path or "(none)"
                print(f"[ctx autosave] {state}  file: {path_note}")
            return
        if parts[1] == "window":
            self._cmd_ctx_window(parts[2:])
            return
        try:
            self.num_ctx = int(parts[1])
            print(f"[ctx set to {self.num_ctx} tokens]")
        except ValueError:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx <number> | cut | compact [N] | save <f> | load <f> | compose | window ...")

    def _cmd_ctx_window(self, args: list) -> None:
        """/ctx window [off | first:M last:N [mid:rs|bm25|dp|tr limit:K]]

        Non-destructive sliding-window projection of self.messages, applied fresh
        at each LLM call site (see _ctx_window_projection) instead of permanently
        cutting history like /ctx cut does.
        """
        w = self._ctx_window
        if not args:
            if not w["enabled"]:
                print("[ctx window] off")
            else:
                mid_note = f"  mid:{w['mid_algo']} limit:{w['mid_limit']}" if w["mid_algo"] else ""
                print(f"[ctx window] on  first:{w['first']} last:{w['last']}{mid_note}")
            return
        if args[0] == "off":
            w["enabled"] = False
            _ok("[ctx window] disabled")
            return
        parsed: dict = {}
        for tok in args:
            if ":" not in tok:
                print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx window off | first:M last:N [mid:rs|bm25|dp|tr limit:K]  (bad token: {tok})")
                return
            key, _, val = tok.partition(":")
            parsed[key] = val
        if "last" not in parsed:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx window off | first:M last:N [mid:rs|bm25|dp|tr limit:K]  (last:N is required)")
            return
        try:
            first = int(parsed.get("first", 0))
            last = int(parsed["last"])
        except ValueError:
            print("[ctx window] first/last must be integers (token counts)")
            return
        mid_algo = parsed.get("mid")
        mid_limit = 0
        if mid_algo is not None:
            if mid_algo not in ("rs", "bm25", "dp", "tr"):
                print("[ctx window] mid must be one of: rs, bm25, dp, tr")
                return
            if "limit" not in parsed:
                print("[ctx window] limit:K is required when mid:<algo> is set")
                return
            try:
                mid_limit = int(parsed["limit"])
            except ValueError:
                print("[ctx window] limit must be an integer (token count)")
                return
        w["enabled"] = True
        w["first"] = first
        w["last"] = last
        w["mid_algo"] = mid_algo
        w["mid_limit"] = mid_limit
        projected = self._ctx_window_projection(self.messages)
        est = sum(len(m.get("content") or "") for m in projected) // 4
        mid_note = f"  mid:{mid_algo} limit:{mid_limit}" if mid_algo else ""
        _ok(f"[ctx window] enabled  first:{first} last:{last}{mid_note}  → ~{est:,} tokens next call ({len(projected)}/{len(self.messages)} messages)")

    # ── /dual: the input is condensed for the question before the question is asked ──
    # None = off, else {whole text of a message: the main points sent instead of it}.
    # The stored messages are never touched (as with /ctx window).
    _dual: dict | None = None
    _DUAL_MIN = 2000        # characters (~500 tokens): a shorter input is sent as it is
    _DUAL_PROMPT = ("What is the most important in this information for the task? Write out up to "
                    "5 points. Copy the names exactly as they are written in the information.")

    def _cmd_dual(self, user_input: str):
        parts = user_input.split()
        sub = parts[1].lower() if len(parts) > 1 else ""
        if len(parts) > 2 or sub not in ("", "on", "off"):
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /dual on | off")
        elif sub == "on":
            self._dual = {}
            _ok("[dual] on - large inputs are condensed for your question before it is answered")
        elif sub == "off":
            self._dual = None
            _ok("[dual] off - the whole texts are sent")
        elif self._dual is None:
            print("[dual] off  usage: /dual on | off")
        else:
            whole = sum(len(m.get("content") or "") for m in self.messages) // 4
            sent = sum(len(self._dual.get(m.get("content"), m.get("content")) or "")
                       for m in self.messages) // 4
            print(f"[dual] on - {len(self._dual)} input(s) condensed, "
                  f"~{sent} tokens sent instead of ~{whole}")

    def _dual_view(self, messages: list) -> list | None:
        """/dual on: a copy of messages with every large input replaced by its main points
        for the last message (the question). Each input goes to the model alone, so it never
        has them all in front of it. None = interrupted (Ctrl+C)."""
        if self._dual is None or not messages:
            return messages
        task = messages[-1].get("content") or ""
        new = []
        for m in messages[:-1]:
            text = m.get("content") or ""
            if (m.get("role") == "user" and not m.get("images") and len(text) > self._DUAL_MIN
                    and text not in self._dual and text not in new):
                new.append(text)
        for n, text in enumerate(new, 1):
            head = text.lstrip().split("\n", 1)[0].strip()[:150]
            print(f"{_DIM}[dual] {n}/{len(new)} {head[:80]} (~{len(text) // 4} tokens){_R}")
            points = self._stream_chat([{"role": "user", "content":
                                         f"{text}\n\nTask: {task}\n\n{self._DUAL_PROMPT}"}])
            if points is None:
                return None
            points = re.sub(r"<think>.*?</think>", "", points, flags=re.DOTALL).strip()
            if not points:
                _warn("[dual] no main points - this input is sent whole")
                continue
            note = f"{head}\n[only the main points of it for the question]\n{points}"
            self._dual[text] = note if len(note) < len(text) else text
            print(f"{_DIM}[dual] ~{len(text) // 4} -> ~{len(self._dual[text]) // 4} tokens{_R}")
        if new:
            self._sep("AI")
        return [dict(m, content=self._dual[m["content"]])
                if m.get("role") == "user" and not m.get("images")
                and m.get("content") in self._dual else m
                for m in messages[:-1]] + messages[-1:]

    def _ask_model(self) -> str | None:
        """The reply to the last message of the chat: /dual, /ctx window, /watch applied."""
        view = self._dual_view(self.messages)
        if view is None:
            return None
        return self._stream_chat(self._with_watched(self._ctx_window_projection(view)))

    def _ctx_window_projection(self, messages: list) -> list:
        """Non-destructive windowed projection of messages for the current /ctx window
        settings: fixed head (first) + sliding tail (last) + optional mid-selection.
        Returns messages unchanged when window is off or too short to matter."""
        w = self._ctx_window
        if not w["enabled"] or len(messages) <= 1:
            return messages
        first_budget = w["first"]
        last_budget = w["last"]
        last_idx_start = len(messages) - 1
        used = len(messages[-1].get("content") or "") // 4
        for i in range(len(messages) - 2, -1, -1):
            toks = len(messages[i].get("content") or "") // 4
            if used + toks > last_budget:
                break
            used += toks
            last_idx_start = i
        first_idx_end = 0
        if first_budget > 0:
            used = 0
            for i in range(len(messages)):
                toks = len(messages[i].get("content") or "") // 4
                if used + toks > first_budget:
                    break
                used += toks
                first_idx_end = i + 1
        if first_idx_end >= last_idx_start:
            return messages
        mid_candidates = messages[first_idx_end:last_idx_start]
        mid_selected = []
        if w["mid_algo"] and mid_candidates:
            algo = w["mid_algo"]
            limit_tokens = w["mid_limit"]
            if algo == "rs":
                mid_selected = _rs_select_messages(mid_candidates, limit_tokens)
            else:
                query_terms = (messages[-1].get("content") or "").lower().split()
                if algo == "bm25":
                    mid_selected = _bm25_select_messages(mid_candidates, query_terms, limit_tokens)
                elif algo == "dp":
                    mid_selected = _dp_select_messages(mid_candidates, query_terms, limit_tokens)
                elif algo == "tr":
                    mid_selected = _tr_select_messages(mid_candidates, limit_tokens)
        return messages[:first_idx_end] + mid_selected + messages[last_idx_start:]

    def _resolve_ctx_path(self, fname: str) -> str:
        """Resolve ctx file path: full path → as-is; bare name → ctx/ then projects/<key>/;
        prefix/name → projects/prefix/name."""
        if os.path.isfile(fname):
            return fname
        # bare filename — no directory component
        if not os.path.dirname(fname):
            candidate = os.path.join(CTX_DIR, fname)
            if os.path.isfile(candidate):
                return candidate
            if self._proj_key:
                candidate = os.path.join(PROJECTS_DIR, self._proj_key, fname)
                if os.path.isfile(candidate):
                    return candidate
            return fname  # not found — return as-is, caller handles error
        # has directory component like ABC-123/file.txt
        candidate = os.path.join(PROJECTS_DIR, fname)
        if os.path.isfile(candidate):
            return candidate
        return fname

    def _ctx_compose(self, user_input: str):
        """Compose ctx files with content-level dedup.

        /ctx compose add <file|N,M,N-M|all>   add to queue (N refs last /proj find)
        /ctx compose list                          show queue with sizes
        /ctx compose clear                         clear queue
        /ctx compose run [output.txt]              merge queue → file (dedup by content)
        /ctx compose <f1> <f2> ...                 direct compose → print or load
        """
        tokens = user_input.split(None, 2)  # ["/ctx", "compose", rest]
        rest   = tokens[2].strip() if len(tokens) > 2 else ""
        sub    = rest.split()[0] if rest else ""

        def _parse_ctx_file(path: str) -> list:
            """Parse ctx file → list of {role, content} dicts."""
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError as e:
                _err(f"cannot read {path}: {e}")
                return []
            msgs = []
            current_role = "user"
            for block in re.split(r'=== (user|assistant|system) ===\n', text):
                block = block.strip()
                if not block:
                    continue
                if block in ("user", "assistant", "system"):
                    current_role = block
                else:
                    msgs.append({"role": current_role, "content": block})
            return msgs

        def _queue_size_info():
            total = sum(os.path.getsize(p) for p in self._compose_queue if os.path.isfile(p))
            return f"{len(self._compose_queue)} file(s)  /  {total:,} bytes total"

        def _do_append(path: str):
            resolved = self._resolve_ctx_path(path)
            if not os.path.isfile(resolved):
                _err(f"file not found: {path}")
                return
            size = os.path.getsize(resolved)
            self._compose_queue.append(resolved)
            _ok(f"[compose] + {os.path.basename(resolved)}  ({size:,} bytes)")
            print(f"[compose] queue: {_queue_size_info()}")

        if sub == "add":
            arg = rest.split(None, 1)[1].strip() if len(rest.split(None, 1)) > 1 else ""
            if not arg:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx compose add <file|N,M|all>")
                return
            if arg == "all":
                if not self._last_find_results:
                    print("[compose] no /proj find results — run /proj find first")
                    return
                for p in self._last_find_results:
                    _do_append(p)
            elif re.match(r'^[\d,\s]+$', arg):
                # comma-separated numbers
                indices = [int(x.strip()) - 1 for x in arg.split(",") if x.strip().isdigit()]
                for idx in indices:
                    if 0 <= idx < len(self._last_find_results):
                        _do_append(self._last_find_results[idx])
                    else:
                        _warn(f"[compose] no result #{idx + 1}")
            else:
                _do_append(arg)

        elif sub == "list":
            if not self._compose_queue:
                print("[compose] queue is empty")
                return
            running = 0
            for i, p in enumerate(self._compose_queue, 1):
                size = os.path.getsize(p) if os.path.isfile(p) else 0
                running += size
                print(f"  {i}. {os.path.basename(p)}  ({size:,} bytes)  [total: {running:,}]")

        elif sub == "clear":
            self._compose_queue.clear()
            _ok("[compose] queue cleared")

        elif sub == "run":
            run_args = rest.split(None, 1)
            output = run_args[1].strip() if len(run_args) > 1 else ""
            if not self._compose_queue:
                print("[compose] queue is empty — use /ctx compose add first")
                return
            self._ctx_compose_merge(self._compose_queue, output)

        elif rest and not sub.startswith(".") and not os.path.sep in sub and sub not in ("add", "list", "clear", "run"):
            # treat whole rest as space-separated file list (direct mode)
            files = rest.split()
            if not files:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx compose <f1> <f2> ... | append | list | clear | run")
                return
            self._ctx_compose_merge(files, "")

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ctx compose add <file|N,M|all> | list | clear | run [output.txt]")
            print("       /ctx compose <f1> <f2> ...   (direct mode)")

    def _ctx_compose_merge(self, file_list: list, output: str):
        """Merge ctx files with content-level dedup, write to output or load into context."""
        all_msgs = []
        seen = set()
        for path in file_list:
            resolved = self._resolve_ctx_path(path)
            if not os.path.isfile(resolved):
                _warn(f"[compose] skipping missing: {path}")
                continue
            msgs = []
            current_role = "user"
            try:
                with open(resolved, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError as e:
                _err(f"cannot read {resolved}: {e}")
                continue
            for block in re.split(r'=== (user|assistant|system) ===\n', text):
                block = block.strip()
                if not block:
                    continue
                if block in ("user", "assistant", "system"):
                    current_role = block
                else:
                    msgs.append({"role": current_role, "content": block})
            added = 0
            for msg in msgs:
                key = msg["content"]
                if key not in seen:
                    seen.add(key)
                    all_msgs.append(msg)
                    added += 1
            skipped = len(msgs) - added
            print(f"  {os.path.basename(resolved)}: {added} messages added, {skipped} duplicates skipped")

        if not all_msgs:
            print("[compose] nothing to write")
            return

        total_chars = sum(len(m["content"]) for m in all_msgs)
        if output:
            if not os.path.dirname(output):
                if not output.endswith(".txt") and not output.endswith(".md"):
                    output += ".txt"
                os.makedirs(CTX_DIR, exist_ok=True)
                output = os.path.join(CTX_DIR, output)
            try:
                with open(output, "w", encoding="utf-8") as f:
                    for msg in all_msgs:
                        f.write(f"=== {msg['role']} ===\n{msg['content']}\n\n")
                _ok(f"[compose] {len(all_msgs)} messages → {output}  (~{total_chars // 4:,} tokens)")
                _info(f"  Load with: /ctx load {output}")
            except OSError as e:
                _err(f"cannot write {output}: {e}")
        else:
            # no output file — load directly into context
            self.messages.extend(all_msgs)
            _ok(f"[compose] {len(all_msgs)} messages loaded into context  (~{total_chars // 4:,} tokens)")

    def _cmd_tempctx(self, user_input: str):
        """Manage the agent's internal context limit and message history."""
        parts = user_input.split()
        sub   = parts[1] if len(parts) > 1 else ""

        # /tempctx N — set agent context limit (works outside agent too)
        if sub.isdigit():
            self._agent_ctx = int(sub)
            _ok(f"[tempctx] agent context limit set to {self._agent_ctx:,} tokens")
            return

        if not self._in_agent:
            limit = self._agent_ctx or self.num_ctx
            src   = f"set to {self._agent_ctx:,}" if self._agent_ctx else f"default ({self.num_ctx:,})"
            print(f"[tempctx] agent context limit: {src} tokens")
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /tempctx N | cut | clear | show")
            return

        limit = self._agent_ctx or self.num_ctx
        if sub == "cut":
            before = len(self._agent_msgs)
            while (sum(len(m["content"]) for m in self._agent_msgs) // 4 > limit
                   and len(self._agent_msgs) > 2):
                self._agent_msgs.pop(1)   # keep index 0 (system msg)
            removed = before - len(self._agent_msgs)
            est = sum(len(m["content"]) for m in self._agent_msgs) // 4
            print(f"[tempctx cut] removed {removed} message(s) — ~{est:,}/{limit:,} tokens remaining")
        elif sub == "clear":
            del self._agent_msgs[2:]      # keep system msg + initial task
            est = sum(len(m["content"]) for m in self._agent_msgs) // 4
            print(f"[tempctx clear] reset to system+task — ~{est:,} tokens")
        elif sub == "show":
            est = sum(len(m["content"]) for m in self._agent_msgs) // 4
            pct = est * 100 // limit
            src = f"set" if self._agent_ctx else "= num_ctx"
            print(f"[tempctx] {len(self._agent_msgs)} messages  ~{est:,}/{limit:,} tokens ({pct}%)  limit {src}")
        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /tempctx N | cut | clear | show")
            print("  N     — set agent context limit to N tokens (persists across agents)")
            print("  cut   — remove oldest messages until context fits within limit")
            print("  clear — reset to system prompt + task only")
            print("  show  — display agent context usage vs limit")

    def _cmd_model(self, user_input: str = ""):
        tokens = user_input.split()
        save_ctx  = "-sc" in tokens or "save-context" in tokens
        clear_kv  = "-cc" in tokens or "clear-cache" in tokens
        flag_strs = {"-sc", "save-context", "-cc", "clear-cache"}
        args = [t for t in tokens[1:] if t not in flag_strs]

        # evict KV cache of the current model before switching
        if clear_kv:
            self._evict_kv_cache()

        # refresh model list from server
        try:
            refreshed = list_models(self.base_url, self.provider)
            if refreshed:
                self.models = refreshed
        except Exception:
            pass

        if args:
            # /model <name> — set directly by name
            name = args[0]
            if name not in self.models:
                print(f"[model] '{name}' not in available models — connecting anyway")
            self.model = name
            self._load_model_meta()
            if not save_ctx:
                self.messages.clear()
                print(f"[switched to {self.model}, context cleared]")
            else:
                print(f"[switched to {self.model}, context kept]")
            flags = (" -sc" if save_ctx else "") + (" -cc" if clear_kv else "")
            self.cmd_history.append(f"/model {name}{flags}")
            return

        # interactive selection by number
        print("Available models:")
        for i, m in enumerate(self.models, 1):
            print(f"  {i}. {m}")
        raw = self._prompt_input("  type number:")
        if not raw:
            print("[cancelled]")
            return
        try:
            idx = int(raw) - 1
            if 0 <= idx < len(self.models):
                self.model = self.models[idx]
                self._load_model_meta()
                if not save_ctx:
                    self.messages.clear()
                    print(f"[switched to {self.model}, context cleared]")
                else:
                    print(f"[switched to {self.model}, context kept]")
                flags = (" -sc" if save_ctx else "") + (" -cc" if clear_kv else "")
                self.cmd_history.append(f"/model {self.model}{flags}")
            else:
                print("invalid choice")
        except ValueError:
            print("type a number")

    def _cmd_host(self, user_input: str):
        tokens = user_input.split()
        save_ctx = "-sc" in tokens or "save-context" in tokens
        args = [t for t in tokens[1:] if t not in ("-sc", "save-context")]
        raw = args[0] if args else ""
        if not raw:
            print(f"[current host: {self.base_url} ({self.provider})]  usage: /host <url> [-sc]")
            return
        new_url, new_provider = parse_host(raw)
        try:
            new_models = list_models(new_url, new_provider)
            self.base_url = new_url
            self.provider = new_provider
            self.models = new_models
            self.model = new_models[0]
            self._load_model_meta()
            if not save_ctx:
                self.messages.clear()
                print(f"[connected to {new_url} ({new_provider}), model: {self.model}, context cleared]")
            else:
                print(f"[connected to {new_url} ({new_provider}), model: {self.model}, context kept]")
            self.cmd_history.append(f"/host {raw}" + (" -sc" if save_ctx else ""))
        except requests.exceptions.ConnectionError:
            print(f"cannot connect to {new_url}")
        except requests.exceptions.HTTPError as e:
            _err(e)

    # ── /profile ───────────────────────────────────────────────────────────────

    def _cmd_profile(self, user_input: str):
        tokens = user_input.split()
        sub    = tokens[1].lower() if len(tokens) > 1 else ""

        if sub == "list":
            profiles = _list_profiles()
            if not profiles:
                print("[profile] no profiles found")
                return
            for pname, wlist, comment, source in profiles:
                tag = f"  # {comment}" if comment else ""
                print(f"  {pname} ({source}){tag}")
                for host, model, outfile in wlist:
                    print(f"      {host}  |  {model}  |  {outfile}")
            return

        if sub == "show":
            pname = tokens[2] if len(tokens) > 2 else ""
            if not pname:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /profile show <name>")
                return
            found = False
            for pf, source in ((PROFILES_FILE, "local"), (GLOBAL_PROFILES_FILE, "global")):
                if not os.path.exists(pf):
                    continue
                with open(pf, encoding="utf-8") as f:
                    content = f.read()
                import re as _re
                m = _re.search(rf'^{_re.escape(pname)}:\s*\n((?:[ \t]+\S.*\n?)+)',
                               content, _re.MULTILINE)
                if m:
                    print(f"[profile:{pname}] ({source}: {pf})")
                    for line in m.group(1).splitlines():
                        print(f"  {line.strip()}")
                    found = True
                    break
            if not found:
                print(f"[profile] '{pname}' not found")
            return

        if sub == "add":
            pname = tokens[2] if len(tokens) > 2 else ""
            if not pname:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /profile add <name>")
                return
            existing     = _load_profile(pname) or []
            safe_model   = self.model.replace(":", "-").replace("/", "-")
            default_file = f"ans/{safe_model}.txt"
            outfile      = self._prompt_input(f"  output file [{default_file}]:").strip() or default_file
            existing.append((self.base_url, self.model, outfile))
            replaced = _save_profile(pname, existing)
            print(f"[profile] added {self.base_url}|{self.model}|{outfile} "
                  f"to '{pname}' ({'updated' if replaced else 'created'})")
            return

        if sub == "save":
            pname = tokens[2] if len(tokens) > 2 else ""
            if not pname:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /profile save <name>")
                return
            safe_model   = self.model.replace(":", "-").replace("/", "-")
            default_file = f"ans/{safe_model}.txt"
            outfile      = self._prompt_input(f"  output file [{default_file}]:").strip() or default_file
            replaced     = _save_profile(pname, [(self.base_url, self.model, outfile)])
            print(f"[profile] {'updated' if replaced else 'saved'} '{pname}' → "
                  f"{self.base_url}|{self.model}|{outfile}")
            return

        # unknown subcommand — print usage
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /profile list | show <name> | add <name> | save <name>")
        print("       Profiles stored in .1bcoder/profiles.txt")

    # ── /switch ────────────────────────────────────────────────────────────────

    def _cmd_switch(self, user_input: str):
        tokens = user_input.split()
        sub    = tokens[1].lower() if len(tokens) > 1 else ""

        if sub == "restore":
            if self._switch_saved is None:
                print("[switch] nothing to restore")
                return
            saved = self._switch_saved
            if saved["provider"] == "ollama":
                raw_host = saved["base_url"]
            else:
                raw_host = ("openai://"
                            + saved["base_url"]
                            .removeprefix("http://")
                            .removeprefix("https://"))
            self._cmd_host(f"/host {raw_host} -sc")
            self._cmd_model(f"/model {saved['model']} -sc")
            print(f"[switch] restored → {saved['model']}")
            self._switch_saved = None
            return

        if sub == "profile":
            profiles = _list_profiles()
            if not profiles:
                print("[switch] no profiles found")
                return
            for i, (pname, wlist, comment, source) in enumerate(profiles, 1):
                tag = f"  # {comment}" if comment else ""
                print(f"  {i}. {pname} ({source}){tag}")
                for host, model, outfile in wlist:
                    print(f"        {host}  |  {model}  |  {outfile}")
            raw = self._prompt_input("  type number:").strip()
            if not raw:
                print("[cancelled]")
                return
            try:
                idx = int(raw) - 1
                if not (0 <= idx < len(profiles)):
                    print("invalid choice")
                    return
            except ValueError:
                print("type a number")
                return
            pname, wlist, _, _ = profiles[idx]
            host, model, _ = wlist[0]
            self._switch_saved = {"base_url": self.base_url, "provider": self.provider, "model": self.model}
            self._cmd_host(f"/host {host} -sc")
            self._cmd_model(f"/model {model} -sc")
            print(f"[switch] → {pname} ({model}) | restore with /switch restore")
            return

        if not sub:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /switch <profile-name> | /switch profile | /switch restore")
            return

        workers = _load_profile(sub)
        if not workers:
            print(f"[switch] profile '{sub}' not found")
            profiles = _list_profiles()
            if profiles:
                print("  known profiles: " + ", ".join(p[0] for p in profiles))
            return

        host, model, _ = workers[0]
        self._switch_saved = {"base_url": self.base_url, "provider": self.provider, "model": self.model}
        self._cmd_host(f"/host {host} -sc")
        self._cmd_model(f"/model {model} -sc")
        print(f"[switch] → {sub} ({model}) | restore with /switch restore")

    # ── /tree ──────────────────────────────────────────────────────────────────

    def _cmd_tree(self, user_input: str):
        tokens = user_input.split()[1:]  # drop "/tree"

        # parse flags
        depth      = 4
        inject_ctx = False
        path_arg   = None

        i = 0
        while i < len(tokens):
            t = tokens[i]
            if t == "-d" and i + 1 < len(tokens):
                try:
                    depth = int(tokens[i + 1])
                except ValueError:
                    _err(f"invalid depth: {tokens[i+1]}")
                    return
                i += 2
            elif t == "ctx":
                inject_ctx = True
                i += 1
            elif not t.startswith("-"):
                path_arg = t
                i += 1
            else:
                i += 1

        root = os.path.join(WORKDIR, path_arg) if path_arg else WORKDIR
        root = os.path.normpath(root)

        if not os.path.isdir(root):
            _err(f"not a directory: {root}")
            return

        display_root = path_arg if path_arg else os.path.basename(root)

        # ── build tree ────────────────────────────────────────────────────
        term_lines  = [f"{_CYAN}{display_root}/{_R}"]   # colored for terminal
        plain_lines = [f"{display_root}/"]              # plain for context
        n_dirs = 0
        n_files = 0

        def _walk(dirpath: str, prefix: str, current_depth: int):
            nonlocal n_dirs, n_files
            if current_depth > depth:
                return
            try:
                entries = sorted(os.listdir(dirpath))
            except PermissionError:
                return

            # split into dirs and files, skip noisy dirs
            dirs  = [e for e in entries
                     if os.path.isdir(os.path.join(dirpath, e))
                     and e not in self._FIND_SKIP_DIRS]
            files = [e for e in entries
                     if os.path.isfile(os.path.join(dirpath, e))]

            children = [(e, True) for e in dirs] + [(e, False) for e in files]

            for idx, (name, is_dir) in enumerate(children):
                is_last    = idx == len(children) - 1
                connector  = "└── " if is_last else "├── "
                child_pref = prefix + ("    " if is_last else "│   ")

                if is_dir:
                    n_dirs += 1
                    term_lines.append(f"{prefix}{_DIM}{connector}{_R}{_CYAN}{name}/{_R}")
                    plain_lines.append(f"{prefix}{connector}{name}/")
                    if current_depth < depth:
                        _walk(os.path.join(dirpath, name), child_pref, current_depth + 1)
                    else:
                        # depth limit reached — hint there's more inside
                        try:
                            inner = os.listdir(os.path.join(dirpath, name))
                            inner_count = len(inner)
                        except PermissionError:
                            inner_count = 0
                        if inner_count:
                            term_lines.append(f"{child_pref}{_DIM}… ({inner_count} entries){_R}")
                            plain_lines.append(f"{child_pref}… ({inner_count} entries)")
                else:
                    n_files += 1
                    term_lines.append(f"{prefix}{_DIM}{connector}{name}{_R}")
                    plain_lines.append(f"{prefix}{connector}{name}")

        _walk(root, "", 1)

        summary_t = f"\n{_DIM}{n_dirs} director{'ies' if n_dirs != 1 else 'y'}, {n_files} file{'s' if n_files != 1 else ''}{_R}"
        summary_p = f"\n{n_dirs} director{'ies' if n_dirs != 1 else 'y'}, {n_files} file{'s' if n_files != 1 else ''}"

        for line in term_lines:
            print(line)
        print(summary_t)

        # ── inject into context ───────────────────────────────────────────
        if n_dirs + n_files > 0:
            ctx_text = "\n".join(plain_lines) + summary_p
            if not inject_ctx:
                inject_ctx = self._confirm("Add tree to context? [Y/n]", ctx_add=ctx_text)
            if inject_ctx and not self._in_agent:
                self.messages.append({"role": "user", "content": ctx_text})
                _ok(f"[tree] injected into context ({len(plain_lines)} lines)")

    # ── /search_code ───────────────────────────────────────────────────────────
    # magura consensus on this folder: meaning + task history + code identifiers + glossary + boyan.
    # A command, not an alias: models write it with quotes ("/search_code "a b"") and
    # flags copied from other commands (-c); a text alias put them into a shell line and
    # broke it. Here the words go to magura as one argument, without a shell.

    _SEARCH_CODE_TIMEOUT = 300

    @staticmethod
    def _search_code_query(text: str) -> str:
        """The words of the task: -x / --x tokens (with an =value, quoted or not) and quotes dropped."""
        text = re.sub(r'''(?:^|(?<=\s))--?[\w-]+(?:=(?:"[^"]*"|'[^']*'|\S*))?''', " ", text)
        text = re.sub(r'["“”«»`]', " ", text)
        words = (w.strip("'") for w in text.split() if not w.startswith("-"))   # 'x' but don't
        return " ".join(w for w in words if w)

    def _cmd_search_code(self, user_input: str):
        query = self._search_code_query(user_input[len("/search_code"):])
        if not query:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /search_code <words of the task>")
            return
        import shutil
        exe = shutil.which("magura")
        has_index = any(os.path.exists(os.path.join(WORKDIR, p))
                        for p in (".simargl", ".gamayun", ".svitovyd", ".boyan"))   # .<tool>/<name>/
        out = None
        if exe and has_index:
            try:
                p = subprocess.run([exe, "consensus", query], capture_output=True, encoding="utf-8",
                                   errors="replace", timeout=self._SEARCH_CODE_TIMEOUT, cwd=WORKDIR)
                if p.returncode == 0:
                    out = ((p.stdout or "") + (p.stderr or "")).strip() or "(no output)"
            except subprocess.TimeoutExpired:
                pass
        if out is None:                            # no magura, no index here, or it failed: the own map
            out = self._search_code_map(query)
        print(out)
        self._last_output = out
        if not self._in_agent and self._confirm("Add to context? [Y/n]:", ctx_add=out):
            self.messages.append({"role": "user", "content": f"[search_code: {query}]\n{out}"})

    def _search_code_map(self, query: str, top: int = 10) -> str:
        """/search_code without simargl indexes: svitovyd's word → identifier → file search
        (map_query.files_for_text) on 1bcoder's own .1bcoder/map.txt, built on first use."""
        map_path = os.path.join(BCODER_DIR, "map.txt")
        if not os.path.exists(map_path):
            print(f"{_DIM}[search_code] no index here — building the code map once (/map index){_R}")
            import contextlib
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self._map_index(WORKDIR, 2)                     # its progress bars are not the agent's business
            if not os.path.exists(map_path):
                return "No index here and the code map could not be built — search with /grep instead"
        r = map_query.files_for_text(map_path, query, top=50)
        files = [x for x in r["files"] if os.path.isfile(os.path.join(WORKDIR, x["file"]))]
        gone = len(r["files"]) - len(files)
        if not files:
            return ("Nothing in the code map matches these words (code identifiers only, no task history) "
                    "— search with /grep for one identifier instead")
        lines = ["Files for the task — code map (identifiers of the code; no task history, no meaning search):"]
        for i, x in enumerate(files[:top], 1):
            lines.append(f"{i:>3}. {x['file']}")
            lines.append(f"       defines: {', '.join(x['names'])}"[:117])
        if gone:
            lines.append(f"({gone} file(s) in the map are no longer on disk — /map index refreshes it)")
        if r["words"]:
            lines.append(f"Words of the task the code knows: {', '.join(w['word'] for w in r['words'][:12])}")
        return "\n".join(lines)

    # ── /ls ────────────────────────────────────────────────────────────────────

    def _cmd_ls(self, user_input: str):
        tokens   = user_input.split()[1:]  # drop "/ls"
        path_arg = tokens[0] if tokens else None

        target = os.path.normpath(os.path.join(WORKDIR, path_arg) if path_arg else WORKDIR)
        if not os.path.isdir(target):
            _err(f"not a directory: {target}")
            return

        try:
            entries = sorted(os.listdir(target))
        except OSError as e:
            _err(e)
            return

        dirs  = [e for e in entries
                 if os.path.isdir(os.path.join(target, e)) and e not in self._FIND_SKIP_DIRS]
        files = [e for e in entries if os.path.isfile(os.path.join(target, e))]

        display = path_arg if path_arg else "."
        lines = [f"{e}/" for e in dirs] + files
        if not lines:
            print(f"{display}/  (empty)")
            output = f"{display}/  (empty)"
        else:
            print(f"{display}/")
            for l in lines:
                print(f"  {l}")
            output = f"{display}/\n" + "\n".join(f"  {l}" for l in lines)

        self._last_output = output
        if not self._in_agent:
            self.messages.append(
                {"role": "user", "content": f"[ls: {display}]\n```\n{output}\n```"}
            )

    # ── /mkdir ─────────────────────────────────────────────────────────────────

    def _cmd_mkdir(self, user_input: str):
        tokens = user_input.split()[1:]  # drop "/mkdir"
        if not tokens:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /mkdir <path> [path2 ...]")
            return

        created, failed = [], []
        for path_arg in tokens:
            target = os.path.normpath(os.path.join(WORKDIR, path_arg))
            already = os.path.isdir(target)
            try:
                os.makedirs(target, exist_ok=True)
            except OSError as e:
                _err(f"{path_arg}: {e}")
                failed.append(path_arg)
                continue
            if already:
                print(f"[mkdir] already exists: {path_arg}")
            else:
                print(f"[mkdir] created: {path_arg}")
                created.append(path_arg)

        output = (f"created: {', '.join(created)}" if created
                  else "nothing created — path(s) already existed" if not failed
                  else "failed to create: " + ", ".join(failed))
        self._last_output = output
        if not self._in_agent:
            self.messages.append(
                {"role": "user", "content": f"[mkdir: {' '.join(tokens)}]\n{output}"}
            )

    # ── /find ──────────────────────────────────────────────────────────────────

    _FIND_SKIP_DIRS = frozenset({
        ".git", ".hg", ".svn",
        "node_modules", "__pycache__", ".venv", "venv", "env",
        ".1bcoder", "dist", "build", ".mypy_cache", ".pytest_cache",
    })

    def _cmd_grep(self, user_input: str):
        """grep -rn semantics over the project, pure Python (Windows has no grep)."""
        arg_str = user_input[len("/grep"):].strip()
        if not arg_str:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /grep [-i] [-l] [-c] [-v] [-w] [-x] [-F|-E] [--include=GLOB] <pattern> [path ...]")
            return
        o = _grep_parse(arg_str)
        if not o["patterns"]:
            print("[grep] no pattern given")
            return
        rx, literal = _grep_regex(o)
        MAX_LINES, MAX_COL = 60, 240
        import fnmatch

        targets, missing, fixed = [], [], []
        for p in o["paths"] or ["."]:
            full = p if os.path.isabs(p) else os.path.join(WORKDIR, p)
            if os.path.exists(full):
                targets.append(full)
                continue
            # small models garble paths: the path fixer (/read's) tries the nearest real one
            alt = None
            if not os.path.isabs(p):
                here = os.getcwd()
                try:
                    os.chdir(WORKDIR)
                    alt = _fix_path(p)
                except OSError:
                    alt = None
                finally:
                    os.chdir(here)
            if alt:
                targets.append(os.path.join(WORKDIR, alt))
                fixed.append((p, alt))
            else:
                missing.append(full)

        def files():
            for t in targets:
                if os.path.isfile(t):
                    yield t
                    continue
                for dirpath, dirnames, filenames in os.walk(t):
                    dirnames[:] = sorted(d for d in dirnames if d not in self._FIND_SKIP_DIRS and not d.startswith("."))
                    for fname in sorted(filenames):
                        if o["include"] and not any(fnmatch.fnmatch(fname, g) for g in o["include"]):
                            continue
                        if o["exclude"] and any(fnmatch.fnmatch(fname, g) for g in o["exclude"]):
                            continue
                        yield os.path.join(dirpath, fname)

        def rel(path):
            r = os.path.relpath(path, WORKDIR)
            return (path if r.startswith("..") else r).replace("\\", "/")

        MAX_BYTES = 2_000_000                 # bundles and data dumps, not code
        out, hit_files, total = [], [], 0
        for full in files():
            try:
                if os.path.getsize(full) > MAX_BYTES:
                    continue
                with open(full, "rb") as fh:
                    raw = fh.read()
                if b"\x00" in raw[:8192]:
                    continue
                content = raw.decode("utf-8", errors="replace")
                # one search over the whole text first: most files have no match,
                # and splitting them into lines is what made a tree search slow
                if not o["v"] and not rx.search(content):
                    continue
                n = 0
                for lineno, line in enumerate(content.splitlines(), 1):
                    if bool(rx.search(line)) == o["v"]:
                        continue
                    n += 1
                    if not (o["l"] or o["c"]) and len(out) < MAX_LINES:
                        out.append(f"{rel(full)}:{lineno}:{line[:MAX_COL]}{' ...' if len(line) > MAX_COL else ''}")
                    if o["max_count"] and n >= o["max_count"]:
                        break
            except OSError:
                continue
            if n:
                total += n
                hit_files.append(rel(full))
                if o["l"] and len(out) < MAX_LINES:
                    out.append(rel(full))
                elif o["c"] and len(out) < MAX_LINES:
                    out.append(f"{rel(full)}:{n}")

        lines = [f"grep: {rel(m)}: No such file or directory" for m in missing]
        lines += [f"grep: {p}: not found - searched {a} instead" for p, a in fixed]
        lines += out
        shown = len(out)
        listed = len(hit_files) if (o["l"] or o["c"]) else total
        if listed > shown:
            lines.append(f"... {listed - shown} more (showing {shown}); narrow the pattern or the path")
        notes = []
        if literal:
            notes.append("searched as plain text: " + ", ".join(literal))
        if o["ignored"]:
            notes.append("ignored options: " + " ".join(o["ignored"]))
        summary = f"[grep] {total} matching line(s) in {len(hit_files)} file(s)" + (f"; {'; '.join(notes)}" if notes else "")
        lines.append(summary if (total or notes or missing) else "[grep] no matches")
        text = "\n".join(lines)
        print(text)
        self._last_output = text
        self._vars["grep_files"] = ",".join(hit_files)
        if self._confirm("Add results to context? [Y/n]", ctx_add=text) and not self._in_agent:
            self.messages.append({"role": "user", "content": f"[grep {arg_str}]\n{text}"})
            _ok("[grep] injected into context")

    def _cmd_tail(self, user_input: str):
        """The last lines of a file (a log): numbered, a progress bar's \\r rewrites as their last state,
        repeats squeezed (logtools - the same reading /flow keep uses)."""
        import logtools
        parts = user_input.split()[1:]
        n, rest = 40, []
        i = 0
        while i < len(parts):                       # /tail f 60, /tail -n 60 f, /tail -60 f
            p = parts[i]
            if p == "-n" and i + 1 < len(parts) and parts[i + 1].isdigit():
                n, i = int(parts[i + 1]), i + 2
                continue
            if re.fullmatch(r"-?\d+", p) and (rest or i == len(parts) - 1 or p.startswith("-")):
                n = abs(int(p))
            else:
                rest.append(p)
            i += 1
        if not rest:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /tail <file> [N]")
            return
        path = " ".join(rest).strip("\"'")
        full = path if os.path.isabs(path) else os.path.join(WORKDIR, path)
        if not os.path.isfile(full):
            print(f"tail: {path}: No such file")
            return
        rows = logtools.lines(full)
        n = max(1, min(n, 400))
        text = f"[tail {path}: the last {min(n, len(rows))} of {len(rows)} lines]\n" + logtools.tail_of(rows, n)
        print(text)
        self._last_output = text
        if self._confirm("Add to context? [Y/n]", ctx_add=text) and not self._in_agent:
            self.messages.append({"role": "user", "content": text})
            _ok("[tail] injected into context")

    def _cmd_find(self, user_input: str):
        tokens = user_input.split()
        FLAGS = {"-f", "-c", "-i", "-r", "--ext", "ctx"}
        if len(tokens) < 2 or tokens[1] in FLAGS:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /find <pattern> [-f] [-c] [-i] [-r] [--ext <ext>] [ctx]")
            print("  -f   filenames only   -c   content only   -i  case-insensitive")
            print("  -r   ranked mode: BM25 relevance ranking (multiple terms, comma or space separated)")
            print("  --ext py  restrict to .py files")
            print("  ctx  inject results into AI context")
            return

        only_files   = "-f"  in tokens
        only_content = "-c"  in tokens
        case_insens  = "-i"  in tokens
        ranked       = "-r"  in tokens
        inject_ctx   = "ctx" in tokens
        ext_filter   = None
        if "--ext" in tokens:
            ei = tokens.index("--ext")
            if ei + 1 < len(tokens):
                ext_filter = "." + tokens[ei + 1].lstrip(".")

        # collect all non-flag, non-keyword tokens as search terms
        skip = {"--ext", ext_filter} if ext_filter else {"--ext"}
        term_tokens = [t for t in tokens[1:]
                       if t not in FLAGS and t not in skip and t != ext_filter]

        if ranked:
            # comma-separated terms in a single token (e.g. from {{kw}})
            terms = []
            for t in term_tokens:
                terms.extend(p.strip() for p in t.split(",") if p.strip())
            if not terms:
                print("[find] -r requires at least one search term")
                return
            self._cmd_find_ranked(terms, ext_filter, inject_ctx)
            return

        pattern_raw = tokens[1]

        try:
            rx_flags = re.IGNORECASE if case_insens else 0
            rx = re.compile(pattern_raw, rx_flags)
        except re.error as e:
            _err(f"invalid regex: {e}")
            return

        root = WORKDIR
        MAX_MATCHES = 60

        # ── walk once, collect filename hits and content hits ──────────────
        name_hits: list[str] = []
        content_hits: list[tuple[str, int, str]] = []  # (rel_path, lineno, line)
        total_content_matches = 0
        total_content_files   = 0
        _seen_files: set[str] = set()

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in self._FIND_SKIP_DIRS and not d.startswith('.')]
            rel_dir = os.path.relpath(dirpath, root)
            if rel_dir in (".", ""):
                rel_dir = ""

            for fname in filenames:
                if ext_filter and not fname.endswith(ext_filter):
                    continue
                rel_path = (rel_dir + "/" + fname) if rel_dir else fname

                if not only_content and rx.search(fname):
                    name_hits.append(rel_path)

                if not only_files:
                    full = os.path.join(dirpath, fname)
                    try:
                        with open(full, "rb") as fh:
                            if b"\x00" in fh.read(8192):
                                continue
                        with open(full, encoding="utf-8", errors="replace") as fh:
                            for lineno, line in enumerate(fh, 1):
                                if rx.search(line):
                                    total_content_matches += 1
                                    if rel_path not in _seen_files:
                                        _seen_files.add(rel_path)
                                        total_content_files += 1
                                    if len(content_hits) < MAX_MATCHES:
                                        content_hits.append((rel_path, lineno, line.rstrip()))
                    except OSError:
                        continue

        # ── render (terminal + optional plain-text for ctx) ───────────────
        mode      = "filenames only" if only_files else ("content only" if only_content else "filenames + content")
        flag_note = " (case-insensitive)" if case_insens else ""
        ext_note  = f" [.{ext_filter.lstrip('.')}]" if ext_filter else ""

        print(f"{_DIM}[find] {_R}{_BOLD}{pattern_raw}{_R}{_DIM}  {mode}{flag_note}{ext_note}{_R}")
        ctx_lines = [f"[find] pattern: {pattern_raw!r}  {mode}{flag_note}{ext_note}"]

        if not only_content:
            if name_hits:
                print(f"{_DIM}─── filenames ({len(name_hits)}) {'─'*20}{_R}")
                ctx_lines.append(f"\nfilenames ({len(name_hits)}):")
                for p in name_hits[:MAX_MATCHES]:
                    hi = rx.sub(lambda m: f"{_YELL}{m.group()}{_R}{_DIM}", p)
                    print(f"  {_DIM}{hi}{_R}")
                    ctx_lines.append(f"  {p}")
                if len(name_hits) > MAX_MATCHES:
                    note = f"  ... {len(name_hits) - MAX_MATCHES} more"
                    print(f"  {_DIM}{note.strip()}{_R}")
                    ctx_lines.append(note)
            elif only_files:
                print(f"  {_DIM}no filename matches{_R}")

        if not only_files:
            if content_hits:
                trunc = total_content_matches - len(content_hits)
                print(f"{_DIM}─── content ({total_content_matches} matches in {total_content_files} files) {'─'*10}{_R}")
                ctx_lines.append(f"\ncontent ({total_content_matches} matches in {total_content_files} files):")
                from itertools import groupby
                for rel_path, file_hits in groupby(content_hits, key=lambda t: t[0]):
                    label = rel_path if rel_path else "(project root)"
                    sys.stdout.write(f"{_R}\n  {label}\n")
                    sys.stdout.flush()
                    ctx_lines.append(f"  {label}")
                    for _, lineno, line in file_hits:
                        hi_line = rx.sub(lambda m: f"{_YELL}{m.group()}{_R}", line)
                        print(f"    {_DIM}{lineno:>4}:{_R}  {hi_line}")
                        ctx_lines.append(f"    {lineno:>4}:  {line}")
                if trunc > 0:
                    note = f"  ... {trunc} more matches"
                    print(f"  {_DIM}{note.strip()}{_R}")
                    ctx_lines.append(note)
            elif not name_hits:
                print(f"  {_DIM}no matches{_R}")

        # ── inject into context ───────────────────────────────────────────
        has_results = bool(name_hits or content_hits)
        if has_results:
            # collect unique files preserving order: content matches first, then name-only hits
            seen = {}
            for rel_path, _, _ in content_hits:
                seen[rel_path] = None
            for rel_path in name_hits:
                seen[rel_path] = None
            self._vars["find_files"] = ",".join(seen)
            print(f"{_DIM}[find] {{{{find_files}}}} set — {len(seen)} file(s){_R}")

            ctx_text = "\n".join(ctx_lines)
            if not inject_ctx:
                inject_ctx = self._confirm("Add results to context? [Y/n]", ctx_add=ctx_text)
            if inject_ctx and not self._in_agent:
                self.messages.append({"role": "user", "content": ctx_text})
                _ok(f"[find] injected into context ({len(ctx_lines)} lines)")

    # ── /find -r (ranked BM25) ────────────────────────────────────────────────

    def _cmd_find_ranked(self, terms: list, ext_filter, inject_ctx: bool,
                         search_dir: str = None, label_prefix: str = "find -r"):
        """BM25-ranked content search via in-memory FTS5."""
        root = search_dir or WORKDIR
        terms_lower = [t.lower() for t in terms]

        # ── pre-filter: collect files containing at least one term ────────────
        candidates: dict = {}  # rel_path → full_text
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in self._FIND_SKIP_DIRS and not d.startswith('.')]
            for fname in filenames:
                if ext_filter and not fname.endswith(ext_filter):
                    continue
                full = os.path.join(dirpath, fname)
                try:
                    with open(full, "rb") as fh:
                        if b"\x00" in fh.read(8192):
                            continue
                    with open(full, encoding="utf-8", errors="replace") as fh:
                        text = fh.read()
                    if any(t in text.lower() for t in terms_lower):
                        rel = os.path.relpath(full, root)
                        candidates[rel] = text
                except OSError:
                    continue

        if not candidates:
            print(f"  {_DIM}no matches for: {', '.join(terms)}{_R}")
            return

        # ── rank with FTS5 ────────────────────────────────────────────────────
        try:
            ranked = _fts_rank(terms, candidates, top_k=10)
        except Exception as e:
            _err(f"FTS5 ranking failed: {e}")
            return

        # ── render ────────────────────────────────────────────────────────────
        ext_note = f" [.{ext_filter.lstrip('.')}]" if ext_filter else ""
        print(f"{_DIM}[{label_prefix}] terms: {_R}{_BOLD}{', '.join(terms)}{_R}"
              f"{_DIM}  top-{len(ranked)} of {len(candidates)} candidates{ext_note}{_R}")

        ctx_lines = [f"[{label_prefix}] terms: {', '.join(terms)}{ext_note}  "
                     f"top-{len(ranked)} of {len(candidates)} candidates"]

        for i, (rel_path, score) in enumerate(ranked, 1):
            # score is negative in FTS5 (lower = better), show as positive rank
            print(f"  {_DIM}{i:>2}.{_R}  {rel_path}")
            ctx_lines.append(f"  {i:>2}.  {rel_path}")

        file_list = ",".join(r for r, _ in ranked)
        self._vars["find_files"] = file_list
        print(f"\n{_DIM}[find] {{{{find_files}}}} set — {len(ranked)} file(s){_R}")
        ctx_lines.append(f"\nfiles: {file_list}")

        ctx_text = "\n".join(ctx_lines)
        if not inject_ctx:
            inject_ctx = self._confirm("Add results to context? [Y/n]", ctx_add=ctx_text)
        if inject_ctx and not self._in_agent:
            self.messages.append({"role": "user", "content": ctx_text})
            _ok(f"[find] injected into context")

    # ── /read ──────────────────────────────────────────────────────────────────

    # ── /yes ───────────────────────────────────────────────────────────────────

    def _cmd_yes(self, user_input: str):
        """/yes [on|off|default] — the session's approval mode (_APPROVAL)."""
        arg = user_input[4:].strip().lower()
        if not arg:
            _APPROVAL.banner()
            return
        value = {"on": True, "auto": True, "y": True, "off": False, "manual": False, "n": False,
                 "default": None, "reset": None}.get(arg, "?")
        if value == "?":
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /yes [on | off | default]")
            return
        _APPROVAL.set(value)

    # ── /watch ─────────────────────────────────────────────────────────────────
    # A watched file is never stored in the context: each request gets its current
    # content, read from disk then, in front of the last message (as aider does with
    # the files of its chat). /read put one copy per read into the context, and a
    # small model rewrote an old one (calc.py lost divide on the third step).

    # changing commands whose first argument is the file they write
    _WATCH_WRITE_VERBS = {"/save_code", "/replace_def", "/add_def", "/fim", "/fimctx", "/insert_code",
                          "/insert", "/patch_code", "/patch", "/edit", "/edit_code", "/write", "/fix"}

    def _cmd_watch(self, user_input: str):
        args = user_input.split()[1:]
        watched = self._watched
        if not args:
            if not watched:
                print("[watch] no files — /watch <file> [file ...]")
            for p in watched:
                path = p if os.path.isabs(p) else os.path.join(WORKDIR, p)
                size = f"{os.path.getsize(path):,} bytes" if os.path.isfile(path) else "not found"
                print(f"  {p}  ({size})")
            return
        if args[0] == "clear":
            if len(args) == 1:
                n = len(watched)
                watched.clear()
                _ok(f"[watch] cleared ({n} file(s))")
                return
            for p in args[1:]:
                if p in watched:
                    watched.remove(p)
                    _ok(f"[watch] {p} no longer watched")
                else:
                    print(f"[watch] not watched: {p}")
            return
        for p in args:
            path = p if os.path.isabs(p) else os.path.join(WORKDIR, p)
            if not os.path.isfile(path):
                _err(f"[watch] file not found: {p}")
            elif p in watched:
                print(f"[watch] already watched: {p}")
            else:
                watched.append(p)
                _ok(f"[watch] {p} — its current content goes with every request")

    def _watch_files(self) -> list:
        files = list(getattr(self, "_watched", []))
        for p in getattr(self, "_agent_watch", None) or []:
            if p not in files:
                files.append(p)
        return files

    def _watch_block(self) -> str:
        """The watched files as they are on disk now; "" when none."""
        parts = []
        for p in self._watch_files():
            path = p if os.path.isabs(p) else os.path.join(WORKDIR, p)
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                parts.append(f"[file: {p} — not found]")
                continue
            parts.append(f"[file: {p}]\n```\n{text}{'' if text.endswith(chr(10)) else chr(10)}```")
        if not parts:
            return ""
        return ("[watched files — their current content, read just now; older copies above are outdated]\n"
                + "\n".join(parts))

    def _with_watched(self, messages: list) -> list:
        """A copy of messages for one request: the watched files go in front of the last
        user message, in that same message (two user messages in a row break some chat
        templates). The stored messages are not touched."""
        block = self._watch_block()
        if not block:
            return messages
        out = list(messages)
        for i in range(len(out) - 1, -1, -1):
            if out[i].get("role") == "user" and isinstance(out[i].get("content"), str):
                out[i] = dict(out[i], content=block + "\n\n" + out[i]["content"])
                return out
        return out + [{"role": "user", "content": block}]

    def _watch_changed(self, cmd: str):
        """Agent --watch: a file a command just wrote is watched from now on."""
        if getattr(self, "_agent_watch", None) is None:
            return
        words = cmd.split()
        if not words or words[0] not in self._WATCH_WRITE_VERBS:
            return
        name = next((w for w in words[1:] if not w.startswith("-")), "")
        path = name if os.path.isabs(name) else os.path.join(WORKDIR, name)
        if name and os.path.isfile(path) and name not in self._agent_watch and name not in self._watched:
            self._agent_watch.append(name)

    def _cmd_read(self, user_input: str):
        ln = user_input.split()[0] == "/readln"
        tokens = user_input.split()[1:]
        if not tokens:
            cmd = "/readln" if ln else "/read"
            print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: {cmd} <file> [file2 ...] [start-end]")
            return
        # expand comma-separated tokens (e.g. from {{find_files}} or {{map_files}})
        expanded = []
        for t in tokens:
            expanded.extend(p for p in t.split(",") if p)
        tokens = expanded
        # detect trailing range token (digits-digits), only for single-file use
        start = end = None
        range_re = re.compile(r'^(\d+)-(\d+)$')
        if len(tokens) >= 2:
            m = range_re.match(tokens[-1])
            if m and len(tokens) == 2:
                start, end = int(m.group(1)), int(m.group(2))
                tokens = tokens[:-1]
        # agent --watch: a file is read whole and watched, a line range too — a model has no
        # way to know which lines it needs (gpt-oss read "base.py 950-1010" from memory
        # and "AL01.py 1-200" from habit); without a map of definitions a range is a guess
        watching = (self._in_agent and getattr(self, "_agent_watch", None) is not None
                    and not ln and not self._capturing)
        if watching:   # "1 200", "1-200" after the names: line numbers, not files
            tokens = [t for t in tokens if not re.fullmatch(r"\d+(?:-\d+)?", t)] or tokens
        for path in tokens:
            if watching and os.path.isfile(path if os.path.isabs(path) else os.path.join(WORKDIR, path)):
                # the content comes with the next request, current, once
                if path not in self._agent_watch and path not in self._watched:
                    self._agent_watch.append(path)
                whole = " (whole file, the line range is not needed)" if start is not None else ""
                print(f"[file: {path} — watched{whole}: its current content is shown with every message]")
                continue
            try:
                content, total = read_file(path, start, end, line_numbers=ln)
                self._stats["files_read"] += 1
                label = path + (f" lines {start}-{end}" if start else f" ({total} lines)")
                if self._capturing:
                    # "/read f -> var": the variable gets the file text itself,
                    # not the context-injection notice; nothing goes into context
                    if len(tokens) > 1:
                        print(f"[file: {label}]")
                    print(content)
                elif self._in_agent:
                    # inside agent (any agent, regardless of its own auto_apply
                    # config): print to stdout so Tee captures it for agent_msgs.
                    # Was gated on self._auto_apply, which is only True for
                    # agents whose OWN config sets auto_apply=true (coder,
                    # terminator...) -- for auto_apply=false agents (advance),
                    # that left this branch unreachable and the else branch
                    # silently appended the file content to self.messages (the
                    # MAIN session, not agent_msgs), so the agent itself never
                    # saw it -- only the short "context: injected ..." line
                    # printed alongside. Confirmed as a real, reproduced
                    # failure: /agent advance reading a file.
                    print(f"[file: {label}]\n```\n{content}```")
                else:
                    self.messages.append({"role": "user", "content": f"[file: {label}]\n```\n{content}```"})
                    _ok(f"context: injected {label}")
            except FileNotFoundError:
                print(f"file not found: {path}")
            except (OSError, ValueError) as e:
                _err(e)

    # ── /smartread ───────────────────────────────────────────────────────────────

    def _cmd_smartread(self, user_input: str):
        """/smartread <file> [file2 ...] <N> [mode] [-- <query>]: each file within N tokens,
        the lines chosen with no LLM call (smartread.py: bm25, dp, tr and their votes).
        The query is the text after --, else the last question in the context."""
        import smartread as _sr
        head, _, query = user_input.partition(" -- ")
        tokens = head.split()[1:]
        budget = next((int(t) for t in tokens if t.isdigit()), None)
        mode = next((t for t in tokens if t in _sr.MODES), "votes")
        files = [t for t in tokens if not t.isdigit() and t not in _sr.MODES]
        if not files or not budget:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /smartread <file> [file2 ...] <N tokens per file> "
                  f"[{'|'.join(_sr.MODES)}] [-- <query>]")
            return
        if not query.strip():
            query = next((m["content"] for m in reversed(self.messages)
                          if m["role"] == "user" and not m["content"].startswith("[")), "")
        results = []
        for path in dict.fromkeys(files):                  # the order given: magura's, best first
            full = path if os.path.isabs(path) else os.path.join(WORKDIR, path)
            try:
                with open(full, encoding="utf-8", errors="replace") as f:
                    lines = f.read().splitlines()
            except FileNotFoundError:
                print(f"file not found: {path}")
                continue
            except OSError as e:
                _err(e)
                continue
            self._stats["files_read"] += 1
            results.append((path, lines, _sr.select(lines, query, budget, mode)))
        if not results:
            return
        text = _sr.render_files(results, budget, mode)
        if self._capturing or self._in_agent:
            print(text)                                    # an agent / a "-> var" takes it from stdout
        else:
            self.messages.append({"role": "user", "content": text})
            _ok(f"context: injected {text.splitlines()[0][1:-1]} (~{len(text) // 4} tokens)")

    # ── /sec ───────────────────────────────────────────────────────────────────

    def _cmd_sec(self, user_input: str):
        MODES = ("md", "mplan", "ind", "brace", "plan")
        EXT_MODE = {
            ".md": "md", ".markdown": "md",
            ".py": "ind", ".yaml": "ind", ".yml": "ind", ".toml": "ind",
            ".java": "brace", ".js": "brace", ".ts": "brace", ".tsx": "brace",
            ".jsx": "brace", ".cpp": "brace", ".c": "brace", ".cs": "brace",
            ".go": "brace", ".json": "brace", ".rs": "brace",
        }
        parts = user_input.split(None, 3)
        if len(parts) < 3:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /sec [mode] <file> <pattern | line N>")
            print("  md     — # heading hierarchy")
            print("  mplan  — markdown numbered list with indented sub-bullets")
            print("  ind    — indentation depth (Python, YAML)")
            print("  brace  — balanced {}[]() (Java, JSON, C++)")
            print("  plan   — dot-notation prefix (1.2.3)")
            print("  mode is optional — auto-detected from file extension")
            print("  e.g.  /sec doc.md ### 2")
            print("        /sec md doc.md ### 2")
            print("        /sec main.py def calculate")
            print("        /sec App.java class UserService")
            print("        /sec plan plan.txt 1.2.2")
            print("        /sec doc.md line 8")
            return

        # detect whether second token is a mode or a filename
        tokens_all = user_input.split(None, 4)  # /sec [mode?] file pattern...
        if parts[1] in MODES:
            if len(tokens_all) < 4:
                print("[sec] missing pattern")
                return
            mode     = tokens_all[1]
            filepath = tokens_all[2]
            pattern  = " ".join(tokens_all[3:])
        else:
            # no explicit mode — auto-detect from extension
            if len(tokens_all) < 3:
                print("[sec] missing pattern")
                return
            filepath = tokens_all[1]
            pattern  = " ".join(tokens_all[2:])
            ext  = os.path.splitext(filepath)[1].lower()
            mode = EXT_MODE.get(ext, "ind")
            print(f"{_DIM}[sec] auto mode: {mode} (ext={ext or 'none'}){_R}")

        if mode not in MODES:
            print(f"[sec] unknown mode '{mode}'. Use: {', '.join(MODES)}")
            return
        if not os.path.isabs(filepath):
            filepath = os.path.join(WORKDIR, filepath)
        try:
            with open(filepath, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except FileNotFoundError:
            print(f"[sec] file not found: {filepath}")
            return
        except OSError as e:
            _err(e); return

        if mode == "plan":
            start, end = _sec_plan(lines, pattern)
        else:
            start = _sec_find_start(lines, pattern)
            if start is None:
                print(f"[sec] pattern not found: {pattern!r}")
                return
            if mode == "md":
                start, end = _sec_md(lines, start)
            elif mode == "mplan":
                start, end = _sec_mplan(lines, start)
            elif mode == "ind":
                start, end = _sec_ind(lines, start)
            elif mode == "brace":
                start, end = _sec_brace(lines, start)

        if start is None:
            print("[sec] section not found")
            return

        section = lines[start:end + 1]
        content = "".join(f"{start + 1 + i:4}: {ln}" for i, ln in enumerate(section))
        label = f"{os.path.basename(filepath)} [{mode}] lines {start+1}-{end+1}"
        msg = f"[file: {label}]\n```\n{content}```"
        if self._in_agent:   # see _cmd_read for why this checks _in_agent, not _auto_apply
            print(msg)
        else:
            self.messages.append({"role": "user", "content": msg})
            _ok(f"context: injected {label} ({end - start + 1} lines)")

    # ── /view ──────────────────────────────────────────────────────────────────

    def _cmd_view(self, user_input: str):
        import base64
        tokens = user_input.split()
        if len(tokens) < 2:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /view [--keep] <image> [image2 ...] [prompt]")
            print("       supported: png jpg jpeg gif webp bmp")
            print("       --keep  retain image in context after reply (default: strip)")
            return
        tokens = tokens[1:]
        keep = "--keep" in tokens
        if keep:
            tokens = [t for t in tokens if t != "--keep"]
        IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
        # split into image paths and trailing prompt words
        img_paths = []
        prompt_words = []
        for t in tokens:
            ext = os.path.splitext(t)[1].lower()
            if ext in IMG_EXTS or os.path.isfile(t):
                img_paths.append(t)
            else:
                prompt_words.append(t)
        if not img_paths:
            print("[view] no image files found in arguments")
            return
        b64_images = []
        labels = []
        for path in img_paths:
            if not os.path.isfile(path):
                print(f"[view] file not found: {path}")
                continue
            try:
                with open(path, "rb") as f:
                    b64_images.append(base64.b64encode(f.read()).decode())
                labels.append(os.path.basename(path))
            except OSError as e:
                _err(e)
        if not b64_images:
            return
        has_prompt = bool(prompt_words)
        prompt = " ".join(prompt_words) if has_prompt else f"[image: {', '.join(labels)}]"
        msg = {"role": "user", "content": prompt, "images": b64_images}
        if self._in_agent:   # see _cmd_read for why this checks _in_agent, not _auto_apply
            # NOTE: this only prints a text label, never the actual image data --
            # that's a pre-existing separate limitation (images can't flow through
            # a stdout Tee capture the way text can), true for every agent, not
            # just ones with auto_apply=false. Left as-is; the _in_agent fix here
            # only makes advance's behavior consistent with the other agents'
            # (equally limited) behavior instead of leaking into self.messages.
            print(f"[image: {', '.join(labels)}] {prompt}")
        else:
            self.messages.append(msg)
            if has_prompt:
                self._sep("AI")
                reply = self._ask_model()
                print()
                if reply:
                    self.last_reply = reply
                    self._last_output = reply
                    self.messages.append({"role": "assistant", "content": reply})
                if not keep:
                    # strip base64 from context — keep only the text prompt
                    for m in self.messages:
                        if "images" in m:
                            del m["images"]
            else:
                _ok(f"context: injected image(s): {', '.join(labels)}"
                    + ("" if keep else "  (use --keep to retain; default strips on next reply)"))

    def _apply_edit_code(self, path: str, line_start, line_end, new_code: str) -> None:
        """Shared apply-from-code logic for /edit ... code and /edit_code —
        the only place this logic lives; both commands call in here instead
        of each re-implementing the diff/confirm/write sequence."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                file_lines = f.readlines()
        except FileNotFoundError:
            file_lines = []
            line_start = line_end = None
            _info(f"[new file: {path}]")
        except OSError as e:
            _err(e)
            return
        new_lines = new_code.splitlines(keepends=True)
        if new_lines and not new_lines[-1].endswith("\n"):
            new_lines[-1] += "\n"
        if line_start is not None:
            offset = line_start - 1
            if line_end is not None:
                # range given: replace lines start–end
                original_segment = file_lines[offset:line_end]
                new_file_lines = file_lines[:offset] + new_lines + file_lines[line_end:]
                label = f"{line_start}-{line_end}"
            else:
                # single line: insert before that line, nothing removed
                original_segment = []
                new_file_lines = file_lines[:offset] + new_lines + file_lines[offset:]
                label = f"{line_start} (insert)"
            diff = list(difflib.unified_diff(
                original_segment, new_lines,
                fromfile=f"{path}:{label} (current)",
                tofile=f"{path}:{label} (proposed)",
                lineterm="",
            ))
        else:
            new_file_lines = new_lines
            diff = list(difflib.unified_diff(
                file_lines, new_lines,
                fromfile=f"{path} (current)",
                tofile=f"{path} (proposed)",
                lineterm="",
            ))
        if not diff:
            print("[no changes detected]")
            return
        for dline in diff:
            print(_cdiff(dline))
        if self._confirm("  apply? [Y/n]:"):
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(new_file_lines)
                _ok(f"[saved {path}]")
            except OSError as e:
                _err(e)
        else:
            print("[skipped]")

    def _cmd_edit_code(self, user_input: str):
        """/edit_code <file> [line|start-end] — apply the last AI reply's
        code block, no 'code' keyword needed (implied by the command name).
        This is the one place the apply-from-code logic lives (see
        _apply_edit_code); the legacy /edit <file> [line] code form (see
        _cmd_edit) delegates here instead of re-implementing it."""
        tokens = user_input.split()
        if len(tokens) < 2:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /edit_code <file> [line|start-end]")
            return
        path = tokens[1]
        line_start = line_end = None
        if len(tokens) > 2:
            m = re.match(r'^(\d+)(?:-(\d+))?$', tokens[2])
            if not m:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /edit_code <file> [line|start-end]")
                return
            line_start = int(m.group(1))
            line_end = int(m.group(2)) if m.group(2) else None
        if not self.last_reply:
            print("no AI response yet")
            return
        block = _extract_code_block(self.last_reply)
        if not block:
            print("[edit_code] no code block found in last reply")
            return
        new_code = "\n".join(_strip_line_numbers(block.splitlines()))
        self._apply_edit_code(path, line_start, line_end, new_code)

    def _cmd_edit(self, user_input: str):
        """Legacy /edit <file> <line> | /edit <file> [line] code. The
        apply-from-code logic lives in _cmd_edit_code — when the 'code'
        keyword is present, this delegates there instead of re-implementing
        it; use /edit_code directly to skip the keyword requirement."""
        tokens = user_input.split()
        if len(tokens) < 3:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /edit <file> <line>  |  /edit <file> [line] code")
            return
        path = tokens[1]
        rest = tokens[2:]
        has_code = rest[-1].lower()[:4] == "code"
        if self._in_agent and not has_code:
            _warn(f"[agent] /edit {path} — missing 'code' keyword, agent reply won't be used. "
                  f"Use /edit_code instead to always use the agent reply.")
        if has_code:
            rest = rest[:-1]
        line_start = line_end = None
        if rest:
            m = re.match(r'^(\d+)(?:-(\d+))?$', rest[0])
            if not m:
                print("hint: to save whole file use /edit <file> code  |  to patch use /patch <file> code")
                return
            line_start = int(m.group(1))
            line_end = int(m.group(2)) if m.group(2) else None
        if has_code:
            resynth = f"/edit_code {path}"
            if line_start is not None:
                resynth += f" {line_start}" + (f"-{line_end}" if line_end else "")
            self._cmd_edit_code(resynth)
            return
        if line_start is None:
            print("hint: to save whole file use /edit <file> code  |  to patch use /patch <file> code")
            return
        try:
            content, _ = read_file(path, line_start, line_start)
            current = content.split(":", 1)[1].strip() if ":" in content else content.strip()
            print(f"  current [{line_start}]: {current}")
        except (FileNotFoundError, OSError) as e:
            _err(e)
            return
        new_content = self._prompt_input("  new content (blank = keep):")
        if new_content:
            try:
                edit_line(path, line_start, new_content)
                print(f"[line {line_start} updated in {path}]")
            except (ValueError, OSError) as e:
                _err(e)
        else:
            print("[no change]")

    def _apply_insert(self, path: str, line_n: int, text: str) -> None:
        """Shared apply logic for /insert ... code, /insert_code, and the
        inline-text form of /insert — the only place this logic lives; all
        three call in here instead of each re-implementing the diff/confirm/
        write sequence."""
        new_lines = text.splitlines(keepends=False)
        new_lines = [ln + "\n" for ln in new_lines]

        try:
            with open(path, "r", encoding="utf-8") as f:
                file_lines = f.readlines()
        except FileNotFoundError:
            file_lines = []
        except OSError as e:
            _err(e); return

        offset = max(0, line_n - 1)
        new_file_lines = file_lines[:offset] + new_lines + file_lines[offset:]

        diff = list(difflib.unified_diff(
            file_lines, new_file_lines,
            fromfile=f"{path} (current)",
            tofile=f"{path} (after insert at {line_n})",
            lineterm="",
        ))
        for dline in diff:
            print(_cdiff(dline))
        if self._confirm("  apply? [Y/n]:"):
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(new_file_lines)
                _ok(f"[inserted {len(new_lines)} line(s) at {line_n} in {path}]")
            except OSError as e:
                _err(e)
        else:
            print("[skipped]")

    def _cmd_insert_code(self, user_input: str):
        """/insert_code <file> <line> — insert the last AI reply's code
        block before line N, no 'code' keyword needed (implied by the
        command name). This is the one place the extract-and-insert logic
        lives (see _apply_insert for the write step); the legacy
        /insert <file> <line> code form (see _cmd_insert) delegates here
        instead of re-implementing it."""
        tokens = user_input.split()
        if len(tokens) < 3:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /insert_code <file> <line>")
            return
        path = tokens[1]
        try:
            line_n = int(tokens[2])
        except ValueError:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /insert_code <file> <line>  — line must be a number")
            return
        if not self.last_reply:
            print("no AI response yet")
            return
        raw = _extract_code_block(self.last_reply)
        if not raw:
            print("[insert_code] no code block found in last reply")
            return
        text = "\n".join(_strip_line_numbers(raw.splitlines()))
        self._apply_insert(path, line_n, text)

    def _cmd_def(self, user_input: str):
        """/replace_def <file> [name|line] and /add_def <file> [after] — the
        code block of the last reply goes in as one whole definition. The
        model writes no line numbers and no old text: def_span finds the place
        (any language, no parser) and refuses a block whose brackets do not
        match the definition it replaces."""
        import def_span
        tokens = user_input.split()
        cmd = tokens[0]
        add = cmd == "/add_def"
        if len(tokens) < 2:
            print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: {cmd} <file> [{'after' if add else 'name|line'}]")
            return
        path = tokens[1]
        target = tokens[2] if len(tokens) > 2 else None
        found, by_action = _blocks_before_action(self.last_reply or "", user_input)
        blocks = ["\n".join(_strip_line_numbers(b.splitlines())) for b in found]
        if by_action:          # the latest block before the ACTION is chosen first
            blocks = blocks[::-1]
        if not blocks:
            _err(f"[{cmd[1:]}] no ``` code block in the last reply — write the whole "
                 f"definition in one ``` block, then {cmd} {path}")
            return
        ext = os.path.splitext(path)[1].lower()
        named = [b for b in blocks if not add and target and not target.isdigit()
                 and any(def_span.def_name(l, ext) == target for l in b.splitlines()[:5])]
        block = (named or [b for b in blocks if any(def_span.def_name(l, ext) for l in b.splitlines()[:5])]
                 or blocks)[0]
        try:
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
        except FileNotFoundError:
            if not add:
                _err(f"[replace_def] {path} not found — use /save_code to create a file")
                return
            text = ""
        except OSError as e:
            _err(e); return
        try:
            if add:
                new_text, at, name = def_span.add_def(text, block, path, after=target)
                done = f"[add_def] {name or 'block'} added at line {at + 1} of {path}"
            else:
                new_text, start, end, name = def_span.replace_def(text, block, path, target=target)
                done = f"[replace_def] {name}: lines {start + 1}-{end + 1} of {path} replaced"
        except def_span.SpanError as e:
            _err(f"[{cmd[1:]}] {e}")
            return
        if new_text == text:
            _err(f"[{cmd[1:]}] no change: the code block is the same as {name or 'that code'} "
                 f"in {path} now — {path} is unchanged")
            return
        for dline in difflib.unified_diff(text.splitlines(), new_text.splitlines(),
                                          fromfile=f"{path} (current)", tofile=f"{path} (new)",
                                          lineterm="", n=2):
            print(_cdiff(dline))
        if self._confirm("  apply? [Y/n]:"):
            try:
                parent = os.path.dirname(path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(path, "w", encoding="utf-8", newline="") as f:
                    f.write(new_text)
                _ok(done)
            except OSError as e:
                _err(e)
        else:
            print("[skipped]")

    def _cmd_insert(self, user_input: str):
        """Legacy /insert <file> <line> [code|inline text]. The
        extract-and-insert logic lives in _cmd_insert_code — when the
        'code' keyword is present, this delegates there instead of
        re-implementing it; use /insert_code directly to skip the keyword
        requirement. The inline-text form is unrelated to the 'code'
        qualifier and is kept here as-is."""
        tokens = user_input.split()
        # /insert <file> <line> [code]
        if len(tokens) < 3:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /insert <file> <line> [code]")
            return
        path = tokens[1]
        try:
            line_n = int(tokens[2])
        except ValueError:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /insert <file> <line> [code]  — line must be a number")
            return
        has_code   = len(tokens) > 3 and tokens[3].lower() == "code"
        if self._in_agent and not has_code:
            _warn(f"[agent] /insert {tokens[1] if len(tokens)>1 else ''} — missing 'code' keyword, agent reply won't be used. "
                  f"Use /insert_code instead to always use the agent reply.")
        if has_code:
            self._cmd_insert_code(f"/insert_code {path} {line_n}")
            return

        inline_text = None
        if len(tokens) > 3:
            # Preserve indentation: skip past cmd, file, line_n in original string,
            # then take everything verbatim (including leading spaces).
            m = re.match(r'\S+\s+\S+\s+\S+(.*)', user_input, re.DOTALL)
            inline_text = m.group(1) if m else user_input.split(None, 3)[3]

        if inline_text is not None:
            text = inline_text
        else:
            if not self.last_reply:
                print("no AI response yet")
                return
            text = self.last_reply.strip()

        self._apply_insert(path, line_n, text)

    def _cmd_fix(self, user_input: str):
        parts = user_input[4:].strip().split(None, 2)
        path = parts[0] if parts else ""
        start = end = None
        hint = ""
        if not path:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /fix <file> [start-end] [hint]")
            return
        if len(parts) >= 2:
            if re.match(r'^\d+-\d+$', parts[1]):
                try:
                    s, e = parts[1].split("-")
                    start, end = int(s), int(e)
                except ValueError:
                    pass
                hint = parts[2] if len(parts) >= 3 else ""
            else:
                hint = " ".join(parts[1:])
        try:
            content, total = read_file(path, start, end)
            label = path + (f" lines {start}-{end}" if start else f" ({total} lines)")
        except (FileNotFoundError, OSError) as e:
            _err(e)
            return
        if hint:
            print(f"hint: {hint}")
        self._sep("AI")
        accumulated = []
        def on_chunk(c):
            sys.stdout.write(c)
            sys.stdout.flush()
            accumulated.append(c)
        try:
            lineno, new_content = ai_fix(self.base_url, self.model, content, label, hint, on_chunk, self.provider)
        except KeyboardInterrupt:
            print("\n[interrupted]")
            return
        except requests.exceptions.RequestException as e:
            print(f"\nerror: {e}")
            return
        print()
        if lineno is None:
            print("could not parse LINE N: format — try a more capable model")
            return
        try:
            current_text, _ = read_file(path, lineno, lineno)
            current_text = current_text.split(":", 1)[1][1:].rstrip("\n") if ":" in current_text else current_text.rstrip()
            print(f"  current [{lineno}]: {current_text}")
            print(f"  new     [{lineno}]: {new_content}")
        except (FileNotFoundError, OSError):
            print(f"  new [{lineno}]: {new_content}")
        if self._confirm("  apply? [Y/n]:"):
            try:
                edit_line(path, lineno, new_content)
                print(f"[line {lineno} updated in {path}]")
            except (ValueError, OSError) as e:
                _err(e)
        else:
            print("[skipped]")

    def _cmd_fill(self, user_input: str, use_ctx: bool = False):
        """/fim (use_ctx=False): isolated call — hint must carry everything needed.
        /fimctx (use_ctx=True): same, plus the full currently-active conversation
        (agent context if inside /agent, else the main chat) is auto-injected —
        for a short hint given by a model that already has that context in its
        own head but tends to forget to repeat it (see chat.py:7998 for the same
        agent-vs-chat context selection used by /web)."""
        cmd_word = user_input.split(None, 1)[0]
        usage_cmd = cmd_word if cmd_word in ("/fim", "/fimctx") else ("/fimctx" if use_ctx else "/fim")
        parts = user_input[len(cmd_word):].strip().split(None, 2)
        path = parts[0] if parts else ""
        start = end = None
        hint = ""
        if not path:
            print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: {usage_cmd} <file> <line or start-end> [-w N] [hint]")
            return
        if len(parts) >= 2:
            m = re.match(r'^(\d+)(?:-(\d+))?$', parts[1])
            if m:
                start = int(m.group(1))
                end   = int(m.group(2)) if m.group(2) else start
                hint  = parts[2] if len(parts) >= 3 else ""
            else:
                hint = " ".join(parts[1:])
        if start is None and not hint:
            print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: {usage_cmd} <file> [line or start-end] [-w N] [hint]")
            return
        tag = usage_cmd[1:]   # "fim" or "fimctx" — for status messages below
        # extract -w <window> from hint
        window = None
        wm = re.search(r'(?:^|\s)-w\s+(\d+)', hint)
        if wm:
            window = int(wm.group(1))
            hint = (hint[:wm.start()] + hint[wm.end():]).strip()
        creating = False
        try:
            with open(path, "r", encoding="utf-8") as f:
                file_lines = f.readlines()
        except FileNotFoundError:
            if start is not None:
                _err(f"[Errno 2] No such file or directory: '{path}' (line range needs an existing file)")
                return
            file_lines = []
            creating = True
            print(f"[{tag}] {path} does not exist — creating from description")
        except OSError as e:
            _err(e)
            return
        total = len(file_lines)
        if start is not None and (start < 1 or end > total):
            _err(f"line {start}-{end} out of range (file has {total} lines)")
            return
        # compute slice for windowed mode (only when line range is given)
        if start is not None and window is not None:
            w_start = max(0, start - 1 - window)          # 0-indexed inclusive
            w_end   = min(total, end + window)             # 0-indexed exclusive
            slice_lines = file_lines[w_start:w_end]
            rel_start   = start - w_start                  # 1-indexed within slice
            rel_end     = end   - w_start
        else:
            slice_lines = file_lines
            rel_start, rel_end = start, end
            w_start, w_end = 0, total
        if hint:
            print(f"hint: {hint}")
        if window is not None:
            print(f"[{tag}] window: lines {w_start+1}–{w_end} of {total}")
        context_msgs = None
        if use_ctx:
            context_msgs = self._agent_msgs if (self._in_agent and self._agent_msgs) else self.messages
            src = "agent" if (self._in_agent and self._agent_msgs) else "chat"
            print(f"[{tag}] injecting {len(context_msgs)} {src} context message(s)")
        self._sep("AI")
        def on_chunk(c):
            sys.stdout.write(c)
            sys.stdout.flush()
        try:
            raw = ai_fill(self.base_url, self.model, slice_lines, rel_start, rel_end, hint, on_chunk, self.provider, self.params, creating=creating, context_msgs=context_msgs)
        except KeyboardInterrupt:
            print("\n[interrupted]")
            return
        except requests.exceptions.RequestException as e:
            print(f"\nerror: {e}")
            if hasattr(e, "response") and e.response is not None:
                body = e.response.text.strip()
                if body:
                    print(f"  detail: {body[:500]}")
            return
        print()
        raw = re.sub(r'<think>.*?</think>', '', raw, flags=re.DOTALL).strip()
        m = re.search(r'```(?:\w+)?\n(.*?)\n```', raw, re.DOTALL)
        new_content = m.group(1) if m else raw.strip()
        new_slice = [l if l.endswith('\n') else l + '\n' for l in new_content.splitlines()]
        # reconstruct full file: unchanged prefix + new slice + unchanged suffix
        full_new = file_lines[:w_start] + new_slice + file_lines[w_end:]
        diff = list(difflib.unified_diff(file_lines, full_new, fromfile=path, tofile=path + " (fixed)", lineterm=""))
        if not diff:
            print(f"[{tag}] no changes detected — try a different hint or model")
            return
        for dline in diff:
            print(_cdiff(dline))
        if self._confirm("  apply? [Y/n]:"):
            try:
                dirpart = os.path.dirname(path)
                if dirpart:
                    os.makedirs(dirpart, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(full_new)
                if creating:
                    print(f"[{tag}] created {len(full_new)} line(s) in {path}")
                else:
                    changed = sum(1 for d in diff if d.startswith('+') and not d.startswith('+++'))
                    print(f"[{changed} line(s) updated in {path}]")
            except OSError as e:
                _err(e)
        else:
            print("[skipped]")

    # ── hook support ──────────────────────────────────────────────────────────

    def _extract_hook_args(self, user_input: str) -> dict:
        """Extract file and range from a command string for hook variable injection."""
        tokens = user_input.split()
        file = tokens[1] if len(tokens) > 1 else ""
        range_str = ""
        if len(tokens) > 2:
            if re.match(r'^\d+(?:-\d+)?$', tokens[2]):
                range_str = tokens[2]
        return {"file": file, "range": range_str}

    def _run_hook(self, event: str, args: dict) -> bool:
        """Run hook script for event. Returns False to cancel the command.
        .py files are run as guard subprocesses (stdin=trigger text, stdout parsed for BLOCK:/ALERT:).
        .txt files are run as 1bcoder scripts (existing behaviour).
        args (file, range, ...) are injected as session variables for .txt scripts,
        and passed as env vars BCODER_<KEY> for .py guards."""
        script_name = self._hooks.get(event)
        if not script_name:
            return True

        # resolve: proc dirs first (for .py guards), then scripts dirs, then absolute
        script_path = None
        if os.path.isabs(script_name):
            script_path = script_name if os.path.isfile(script_name) else None
        else:
            fname = script_name if (script_name.endswith(".py") or "." in script_name) else script_name + ".py"
            search_dirs = (LOCAL_PROC_DIR, PROC_DIR, SCRIPTS_DIR, GLOBAL_SCRIPTS_DIR)
            for d in search_dirs:
                for candidate in (script_name, fname):
                    p = os.path.join(d, candidate)
                    if os.path.isfile(p):
                        script_path = p
                        break
                if script_path:
                    break

        if not script_path:
            _warn(f"[hook:{event}] script not found: {script_name}")
            return event.startswith("after")

        # ── .py guard: run as subprocess, parse BLOCK:/ALERT: ─────────────────
        if script_path.endswith(".py"):
            stdin_text = args.get("content") or args.get("file") or ""
            env = dict(os.environ)
            env["BCODER_EVENT"] = event
            ctx_used = sum(len(m.get("content", "")) // 4 for m in self.messages)
            ctx_max  = getattr(self, "num_ctx", NUM_CTX)
            env["BCODER_CTX_USED"] = str(ctx_used)
            env["BCODER_CTX_MAX"]  = str(ctx_max)
            env["BCODER_CTX_PCT"]  = str(int(ctx_used * 100 / ctx_max) if ctx_max else 0)
            for k, v in args.items():
                if v:
                    env[f"BCODER_{k.upper()}"] = str(v)
            try:
                result = subprocess.run(
                    [sys.executable, script_path],
                    input=stdin_text, capture_output=True,
                    text=True, encoding="utf-8", errors="replace",
                    timeout=15, env=env,
                )
            except subprocess.TimeoutExpired:
                _warn(f"[hook:{event}] guard timeout: {script_name}")
                return True
            except Exception as e:
                _warn(f"[hook:{event}] guard error: {e}")
                return True

            stdout = (result.stdout or "").strip()
            for line in stdout.splitlines():
                if line.startswith("BLOCK:"):
                    reason = line[len("BLOCK:"):].strip()
                    print(f"{_RED}[guard:{event}] blocked — {reason}{_R}")
                    return False
                if line.startswith("ALERT:"):
                    reason = line[len("ALERT:"):].strip()
                    print(f"{_YELL}[guard:{event}] alert — {reason}{_R}")
                elif line.startswith("ACTION:"):
                    cmd = line[len("ACTION:"):].strip()
                    self._route(cmd, auto=True)
            if result.returncode != 0:
                _warn(f"[hook:{event}] guard exited {result.returncode}")
            return True

        # ── .txt script: original behaviour ───────────────────────────────────
        # Hooks don't support branching — any #POS header is stripped and any
        # :LABEL / GATE: line is skipped rather than routed as a literal command.
        saved_vars = dict(self._vars)
        self._vars.update({k: v for k, v in args.items() if v})
        try:
            lines = _content_lines(_load_script(script_path))
            for line in lines:
                line = line.rstrip("\n")
                stripped = line.strip()
                if not line or stripped.startswith("#") or _LABEL_RE.match(stripped) or _GATE_RE.match(stripped):
                    continue
                self._route(_apply_params(line, self._vars), auto=True)
        finally:
            self._vars = saved_vars
        return True

    def _cmd_hook(self, user_input: str):
        """Define, list, or clear before/after hooks on commands.

        /hook before|after <cmd> <script>   Set hook (script in scripts dir or absolute path).
        /hook list                           Show all active hooks.
        /hook clear                          Remove all hooks.
        /hook clear before|after [<cmd>]     Remove specific hook(s).
        """
        parts = user_input.split(None, 3)
        sub = parts[1] if len(parts) > 1 else ""

        if sub == "list":
            if not self._hooks:
                print("[no hooks defined]")
                return
            for event, script in sorted(self._hooks.items()):
                timing, cmd = event.split("_", 1)
                print(f"  {timing:6} {cmd:12} → {script}")
            return

        if sub == "clear":
            if len(parts) == 2:
                self._hooks.clear()
                _ok("[hook] all hooks cleared")
            elif len(parts) == 3:
                timing = parts[2]
                removed = [k for k in list(self._hooks) if k.startswith(timing + "_")]
                for k in removed:
                    del self._hooks[k]
                _ok(f"[hook] cleared all {timing} hooks ({len(removed)} removed)")
            else:
                event = f"{parts[2]}_{parts[3]}"
                if self._hooks.pop(event, None) is not None:
                    _ok(f"[hook] cleared {event}")
                else:
                    print(f"[hook] not found: {event}")
            return

        if sub in ("before", "after"):
            if len(parts) < 4:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /hook before|after <cmd> <script>")
                return
            cmd    = parts[2]
            script = parts[3]
            event  = f"{sub}_{cmd}"
            self._hooks[event] = script
            _ok(f"[hook] {sub} {cmd} → {script}")
            return

        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /hook before|after <cmd> <script>  |  /hook list  |  /hook clear [before|after [cmd]]")

    def _cmd_bkup(self, user_input: str):
        parts = user_input.split(None, 2)
        if len(parts) < 3:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /bkup save <file>  |  /bkup restore <file>")
            return
        sub, path = parts[1], parts[2]
        bkup_path = path + ".bkup"

        if sub == "save":
            if not os.path.isfile(path):
                _err(f"file not found: {path}")
                return
            import shutil
            if os.path.isfile(bkup_path):
                n = 1
                while os.path.isfile(f"{bkup_path}({n})"):
                    n += 1
                os.rename(bkup_path, f"{bkup_path}({n})")
            shutil.copy2(path, bkup_path)
            print(f"[bkup] saved {path} → {bkup_path}")

        elif sub == "restore":
            if not os.path.isfile(bkup_path):
                _err(f"backup not found: {bkup_path}")
                return
            import shutil
            os.remove(path) if os.path.isfile(path) else None
            shutil.copy2(bkup_path, path)
            print(f"[bkup] restored {bkup_path} → {path}")

        else:
            _err(f"unknown subcommand '{sub}' — use save or restore")

    def _apply_patch(self, path: str, raw: str) -> None:
        """Shared apply logic for /patch ... code, /patch_code, and the
        AI-generated form of /patch — the only place this logic lives; all
        three arrive here once `raw` (the text containing a SEARCH/REPLACE
        block) is resolved, and call in here instead of each
        re-implementing the parse/diff/confirm/write sequence."""
        search_text, replace_text = _parse_patch(raw)
        if search_text is None:
            print("could not parse SEARCH/REPLACE block — try a more capable model")
            return
        if search_text == replace_text:
            _warn("[patch] SEARCH and REPLACE are identical — model included the new code in both blocks (no-op)")
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except (FileNotFoundError, OSError) as e:
            print(f"error reading {path}: {e}")
            return
        si, ei = _find_in_lines(lines, search_text)
        if si is None:
            _err("SEARCH text not found in file — model may have hallucinated the code")
            slines = [l.rstrip('\n') for l in search_text.splitlines() if l.strip()]
            flines = [l.rstrip('\n') for l in lines]
            # find best matching window in file by counting matching stripped lines
            best_i, best_score = 0, -1
            n = max(1, len(slines))
            sset = {l.lstrip() for l in slines}
            for i in range(max(1, len(flines) - n + 1)):
                score = sum(1 for l in flines[i:i + n] if l.lstrip() in sset)
                if score > best_score:
                    best_score, best_i = score, i
            print(f"\n  {_YELL}SEARCH ({len(slines)} lines):{_R}")
            for l in slines[:8]:
                print(f"    {_RED}-{_R} {l}")
            print(f"\n  {_YELL}nearest match in file (lines {best_i+1}-{best_i+n}):{_R}")
            for l in flines[best_i:best_i + n][:8]:
                print(f"    {_GREEN}+{_R} {l}")
            return
        replace_lines = replace_text.splitlines(keepends=True)
        if replace_lines and not replace_lines[-1].endswith("\n"):
            replace_lines[-1] += "\n"
        diff = list(difflib.unified_diff(
            lines[si:ei], replace_lines,
            fromfile=f"{path} (current)", tofile=f"{path} (patched)",
            lineterm="",
        ))
        print(f"  match: lines {si+1}–{ei}")
        for dline in diff:
            print(dline)
        if self._confirm("  apply? [Y/n]:"):
            new_lines = lines[:si] + replace_lines + lines[ei:]
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.writelines(new_lines)
                print(f"[patched {path}: lines {si+1}–{ei} replaced]")
            except OSError as e:
                _err(e)
        else:
            print("[skipped]")

    def _cmd_patch_code(self, user_input: str):
        """/patch_code <file> — apply the SEARCH/REPLACE block from the last
        AI reply, no 'code' keyword needed (implied by the command name).
        This is the one place the use-last-reply logic lives (see
        _apply_patch for the parse/apply step); the legacy
        /patch <file> code form (see _cmd_patch) delegates here instead of
        re-implementing it."""
        tokens = user_input.split()
        path = tokens[1] if len(tokens) > 1 else ""
        if not path:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /patch_code <file>")
            return
        if not self.last_reply:
            print("no AI response yet")
            return
        self._apply_patch(path, self.last_reply)

    def _cmd_patch(self, user_input: str):
        """Legacy /patch <file> [start-end] [hint] | /patch <file> code. The
        use-last-reply logic lives in _cmd_patch_code — when the 'code'
        keyword is present, this delegates there instead of re-implementing
        it; use /patch_code directly to skip the keyword requirement. The
        AI-generation form (no 'code' keyword) is unrelated to the 'code'
        qualifier and is kept here as-is, sharing only the final apply step
        via _apply_patch."""
        parts = user_input[6:].strip().split(None, 2)
        path = parts[0] if parts else ""
        start = end = None
        hint = ""
        if not path:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /patch <file> [start-end] [hint]  |  /patch <file> code")
            return

        # /patch <file> code — apply SEARCH/REPLACE block from last AI reply
        if self._in_agent and (len(parts) < 2 or parts[-1].lower() != "code"):
            _warn(f"[agent] /patch {path} — missing 'code' keyword, will run interactive mode instead of using agent reply. "
                  f"Use /patch_code instead to always use the agent reply.")
        if len(parts) >= 2 and parts[-1].lower() == "code":
            self._cmd_patch_code(f"/patch_code {path}")
            return

        if len(parts) >= 2:
            if re.match(r'^\d+-\d+$', parts[1]):
                try:
                    s, e = parts[1].split("-")
                    start, end = int(s), int(e)
                except ValueError:
                    pass
                hint = parts[2] if len(parts) >= 3 else ""
            else:
                hint = " ".join(parts[1:])
        try:
            content, total = read_file(path, start, end, line_numbers=False)
            label = path + (f" lines {start}-{end}" if start else f" ({total} lines)")
        except (FileNotFoundError, OSError) as e:
            _err(e)
            return
        user_msg = f"Fix the code in this file ({label}):\n```\n{content}```"
        if hint:
            user_msg = f"{hint}\n\n{user_msg}"
        msgs = [
            {"role": "system", "content": PATCH_SYSTEM},
            {"role": "user", "content": user_msg},
        ]
        self._sep("AI")
        raw = self._stream_chat(msgs)
        if not raw:
            return
        self._apply_patch(path, raw)

    def _save_mode_from_flags(self, flags: set) -> str:
        """Shared mode-flag resolution for /save and /save_code."""
        if flags & {"-ab", "append-below", "append_below"}:
            return "append_below"
        if flags & {"-aa", "append-above", "append_above"}:
            return "append_above"
        if flags & {"add-suffix", "add_suffix"}:
            return "add_suffix"
        return "overwrite"

    def _write_saved_files(self, files: list, contents: list, action: str) -> None:
        """Shared write step for /save and /save_code — the only place this
        logic lives; both call in here once `contents` (raw reply or
        extracted code block, one per file) is resolved."""
        for path, content in zip(files, contents):
            try:
                dirpart = os.path.dirname(path)
                if dirpart:
                    os.makedirs(dirpart, exist_ok=True)
                if action == "overwrite":
                    old = None
                    if os.path.isfile(path):
                        with open(path, encoding="utf-8", errors="replace") as f:
                            old = f.read()
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(content)
                    if old is None or old == content:
                        print(f"saved → {path}")
                    else:   # what the overwrite did, for the model as much as for the person (exp15.3:
                            # granite saved three new functions as calc.py and believed it had added them)
                        print(f"saved → {path} (it existed: overwritten)\n" + _overwrite_diff(path, old, content))
                elif action == "append_below":
                    with open(path, "a", encoding="utf-8") as f:
                        f.write(content)
                    print(f"appended below → {path}")
                elif action == "append_above":
                    existing = ""
                    if os.path.exists(path):
                        with open(path, "r", encoding="utf-8") as f:
                            existing = f.read()
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(content + existing)
                    print(f"prepended → {path}")
                elif action == "add_suffix":
                    target = _next_suffix_path(path)
                    with open(target, "w", encoding="utf-8") as f:
                        f.write(content)
                    print(f"saved → {target}")
            except OSError as e:
                _err(e)

    def _cmd_save_code(self, user_input: str):
        """/save_code [file] [file2 ...] [mode] — save the last AI reply's
        code block(s) to file(s), no 'code' keyword needed (implied by the
        command name). This is the one place the extract-and-save logic
        lives (see _write_saved_files for the write step); the legacy
        /save <file> code form (see _cmd_save) delegates here instead of
        re-implementing it.

        With no file argument at all: auto-detect named fences instead —
        every ```lang path/to/file.ext (or bare ```file.ext) block gets
        saved to the file named in its own fence, via _extract_named_code_blocks.
        Unnamed fences (```lang or bare ```) are skipped, never guessed."""
        _MODE_KEYWORDS = {
            "overwrite",
            "append-above", "append_above", "-aa",
            "append-below", "append_below", "-ab",
            "add-suffix", "add_suffix",
        }
        raw_tokens = user_input.split()[1:]
        if not self.last_reply:
            print("no AI response yet")
            return
        tokens = [p for t in raw_tokens for p in t.split(",") if p]
        files = [t for t in tokens if t.lower() not in _MODE_KEYWORDS]
        flags = {t.lower() for t in tokens if t.lower() in _MODE_KEYWORDS}
        action = self._save_mode_from_flags(flags)
        in_agent = getattr(self, "_in_agent", False)
        if in_agent and files:
            # an ACTION line can run on into prose: keep the names that look like files
            # (a dot extension or a folder part); with none, only the first word (Makefile)
            files = [f.strip("`'\"") for f in files]
            pathy = [f for f in files if re.search(r'[\\/]|\.[A-Za-z0-9_]{1,10}$', f)]
            if len(pathy) < len(files):
                dropped = [f for f in files if f not in pathy][:6]
                files = pathy or files[:1]
                _warn(f"[save_code] not file names, left out: {' '.join(dropped)}")

        if not files:
            named = [(fn, content) for fn, content in _extract_named_code_blocks(self.last_reply) if fn]
            if not named:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /save_code <file> [file2 ...] [mode]")
                print("       /save_code  (no file) needs at least one named fence, "
                      "e.g. ```python main.py ... ```  or  ```main.py ... ```")
                return
            files    = [fn for fn, _c in named]
            contents = [c for _fn, c in named]
            self._write_saved_files(files, contents, action)
            return

        blocks, by_action = _blocks_before_action(self.last_reply, user_input)
        if by_action and len(blocks) > len(files):
            blocks = blocks[-len(files):]     # the blocks written right before this ACTION
        if not blocks and in_agent:
            # the reply itself is no file content: it overwrote calc.py with prose
            _err(f"[save_code] no ``` code block in the last reply — write the whole file "
                 f"in one ``` block, then /save_code {files[0]}")
            return
        blocks = blocks or [self.last_reply]
        contents = [blocks[i] if i < len(blocks) else blocks[-1] for i in range(len(files))]
        self._write_saved_files(files, contents, action)

    def _cmd_write(self, user_input: str):
        """/write — no arguments. Saves the NEXT not-yet-consumed named code
        fence from the current AI reply (```path/to/file.ext, in the order
        fences appear), to the file named in its own header. Meant to be
        called once right after each fence, so a reply that writes several
        files (fence, ACTION: /write, fence, ACTION: /write, ...) gets each
        fence routed to its own file correctly.

        This exists because /save_code <file> (explicit filename form) always
        grabs the FIRST code block in the whole reply (chat.py:6821-6822,
        blocks[0] for a single-file call) — fine for one file, but wrong the
        moment a reply contains several /save_code <file> calls for several
        files: every one of them saves the same first block. /write sidesteps
        that by tracking how many fences it has already consumed for the
        current reply (self._write_idx, reset whenever self.last_reply
        changes) and taking the next one each time, instead of indexing from
        the start of the whole reply. Unnamed fences are skipped, same as
        /save_code's own auto-detect mode."""
        if not self.last_reply:
            print("no AI response yet")
            return
        if self.last_reply is not self._write_reply_ref:
            self._write_reply_ref = self.last_reply
            self._write_idx = 0
        named = [(fn, content) for fn, content in _extract_named_code_blocks(self.last_reply) if fn]
        if self._write_idx >= len(named):
            print(f"[write] no more named fences in the current reply "
                  f"({self._write_idx} already saved, {len(named)} found total)")
            return
        path, content = named[self._write_idx]
        self._write_idx += 1
        self._write_saved_files([path], [content], "overwrite")

    def _cmd_save(self, user_input: str):
        """Legacy /save <file> [code] [mode]. The extract-and-save logic
        lives in _cmd_save_code — when the 'code' keyword is present, this
        delegates there instead of re-implementing it; use /save_code
        directly to skip the keyword requirement. The raw-reply form (no
        'code' keyword) is unrelated to the 'code' qualifier and is kept
        here as-is, sharing only the final write step via
        _write_saved_files."""
        _MODE_KEYWORDS = {
            "code", "overwrite",
            "append-above", "append_above", "-aa",
            "append-below", "append_below", "-ab",
            "add-suffix", "add_suffix",
        }
        raw_tokens = user_input.split()[1:]
        if not self.last_reply:
            print("no AI response yet")
            return
        tokens = [p for t in raw_tokens for p in t.split(",") if p]
        files = [t for t in tokens if t.lower() not in _MODE_KEYWORDS]
        flags = {t.lower() for t in tokens if t.lower() in _MODE_KEYWORDS}
        if not files and "code" not in flags:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /save <file> [code] [overwrite|append-above|append-below|add-suffix]")
            return
        if self._in_agent and "code" not in flags:
            _warn(f"[agent] /save {files[0] if files else ''} — missing 'code' keyword, raw reply will be saved instead of code block. "
                  f"Use /save_code instead to always save the code block.")
        if "code" in flags:
            # files may be empty here ("/save code") -- _cmd_save_code treats
            # that as auto-detect-named-fences, same as bare /save_code.
            mode = self._save_mode_from_flags(flags)
            mode_kw = {"overwrite": "", "append_below": "-ab", "append_above": "-aa", "add_suffix": "add-suffix"}[mode]
            resynth = "/save_code " + " ".join(files) + (f" {mode_kw}" if mode_kw else "")
            self._cmd_save_code(resynth)
            return
        if not files:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /save <file> [mode]")
            return
        action = self._save_mode_from_flags(flags)
        contents = [self.last_reply] * len(files)
        self._write_saved_files(files, contents, action)

    def _cmd_diff(self, user_input: str):
        tokens = user_input.split()
        if len(tokens) < 3:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /diff <file_a> <file_b> [-y]")
            return
        file_a, file_b = tokens[1], tokens[2]
        inject = "-y" in tokens
        try:
            with open(file_a, encoding="utf-8") as f:
                lines_a = f.readlines()
        except FileNotFoundError:
            _err(f"file not found: {file_a}"); return
        except OSError as e:
            _err(e); return
        try:
            with open(file_b, encoding="utf-8") as f:
                lines_b = f.readlines()
        except FileNotFoundError:
            _err(f"file not found: {file_b}"); return
        except OSError as e:
            _err(e); return

        diff = list(difflib.unified_diff(lines_a, lines_b, fromfile=file_a, tofile=file_b, lineterm=""))
        if not diff:
            print("[diff] files are identical")
            return
        for dline in diff:
            print(_cdiff(dline))
        plain = "\n".join(diff)
        if inject or self._confirm("  add diff to context? [Y/n]:", ctx_add=plain):
            if not self._in_agent:
                self.messages.append({"role": "user", "content": f"[diff: {file_a} vs {file_b}]\n{plain}"})
                _ok(f"[diff] injected into context")

    def _cmd_run(self, shell_cmd: str):
        print(f"$ {shell_cmd}")
        self._stats["run_calls"] += 1
        run_timeout = self.params.get("run_timeout", 30)
        # nobody at the keyboard (agent, script -y): a command must not wait for input —
        # `sed` or `python -` without a file would otherwise read stdin forever
        unattended = self._in_agent or self._auto_apply or getattr(self, "_script_auto", False)
        try:
            returncode, output, timed_out = _run_shell(
                shell_cmd, run_timeout or None, stdin=subprocess.DEVNULL if unattended else None)
            if timed_out:
                output = (output + "\n" if output else "") + \
                    f"[timeout after {run_timeout}s: the command and its child processes were killed]"
            print(output if output else "(no output)")
            status = f"exit code {returncode}" if not timed_out else f"timeout {run_timeout}s"
            self._last_output = output or "(no output)"
            if not self._in_agent:
                self.messages.append(
                    {"role": "user", "content": f"[run: {shell_cmd}  ({status})]\n```\n{output or '(no output)'}```"}
                )
            print(f"{status} — injected into context")
        except OSError as e:
            _err(e)

    def _script_path(self, ref: str):
        """A script by its /script list number, its name (.txt optional) or a path; None if absent."""
        global_plans, local_plans = _list_script_files()
        all_plans = [p for _, p in global_plans] + [p for _, p in local_plans]
        if ref.isdigit():
            idx = int(ref) - 1
            return all_plans[idx] if 0 <= idx < len(all_plans) else None
        name = ref if ref.endswith(".txt") else ref + ".txt"
        for cand in (ref, os.path.join(SCRIPTS_DIR, name), os.path.join(GLOBAL_SCRIPTS_DIR, name)):
            if os.path.isfile(cand):
                return cand
        return None

    def _cmd_script(self, user_input: str):
        parts = user_input.split(None, 2)
        sub = parts[1] if len(parts) > 1 else ""
        rest = parts[2] if len(parts) > 2 else ""

        def _need_script():
            if not self._script_file:
                print("no script open — use /script open or /script create")
                return False
            return True

        if sub == "list":
            global_plans, local_plans = _list_script_files()
            if not global_plans and not local_plans:
                print("[no scripts found — use /script create]")
            else:
                current = self._script_file
                all_plans = [("g", l, p) for l, p in global_plans] + [("l", l, p) for l, p in local_plans]
                for i, (src, label, path) in enumerate(all_plans, 1):
                    marker = " *" if path == current else ""
                    prefix = f"{_DIM}g:{_R} " if src == "g" else "   "
                    head = _script_header(path)
                    gist = f"  {_DIM}{head[0][:70]}{_R}" if head else ""
                    print(f"  {i}. {prefix}{label}{marker}{gist}")

        elif sub == "help":
            # /script help [N|name] — the script's leading # lines
            ref = rest.strip()
            if not ref:
                if not _need_script():
                    return
                path = self._script_file
            else:
                path = self._script_path(ref)
                if not path:
                    print(f"[script] no script '{ref}' — /script list")
                    return
            head = _script_header(path)
            print(f"{_DIM}{path}{_R}")
            if head:
                print("\n".join(head))
            else:
                print("[script] no help — write # lines at the top of the script "
                      "(first: '# name — what it does')")

        elif sub == "open":
            global_plans, local_plans = _list_script_files()
            all_plans = [("g", l, p) for l, p in global_plans] + [("l", l, p) for l, p in local_plans]
            if not all_plans:
                print("[no scripts found — use /script create]")
                return
            for i, (src, label, _) in enumerate(all_plans, 1):
                prefix = f"{_DIM}g:{_R} " if src == "g" else "   "
                print(f"  {i}. {prefix}{label}")
            # if a number was passed directly (e.g. /script open 3), skip the prompt
            raw = rest.strip() if rest.strip().isdigit() else self._prompt_input("  type number (Enter to cancel):")
            if not raw:
                print("[cancelled]")
                return
            try:
                idx = int(raw) - 1
                if 0 <= idx < len(all_plans):
                    src, label, path = all_plans[idx]
                    self._script_file = path
                    tag = "global" if src == "g" else "project"
                    print(f"[opened {tag} script: {label}]")
                else:
                    print("invalid choice")
            except ValueError:
                print("invalid choice")

        elif sub == "create":
            # /script create ctx [name] — build plan from this session's command history
            toks = rest.strip().split(None, 1)
            from_ctx = toks and toks[0] == "ctx"
            name_arg = (toks[1] if len(toks) > 1 else "") if from_ctx else rest.strip()
            # /script create ctx <name> --from <saved context>: rebuilt from a context file
            ctx_file = ""
            fm = re.search(r'\s*--from\s+(\S+)', name_arg) if from_ctx else None
            if fm:
                ctx_file, name_arg = fm.group(1), (name_arg[:fm.start()] + name_arg[fm.end():]).strip()
                if not os.path.isfile(ctx_file):
                    for d in (CTX_DIR, os.path.join(PROJECTS_DIR, self._proj_key or "")):
                        cand = os.path.join(d, ctx_file)
                        if os.path.isfile(cand) or os.path.isfile(cand + ".txt"):
                            ctx_file = cand if os.path.isfile(cand) else cand + ".txt"
                            break
                if not os.path.isfile(ctx_file):
                    _err(f"[script] no saved context {fm.group(1)!r} (looked in ., {CTX_DIR}, the active /proj)")
                    return

            name = name_arg or self._prompt_input("  script name:")
            if not name:
                print("[cancelled]")
                return
            name = name.replace("\\", "/")
            if not name.endswith(".txt"):
                name += ".txt"
            path = os.path.join(SCRIPTS_DIR, name)
            if os.path.exists(path):
                print(f"script already exists: {name}")
                return
            os.makedirs(os.path.dirname(path), exist_ok=True)

            if from_ctx:
                if ctx_file:
                    lines = recipe_from_ctx(open(ctx_file, encoding="utf-8", errors="replace").read())
                    source = f"the saved context {ctx_file}"
                elif self.cmd_history:
                    lines, source = recipe_lines(self.cmd_history), "session history"
                else:
                    print("[script] no commands or questions recorded this session")
                    return
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
                self._script_file = path
                print(f"[script] created '{name}' from {source} ({len(lines)} line(s)):")
                for line in lines:
                    print(f"  {line}")
            else:
                open(path, "w").close()
                self._script_file = path
                print(f"[created and opened script: {name}]")

        elif sub == "show":
            # /script show [N] — if N given, open script N from list then show it;
            # otherwise show current open script
            global_plans, local_plans = _list_script_files()
            all_plans = [("g", l, p) for l, p in global_plans] + [("l", l, p) for l, p in local_plans]
            if rest.strip().isdigit():
                for i, (src, label, _) in enumerate(all_plans, 1):
                    prefix = f"{_DIM}g:{_R} " if src == "g" else "   "
                    print(f"  {i}. {prefix}{label}")
                try:
                    idx = int(rest.strip()) - 1
                    if 0 <= idx < len(all_plans):
                        src, label, path = all_plans[idx]
                        self._script_file = path
                        tag = "global" if src == "g" else "project"
                        print(f"[opened {tag} script: {label}]")
                    else:
                        print("invalid choice")
                        return
                except ValueError:
                    print("invalid choice")
                    return
            if not _need_script():
                return
            raw_lines = _load_script(self._script_file)
            if not raw_lines:
                print("[script is empty]")
                return
            pos = _load_pos(raw_lines)
            content = _content_lines(raw_lines)
            if not content:
                print("[script is empty]")
                return
            for i, line in enumerate(content):
                line = line.rstrip("\n")
                if line.strip().startswith("#"):
                    print(f"       {_DIM}{line}{_R}")
                else:
                    marker = "> " if i == pos else ". "
                    print(f"  {i + 1:2}. {marker}{line}")

        elif sub == "add":
            if not _need_script():
                return
            if not rest:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /script add <command>")
                return
            with open(self._script_file, "a", encoding="utf-8") as f:
                f.write(rest + "\n")
            print(f"script: added '{rest}'")

        elif sub == "clear":
            if not _need_script():
                return
            _save_script([], self._script_file)
            print("script cleared")

        elif sub == "reset":
            if not _need_script():
                return
            lines = _load_script(self._script_file)
            _clear_pos(lines, self._script_file)
            n_steps = sum(1 for l in _content_lines(lines) if not l.strip().startswith("#"))
            print(f"script reset — {n_steps} line(s), #POS cleared")

        elif sub == "reapply":
            if not _need_script():
                return
            lines = _load_script(self._script_file)
            _clear_pos(lines, self._script_file)
            n_steps = sum(1 for l in _content_lines(lines) if not l.strip().startswith("#"))
            print(f"script reset — {n_steps} line(s), #POS cleared, applying...")
            self._cmd_script(f"/script apply -y {rest}")

        elif sub == "refresh":
            if not _need_script():
                return
            raw_lines = _load_script(self._script_file)
            pos = _load_pos(raw_lines)
            content = _content_lines(raw_lines)
            n_steps = sum(1 for l in content if not l.strip().startswith("#"))
            print(f"script: {n_steps} line(s)")
            for i, line in enumerate(content):
                line = line.rstrip("\n")
                if line.strip().startswith("#"):
                    print(f"       {_DIM}{line}{_R}")
                else:
                    marker = "> " if i == pos else ". "
                    print(f"  {i + 1:2}. {marker}{line}")

        elif sub == "run":
            # /script run <file|N> [key=value ...] — shorthand for /script apply -y,
            # always starts at pc=0 regardless of any saved #POS (fresh run each time)
            auto_yes, filename, params = _parse_script_apply_args("-y " + rest if rest else "-y")
            if not filename:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /script run <file> [key=value ...]")
                return
            # resolve numeric index → actual path (same list as /script list|open|show)
            if filename.isdigit():
                global_plans, local_plans = _list_script_files()
                all_plans = [("g", l, p) for l, p in global_plans] + [("l", l, p) for l, p in local_plans]
                idx = int(filename) - 1
                if 0 <= idx < len(all_plans):
                    _, label, resolved_path = all_plans[idx]
                    # forward slashes: shlex.split strips backslashes on Windows
                    rest = f"-y {resolved_path.replace(os.sep, '/')}"
                else:
                    print(f"invalid script index {filename} — use /script list to see available scripts")
                    return
            else:
                rest = "-y " + rest
            # delegate to apply logic; flag reset so apply starts fresh
            sub = "apply"
            _script_run_reset = True

        if sub == "apply":
            auto_yes, filename, params = _parse_script_apply_args(rest)
            if filename:
                if os.path.isabs(filename):
                    path = filename
                else:
                    path = next(
                        (os.path.join(d, filename) for d in (SCRIPTS_DIR, GLOBAL_SCRIPTS_DIR)
                         if os.path.isfile(os.path.join(d, filename))),
                        os.path.join(SCRIPTS_DIR, filename)
                    )
                if not os.path.exists(path):
                    print(f"script file not found: {path}")
                    return
                self._script_file = path
            elif not _need_script():
                return

            raw_lines = _load_script(self._script_file)
            content   = _content_lines(raw_lines)
            if not content:
                print("nothing to apply")
                return
            label_map = _build_label_map(content)
            _open_at = _unclosed_block(content)
            if _open_at:
                _err(f"[script] line {_open_at}: {_BLOCK_OPEN} is never closed by >>> — nothing run")
                return
            # a /command runs its file without touching it: no #POS written into it
            persist = not getattr(self, "_in_command", False)

            pc = 0 if locals().get("_script_run_reset") else _load_pos(raw_lines)
            if pc >= len(content):
                pc = 0   # stale/completed position — start over

            # key=value args seed self._vars ONCE, here — not re-merged on top
            # of it on every step. A script step's own -> var capture or /var
            # set must be able to permanently overwrite a key that was also
            # passed as an explicit arg (e.g. a script invoked with query=...
            # that later does "..." -> query to hold a reformulated value);
            # re-merging explicit params on every step would silently and
            # permanently shadow that capture for the rest of the run.
            self._vars.update(params)

            # prompt for any missing {{key}} up front, scanning the whole script
            # (not just a "pending" subset — [v]-filtering no longer exists).
            steps_for_keys = [(i, l.rstrip("\n")) for i, l in enumerate(content)
                               if l.strip() and not l.strip().startswith("#")]
            # a step's own "-> key" capture fills the key at run time: nothing to ask
            captured_keys = {m.group(1) for _, l in steps_for_keys
                             if (m := re.search(r'\s+->\s*(\w+)\s*$', l))}
            # … and so does its own /var set (a <<< block's text often goes into one)
            captured_keys |= {m.group(1) for _, l in steps_for_keys
                              if (m := re.match(r'\s*/var\s+set\s+(\w+)', l))}
            for key in _find_template_keys(steps_for_keys):
                if key in captured_keys:
                    continue
                if not self._vars.get(key):   # missing or NaN sentinel
                    value = self._prompt_input(f"  {key} = ? ")
                    if value:
                        self._vars[key] = value   # persist into session vars

            suffix = "— auto-applying all" if auto_yes else "— Y/n/q per step"
            print(f"script: {len(content)} line(s) {suffix}")
            # -y is this run's default; the session mode (/yes, Shift+Tab / F2 while it
            # runs) wins, live — every question below reads _APPROVAL, not auto_yes
            original_confirm = self._confirm
            if auto_yes:
                self._auto_apply = True
            was_script_auto = getattr(self, "_script_auto", False)
            self._script_auto = auto_yes or was_script_auto

            MAX_STEPS = 1000   # loop-safety cap — a runaway GATE loop stops here
            executed  = 0
            _APPROVAL.push(auto_yes)
            try:
                while pc < len(content):
                    raw      = content[pc].rstrip("\n")
                    stripped = raw.strip()

                    if not stripped or stripped.startswith("#"):
                        pc += 1
                        continue

                    if _LABEL_RE.match(stripped):
                        pc += 1
                        continue

                    executed += 1
                    if executed > MAX_STEPS:
                        _warn(f"[script] exceeded {MAX_STEPS} steps — possible infinite loop, stopped")
                        return

                    gate_m = _GATE_RE.match(_apply_params(stripped, self._vars))
                    if gate_m:
                        gate_name, raw_args, target = gate_m.groups()
                        if target not in label_map:
                            _err(f"[script] GATE target label not found: :{target}")
                            return
                        args = _split_gate_args(raw_args)
                        invocation = gate_name + " " + " ".join(shlex.quote(a) for a in args)
                        self._sep(f"GATE [{executed}] line {pc + 1}: {gate_name}")
                        result = self._run_gate_strict(invocation)
                        if result is None:
                            _err(f"[script] gate infra error — stopped at line {pc + 1}")
                            return
                        if "FAIL:" in result:
                            for fline in result.splitlines():
                                if fline.startswith("FAIL:"):
                                    print(f"  {_YELL}{fline}{_R}")
                            pc = label_map[target]
                        else:
                            pc += 1
                        if persist:
                            _save_pos(content, pc, self._script_file)
                        continue

                    # one line, " \" lines joined, or a <<< … >>> block (taken literally)
                    text, next_pc, literal, block_var = _script_step(content, pc)
                    cmd_str = _apply_params(text, self._vars)
                    self._sep(f"Step [{executed}] line {pc + 1}")
                    print(cmd_str)
                    if not _APPROVAL.auto():
                        ans = self._prompt_input("  run? [Y/n/q]:")
                        if ans.lower() == "q":
                            print("[stopped]")
                            return
                        if ans.lower() not in ("", "y", "yes"):
                            print("[skipped]")
                            pc = next_pc
                            if persist:
                                _save_pos(content, pc, self._script_file)
                            continue
                    if literal:
                        self._route(cmd_str, auto=True, literal=True, capture=block_var)
                    else:
                        self._route(cmd_str, auto=True)
                    pc = next_pc
                    if persist:
                        _save_pos(content, pc, self._script_file)
            finally:
                _APPROVAL.pop()
                self._confirm = original_confirm
                self._auto_apply = False
                self._script_auto = was_script_auto
            print("script complete")
            if persist:
                _clear_pos(_load_script(self._script_file), self._script_file)

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /script list | help [N] | open [N] | create | show [N] | run <file> | add <cmd> | clear | reset | reapply | refresh | apply [-y]")

    # ── /command: a named script with its own help, run in a sandbox of settings ──
    # A command is a script in .1bcoder/command/<name>.txt (or ~/.1bcoder/command/):
    # its leading # lines are the help, the rest runs like /script run.  Whatever
    # it switches on — /param, /proc on|before|gate, /role, /think, /model, /var —
    # is put back when it ends, also when it fails.  Its replies stay in the context:
    # that is what it is for.  A command may run scripts; a command inside a command
    # is refused (the saved settings of the outer one would be overwritten).

    _COMMAND_STATE = ("params", "timeout", "think_in_ctx", "think_show", "log_requests",
                      "_proc_active", "_proc_before", "_proc_gates", "_proc_gates_post",
                      "_role", "_hooks", "_vars", "_agent_ctx", "_ctx_window", "_dual",
                      "model", "base_url", "provider", "num_ctx",
                      "_meta_size", "_meta_quant", "_meta_ctx", "_script_file")

    def _command_path(self, ref: str):
        cmds = _list_command_files()
        if ref.isdigit():
            idx = int(ref) - 1
            return cmds[idx] if 0 <= idx < len(cmds) else (None, None)
        name = ref[:-4] if ref.endswith(".txt") else ref
        return next(((n, p) for n, p in cmds if n == name), (None, None))

    def _cmd_command(self, user_input: str):
        import copy as _copy
        parts = user_input.split(None, 2)
        sub = parts[1] if len(parts) > 1 else ""

        if sub in ("", "list"):
            cmds = _list_command_files()
            if not cmds:
                print(f"[command] no commands yet — put a script in {COMMANDS_DIR} "
                      f"or {GLOBAL_COMMANDS_DIR} (/help command)")
                return
            for i, (name, path) in enumerate(cmds, 1):
                head = _script_header(path)
                gist = f"  {_DIM}{head[0][:70]}{_R}" if head else ""
                print(f"  {i:2}. {name}{gist}")
            return

        if sub == "help":
            ref = parts[2].strip() if len(parts) > 2 else ""
            if not ref:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /command help <name|N>")
                return
            name, path = self._command_path(ref)
            if not path:
                print(f"[command] no command '{ref}' — /command list")
                return
            head = _script_header(path)
            print(f"{_DIM}{path}{_R}")
            print("\n".join(head) if head else
                  "[command] no help — write # lines at the top (first: '# name — what it does')")
            return

        name, path = self._command_path(sub)
        if not path:
            print(f"[command] no command '{sub}' — /command list")
            return
        if getattr(self, "_in_command", False):
            _err(f"[command] /command {name}: a command cannot run another command "
                 f"(it would overwrite the settings saved by '{self._in_command}')")
            return
        args = parts[2] if len(parts) > 2 else ""
        # {{args}} / {{1}} {{2}} … it uses but was not given: show its help, run nothing
        # (asking "1 = ?" says nothing about what the 1 is)
        body = "".join(l for l in _content_lines(_load_script(path)) if not l.startswith("#"))
        wants = [int(n) for n in re.findall(r'\{\{(\d+)\}\}', body)]
        needed = max(wants + ([1] if "{{args}}" in body else []), default=0)
        if len(args.split()) < needed:
            print(f"[command] {name} needs {needed} argument(s), got {len(args.split())}")
            head = _script_header(path)
            if head:
                print("\n".join(head))
            return

        saved = {}
        for attr in self._COMMAND_STATE:
            if hasattr(self, attr):
                try:
                    saved[attr] = _copy.deepcopy(getattr(self, attr))
                except Exception:
                    saved[attr] = getattr(self, attr)
        self._in_command = name
        # {{args}} = everything after the name, {{1}} {{2}} … its words
        self._vars["args"] = args
        for i, word in enumerate(args.split(), 1):
            self._vars[str(i)] = word
        try:
            self._cmd_script(f"/script run \"{path.replace(os.sep, '/')}\"")
        finally:
            for attr, value in saved.items():
                setattr(self, attr, value)
            self._in_command = False
            print(f"[command] {name} done — settings restored")

    def _save_prompt(self, name: str, text: str):
        """Save text as a named prompt entry to prompts.txt. Newlines stored as \\n."""
        name = name.strip().replace(" ", "-")
        if not os.path.isfile(PROMPTS_FILE):
            entries = []
        else:
            entries = []
            with open(PROMPTS_FILE, encoding="utf-8") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if not line or line.startswith("#"):
                        continue
                    n, _, t = line.partition(":")
                    if t:
                        entries.append((n.strip(), t.strip().replace('\\n', '\n')))
        if any(n == name for n, _ in entries):
            ow = self._prompt_input(f"  '{name}' already exists — overwrite? [y/N]:")
            if ow.lower() not in ("y", "yes"):
                print("[cancelled]")
                return
            entries = [(n, t) for n, t in entries if n != name]
        entries.append((name, text))
        os.makedirs(os.path.dirname(PROMPTS_FILE), exist_ok=True)
        with open(PROMPTS_FILE, "w", encoding="utf-8") as f:
            for n, t in entries:
                f.write(f"{n}: {t.replace(chr(10), chr(92) + 'n')}\n")
        first_line = text.split('\n')[0]
        suffix = ' …' if '\n' in text else ''
        print(f"[prompt] saved → {name}: {first_line}{suffix}")

    def _cmd_prompt(self, user_input: str):
        """Manage one-line prompt templates stored in prompts.txt.

        Format:  name: prompt text with optional {{param}} placeholders
        """
        parts = user_input.split(None, 2)
        sub   = parts[1] if len(parts) > 1 else ""
        rest  = parts[2].strip() if len(parts) > 2 else ""

        def _load_prompts() -> list:
            """Return list of (name, text) from prompts.txt. Unescapes \\n → newline."""
            if not os.path.isfile(PROMPTS_FILE):
                return []
            entries = []
            with open(PROMPTS_FILE, encoding="utf-8") as f:
                for line in f:
                    line = line.rstrip("\n")
                    if not line or line.startswith("#"):
                        continue
                    name, _, text = line.partition(":")
                    if text:
                        entries.append((name.strip(), text.strip().replace('\\n', '\n')))
            return entries

        if sub == "save":
            # /prompt save <name> <text...>  — inline text takes priority
            inline_parts = rest.split(None, 1)
            if len(inline_parts) >= 2:
                name = inline_parts[0]
                text = inline_parts[1].strip()
            else:
                # fall back to last user message in context
                name = inline_parts[0] if inline_parts else ""
                last_user = ""
                for msg in reversed(self.messages):
                    if msg["role"] == "user":
                        last_user = msg["content"]
                        break
                if not last_user:
                    print("[prompt] no user message in context yet — provide text inline: /prompt save <name> <text>")
                    return
                text = last_user
            name = name or self._prompt_input("  prompt name:")
            if not name:
                print("[cancelled]")
                return
            self._save_prompt(name, text)

        elif sub == "load":
            entries = _load_prompts()
            if not entries:
                print("[prompt] no prompts saved yet — use /prompt save <name> first")
                return
            for i, (name, text) in enumerate(entries, 1):
                first = text.split('\n')[0]
                suffix = ' …' if '\n' in text else ''
                print(f"  {i}. {name}: {_DIM}{first[:80]}{suffix}{_R}")
            # accept number inline: /prompt load 3
            if rest.strip().isdigit():
                raw = rest.strip()
            else:
                raw = self._prompt_input("  type number (Enter to cancel):")
            if not raw:
                print("[cancelled]")
                return
            try:
                idx = int(raw) - 1
                if not (0 <= idx < len(entries)):
                    print("invalid choice")
                    return
            except ValueError:
                print("invalid choice")
                return
            name, text = entries[idx]
            # fill {{param}} placeholders — use session vars first, prompt only if not set
            keys = sorted(set(re.findall(r'\{\{(\w+)\}\}', text)))
            for key in keys:
                value = self._vars.get(key, "")
                if value and value != "NaN":
                    print(f"  {key}: {value}  (from /var)")
                else:
                    value = self._prompt_input(f"  {key}:")
                if value:
                    text = text.replace(f"{{{{{key}}}}}", value)
            # always show the filled prompt
            print(f"\n{_CYAN}[prompt] {name}{_R}")
            print(text)
            print()
            self._route(text)

        elif sub == "list":
            entries = _load_prompts()
            if not entries:
                print("[prompt] no prompts saved yet")
                return
            for i, (name, text) in enumerate(entries, 1):
                first = text.split('\n')[0]
                suffix = ' …' if '\n' in text else ''
                print(f"  {i}. {name}: {_DIM}{first[:80]}{suffix}{_R}")

        elif sub == "delete":
            name = rest
            if not name:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /prompt delete <name>")
                return
            entries = _load_prompts()
            new = [(n, t) for n, t in entries if n != name]
            if len(new) == len(entries):
                print(f"[prompt] not found: {name}")
                return
            with open(PROMPTS_FILE, "w", encoding="utf-8") as f:
                for n, t in new:
                    f.write(f"{n}: {t.replace(chr(10), chr(92) + 'n')}\n")
            print(f"[prompt] deleted: {name}")

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /prompt save <name> | /prompt load [N] | /prompt list | /prompt delete <name>")

    # ── /proc helpers ──────────────────────────────────────────────────────────

    def _run_proc(self, name: str, auto: bool = False, input_text: str | None = None) -> str:
        """Run a proc script against self.last_reply (or input_text if provided).

        auto=True  — persistent mode: suppress ACTION execution, no injection prompt.
        auto=False — manual /proc run: confirm ACTION, ask to inject result.
        Returns captured stdout or "" on failure.
        """
        if name.startswith("jev:"):
            return self._jev_bound(name, input_text)
        try:   # a Windows path keeps its backslashes (shlex ate them: C:\a\b.md -> C:ab.md)
            parts = shlex.split(name.replace("\\", "\\\\") if os.name == "nt" else name)
        except ValueError:
            parts = name.split()
        name_only = parts[0]
        extra_args = [a for a in parts[1:] if a != "translated"]
        use_translated = "translated" in parts[1:]
        if input_text is None:
            if use_translated:
                if not self.last_translated_reply:
                    print("[proc] no translated reply yet — run /translate last first")
                    return ""
                input_text = self.last_translated_reply
            else:
                # no reply yet, but arguments: the proc may work on them alone
                # (/proc run md README.md renders the file) — it gets an empty stdin
                if not self.last_reply and not extra_args:
                    print("[proc] no LLM reply yet")
                    return ""
                input_text = self.last_reply or ""
        fname = name_only if name_only.endswith(".py") else name_only + ".py"
        path = None
        for d in (LOCAL_PROC_DIR, PROC_DIR):   # the project's copy first, as for agents and scripts
            p = os.path.join(d, fname)
            if os.path.isfile(p):
                path = p
                break
        if not path:
            print(f"[proc] not found: {fname}")
            return ""
        ctx_used = sum(len(m.get("content", "")) // 4 for m in self.messages)
        ctx_max  = getattr(self, "num_ctx", NUM_CTX)
        proc_env = dict(os.environ)
        proc_env["BCODER_CTX_USED"] = str(ctx_used)
        proc_env["BCODER_CTX_MAX"]  = str(ctx_max)
        proc_env["BCODER_CTX_PCT"]  = str(int(ctx_used * 100 / ctx_max) if ctx_max else 0)
        proc_env["BCODER_WORKDIR"]  = WORKDIR
        proc_env.setdefault("PYTHONIOENCODING", "utf-8")   # read back as utf-8 below; cp1252 turned "—" into "?"
        if self._current_task:
            proc_env["BCODER_TASK"] = self._current_task
        if getattr(self, "_agent_tool_names", None):
            proc_env["BCODER_AGENT_TOOLS"] = ",".join(self._agent_tool_names)
        if self._in_agent and self._agent_msgs:
            agent_used  = sum(len(m.get("content", "")) // 4 for m in self._agent_msgs)
            agent_limit = self._agent_ctx or ctx_max
            proc_env["BCODER_AGENT_CTX_USED"] = str(agent_used)
            proc_env["BCODER_AGENT_CTX_PCT"]  = str(int(agent_used * 100 / agent_limit) if agent_limit else 0)
            # dump live agent context for procs that need it (e.g. autocheck radogast)
            import json as _json
            _ctx_dir = os.path.join(WORKDIR, ".1bcoder", "temp")
            os.makedirs(_ctx_dir, exist_ok=True)
            _ctx_file = os.path.join(_ctx_dir, f"agent_ctx_{os.getpid()}.json")
            try:
                with open(_ctx_file, "w", encoding="utf-8") as _f:
                    _json.dump(self._agent_msgs, _f, ensure_ascii=False)
                proc_env["BCODER_AGENT_CTX_FILE"] = _ctx_file
            except Exception:
                pass
        try:
            result = subprocess.run(
                [sys.executable, path] + extra_args,
                input=input_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=proc_env,
            )
        except subprocess.TimeoutExpired:
            print(f"[proc] timeout: {name}")
            return ""
        except Exception as e:
            print(f"[proc] error running {name}: {e}")
            return ""

        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()

        if stdout:
            self._last_proc_stdout = stdout
            self._last_output = stdout

        if result.returncode != 0:
            print(f"{_YELL}[proc] {name} exited {result.returncode}{_R}")
            if stderr:
                print(f"  {_DIM}{stderr}{_R}")
            return ""

        if not stdout:
            if not auto:
                print(f"[proc] {name}: (no output)")
            return ""

        # ── BLOCK / ALERT lines ─────────────────────────────────────────────────
        for line in stdout.splitlines():
            if line.startswith("BLOCK:"):
                reason = line[len("BLOCK:"):].strip()
                print(f"{_RED}[guard:{name}] blocked — {reason}{_R}")
                return "BLOCK"
            if line.startswith("ALERT:"):
                reason = line[len("ALERT:"):].strip()
                print(f"{_YELL}[guard:{name}] alert — {reason}{_R}")

        # ── display result ──────────────────────────────────────────────────────
        print(f"\n{_DIM}[proc:{name}]{_R}")
        for line in stdout.splitlines():
            if not line.startswith(("BLOCK:", "ALERT:", "ACTION:")):
                print(f"  {line}")
        if stderr:
            print(f"  {_DIM}{stderr}{_R}")

        # ── parse key=value params ──────────────────────────────────────────────
        params = {}
        for line in stdout.splitlines():
            if re.match(r'^\w+=\S', line) and ':' not in line.split('=')[0]:
                k, _, v = line.partition('=')
                params[k.strip()] = v.strip()
        if params and not auto:
            print(f"  {_DIM}params: {params}{_R}")

        # ── auto-apply num_ctx if proc emits it ─────────────────────────────────
        if "num_ctx" in params:
            try:
                self.num_ctx = int(params["num_ctx"])
            except ValueError:
                pass

        # ── ACTION line — one-shot mode only ────────────────────────────────────
        if not auto:
            action_line = None
            for line in reversed(stdout.splitlines()):
                if line.startswith("ACTION:"):
                    action_line = line[len("ACTION:"):].strip()
                    break
            if action_line:
                # substitute extracted params
                for k, v in params.items():
                    action_line = action_line.replace(f"{{{{{k}}}}}", v)
                print(f"\n{_YELL}[proc] action:{_R} {action_line}")
                if self._confirm("  execute? [Y/n]:"):
                    self._sep("tool")
                    self._route(action_line)
            elif self._confirm("  inject proc result into context? [Y/n]:"):
                if not self._in_agent:
                    self.messages.append({"role": "user", "content": f"[proc:{name}]\n{stdout}"})
                print("[proc] injected")

        return stdout

    def _run_gate_strict(self, name_and_args: str) -> str | None:
        """Like _run_proc, but for /script GATE: lines — distinguishes a real
        PASS (silent output) from an infra failure (proc not found / timeout /
        crashed / non-zero exit). _run_proc's plain "" return conflates these
        two cases (chat.py's own agent-loop gates already have this same latent
        ambiguity); GATE: cannot afford to silently treat an infra failure as
        a passing condition, so this never runs through the interactive
        /proc run path (which also blocks on a real terminal prompt) and never
        returns "" to mean anything other than "ran fine, printed nothing".

        Returns None on infra failure (caller must stop the script — never
        treat this as PASS); otherwise the captured stdout text (may be empty
        on a genuine pass, or contain FAIL: lines on a genuine gate failure).
        """
        try:
            parts = shlex.split(name_and_args)
        except ValueError:
            parts = name_and_args.split()
        if not parts:
            return None
        name_only  = parts[0]
        extra_args = parts[1:]
        fname = name_only if name_only.endswith(".py") else name_only + ".py"
        path = None
        for d in (LOCAL_PROC_DIR, PROC_DIR):
            p = os.path.join(d, fname)
            if os.path.isfile(p):
                path = p
                break
        if not path:
            print(f"{_RED}[gate] proc not found: {fname}{_R}")
            return None

        proc_env = dict(os.environ)
        proc_env["BCODER_WORKDIR"] = WORKDIR
        try:
            result = subprocess.run(
                [sys.executable, path] + extra_args,
                input=self.last_reply or "",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                env=proc_env,
            )
        except subprocess.TimeoutExpired:
            print(f"{_RED}[gate] timeout: {name_and_args}{_R}")
            return None
        except Exception as e:
            print(f"{_RED}[gate] error running {name_and_args}: {e}{_R}")
            return None

        if result.returncode != 0:
            stderr = (result.stderr or "").strip()
            print(f"{_RED}[gate] {name_and_args} exited {result.returncode}{_R}")
            if stderr:
                print(f"  {_DIM}{stderr}{_R}")
            return None

        return (result.stdout or "").strip()

    # ── /translate ──────────────────────────────────────────────────────────

    _TRANSLATE_CFG = os.path.join(os.path.expanduser("~"), ".1bcoder", "translate.json")

    def _translate_load_cfg(self) -> dict:
        try:
            with open(self._TRANSLATE_CFG, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}
        except Exception as e:
            print(f"[translate] cannot read config: {e}")
            return {}

    def _translate_save_cfg(self, cfg: dict):
        os.makedirs(os.path.dirname(self._TRANSLATE_CFG), exist_ok=True)
        with open(self._TRANSLATE_CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)

    def _translate_run(self, text: str, from_lang: str, to_lang: str, mode: str = "") -> str:
        if not mode:
            mode = self._translate_load_cfg().get("mode", "online")
        try:
            if mode == "online":
                from deep_translator import GoogleTranslator as _GT
                _MAX = 4500
                if len(text) <= _MAX:
                    return _GT(source=from_lang, target=to_lang).translate(text) or text
                # chunk by paragraphs to stay under Google's limit
                _parts, _buf, _results = text.split("\n\n"), "", []
                for _p in _parts:
                    if len(_buf) + len(_p) + 2 <= _MAX:
                        _buf = (_buf + "\n\n" + _p) if _buf else _p
                    else:
                        if _buf:
                            _results.append(_GT(source=from_lang, target=to_lang).translate(_buf) or _buf)
                        _buf = _p
                if _buf:
                    _results.append(_GT(source=from_lang, target=to_lang).translate(_buf) or _buf)
                return "\n\n".join(_results)
            elif mode == "lm":
                cfg = self._translate_load_cfg()
                lm_timeout = int(cfg.get("lm_timeout", 120))
                lm_host  = cfg.get("lm_host",  "localhost:11434")
                lm_model = cfg.get("lm_model", "translategemma:4b")
                import urllib.request as _ur, json as _j
                _LANG_NAMES = {
                    "af":"Afrikaans","am":"Amharic","ar":"Arabic","az":"Azerbaijani",
                    "be":"Belarusian","bg":"Bulgarian","bn":"Bengali","bs":"Bosnian",
                    "ca":"Catalan","cs":"Czech","cy":"Welsh","da":"Danish","de":"German",
                    "el":"Greek","en":"English","eo":"Esperanto","es":"Spanish","et":"Estonian",
                    "eu":"Basque","fa":"Persian","fi":"Finnish","fr":"French","ga":"Irish",
                    "gl":"Galician","gu":"Gujarati","ha":"Hausa","he":"Hebrew","hi":"Hindi",
                    "hr":"Croatian","hu":"Hungarian","hy":"Armenian","id":"Indonesian",
                    "ig":"Igbo","is":"Icelandic","it":"Italian","ja":"Japanese","ka":"Georgian",
                    "kk":"Kazakh","km":"Khmer","kn":"Kannada","ko":"Korean","ky":"Kyrgyz",
                    "lo":"Lao","lt":"Lithuanian","lv":"Latvian","mg":"Malagasy","mk":"Macedonian",
                    "ml":"Malayalam","mn":"Mongolian","mr":"Marathi","ms":"Malay","mt":"Maltese",
                    "my":"Burmese","ne":"Nepali","nl":"Dutch","no":"Norwegian","ny":"Chichewa",
                    "pa":"Punjabi","pl":"Polish","ps":"Pashto","pt":"Portuguese","ro":"Romanian",
                    "ru":"Russian","sd":"Sindhi","si":"Sinhala","sk":"Slovak","sl":"Slovenian",
                    "sn":"Shona","so":"Somali","sq":"Albanian","sr":"Serbian","st":"Sesotho",
                    "sv":"Swedish","sw":"Swahili","ta":"Tamil","te":"Telugu","tg":"Tajik",
                    "th":"Thai","tl":"Filipino","tr":"Turkish","uk":"Ukrainian","ur":"Urdu",
                    "uz":"Uzbek","vi":"Vietnamese","xh":"Xhosa","yo":"Yoruba",
                    "zh-cn":"Chinese","zh-tw":"Chinese Traditional","zu":"Zulu",
                }
                src_name = _LANG_NAMES.get(from_lang.lower(), from_lang)
                tgt_name = _LANG_NAMES.get(to_lang.lower(), to_lang)
                prompt = (
                    f"You are a professional {src_name} ({from_lang}) to {tgt_name} ({to_lang}) translator. "
                    f"Your goal is to accurately convey the meaning and nuances of the original {src_name} text "
                    f"while adhering to {tgt_name} grammar, vocabulary, and cultural sensitivities.\n"
                    f"Produce only the {tgt_name} translation, without any additional explanations or commentary. "
                    f"Please translate the following {src_name} text into {tgt_name}:\n\n{text}"
                )
                # parse host prefix: openai:// → OpenAI-compatible, ollama:// or plain → Ollama
                if lm_host.startswith("openai://"):
                    base = lm_host[len("openai://"):]
                    url  = f"http://{base}/v1/chat/completions"
                    is_translategemma = "translategemma" in lm_model.lower()
                    content = [{"type": "text", "source_lang_code": from_lang,
                                "target_lang_code": to_lang, "text": text}] if is_translategemma else prompt
                    payload_dict = {
                        "model": lm_model,
                        "messages": [{"role": "user", "content": content}],
                        "stream": False,
                        "temperature": 0.1,
                    }
                    payload = _j.dumps(payload_dict, ensure_ascii=False).encode("utf-8")
                    req = _ur.Request(url, payload, {
                        "Content-Type": "application/json",
                        "Authorization": "Bearer lm-studio",
                    })
                    try:
                        with _ur.urlopen(req, timeout=lm_timeout) as resp:
                            return _j.loads(resp.read())["choices"][0]["message"]["content"].strip()
                    except _ur.HTTPError as e:
                        body = e.read().decode("utf-8", errors="replace")
                        raise RuntimeError(f"HTTP {e.code}: {body[:300]}")
                else:
                    base = lm_host[len("ollama://"):] if lm_host.startswith("ollama://") else lm_host
                    url  = f"http://{base}/api/generate"
                    payload = _j.dumps({"model": lm_model, "prompt": prompt, "stream": False}, ensure_ascii=False).encode("utf-8")
                    req = _ur.Request(url, payload, {"Content-Type": "application/json"})
                    try:
                        with _ur.urlopen(req, timeout=lm_timeout) as resp:
                            raw = resp.read()
                            data = _j.loads(raw)
                            return data["response"].strip()
                    except _ur.HTTPError as e:
                        body = e.read().decode("utf-8", errors="replace")
                        raise RuntimeError(f"HTTP {e.code} from {url}: {body[:300]}")
                    except _ur.URLError as e:
                        raise RuntimeError(f"cannot connect to {url}: {e.reason}")
            elif mode == "offline":
                import re as _re, ctranslate2, sentencepiece as _spm, os as _os
                _blocks: list[str] = []
                def _stash(m):
                    _blocks.append(m.group(0))
                    return f"[CODEBLK_{len(_blocks)-1}]"
                text = _re.sub(r"```[\s\S]*?```", _stash, text)
                _ph_re = _re.compile(r"^\[CODEBLK_\d+\]$")
                def _restore(s):
                    for i, b in enumerate(_blocks): s = s.replace(f"[CODEBLK_{i}]", b)
                    return s
                _NLLB_DIR = _os.path.join(_os.path.expanduser("~"), ".1bcoder", "nllb-200")
                _SP_PATH  = _os.path.join(_NLLB_DIR, "sentencepiece.bpe.model")
                if not _os.path.isdir(_NLLB_DIR):
                    raise RuntimeError(f"NLLB model not found at {_NLLB_DIR} — run /translate setup mode:offline to download")
                _FLORES = {
                    "en": "eng_Latn", "uk": "ukr_Cyrl", "de": "deu_Latn", "fr": "fra_Latn",
                    "es": "spa_Latn", "pl": "pol_Latn", "ru": "rus_Cyrl", "zh": "zho_Hans",
                    "zh-CN": "zho_Hans", "zh-TW": "zho_Hant", "ja": "jpn_Jpan", "ko": "kor_Hang",
                    "ar": "arb_Arab", "hi": "hin_Deva", "tr": "tur_Latn", "it": "ita_Latn",
                    "pt": "por_Latn", "nl": "nld_Latn", "cs": "ces_Latn", "sk": "slk_Latn",
                    "ro": "ron_Latn", "hu": "hun_Latn", "sv": "swe_Latn", "da": "dan_Latn",
                    "fi": "fin_Latn", "no": "nob_Latn", "bg": "bul_Cyrl", "hr": "hrv_Latn",
                    "sr": "srp_Cyrl", "vi": "vie_Latn", "id": "ind_Latn", "ms": "zsm_Latn",
                    "fa": "pes_Arab", "he": "heb_Hebr", "th": "tha_Thai",
                }
                src_flores = _FLORES.get(from_lang, f"{from_lang}_Latn")
                tgt_flores = _FLORES.get(to_lang,   f"{to_lang}_Latn")
                sp = _spm.SentencePieceProcessor()
                sp.Load(_SP_PATH)
                translator = ctranslate2.Translator(_NLLB_DIR, device="cpu")

                def _translate_chunk(chunk):
                    toks = sp.encode(chunk, out_type=str)
                    src = [src_flores] + toks + ["</s>"]
                    res = translator.translate_batch(
                        [src],
                        target_prefix=[[tgt_flores]],
                        max_decoding_length=512,
                        repetition_penalty=1.3,
                        beam_size=4,
                    )
                    return sp.decode(res[0].hypotheses[0][1:])

                # translate line by line — NLLB is sentence-level, long input causes repetition
                # placeholder lines are passed through unchanged
                lines = text.split("\n")
                out_lines = []
                for line in lines:
                    stripped = line.strip()
                    if not stripped or _ph_re.match(stripped):
                        out_lines.append(line)
                    else:
                        out_lines.append(_translate_chunk(stripped))
                return _restore("\n".join(out_lines))
            else:
                import re as _re, argostranslate.translate as _at
                _blocks: list[str] = []
                def _stash(m):
                    _blocks.append(m.group(0))
                    return f"[CODEBLK_{len(_blocks)-1}]"
                text = _re.sub(r"```[\s\S]*?```", _stash, text)
                def _restore(s):
                    for i, b in enumerate(_blocks): s = s.replace(f"[CODEBLK_{i}]", b)
                    return s
                # split on placeholders, translate text segments only, rejoin
                _ph_re = _re.compile(r"(\[CODEBLK_\d+\])")
                parts = _ph_re.split(text)
                out_parts = []
                for part in parts:
                    if _ph_re.fullmatch(part):
                        out_parts.append(part)
                    elif part.strip():
                        out_parts.append(_at.translate(part, from_lang, to_lang))
                    else:
                        out_parts.append(part)
                return _restore("".join(out_parts))
        except Exception as e:
            print(f"[translate] error ({mode}): {e}")
            return None

    # ── /web + /webask ──────────────────────────────────────────────────────

    @staticmethod
    def _web_strip_html(html_bytes: bytes) -> str:
        from html.parser import HTMLParser
        class _S(HTMLParser):
            SKIP = {"script","style","nav","header","footer","aside","noscript"}
            def __init__(self):
                super().__init__(); self._d=0; self.out=[]
            def handle_starttag(self,t,a):
                if t in self.SKIP: self._d+=1
            def handle_endtag(self,t):
                if t in self.SKIP and self._d: self._d-=1
            def handle_data(self,d):
                if not self._d:
                    s=d.strip()
                    if s: self.out.append(s)
        p=_S(); p.feed(html_bytes.decode("utf-8","replace")); return "\n".join(p.out)

    @staticmethod
    def _web_search(term: str, n: int = 8, engine: str = None):
        """Return list of (title, url, snippet) from the default search engine
        (/web engine, ~/.1bcoder/search.json; DuckDuckGo unless changed).
        Raises websearch.SearchError — a blocked engine says so, not "no results"."""
        ws = _websearch()
        return ws.search(term, n, ws.load_settings(), engine=engine)

    # flows call this name (webask, webanalys, deepagent_*) — it follows /web engine too
    _web_ddg_search = _web_search

    # ── /visual ─────────────────────────────────────────────────────────────

    _VISUAL_CFG = os.path.join(os.path.expanduser("~"), ".1bcoder", "visual.json")

    def _visual_load_cfg(self) -> dict:
        try:
            with open(self._VISUAL_CFG, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}
        except Exception as e:
            print(f"[visual] cannot read config: {e}")
            return {}

    def _visual_save_cfg(self, cfg: dict):
        os.makedirs(os.path.dirname(self._VISUAL_CFG), exist_ok=True)
        with open(self._VISUAL_CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)

    def _current_model_sees(self) -> bool:
        """Does the main model read images? Ollama: /api/show `capabilities` holds
        "vision"; LM Studio: /api/v0/models `type: vlm`; anything else -> False."""
        base = getattr(self, "base_url", "") or ""
        model = getattr(self, "model", "") or ""
        provider = getattr(self, "provider", "") or ""
        if not base or not model:
            return False
        try:
            if provider == "ollama":
                r = requests.post(f"{base}/api/show", json={"model": model}, timeout=5)
                r.raise_for_status()
                caps = r.json().get("capabilities")
                return isinstance(caps, list) and "vision" in caps
            if provider == "openai":
                r = requests.get(f"{base}/api/v0/models", timeout=5)
                r.raise_for_status()
                return any(m.get("id") == model and m.get("type") == "vlm"
                           for m in r.json().get("data", []))
        except Exception:
            pass
        return False

    def _visual_not_set_msg(self) -> str:
        """What to say when /visual has no model of its own: a main model that reads
        images needs no setup — /view gives it the image."""
        if self._current_model_sees():
            return (f"visual model not configured — the current model ({self.model}) reads "
                    f"images: use /view <image> [prompt]; /visual setup only for a separate model")
        return "visual model not configured — run /visual setup first"

    def _visual_run(self, b64_image: str, prompt: str) -> str:
        """Send image + prompt to the configured vision model. Returns text description."""
        import urllib.request as _ur, json as _j
        cfg = self._visual_load_cfg()
        if not cfg:
            raise RuntimeError(self._visual_not_set_msg())
        host  = cfg.get("host",  "localhost:11434")
        model = cfg.get("model", "moondream:v2")
        timeout = int(cfg.get("timeout", 120))
        msg = {"role": "user", "content": prompt, "images": [b64_image]}
        if host.startswith("openai://"):
            base = host[len("openai://"):]
            url  = f"http://{base}/v1/chat/completions"
            content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64_image}"}},
            ]
            payload = _j.dumps({
                "model": model,
                "messages": [{"role": "user", "content": content}],
                "stream": False,
            }, ensure_ascii=False).encode("utf-8")
            req = _ur.Request(url, payload, {
                "Content-Type": "application/json",
                "Authorization": "Bearer lm-studio",
            })
            with _ur.urlopen(req, timeout=timeout) as resp:
                return _j.loads(resp.read())["choices"][0]["message"]["content"].strip()
        else:
            base = host[len("ollama://"):] if host.startswith("ollama://") else host
            url  = f"http://{base}/api/chat"
            payload = _j.dumps({
                "model": model,
                "messages": [msg],
                "stream": False,
            }, ensure_ascii=False).encode("utf-8")
            req = _ur.Request(url, payload, {"Content-Type": "application/json"})
            with _ur.urlopen(req, timeout=timeout) as resp:
                return _j.loads(resp.read())["message"]["content"].strip()

    def _cmd_visual(self, user_input: str):
        import base64
        parts = user_input.split()
        sub   = parts[1].lower() if len(parts) > 1 else ""

        if sub == "status":
            cfg = self._visual_load_cfg()
            if not cfg:
                print(f"[visual] {self._visual_not_set_msg()}")
                return
            print(f"  host    : {cfg.get('host',  'localhost:11434')}")
            print(f"  model   : {cfg.get('model', 'moondream:v2')}")
            print(f"  timeout : {cfg.get('timeout', 120)}s")
            return

        if sub == "setup":
            raw = " ".join(parts[2:]).strip() if len(parts) > 2 else ""
            if not raw:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /visual setup host:<url> model:<name> [timeout:<s>] [profile:<name>]")
                print("  e.g.  /visual setup host:localhost:11434 model:moondream:v2")
                print("        /visual setup profile:moondream")
                return
            params = {}
            for token in raw.split():
                if ':' in token:
                    k, _, v = token.partition(':')
                    params[k.lower()] = v
            cfg = self._visual_load_cfg()
            if 'host'    in params: cfg['host']    = params['host']
            if 'model'   in params: cfg['model']   = params['model']
            if 'timeout' in params: cfg['timeout'] = int(params['timeout'])
            if 'profile' in params:
                prof = _load_profile(params['profile'])
                if not prof:
                    print(f"[visual] profile '{params['profile']}' not found")
                    return
                cfg['host']  = prof[0][0]
                cfg['model'] = prof[0][1]
            self._visual_save_cfg(cfg)
            print(f"[visual] saved — host:{cfg.get('host')} model:{cfg.get('model')}")
            return

        if sub == "explain":
            if not self._visual_load_cfg():
                print(f"[visual] {self._visual_not_set_msg()}")
                return
            auto_inject = self._auto_apply or "-y" in parts
            tokens = [t for t in parts[2:] if t != "-y"]
            IMG_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
            img_paths, prompt_words = [], []
            for t in tokens:
                if os.path.splitext(t)[1].lower() in IMG_EXTS or os.path.isfile(t):
                    img_paths.append(t)
                else:
                    prompt_words.append(t)
            # fall back to last image in main context if no file given
            b64 = None
            label = ""
            if img_paths:
                path = img_paths[0]
                if not os.path.isfile(path):
                    print(f"[visual] file not found: {path}")
                    return
                with open(path, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode()
                label = os.path.basename(path)
            else:
                for m in reversed(self.messages):
                    if "images" in m:
                        b64 = m["images"][0]
                        label = "(image from context)"
                        break
            if not b64:
                print("[visual] no image — provide a file path or inject with /view first")
                return
            prompt = " ".join(prompt_words) if prompt_words else "Describe this image in detail."
            cfg = self._visual_load_cfg()
            vis_model = cfg.get("model", "moondream:v2")
            print(f"{_LBLUE}─── {vis_model} ───{_R}", flush=True)
            try:
                description = self._visual_run(b64, prompt)
            except Exception as e:
                print(f"[visual] error: {e}")
                return
            print(description)
            self._last_output = description
            inject_text = f"[visual description of {label}]\n{description}"
            if auto_inject:
                self.messages.append({"role": "user", "content": inject_text})
                _ok("[visual] description injected into context")
            else:
                ans = self._confirm("Inject description into context? [Y/n]", ctx_add=inject_text)
                if ans:
                    self.messages.append({"role": "user", "content": inject_text})
            return

        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /visual setup | status | explain <image> [prompt] [-y]")

    def _cmd_web_engine(self, args: list):
        """/web engine — numbered list; a number (typed now or given) becomes the default.
        key=/url=/lang= set the engine's options in ~/.1bcoder/search.json."""
        ws = _websearch()
        settings = ws.load_settings()
        current = ws.default_engine(settings)
        names = list(ws.ENGINES)
        opts = dict(a.split("=", 1) for a in args if "=" in a)
        picks = [a for a in args if "=" not in a]

        if not picks and not opts:
            print(f"[web] search engines  (* = default, saved in {ws.SETTINGS_FILE})")
            for i, name in enumerate(names, 1):
                label, need = ws.ENGINES[name]
                gap = ws.missing(settings, name)
                note = f"  — needs {gap}: /web engine {name} {gap}=…" if gap else ""
                mark = " *" if name == current else "  "
                print(f"  {i:>2}.{mark} {name:<10} {label}{note}")
            if self._auto_apply or not sys.stdin.isatty():
                return
            try:
                raw = _input(f"Pick [{names.index(current) + 1}]: ").strip()
            except (EOFError, KeyboardInterrupt):
                print(); return
            if not raw:
                return
            picks = [raw]

        name = ws.resolve_engine(picks[0]) if picks else current
        if not name:
            print(f"[web] no engine '{picks[0]}' — /web engine lists 1..{len(names)}"); return
        if opts:
            eng = settings.setdefault("engines", {}).setdefault(name, {})
            for k, v in opts.items():
                k = k.strip().lower()
                if k not in ("key", "url", "lang"):
                    print(f"[web] unknown option '{k}' — key=, url=, lang="); return
                eng[k] = v.strip()
        gap = ws.missing(settings, name)
        if gap:
            ws.save_settings(settings)
            print(f"[web] {name} needs a {gap} — /web engine {name} {gap}=…  (default stays {current})")
            return
        settings["default"] = name
        ws.save_settings(settings)
        print(f"[web] search engine = {name}  (saved to {ws.SETTINGS_FILE})")

    def _cmd_web(self, user_input: str):
        """
/web search [-e engine] <term> [-> varname]   Search the default engine (or -e); optionally save URL list to variable.
/web fetch <url> [-n 4000]        Fetch URL, strip HTML, inject cleaned text into context.
/web engine [N|name] [key=… url=… lang=…]   List search engines, pick the default by number.
        """
        parts = user_input.split(None, 2)
        sub = parts[1].lower() if len(parts) > 1 else ""

        ctx = self._agent_msgs if (self._in_agent and self._agent_msgs) else self.messages

        if sub == "engine":
            self._cmd_web_engine(parts[2].split() if len(parts) > 2 else [])
            return

        if sub == "search":
            raw = parts[2] if len(parts) > 2 else ""
            var_name = None
            if " -> " in raw:
                raw, _, var_name = raw.partition(" ->")
                var_name = var_name.strip().lstrip("$")
            engine = None
            em = re.match(r"\s*(?:-e|--engine)\s+(\S+)\s*", raw)
            if em:
                engine = _websearch().resolve_engine(em.group(1))
                if not engine:
                    print(f"[web] unknown engine '{em.group(1)}' — /web engine lists them"); return
                raw = raw[em.end():]
            term = raw.strip()
            if not term:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /web search [-e engine] <term> [-> varname]"); return
            ws = _websearch()
            engine = engine or ws.default_engine(ws.load_settings())
            print(f"[web] searching ({engine}): {term} ...")
            try:
                results = self._web_search(term, engine=engine)
            except Exception as e:
                print(f"[web] search failed: {e}"); return
            if not results:
                print("[web] no results"); return
            urls = []
            lines = []
            for i, (title, url, snippet) in enumerate(results, 1):
                print(f"  {i}. {title}")
                print(f"     {url}")
                if snippet: print(f"     {snippet}")
                urls.append(url)
                lines.append(f"{i}. {title}\n   {url}" + (f"\n   {snippet}" if snippet else ""))
            ctx.append({"role": "user",
                        "content": f"[WEB SEARCH: {term}]\n" + "\n\n".join(lines)})
            if var_name:
                self._vars[var_name] = "\n".join(urls)
                print(f"[web] {len(urls)} URLs saved to {{{var_name}}}")
            return

        if sub == "fetch":
            raw = parts[2] if len(parts) > 2 else ""
            max_chars = 4000
            if " -n " in raw:
                raw, _, n_str = raw.partition(" -n ")
                try: max_chars = int(n_str.strip().split()[0])
                except ValueError: pass
            url = raw.strip()
            if not url:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /web fetch <url> [-n 4000]"); return
            marker = f"[WEB CONTENT from {url}]"
            if any(isinstance(m.get("content"), str) and m["content"].startswith(marker)
                   for m in ctx):
                print(f"[web] {url} already fetched this turn -- skipping duplicate "
                      f"fetch (see earlier context)")
                return
            print(f"[web] fetching {url} ...")
            try:
                import requests as _r
                resp = _r.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
                text = self._web_strip_html(resp.content)
                text = text[:max_chars]
            except Exception as e:
                print(f"[web] fetch failed: {e}"); return
            ctx.append({"role": "user",
                        "content": f"[WEB CONTENT from {url}]\n{text}"})
            print(f"[web] {len(text)} chars injected into context")
            return

        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /web search <term> [-> varname]")
        print("       /web fetch <url> [-n 4000]")

    # ── /flow ───────────────────────────────────────────────────────────────

    def _list_names(self, cmd_root: str) -> list[str]:
        """Return sorted list of valid names for /flow, /proc, /script, /hook."""
        dirs, ext = [], ""
        if cmd_root == "/flow":
            dirs = [os.path.join(d, "flows")
                    for d in (BCODER_DIR, HOME_BCODER_DIR)]
            ext = ".py"
        elif cmd_root == "/proc":
            dirs = [LOCAL_PROC_DIR, PROC_DIR]
            ext = ".py"
        elif cmd_root in ("/script", "/hook"):
            dirs = [SCRIPTS_DIR, GLOBAL_SCRIPTS_DIR]
            ext = ".txt"
        elif cmd_root == "/command":   # its own words first: an exact name is never "fixed"
            return ["list", "help"] + [n for n, _ in _list_command_files()]
        seen: set = set()
        names: list = []
        for d in dirs:
            if not os.path.isdir(d):
                continue
            for f in sorted(os.listdir(d)):
                if f.startswith("_"):
                    continue
                name = f[:-len(ext)] if ext and f.endswith(ext) else f
                if name not in seen and (not ext or f.endswith(ext)):
                    seen.add(name)
                    names.append(name)
        return names

    def _cmd_flow(self, user_input: str):
        """
/flow <name> [args]   Run a flow from .1bcoder/flows/ or ~/.1bcoder/flows/<name>.py.
/flow list            List available flows.
        """
        import importlib.util as _ilu
        parts = user_input.split(None, 2)
        sub = parts[1].strip() if len(parts) > 1 else ""

        def _find_flow(name):
            for d in (os.path.join(BCODER_DIR, "flows"),
                      os.path.join(HOME_BCODER_DIR, "flows")):
                p = os.path.join(d, name + ".py")
                if os.path.isfile(p):
                    return p
            return None

        if not sub or sub == "list":
            dirs = [
                os.path.join(BCODER_DIR, "flows"),
                os.path.join(HOME_BCODER_DIR, "flows"),
            ]
            shown = set()
            for d in dirs:
                if not os.path.isdir(d): continue
                for f in sorted(os.listdir(d)):
                    if f.endswith(".py") and not f.startswith("_") and f not in shown:
                        shown.add(f)
                        spec = _ilu.spec_from_file_location("_flow", os.path.join(d, f))
                        mod  = _ilu.module_from_spec(spec)
                        try:
                            spec.loader.exec_module(mod)
                            doc = (getattr(mod, "run", None) or (lambda:None)).__doc__ or ""
                            desc = doc.strip().splitlines()[0] if doc.strip() else ""
                        except Exception:
                            desc = ""
                        tag = "[local]" if d.startswith(BCODER_DIR) else ("[global]" if d.startswith(HOME_BCODER_DIR) else "")
                        print(f"  {f[:-3]:<20} {desc}  {tag}")
            if not shown:
                print("[flow] no flows found")
            return

        if sub == "help":
            name = parts[2].strip() if len(parts) > 2 else ""
            if not name:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow help <name>"); return
            path = _find_flow(name)
            if not path:
                print(f"[flow] '{name}' not found — use /flow list"); return
            try:
                src = open(path, encoding="utf-8").read()
                import ast as _ast
                doc = _ast.get_docstring(_ast.parse(src)) or ""
                print(doc if doc else f"[flow] '{name}' has no docstring")
            except Exception as e:
                print(f"[flow] could not read {name}: {e}")
            return

        name = sub
        args = parts[2].strip() if len(parts) > 2 else ""
        path = _find_flow(name)
        if not path:
            print(f"[flow] '{name}' not found — use /flow list"); return

        spec = _ilu.spec_from_file_location(f"_flow_{name}", path)
        mod  = _ilu.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception as e:
            print(f"[flow] load error: {e}"); return
        if not hasattr(mod, "run"):
            print(f"[flow] '{name}.py' has no run(chat, args) function"); return
        # a flow asks with the plain input(): while it runs, its approval questions follow
        # the session mode (/yes, Shift+Tab / F2) and the key watcher keeps off its keys
        own_input = _builtins.input
        _builtins.input = _approval_builtin_input
        _APPROVAL.push(False)
        try:
            mod.run(self, args)
        except Exception as e:
            import traceback
            print(f"[flow] runtime error: {e}")
            traceback.print_exc()
        finally:
            _APPROVAL.pop()
            _builtins.input = own_input

    def _translate_activate(self):
        pass  # translation is handled inline in the main loop via translate.json

    def _translate_deactivate(self):
        pass  # translation is handled inline in the main loop via translate.json

    def _translate_autoload(self):
        cfg = self._translate_load_cfg()
        if cfg.get("enabled") and cfg.get("lang"):
            mode = cfg.get("mode", "mini")
            print(f"  [translate] on — {cfg['lang']} ↔ en ({mode})")

    def _cmd_translate(self, user_input: str):
        """
/translate setup [lang:<code>] [mode:online|mini|offline|lm] [host:<url>] [model:<name>] [profile:<name>]
                  All params optional — unspecified ones keep existing values.
/translate on | off | status
/translate last [mode:<m>] [lang:<code>]

Modes: online  = Google Translate — needs internet, not for confidential projects
       mini    = argostranslate — fully local, ~100MB packages per language pair
       offline = NLLB-200 ctranslate2 — fully local, ~2.4GB one-time download → ~600MB after conversion, better quality, no model switch
       lm      = local/remote Ollama — fully private, uses dedicated translation model
Config stored in ~/.1bcoder/translate.json
        """
        parts = user_input.split(None, 3)
        sub = parts[1].lower() if len(parts) > 1 else ""

        if sub == "status":
            cfg = self._translate_load_cfg()
            if not cfg:
                print("[translate] not configured — run /translate setup <lang>")
                return
            mode = cfg.get("mode", "mini")
            print(f"  lang    : {cfg.get('lang', '?')}")
            print(f"  mode    : {mode}")
            if mode == "lm":
                print(f"  lm_host   : {cfg.get('lm_host', 'localhost:11434')}")
                print(f"  lm_model  : {cfg.get('lm_model', 'translategemma:4b')}")
                print(f"  lm_timeout: {cfg.get('lm_timeout', 120)}s")
            print(f"  enabled : {'yes' if cfg.get('enabled') else 'no'}")
            if mode == "online":
                print("  WARNING : online mode sends text to Google servers")
            return

        if sub == "off":
            cfg = self._translate_load_cfg()
            cfg["enabled"] = False
            self._translate_save_cfg(cfg)
            print("[translate] off")
            return

        if sub == "on":
            cfg = self._translate_load_cfg()
            if not cfg.get("lang"):
                print("[translate] no language set — run /translate setup <lang> first")
                return
            cfg["enabled"] = True
            self._translate_save_cfg(cfg)
            mode = cfg.get("mode", "mini")
            print(f"[translate] on — {cfg['lang']} ↔ en ({mode})")
            return

        if sub == "setup":
            raw = " ".join(parts[2:]).strip() if len(parts) > 2 else ""
            if not raw:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /translate setup [lang:uk] [mode:lm] [host:<url>] [model:<name>] [profile:<name>]")
                print("  All parameters optional — unset ones keep existing values from translate.json")
                print("  e.g. /translate setup lang:uk mode:lm host:192.168.0.229:11434 model:translategemma:4b")
                print("       /translate setup host:openai://192.168.0.229:1234")
                print("       /translate setup mode:online")
                return
            # parse key:value tokens (partition on first : to handle colons in values)
            params = {}
            for token in raw.split():
                if ':' in token:
                    k, _, v = token.partition(':')
                    params[k.lower()] = v
            # load existing config and apply only what was provided
            cfg = self._translate_load_cfg()
            if 'lang'    in params: cfg['lang']       = params['lang']
            if 'mode'    in params: cfg['mode']       = params['mode']
            if 'host'    in params: cfg['lm_host']    = params['host']
            if 'model'   in params: cfg['lm_model']   = params['model']
            if 'timeout' in params: cfg['lm_timeout'] = int(params['timeout'])
            if 'profile' in params:
                prof = _load_profile(params['profile'])
                if not prof:
                    print(f"[translate] profile '{params['profile']}' not found")
                    return
                cfg['lm_host']  = prof[0][0]
                cfg['lm_model'] = prof[0][1]
                cfg['mode']     = 'lm'
            cfg['enabled'] = True
            mode = cfg.get('mode', 'online')
            lang = cfg.get('lang', '')
            # install dependencies if mode requires it
            import subprocess as _sp
            if mode == 'online':
                try:
                    import deep_translator  # noqa
                except ImportError:
                    print("[translate] installing deep-translator...")
                    r = _sp.run([sys.executable, "-m", "pip", "install", "deep-translator", "-q"],
                                capture_output=True, text=True)
                    if r.returncode != 0:
                        print(f"[translate] pip failed: {r.stderr.strip()}"); return
                    print("[translate] deep-translator installed")
                print("  WARNING: online mode sends your text to Google servers.")
                print("           Do not use with confidential projects.")
            elif mode == 'mini' and lang:
                try:
                    import argostranslate.translate  # noqa
                except ImportError:
                    print("[translate] installing argostranslate...")
                    r = _sp.run([sys.executable, "-m", "pip", "install", "argostranslate", "-q"],
                                capture_output=True, text=True)
                    if r.returncode != 0:
                        print(f"[translate] pip failed: {r.stderr.strip()}"); return
                    print("[translate] argostranslate installed")
                if 'lang' in params or 'mode' in params:
                    print(f"[translate] downloading packages {lang} ↔ en...")
                    try:
                        import argostranslate.package as _pkg
                        _pkg.update_package_index()
                        available = _pkg.get_available_packages()
                        for fc, tc in [(lang, "en"), ("en", lang)]:
                            try:
                                pkg = next(p for p in available if p.from_code == fc and p.to_code == tc)
                                print(f"  {fc} → {tc} ...")
                                _pkg.install_from_path(pkg.download())
                                print(f"  OK")
                            except StopIteration:
                                print(f"  WARNING: {fc}→{tc} not found in index")
                    except Exception as e:
                        print(f"[translate] error: {e}"); return
            elif mode == 'offline':
                _NLLB_DIR = os.path.join(os.path.expanduser("~"), ".1bcoder", "nllb-200")
                for pkg_name in ("ctranslate2", "sentencepiece"):
                    try:
                        __import__(pkg_name)
                    except ImportError:
                        print(f"[translate] installing {pkg_name}...")
                        r = _sp.run([sys.executable, "-m", "pip", "install", pkg_name, "-q"],
                                    capture_output=True, text=True)
                        if r.returncode != 0:
                            print(f"[translate] pip failed: {r.stderr.strip()}"); return
                        print(f"[translate] {pkg_name} installed")
                if not os.path.isdir(_NLLB_DIR):
                    print("[translate] downloading NLLB-200-distilled-600M (~2.4 GB, converts to ~600 MB after int8 conversion)...")
                    print("  This is a one-time download. Stored in ~/.1bcoder/nllb-200/")
                    try:
                        from huggingface_hub import snapshot_download
                    except ImportError:
                        r = _sp.run([sys.executable, "-m", "pip", "install", "huggingface_hub", "-q"],
                                    capture_output=True, text=True)
                        if r.returncode != 0:
                            print(f"[translate] pip failed: {r.stderr.strip()}"); return
                        from huggingface_hub import snapshot_download
                    import ctranslate2
                    ct2_dir = os.path.join(os.path.expanduser("~"), ".1bcoder", "nllb-200-hf")
                    snapshot_download("facebook/nllb-200-distilled-600M", local_dir=ct2_dir)
                    print("[translate] converting to ctranslate2 format...")
                    ctranslate2.converters.TransformersConverter(ct2_dir).convert(_NLLB_DIR, quantization="int8")
                    import shutil as _sh
                    _sp_src = os.path.join(ct2_dir, "sentencepiece.bpe.model")
                    _sp_dst = os.path.join(_NLLB_DIR, "sentencepiece.bpe.model")
                    _sh.copy2(_sp_src, _sp_dst)
                    if not os.path.isfile(_sp_dst):
                        print(f"[translate] WARNING: failed to copy sentencepiece model to {_sp_dst}")
                        print(f"  Copy manually: {_sp_src}  →  {_sp_dst}")
                    else:
                        print("[translate] NLLB model ready")
                        _sh.rmtree(ct2_dir, ignore_errors=True)
                        print(f"[translate] removed source download (~2.4 GB freed)")
                else:
                    print(f"[translate] NLLB model already at {_NLLB_DIR}")
            self._translate_save_cfg(cfg)
            # show summary
            print(f"[translate] saved — {lang or '?'} ↔ en ({mode})")
            if mode == 'lm':
                print(f"  host    : {cfg.get('lm_host',  'localhost:11434')}")
                print(f"  model   : {cfg.get('lm_model', 'translategemma:4b')}")
                print(f"  timeout : {cfg.get('lm_timeout', 120)}s")
            return

        if sub == "last":
            if not self.last_reply:
                print("[translate] no reply to translate yet")
                return
            cfg = self._translate_load_cfg()
            mode = cfg.get("mode", "online")
            lang = cfg.get("lang", "")
            tokens = " ".join(parts[2:]).split() if len(parts) > 2 else []
            i = 0
            while i < len(tokens):
                tok = tokens[i]
                if ":" in tok:
                    k, _, v = tok.partition(":")
                    if k == "mode": mode = v
                    elif k == "lang": lang = v
                elif tok in ("online", "mini", "offline", "lm"):
                    mode = tok
                elif tok == "lang" and i + 1 < len(tokens):
                    lang = tokens[i + 1]
                    i += 1
                elif tok == "mode" and i + 1 < len(tokens):
                    mode = tokens[i + 1]
                    i += 1
                i += 1
            if not lang:
                print("[translate] no language set — run /translate setup <lang> first")
                return
            print(f"[translate] en → {lang} ({mode})...")
            translated = self._translate_run(self.last_reply, "en", lang, mode=mode)
            self.last_translated_reply = translated
            print(f"\n{_LBLUE}─── {lang.upper()} ───{_R}")
            if translated:
                print(translated)
            else:
                print("[translate] translation returned empty result — check language code or network")
            return

        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /translate setup [lang:uk] [mode:lm] [host:<url>] [model:<name>] [profile:<name>]")
        print("       /translate on | off | status")
        print("       /translate last [mode:<m>] [lang:<code>]")

    # ── /proc ───────────────────────────────────────────────────────────────

    def _cmd_proc(self, user_input: str):
        parts = user_input.split(None, 2)
        sub   = parts[1] if len(parts) > 1 else ""
        rest  = parts[2].strip() if len(parts) > 2 else ""

        if sub == "list":
            import ast as _ast
            active_names = {p.split()[0] for p in self._proc_active}
            all_files: dict[str, str] = {}
            for d in (LOCAL_PROC_DIR, PROC_DIR):
                if os.path.isdir(d):
                    for f in os.listdir(d):
                        if f.endswith(".py") and f not in all_files:
                            all_files[f] = os.path.join(d, f)
            if not all_files:
                print("[proc] no processors found — use /proc new <name> to create one")
                return
            for f in sorted(all_files):
                name_no_ext = f[:-3]
                marker = " *" if name_no_ext in active_names or f in active_names else ""
                try:
                    src = open(all_files[f], encoding="utf-8").read()
                    doc = _ast.get_docstring(_ast.parse(src)) or ""
                    first = doc.strip().splitlines()[0] if doc.strip() else ""
                    # strip leading "procname — " or "procname: " prefix if present
                    for sep in (" — ", " - ", ": "):
                        if first.lower().startswith(name_no_ext.lower() + sep):
                            first = first[len(name_no_ext) + len(sep):]
                            break
                except Exception:
                    first = ""
                tag = " [local]" if all_files[f].startswith(LOCAL_PROC_DIR) else ""
                print(f"  {name_no_ext:<22} {first}{marker}{tag}")

        elif sub == "help":
            name = rest.split()[0] if rest else ""
            if not name:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proc help <name>"); return
            fname = name if name.endswith(".py") else name + ".py"
            path = next((os.path.join(d, fname) for d in (LOCAL_PROC_DIR, PROC_DIR)
                         if os.path.isfile(os.path.join(d, fname))), None)
            if not path:
                print(f"[proc] '{name}' not found — use /proc list"); return
            try:
                import ast as _ast
                src = open(path, encoding="utf-8").read()
                doc = _ast.get_docstring(_ast.parse(src)) or ""
                print(doc if doc else f"[proc] '{name}' has no docstring")
            except Exception as e:
                print(f"[proc] could not read {name}: {e}")

        elif sub == "run":
            if not rest:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proc run <name> [-f <file>]")
                return
            # parse optional -f <file> flag
            file_input = None
            tokens = rest.split()
            if "-f" in tokens:
                fi = tokens.index("-f")
                if fi + 1 < len(tokens):
                    fpath = tokens[fi + 1]
                    fpath = fpath if os.path.isabs(fpath) else os.path.join(WORKDIR, fpath)
                    try:
                        with open(fpath, encoding="utf-8", errors="replace") as fh:
                            file_input = fh.read()
                    except OSError as e:
                        _err(f"[proc] cannot read file: {e}")
                        return
                    tokens = tokens[:fi] + tokens[fi + 2:]
                    rest = " ".join(tokens)
            self._run_proc(rest, auto=False, input_text=file_input)

        elif sub in ("on", "before", "gate", "postaction"):
            # /proc on <name>               — after each reply
            # /proc before on <name>        — before each LLM call
            # /proc gate on <name>          — PASS/FAIL gate before ACTIONs
            # /proc gate postaction on <name> — PASS/FAIL gate after ACTIONs executed
            if sub in ("before", "gate"):
                # expect: /proc before on <name> or /proc gate on <name> [or /proc gate postaction on <name>]
                rest_parts = rest.split(None, 1)
                if rest_parts[0] == "postaction" and len(rest_parts) > 1:
                    sub = "postaction"
                    rest = rest_parts[1]
                    rest_parts = rest.split(None, 1)
                if rest_parts[0] != "on" or len(rest_parts) < 2:
                    print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: /proc {sub} on <name> [args...]")
                    return
                rest = rest_parts[1]
            target_list = (self._proc_before      if sub == "before"
                           else self._proc_gates_post if sub == "postaction"
                           else self._proc_gates   if sub == "gate"
                           else self._proc_active)
            label_str   = ("before each LLM call"          if sub == "before"
                           else "gate postaction (after ACTIONs)" if sub == "postaction"
                           else "gate (PASS/FAIL before ACTIONs)" if sub == "gate"
                           else "after every reply")
            try:
                _rest_parts = shlex.split(rest)
            except ValueError:
                _rest_parts = rest.split()
            name_part = _rest_parts[0]
            extra_args = _rest_parts[1:]
            fname = name_part if name_part.endswith(".py") else name_part + ".py"
            path = next((os.path.join(d, fname) for d in (LOCAL_PROC_DIR, PROC_DIR)
                         if os.path.isfile(os.path.join(d, fname))), None)
            if not path:
                print(f"[proc] not found: {fname}")
                return
            if rest not in target_list:
                target_list.append(rest)
            suffix = f" {' '.join(extra_args)}" if extra_args else ""
            print(f"[proc] persistent: {name_part}{suffix} ({label_str})")

        elif sub == "off":
            all_lists = [self._proc_active, self._proc_before, self._proc_gates, self._proc_gates_post]
            if not any(all_lists):
                print("[proc] no persistent processors active")
            elif rest:
                removed = []
                for lst in all_lists:
                    to_remove = [p for p in lst if p.split()[0] == rest]
                    for p in to_remove:
                        lst.remove(p)
                        removed.append(p)
                if removed:
                    print(f"[proc] stopped: {rest}")
                else:
                    print(f"[proc] not active: {rest}")
            else:
                names = [p.split()[0] for lst in all_lists for p in lst]
                print(f"[proc] stopped: {', '.join(names)}")
                self._proc_active      = []
                self._proc_before      = []
                self._proc_gates       = []
                self._proc_gates_post  = []

        elif sub == "new":
            name = rest or self._prompt_input("  processor name:")
            if not name:
                print("[cancelled]")
                return
            name = name.strip()
            if not name.endswith(".py"):
                name += ".py"
            os.makedirs(PROC_DIR, exist_ok=True)
            path = os.path.join(PROC_DIR, name)
            if os.path.exists(path):
                print(f"[proc] already exists: {path}")
                return
            template = (
                "import sys, re\n\n"
                "reply = sys.stdin.read()\n\n"
                "# --- your logic here ---\n"
                "# print key=value lines to expose params\n"
                "# print ACTION: /command  to trigger a follow-up command\n"
                "# exit with sys.exit(1) to signal failure\n\n"
                "print(reply[:200])  # replace with real logic\n"
            )
            with open(path, "w", encoding="utf-8") as f:
                f.write(template)
            print(f"[proc] created: {path}")

        elif sub == "" or sub == "proc":
            any_active = self._proc_active or self._proc_before or self._proc_gates or self._proc_gates_post
            if any_active:
                for p in self._proc_active:
                    print(f"[proc] active (after reply): {p}")
                for p in self._proc_before:
                    print(f"[proc] before (before call): {p}")
                for p in self._proc_gates:
                    print(f"[proc] gate (before ACTIONs): {p}")
                for p in self._proc_gates_post:
                    print(f"[proc] gate postaction (after ACTIONs): {p}")
            else:
                print("[proc] no persistent processor active")

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proc list | help <name> | run <name> | on <name> | off | new <name>")

    # ── /jev ────────────────────────────────────────────────────────────────────
    # Decision models (Ollama /v1/systemone): LLM generates -> jev perceives ->
    # Python decides. Adapter lives in jev.py; see concepts/JEV.md (simrgl repo).

    _JEV_QUESTION_RE = re.compile(r'^/jev\s+["“«](.+?)["”»]\s*(?:options:\s*(.+))?$', re.S)

    def _jev_settings(self) -> dict:
        """jev settings with host resolved (jev host, else the main host)."""
        jev = _jev()
        s = jev.load_settings()
        if not (s.get("host") or "").strip() and self.provider == "openai":
            raise jev.JevConfigError(
                "main host is OpenAI-compatible — /v1/systemone needs an Ollama host: "
                "/jev param host localhost:11434")
        s["host"] = jev.resolve_host(s, self.base_url)
        return s

    def _jev_state(self) -> str:
        return self._last_output or self.last_reply or ""

    @staticmethod
    def _jev_out(line: str = "", color: str = ""):
        """print() that survives cp1251/cp1252 consoles (Cyrillic rubric text)."""
        s = f"{color}{line}{_R}" if color else line
        try:
            print(s)
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(s.encode(enc, errors="replace").decode(enc, errors="replace"))

    def _jev_print(self, result: dict):
        jev = _jev()
        for i, line in enumerate(jev.format_table(result)):
            if i == 0:
                self._jev_out(line, _GREEN if result.get("passed") else _RED)
            elif line.lstrip().startswith("FAIL"):
                self._jev_out(line, _RED)
            elif line.lstrip().startswith("jev unavailable"):
                self._jev_out(line, _YELL)
            else:
                self._jev_out(line)

    def _jev_load_rubric(self, key: str, interactive: bool = True) -> dict:
        """Load a rubric, filling {{name}} placeholders from /var.

        Like /script: a set var is used silently; a missing one is asked for
        (interactive) and saved into session vars. Non-interactive callers
        (watch/gate bindings) get a JevConfigError naming what is missing."""
        jev = _jev()
        scope, name, path, raw = jev.read_rubric(key, WORKDIR)
        if interactive:
            for k in jev.rubric_params(raw):
                if not self._vars.get(k):   # missing or NaN sentinel
                    value = self._prompt_input(f"  {k} = ? ")
                    if value:
                        self._vars[k] = value
        return jev.normalize_rubric(raw, name, path, scope, params=self._vars)

    def _jev_resolve_rubric_name(self, key: str) -> str:
        """Rubric number or name -> canonical rubric name (file stem)."""
        return _jev().resolve_rubric(key, WORKDIR)[1]

    def _jev_bound(self, entry: str, input_text: str | None = None) -> str:
        """Run a jev:<rubric>[ --gate] binding from the /proc lists.

        watch -> prints a one-line verdict, returns "" (never FAIL: lines — the
        agent loop treats FAIL: from watch procs as failures too).
        gate  -> returns FAIL: lines (empty = PASS); regex failure skips the model."""
        jev = _jev()
        parts = entry.split()
        rname = parts[0][len("jev:"):]
        gate = "--gate" in parts[1:]
        tag = f"[jev:{rname}{' gate' if gate else ''}]"
        state = input_text or self.last_reply
        if not state:
            return ""
        try:
            settings = self._jev_settings()
            # values are read from /var on every run, so a changed {{task}} is followed
            rubric = self._jev_load_rubric(rname, interactive=False)
            result = jev.run_rubric(state, rubric, settings, short_circuit=gate)
        except jev.JevConfigError as e:
            self._jev_out(f"{tag} config error: {e}", _RED)
            return f"FAIL: {rname} — jev config error: {e}" if gate else ""
        except Exception as e:
            self._jev_out(f"{tag} error: {type(e).__name__}: {e}", _RED)
            if gate:
                try:
                    on_error = jev.load_settings().get("on_error", "fail")
                except Exception:
                    on_error = "fail"
                if on_error == "fail":
                    return f"FAIL: {rname} — jev error: {e}"
            return ""
        failed = [c["id"] for c in result["criteria"] if c.get("passed") is False]
        if result.get("error"):
            self._jev_out(f"{tag} jev unavailable: {result['error']} "
                          f"(on_error={result.get('on_error')})", _YELL)
        if result.get("passed"):
            self._jev_out(f"{_DIM}{tag} PASS ({len(result['criteria'])} criteria){_R}")
        else:
            self._jev_out(f"{tag} not passed: {', '.join(failed) or 'jev unavailable'}", _YELL)
        if gate:
            return "\n".join(jev.fail_lines(result))
        return ""

    def _cmd_jev(self, user_input: str):
        jev = _jev()
        text = user_input.strip()
        parts = text.split()
        sub = parts[1] if len(parts) > 1 else ""
        try:
            # ── quick question ────────────────────────────────────────────────
            m = self._JEV_QUESTION_RE.match(text)
            if m:
                question = m.group(1).strip()
                options = [o.strip() for o in (m.group(2) or "").split(",") if o.strip()]
                state = self._jev_state()
                if not state:
                    self._jev_out("[jev] error: nothing to judge — no last output or reply yet", _RED)
                    return
                res = jev.ask(state, question, options, self._jev_settings())
                if res["kind"] == "noul":
                    verdict = "yes" if res["passed"] else "no"
                    self._jev_out(f"[jev] {question}", _CYAN)
                    self._jev_out(f"  {verdict}  p(true)={res['value']:.3f}  "
                                  f"(threshold {jev.load_settings().get('threshold')})",
                                  _GREEN if res["passed"] else _YELL)
                else:
                    self._jev_out(f"[jev] {question}", _CYAN)
                    conf = res.get("confidence")
                    self._jev_out(f"  -> {res['value']}" + (f"  (confidence {conf:.2f})" if conf is not None else ""),
                                  _GREEN)
                    probs = res.get("probabilities") or {}
                    for k, p in sorted(probs.items(), key=lambda kv: -(kv[1] or 0)):
                        self._jev_out(f"     {k:<20} {p:.3f}")
                return
            if text.startswith('/jev "') or text.startswith("/jev “"):
                print('NOT DONE - WRONG COMMAND FORMAT\nusage: /jev "<question>" [options: a, b, c]')
                return

            if sub in ("", "help"):
                self._cmd_help("/help jev")

            elif sub == "list":
                rubrics = jev.list_rubrics(WORKDIR)
                if not rubrics:
                    print("[jev] no rubrics — add .yaml files to .1bcoder/rubrics/ or ~/.1bcoder/rubrics/")
                    return
                bound = {p.split()[0][4:] for lst in (self._proc_active, self._proc_gates)
                         for p in lst if p.startswith("jev:")}
                for i, (scope, name, path) in enumerate(rubrics, 1):
                    try:
                        r = jev.normalize_rubric(jev._read_rubric_file(path), name, path, scope)
                        desc = f"{r['description']}  [{len(r['criteria'])} criteria]"
                        if r["params"]:
                            desc += "  {{" + "}} {{".join(r["params"]) + "}}"
                    except jev.JevConfigError as e:
                        desc = f"(invalid: {e})"
                    mark = " *" if name in bound else ""
                    self._jev_out(f"  {i:>2}. {scope}: {name:<20} {desc}{mark}")

            elif sub == "show":
                if len(parts) < 3:
                    print("NOT DONE - WRONG COMMAND FORMAT\nusage: /jev show <rubric|N>"); return
                scope, name, path, raw = jev.read_rubric(parts[2], WORKDIR)
                r = jev.normalize_rubric(raw, name, path, scope)   # placeholders as written
                settings = jev.load_settings()
                self._jev_out(f"[jev] {r['name']}  ({r['path']})", _CYAN)
                if r["title"] != r["name"]:
                    self._jev_out(f"  name: {r['title']}")
                if r["description"]:
                    self._jev_out(f"  {r['description']}")
                if r["params"]:
                    vals = "  ".join(f"{k}={self._vars[k]!r}" if self._vars.get(k) else f"{k}=?"
                                     for k in r["params"])
                    self._jev_out(f"  params: {vals}")
                thr_r = r["threshold"]
                self._jev_out(f"  threshold: {thr_r if thr_r is not None else str(settings.get('threshold')) + ' (/jev param)'}"
                              + (f"   split: {r['split']!r} (not applied yet)" if r.get("split") else ""))
                for c in r["criteria"]:
                    thr = c["threshold"] if c["threshold"] is not None else (
                        thr_r if thr_r is not None else settings.get("threshold"))
                    if c["kind"] == "regex":
                        head = f"regex  fail_if:{c['fail_if']}" + (f" flags:{c['flags']}" if c["flags"] else "")
                        self._jev_out(f"  - {c['id']:<20} {head}")
                        self._jev_out(f"      pattern: {c['pattern']}")
                    else:
                        extra = ""
                        if c["kind"] == "noul" and not c.get("pass_when", True):
                            extra = "  pass_when:false"
                        if c["kind"] == "choice" and c.get("pass"):
                            extra = f"  pass:{c['pass']}"
                        self._jev_out(f"  - {c['id']:<20} {c['kind']}  threshold:{thr}{extra}")
                        self._jev_out(f"      {c['instructions']}")
                        if c["kind"] == "score":
                            for j, lv in enumerate(c["levels"]):
                                self._jev_out(f"        {j}. {lv}")
                        elif c["kind"] == "choice":
                            for k, v in c["levels"].items():
                                self._jev_out(f"        {k}: {v or ''}")
                        elif c.get("criteria"):
                            for k, v in c["criteria"].items():
                                self._jev_out(f"        {k}: {v}")
                    if c.get("message"):
                        self._jev_out(f"      message: {c['message']}", _DIM)

            elif sub == "model":
                self._cmd_jev_model(parts[2:])

            elif sub == "param":
                path = jev.SETTINGS_FILE
                if len(parts) == 3 and parts[2] == "clear":
                    jev.save_settings(dict(jev.DEFAULTS))
                    self._jev_out("[jev] params reset to defaults — set a model again: /jev model set <name|N>", _GREEN)
                    return
                if len(parts) < 3:
                    s = jev.load_settings()
                    self._jev_out(f"[jev] params  ({path}{'' if os.path.isfile(path) else ', not saved yet'})", _CYAN)
                    for k in jev.DEFAULTS:
                        v = s.get(k)
                        note = ""
                        if k == "host" and not v:
                            note = f"  (main host: {self.base_url})"
                        if k == "model" and not v:
                            note = "  (not set — /jev model list, /jev model set <name|N>)"
                        self._jev_out(f"  {k:<11} {v!r}{note}")
                    return
                key = parts[2]
                raw = text.split(None, 3)[3] if len(parts) > 3 else ""
                value = jev.coerce_setting(key, raw)
                s = jev.load_settings()
                s[key] = value
                jev.save_settings(s)
                self._jev_out(f"[jev] {key} = {value!r}", _GREEN)

            elif sub in ("on", "gate"):
                gate = sub == "gate"
                rest = parts[2:]
                if gate:
                    if not rest or rest[0] != "on" or len(rest) < 2:
                        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /jev gate on <rubric|N>"); return
                    rest = rest[1:]
                if not rest:
                    print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: /jev {'gate on' if gate else 'on'} <rubric|N>"); return
                # asks for missing {{params}} now; the binding re-reads /var on each run
                r = self._jev_load_rubric(rest[0])
                if any(c["kind"] != "regex" for c in r["criteria"]):
                    s = self._jev_settings()
                    if not (s.get("model") or "").strip():
                        raise jev.JevConfigError(
                            "no decision model set — run /jev model list, then /jev model set <name|N>")
                entry = f"jev:{r['name']}" + (" --gate" if gate else "")
                target = self._proc_gates if gate else self._proc_active
                if entry not in target:
                    target.append(entry)
                label = "gate (FAIL: lines before ACTIONs)" if gate else "watch (after every reply)"
                self._jev_out(f"[jev] {r['name']} bound — {label}", _GREEN)

            elif sub == "off":
                all_lists = [self._proc_active, self._proc_before, self._proc_gates, self._proc_gates_post]
                target = None
                if len(parts) > 2:
                    try:
                        target = self._jev_resolve_rubric_name(parts[2])
                    except jev.JevConfigError:
                        target = parts[2]
                removed = []
                for lst in all_lists:
                    for p in [p for p in lst if p.startswith("jev:")
                              and (target is None or p.split()[0] == f"jev:{target}")]:
                        lst.remove(p)
                        removed.append(p)
                if removed:
                    self._jev_out(f"[jev] unbound: {', '.join(removed)}", _GREEN)
                else:
                    print(f"[jev] no jev bindings{' for ' + target if target else ''}")

            else:
                # /jev <rubric|N> [extra tokens]
                rkey = parts[1]
                # key=value args set {{key}} like /script run k=v (and persist into /var)
                extra = []
                rest = text.split(None, 2)[2] if len(parts) > 2 else ""
                try:
                    toks = shlex.split(rest)
                except ValueError:
                    toks = rest.split()
                for tok in toks:
                    k, eq, v = tok.partition("=")
                    if eq and re.fullmatch(r"\w+", k):
                        self._vars[k] = v
                    else:
                        extra.append(tok)
                if extra:
                    self._jev_out(f"[jev] ignoring extra arguments (split:/threshold: not implemented yet): {' '.join(extra)}", _YELL)
                r = self._jev_load_rubric(rkey)
                state = self._jev_state()
                if not state:
                    self._jev_out("[jev] error: nothing to judge — no last output or reply yet", _RED)
                    return
                settings = self._jev_settings() if any(c["kind"] != "regex" for c in r["criteria"]) \
                    else jev.load_settings()
                result = jev.run_rubric(state, r, settings)
                self._jev_print(result)
        except _jev().JevConfigError as e:
            self._jev_out(f"[jev] {e}", _RED)
        except _jev().JevError as e:
            self._jev_out(f"[jev] decision model unavailable: {e}", _RED)

    def _cmd_jev_model(self, args: list):
        jev = _jev()
        sub = args[0] if args else ""
        settings = self._jev_settings()
        host = settings["host"]
        if sub == "":
            name = (settings.get("model") or "").strip()
            if not name:
                self._jev_out("[jev] no decision model set — /jev model list, then /jev model set <name|N>", _YELL)
                return
            self._jev_out(f"[jev] model: {name}  (host {host})", _CYAN)
            info = jev.show_model(host, name)
            det = info.get("details") or {}
            caps = info.get("capabilities")
            ctx = next((v for k, v in (info.get("model_info") or {}).items()
                        if k.endswith(".context_length")), None)
            for label, val in (("family", det.get("family")), ("parameters", det.get("parameter_size")),
                               ("quantization", det.get("quantization_level")), ("context", ctx),
                               ("capabilities", ", ".join(caps) if isinstance(caps, list) else None)):
                if val:
                    self._jev_out(f"  {label:<13} {val}")
            if isinstance(caps, list) and "decision" not in caps:
                self._jev_out("  warning: this model does not report the 'decision' capability", _YELL)
        elif sub == "list":
            models = jev.decision_models(jev.list_models(host))
            current = (settings.get("model") or "").strip()
            if not models:
                print(f"[jev] no decision models on {host} — e.g. ollama pull tev1:0.8b")
                return
            self._jev_out(f"[jev] decision models on {host}", _CYAN)
            for i, mdl in enumerate(models, 1):
                det = mdl.get("details") or {}
                info = " ".join(x for x in (det.get("parameter_size"), det.get("quantization_level")) if x)
                unv = "  (unverified)" if mdl["decision"] is None else ""
                mark = " *" if mdl["name"] == current else ""
                self._jev_out(f"  {i:>2}. {mdl['name']:<28} {info}{unv}{mark}")
        elif sub == "set":
            if len(args) < 2:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /jev model set <name|N>"); return
            key = args[1]
            try:
                models = jev.list_models(host)
            except jev.JevError as e:
                if key.isdigit():
                    raise
                self._jev_out(f"[jev] cannot verify model ({e}) — saving anyway", _YELL)
                models = None
            if models is not None:
                dec = jev.decision_models(models)
                if key.isdigit():
                    i = int(key)
                    if not 1 <= i <= len(dec):
                        raise jev.JevConfigError(f"no decision model #{i} — /jev model list shows {len(dec)}")
                    key = dec[i - 1]["name"]
                else:
                    found = next((m for m in models if m["name"] == key), None) \
                        or next((m for m in models if m["name"] == key + ":latest"), None)
                    if not found:
                        raise jev.JevConfigError(f"model '{key}' not found on {host} — /jev model list")
                    if found["decision"] is False:
                        raise jev.JevConfigError(f"'{found['name']}' is not a decision model "
                                                 f"(no 'decision' capability) — /jev model list")
                    key = found["name"]
            s = jev.load_settings()
            s["model"] = key
            jev.save_settings(s)
            self._jev_out(f"[jev] model = {key}  (saved to {jev.SETTINGS_FILE})", _GREEN)
        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /jev model | /jev model list | /jev model set <name|N>")

    # ── /loop ───────────────────────────────────────────────────────────────────
    # Stream from anything (dir / file / last output / a command), act on every
    # element with a fresh context: radogast -> jev -> llm. Pure helpers live in
    # loop_stream.py; see concepts/LOOP.md (simrgl repo).

    # cmd: sources must be read-only and non-interactive
    _LOOP_BLOCKED_ROOTS = frozenset({
        "/loop", "/exit", "/clear", "/model", "/host", "/profile", "/switch",
        "/fix", "/write", "/script", "/prompt", "/text", "/team", "/parallel",
        "/agent", "/ask", "/ctx", "/config", "/alias", "/hook", "/bkup", "/mkdir",
    })
    _LOOP_BLOCKED_PREFIXES = ("/edit", "/insert", "/patch", "/fim", "/save")
    _LOOP_JEV_MAX_TOKENS = 1500

    def _loop_capture_cmd(self, cmd: str) -> str:
        """Run a slash command and return its output as text, without touching
        the conversation: the text offered to _confirm (ctx_add) wins, then a
        changed $ (e.g. /run, /rag), then the printed output (ANSI-stripped)."""
        ls = _loop_stream()
        cmd = (cmd or "").strip()
        if not cmd.startswith("/"):
            raise ls.LoopError('cmd: needs a slash command, e.g. cmd:"/find mcp -c"')
        roots = {cmd.split()[0]}
        try:
            roots.add(self._expand_alias(cmd).split()[0])
        except Exception:
            pass
        for r in list(roots):
            fixed = _fuzzy_fix(r, _KNOWN_CMDS + list(self._aliases.keys()), cutoff=0.65)
            if fixed:
                roots.add(fixed)
        for r in roots:
            if r in self._LOOP_BLOCKED_ROOTS or r.startswith(self._LOOP_BLOCKED_PREFIXES):
                raise ls.LoopError(f"cmd: {r} is not allowed as a /loop source "
                                   f"(it edits files, changes the session or runs an agent)")
            if r not in _KNOWN_CMDS and r not in self._aliases and self._find_agent_def(r[1:]):
                raise ls.LoopError(f"cmd: {r} is a named agent — not allowed as a /loop source")

        offers: list = []
        n0 = len(self.messages)
        last0 = self._last_output
        saved = (self._confirm, self._auto_apply, sys.stdin)
        self._confirm = lambda prompt, ctx_add="", **kw: (offers.append(ctx_add) if ctx_add else None, False)[1]
        self._auto_apply = True
        sys.stdin = _LoopNoInput()
        tee = _Tee()
        try:
            with tee:
                self._route(cmd, auto=True)
        except EOFError:
            raise ls.LoopError(f"cmd: {cmd} needs interactive input — not usable as a /loop source")
        except SystemExit:
            pass
        finally:
            self._confirm, self._auto_apply, sys.stdin = saved
            del self.messages[n0:]      # undo /rag, /visual, /ls, /run ... appends
        if offers:
            return "\n\n".join(offers)
        if self._last_output and self._last_output != last0:
            return self._last_output
        return _ANSI_ANY_RE.sub("", _strip_ui_separators(tee.getvalue())).strip()

    def _loop_llm(self, el, prompt: str, ctx_n: int):
        """One fresh-context model call for one element; never touches self.messages.
        Returns the reply, "" on a request error, None on Ctrl+C."""
        msgs = []
        if self._role:
            msgs.append({"role": "system", "content": self._role})
        if ctx_n:
            hist = [m for m in self.messages if m.get("role") in ("user", "assistant")][-ctx_n:]
            msgs += [{"role": m["role"], "content": m.get("content") or ""} for m in hist]
        msgs.append({"role": "user", "content":
                     f"{prompt}\n[element {el.index} of {el.total} — {el.crumb}]\n---\n{el.text}"})
        return self._stream_chat(msgs)

    def _loop_jev(self, el, spec: str, is_question: bool, rubric, settings) -> dict:
        """jev verdict for one element: a rubric (run_rubric) or a quoted yes/no question (ask)."""
        jev = _jev()
        if is_question:
            r = jev.ask(el.text, spec, None, settings)
            return {"question": r["question"], "kind": "noul", "value": r["value"],
                    "confidence": r.get("confidence"), "passed": r["passed"]}
        return jev.run_rubric(el.text, rubric, settings)

    @staticmethod
    def _loop_verdict(rec: dict) -> str:
        if rec.get("error"):
            return f"ERROR {rec['error']}"
        bits = []
        j = rec.get("jev")
        if isinstance(j, dict):
            v = "PASS" if j.get("passed") else "FAIL"
            if "criteria" in j:
                crits = j["criteria"]
                failed = [c["id"] for c in crits if c.get("passed") is False]
                bits.append(f"{v} {len(crits) - len(failed)}/{len(crits)}"
                            + (f" ({', '.join(failed)})" if failed else ""))
            else:
                bits.append(f"{v} {j.get('value', 0):.2f}")
        rg = rec.get("rg")
        if rg:
            s = f"sim {rg['sim']:.2f}"
            if rg.get("oos"):
                s += " out-of-scope: " + ",".join(sorted(rg["oos"]))
            bits.append(s)
        return "  ".join(bits) or "ok"

    def _cmd_loop(self, user_input: str):
        ls = _loop_stream()
        arg_s = user_input.strip()[len("/loop"):].strip()
        if arg_s in ("", "help", "-h", "--help"):
            self._cmd_help("/help loop")
            return
        try:
            self._loop_run(arg_s)
        except ls.LoopError as e:
            self._jev_out(f"[loop] {e}", _RED)
        except _jev().JevConfigError as e:
            self._jev_out(f"[loop] jev: {e}", _RED)

    def _loop_run(self, arg_s: str):
        ls = _loop_stream()
        a = ls.parse_loop_args(arg_s)
        for k in ("path", "out", "radogast"):
            if a.get(k):
                a[k] = os.path.expanduser(a[k])
        sig = ls.action_sig(a)

        # ── source ────────────────────────────────────────────────────────────
        src = a["source"]
        if src == "dir":
            sources = ls.collect_dir(a["path"], a["glob"], a["recursive"], WORKDIR)
            if not sources:
                raise ls.LoopError(f"no text files in {a['path']}"
                                   + (f" matching {a['glob']}" if a["glob"] else ""))
        elif src == "file":
            p = a["path"]
            if not os.path.isfile(p):
                raise ls.LoopError(f"file not found: {p}")
            text = ls.read_text(p)
            if text is None:
                raise ls.LoopError(f"binary file: {p}")
            sources = [(ls.make_id_base(p, WORKDIR), text)]
        elif src == "last":
            text = self._last_output or self.last_reply or ""
            if not text.strip():
                raise ls.LoopError("nothing in $ yet — run a command or ask the model first")
            sources = [(f"last@{ls.sha8(text)}", text)]
        else:
            text = self._loop_capture_cmd(a["cmd"])
            if not text.strip():
                raise ls.LoopError(f"cmd: {a['cmd']} produced no output")
            sources = [(f"cmd@{ls.sha8(text)}", text)]

        max_tokens = a["max_tokens"] or max(256, self.num_ctx // 2)
        if a["jev"] and not a["max_tokens"]:
            # System One rejects any prompt over 2050 tokens (state + one question,
            # never truncated; verified for tev1:0.8b and tev1:4b on Ollama 0.35).
            # The estimate is rough, so keep a margin for the question text.
            max_tokens = min(max_tokens, self._LOOP_JEV_MAX_TOKENS)
        elements = ls.build_elements(sources, a["cutter"], max_tokens)
        if not elements:
            raise ls.LoopError("the source produced no elements")
        self._jev_out(f"[loop] {len(elements)} element(s) from {len(sources)} source(s)", _CYAN)
        if not (a["llm"] or a["jev"] or a["radogast"]):
            self._jev_out("[loop] no action (--llm / --jev / --radogast) — elements are only listed", _YELL)

        # ── jev setup (config errors abort before the first element) ──────────
        jev = _jev()
        rubric = settings = None
        if a["jev"]:
            if a["jev_is_question"]:
                needs_model = True
            else:
                # {{params}} are asked once, before the first element
                rubric = self._jev_load_rubric(a["jev"])
                needs_model = any(c["kind"] != "regex" for c in rubric["criteria"])
            settings = self._jev_settings() if needs_model else jev.load_settings()
            if needs_model and not (settings.get("model") or "").strip():
                raise jev.JevConfigError("no decision model set — run /jev model list, then /jev model set <name|N>")

        # ── resume ────────────────────────────────────────────────────────────
        jl = None
        todo = elements
        if a["out"]:
            jl = ls.jsonl_path(a["out"])
            if a["fresh"] and os.path.isfile(jl):
                os.remove(jl)
            sigs = ls.log_sigs(jl)
            if sigs and sigs != {sig}:
                raise ls.LoopError(f"{jl} was written by a different action (prompt, rubric, cutter, "
                                   f"keep, ctx or radogast target changed) — add --fresh to start over, "
                                   f"or use another --out")
            done = ls.read_done_ids(jl)
            todo = [e for e in elements if e.id not in done]
            if len(todo) < len(elements):
                self._jev_out(f"[loop] resuming: {len(elements) - len(todo)} already in {jl}, "
                              f"{len(todo)} to go", _CYAN)

        # ── radogast: embed goal + every element once ─────────────────────────
        rg_by_id, rg_state = {}, None
        if a["radogast"]:
            target, cfg = ls.rg_load(a["radogast"])
            texts = [e.text for e in elements]
            self._jev_out(f"[loop] radogast: embedding {len(texts)} element(s) "
                          f"({cfg.get('embedding_model')})", _DIM)
            try:
                goal_vec, vecs = ls.rg_embed(texts, target, cfg)
            except ls.LoopError:
                raise
            except Exception as e:
                raise ls.LoopError(f"radogast embedding failed: {type(e).__name__}: {e}")
            for e, s in zip(elements, ls.rg_element_scores(texts, vecs, goal_vec, target)):
                rg_by_id[e.id] = s
            rg_state = (texts, vecs, goal_vec, target)

        # ── the loop ──────────────────────────────────────────────────────────
        run_recs = []
        for el in todo:
            rec = {"id": el.id, "source": el.source, "index": el.index, "total": el.total,
                   "sha": el.sha, "sig": sig}
            try:
                passed = None                       # None = no filter applied
                if el.id in rg_by_id:
                    rec["rg"] = rg_by_id[el.id]
                    if a["rg_min"] is not None:
                        passed = rec["rg"]["sim"] >= a["rg_min"]
                if a["jev"] and passed is not False:
                    try:
                        j = self._loop_jev(el, a["jev"], a["jev_is_question"], rubric, settings)
                    except jev.JevConfigError:
                        raise
                    except jev.JevError as e:
                        rec["error"] = f"jev: {e}"
                    else:
                        rec["jev"] = j
                        if j.get("error"):
                            rec["error"] = f"jev unavailable: {j['error']}"
                        passed = bool(j.get("passed"))
                if rec.get("error"):
                    kept = False
                elif passed is None or a["keep"] == "all":
                    kept = True
                else:
                    kept = passed if a["keep"] == "pass" else not passed
                rec["kept"] = kept
                note = "" if kept else "  (skipped)"
                self._jev_out(f"[{el.index}/{el.total}] {el.id} — {self._loop_verdict(rec)}{note}",
                              _RED if rec.get("error") else (_GREEN if kept else _DIM))
                if a["llm"] and kept:
                    reply = self._loop_llm(el, a["llm"], a["ctx"])
                    if reply is None:
                        raise KeyboardInterrupt
                    if reply:
                        rec["llm"] = reply
                    else:
                        rec["error"] = "llm: empty reply or request failed"
                        rec["kept"] = False
                elif kept and not a["llm"]:
                    rec["text"] = el.text
            except KeyboardInterrupt:
                self._jev_out("\n[loop] interrupted — the current element was not logged"
                              + ("; rerun the same command to resume" if jl else ""), _YELL)
                break
            if jl:
                ls.append_jsonl(jl, rec)
            run_recs.append(rec)

        # ── reports, render, context ──────────────────────────────────────────
        all_recs = ls.read_log(jl) if jl else run_recs
        rg_report = ""
        if rg_state:
            texts, vecs, goal_vec, target = rg_state
            rep = ls.rg_stream_report([e.id for e in elements], texts, vecs, goal_vec, target, a["rg_dup"])
            rg_report = ls.format_rg_report(rep)
            for line in rg_report.split("\n"):
                self._jev_out(line, _CYAN if line.startswith("[loop]") else "")
        summary = ls.summary_table(all_recs)
        for line in summary.split("\n"):
            self._jev_out(line, _CYAN if line.startswith("[loop]") else "")
        if jl:
            rendered, warn = ls.render(jl, a["out"])
            if warn:
                self._jev_out(f"[loop] {warn}", _YELL)
            self._jev_out(f"[loop] wrote {a['out']}  (log: {jl})", _GREEN)
        else:
            rendered = ls.render_records(run_recs, "md")

        if not self._in_agent:
            parts = [f"[loop {arg_s}]", summary]
            if rg_report:
                parts.append(rg_report)
            if rendered.strip():
                n_tok = ls.est_tokens(rendered)
                if n_tok < self.num_ctx * 0.25:
                    parts.append(rendered.strip())
                elif a["out"]:
                    parts.append(f"(results in {a['out']} — ~{n_tok} tokens, too large for context)")
                else:
                    parts.append(f"(results ~{n_tok} tokens, too large for context — rerun with --out <file>)")
            ctx_text = "\n\n".join(parts)
            if a["yes"] or self._confirm("add loop results to context? [Y/n]", ctx_add=ctx_text):
                self.messages.append({"role": "user", "content": ctx_text})
                _ok(f"[loop] results added to context")
        self._last_output = rendered or summary

    # ── /text ───────────────────────────────────────────────────────────────────

    def _cmd_text(self):
        """Open multi-line editor, then send the composed text to the AI."""
        text, prompt_name = _multiline_input()
        if not text.strip():
            print("[note] empty — nothing sent")
            return
        if prompt_name is not None:
            if not prompt_name:
                prompt_name = self._prompt_input("  prompt name:").strip().replace(" ", "-")
            if prompt_name:
                self._save_prompt(prompt_name, text)
        self.messages.append({"role": "user", "content": text})
        self._sep("AI")
        reply = self._ask_model()
        if reply:
            self.last_reply = reply
            self._last_output = reply
            self.messages.append({"role": "assistant", "content": reply})
            for _proc in self._proc_active:
                self._run_proc(_proc, auto=True)
        elif self.messages:
            self.messages.pop()

    # ── /var ────────────────────────────────────────────────────────────────────

    @staticmethod
    def _role_kebab(name: str) -> str:
        s = name.strip().lower()
        s = re.sub(r'[^a-z0-9]+', '-', s)
        return re.sub(r'-+', '-', s).strip('-')

    @staticmethod
    def _role_save_dir() -> str:
        """Project-local `.1bcoder/role/` if this project is already 1bcoder-
        initialized (never create `.1bcoder/` itself just to save a role),
        else the global `~/.1bcoder/role/` fallback."""
        proj_root = os.path.join(os.getcwd(), ".1bcoder")
        if os.path.isdir(proj_root):
            d = os.path.join(proj_root, "role")
        else:
            d = os.path.join(os.path.expanduser("~"), ".1bcoder", "role")
        os.makedirs(d, exist_ok=True)
        return d

    @staticmethod
    def _role_search_dirs() -> list:
        """[(scope, dir), ...] — project-local first (only if the project is
        1bcoder-initialized), then global; /role list dedupes by this order."""
        dirs = []
        if os.path.isdir(os.path.join(os.getcwd(), ".1bcoder")):
            dirs.append(("project", os.path.join(os.getcwd(), ".1bcoder", "role")))
        dirs.append(("global", os.path.join(os.path.expanduser("~"), ".1bcoder", "role")))
        return dirs

    def _cmd_role(self, user_input: str):
        parts = user_input.split(None, 1)
        sub   = parts[1].strip() if len(parts) > 1 else ""

        if not sub:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /role <persona> | /role show | /role clear | "
                  "/role save <name> | /role list | /role load <N|name>")
            return

        if sub == "show":
            if self._role:
                print(f"[role] {self._role}")
            else:
                print("[role] not set")
            return

        if sub == "clear":
            self._role = ""
            _ok("[role] cleared")
            return

        verb, _, rest = sub.partition(" ")
        rest = rest.strip()

        if verb == "save" and rest:
            if not self._role:
                print("[role] nothing to save — set a role first: /role <persona>")
                return
            d = self._role_save_dir()
            path = os.path.join(d, self._role_kebab(rest) + ".md")
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(self._role)
            except OSError as e:
                print(f"[role] cannot write: {e}")
                return
            _ok(f"[role] saved '{rest}' -> {path}")
            return

        if sub == "list":
            seen: dict = {}
            for scope, d in self._role_search_dirs():
                if not os.path.isdir(d):
                    continue
                for fn in sorted(os.listdir(d)):
                    if not fn.endswith(".md"):
                        continue
                    name = fn[:-3]
                    if name not in seen:   # first hit wins — project-local before global
                        seen[name] = (scope, os.path.join(d, fn))
            self._role_list_cache = list(seen.items())
            if not self._role_list_cache:
                print("[role] no saved roles  (use /role save <name> first)")
                return
            for i, (name, (scope, _path)) in enumerate(self._role_list_cache, 1):
                print(f"  {i}. {name}  [{scope}]")
            return

        if verb == "load" and rest:
            target_path = None
            if rest.isdigit() and getattr(self, "_role_list_cache", None):
                idx = int(rest) - 1
                if 0 <= idx < len(self._role_list_cache):
                    _name, (_scope, target_path) = self._role_list_cache[idx]
            if target_path is None:
                kebab = self._role_kebab(rest)
                for _scope, d in self._role_search_dirs():
                    cand = os.path.join(d, kebab + ".md")
                    if os.path.isfile(cand):
                        target_path = cand
                        break
            if target_path is None:
                print(f"[role] not found: {rest}  (try /role list)")
                return
            try:
                with open(target_path, "r", encoding="utf-8") as f:
                    self._role = f.read()
            except OSError as e:
                print(f"[role] cannot read: {e}")
                return
            _ok(f"[role] loaded '{rest}'")
            return

        self._role = sub
        _ok(f"[role] {self._role}")

    def _cmd_var(self, user_input: str):
        """Session variable store.  Variables expand as {{name}} in any command.

        /var set <name> [<key>]   — capture from last proc output or last reply
        /var set <name> =<value>  — set literal value
        /var def <name> [...]     — declare variable(s) with NaN value (skip if already set)
        /var get                  — list all active variables
        /var save <file>          — save all vars to file (key=value, auto .var extension)
        /var load <file>          — load vars from key=value file (.var or any text)
        /var extract              — show {{placeholders}} in current script with set/NaN status
        /var del <name>           — remove a variable
        """
        parts = user_input.split(None, 3)
        sub   = parts[1] if len(parts) > 1 else ""
        arg2  = parts[2] if len(parts) > 2 else ""
        arg3  = parts[3] if len(parts) > 3 else ""

        if sub == "set":
            name = arg2
            if not name:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /var set <name> [<proc_key> | =<literal>]")
                return

            # shorthand: /var set name=value  (no space around =)
            if "=" in name and not arg3:
                name, _, val = name.partition("=")
                self._vars[name] = val
                _ok(f"[var] {name} = {val}")
                return

            # literal value: /var set name =value  or  /var set name = value
            if arg3.startswith("="):
                self._vars[name] = arg3[1:].strip()
                _ok(f"[var] {name} = {self._vars[name]}")
                return

            if arg3:
                # key-based: look in last proc stdout for key=value
                source = self._last_proc_stdout
                if not source:
                    print("[var] no proc output yet — run /proc first")
                    return
                found = None
                for line in source.splitlines():
                    if re.match(rf'^{re.escape(arg3)}=', line):
                        found = line[len(arg3) + 1:]
                        break
                if found is None:
                    print(f"[var] key '{arg3}' not found in last proc output")
                    # show available keys
                    keys = [l.split("=")[0] for l in source.splitlines()
                            if re.match(r'^\w+=\S', l) and ':' not in l.split('=')[0]]
                    if keys:
                        print(f"  available keys: {', '.join(keys)}")
                    return
                self._vars[name] = found
                _ok(f"[var] {name} = {found}")
            else:
                # no key: first non-empty, non-param line from last proc stdout, else first line of last reply
                source = self._last_proc_stdout
                if source:
                    value = ""
                    for line in source.splitlines():
                        stripped = line.strip()
                        if stripped and not re.match(r'^\w+=\S', stripped):
                            value = stripped
                            break
                    if not value:
                        value = source.splitlines()[0].strip()
                else:
                    if not self.last_reply:
                        print("[var] no content yet — run a command or /proc first")
                        return
                    value = self.last_reply.strip().splitlines()[0].strip()
                self._vars[name] = value
                _ok(f"[var] {name} = {value}")

        elif sub == "get":
            if arg2:
                name = arg2.strip("{} ")
                if name in self._vars:
                    print(self._vars[name])
                else:
                    print(f"[var] not set: {name}")
                return
            if not self._vars:
                print("[var] no variables set")
                return
            w = max(len(k) for k in self._vars)
            for k in sorted(self._vars):
                v = self._vars[k]
                display = f"{_GREEN}{v}{_R}" if v else f"{_RED}NaN{_R}"
                print(f"  {_CYAN}{k:<{w}}{_R}  =  {display}")

        elif sub == "extract":
            if arg2:
                # /var extract <file> — scan arbitrary file
                src_path = arg2 if os.path.isabs(arg2) else os.path.join(WORKDIR, arg2)
                if not os.path.isfile(src_path):
                    print(f"[var] file not found: {arg2}")
                    return
                try:
                    with open(src_path, encoding="utf-8") as f:
                        text = f.read()
                except OSError as e:
                    print(f"[var] cannot read {arg2}: {e}")
                    return
                keys = set(re.findall(r'\{\{(\w+)\}\}', text))
                src_label = arg2
            else:
                # /var extract — scan current open plan
                if not self._script_file:
                    print("[var] no script open — use /script open or /var extract <file>")
                    return
                lines = _load_script(self._script_file)
                keys = set()
                for l in lines:
                    if not l.strip().startswith("#"):
                        keys.update(re.findall(r'\{\{(\w+)\}\}', l))
                src_label = self._script_file
            if not keys:
                print(f"[var] no {{{{variables}}}} found in {src_label}")
                return
            # register unset keys into _vars so /var get shows them
            for k in keys:
                if k not in self._vars:
                    self._vars[k] = ""
            w = max(len(k) for k in keys)
            print(f"[var] variables in {src_label}:")
            for k in sorted(keys):
                v = self._vars[k]
                display = f"{_GREEN}{v}{_R}" if v else f"{_RED}NaN{_R}"
                print(f"  {_CYAN}{k:<{w}}{_R}  =  {display}")

        elif sub == "save":
            if not arg2:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /var save <file>")
                return
            path = arg2 if os.path.isabs(arg2) else os.path.join(WORKDIR, arg2)
            # add .var extension if no extension given
            if '.' not in os.path.basename(path):
                path += ".var"
            to_save = {k: v for k, v in self._vars.items() if v and k != "description"}
            description = self._vars.get("description", "")
            if not to_save and not description:
                print("[var] no variables to save")
                return
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(f"# {description}\n" if description else "# (no description)\n")
                    for k, v in sorted(to_save.items()):
                        f.write(f"{k}={v}\n")
                _ok(f"[var] saved {len(to_save)} variable(s) → {path}")
            except OSError as e:
                print(f"[var] cannot write: {e}")

        elif sub == "load":
            if not arg2:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /var load <file>")
                return
            path = arg2 if os.path.isabs(arg2) else os.path.join(WORKDIR, arg2)
            if not os.path.isfile(path):
                print(f"[var] file not found: {path}")
                return
            loaded = 0
            try:
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith('#'):
                            continue
                        if '=' in line:
                            k, _, v = line.partition('=')
                            k = k.strip().strip('{}')  # handle both key= and {{key}}=
                            v = v.strip()
                            if k:
                                self._vars[k] = v
                                loaded += 1
                _ok(f"[var] loaded {loaded} variable(s) ← {path}")
            except OSError as e:
                print(f"[var] cannot read: {e}")

        elif sub == "def":
            names = parts[2:]  # all remaining tokens are variable names
            if not names:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /var def <name> [<name2> ...]")
                return
            for n in names:
                if n not in self._vars:
                    self._vars[n] = ""
                    _ok(f"[var] {n} = NaN")
                else:
                    print(f"[var] {n} already set (use /var del to reset)")

        elif sub == "del":
            if not arg2:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /var del <name>")
                return
            if arg2 in self._vars:
                del self._vars[arg2]
                print(f"[var] deleted: {arg2}")
            else:
                print(f"[var] not found: {arg2}")

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /var set <name> [<key> | =<value>] | /var def <name> | /var get | /var save <file> | /var load <file> | /var extract | /var del <name>")

    # ── /team helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _find_team_path(name: str) -> str | None:
        """Return absolute path for team yaml, checking local then global dir."""
        fname = name if name.endswith(".yaml") else name + ".yaml"
        local  = os.path.join(LOCAL_TEAMS_DIR, fname)
        global_ = os.path.join(TEAMS_DIR, fname)
        if os.path.isfile(local):
            return local
        if os.path.isfile(global_):
            return global_
        return None

    @staticmethod
    def _parse_team_file(path: str) -> list:
        """Parse a team yaml → list of {host, model, script, name, depends_on} dicts.
        No external dependencies — handles only the fixed team yaml format.
        depends_on: comma-separated list of worker names this worker waits for.
        """
        workers = []
        current = None
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.rstrip()
                    if not line or line.strip().startswith('#'):
                        continue
                    stripped = line.strip()
                    if stripped in ('workers:', 'workers:'):
                        continue
                    if stripped.startswith('- '):
                        if current is not None:
                            workers.append(current)
                        current = {}
                        rest = stripped[2:].strip()
                        if ':' in rest:
                            k, _, v = rest.partition(':')
                            current[k.strip()] = v.strip()
                    elif ':' in stripped and current is not None:
                        k, _, v = stripped.partition(':')
                        current[k.strip()] = v.strip()
            if current is not None:
                workers.append(current)
        except OSError as e:
            print(f"[team] cannot read {path}: {e}")
        # normalise: auto-assign names, parse depends_on into list
        for i, w in enumerate(workers, 1):
            if not w.get("name"):
                w["name"] = str(i)
            raw_deps = w.get("depends_on", "")
            w["depends_on"] = [d.strip() for d in raw_deps.split(",") if d.strip()] if raw_deps else []
        return workers

    # ── /config helpers ─────────────────────────────────────────────────────────

    @staticmethod
    def _parse_config_yml(text: str) -> dict:
        cfg: dict = {}
        section = None
        for raw in text.splitlines():
            line = raw.rstrip()
            if not line or line.strip().startswith('#'):
                continue
            if line.startswith('  ') or line.startswith('\t'):
                stripped = line.strip()
                if stripped.startswith('- '):
                    if section:
                        cfg.setdefault(section, []).append(stripped[2:].strip())
                elif ':' in stripped and section:
                    k, _, v = stripped.partition(':')
                    cfg.setdefault(section, {})[k.strip()] = v.strip()
            else:
                section = None
                if ':' not in line:
                    continue
                k, _, v = line.partition(':')
                k, v = k.strip(), v.strip()
                if k in ('params', 'vars', 'procs', 'hooks'):
                    section = k
                elif k == 'auto':
                    cfg['auto'] = v.lower() in ('true', '1', 'yes')
                elif k == 'ctx':
                    try:
                        cfg['ctx'] = int(v)
                    except ValueError:
                        pass
                elif v:
                    cfg[k] = v
        return cfg

    @staticmethod
    def _write_config_yml(cfg: dict) -> str:
        lines = []
        if 'auto' in cfg:
            lines.append(f"auto: {'true' if cfg['auto'] else 'false'}")
        for k in ('host', 'model'):
            if cfg.get(k):
                lines.append(f"{k}: {cfg[k]}")
        if cfg.get('ctx'):
            lines.append(f"ctx: {cfg['ctx']}")
        for section in ('params', 'vars', 'hooks'):
            d = cfg.get(section)
            if d:
                lines.append(f"{section}:")
                for sk, sv in d.items():
                    if sv:
                        lines.append(f"  {sk}: {sv}")
        procs = cfg.get('procs')
        if procs:
            lines.append("procs:")
            for p in procs:
                lines.append(f"  - {p}")
        if cfg.get('active_project'):
            lines.append(f"active_project: {cfg['active_project']}")
        return '\n'.join(lines) + '\n' if lines else ''

    def _load_config_file(self, path: str = "") -> dict:
        p = path or CONFIG_FILE
        if not os.path.isfile(p):
            return {}
        try:
            with open(p, encoding="utf-8") as f:
                return self._parse_config_yml(f.read())
        except OSError:
            return {}

    def _apply_config(self, cfg: dict):
        if cfg.get("host"):
            self._route(f"/host {cfg['host']}")
        if cfg.get("model"):
            self._route(f"/model {cfg['model']}")
        if cfg.get("ctx"):
            self._route(f"/ctx {cfg['ctx']}")
        for k, v in cfg.get("params", {}).items():
            self._route(f"/param {k} {v}")
        self._vars.update({k: v for k, v in cfg.get("vars", {}).items()})
        for p in cfg.get("procs", []):
            if p not in self._proc_active:
                self._proc_active.append(p)
        self._hooks.update(cfg.get("hooks", {}))
        if cfg.get("active_project"):
            self._proj_key = cfg["active_project"]
            _info(f"[proj] {self._proj_key}")

    def _cmd_config(self, user_input: str):
        """Project-level session config saved in .1bcoder/config.yml.

        /config save [file]            Save current state (host, model, ctx, params, vars, procs).
        /config load [file]            Restore state from config file.
        /config show [file]            Print config file contents.
        /config auto on|off            Enable/disable auto-load at startup.
        /config del model|host|ctx     Remove top-level key from config.
        /config del var <name>         Remove specific variable.
        /config del vars               Remove entire vars section.
        /config del param <name>       Remove specific param.
        /config del params             Remove entire params section.
        /config del proc <name>        Remove specific proc.
        /config del procs              Remove entire procs section.
        """
        parts = user_input.split(None, 3)
        sub  = parts[1] if len(parts) > 1 else ""
        arg2 = parts[2] if len(parts) > 2 else ""
        arg3 = parts[3] if len(parts) > 3 else ""

        if sub == "save":
            _SAVE_FIELDS = {"host", "model", "ctx", "params", "vars", "procs", "hooks"}
            if arg2 == "global":
                cfg_path = GLOBAL_CONFIG_FILE
                field = arg3 if arg3 in _SAVE_FIELDS else None
            elif arg2 in _SAVE_FIELDS:
                cfg_path = CONFIG_FILE
                field = arg2
            elif arg2:
                cfg_path = arg2
                field = None
            else:
                cfg_path = CONFIG_FILE
                field = None
            # load existing to merge into (preserve what's already there)
            cfg = self._load_config_file(cfg_path)
            host_str = (self.base_url.replace("http://", "openai://")
                        if self.provider == "openai"
                        else self.base_url.replace("http://", "ollama://"))
            if field is None or field == "host":
                cfg["host"] = host_str
            if field is None or field == "model":
                cfg["model"] = self.model
            if field is None or field == "ctx":
                cfg["ctx"] = self.num_ctx
            if field is None or field == "params":
                if self.params:
                    cfg["params"] = dict(self.params)
            if field is None or field == "vars":
                vars_to_save = {k: v for k, v in self._vars.items() if v}
                if vars_to_save:
                    cfg["vars"] = vars_to_save
            if field is None or field == "procs":
                if self._proc_active:
                    cfg["procs"] = list(self._proc_active)
            if field is None or field == "hooks":
                if self._hooks:
                    cfg["hooks"] = dict(self._hooks)
            if field is None and self._proj_key:
                cfg["active_project"] = self._proj_key
            try:
                os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
                with open(cfg_path, "w", encoding="utf-8") as f:
                    f.write(self._write_config_yml(cfg))
                saved = field or "all"
                _ok(f"[config] saved {saved} → {cfg_path}")
            except OSError as e:
                print(f"[config] cannot write: {e}")

        elif sub == "load":
            cfg_path = GLOBAL_CONFIG_FILE if arg2 == "global" else (arg2 if arg2 else CONFIG_FILE)
            cfg = self._load_config_file(cfg_path)
            if not cfg:
                print(f"[config] not found or empty: {cfg_path}")
                return
            self._apply_config(cfg)
            _ok(f"[config] loaded ← {cfg_path}")

        elif sub == "show":
            cfg_path = GLOBAL_CONFIG_FILE if arg2 == "global" else (arg2 if arg2 else CONFIG_FILE)
            if not os.path.isfile(cfg_path):
                print(f"[config] no config file: {cfg_path}")
                return
            with open(cfg_path, encoding="utf-8") as f:
                print(f.read())

        elif sub == "auto":
            use_global = arg3 == "global" or arg2 == "global"
            onoff = arg3 if arg2 == "global" else arg2
            if onoff not in ("on", "off"):
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /config auto on|off [global]")
                return
            cfg_path = GLOBAL_CONFIG_FILE if use_global else CONFIG_FILE
            cfg = self._load_config_file(cfg_path)
            cfg["auto"] = (onoff == "on")
            try:
                os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
                with open(cfg_path, "w", encoding="utf-8") as f:
                    f.write(self._write_config_yml(cfg))
                _ok(f"[config] auto {'on' if cfg['auto'] else 'off'} → {cfg_path}")
            except OSError as e:
                print(f"[config] cannot write: {e}")

        elif sub == "del":
            target = arg2.lower()
            if not target:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /config del model|host|ctx|var <n>|vars|param <n>|params|proc <n>|procs")
                return
            cfg = self._load_config_file()
            if not cfg:
                print("[config] no config file to modify")
                return
            if target in ("model", "host", "ctx"):
                cfg.pop(target, None)
                _ok(f"[config] removed: {target}")
            elif target == "vars":
                cfg.pop("vars", None)
                _ok("[config] removed: vars section")
            elif target == "var":
                if not arg3:
                    print("NOT DONE - WRONG COMMAND FORMAT\nusage: /config del var <name>")
                    return
                cfg.get("vars", {}).pop(arg3, None)
                _ok(f"[config] removed var: {arg3}")
            elif target == "params":
                cfg.pop("params", None)
                _ok("[config] removed: params section")
            elif target == "param":
                if not arg3:
                    print("NOT DONE - WRONG COMMAND FORMAT\nusage: /config del param <name>")
                    return
                cfg.get("params", {}).pop(arg3, None)
                _ok(f"[config] removed param: {arg3}")
            elif target == "procs":
                cfg.pop("procs", None)
                _ok("[config] removed: procs section")
            elif target == "proc":
                if not arg3:
                    print("NOT DONE - WRONG COMMAND FORMAT\nusage: /config del proc <name>")
                    return
                cfg["procs"] = [p for p in cfg.get("procs", []) if not p.startswith(arg3)]
                _ok(f"[config] removed proc: {arg3}")
            else:
                print(f"[config] unknown target: {target}")
                return
            try:
                with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                    f.write(self._write_config_yml(cfg))
            except OSError as e:
                print(f"[config] cannot write: {e}")

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /config save [file] | load [file] | show [file] | auto on|off | del <target> [name]")

    # ── /proj helpers ────────────────────────────────────────────────────────────

    def _proj_read_project_txt(self, proj_file: str) -> dict:
        """Parse project.txt → {description, keywords: list, files: list}."""
        data = {"description": "", "keywords": [], "files": []}
        if not os.path.isfile(proj_file):
            return data
        try:
            with open(proj_file, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return data
        section = None
        for line in lines:
            stripped = line.rstrip("\n")
            if stripped.startswith("Description:"):
                data["description"] = stripped[len("Description:"):].strip()
                section = None
            elif stripped.startswith("Keywords:"):
                kw_str = stripped[len("Keywords:"):].strip()
                data["keywords"] = [k.strip() for k in kw_str.split(",") if k.strip()]
                section = None
            elif stripped.startswith("Files:"):
                section = "files"
            elif section == "files" and stripped.strip():
                data["files"].append(stripped.strip())
        return data

    def _proj_write_project_txt(self, proj_file: str, data: dict):
        """Write project.txt from data dict."""
        lines = [
            f"Description: {data.get('description', '')}",
            f"Keywords: {', '.join(data.get('keywords', []))}",
            "Files:",
        ]
        for f in data.get("files", []):
            lines.append(f)
        try:
            with open(proj_file, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        except OSError as e:
            _err(f"cannot write project.txt: {e}")

    def _proj_update_keywords(self, new_kws: list):
        proj_file = os.path.join(PROJECTS_DIR, self._proj_key, "project.txt")
        data = self._proj_read_project_txt(proj_file)
        existing = set(data["keywords"])
        added = [k for k in new_kws if k not in existing]
        data["keywords"].extend(added)
        self._proj_write_project_txt(proj_file, data)

    def _proj_update_files(self, new_files: list):
        proj_file = os.path.join(PROJECTS_DIR, self._proj_key, "project.txt")
        data = self._proj_read_project_txt(proj_file)
        existing = set(data["files"])
        added = [f for f in new_files if f not in existing]
        data["files"].extend(added)
        self._proj_write_project_txt(proj_file, data)

    def _proj_index(self):
        """Extract file paths from command args in ctx files → add to project.txt."""
        proj_dir = os.path.join(PROJECTS_DIR, self._proj_key)
        CMD_FILE_RE = re.compile(
            r'^>?\s*(?:/read|/readln|/edit|/patch|/save|/insert)\s+([\w./\\-]+\.\w{1,6})',
            re.MULTILINE
        )
        found = set()
        try:
            ctx_files = [f for f in os.listdir(proj_dir)
                         if f != "project.txt" and os.path.isfile(os.path.join(proj_dir, f))]
        except OSError as e:
            _err(f"cannot read project dir: {e}")
            return
        for fname in ctx_files:
            fpath = os.path.join(proj_dir, fname)
            try:
                with open(fpath, encoding="utf-8", errors="replace") as f:
                    text = f.read()
                for m in CMD_FILE_RE.finditer(text):
                    found.add(m.group(1))
            except OSError:
                pass
        if not found:
            print("[proj index] no file references found in ctx files")
            return
        self._proj_update_files(sorted(found))
        _ok(f"[proj index] extracted {len(found)} file(s) → project.txt")

    def _proj_find(self, term: str, mode: str):
        """Search across all projects in .1bcoder/projects/."""
        if not os.path.isdir(PROJECTS_DIR):
            print("[proj] no projects directory")
            return
        try:
            proj_dirs = [e for e in os.scandir(PROJECTS_DIR) if e.is_dir()]
        except OSError as e:
            _err(f"cannot read projects: {e}")
            return

        term_lower = term.lower()
        found_any = False
        self._last_find_results = []  # reset for /ctx compose add N

        for proj_entry in sorted(proj_dirs, key=lambda e: e.name):
            proj_name = proj_entry.name
            proj_file = os.path.join(proj_entry.path, "project.txt")

            # --- search project.txt ---
            matches_proj = []
            data = self._proj_read_project_txt(proj_file)
            if term_lower in data["description"].lower():
                matches_proj.append(f"description: {data['description']}")
            kw_hits = [k for k in data["keywords"] if term_lower in k.lower()]
            if kw_hits:
                matches_proj.append(f"keywords: {', '.join(kw_hits)}")
            file_hits = [f for f in data["files"] if term_lower in f.lower()]
            if file_hits:
                matches_proj.append(f"files: {', '.join(file_hits)}")

            # --- search ctx filenames ---
            ctx_name_hits = []
            try:
                ctx_files = [f for f in os.listdir(proj_entry.path)
                             if f != "project.txt" and os.path.isfile(os.path.join(proj_entry.path, f))]
            except OSError:
                ctx_files = []
            for fname in ctx_files:
                if term_lower in fname.lower():
                    ctx_name_hits.append(fname)

            def _register(full_path):
                n = len(self._last_find_results) + 1
                self._last_find_results.append(full_path)
                return n

            if mode == "f":
                # fast mode: project.txt + filenames only
                if matches_proj or ctx_name_hits:
                    found_any = True
                    parts_out = matches_proj[:]
                    if ctx_name_hits:
                        nums = [str(_register(os.path.join(proj_entry.path, f))) for f in ctx_name_hits]
                        parts_out.append(f"ctx: {', '.join(f'[{n}]{f}' for n, f in zip(nums, ctx_name_hits))}")
                    print(f"  {proj_name} — {' | '.join(parts_out)}")
            else:
                # content mode: also grep inside ctx files
                content_hits = []
                for fname in ctx_files:
                    fpath = os.path.join(proj_entry.path, fname)
                    try:
                        with open(fpath, encoding="utf-8", errors="replace") as f:
                            for lineno, line in enumerate(f, 1):
                                if term_lower in line.lower():
                                    content_hits.append((fname, lineno, line.rstrip()))
                    except OSError:
                        pass

                if matches_proj or ctx_name_hits or content_hits:
                    found_any = True
                    if matches_proj or ctx_name_hits:
                        parts_out = matches_proj[:]
                        if ctx_name_hits:
                            nums = [str(_register(os.path.join(proj_entry.path, f))) for f in ctx_name_hits]
                            parts_out.append(f"ctx: {', '.join(f'[{n}]{f}' for n, f in zip(nums, ctx_name_hits))}")
                        print(f"  {proj_name} — {' | '.join(parts_out)}")
                    # register ctx files hit by content too (if not already registered)
                    hit_fnames = list(dict.fromkeys(f for f, _, _ in content_hits))
                    for fname in hit_fnames:
                        fpath = os.path.join(proj_entry.path, fname)
                        if fpath not in self._last_find_results:
                            _register(fpath)
                    if content_hits:
                        if not (matches_proj or ctx_name_hits):
                            print(f"  {proj_name}")
                        last_fname = None
                        for fname, lineno, line in content_hits[:20]:
                            if fname != last_fname:
                                n = next((i+1 for i, p in enumerate(self._last_find_results)
                                          if os.path.basename(p) == fname), "?")
                                print(f"    [{n}] {fname}")
                                last_fname = fname
                            print(f"    {lineno:>5}: {line[:120]}")

        # also search .1bcoder/ctx/ filenames and content
        if os.path.isdir(CTX_DIR):
            try:
                ctx_files = [f for f in os.listdir(CTX_DIR)
                             if os.path.isfile(os.path.join(CTX_DIR, f))]
            except OSError:
                ctx_files = []
            name_hits = [f for f in ctx_files if term_lower in f.lower()]
            content_hits_ctx = []
            if mode == "c":
                for fname in ctx_files:
                    fpath = os.path.join(CTX_DIR, fname)
                    try:
                        with open(fpath, encoding="utf-8", errors="replace") as f:
                            for lineno, line in enumerate(f, 1):
                                if term_lower in line.lower():
                                    content_hits_ctx.append((fname, lineno, line.rstrip()))
                    except OSError:
                        pass
            if name_hits or content_hits_ctx:
                found_any = True
                if name_hits:
                    numbered = [f"[{len(self._last_find_results)+i+1}]{f}" for i, f in enumerate(name_hits)]
                    for f in name_hits:
                        self._last_find_results.append(os.path.join(CTX_DIR, f))
                    print(f"  [ctx/] ctx: {', '.join(numbered)}")
                if content_hits_ctx:
                    last_fname = None
                    for fname, lineno, line in content_hits_ctx[:20]:
                        if fname != last_fname:
                            fpath = os.path.join(CTX_DIR, fname)
                            if fpath not in self._last_find_results:
                                self._last_find_results.append(fpath)
                            n = next((i+1 for i, p in enumerate(self._last_find_results)
                                      if p == fpath), "?")
                            print(f"    [{n}] ctx/{fname}")
                            last_fname = fname
                        print(f"    {lineno:>5}: {line[:120]}")

        if self._last_find_results:
            print(f"\n  use /ctx compose add <N,M|all> to add to compose queue")
        if not found_any:
            print(f"[proj find] no results for '{term}'")

    # ── /note: titled notes — definitions and facts from the last reply or by hand ──
    # Kept in .1bcoder/note/<term>.md (note_store.py). In an agent, what list / term /
    # search / load print is the tool result — the agent's own context; the main
    # context (self.messages) is touched only outside an agent, and only on ctx / load.

    def _note_add_ctx(self, label: str, text: str):
        if self._in_agent:
            return              # already printed: the agent's tee carries it into the agent's context
        self.messages.append({"role": "user", "content": f"[{label}]\n{text}"})
        self._note_offered(text)
        _ok(f"[note] added to context ({len(text) // 4} tok)")

    def _cmd_note(self, user_input: str):
        ns = _note_store()
        parts = user_input.split(None, 2)
        sub = parts[1] if len(parts) > 1 else ""
        rest = parts[2].strip() if len(parts) > 2 else ""
        import datetime as _dt
        today = _dt.date.today().isoformat()

        if sub in ("def", "fact"):
            term, _, text = rest.partition(" ")
            text = text.strip()
            if not term or not text:
                print(f"NOT DONE - WRONG COMMAND FORMAT\nusage: /note {sub} <term> <text|$>")
                return
            if text == "$":
                text = (self._last_output or "").strip()
                who = (f"llm: {self.model}" if text and text == (self.last_reply or "").strip()
                       else "output")
                if not text:
                    print("[note] nothing to take: no last reply or output yet")
                    return
            else:
                if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
                    text = text[1:-1].strip()
                who = "agent" if self._in_agent else "user"
            try:
                added = ns.add(NOTES_DIR, term, sub, text, f"[{who} · {today}]")
            except ValueError as e:
                _err(f"[note] {e}")
                return
            kind = "definition" if sub == "def" else "fact"
            if added:
                _ok(f"[note] {ns.norm(term)}: {kind} added ({who})")
            else:
                print(f"[note] {ns.norm(term)}: the same {kind} is already there")

        elif sub == "keyword":
            term, _, kws = rest.partition(" ")
            if not term or not kws.strip():
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /note keyword <term> <k1,k2,...>")
                return
            try:
                all_kw = ns.add_keywords(NOTES_DIR, term, kws.split(","))
            except ValueError as e:
                _err(f"[note] {e}")
                return
            _ok(f"[note] {ns.norm(term)}: keywords {', '.join(all_kw)}")

        elif sub == "list":
            notes = ns.all_notes(NOTES_DIR)
            if not notes:
                print("[note] no notes yet — /note def <term> <text|$>")
                return
            print(f"[note] {len(notes)} note(s):")
            print(ns.format_list(notes))

        elif sub == "term":
            tokens = rest.split()
            add_ctx = len(tokens) > 1 and tokens[-1].lower() == "ctx"
            term = " ".join(tokens[:-1] if add_ctx else tokens)
            if not term:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /note term <term> [ctx]")
                return
            note = ns.read(NOTES_DIR, term)
            if note is None:
                print(f"[note] no note '{ns.norm(term)}' — {len(ns.all_notes(NOTES_DIR))} note(s) in total: /note list")
                return
            text = ns.format_note(note)
            print(text)
            self._note_offered(text)
            if add_ctx:
                self._note_add_ctx(f"note: {note['term']}", text)

        elif sub == "search":
            tokens = rest.split()
            add_ctx = len(tokens) > 1 and tokens[-1].lower() == "ctx"
            query = " ".join(tokens[:-1] if add_ctx else tokens)
            if not query:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /note search <words> [ctx]")
                return
            hits = ns.search(NOTES_DIR, query)
            self._note_hits = [h["note"]["term"] for h in hits]
            if not hits:
                notes = ns.all_notes(NOTES_DIR)
                if not notes:
                    print(f"[note] no match for '{query}' — there are no notes yet")
                elif len(notes) <= 30:
                    print(f"[note] no match for '{query}' — {len(notes)} note(s) in total: "
                          + ", ".join(n["term"] for n in notes))
                else:
                    print(f"[note] no match for '{query}' — {len(notes)} note(s) in total: /note list")
                return
            text = ns.format_hits(hits)
            print(text)
            print(f"[/note load N,M — add the Nth and Mth notes to context]")
            self._note_offered(text)
            if add_ctx:
                self._note_add_ctx(f"note search: {query}", text)

        elif sub == "load":
            hits = getattr(self, "_note_hits", [])
            if not hits:
                print("[note] nothing to load — run /note search <words> first")
                return
            try:
                nums = ns.parse_numbers(rest)
            except ValueError as e:
                _err(f"[note] {e}")
                return
            if not nums:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /note load <N,M>")
                return
            bad = [n for n in nums if not 1 <= n <= len(hits)]
            if bad:
                _err(f"[note] no result {', '.join(map(str, bad))} — the last search found {len(hits)}")
                return
            blocks = []
            for n in nums:
                note = ns.read(NOTES_DIR, hits[n - 1])
                if note is not None:
                    blocks.append(ns.format_note(note))
            text = "\n\n".join(blocks)
            if self._in_agent:
                print(text)     # the agent's context gets the notes through its tee
            else:
                print(f"[note] {', '.join(hits[n - 1] for n in nums)}")
            self._note_add_ctx("notes", text)

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /note def|fact <term> <text|$>  |  /note keyword <term> <k1,k2>  |  "
                  "/note list  |  /note term <term> [ctx]  |  /note search <words> [ctx]  |  /note load <N,M>")

    def _cmd_proj(self, user_input: str):
        """Project context management — local .1bcoder/projects/<key>/

        /proj set <key>              Set active project (create if needed)
        /proj status                 Show current project + project.txt
        /proj list                   List all projects (newest first)
        /proj save <file>            Save current ctx to project folder
        /proj show                   List ctx files in current project
        /proj find <term> [-f|-c]    Search projects: -f fast (default), -c with content
        /proj keyword add <k1,k2>    Add keywords to project.txt
        /proj file add <f1,f2>       Add files to project.txt
        /proj index                  Extract file refs from ctx files → project.txt
        """
        parts = user_input.split(None, 2)
        sub  = parts[1] if len(parts) > 1 else ""
        rest = parts[2] if len(parts) > 2 else ""

        if sub == "set":
            key = rest.strip()
            if not key:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj set <key>")
                return
            proj_dir = os.path.join(PROJECTS_DIR, key)
            try:
                os.makedirs(proj_dir, exist_ok=True)
            except OSError as e:
                _err(f"cannot create project folder: {e}")
                return
            proj_file = os.path.join(proj_dir, "project.txt")
            if not os.path.isfile(proj_file):
                try:
                    with open(proj_file, "w", encoding="utf-8") as f:
                        f.write("Description: \nKeywords: \nFiles:\n")
                except OSError as e:
                    _err(f"cannot create project.txt: {e}")
                    return
            self._proj_key = key
            _ok(f"[proj] {key}")

        elif sub == "status":
            if not self._proj_key:
                print("[proj] no active project — use /proj set <key>")
                return
            proj_dir = os.path.join(PROJECTS_DIR, self._proj_key)
            proj_file = os.path.join(proj_dir, "project.txt")
            print(f"[proj] {self._proj_key}  ({proj_dir})")
            if os.path.isfile(proj_file):
                with open(proj_file, encoding="utf-8") as f:
                    print(f.read())
            else:
                print("  (no project.txt)")

        elif sub == "list":
            if not os.path.isdir(PROJECTS_DIR):
                print("[proj] no projects — use /proj set <key>")
                return
            try:
                entries = [e for e in os.scandir(PROJECTS_DIR) if e.is_dir()]
            except OSError as e:
                _err(f"cannot read projects dir: {e}")
                return
            if not entries:
                print("[proj] no projects yet")
                return
            entries.sort(key=lambda e: e.stat().st_mtime, reverse=True)
            for e in entries:
                marker = " *" if e.name == self._proj_key else ""
                proj_file = os.path.join(e.path, "project.txt")
                desc = ""
                if os.path.isfile(proj_file):
                    try:
                        with open(proj_file, encoding="utf-8") as f:
                            for line in f:
                                if line.startswith("Description:"):
                                    desc = line[len("Description:"):].strip()
                                    break
                    except OSError:
                        pass
                desc_str = f"  — {desc}" if desc else ""
                print(f"  {e.name}{marker}{desc_str}")

        elif sub == "save":
            if not self._proj_key:
                _err("no active project — use /proj set <key> first")
                return
            fname = rest.strip()
            if not fname:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj save <filename>")
                return
            if not self.messages:
                print("[proj] context is empty — nothing to save")
                return
            proj_dir = os.path.join(PROJECTS_DIR, self._proj_key)
            try:
                os.makedirs(proj_dir, exist_ok=True)
            except OSError as e:
                _err(f"cannot create project folder: {e}")
                return
            dest = os.path.join(proj_dir, fname)
            try:
                with open(dest, "w", encoding="utf-8") as f:
                    for msg in self.messages:
                        f.write(f"=== {msg['role']} ===\n{msg['content']}\n\n")
                _ok(f"[proj] saved {len(self.messages)} messages → {dest}")
                self._save_recipe(dest)
            except OSError as e:
                _err(f"cannot save: {e}")

        elif sub == "show":
            if not self._proj_key:
                print("[proj] no active project — use /proj set <key>")
                return
            proj_dir = os.path.join(PROJECTS_DIR, self._proj_key)
            if not os.path.isdir(proj_dir):
                print(f"[proj] project folder not found: {proj_dir}")
                return
            try:
                files = sorted(
                    [f for f in os.listdir(proj_dir)
                     if f != "project.txt" and os.path.isfile(os.path.join(proj_dir, f))],
                    key=lambda f: os.path.getmtime(os.path.join(proj_dir, f)),
                    reverse=True
                )
            except OSError as e:
                _err(f"cannot list project: {e}")
                return
            if not files:
                print(f"[proj] {self._proj_key} — no ctx files yet")
                return
            print(f"[proj] {self._proj_key}  ({len(files)} ctx file(s)):")
            for fname in files:
                size = os.path.getsize(os.path.join(proj_dir, fname))
                print(f"  {fname}  ({size:,} bytes)")
            print(f"\n  Load: /ctx load {proj_dir}/<filename>")

        elif sub == "find":
            find_parts = rest.split()
            if not find_parts:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj find <term> [-f|-c]")
                return
            mode = "f"
            terms = []
            for p in find_parts:
                if p in ("-f", "-c"):
                    mode = p[1:]
                else:
                    terms.append(p.lower())
            if not terms:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj find <term> [-f|-c]")
                return
            self._proj_find(" ".join(terms), mode)

        elif sub == "keyword":
            if not self._proj_key:
                _err("no active project — use /proj set <key> first")
                return
            kw_parts = rest.split(None, 1)
            if len(kw_parts) < 2 or kw_parts[0] != "add":
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj keyword add <k1>, <k2>, ...")
                return
            new_kws = [k.strip() for k in kw_parts[1].split(",") if k.strip()]
            self._proj_update_keywords(new_kws)
            _ok(f"[proj] keywords added: {', '.join(new_kws)}")

        elif sub == "file":
            if not self._proj_key:
                _err("no active project — use /proj set <key> first")
                return
            f_parts = rest.split(None, 1)
            if len(f_parts) < 2 or f_parts[0] != "add":
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj file add <f1>, <f2>, ...")
                return
            new_files = [f.strip() for f in f_parts[1].split(",") if f.strip()]
            self._proj_update_files(new_files)
            _ok(f"[proj] files added: {', '.join(new_files)}")

        elif sub == "index":
            if not self._proj_key:
                _err("no active project — use /proj set <key> first")
                return
            self._proj_index()

        elif sub == "load":
            if not self._proj_key:
                _err("no active project — use /proj set <key> first")
                return
            fname = rest.strip()
            if not fname:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj load <file>")
                return
            proj_dir = os.path.join(PROJECTS_DIR, self._proj_key)
            load_path = os.path.join(proj_dir, fname)
            if not os.path.isfile(load_path):
                # fuzzy-match against files in the project directory
                try:
                    candidates = [f for f in os.listdir(proj_dir)
                                  if f != "project.txt" and os.path.isfile(os.path.join(proj_dir, f))]
                except OSError:
                    candidates = []
                fixed = _fuzzy_fix(fname, candidates, cutoff=0.65)
                if fixed:
                    _warn(f"[proj] '{fname}' → '{fixed}'")
                    load_path = os.path.join(proj_dir, fixed)
                else:
                    _err(f"file not found in project {self._proj_key}: {fname}")
                    return
            self._route(f"/ctx load {load_path}")

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /proj set <key> | status | list | save <file> | load <file> | show")
            print("       /proj find <term> [-f|-c] | keyword add <k1,k2> | file add <f1,f2> | index")

    def _cmd_doc(self, user_input: str):
        """List or display documentation articles from the doc/ folder."""
        LOCAL_DOC_DIR  = os.path.join(BCODER_DIR, "doc")
        GLOBAL_DOC_DIR = os.path.join(HOME_BCODER_DIR, "doc")
        DOC_DIRS = [d for d in (LOCAL_DOC_DIR, GLOBAL_DOC_DIR) if os.path.isdir(d)]
        tokens = user_input.split(None, 2)
        sub = tokens[1].lower() if len(tokens) >= 2 else "list"

        if sub == "list" or sub == "ls":
            if not DOC_DIRS:
                _err("doc/ folder not found")
                return
            seen = set()
            files = []
            for d in DOC_DIRS:
                for f in os.listdir(d):
                    if f.lower().endswith(".md") and f.lower() not in seen:
                        seen.add(f.lower())
                        files.append(f)
            files.sort()
            if not files:
                print("  (no articles in doc/)")
                return
            print("  Available articles (use /doc <name> to read):")
            for f in files:
                print(f"  {f[:-3]}")
            return

        # direct path: /doc path/to/file.md
        if os.path.isfile(sub) or (sub.endswith(".md") and os.path.isfile(sub)):
            path = sub
        elif os.path.sep in sub or "/" in sub:
            _err(f"file not found: {sub}")
            return
        else:
            # find article — local overrides global, case-insensitive, .md optional
            name = sub if sub.endswith(".md") else sub + ".md"
            path = None
            for d in DOC_DIRS:
                for f in os.listdir(d):
                    if f.lower() == name.lower():
                        path = os.path.join(d, f)
                        break
                if path:
                    break
            if path is None:
                _err(f"doc not found: {sub}  (try /doc list)")
                return

        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError as e:
            _err(f"cannot read {path}: {e}")
            return

        qualifier = tokens[2].lower() if len(tokens) >= 3 else ""
        if qualifier == "ctx":
            self.messages.append({"role": "user", "content": f"[doc/{sub.upper()}.md]\n{text}"})
            _ok(f"[doc] {sub.upper()}.md added to context ({len(text):,} chars)")
        elif qualifier == "raw":
            print(text)
        else:
            from rich.console import Console
            from rich.markdown import Markdown
            Console().print(Markdown(text))

    def _cmd_team(self, user_input: str):
        import shlex, concurrent.futures

        parts = user_input.split(None, 1)
        rest  = parts[1].strip() if len(parts) > 1 else ""

        # parse subcommand and flags from rest
        tokens = shlex.split(rest) if rest else []
        sub    = tokens[0] if tokens else ""
        args   = tokens[1:] if len(tokens) > 1 else []

        # ── list ────────────────────────────────────────────────────────────────
        if sub == "list":
            all_files = {}
            for d, tag in [(LOCAL_TEAMS_DIR, ""), (TEAMS_DIR, "g:")]:
                if os.path.isdir(d):
                    for f in sorted(os.listdir(d)):
                        if f.endswith(".yaml") and f not in all_files:
                            all_files[f] = (os.path.join(d, f), tag)
            if not all_files:
                print("[team] no teams found — use /team new <name> to create one")
                return
            for f, (fpath, tag) in sorted(all_files.items()):
                workers = self._parse_team_file(fpath)
                print(f"  {tag}{f[:-5]}  ({len(workers)} worker(s))")

        # ── show ────────────────────────────────────────────────────────────────
        elif sub == "show":
            name = args[0] if args else ""
            if not name:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /team show <name>")
                return
            path = self._find_team_path(name)
            if not path:
                print(f"[team] not found: {name}")
                return
            workers = self._parse_team_file(path)
            if not workers:
                print("[team] no workers defined")
                return
            for i, w in enumerate(workers, 1):
                deps = f"  depends_on: {', '.join(w['depends_on'])}" if w.get('depends_on') else ""
                print(f"  {i}. [{w.get('name',i)}] host={w.get('host','')}  model={w.get('model','')}  script={w.get('script','')}{deps}")

        # ── new ─────────────────────────────────────────────────────────────────
        elif sub == "new":
            name = args[0] if args else self._prompt_input("  team name:")
            if not name:
                print("[cancelled]")
                return
            if not name.endswith(".yaml"):
                name += ".yaml"
            os.makedirs(LOCAL_TEAMS_DIR, exist_ok=True)
            path = os.path.join(LOCAL_TEAMS_DIR, name)
            if os.path.exists(path):
                print(f"[team] already exists: {path}")
                return
            template = (
                "workers:\n"
                "  - name: worker1\n"
                "    host: localhost:11434\n"
                "    model: qwen2.5-coder:1.5b\n"
                "    script: worker1.txt\n"
                "  - name: worker2\n"
                "    host: localhost:11435\n"
                "    model: qwen2.5-coder:1.5b\n"
                "    script: worker2.txt\n"
                "    depends_on: worker1\n"
            )
            with open(path, "w", encoding="utf-8") as f:
                f.write(template)
            print(f"[team] created: {path}")

        # ── run ─────────────────────────────────────────────────────────────────
        elif sub == "run":
            name = args[0] if args else ""
            if not name:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /team run <name> [--param k=v ...]")
                return
            path = self._find_team_path(name)
            if not path:
                print(f"[team] not found: {name}")
                return
            workers = self._parse_team_file(path)
            if not workers:
                print("[team] no workers defined in team file")
                return

            # collect --param flags from remaining args
            param_args = []
            i = 1
            while i < len(args):
                if args[i] == "--param" and i + 1 < len(args):
                    param_args += ["--param", args[i + 1]]
                    i += 2
                else:
                    i += 1

            chat_py = os.path.abspath(__file__)
            missing = []
            for w in workers:
                for field in ("host", "model", "script"):
                    if not w.get(field):
                        missing.append(f"worker missing '{field}': {w}")
            if missing:
                for m in missing:
                    print(f"[team] {m}")
                return

            log_dir = os.path.join(BCODER_DIR, "team-logs")
            os.makedirs(log_dir, exist_ok=True)
            chat_py = os.path.abspath(__file__)

            def _resolve_script(script):
                if os.path.isabs(script):
                    return script
                for d in (SCRIPTS_DIR, GLOBAL_SCRIPTS_DIR):
                    p = os.path.join(d, script)
                    if os.path.isfile(p):
                        return p
                return os.path.join(SCRIPTS_DIR, script)

            # dependency-aware scheduler
            import time as _time
            total     = len(workers)
            done      = {}   # name → returncode
            running   = {}   # name → (proc, log_f, log_path, worker)
            pending   = {w["name"]: w for w in workers}
            has_deps  = any(w["depends_on"] for w in workers)

            if has_deps:
                print(f"[team] starting {total} worker(s) with dependency ordering...")
            else:
                print(f"[team] starting {total} worker(s)...")

            while pending or running:
                # start all workers whose deps are satisfied
                for wname in list(pending):
                    w = pending[wname]
                    if all(d in done for d in w["depends_on"]):
                        plan_path = _resolve_script(w["script"])
                        cmd = [
                            sys.executable, chat_py,
                            "--host",        w["host"],
                            "--model",       w["model"],
                            "--scriptapply", plan_path,
                        ] + param_args
                        log_path = os.path.join(log_dir, f"{name}-{wname}.log")
                        log_f = open(log_path, "w", encoding="utf-8")
                        env = os.environ.copy()
                        env["PYTHONIOENCODING"] = "utf-8"
                        p = subprocess.Popen(cmd, stdout=log_f, stderr=log_f, env=env)
                        running[wname] = (p, log_f, log_path, w)
                        del pending[wname]
                        dep_str = f"  (after: {', '.join(w['depends_on'])})" if w["depends_on"] else ""
                        print(f"  [{wname}] {w['model']}@{w['host']} started{dep_str}  log:{log_path}")

                # check for finished workers
                for wname in list(running):
                    p, log_f, log_path, w = running[wname]
                    if p.poll() is not None:
                        log_f.close()
                        done[wname] = p.returncode
                        del running[wname]
                        status = "done" if p.returncode == 0 else f"FAILED (exit {p.returncode})"
                        print(f"  [{wname}] {w['model']}@{w['host']} — {status}")

                if pending or running:
                    _time.sleep(0.5)

            failed = [n for n, rc in done.items() if rc != 0]
            if failed:
                print(f"[team] finished — {len(failed)} worker(s) failed: {failed}")
            else:
                print(f"[team] all {total} worker(s) finished successfully")

        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /team list | show <name> | new <name> | run <name> [--param k=v ...]")

    def _cmd_mcp(self, user_input: str):
        parts = user_input.split(None, 3)
        sub = parts[1] if len(parts) > 1 else ""
        if sub == "connect":
            if len(parts) < 4:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /mcp connect <name> <command> [--cwd <dir>]")
                return
            name, cmd = parts[2], parts[3]
            # extract --cwd <dir> from the command string if present
            cwd = None
            import re as _re
            m = _re.search(r'--cwd\s+(\S+)', cmd)
            if m:
                cwd = m.group(1)
                cmd = cmd[:m.start()].rstrip() + cmd[m.end():]
            print(f"[mcp] connecting to {name}..." + (f" (cwd={cwd})" if cwd else ""))
            try:
                client = MCPClient(cmd, cwd=cwd)
                if name in self._mcp:
                    self._mcp[name].close()
                self._mcp[name] = client
                tools = client.list_tools()
                print(f"[mcp] {name}: connected — {len(tools)} tool(s)")
                for t in tools:
                    print(f"  {t['name']}: {t.get('description', '')[:60]}")
            except Exception as e:
                print(f"[mcp] connect failed: {e}")
        elif sub == "tools":
            if not self._mcp:
                print("[mcp] no servers connected")
                return
            name_filter = parts[2] if len(parts) > 2 else None
            for name, client in self._mcp.items():
                if name_filter and name != name_filter:
                    continue
                try:
                    tools = client.list_tools()
                    print(f"[mcp] {name}:")
                    for t in tools:
                        print(f"  {t['name']}: {t.get('description', '')[:60]}")
                except Exception as e:
                    print(f"[mcp] {name}: error: {e}")
        elif sub == "call":
            if len(parts) < 3:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /mcp call <server/tool> [json]")
                return
            target = parts[2]
            args_str = parts[3] if len(parts) > 3 else ""
            if "/" in target:
                server_name, tool_name = target.split("/", 1)
            elif len(self._mcp) == 1:
                server_name = next(iter(self._mcp))
                tool_name = target
            else:
                print("ambiguous: use /mcp call <server>/<tool>")
                return
            client = self._mcp.get(server_name)
            if not client:
                print(f"[mcp] unknown server '{server_name}'")
                return
            try:
                arguments = json.loads(args_str) if args_str.strip() else {}
            except json.JSONDecodeError as e:
                print(f"[mcp] bad JSON: {e}")
                return
            try:
                result = client.call_tool(tool_name, arguments)
                self._stats["mcp_calls"] += 1
                self._stats["mcp_bytes"] += len(str(result))
                print(f"[mcp] {tool_name}:")
                print(result)
                if not self._in_agent:
                    self.messages.append({"role": "user", "content": f"[mcp: {tool_name}]\n{result}"})
                print("[mcp] injected into context")
            except Exception as e:
                print(f"[mcp] call failed: {e}")
        elif sub == "disconnect":
            name = parts[2] if len(parts) > 2 else ""
            client = self._mcp.pop(name, None)
            if client:
                client.close()
                print(f"[mcp] disconnected {name}")
            else:
                print(f"[mcp] unknown server '{name}'")
        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /mcp connect <name> <cmd> [--cwd <dir>] | tools [name] | call <server/tool> {json} | disconnect <name>")

    def _cmd_parallel(self, user_input: str):
        import concurrent.futures

        # ── tokenizer: no shlex required ──────────────────────────────────────
        # Handles quoted strings, $/$~, commas as list separators, key: values.
        def _tok(raw: str) -> list[str]:
            tokens: list[str] = []
            buf = ""
            in_q = None
            for ch in raw:
                if in_q:
                    if ch == in_q:
                        in_q = None
                        tokens.append(buf)
                        buf = ""
                    else:
                        buf += ch
                elif ch in ('"', "'"):
                    if buf.strip():
                        tokens.append(buf.strip())
                    buf = ""
                    in_q = ch
                elif ch == ",":
                    if buf.strip():
                        tokens.append(buf.strip())
                    buf = ""
                    tokens.append(",")
                elif ch in (" ", "\t"):
                    if buf.strip():
                        tokens.append(buf.strip())
                    buf = ""
                else:
                    buf += ch
            if buf.strip():
                tokens.append(buf.strip())
            return tokens

        raw_args = user_input.split(None, 1)[1].strip() if " " in user_input else ""

        # ── profile subcommands — detect before main parse ─────────────────────
        _first = raw_args.split()
        _sub0  = _first[0].rstrip(":") if _first else ""
        _sub1  = _first[1] if len(_first) > 1 else ""
        if _sub0 == "profile" and _sub1 in ("list", "show", "create", "add"):
            words = raw_args.split()
            sub   = words[1]

            if sub == "list":
                profiles = _list_profiles()
                if not profiles:
                    print("[parallel] no profiles found")
                    return
                for pname, wlist, comment, source in profiles:
                    tag = f"  [{source}]" if source == "global" else ""
                    print(f"\n{pname}:{tag}" + (f"  # {comment}" if comment else ""))
                    for h, m, fn in wlist:
                        print(f"    {h}  |  {m}  →  {fn}")
                return

            if sub == "show":
                pname = words[2] if len(words) > 2 else ""
                if not pname:
                    print("NOT DONE - WRONG COMMAND FORMAT\nusage: /parallel profile show <name>")
                    return
                for pf, source in ((PROFILES_FILE, "local"), (GLOBAL_PROFILES_FILE, "global")):
                    if not os.path.exists(pf):
                        continue
                    with open(pf, "r", encoding="utf-8") as f:
                        for line in f:
                            s = line.strip()
                            if s and not s.startswith("#"):
                                n, _, _ = s.partition(":")
                                if n.strip() == pname:
                                    print(f"[{source}] {s}")
                                    return
                print(f"[parallel] profile '{pname}' not found")
                return

            if sub == "create":
                name = words[2] if len(words) > 2 else ""
                if not name:
                    name = self._prompt_input("profile name:").strip()
                if not name:
                    return
                inline_specs = [t for t in words[3:] if "|" in t]
                if inline_specs:
                    wlist = []
                    for spec in inline_specs:
                        p = spec.split("|", 2)
                        if len(p) == 3:
                            wlist.append(tuple(p))
                        else:
                            _err(f"[parallel] bad worker spec '{spec}' — expected host|model|file")
                            return
                    if not wlist:
                        print("[parallel] no valid workers parsed")
                        return
                else:
                    wlist = []
                    print(f"[parallel] creating profile '{name}' — add workers (blank host to finish)")
                    while True:
                        host    = self._prompt_input("  host (e.g. localhost:11434):").strip()
                        if not host: break
                        model   = self._prompt_input("  model:").strip()
                        if not model: break
                        outfile = self._prompt_input("  output file (e.g. ans/model.txt):").strip()
                        if not outfile: break
                        wlist.append((host, model, outfile))
                        print(f"  added: {host}|{model}|{outfile}")
                    if not wlist:
                        print("[parallel] no workers added, profile not saved")
                        return
                comment  = self._prompt_input("  comment (optional):").strip()
                replaced = _save_profile(name, wlist, comment)
                print(f"[parallel] profile '{name}' {'updated' if replaced else 'saved'} "
                      f"({len(wlist)} worker(s)) → .1bcoder/profiles.txt")
                return

            if sub == "add":
                pname = words[2] if len(words) > 2 else ""
                if not pname:
                    print("NOT DONE - WRONG COMMAND FORMAT\nusage: /parallel profile add <name>")
                    return
                existing    = _load_profile(pname) or []
                safe_model  = self.model.replace(":", "-").replace("/", "-")
                default_file = f"ans/{safe_model}.txt"
                outfile     = self._prompt_input(f"  output file [{default_file}]:").strip() or default_file
                existing.append((self.host, self.model, outfile))
                replaced = _save_profile(pname, existing)
                print(f"[parallel] added {self.host}|{self.model}|{outfile} to profile '{pname}' "
                      f"({'updated' if replaced else 'created'})")
                return

        # ── expand $ and ~ before tokenizing (no shell-quoting needed) ────────
        raw_args = raw_args.replace("$", self._last_output or "")
        raw_args = raw_args.replace("~", self._last_input  or "")

        # ── parse main args ────────────────────────────────────────────────────
        tokens       = _tok(raw_args)
        prompts: list[str] = []
        workers: list[tuple] = []
        ctx_mode     = "last"   # default: send last message only
        file_path    = None
        file_n       = None     # number of chunks (None = no file:)
        collect      = None     # 'compact'
        collect_prof = None
        sequential   = False

        i = 0
        prompt_buf: list[str] = []
        aspects:    list[str] = []   # items from list: — distributed one per worker
        in_list     = False          # True after list: keyword seen
        main_prompt = ""             # text before list:

        def _flush_buf():
            text = " ".join(prompt_buf).strip()
            prompt_buf.clear()
            if not text:
                return
            if in_list:
                aspects.append(text)
            else:
                prompts.append(text)

        def _next_val(default=""):
            nonlocal i
            i += 1
            return tokens[i] if i < len(tokens) else default

        while i < len(tokens):
            tok = tokens[i]

            # comma → flush current buffer as one item (prompt or aspect)
            if tok == ",":
                _flush_buf()
                i += 1
                continue

            # ctx: full|last|none  and  legacy --ctx / --last / --no-ctx
            _ctx_map = {
                "ctx:full": "full",  "ctx:last": "last",  "ctx:none": "none",
                "--ctx":    "full",  "--last":   "last",   "--no-ctx": "none",
            }
            if tok in _ctx_map:
                _flush_buf()
                ctx_mode = _ctx_map[tok]
                i += 1
                continue
            if tok == "ctx:":
                _flush_buf()
                ctx_mode = {"full": "full", "last": "last", "none": "none"}.get(_next_val(), "last")
                i += 1
                continue

            # --seq
            if tok == "--seq":
                sequential = True
                i += 1
                continue

            # profile: name  (also bare 'profile name' for backward compat)
            _pname = None
            if tok.startswith("profile:") and len(tok) > 8:
                _pname = tok[8:]
            elif tok in ("profile:", "profile"):
                _pname = _next_val()
            if _pname is not None:
                _flush_buf()
                loaded = _load_profile(_pname)
                if loaded is None:
                    print(f"[parallel] profile '{_pname}' not found")
                    return
                workers.extend(loaded)
                i += 1
                continue

            # file: path [-n N|auto]
            _fpath = None
            if tok.startswith("file:") and len(tok) > 5:
                _fpath = tok[5:]
            elif tok == "file:":
                _fpath = _next_val()
            if _fpath is not None:
                _flush_buf()
                file_path = _fpath
                # peek for -n N
                if i + 1 < len(tokens) and tokens[i + 1] == "-n":
                    i += 2
                    _nv = tokens[i] if i < len(tokens) else ""
                    file_n = _nv if _nv == "auto" else (int(_nv) if _nv.isdigit() else None)
                i += 1
                continue

            # collect: compact [profile: name]
            _cval = None
            if tok.startswith("collect:") and len(tok) > 8:
                _cval = tok[8:]
            elif tok == "collect:":
                _cval = _next_val()
            if _cval is not None:
                _flush_buf()
                collect = _cval
                # peek for profile: name
                if i + 1 < len(tokens) and tokens[i + 1].rstrip(":") == "profile":
                    i += 1 if tokens[i + 1] == "profile:" else 1
                    collect_prof = _next_val()
                i += 1
                continue

            # list: — everything after this (until next keyword) are aspects
            if tok in ("list:", "list"):
                _flush_buf()
                # flush prompts accumulated so far as the main_prompt
                if prompts:
                    main_prompt = " ".join(prompts)
                    prompts.clear()
                in_list = True
                i += 1
                continue

            # worker spec host|model|file
            if "|" in tok:
                _flush_buf()
                p = tok.split("|", 2)
                if len(p) == 3:
                    workers.append(tuple(p))
                else:
                    print(f"[parallel] bad worker spec (need host|model|file): {tok}")
                    return
                i += 1
                continue

            # everything else → prompt/aspect text
            prompt_buf.append(tok)
            i += 1

        _flush_buf()

        # if list: was used, build per-worker prompts: main_prompt + "\n\nAspect: aspect_i"
        if aspects:
            if not main_prompt and prompts:
                main_prompt = " ".join(prompts)
                prompts.clear()
            prompts = [
                f"{main_prompt}\n\nAspect: {a}" if main_prompt else a
                for a in aspects
            ]

        if not workers:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /parallel [list: p1, p2]  profile: name  [ctx: last|full|none]")
            print("                 [file: path [-n N]]  [collect: compact [profile: name]]")
            return

        # ── file: chunking ─────────────────────────────────────────────────────
        if file_path:
            try:
                content = open(file_path, encoding="utf-8", errors="ignore").read()
            except OSError as e:
                print(f"[parallel] cannot read file '{file_path}': {e}")
                return
            # split by === separator if present, else by equal line chunks
            if re.search(r"^===\s*$", content, re.MULTILINE):
                chunks = [c.strip() for c in re.split(r"^===\s*$", content, flags=re.MULTILINE) if c.strip()]
            else:
                n_chunks = len(workers) if file_n == "auto" or file_n is None else file_n
                lines = content.splitlines()
                size  = max(1, len(lines) // n_chunks)
                chunks = ["\n".join(lines[k:k + size]) for k in range(0, len(lines), size)]
                if len(chunks) > n_chunks:          # merge last overflow chunk
                    chunks[-2] = chunks[-2] + "\n" + chunks[-1]
                    chunks = chunks[:-1]
            prompts = chunks[:len(workers)]         # one chunk per worker

        # ── build base context ─────────────────────────────────────────────────
        if ctx_mode == "none":
            base_messages = []
        elif ctx_mode == "last":
            base_messages = self.messages[-1:] if self.messages else []
        else:
            base_messages = list(self.messages)

        if not prompts and not base_messages:
            print("[parallel] no prompt and no context — nothing to send")
            return

        # ── if collect: compact, set savepoint before workers run ─────────────
        if collect == "compact":
            self._savepoint = len(self.messages)

        def get_prompt(idx: int):
            if not prompts:
                return None
            return prompts[idx] if idx < len(prompts) else prompts[-1]

        print(f"[parallel] {len(workers)} worker(s), ctx:{ctx_mode}"
              + (f", file:{os.path.basename(file_path)}" if file_path else "")
              + (f", {'seq' if sequential else 'parallel'}")
              + "...")

        def call_one(idx, host, model, filename):
            prompt = get_prompt(idx)
            msgs   = base_messages + ([{"role": "user", "content": prompt}] if prompt else [])
            url, prov = parse_host(host)
            try:
                if prov == "openai":
                    resp = requests.post(f"{url}/v1/chat/completions",
                                         json={"model": model, "messages": msgs, "stream": False},
                                         timeout=300)
                    resp.raise_for_status()
                    reply = (resp.json().get("choices") or [{}])[0].get("message", {}).get("content", "")
                else:
                    resp = requests.post(f"{url}/api/chat",
                                         json={"model": model, "messages": msgs, "stream": False,
                                               "options": {"num_ctx": self.num_ctx}},
                                         timeout=300)
                    resp.raise_for_status()
                    reply = resp.json().get("message", {}).get("content", "")
            except Exception as e:
                return host, model, filename, None, str(e)
            if filename != "ctx":
                dirpart = os.path.dirname(filename)
                if dirpart:
                    os.makedirs(dirpart, exist_ok=True)
                with open(filename, "w", encoding="utf-8") as f:
                    f.write(reply)
            return host, model, filename, reply, None

        # ── execute workers ────────────────────────────────────────────────────
        ctx_replies: list[tuple] = []
        if sequential:
            results = [call_one(idx, h, m, f) for idx, (h, m, f) in enumerate(workers)]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(workers)) as pool:
                futures = {pool.submit(call_one, idx, h, m, f): (h, m, f)
                           for idx, (h, m, f) in enumerate(workers)}
                results = [future.result() for future in concurrent.futures.as_completed(futures)]

        for host, model, filename, reply, err in results:
            if err:
                print(f"[parallel] {model}@{host} — error: {err}")
            elif filename == "ctx":
                ctx_replies.append((model, reply))
                print(f"[parallel] {model}@{host} → context ({len(reply)} chars)")
            else:
                print(f"[parallel] {model}@{host} → {filename} ({len(reply)} chars)")

        # inject ctx replies into main context
        for model, reply in ctx_replies:
            self.messages.append({"role": "assistant", "content": f"[{model}]\n{reply}"})
            label = f" [{model}] "
            line  = f"{_CYAN}{'─' * 4}{label}{'─' * max(0, 60 - len(label))}{_R}"
            print(f"\n{line}\n{reply}")

        has_files = any(f != "ctx" for _, _, f in workers)
        if has_files:
            print("[parallel] done — use /read <file> to load answers into context")
        else:
            print("[parallel] done")

        # ── collect: compact — run after workers ───────────────────────────────
        if collect == "compact":
            cp_cmd = "/ctx compact savepoint"
            if collect_prof:
                cp_cmd += f" profile: {collect_prof}"
            self._route(cp_cmd, auto=True)

    def _cmd_about(self):
        print(f"""
{_BOLD}1bcoder{_R} — AI coding assistant for resource-constrained environments
{_DIM}Offline-first tool for 1B–7B local language models{_R}

{_CYAN}(c) 2026 Stanislav Zholobetskyi{_R}
{_DIM}https://github.com/szholobetsky/1bcoder{_R}

{_DIM}PhD research: «Intelligent Technology for Software Development and Maintenance Support»{_R}
{_DIM}Institute for Information Recording, National Academy of Sciences of Ukraine, Kyiv{_R}
""")

    def _cmd_help(self, user_input: str):
        parts = user_input.split(None, 2)

        # /help → full help text
        if len(parts) == 1:
            print(HELP_TEXT)
            return

        cmd = parts[1].lstrip('/')
        ctx = len(parts) > 2 and parts[2].strip() == "ctx"

        # /help all ctx — inject full help into context
        if cmd == "all":
            if ctx:
                self.messages.append({"role": "user", "content": f"[help: all commands]\n{HELP_TEXT}"})
                print(f"[help] full help injected into context ({len(HELP_TEXT):,} chars)")
            else:
                print(HELP_TEXT)
            return

        # find paragraphs whose first line starts with /<cmd>
        paragraphs = HELP_TEXT.split('\n\n')
        pattern    = re.compile(r'^/' + re.escape(cmd) + r'(\s|$)', re.MULTILINE)
        matches    = [p.strip() for p in paragraphs if pattern.search(p)]

        if not matches:
            # check if it's a user-defined alias
            alias_key = f"/{cmd}"
            expansion = self._aliases.get(alias_key)
            if expansion:
                print(f"/{cmd}  →  {expansion}  (alias)")
                # if it expands to /agent <name>, show the agent file info
                m = re.match(r'^/agent\s+(\S+)', expansion)
                if m:
                    agent_name = m.group(1)
                    agent_path = self._find_agent_def(agent_name)
                    if agent_path:
                        cfg = self._load_agent_def(agent_path)
                        print(f"  agent file : {agent_path}")
                        if cfg["description"]:
                            print(f"  description: {cfg['description']}")
                        print(f"  max_turns  : {cfg['max_turns']}  auto_exec: {cfg['auto_exec']}  auto_apply: {cfg['auto_apply']}")
                        print(f"  tools      : {', '.join(cfg['tools']) if cfg['tools'] else '(default)'}")
                        if cfg["aliases"]:
                            print(f"  aliases    :")
                            for k, v in cfg["aliases"].items():
                                print(f"    {k} = {v}")
                else:
                    # show help for the top-level target command
                    target = expansion.lstrip('/').split()[0]
                    if target != cmd:
                        target_pattern = re.compile(r'^/' + re.escape(target) + r'(\s|$)', re.MULTILINE)
                        target_matches = [p.strip() for p in paragraphs if target_pattern.search(p)]
                        if target_matches:
                            print()
                            print('\n\n'.join(target_matches))
            else:
                print(f"[help] no section found for '{cmd}'")
                print(f"  try: /help read | /help map | /help fix | /help script | /help mcp | /help parallel | /help bkup | /help ctx")
            return

        result = '\n\n'.join(matches)
        print(result)

        if ctx and not self._in_agent:
            self.messages.append({"role": "user",
                                   "content": f"[help: /{cmd}]\n{result}"})
            print(f"\n[help] /{cmd} injected into context")

    # ── /? ─────────────────────────────────────────────────────────────────────
    # Word search (BM25) over HELP_TEXT and the help of flows, procs, agents,
    # scripts, commands, rubrics, teams and doc/*.md (help_search.py). No LLM call:
    # the model's prompt cache stays as it is.

    _QHELP_SHOW  = 3     # articles taken without a keyboard (script -y, agent)
    _QHELP_LINES = 40    # lines per printed article

    _QHELP_NUMS_RE = re.compile(r"^\d+(?:[\s,]+\d+)*$")

    def _qhelp_pick(self, found: list, nums: str) -> list:
        """'2 3,5' → those articles of found, in the order given, each once."""
        picked = []
        for tok in re.split(r"[\s,]+", nums.strip()):
            n = int(tok)
            if not 1 <= n <= len(found):
                print(f"[?] no article {n} — the search found {len(found)}")
            elif found[n - 1] not in picked:
                picked.append(found[n - 1])
        return picked

    def _cmd_qhelp(self, user_input: str):
        arg = user_input[2:].strip()
        ctx = False
        if arg == "ctx" or arg.endswith(" ctx"):
            ctx, arg = True, arg[:-3].strip()
        if not arg:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /? <words> [ctx]   search the help of commands, flows, procs, agents, scripts, docs;\n"
                  "                          then type the numbers to open: 2 3,5 (Enter: none)\n"
                  "       /? <N ...> [ctx]   open articles of the last search again\n"
                  "  ctx adds the opened articles to the context")
            return
        hs = _help_search()
        if self._QHELP_NUMS_RE.match(arg):         # articles of the last search
            last = getattr(self, "_qhelp_last", [])
            shown = self._qhelp_pick(last, arg)
            if not shown:
                return
        else:
            bases = [BCODER_DIR, HOME_BCODER_DIR, INSTALL_BCODER_DIR]
            sig = hs.signature(bases)
            cached = getattr(self, "_qhelp_cache", None)
            if not cached or cached[0] != sig:     # read once a session, again when a file comes or goes
                cached = self._qhelp_cache = (sig, hs.collect(HELP_TEXT, bases))
            arts = cached[1]
            found = hs.search(arts, arg, top_k=10)
            self._qhelp_last = found
            if not found:
                print(f"[?] nothing found for: {arg}  ({len(arts)} articles searched)")
                return
            print(f"[?] {len(found)} of {len(arts)} articles for: {arg}")
            for i, a in enumerate(found, 1):
                print(f"  {i:>2}. {_DIM}{a['kind']:<7}{_R} {a['title'][:90]}")
            if getattr(self, "_script_auto", False) or self._in_agent:
                shown = found[:self._QHELP_SHOW]   # no keyboard: the top ones
            else:
                try:
                    nums = _input(f"  open (e.g. 2 3,5; Enter: none){' → context' if ctx else ''}: ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    nums = ""
                if not nums:
                    return
                if not self._QHELP_NUMS_RE.match(nums):
                    print(f"[?] numbers only, e.g. 2 3,5 — got: {nums}")
                    return
                shown = self._qhelp_pick(found, nums)
                if not shown:
                    return
        for a in shown:
            self._qhelp_print(a, self._qhelp_last.index(a) + 1, full=True)
        text = "\n\n".join(f"[{a['kind']}: {a['name']}]\n{a['text']}" for a in shown)
        self._note_offered(text)
        if ctx and not self._in_agent:
            self.messages.append({"role": "user", "content": f"[help: /? {arg}]\n{text}"})
            print(f"\n[?] {len(shown)} article(s) added to context (~{len(text) // 4} tok)")

    def _qhelp_print(self, a: dict, n: int, full: bool = False):
        lines = a["text"].splitlines()
        cut = not full and len(lines) > self._QHELP_LINES
        src = a["path"] if a["path"] == "HELP_TEXT" else os.path.relpath(a["path"]) \
            if os.path.splitdrive(a["path"])[0] == os.path.splitdrive(os.getcwd())[0] else a["path"]
        self._jev_out(f"\n{_LBLUE}── {n}. {a['kind']} {a['name']}{_R}  {_DIM}{src}{_R}")
        for ln in lines[:self._QHELP_LINES] if cut else lines:
            self._jev_out(ln)
        if cut:
            self._jev_out(f"{_DIM}… {len(lines) - self._QHELP_LINES} more line(s): /? {n}{_R}")

    def _cmd_map(self, user_input: str):
        parts = user_input.split(None, 2)
        sub   = parts[1] if len(parts) > 1 else ""

        if sub == "index":
            raw   = parts[2].strip() if len(parts) > 2 else "."
            toks  = raw.split()
            root  = os.path.abspath(toks[0])
            depth = int(toks[1]) if len(toks) > 1 and toks[1].isdigit() else 2
            self._map_index(root, depth)
        elif sub == "find":
            # Strip stray quote chars -- neither find's nor trace's query
            # language uses them for anything, but agents/models routinely
            # wrap the term in quotes (mimicking /web search or
            # /flow deepagent_code "text" conventions) and that would
            # otherwise become part of the literal search term, silently
            # matching nothing. Confirmed on a real CBC run's research agent
            # writing ACTION: /map find "validate_task" -d 1.
            query = parts[2].strip().replace('"', '').replace("'", '') if len(parts) > 2 else ""
            if not os.path.exists(os.path.join(BCODER_DIR, "map.txt")):
                _warn("[map] map.txt not found. /map index can take a long time on large projects.")
                if not self._confirm("[map] run /map index now? [Y/n]:"):
                    return
                self._map_index(os.path.abspath("."), 2)
            self._map_find(query)
        elif sub == "trace":
            query = parts[2].strip().replace('"', '').replace("'", '') if len(parts) > 2 else ""
            if not os.path.exists(os.path.join(BCODER_DIR, "map.txt")):
                _warn("[map] map.txt not found. /map index can take a long time on large projects.")
                if not self._confirm("[map] run /map index now? [Y/n]:"):
                    return
                self._map_index(os.path.abspath("."), 2)
            self._map_trace(query)
        elif sub == "diff":
            self._map_diff()
        elif sub == "idiff":
            raw   = parts[2].strip() if len(parts) > 2 else "."
            toks  = raw.split()
            root  = os.path.abspath(toks[0])
            depth = int(toks[1]) if len(toks) > 1 and toks[1].isdigit() else 2
            self._map_index(root, depth)
            self._map_diff()
            self._map_delta_asymmetry()
        elif sub == "keyword":
            rest  = parts[2].strip() if len(parts) > 2 else ""
            rtoks = rest.split()
            sub2  = rtoks[0] if rtoks else ""
            if sub2 == "index":
                if not os.path.exists(os.path.join(BCODER_DIR, "map.txt")):
                    _warn("[map] map.txt not found. /map index can take a long time on large projects.")
                    if not self._confirm("[map] run /map index now? [Y/n]:"):
                        return
                    self._map_index(os.path.abspath("."), 2)
                self._map_keyword_index()
            elif sub2 == "extract":
                if not os.path.exists(os.path.join(BCODER_DIR, "keyword.txt")):
                    _info("[map] keyword.txt not found — running /map keyword index first...")
                    if not os.path.exists(os.path.join(BCODER_DIR, "map.txt")):
                        _warn("[map] map.txt not found. /map index can take a long time on large projects.")
                        if not self._confirm("[map] run /map index now? [Y/n]:"):
                            return
                        self._map_index(os.path.abspath("."), 2)
                    self._map_keyword_index()
                self._map_keyword_extract(rtoks[1:])
            else:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage:")
                print("  /map keyword index                  — build .1bcoder/keyword.txt from map.txt")
                print("  /map keyword extract <text> [-a|-f] — extract known keywords from text")
                print("  /map keyword extract <file> [-a|-f] — extract known keywords from file")
                print("  -a  alphabetical order   -f  frequency order (most common first)")
        else:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage:")
            print("  /map index [path] [2|3]        — scan project, build .1bcoder/map.txt")
            print("  /map find                      — inject full map into context")
            print("  /map find term                 — filename contains term")
            print("  /map find !term                — exclude if filename contains term")
            print("  /map find \\term               — include block if any child line contains term")
            print("  /map find \\!term              — exclude block if any child contains term")
            print("  /map find -term                — show ONLY child lines containing term")
            print("  /map find -!term               — hide child lines containing term")
            print("  /map find +term                — like -term but also hides files with no matching children")
            print("  combine freely: auth \\register !mock -!deprecated -y -d 2")
            print("  /map trace <identifier> [-d N] [-y]   — follow call chain backwards from identifier")
            print("  /map diff                      — diff map.txt vs map.prev.txt (no re-index)")
            print("  /map idiff [path] [2|3]        — re-index then diff + ORPHAN_DRIFT + GHOST alert")
            print("  /map keyword index             — build keyword vocabulary from map.txt")
            print("  /map keyword extract <text>    — extract known keywords from text or file")

    def _map_index(self, root: str, depth: int = 2):
        if not os.path.isdir(root):
            print(f"not a directory: {root}")
            return
        depth = max(2, min(depth, 3))
        print(f"[map] scanning {root} (depth {depth}) ...")

        os.makedirs(BCODER_DIR, exist_ok=True)
        map_path  = os.path.join(BCODER_DIR, "map.txt")
        map_text = map_index.build_map(root, depth, map_path=map_path)
        prev_path = os.path.join(BCODER_DIR, "map.prev.txt")

        # partial scan: root is a subfolder of WORKDIR
        rel_root = os.path.relpath(root, WORKDIR).replace("\\", "/")
        is_partial = rel_root != "." and not rel_root.startswith("..")

        if is_partial:
            # adjust paths so they are relative to WORKDIR, not subfolder
            map_text = _adjust_map_paths(map_text, rel_root)
            # save segment file in .1bcoder/
            seg_name = _path_to_seg_name(rel_root)
            seg_path = os.path.join(BCODER_DIR, seg_name)
            with open(seg_path, "w", encoding="utf-8") as f:
                f.write(map_text)
            print(f"[map] partial index → {seg_path}")
            # patch map.txt: remove stale blocks, append new content
            if os.path.exists(map_path):
                import shutil
                shutil.copy2(map_path, prev_path)
                removed = _map_patch_remove(map_path, rel_root)
                # strip comment header from partial map before appending
                sep = "\n\n"
                first_sep = map_text.find(sep)
                body = map_text[first_sep + len(sep):] if first_sep != -1 else map_text
                with open(map_path, "a", encoding="utf-8") as f:
                    f.write(sep + body)
                print(f"[map] patched map.txt (removed {removed}, appended {body.count(chr(10)+chr(10))+1} blocks)")
            else:
                with open(map_path, "w", encoding="utf-8") as f:
                    f.write(map_text)
                print(f"[map] created map.txt from partial index")
        else:
            # full scan — overwrite map.txt
            if os.path.exists(map_path):
                import shutil
                shutil.copy2(map_path, prev_path)
            with open(map_path, "w", encoding="utf-8") as f:
                f.write(map_text)
            print(f"[map] indexed → {map_path}")

    def _map_keyword_index(self):
        """Scan map.txt, extract all identifiers/words → .1bcoder/keyword.txt (CSV)."""
        import csv as _csv
        from collections import defaultdict
        map_path = os.path.join(BCODER_DIR, "map.txt")
        kw_path  = os.path.join(BCODER_DIR, "keyword.txt")
        if not os.path.exists(map_path):
            _err("map.txt not found — run /map index first")
            return
        with open(map_path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        token_re = re.compile(r'[a-zA-Z_][a-zA-Z0-9_]{1,}')  # identifiers ≥ 2 chars
        word_lines: dict = defaultdict(set)
        for lineno, line in enumerate(lines, 1):
            for m in token_re.finditer(line):
                word_lines[m.group()].add(lineno)
        sorted_words = sorted(word_lines, key=str.lower)
        with open(kw_path, "w", encoding="utf-8", newline="") as f:
            w = _csv.writer(f)
            w.writerow(["word", "count", "lines"])
            for word in sorted_words:
                lns = sorted(word_lines[word])
                w.writerow([word, len(lns), ";".join(str(l) for l in lns)])
        _ok(f"[keyword] {len(sorted_words)} keywords → {kw_path}")

    def _map_keyword_extract(self, args: list):
        """Extract words from text/file that are present in keyword.txt."""
        import csv as _csv
        kw_path = os.path.join(BCODER_DIR, "keyword.txt")
        if not os.path.exists(kw_path):
            _err("keyword.txt not found — run /map keyword index first")
            return
        sort_alpha  = "-a" in args
        sort_count  = "-s" in args
        fuzzy       = "-f" in args
        like        = "-l" in args
        show_counts = "-n" in args
        csv_out     = "-c" in args
        show_origin = "-o" in args
        src_tokens  = [a for a in args if a not in ("-a", "-s", "-f", "-l", "-n", "-c", "-o")]
        if not src_tokens:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /map keyword extract <text or file> [-a] [-s] [-f] [-l] [-n] [-c] [-o]")
            return
        # load keyword vocab: word → count
        _csv.field_size_limit(10_000_000)  # lines field can be large for common words
        kw_freq: dict = {}
        with open(kw_path, encoding="utf-8", newline="") as f:
            reader = _csv.reader(f)
            next(reader, None)  # skip header
            for row in reader:
                if len(row) >= 2:
                    try:
                        kw_freq[row[0]] = int(row[1])
                    except ValueError:
                        pass
        # resolve source: single existing file, or inline text
        source = " ".join(src_tokens)
        if len(src_tokens) == 1 and os.path.exists(src_tokens[0]):
            try:
                with open(src_tokens[0], encoding="utf-8", errors="replace") as f:
                    text = f.read()
                _info(f"[keyword extract] reading {src_tokens[0]}")
            except OSError as e:
                _err(e); return
        else:
            text = source
        token_re = re.compile(r'[a-zA-Z_][a-zA-Z0-9_]{1,}')
        seen: dict = {}  # real keyword → order of first query-token match
        if fuzzy:
            # precompute subword sets for all keywords (real identifiers only stored)
            kw_parts = {kw: frozenset(_split_identifier(kw)) for kw in kw_freq}
            for i, m in enumerate(token_re.finditer(text)):
                # require subwords >= 5 chars to skip common English stopwords
                # (is, in, as, it, of, by, we, to, for, all, and, any, the, main, pull, code ...)
                query_parts = frozenset(
                    w for w in _split_identifier(m.group()) if len(w) >= 5
                )
                if not query_parts:
                    continue
                for kw, kp in kw_parts.items():
                    # keyword matches if ALL query subwords are present in keyword's subwords
                    if query_parts <= kp and kw not in seen:
                        seen[kw] = i
        elif like:
            for i, m in enumerate(token_re.finditer(text)):
                token = m.group().lower()
                for j, kw in enumerate(kw_freq):
                    if token in kw.lower() and kw not in seen:
                        seen[kw] = i * 100000 + j
        else:
            # default: exact identifier match
            kw_set = set(kw_freq)
            for i, m in enumerate(token_re.finditer(text)):
                w = m.group()
                if w in kw_set and w not in seen:
                    seen[w] = i
        if not seen:
            print("(no matching keywords found)")
            return
        if sort_alpha:
            result = sorted(seen, key=lambda w: w.lower())
        elif sort_count or show_counts:
            result = sorted(seen, key=lambda w: (-kw_freq[w], w.lower()))
        else:
            result = sorted(seen, key=lambda w: (seen[w], w.lower()))
        if show_origin:
            map_path = os.path.join(BCODER_DIR, "map.txt")
            line_to_file = map_query._build_line_to_file(map_path)
            # load line numbers column from keyword.txt
            kw_lines: dict = {}
            with open(kw_path, encoding="utf-8", newline="") as f:
                reader2 = _csv.reader(f)
                next(reader2, None)
                for row in reader2:
                    if len(row) >= 3 and row[0] in seen:
                        kw_lines[row[0]] = [int(x) for x in row[2].split(";") if x]
            lines_out = []
            for w in result:
                label = f"{w}({kw_freq[w]})" if show_counts else w
                files: list = []
                seen_files: set = set()
                for ln in kw_lines.get(w, []):
                    f = line_to_file.get(ln)
                    if f and f not in seen_files:
                        seen_files.add(f)
                        files.append(f)
                lines_out.append(f"{label} -> {', '.join(files)}" if files else label)
            print("\n".join(lines_out))
            return
        if show_counts:
            items = [f"{w}({kw_freq[w]})" for w in result]
        else:
            items = list(result)
        if csv_out:
            print(", ".join(items))
        else:
            print("\n".join(items))

    def _map_find(self, query: str):
        map_path = os.path.join(BCODER_DIR, "map.txt")
        if not os.path.exists(map_path):
            print("[map] no map.txt found — run /map index first")
            return

        tokens   = query.split()
        auto_yes = "-y" in tokens

        # parse -d N depth flag
        depth = 3
        clean_tokens = []
        i = 0
        while i < len(tokens):
            if tokens[i] == "-d" and i + 1 < len(tokens) and tokens[i+1].isdigit():
                depth = int(tokens[i+1])
                i += 2
            elif tokens[i] != "-y":
                clean_tokens.append(tokens[i])
                i += 1
            else:
                i += 1
        clean_q = " ".join(clean_tokens)

        hits, result = map_query.find_map(map_path, clean_q)

        # apply depth filter
        def _depth_filter(block: str) -> str:
            lines = block.split('\n')
            if depth == 1:
                return lines[0]
            if depth == 2:
                kept = [l for l in lines[1:] if 'links' not in l]
                return lines[0] + ('\n' + '\n'.join(kept) if kept else '')
            return block  # depth 3 — full block

        if depth < 3 and hits:
            hits   = [_depth_filter(b) for b in hits]
            result = '\n'.join(hits)

        if not clean_q:
            # full map
            print(result)
            if auto_yes or self._confirm("  add full map to context? [Y/n]:", ctx_add=result):
                if not self._in_agent:
                    self.messages.append({"role": "user", "content": f"[project map]\n{result}"})
                print("[map] full map injected into context")
            return

        if not hits:
            print(f"[map] no matches for: {clean_q}")
            return

        print(result)
        print(f"\n[map] {len(hits)} match(es)")

        paths = [b.split('\n')[0].strip() for b in hits]
        self._vars["map_files"] = ",".join(paths)
        print(f"[map] {{{{map_files}}}} set — {len(paths)} file(s)")

        if auto_yes or self._confirm("  add to context? [Y/n]:", ctx_add=result):
            if not self._in_agent:
                self.messages.append({"role": "user",
                                       "content": f"[map find: {clean_q}]\n{result}"})
            print("[map] injected into context")

    def _map_trace(self, query: str):
        tokens   = query.split()
        auto_yes = "-y" in tokens
        tokens   = [t for t in tokens if t != "-y"]

        # extract -d N
        max_depth = 8
        di = next((i for i, t in enumerate(tokens) if t == "-d"), None)
        if di is not None and di + 1 < len(tokens) and tokens[di + 1].isdigit():
            max_depth = int(tokens[di + 1])
            tokens = tokens[:di] + tokens[di + 2:]

        if not tokens:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /map trace <identifier> [-d N] [-y]")
            print("       /map trace <start> <end> [-y]   — find path between two points")
            return

        map_path = os.path.join(BCODER_DIR, "map.txt")
        if not os.path.exists(map_path):
            print("[map] no map.txt found — run /map index first")
            return

        if tokens[0] == "deps" and len(tokens) >= 2:
            # forward dependency tree: what does this identifier depend on?
            identifier  = tokens[1]
            leaves_only = "-leaf" in tokens
            result = map_query.trace_deps(map_path, identifier, max_depth, leaves_only)
            label  = f"deps:{identifier}"
            if result is None:
                print(f"[map] '{identifier}' not found in any defines — try /map find \\{identifier}")
                return
            print(result)
            print()
            if auto_yes or self._confirm("  add to context? [Y/n]:", ctx_add=result):
                if not self._in_agent:
                    self.messages.append({"role": "user",
                                           "content": f"[map trace: {label}]\n{result}"})
                print("[map] trace injected into context")

        elif len(tokens) >= 2:
            # pathfinding mode with [Y/c/n] loop for alternative paths
            start_id, end_id = tokens[0], tokens[1]
            label    = f"{start_id} → {end_id}"
            blocked   = set()
            path_idx  = 1
            collected = []   # paths added to context so far
            auto_loop = 0    # remaining auto-Y iterations from /l

            while True:
                result, intermediates = map_query.find_path(
                    map_path, start_id, end_id, blocked, path_idx)
                print(result)
                print()
                if intermediates is None:
                    break
                if auto_yes or auto_loop > 0 or self._auto_apply:
                    collected.append(result)
                    blocked |= intermediates
                    path_idx += 1
                    if auto_loop > 0:
                        auto_loop -= 1
                    if auto_yes or self._auto_apply:
                        break
                    continue
                ans = _input("  [Y]es add + next / [s]kip next / [l]oop N / [n]o stop: ").strip().lower()
                if ans in ("y", "yes", ""):
                    collected.append(result)
                    blocked |= intermediates
                    path_idx += 1
                elif ans in ("s", "skip"):
                    blocked |= intermediates
                    path_idx += 1
                elif ans.startswith("l"):
                    # "l" → ask, "l 10" or "l10" → parse inline
                    parts = ans.split()
                    n_str = parts[1] if len(parts) > 1 else re.sub(r'\D', '', ans)
                    if n_str.isdigit() and int(n_str) > 0:
                        auto_loop = int(n_str)
                    else:
                        n_str = _input("  how many paths? ").strip()
                        auto_loop = int(n_str) if n_str.isdigit() else 1
                    # collect current path and start looping
                    collected.append(result)
                    blocked |= intermediates
                    path_idx += 1
                    auto_loop -= 1   # one already consumed above
                else:
                    break

            if collected:
                content = "\n\n".join(collected)
                if not self._in_agent:
                    self.messages.append({"role": "user",
                                           "content": f"[map trace: {label}]\n{content}"})
                print(f"[map] {len(collected)} path(s) injected into context")

        else:
            # single-identifier BFS tree (existing behaviour)
            identifier = tokens[0]
            result = map_query.trace_map(map_path, identifier, max_depth)
            label  = identifier
            if result is None:
                print(f"[map] '{identifier}' not found in any defines — try /map find \\{identifier}")
                return
            print(result)
            print()
            if auto_yes or self._confirm("  add to context? [Y/n]:", ctx_add=result):
                if not self._in_agent:
                    self.messages.append({"role": "user",
                                           "content": f"[map trace: {label}]\n{result}"})
                print("[map] trace injected into context")

    def _map_diff(self):
        map_path  = os.path.join(BCODER_DIR, "map.txt")
        prev_path = os.path.join(BCODER_DIR, "map.prev.txt")

        if not os.path.exists(map_path):
            print("[map] no map.txt — run /map index first")
            return
        if not os.path.exists(prev_path):
            print("[map] no map.prev.txt — run /map index at least twice to get a diff")
            return

        old_defs, _ = map_query.parse_map(prev_path)
        new_defs, _ = map_query.parse_map(map_path)

        all_files = sorted(set(old_defs) | set(new_defs))
        lines_out  = ["[map diff]  map.prev.txt → map.txt"]
        changes    = 0

        for frel in all_files:
            in_old = frel in old_defs
            in_new = frel in new_defs

            if in_old and not in_new:
                lines_out.append(f"\n- {frel}  (file removed from index)")
                changes += 1
                continue
            if in_new and not in_old:
                new_names = sorted(new_defs[frel])
                lines_out.append(f"\n+ {frel}  (new file)")
                if new_names:
                    lines_out.append(f"  + defines: {', '.join(new_names)}")
                changes += 1
                continue

            # both present — compare defines
            old_names = set(old_defs[frel])
            new_names = set(new_defs[frel])
            removed   = sorted(old_names - new_names)
            added     = sorted(new_names - old_names)

            if removed or added:
                lines_out.append(f"\n  {frel}")
                for n in removed:
                    ln = old_defs[frel][n]
                    lines_out.append(f"  - defines: {n}(ln:{ln})")
                for n in added:
                    ln = new_defs[frel][n]
                    lines_out.append(f"  + defines: {n}(ln:{ln})")
                if removed:
                    lines_out.append(f"  ! WARNING: {len(removed)} identifier(s) removed")
                changes += 1

        if changes == 0:
            lines_out.append("\n  (no changes detected)")

        result = "\n".join(lines_out)
        print("\n".join(_cdiff(l) for l in lines_out))
        print()

        if changes > 0 and self._confirm("  add diff to context? [Y/n]:", ctx_add=result):
            if not self._in_agent:
                self.messages.append({"role": "user", "content": result})
            print(f"{_GREEN}[map] diff injected into context{_R}")

    def _map_delta_asymmetry(self):
        """Print ORPHAN_DRIFT + GHOST alerts after a re-index. Called automatically by /map idiff."""
        map_path  = os.path.join(BCODER_DIR, "map.txt")
        prev_path = os.path.join(BCODER_DIR, "map.prev.txt")
        if not os.path.exists(prev_path):
            return  # first run, no baseline
        result = map_query.idiff_report(prev_path, map_path)
        for line in result.splitlines():
            if 'DEGRADATION' in line or 'GHOST ALERT' in line or line.startswith('  !'):
                print(f"{_RED}{line}{_R}")
            elif 'HEALING' in line:
                print(f"{_GREEN}{line}{_R}")
            elif line.startswith('new orphans') or line.startswith('  +') or line.startswith('    called'):
                print(line)

# ── agent ───────────────────────────────────────────────────────────────────

    def _load_agent_config(self) -> dict:
        """Read .1bcoder/agent.txt → dict with keys: max_turns, auto_apply, tools, advanced_tools."""
        config = {
            "max_turns": 10,
            "auto_apply": True,
            "tools": list(DEFAULT_AGENT_TOOLS),
            "advanced_tools": list(DEFAULT_AGENT_TOOLS_ADVANCED),
        }
        if not os.path.exists(AGENT_CONFIG_FILE):
            return config
        tools = []
        advanced_tools = []
        in_tools = False
        in_advanced = False
        with open(AGENT_CONFIG_FILE, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip()
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                if stripped.startswith("max_turns"):
                    try:
                        config["max_turns"] = int(stripped.split("=", 1)[1].strip())
                    except (ValueError, IndexError):
                        pass
                    in_tools = in_advanced = False
                elif stripped.startswith("auto_apply"):
                    val = stripped.split("=", 1)[1].strip().lower()
                    config["auto_apply"] = val in ("true", "1", "yes")
                    in_tools = in_advanced = False
                elif stripped.startswith("advanced_tools"):
                    in_tools = False
                    in_advanced = True
                elif stripped.startswith("tools"):
                    in_tools = True
                    in_advanced = False
                elif (in_tools or in_advanced) and (line.startswith("    ") or line.startswith("\t")):
                    if in_tools:
                        tools.append(stripped)
                    else:
                        advanced_tools.append(stripped)
        if tools:
            config["tools"] = tools
        if advanced_tools:
            config["advanced_tools"] = advanced_tools
        return config

    def _agent_confirm(self, cmd: str):
        """Interactive prompt for an agent action.
        Returns (action, value):
          ('run',      cmd_str)   — execute (possibly edited) command
          ('skip',     None)      — skip this action
          ('quit',     None)      — stop the agent
          ('feedback', text)      — inject user note, skip action
        """
        while True:
            try:
                answer = _input("  execute? [Y/n/e/f/q]: ").strip()
            except (EOFError, KeyboardInterrupt):
                return ('quit', None)
            al = answer.lower()
            if al in ('', 'y'):
                return ('run', cmd)
            if al == 'q':
                return ('quit', None)
            if al == 'n':
                return ('skip', None)
            if al == 'e':
                print(f"  {_DIM}current:{_R} {_YELL}{cmd}{_R}")
                # try to copy to clipboard so user can Ctrl+V and edit
                _clipped = False
                try:
                    import ctypes
                    ctypes.windll.user32.OpenClipboard(0)
                    ctypes.windll.user32.EmptyClipboard()
                    encoded = cmd.encode('utf-16-le') + b'\x00\x00'
                    hMem = ctypes.windll.kernel32.GlobalAlloc(0x0002, len(encoded))
                    pMem = ctypes.windll.kernel32.GlobalLock(hMem)
                    ctypes.memmove(pMem, encoded, len(encoded))
                    ctypes.windll.kernel32.GlobalUnlock(hMem)
                    ctypes.windll.user32.SetClipboardData(13, hMem)  # CF_UNICODETEXT
                    ctypes.windll.user32.CloseClipboard()
                    _clipped = True
                except Exception:
                    pass
                if _clipped:
                    print(f"  {_DIM}[copied to clipboard — paste with Ctrl+V]{_R}")
                try:
                    new_cmd = _input("  edit> ").strip()
                except (EOFError, KeyboardInterrupt):
                    return ('quit', None)
                return ('run', new_cmd if new_cmd else cmd)
            if al == 'f':
                print(f"  {_DIM}feedback to AI (blank = cancel):{_R}")
                try:
                    fb = _input("  > ").strip()
                except (EOFError, KeyboardInterrupt):
                    return ('quit', None)
                if fb:
                    return ('feedback', fb)
                continue  # blank → re-prompt
            # unknown key → re-prompt

    def _agent_exec(self, cmd: str, auto_apply: bool) -> str:
        """Run a /command, capture and return its output as a string.

        Uses a Tee so the user still sees output in real time.
        In auto_apply mode, confirmation prompts are bypassed (→ True).
        """
        import io

        class _Tee(io.StringIO):
            def __init__(self, real):
                super().__init__()
                self._real = real
            def write(self, s):
                self._real.write(s)
                return super().write(s)
            def flush(self):
                self._real.flush()
                super().flush()

        tee = _Tee(sys.stdout)
        # auto_apply is this command's default; the session mode (/yes, Shift+Tab / F2)
        # wins — _confirm and _input read _APPROVAL, live
        _APPROVAL.push(auto_apply)
        was_auto_apply = self._auto_apply
        self._auto_apply = _APPROVAL.auto()

        original_stdout = sys.stdout
        sys.stdout = tee
        try:
            self._route(cmd, auto=True)
        except SystemExit:
            pass
        finally:
            sys.stdout = original_stdout
            _APPROVAL.pop()
            self._auto_apply = was_auto_apply

        return tee.getvalue().strip() or "(no output)"

    # ── aliases ────────────────────────────────────────────────────────────────

    def _load_aliases(self) -> dict:
        """Load aliases from global then local aliases.txt (local overrides global)."""
        aliases = {}
        for path in (GLOBAL_ALIASES_FILE, ALIASES_FILE):
            if not os.path.exists(path):
                continue
            for line in open(path, encoding="utf-8"):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    name, _, value = line.partition("=")
                    name  = name.strip()
                    value = value.strip()
                    if name:
                        if not name.startswith("/"):
                            name = "/" + name
                        aliases[name] = value
        return aliases

    def _expand_alias(self, user_input: str, depth: int = 0) -> str:
        """Expand a single alias level. {{args}} is replaced by everything after the command name."""
        if depth > 10:
            return user_input
        parts      = user_input.split(None, 1)
        name       = parts[0]
        args       = parts[1] if len(parts) > 1 else ""
        template   = self._aliases.get(name)
        if template is None:
            return user_input
        if "{{args}}" in template:
            expanded = template.replace("{{args}}", args)
        else:
            expanded = (template + (" " + args if args else "")).strip()
        return self._expand_alias(expanded, depth + 1)

    def _cmd_alias(self, user_input: str):
        rest = user_input[6:].strip()   # strip "/alias"
        if not rest or rest == "list":
            if not self._aliases:
                print("[aliases] none defined")
            else:
                for name, value in sorted(self._aliases.items()):
                    print(f"  {name} = {value}")
            return
        if rest.startswith("clear"):
            name = rest[5:].strip()
            if not name.startswith("/"):
                name = "/" + name
            if name in self._aliases:
                del self._aliases[name]
                _ok(f"[alias] removed {name}")
            else:
                print(f"[alias] {name} not found")
            return
        if rest.startswith("save"):
            name = rest[4:].strip()
            if not name.startswith("/"):
                name = "/" + name
            if name not in self._aliases:
                print(f"[alias] {name} not defined")
                return
            os.makedirs(BCODER_DIR, exist_ok=True)
            lines = []
            if os.path.exists(ALIASES_FILE):
                lines = open(ALIASES_FILE, encoding="utf-8").readlines()
            # replace existing entry or append
            key = name + " ="
            new_line = f"{name} = {self._aliases[name]}\n"
            replaced = False
            for i, l in enumerate(lines):
                if l.strip().startswith(name + " =") or l.strip().startswith(name + "="):
                    lines[i] = new_line
                    replaced = True
                    break
            if not replaced:
                lines.append(new_line)
            with open(ALIASES_FILE, "w", encoding="utf-8") as f:
                f.writelines(lines)
            _ok(f"[alias] saved {name} to {ALIASES_FILE}")
            return
        if "=" in rest:
            name, _, value = rest.partition("=")
            name  = name.strip()
            value = value.strip()
            if not name.startswith("/"):
                name = "/" + name
            self._aliases[name] = value
            _ok(f"[alias] {name} = {value}")
            return
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /alias [list] | /alias /name = expansion | /alias clear /name | /alias save /name")

    # ── /ask ───────────────────────────────────────────────────────────────────

    def _truncate_ask_result(self, cmd: str, result: str) -> str:
        """Truncate a tool result that is too large for a small model's context.
        Override limits with: /param ask_limit 4000  /param ask_show 2000"""
        limit = int(self.params.get("ask_limit", ASK_RESULT_LIMIT_CHARS))
        show  = int(self.params.get("ask_show",  ASK_RESULT_SHOW_CHARS))
        if len(result) <= limit:
            return result
        truncated = result[:show]
        c = cmd.lstrip().lower()
        if c.startswith("/map find"):
            hint = "add more keywords, use -d 1 or -d 2, or add !exclude terms"
        elif c.startswith("/map trace"):
            hint = "use -d 2 to limit depth"
        elif c.startswith("/map keyword"):
            hint = "use -c flag for comma output or add a more specific phrase"
        elif c.startswith("/tree"):
            hint = "use /tree <subfolder> or /tree -d 2 to narrow down"
        elif c.startswith("/find"):
            hint = "add -f or -c flag, use --ext, or make the pattern more specific"
        elif c.startswith("/read"):
            # extract filename from cmd for a specific hint
            parts = cmd.split()
            fname = parts[1] if len(parts) > 1 else "file"
            hint = f"use a line range, e.g. /read {fname} 1-50"
        else:
            hint = "refine your query to get fewer results"
        return f"{truncated}\n[TRUNCATED — result too large for context. {hint}]"

    # ── shared agent loop ──────────────────────────────────────────────────────

    _STEP_TURNS = 4      # --done: turns a plan step may take before the loop moves on
    _DONE_RE    = re.compile(r'^DONE:[ \t]*(.+)$', re.MULTILINE)       # capitals, line start only
    _PREPLAN_RE = re.compile(r'^\s*\d+[.)]\s+(.+)$', re.MULTILINE)

    def _agent_tool_allowed(self, cmd: str) -> bool:
        """An agent file's `tools =` is enforced: a model's ACTION outside it is not
        run (gemma ran /tree, not a codex tool, copying a hint). No list = any."""
        names = getattr(self, "_agent_tool_names", None)
        if not names:
            return True
        words = cmd.lstrip("/").split()
        # a tool may be several words ("flow keep status", "flow glossary show"): it allows the
        # actions that start with all of its words (two words at most were checked before, so a
        # three-word tool was never allowed)
        return bool(words) and any(words[:len(n.split())] == n.split() for n in names)

    def _run_agent_loop(self, label, agent_msgs, max_turns, auto_exec, auto_apply, *args, **kw):
        """The agent loop inside the session's approval mode: auto_exec is this agent's
        default, /yes and Shift+Tab / F2 (while it works) switch it, live (_APPROVAL)."""
        _APPROVAL.push(auto_exec)
        try:
            return self._agent_loop_body(label, agent_msgs, max_turns, auto_exec, auto_apply,
                                         *args, **kw)
        finally:
            _APPROVAL.pop()

    def _agent_loop_body(self, label, agent_msgs, max_turns, auto_exec, auto_apply,
                         plan_steps=None, use_procs=False, plan_context="", on_done="",
                         preplan=False, done_mode=False, soft=False):
        """Shared loop for /ask, /agent, and future custom agents.
        preplan:   turn 1 writes a numbered pre-plan first (its ACTIONs run); its items
                   become the first plan steps, the given plan follows. Implies done_mode.
        done_mode: a plan step stays until the reply has a line "DONE: <conclusion>"
                   (at most _STEP_TURNS turns); the conclusions go into the summary.
                   A DONE in a reply that also has an ACTION does not count: it is written
                   before the result is seen; nor does one when no ACTION ran since the last
                   DONE — with soft it is taken, marked [no evidence]."""
        # a command only where ACTION: starts the line (indent allowed), as the action-required
        # gate reads it — no "1. ACTION:", "- ACTION:", `ACTION:`. qwen3.5:2b quoted "via an
        # `ACTION: /save_code calc.py` command via the tool interface…" mid-sentence and every
        # word became a file; a pre-plan "1. ACTION: /x" ran on turn 1 and again as its step
        ACTION_RE   = re.compile(r'^[ \t]*(?i:ACTION):[ \t]*(/\S+(?:[ \t]+[^\n]+)?)', re.MULTILINE)
        plan_steps  = list(plan_steps) if plan_steps else []
        total_plan  = len(plan_steps)
        done_mode   = done_mode or preplan
        cur_step    = None          # done_mode: (number, text) of the step in work
        step_used   = 0             # done_mode: turns spent on cur_step
        step_log: list = []         # done_mode: (number, step, conclusion)
        self._agent_step_log = step_log     # a flow reads the conclusions after the loop (deepagent_planning)
        done_early  = False         # done_mode: the last reply had DONE next to an ACTION
        looked      = False         # done_mode: an ACTION ran since the last DONE (a DONE needs one)
        done_unseen = False         # done_mode: the last reply had DONE without any look
        rounds: list = []           # done_mode: ([c]ontinue request, [its DONE conclusions]) per round
        if preplan:
            given = ("\nThe plan you will follow after it:\n"
                     + "\n".join(f"{i}. {s}" for i, s in enumerate(plan_steps, 1))) if plan_steps else ""
            agent_msgs.append({"role": "user", "content":
                "[pre-plan] Before you start, write a numbered list (3-5 items) of what you need "
                "to find out or do for this task — one line each." + given +
                "\nThen start on item 1 with an ACTION line, e.g. ACTION: /tree"})

        def _steps_text() -> str:
            """The step conclusions, then each [c]ontinue request with the DONEs that followed it."""
            out = [f"{n}. {s} — {c}" for n, s, c in step_log]
            for ask, done in rounds:
                out.append(f"Continue: {ask}")
                out += [f"  - {c}" for c in done] or ["  (no DONE)"]
            return "\n".join(out)

        def _result(last_text: str) -> str:
            """What [s]ummary carries: the step conclusions, then the final reply."""
            if not step_log and not rounds:
                return last_text
            return f"Steps:\n{_steps_text()}\n\n{last_text}"

        def _steps_msg() -> list:
            """[a]ll: the step conclusions after the conversation, as one message."""
            if not step_log and not rounds:
                return []
            return [{"role": "user", "content": f"[{label} steps]\n{_steps_text()}"}]

        def _show_steps():
            if step_log or rounds:
                print(f"{_CYAN}{_BOLD}[{label}] steps:{_R}")
                for n, s, c in step_log:                   # the conclusion bright: it is the result
                    self._jev_out(f"  {n}. {s}\n     {_BOLD}→ {c}{_R}")
                for ask, done in rounds:
                    self._jev_out(f"  {_CYAN}continue:{_R} {ask}")
                    for c in done:
                        self._jev_out(f"     {_BOLD}→ {c}{_R}")
                    if not done:
                        self._jev_out(f"     {_DIM}(no DONE){_R}")

        def _continue():
            """[c]: the person's request goes to the agent and opens a round for the DONEs after it."""
            nonlocal looked
            note = self._agent_feedback(label, agent_msgs)
            if done_mode:
                rounds.append((note or "Continue the task.", []))
                looked = False              # a new request: what was looked at before does not answer it

        def _edit_plan(current=None) -> bool:
            """The person edits the steps still to do (current first). True when a new plan
            was saved: it replaces them, the next turn starts on its first step."""
            nonlocal plan_steps, cur_step, total_plan
            if getattr(self, "_script_auto", False):
                return False
            todo = ([current] if current else []) + plan_steps
            new = self._plan_editor(label, step_log, todo)
            if new is None:
                print(f"{_DIM}[{label}] plan kept{_R}")
                return False
            passed = len(step_log) if done_mode else total_plan - len(todo)
            plan_steps, cur_step, total_plan = new, None, passed + len(new)
            print(f"{_DIM}[{label}] plan: {len(new)} step(s) to do{_R}")
            return True

        def _agree_plan():
            """After the pre-plan: the plan as text and one key — 1 / Enter go on, 2 edit it,
            3 no plan (the agent works without steps). Ctrl+C keeps it."""
            nonlocal plan_steps, total_plan
            if getattr(self, "_script_auto", False):
                return
            print(f"{_CYAN}{_BOLD}[{label}] plan:{_R}")
            for i, s in enumerate(plan_steps, 1):
                self._jev_out(f"  {i}. {s}")
            if not plan_steps:
                print(f"  {_DIM}(no steps){_R}")
            try:
                ans = _input("  [1] go on   [2] edit   [3] no plan: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                ans = "1"
            if ans == "2":
                _edit_plan()
            elif ans == "3":
                plan_steps, total_plan = [], 0
                print(f"{_DIM}[{label}] no plan — the agent goes on without steps{_R}")

        def _ask_end() -> str:
            """The choice at a stop; [p]lan opens the editor and goes on only with a saved plan."""
            while True:
                ans = self._agent_result_choice(can_continue=True)
                if ans != "p" or _edit_plan(cur_step[1] if cur_step else None):
                    return ans
        retry_cap   = int(self.params.get("retry_cap", 0))  # 0 = disabled
        autoexit    = str(self.params.get("autoexit", "")).lower() in ("true", "1", "yes")
        consec_fails = 0  # consecutive gate-failure turns; reset on any passing turn
        if plan_context:
            agent_msgs.append({"role": "user", "content": f"[plan context]\n{plan_context}"})
            plan_context = ""
        msgs_offset = 1 + len(self.messages)   # stable: self.messages not modified during loop
        self._in_agent   = True
        self._agent_msgs = agent_msgs          # expose to /tempctx
        import itertools as _itertools
        # counted by hand, not range(): [c]ontinue at the end gives the loop more turns
        base_turns = max_turns
        try:
            for turn in _itertools.count(1):
                if max_turns != -1 and turn > max_turns:
                    # the same choice as at the other stops: the search so far is not lost,
                    # and [c]ontinue gives the loop a fresh budget of turns
                    print(f"\n[{label}] reached max_turns ({max_turns}), stopping")
                    _show_steps()
                    ans = _ask_end()
                    if ans in ("c", "p"):
                        if ans == "c":
                            _continue()
                        max_turns = turn - 1 + base_turns
                    else:
                        if ans == "a":
                            self.messages.extend(agent_msgs[msgs_offset:] + _steps_msg())
                            _ok(f"[{label}] {len(agent_msgs) - msgs_offset} message(s) added to context")
                        elif ans == "s":
                            last = next((m for m in reversed(agent_msgs) if m["role"] == "assistant"), None)
                            if last:
                                self.messages.append({"role": "user", "content": f"[{label} result]\n{_result(last['content'])}"})
                                _ok(f"[{label}] last reply added to context")
                        else:
                            print(f"[{label}] nothing added to context")
                        break
                _turns_label = "∞" if max_turns == -1 else str(max_turns)
                est_tokens = sum(len(m["content"]) for m in agent_msgs) // 4
                ctx_pct    = est_tokens * 100 // self.num_ctx
                watch_tokens = len(self._watch_block()) // 4   # sent with the request, not stored
                print(f"\n{_CYAN}{_BOLD}[{label}] ── turn {turn}/{_turns_label}{_R}{_DIM} " +
                      "─" * 20 + f"  ctx {est_tokens}{f'+{watch_tokens}' if watch_tokens else ''}"
                      f"/{self.num_ctx} ({ctx_pct}%)" + _R)
                if est_tokens >= int(self.num_ctx * 0.85):
                    _warn(f"[{label}] context {ctx_pct}% full — stopping to avoid overflow")
                    break

                step = None
                step_num = None
                if done_mode and not (preplan and turn == 1):
                    if cur_step and step_used >= self._STEP_TURNS:
                        _warn(f"[{label}] step {cur_step[0]} not done in {self._STEP_TURNS} turns — moving on")
                        step_log.append((cur_step[0], cur_step[1], f"[not finished in {self._STEP_TURNS} turns]"))
                        cur_step = None
                        looked = False
                    if cur_step is None and plan_steps:
                        cur_step  = (total_plan - len(plan_steps) + 1, plan_steps.pop(0))
                        step_used = 0
                        hint = (f"[plan step {cur_step[0]}/{total_plan}: {cur_step[1]}]\n"
                                f"Work on this step with ACTION. When it is done, write a line: "
                                f"DONE: <what you found or did>")
                        agent_msgs.append({"role": "user", "content": hint})
                        print(f"{_DIM}  [plan step {cur_step[0]}/{total_plan}: {cur_step[1]}]{_R}")
                    elif cur_step:
                        early = (" Your DONE was not taken: it came in the same reply as an ACTION, "
                                 "before its result. Read the result above first.") if done_early else ""
                        if done_unseen:
                            early += (" Your DONE was not taken: you have not looked at anything for this "
                                      "step yet. Use ACTION first, then write DONE from what you found.")
                        done_early = done_unseen = False
                        agent_msgs.append({"role": "user", "content":
                            f"[still plan step {cur_step[0]}/{total_plan}: {cur_step[1]} — continue with "
                            f"ACTION, or write DONE: <conclusion> if it is done.{early}]"})
                    if cur_step:
                        step_used += 1
                elif plan_steps and not done_mode:
                    step     = plan_steps.pop(0)
                    step_num = total_plan - len(plan_steps)
                    hint     = f"[plan step {step_num}/{total_plan}: {step}]"
                    agent_msgs.append({"role": "user", "content": hint})
                    print(f"{_DIM}  {hint}{_R}")

                # before procs — run before LLM call, inject output into agent context
                if use_procs and self._proc_before:
                    last_reply = next((m["content"] for m in reversed(agent_msgs)
                                       if m["role"] == "assistant"), "")
                    for _bp in self._proc_before:
                        bp_out = self._run_proc(_bp, auto=True, input_text=last_reply)
                        if bp_out:
                            # CAPTURE: line — set self._last_output so $ expands to it in ACTION
                            for _line in bp_out.splitlines():
                                if _line.startswith("CAPTURE:"):
                                    self._last_output = _line[8:].strip()
                                    break
                            # Execute ACTION lines: run command, capture LLM reply into agent context
                            # (result is removed from self.messages so main context stays clean)
                            for _line in bp_out.splitlines():
                                if _line.startswith("ACTION:"):
                                    _action_cmd = _line[7:].strip()
                                    _n = len(self.messages)
                                    self._route(_action_cmd, auto=True)
                                    _new = self.messages[_n:]
                                    self.messages = self.messages[:_n]   # don't pollute main ctx
                                    for _m in _new:
                                        if _m.get("role") == "assistant":
                                            _hint = _m["content"].strip()
                                            agent_msgs.append({"role": "user",
                                                               "content": f"[context] {_hint}"})
                                            print(f"{_DIM}  [before] {_hint[:80]}{'...' if len(_hint) > 80 else ''}{_R}")
                            # inject plain text output (non-protocol lines) as context too
                            _SKIP = ("ACTION:", "BLOCK:", "FAIL:", "PASS", "CAPTURE:")
                            ctx_lines = [l for l in bp_out.splitlines()
                                         if not any(l.startswith(k) for k in _SKIP)]
                            ctx_text = "\n".join(ctx_lines).strip()
                            if ctx_text:
                                agent_msgs.append({"role": "user", "content": f"[context] {ctx_text}"})
                                print(f"{_DIM}  [before] {ctx_text[:80]}{'...' if len(ctx_text) > 80 else ''}{_R}")

                self._sep("AI")
                reply = self._stream_chat(self._with_watched(agent_msgs))
                if reply is None:   # keyboard interrupt sentinel
                    try:
                        choice = _input("  Response interrupted. Retry current turn? [Y/n/q] or [p]lan: ").strip().lower()
                    except (EOFError, KeyboardInterrupt):
                        choice = "q"
                    if choice == "q":
                        break
                    if choice == "p":       # edit the steps still to do, then this turn again
                        last_msg = agent_msgs[-1]["content"] if agent_msgs and agent_msgs[-1]["role"] == "user" else ""
                        if done_mode:
                            if last_msg.startswith(("[plan step", "[still plan step")):
                                agent_msgs.pop()    # this turn's step note: the next turn writes its own
                            if not _edit_plan(cur_step[1] if cur_step else None) and cur_step:
                                agent_msgs.append({"role": "user", "content": f"[plan step {cur_step[0]}/{total_plan}: {cur_step[1]}]"})
                        else:
                            if step is not None and last_msg.startswith("[plan step"):
                                agent_msgs.pop()
                            if not _edit_plan(step) and step is not None:
                                plan_steps.insert(0, step)
                        continue
                    try:
                        note = _input("  Add comment if needed: ").strip()
                    except (EOFError, KeyboardInterrupt):
                        note = ""
                    if choice == "n":       # skip — mark as interrupted, continue
                        agent_msgs.append({"role": "assistant", "content": "[interrupted]"})
                        if note:
                            agent_msgs.append({"role": "user", "content": note})
                        continue
                    else:                   # Y or enter — retry
                        if step is not None:    # plan mode: restore step and remove hint
                            plan_steps.insert(0, step)
                            agent_msgs.pop()
                        if note:
                            agent_msgs.append({"role": "user", "content": note})
                        continue
                    reply = ""
                print()
                if not reply:
                    if plan_steps or cur_step:
                        agent_msgs.append({"role": "user", "content": "[no response — continuing to next plan step]"})
                        continue
                    print(f"[{label}] empty reply, stopping")
                    break
                # the same reply as the last turn, word for word: the model is looping (granite wrote
                # "/save_code calc.py ... task is done" 20 turns running) — treated like an empty reply
                prev = next((m["content"] for m in reversed(agent_msgs) if m.get("role") == "assistant"), None)
                if isinstance(prev, str) and reply.strip() == prev.strip():
                    if plan_steps or cur_step:
                        agent_msgs.append({"role": "user", "content": "[same reply as before — continuing to next plan step]"})
                        continue
                    print(f"[{label}] the same reply as the last turn, stopping")
                    break

                self.last_reply = reply
                self._last_output = reply
                agent_msgs.append({"role": "assistant", "content": reply})

                # the pre-plan turn is read before the gates: a gate such as action-required would
                # reject a reply that is only the plan, and the retry is no longer turn 1 — the
                # plan would be lost. With a list found the gates skip this turn.
                skip_gates = False
                if preplan and turn == 1:
                    # numbered lines; an item that is itself a command ("1. ACTION: /search_code x")
                    # becomes that command as the step — its ACTION runs this turn as well
                    items = [re.split(r"(?i:ACTION):", s, maxsplit=1)[-1].strip() for s in self._PREPLAN_RE.findall(reply)]
                    items = [s for s in items if s][:7]
                    if items:
                        skip_gates = True
                        plan_steps = items + plan_steps
                        total_plan = len(plan_steps)
                        print(f"{_DIM}[{label}] pre-plan ({len(items)}) + given plan "
                              f"({total_plan - len(items)}) = {total_plan} step(s){_R}")
                    else:
                        _warn(f"[{label}] no numbered pre-plan in the reply — going on without one")
                    _agree_plan()          # the person agrees the plan; this turn's ACTION runs after it
                    if max_turns != -1 and max_turns < turn + total_plan:
                        max_turns = turn + total_plan

                proc_actions: list[str] = []
                proc_failures: list[str] = []
                if use_procs:
                    for _proc in self._proc_active:
                        proc_out = self._run_proc(_proc, auto=True)
                        if proc_out:
                            proc_actions += ACTION_RE.findall(proc_out)
                            for _line in proc_out.splitlines():
                                if _line.startswith("FAIL:"):
                                    proc_failures.append(_line[5:].strip())

                # gate procs — PASS/FAIL validators, chained: stop on first FAIL
                if use_procs and self._proc_gates and not skip_gates:
                    for _gp in self._proc_gates:
                        gp_out = self._run_proc(_gp, auto=True)
                        if gp_out:
                            proc_actions += ACTION_RE.findall(gp_out)
                            for line in gp_out.splitlines():
                                if line.startswith("FAIL:"):
                                    proc_failures.append(line[5:].strip())
                        if proc_failures:
                            break  # first failing gate stops the chain
                failures = proc_failures
                if failures:
                        consec_fails += 1
                        if retry_cap > 0 and consec_fails >= retry_cap:
                            _warn(f"[{label}] retry_cap={retry_cap} reached after {consec_fails} consecutive gate failures — stopping")
                            print(f"  Last failure: {failures[0]}")
                            print(f"  ESCALATE: agent cannot proceed. Review the failure above and restart with a more specific task.")
                            break
                        feedback = ("[reminder: your last reply was rejected — you must either issue a command or declare done]\n"
                                    + "\n".join(f"- {f}" for f in failures)
                                    # no fixed example command: the gate's own lines show one from the
                                    # agent's tools; "ACTION: /tree" here contradicted them (the writer
                                    # agent has no /tree — lfm2.5:8b spent a turn on the contradiction)
                                    + "\nDo what the lines above say, or write 'task is done' to finish.")
                        print(f"{_DIM}[{label}] gates: {len(failures)} failure(s) — retrying ({consec_fails}/{retry_cap if retry_cap else '?'}){_R}")
                        # restore current plan step so agent retries it
                        if step is not None:
                            plan_steps.insert(0, step)
                            # remove the [plan step N/M: ...] hint already in context
                            for i in range(len(agent_msgs) - 1, -1, -1):
                                if agent_msgs[i]["role"] == "user" and agent_msgs[i]["content"].startswith("[plan step"):
                                    agent_msgs.pop(i)
                                    break
                        agent_msgs.append({"role": "user", "content": feedback})
                        continue  # force next turn regardless of actions

                consec_fails  = 0  # gates passed — reset consecutive failure counter
                if done_mode and cur_step:
                    m_done = self._DONE_RE.search(reply)
                    if m_done and ACTION_RE.search(reply):
                        # DONE written next to an ACTION is a guess made before the result came
                        # (granite: "ACTION: /find README" + "DONE: no README") — the step stays
                        done_early = True
                        print(f"{_DIM}[{label}] DONE next to an ACTION — ignored, step {cur_step[0]} stays{_R}")
                    elif m_done and not looked and not soft:
                        # no command ran for this step: the conclusion is not from the code
                        # (gemma3:1b: five DONEs, not one ACTION) — the step stays
                        done_unseen = True
                        print(f"{_DIM}[{label}] DONE without any ACTION in this step — not taken, step {cur_step[0]} stays{_R}")
                    elif m_done:
                        mark = "" if looked else "[no evidence] "     # --soft: taken, but said so
                        looked = False
                        step_log.append((cur_step[0], cur_step[1], mark + m_done.group(1).strip()))
                        print(f"{_DIM}[{label}] step {cur_step[0]}/{total_plan} done{_R}")
                        cur_step = None
                elif done_mode and rounds and not ACTION_RE.search(reply):
                    # after [c]ontinue there is no plan step: every DONE goes under the request
                    found = [c.strip() for c in self._DONE_RE.findall(reply)]
                    if found and not looked and not soft:
                        print(f"{_DIM}[{label}] DONE without any ACTION since the request — not noted{_R}")
                    elif found:
                        rounds[-1][1].extend(c if looked else "[no evidence] " + c for c in found)
                        print(f"{_DIM}[{label}] {len(found)} DONE noted under: {rounds[-1][0][:60]}{_R}")
                model_actions = ACTION_RE.findall(reply)
                actions       = model_actions + proc_actions
                if not actions:
                    if plan_steps or cur_step:
                        print(f"{_DIM}[{label}] no ACTION — {len(plan_steps) + bool(cur_step)} plan step(s) remaining, continuing{_R}")
                        continue
                    if preplan and turn == 1:                       # never end on the pre-plan turn
                        agent_msgs.append({"role": "user", "content": "Now start working with an ACTION line, e.g. ACTION: /tree"})
                        continue
                    # before declaring done — run postaction gates to verify
                    if use_procs and self._proc_gates_post:
                        post_failures: list[str] = []
                        post_success:  list[str] = []
                        for _gp in self._proc_gates_post:
                            gp_out = self._run_proc(_gp, auto=True)
                            if gp_out:
                                for line in gp_out.splitlines():
                                    if line.startswith("FAIL:"):
                                        post_failures.append(line[5:].strip())
                                    elif line.startswith("SUCCESS:"):
                                        post_success.append(line)
                            if post_failures:
                                break
                        if post_failures:
                            consec_fails += 1
                            if retry_cap > 0 and consec_fails >= retry_cap:
                                _warn(f"[{label}] retry_cap={retry_cap} reached — stopping")
                                print(f"  Last failure: {post_failures[0]}")
                                print(f"  ESCALATE: agent cannot proceed.")
                                break
                            feedback = ("[postaction gate failed — task is NOT done yet]\n"
                                        + "\n".join(f"- {f}" for f in post_failures)
                                        + "\nFix the issue above and issue another ACTION.")
                            print(f"{_DIM}[{label}] postaction gates failed — agent must continue ({consec_fails}/{retry_cap if retry_cap else '?'}){_R}")
                            agent_msgs.append({"role": "user", "content": feedback})
                            continue
                        for _s in post_success:
                            print(f"{_DIM}[{label}] {_s}{_R}")
                    print(f"{_DIM}[{label}] no ACTION and no plan steps remaining — done{_R}")
                    if on_done:
                        self._route(on_done)
                    _show_steps()
                    ans = _ask_end()
                    if ans in ("c", "p"):
                        if ans == "c":
                            _continue()
                        if max_turns != -1:
                            max_turns = turn + base_turns   # a fresh budget of turns
                        continue
                    if ans == "a":
                        self.messages.extend(agent_msgs[msgs_offset:] + _steps_msg())
                        _ok(f"[{label}] {len(agent_msgs) - msgs_offset} message(s) added to context")
                    elif ans == "s":
                        last = next((m for m in reversed(agent_msgs) if m["role"] == "assistant"), None)
                        if last:
                            self.messages.append({"role": "user", "content": f"[{label} result]\n{_result(last['content'])}"})
                            _ok(f"[{label}] last reply added to context")
                    else:
                        print(f"[{label}] nothing added to context")
                    break
                # only proc actions fired (model said nothing actionable) and no steps left → done
                if not model_actions and not plan_steps and proc_actions:
                    print(f"{_DIM}[{label}] proc-only actions, no plan steps remaining — finishing{_R}")
                    for _pa in proc_actions:
                        self._route(_pa, auto=True)
                    if on_done:
                        self._route(on_done)
                    _show_steps()
                    ans = _ask_end()
                    if ans in ("c", "p"):
                        if ans == "c":
                            _continue()
                        if max_turns != -1:
                            max_turns = turn + base_turns
                        continue
                    if ans == "a":
                        self.messages.extend(agent_msgs[msgs_offset:] + _steps_msg())
                        _ok(f"[{label}] {len(agent_msgs) - msgs_offset} message(s) added to context")
                    elif ans == "s":
                        last = next((m for m in reversed(agent_msgs) if m["role"] == "assistant"), None)
                        if last:
                            self.messages.append({"role": "user", "content": f"[{label} result]\n{_result(last['content'])}"})
                            _ok(f"[{label}] last reply added to context")
                    else:
                        print(f"[{label}] nothing added to context")
                    break

                tool_results = []
                stop_agent   = False
                for cmd in actions:
                    cmd = cmd.strip()
                    print(f"\n{_YELL}[{label}] action:{_R} {cmd}")
                    if not self._agent_tool_allowed(cmd):
                        names = ", ".join(self._agent_tool_names)
                        note = f"{cmd.split()[0]} is not one of your tools. Your tools: {names}"
                        print(f"{_RED}[{label}] {note}{_R}")
                        tool_results.append(f"[tool result: {cmd}]\n{note}")
                        continue
                    if cmd.rstrip().endswith("code") and self.last_reply:
                        preview = _extract_code_block(self.last_reply)
                        if preview:
                            print(f"{_DIM}  ┌─ code to apply ──────────────────────{_R}")
                            for ln in preview.splitlines():
                                print(f"{_DIM}  │{_R} {ln}")
                            print(f"{_DIM}  └───────────────────────────────────────{_R}")
                    if not _APPROVAL.auto(auto_exec):      # the session mode wins, live
                        action, val = self._agent_confirm(cmd)
                        if action == 'quit':
                            print(f"[{label}] stopped by user")
                            stop_agent = True
                            break
                        if action == 'skip':
                            tool_results.append(f"[tool skipped: {cmd}]")
                            continue
                        if action == 'feedback':
                            print(f"{_DIM}[{label}] feedback noted{_R}")
                            tool_results.append(f"[tool skipped: {cmd}]\n[user note: {val}]")
                            continue
                        cmd = val
                    self._sep("tool")
                    cmd = self._expand_alias(cmd)
                    result = self._agent_exec(cmd, auto_apply)
                    self._watch_changed(cmd)
                    looked = True
                    result = self._truncate_ask_result(cmd, result)
                    print()
                    tool_results.append(f"[tool result: {cmd}]\n{result}")

                if stop_agent:
                    break

                # postaction gates — run AFTER ACTIONs executed; FAIL sends feedback and retries.
                # Skip only VERIFICATION-style procs (currently: autocheck) when every action
                # this turn was read-only/inspection -- nothing changed, so a functional check
                # would only ever spuriously FAIL, rejecting a plain /read before any fix was
                # even attempted (confirmed, real failure: /agent terminator's postaction
                # autocheck rejected turn 1's bare "ACTION: /read radar.py"). This is per-proc,
                # not a blanket skip of the whole gates_post list: a proc like `ladder` (evidence
                # tracking) is the OPPOSITE case -- it specifically NEEDS to see read results to
                # do its job, so it must still run on read-only turns.
                _READ_ONLY_VERBS = {"/read", "/readln", "/smartread", "/tree", "/find", "/grep", "/ls", "/view", "/diff", "/map", "/mkdir",
                                    "/note", "/tail", "/drain", "/keep_status", "/keep_list"}
                _action_verbs = {c.strip().split()[0] for c in actions if c.strip()}
                _all_read_only = bool(_action_verbs) and _action_verbs <= _READ_ONLY_VERBS
                _SKIP_ON_READ_ONLY = {"autocheck"}
                if use_procs and self._proc_gates_post:
                    post_failures: list[str] = []
                    post_success:  list[str] = []
                    for _gp in self._proc_gates_post:
                        _proc_name = _gp.strip().split()[0] if _gp.strip() else ""
                        if _all_read_only and _proc_name in _SKIP_ON_READ_ONLY:
                            continue
                        gp_out = self._run_proc(_gp, auto=True)
                        if gp_out:
                            for line in gp_out.splitlines():
                                if line.startswith("FAIL:"):
                                    post_failures.append(line[5:].strip())
                                elif line.startswith("SUCCESS:"):
                                    post_success.append(line)
                        if post_failures:
                            break
                    if post_failures:
                        consec_fails += 1
                        if retry_cap > 0 and consec_fails >= retry_cap:
                            _warn(f"[{label}] retry_cap={retry_cap} reached after {consec_fails} consecutive gate failures — stopping")
                            print(f"  Last failure: {post_failures[0]}")
                            print(f"  ESCALATE: agent cannot proceed. Review the failure above and restart with a more specific task.")
                            break
                        feedback = ("[postaction gate failed — your last change did not satisfy the check]\n"
                                    + "\n".join(f"- {f}" for f in post_failures)
                                    + "\nReview the failure above, fix the issue, and issue another ACTION.")
                        print(f"{_DIM}[{label}] postaction gates: {len(post_failures)} failure(s) — retrying ({consec_fails}/{retry_cap if retry_cap else '?'}){_R}")
                        tool_results.append(feedback)
                    elif autoexit and post_success:
                        for _s in post_success:
                            print(f"{_DIM}[{label}] {_s}{_R}")
                        print(f"[{label}] autoexit — task verified complete")
                        if on_done:
                            self._route(on_done)
                        _show_steps()
                        ans = _ask_end()
                        if ans in ("c", "p"):
                            # the tool results of this turn go first, then the feedback
                            if tool_results:
                                agent_msgs.append({"role": "user", "content": "\n\n".join(tool_results)})
                            if ans == "c":
                                _continue()
                            if max_turns != -1:
                                max_turns = turn + base_turns
                            continue
                        if ans == "a":
                            self.messages.extend(agent_msgs[msgs_offset:] + _steps_msg())
                            _ok(f"[{label}] {len(agent_msgs) - msgs_offset} message(s) added to context")
                        elif ans == "s":
                            last = next((m for m in reversed(agent_msgs) if m["role"] == "assistant"), None)
                            if last:
                                self.messages.append({"role": "user", "content": f"[{label} result]\n{_result(last['content'])}"})
                                _ok(f"[{label}] last reply added to context")
                        else:
                            print(f"[{label}] nothing added to context")
                        break

                combined = "\n\n".join(tool_results) if tool_results else "[all tools skipped]"
                agent_msgs.append({"role": "user", "content": combined})

                agent_limit = self._agent_ctx or self.num_ctx
                est_tokens  = sum(len(m["content"]) for m in agent_msgs) // 4
                ctx_pct     = est_tokens * 100 // agent_limit
                _CTX_CLEAR  = ("/tempctx", "/ctx cut", "/ctx clear", "/ctx compact", "/clear")
                ctx_cleared = any(a.strip().startswith(_CTX_CLEAR) for a in actions)
                if est_tokens >= int(agent_limit * 0.85) and not ctx_cleared:
                    _warn(f"[{label}] context {ctx_pct}% full after tool results — stopping")
                    break
        finally:
            self._in_agent    = False
            self._agent_msgs  = []
            # clean up PID-scoped context dump
            import json as _json
            _ctx_file = os.path.join(WORKDIR, ".1bcoder", "temp", f"agent_ctx_{os.getpid()}.json")
            try:
                if os.path.exists(_ctx_file):
                    os.remove(_ctx_file)
            except Exception:
                pass

    # ── named agents ───────────────────────────────────────────────────────────

    def _find_agent_def(self, name: str) -> str | None:
        """Return path to <name>.txt in local agents dir then global, or None."""
        for d in (AGENTS_DIR, GLOBAL_AGENTS_DIR):
            p = os.path.join(d, name + ".txt")
            if os.path.exists(p):
                return p
        return None

    def _load_agent_def(self, path: str) -> dict:
        """Parse an agent definition file. Returns dict with all agent settings."""
        cfg = {
            "description": "",
            "system":      AGENT_SYSTEM_BASIC,   # default: inline basic prompt
            "max_turns":   10,
            "auto_apply":  True,
            "auto_exec":   False,
            "tools":       None,   # None = use default from agent.txt
            "aliases":     {},
            "procs":       [],     # procs activated after each reply
            "before":      [],     # procs activated before each LLM call
            "gates":       [],     # procs that gate reply before ACTIONs: must return PASS
            "gates_post":  [],     # procs that gate after ACTIONs executed: must return PASS
            "hooks":       [],     # event hooks: ["before save bkup", ...]
            "notes":       [],     # # comment lines — shown in /agent info, not sent to model
            "examples":    [],     # examples = section — shown in /agent info
            "vars":        {},     # session vars set for duration of agent run; {{task}} = task string
            "on_done":     "",     # slash command executed once on natural loop termination
            "params":      {},     # model params overrides for duration of agent run (num_predict, temperature…)
            "preplan":     False,  # turn 1 writes a numbered pre-plan, its items go first (implies done)
            "done":        False,  # a plan step stays until the reply says DONE: <conclusion>
            "soft":        False,  # a DONE without any ACTION is taken, marked [no evidence]
            "watch":       False,  # files the agent reads or changes are watched (/watch)
        }
        tools, aliases, procs, before, gates, gates_post, hooks, examples = [], {}, [], [], [], [], [], []
        notes = []
        agent_vars, agent_params, system_lines = {}, {}, []
        in_tools = in_aliases = in_procs = in_before = in_gates = in_gates_post = in_hooks = in_examples = False
        in_vars = in_params = in_system = False
        tools_declared = False  # True if tools = section was seen (even empty)
        for raw in open(path, encoding="utf-8"):
            line = raw.rstrip("\n")
            stripped = line.strip()
            if not stripped:
                # blank line: preserve inside system block, reset other block flags
                if in_system:
                    system_lines.append("")
                else:
                    in_tools = in_aliases = in_procs = in_vars = in_gates_post = False
                continue
            if stripped.startswith("#"):
                notes.append(stripped[1:].strip())
                continue   # comments don't break blocks
            if line.startswith(" ") or line.startswith("\t"):
                if in_system:
                    system_lines.append(stripped)
                elif in_tools:
                    tools.append(stripped)
                elif in_procs:
                    procs.append(stripped)
                elif in_before:
                    before.append(stripped)
                elif in_gates:
                    gates.append(stripped)
                elif in_gates_post:
                    gates_post.append(stripped)
                elif in_hooks:
                    hooks.append(stripped)
                elif in_examples:
                    examples.append(stripped)
                elif in_vars and "=" in stripped:
                    k, _, v = stripped.partition("=")
                    agent_vars[k.strip()] = v.strip()
                elif in_params and "=" in stripped:
                    k, _, v = stripped.partition("=")
                    k, v = k.strip(), v.strip()
                    if v.lower() in ("true", "false"):
                        agent_params[k] = v.lower() == "true"
                    else:
                        try:
                            agent_params[k] = int(v)
                        except ValueError:
                            try:
                                agent_params[k] = float(v)
                            except ValueError:
                                agent_params[k] = v
                elif in_aliases and "=" in stripped:
                    k, _, v = stripped.partition("=")
                    k = k.strip()
                    if not k.startswith("/"):
                        k = "/" + k
                    aliases[k] = v.strip()
                continue
            # top-level key = value line — ends any open block
            in_tools = in_aliases = in_procs = in_before = in_gates = in_gates_post = in_hooks = in_examples = False
            in_vars = in_params = in_system = False
            if "=" not in stripped:
                continue
            key, _, val = stripped.partition("=")
            key = key.strip().lower()
            val = val.strip()
            if key == "description":
                cfg["description"] = val
            elif key == "system":
                system_lines = [val] if val else []
                in_system = True
            elif key == "max_turns":
                cfg["max_turns"] = int(val)
            elif key == "auto_apply":
                cfg["auto_apply"] = val.lower() in ("true", "1", "yes")
            elif key == "auto_exec":
                cfg["auto_exec"] = val.lower() in ("true", "1", "yes")
            elif key == "autoexit":
                cfg["params"]["autoexit"] = val.lower() in ("true", "1", "yes")
            elif key == "on_done":
                cfg["on_done"] = val
            elif key in ("preplan", "done", "soft", "watch"):
                cfg[key] = val.lower() in ("true", "1", "yes")
            elif key == "tools":
                in_tools = True
                tools_declared = True
            elif key == "aliases":
                in_aliases = True
            elif key == "procs":
                in_procs = True
            elif key == "before":
                in_before = True
            elif key == "gates":
                in_gates = True
            elif key == "gates_post":
                in_gates_post = True
            elif key == "hooks":
                in_hooks = True
            elif key == "examples":
                in_examples = True
            elif key == "vars":
                in_vars = True
            elif key == "params":
                in_params = True
        if system_lines:
            cfg["system"] = "\n".join(system_lines)
        if tools_declared:
            cfg["tools"] = tools  # empty list = explicitly no tools
        if aliases:
            cfg["aliases"] = aliases
        if procs:
            cfg["procs"] = procs
        if before:
            cfg["before"] = before
        if gates:
            cfg["gates"] = gates
        if gates_post:
            cfg["gates_post"] = gates_post
        if hooks:
            cfg["hooks"] = hooks
        if notes:
            cfg["notes"] = notes
        if examples:
            cfg["examples"] = examples
        if agent_vars:
            cfg["vars"] = agent_vars
        if agent_params:
            cfg["params"] = agent_params
        return cfg

    def _parse_agent_flags(self, task: str, cfg: dict):
        """Strip -t N / -y flags from task string. Returns (task, max_turns, auto_exec, auto_apply)."""
        max_turns  = cfg["max_turns"]
        auto_exec  = cfg["auto_exec"]
        auto_apply = cfg["auto_apply"]
        if re.search(r'(?:^|\s)-y(?:\s|$)', task):
            auto_exec = auto_apply = True
            task = re.sub(r'(?:^|\s)-y(?=\s|$)', ' ', task).strip()
        while True:
            m = re.match(r'^-t\s+(-?\d+)\s*(.*)', task, re.DOTALL)
            if m:
                max_turns = int(m.group(1))
                task = m.group(2).strip()
                continue
            break
        return task, max_turns, auto_exec, auto_apply

    _STEP_FLAGS_RE = re.compile(r'(?:^|\s)--(preplan|done|soft)(?=\s|$)')

    def _strip_step_flags(self, task: str):
        """--preplan / --done / --soft anywhere in the task → (task, preplan, done, soft)."""
        found = set(self._STEP_FLAGS_RE.findall(task))
        if found:                                  # a multi-line task keeps its line breaks
            task = re.sub(r'[ \t]{2,}', ' ', self._STEP_FLAGS_RE.sub(' ', task)).strip()
        return task, "preplan" in found, "done" in found, "soft" in found

    _WATCH_FLAG_RE = re.compile(r'(?:^|\s)--watch(?=\s|$)')

    def _strip_watch_flag(self, task: str):
        """--watch anywhere in the task → (task, True)."""
        if not self._WATCH_FLAG_RE.search(task):
            return task, False
        return re.sub(r'[ \t]{2,}', ' ', self._WATCH_FLAG_RE.sub(' ', task)).strip(), True

    def _run_agent_watched(self, watch: bool, run):
        """Run an agent loop with --watch on (a fresh list of its own) or off; the
        agent's own watched files end with it, the person's /watch files stay."""
        saved = getattr(self, "_agent_watch", None)
        self._agent_watch = [] if watch else None
        try:
            run()
        finally:
            self._agent_watch = saved

    def _make_chunk_steps(self, filepath: str, n_arg: str, theme: str) -> list[str]:
        """Pre-compute plan steps for chunked file scanning.

        Reads the file and embeds actual content into each step — no /read needed.
        Chunk size is based on real character density, not estimated lines.
        """
        abs_path = filepath if os.path.isabs(filepath) else os.path.join(WORKDIR, filepath)
        try:
            with open(abs_path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError as e:
            _err(f"[scan] cannot read {filepath}: {e}")
            return []

        total       = len(lines)
        total_chars = sum(len(l) for l in lines)

        if not n_arg or n_arg.lower() == "auto":
            # target ~25% of ctx per chunk (chars); compute proportional line count
            chars_per_chunk = max(400, int(self.num_ctx * 0.25 * 4))
            lines_per_chunk = max(10, round(total * chars_per_chunk / max(1, total_chars)))
            n_chunks = max(1, -(-total // lines_per_chunk))   # ceil div
        else:
            n_chunks        = max(1, int(n_arg))
            lines_per_chunk = max(1, -(-total // n_chunks))

        overlap = max(1, lines_per_chunk // 10)
        print(f"[scan] {filepath}: {total} lines / {total_chars} chars → "
              f"{n_chunks} chunks (~{lines_per_chunk} lines each, overlap {overlap})")

        steps = []
        for i in range(n_chunks):
            start = max(0,      i     * lines_per_chunk - overlap)
            end   = min(total, (i+1)  * lines_per_chunk + overlap)
            chunk_text = "".join(lines[start:end])
            steps.append(
                f"[chunk {i+1}/{n_chunks} of {filepath}]\n"
                f"{chunk_text}"
            )
        return steps

    def _run_named_agent(self, name: str, task: str, path: str):
        """Load agent def from path and run it."""
        cfg  = self._load_agent_def(path)
        task, max_turns, auto_exec, auto_apply = self._parse_agent_flags(task, cfg)
        task, preplan, done_mode, soft = self._strip_step_flags(task)
        preplan, done_mode, soft = preplan or cfg["preplan"], done_mode or cfg["done"], soft or cfg["soft"]
        task, watch = self._strip_watch_flag(task)
        watch = watch or cfg["watch"]

        # also parse plan steps (inline list or file)
        plan_steps = []
        plan_context = ""
        if task.startswith('"'):
            end_q = task.find('"', 1)
            if end_q != -1:
                rest = task[end_q + 1:].strip()
                task = task[1:end_q]
                pm = re.match(r'^(plan|file):\s*(.*)', rest, re.IGNORECASE | re.DOTALL)
                if pm:
                    kw, arg = pm.group(1).lower(), pm.group(2).strip()
                    if kw == "file":
                        cm = re.match(r'^(\S+)\s+-n\s*(\d+|auto)?\s*$', arg, re.IGNORECASE)
                        if cm:
                            plan_steps = self._make_chunk_steps(cm.group(1), cm.group(2) or "auto", task)
                        else:
                            plan_steps, plan_context = _parse_file_arg(arg)
                    else:
                        plan_steps, plan_context = _parse_plan_arg(arg)
        else:
            pm = re.search(r'\b(plan|file):\s*(.*)', task, re.IGNORECASE | re.DOTALL)
            if pm:
                kw, arg = pm.group(1).lower(), pm.group(2).strip()
                task     = task[:pm.start()].strip()
                if kw == "file":
                    cm = re.match(r'^(\S+)\s+-n\s*(\d+|auto)?\s*$', arg, re.IGNORECASE)
                    if cm:
                        plan_steps = self._make_chunk_steps(cm.group(1), cm.group(2) or "auto", task)
                    else:
                        plan_steps, plan_context = _parse_file_arg(arg)
                else:
                    plan_steps, plan_context = _parse_plan_arg(arg)
        if self._vars and plan_steps:
            plan_steps = [_apply_params(s, self._vars) for s in plan_steps]
        if len(plan_steps) > max_turns:
            max_turns = len(plan_steps)

        tools = cfg["tools"] if cfg["tools"] is not None else self._load_agent_config().get("tools", DEFAULT_AGENT_TOOLS)
        tpl   = cfg["system"]
        tool_list     = get_help_list(tools)
        system_prompt = tpl.format(tool_list=tool_list) if "{tool_list}" in tpl else tpl
        system_msg    = {"role": "system", "content": system_prompt}

        desc = f"  {cfg['description']}" if cfg["description"] else ""
        print(f"[{name}]{desc}")
        print(f"[{name}] tools: {', '.join(tools)}")
        print(f"[{name}] max_turns: {max_turns}  auto_exec: {auto_exec}"
              + ("  preplan" if preplan else "") + ("  done" if done_mode or preplan else "")
              + ("  soft" if soft else "") + ("  watch" if watch else ""))
        if plan_steps:
            print(f"[{name}] plan ({len(plan_steps)} steps): {', '.join(plan_steps)}")
        print(f"[{name}] task: {task}\n")

        agent_msgs = [system_msg] + list(self.messages) + [{"role": "user", "content": task}]

        # apply agent-scoped vars, aliases, and procs for the duration of this run
        saved_vars    = dict(self._vars)
        saved_aliases = dict(self._aliases)
        saved_procs      = list(self._proc_active)
        saved_before     = list(self._proc_before)
        saved_gates      = list(self._proc_gates)
        saved_gates_post = list(self._proc_gates_post)
        saved_hooks   = dict(self._hooks)
        saved_params  = dict(self.params)
        # resolve vars: {{task}} → task string, other {{name}} → existing session vars
        for k, v in cfg["vars"].items():
            resolved = v.replace("{{task}}", task)
            resolved = _apply_params(resolved, self._vars) if self._vars else resolved
            self._vars[k] = resolved
        self._aliases.update(cfg["aliases"])
        # apply agent-scoped model params (num_predict, temperature, …)
        saved_agent_ctx = self._agent_ctx
        if cfg["params"]:
            p = dict(cfg["params"])
            # agent_ctx sets the tempctx limit for this agent run
            if "agent_ctx" in p:
                self._agent_ctx = int(p.pop("agent_ctx"))
            # map num_predict → max_tokens for OpenAI-compatible providers
            if self.provider == "openai" and "num_predict" in p:
                p["max_tokens"] = p.pop("num_predict")
            self.params.update(p)
        # activate procs / before / gates — substitute vars into proc spec
        for p in cfg["procs"]:
            p_resolved = _apply_params(p, self._vars) if self._vars else p
            if p_resolved not in self._proc_active:
                self._proc_active.append(p_resolved)
        for p in cfg["before"]:
            p_resolved = _apply_params(p, self._vars) if self._vars else p
            if p_resolved not in self._proc_before:
                self._proc_before.append(p_resolved)
        for p in cfg["gates"]:
            p_resolved = _apply_params(p, self._vars) if self._vars else p
            if p_resolved not in self._proc_gates:
                self._proc_gates.append(p_resolved)
        for p in cfg["gates_post"]:
            p_resolved = _apply_params(p, self._vars) if self._vars else p
            if p_resolved not in self._proc_gates_post:
                self._proc_gates_post.append(p_resolved)
        for h in cfg["hooks"]:
            # format: "before|after <cmd> <script>"
            parts_h = h.split(None, 2)
            if len(parts_h) == 3:
                timing, cmd_h, script_h = parts_h
                self._hooks[f"{timing}_{cmd_h}"] = script_h
        on_done = _apply_params(cfg["on_done"], self._vars) if self._vars else cfg["on_done"]
        self._current_task = task
        saved_tool_names = getattr(self, "_agent_tool_names", None)
        self._agent_tool_names = list(tools)    # an agent file's tools are what it may run
        try:
            self._run_agent_watched(watch, lambda: self._run_agent_loop(
                name, agent_msgs, max_turns, auto_exec, auto_apply,
                plan_steps=plan_steps, plan_context=plan_context,
                on_done=on_done, use_procs=True,
                preplan=preplan, done_mode=done_mode, soft=soft))
        finally:
            self._current_task = ""
            self._agent_tool_names = saved_tool_names
            self._vars        = saved_vars
            self._aliases     = saved_aliases
            self._proc_active      = saved_procs
            self._proc_before      = saved_before
            self._proc_gates       = saved_gates
            self._proc_gates_post  = saved_gates_post
            self._hooks       = saved_hooks
            self.params       = saved_params
            self._agent_ctx   = saved_agent_ctx

    # ── /ask ───────────────────────────────────────────────────────────────────

    def _cmd_ask(self, user_input: str):
        """Read-only research agent for 4B models. Explores with tree/find/map, no file edits."""
        task = user_input[4:].strip()
        if not task:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /ask <question>")
            print("  Explores the project using read-only navigation tools.")
            print("  Best with 4B models: nemotron, qwen3:4b, ministral3:3b")
            return

        max_turns = 15
        task, preplan, done_mode, soft = self._strip_step_flags(task)
        task, watch = self._strip_watch_flag(task)
        while True:
            m = re.match(r'^-t\s+(\d+)\s*(.*)', task, re.DOTALL)
            if m:
                max_turns = int(m.group(1))
                task = m.group(2).strip()
                continue
            break

        tools      = DEFAULT_AGENT_TOOLS_ASK
        system_msg = {"role": "system", "content": AGENT_SYSTEM_ASK.format(tool_list=get_help_list(tools))}
        print(f"[ask] tools: {', '.join(tools)}")
        print(f"[ask] max_turns: {max_turns}  (read-only, auto-exec)")
        print(f"[ask] question: {task}\n")
        agent_msgs = [system_msg] + list(self.messages) + [{"role": "user", "content": task}]
        self._current_task = task
        try:
            self._run_agent_watched(watch, lambda: self._run_agent_loop(
                "ask", agent_msgs, max_turns, auto_exec=True, auto_apply=True,
                preplan=preplan, done_mode=done_mode, soft=soft))
        finally:
            self._current_task = ""

    def _cmd_agent(self, user_input: str):
        task = user_input[6:].strip()
        if not task:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /agent [-t N] [-y] <task> | /agent <name> [-t N] [-y] <task>")
            print("  configure: .1bcoder/agent.txt  |  .1bcoder/agents/<name>.txt")
            print("  /agent list  — show all available named agents")
            return

        if task.strip() == "list":
            seen = {}  # name → (label, description)
            for label, d in (("global", GLOBAL_AGENTS_DIR), ("local", AGENTS_DIR)):
                if not os.path.isdir(d):
                    continue
                for fname in sorted(os.listdir(d)):
                    if not fname.endswith(".txt"):
                        continue
                    name = fname[:-4]
                    desc = ""
                    try:
                        with open(os.path.join(d, fname), encoding="utf-8") as f:
                            for line in f:
                                ls = line.strip()
                                if ls.startswith("description"):
                                    _, _, v = ls.partition("=")
                                    desc = v.strip()
                                    break
                    except OSError:
                        pass
                    seen[name] = (label, desc)
            if not seen:
                print("[agent] no named agents found")
                return
            print("Named agents  (* = local project,  g = global ~/.1bcoder):\n")
            for name, (label, desc) in sorted(seen.items()):
                tag = "*" if label == "local" else "g"
                suffix = f"  —  {desc}" if desc else ""
                print(f"  [{tag}] /{name}{suffix}")
            print()
            return

        if task.startswith("help"):
            name_arg = task[4:].strip()
            if not name_arg:
                print("NOT DONE - WRONG COMMAND FORMAT\nusage: /agent help <name>")
                return
            path = self._find_agent_def(name_arg)
            if not path:
                print(f"[agent] not found: {name_arg}")
                return
            cfg = self._load_agent_def(path)
            tag = "*" if AGENTS_DIR in path else "g"
            print(f"\n[{tag}] /{name_arg}  —  {cfg['description'] or '(no description)'}\n")
            if cfg["notes"]:
                for n in cfg["notes"]:
                    print(f"  # {n}")
                print()
            tw = 10
            print(f"  {'max_turns':<{tw}}: {cfg['max_turns']}    auto_exec: {cfg['auto_exec']}    auto_apply: {cfg['auto_apply']}")
            if cfg["tools"] is None:
                print(f"  {'tools':<{tw}}: (default)")
            elif not cfg["tools"]:
                print(f"  {'tools':<{tw}}: (none - no tools)")
            else:
                # wrap at 70 chars
                line, out = "", []
                for t in cfg["tools"]:
                    if len(line) + len(t) + 2 > 60:
                        out.append(line.rstrip(", "))
                        line = ""
                    line += t + ", "
                if line:
                    out.append(line.rstrip(", "))
                print(f"  {'tools':<{tw}}: {out[0]}")
                for l in out[1:]:
                    print(f"  {'':<{tw}}  {l}")
            for section, label in [("gates", "gates"), ("before", "before"), ("procs", "procs"), ("hooks", "hooks")]:
                items = cfg[section]
                if items:
                    print(f"  {label:<{tw}}: {items[0]}")
                    for item in items[1:]:
                        print(f"  {'':<{tw}}  {item}")
            if cfg["params"]:
                params_str = "  ".join(f"{k}={v}" for k, v in cfg["params"].items())
                print(f"  {'params':<{tw}}: {params_str}")
            if cfg["examples"]:
                print(f"\n  Examples:")
                for ex in cfg["examples"]:
                    print(f"    {ex}")
            print()
            return

        # check if first non-flag word is a named agent
        probe = task
        for _ in range(5):   # skip leading flags
            m = re.match(r'^(-y|-t\s+\d+|--preplan|--done|--soft|--watch)\s*(.*)', probe, re.DOTALL)
            if m:
                probe = m.group(2)
            else:
                break
        first_word = probe.split()[0] if probe.split() else ""
        agent_path = self._find_agent_def(first_word)
        if agent_path:
            task_rest = probe[len(first_word):].strip()
            # reattach any leading flags
            leading = task[:task.index(first_word)].strip()
            full_task = (leading + " " + task_rest).strip()
            self._run_named_agent(first_word, full_task, agent_path)
            return

        config     = self._load_agent_config()
        max_turns  = config["max_turns"]
        auto_apply = config["auto_apply"]

        # /agent advance → full toolset + advanced system prompt (strip before flag parsing)
        advanced = task.startswith("advance")
        if advanced:
            task = task[7:].strip()

        # parse flags: -t N, -y, --preplan, --done, --watch  (flags may appear anywhere in the string)
        task, preplan, done_mode, soft = self._strip_step_flags(task)
        task, watch = self._strip_watch_flag(task)
        auto_exec = False
        if re.search(r'(?:^|\s)-y(?:\s|$)', task):
            auto_exec = True
            task = re.sub(r'(?:^|\s)-y(?=\s|$)', ' ', task).strip()
        while True:
            m = re.match(r'^-t\s+(\d+)\s*(.*)', task, re.DOTALL)
            if m:
                max_turns = int(m.group(1))
                task      = m.group(2).strip()
                continue
            break

        # parse: /agent task description plan: step1, step2, step3
        # also accepts: /agent "task description" plan: step1, step2, step3
        # also accepts: /agent task file: steps.md  (load steps from file)
        # also accepts: /agent task file: large.md -n 10  (chunked scan)
        plan_steps = []
        plan_context = ""
        if task.startswith('"'):
            end_q = task.find('"', 1)
            if end_q != -1:
                rest = task[end_q + 1:].strip()
                task = task[1:end_q]
                pm = re.match(r'^(plan|file):\s*(.*)', rest, re.IGNORECASE | re.DOTALL)
                if pm:
                    kw, arg = pm.group(1).lower(), pm.group(2).strip()
                    if kw == "file":
                        cm = re.match(r'^(\S+)\s+-n\s*(\d+|auto)?\s*$', arg, re.IGNORECASE)
                        if cm:
                            plan_steps = self._make_chunk_steps(cm.group(1), cm.group(2) or "auto", task)
                        else:
                            plan_steps, plan_context = _parse_file_arg(arg)
                    else:
                        plan_steps, plan_context = _parse_plan_arg(arg)
        else:
            pm = re.search(r'\b(plan|file):\s*(.*)', task, re.IGNORECASE | re.DOTALL)
            if pm:
                kw, arg = pm.group(1).lower(), pm.group(2).strip()
                task = task[:pm.start()].strip()
                if kw == "file":
                    cm = re.match(r'^(\S+)\s+-n\s*(\d+|auto)?\s*$', arg, re.IGNORECASE)
                    if cm:
                        plan_steps = self._make_chunk_steps(cm.group(1), cm.group(2) or "auto", task)
                    else:
                        plan_steps, plan_context = _parse_file_arg(arg)
                else:
                    plan_steps, plan_context = _parse_plan_arg(arg)
        if self._vars and plan_steps:
            plan_steps = [_apply_params(s, self._vars) for s in plan_steps]
        if len(plan_steps) > max_turns:
            max_turns = len(plan_steps)
        total_plan = len(plan_steps)

        if advanced:
            tools = config.get("advanced_tools", DEFAULT_AGENT_TOOLS_ADVANCED)
            system_tpl = AGENT_SYSTEM_ADVANCED
            print(f"[agent] mode: advanced")
        else:
            tools = config.get("tools", DEFAULT_AGENT_TOOLS)
            system_tpl = AGENT_SYSTEM_BASIC

        tool_list     = get_help_list(tools)
        system_prompt = system_tpl.format(tool_list=tool_list)
        system_msg    = {"role": "system", "content": system_prompt}

        print(f"[agent] tools: {', '.join(tools)}")
        print(f"[agent] max_turns: {max_turns}  auto_apply: {auto_apply}  auto_exec: {auto_exec}")
        if plan_steps:
            print(f"[agent] plan ({total_plan} steps):")
            for _i, _s in enumerate(plan_steps, 1):
                print(f"  {_DIM}{_i}. {_s}{_R}")
        print(f"[agent] task: {task}\n")

        agent_msgs = [system_msg] + list(self.messages) + [{"role": "user", "content": task}]
        self._current_task = task
        try:
            self._run_agent_watched(watch, lambda: self._run_agent_loop(
                "agent", agent_msgs, max_turns, auto_exec, auto_apply,
                plan_steps=plan_steps, use_procs=True, plan_context=plan_context,
                preplan=preplan, done_mode=done_mode, soft=soft))
        finally:
            self._current_task = ""



# ── entry point ────────────────────────────────────────────────────────────────

def _load_startup_config() -> tuple[dict, str]:
    """Load the first config with auto: true (local → global).
    Returns (cfg_dict, config_path), or ({}, '') if none have auto: true."""
    for cfg_path in (CONFIG_FILE, GLOBAL_CONFIG_FILE):
        if os.path.isfile(cfg_path):
            try:
                with open(cfg_path, encoding="utf-8") as f:
                    cfg = CoderCLI._parse_config_yml(f.read())
                if cfg.get("auto"):
                    return cfg, cfg_path
            except OSError:
                pass
    return {}, ""


def _pick_model(models: list) -> str:
    """Interactively prompt user to pick a model by number. Exits on Ctrl+C."""
    while True:
        try:
            raw = _input("Pick [1]: ").strip() or "1"
            idx = int(raw) - 1
            if 0 <= idx < len(models):
                return models[idx]
        except (ValueError, KeyboardInterrupt, EOFError):
            print()
            sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="1bcoder — AI coder for 1B models")
    parser.add_argument("--host", default=None,
                        help="Ollama host (default: from config.yml or http://localhost:11434)")
    parser.add_argument("--model",
                        help="Model name to use (skips selection prompt)")
    parser.add_argument("--init", action="store_true",
                        help="Create .1bcoder/scripts/ in current directory and run")
    parser.add_argument("--scriptapply", metavar="SCRIPT",
                        help="Run a script headlessly (no UI). "
                             "Path relative to .1bcoder/scripts/ or absolute.")
    parser.add_argument("--param", metavar="KEY=VALUE", action="append", default=[],
                        help="Script parameter substitution (repeatable). "
                             "e.g. --param file=calc.py --param range=1-4")
    parser.add_argument("-p", "--pipe", dest="print_prompt", nargs="?", const="",
                        metavar="PROMPT",
                        help="Non-interactive mode: send PROMPT and print response to stdout. "
                             "Reads from stdin if no prompt given. Enables pipeline use.")
    parser.add_argument("--ctx", metavar="FILE",
                        help="Load context from file before starting (e.g. myctx/ctx.txt)")
    args = parser.parse_args()
    _setup_colors()
    _bootstrap_global_dir()

    if args.init:
        existed = os.path.isdir(BCODER_DIR)
        os.makedirs(SCRIPTS_DIR, exist_ok=True)
        os.makedirs(AGENTS_DIR, exist_ok=True)
        if existed:
            print(f".1bcoder already exists in {WORKDIR}")
        else:
            print(f"Initialized .1bcoder/scripts/ in {WORKDIR}")

    explicit_host  = args.host  is not None
    explicit_model = args.model is not None

    if args.scriptapply:
        # headless output is usually redirected to a file; on Windows that stream is the
        # ANSI code page (cp1251, cp1252), where the UI's box characters raise UnicodeEncodeError
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(errors="replace")
            except (AttributeError, ValueError):
                pass
        # headless never waits for the keyboard: -y covers _confirm, but some prompts
        # (agent end-of-run, map trace, param fill) read stdin directly; an empty stdin
        # gives each of them its default answer, as when stdin is not a console
        sys.stdin = io.StringIO("")
        script = args.scriptapply
        if not os.path.isabs(script):
            local_path  = os.path.join(SCRIPTS_DIR, script)
            global_path = os.path.join(GLOBAL_SCRIPTS_DIR, script)
            if os.path.isfile(local_path):
                script = local_path
            elif os.path.isfile(global_path):
                script = global_path
            else:
                script = local_path  # will produce clear error below
        if not os.path.exists(script):
            print(f"Script not found: {script}")
            sys.exit(1)
        cfg, _ = ({}, "") if (explicit_host and explicit_model) else _load_startup_config()
        host_str = args.host if explicit_host else (cfg.get("host") or "http://localhost:11434")
        base_url, provider = parse_host(host_str)
        model = args.model or cfg.get("model") or ""
        models = []
        if not model:
            try:
                models = list_models(base_url, provider)
                model = models[0]
                print(f"[model: {model}]")
            except Exception as e:
                print(f"Cannot connect to {base_url}: {e}")
                sys.exit(1)
        params = {}
        for p in args.param:
            key, _, value = p.partition("=")
            if key:
                params[key.strip()] = value.strip()
        cli = CoderCLI(base_url, model, models, provider)
        # reset script — clear any #POS so every headless run starts fresh
        lines = _load_script(script)
        if lines and _POS_RE.match(lines[0].rstrip("\n")):
            _clear_pos(lines, script)
        # quoted: "/script apply" re-splits this line with shlex, and a value such as
        # task="login fails after reset" must stay one token
        param_tokens = " ".join(shlex.quote(f"{k}={v}") for k, v in params.items())
        script_fwd = script.replace("\\", "/")   # shlex.split strips backslashes on Windows
        cli._cmd_script(f"/script apply -y {script_fwd} {param_tokens}".strip())
        sys.exit(0)

    # ── load config unless both host and model were explicitly given ──────────
    cfg, cfg_path = ({}, "") if (explicit_host and explicit_model) else _load_startup_config()

    # ── resolve host ──────────────────────────────────────────────────────────
    host_str = args.host if explicit_host else (cfg.get("host") or "http://localhost:11434")
    base_url, provider = parse_host(host_str)

    # ── connect ───────────────────────────────────────────────────────────────
    try:
        models = list_models(base_url, provider)
    except requests.exceptions.ConnectionError:
        print(f"Cannot connect to {base_url}")
        sys.exit(1)
    except requests.exceptions.HTTPError as e:
        _err(e)
        sys.exit(1)

    if not models:
        print("No models available. Run: ollama pull <model>")
        sys.exit(1)

    # ── resolve model ─────────────────────────────────────────────────────────
    desired = args.model if explicit_model else cfg.get("model")
    if desired and desired in models:
        model = desired
    elif desired:
        print(f"Model '{desired}' not available on {base_url}.")
        print("Available models:")
        for i, m in enumerate(models, 1):
            print(f"  {i}. {m}")
        model = _pick_model(models)
    elif len(models) == 1:
        model = models[0]
        print(f"Model: {model}")
    else:
        print("Available models:")
        for i, m in enumerate(models, 1):
            print(f"  {i}. {m}")
        model = _pick_model(models)

    if args.print_prompt is not None:
        cli = CoderCLI(base_url, model, models, provider)
        if cfg.get("role"):
            cli._role = cfg["role"]
        if args.ctx:
            cli._cmd_ctx(f"/ctx load {args.ctx}")

        prompt = args.print_prompt
        if not sys.stdin.isatty():
            stdin_data = sys.stdin.read()
            prompt = (stdin_data + "\n\n" + prompt).strip() if prompt else stdin_data

        if not prompt:
            print("error: no prompt — pass text after -p or pipe via stdin", file=sys.stderr)
            sys.exit(1)

        cli.messages = [{"role": "user", "content": prompt}]
        cli._stream_chat(cli.messages)
        print()
        sys.exit(0)
    else:
        global _HERDR
        _HERDR = _ade().Herdr.here(["1bcoder", *sys.argv[1:]])   # in a herdr pane: report itself
        if _HERDR:
            _HERDR.start()
        cli = CoderCLI(base_url, model, models, provider)
        if args.ctx:
            cli._cmd_ctx(f"/ctx load {args.ctx}")
        _resumed = False
        while True:
            try:
                cli.run(_resumed=_resumed)
                break
            except KeyboardInterrupt:
                break
            except Exception as _fatal_exc:
                # Last-resort net: run()'s own except-Exception around _route
                # already catches normal command failures — this only fires if
                # something escaped even that (confirmed possible: see the
                # comment in run()). Resume the REPL instead of letting the
                # whole process die; cli.messages is untouched, so context
                # survives.
                import traceback as _tb
                print(f"\n[fatal] {type(_fatal_exc).__name__}: {_fatal_exc}")
                _tb.print_exc()
                print("[fatal] session resumed — context preserved\n")
                _resumed = True


if __name__ == "__main__":
    main()
