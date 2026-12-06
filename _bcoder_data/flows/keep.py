"""keep - keep a long process: launch it in the background, ask where it is; a model reads a digest of the log.

    /flow keep start <name> [--note "what this run should do"] [--progress REGEX] -- <command>
    /flow keep attach <name> <log file> [--note "..."] [--pid N]     a process started elsewhere (its writer found)
    /flow keep list                                                   every job: state, progress, last write
    /flow keep status [name]                                          the digest, no model
    /flow keep [ask] [name] [question]                                the model answers from the digest
    /flow keep drain <name | log file> [T<n>] [--top N]               the log's structure (alias /drain);
                                                                      T<n> = the lines of one template
    /flow keep watch [name] [--every S] [--stall S]                   quiet until it ends or goes quiet far
                                                                      longer than ever before, then the model
    /flow keep stop <name> [-y]                                       kills the process tree (asks first)
    /flow keep delete <name> [name ...] [-y]                          removes a finished job's folder
                                                                      .1bcoder/keep/<name>/ (asks first; a
                                                                      running job: stop it first; an attached
                                                                      job's own log file is left where it is)
    options: --ctx N (the model's context, default num_ctx), --tail N (last lines shown)

name: a job's name, `last` (default) = the newest. A job lives in .1bcoder/keep/<name>/: job.json (command,
folder, note, pid), log.txt (stdout + stderr, PYTHONUNBUFFERED=1), exit.json (exit code, written when the
command ends), pulse.txt (every 5 s while the log grows: the time and the lines so far), templates.json.
The process is detached: it goes on after 1bcoder is closed.

The flow is for any model, the weakest too: Python measures, the model reads, one call. Python's facts are
measured only - never a word looked for: the exit code, alive or not, progress `N/M` and its rate -> time
left, the rhythm of the log (a new line every ~3 s, the longest wait so far 40 s -> "quiet now 25 min =
37x the longest wait seen"), and the log's structure (Drain-lite templates from logtools: the kinds of lines
with counts and line ranges, a slot's few values counted - `{hit@<n>=<n> x39 | skipped x1}` -, phases, and
RARE: a kind of line or a value seen once or twice). What a line MEANS (is it an error?) is the model's
reading. The digest ends with PYTHON FACTS and `now: <date time>`; the person sees both, the facts and the
model's answer. Sizes follow the model's context. Searching the log (grep, reading around a line) is the
agent's work: /agent keep_process uses /tail, /grep, /drain and this flow's status.

    /flow keep start exp17_9 --note "100 tasks x 3 query kinds, ~40 min" -- python exp17.9/run.py
    /flow keep                          -> RUNNING 1 h 2 min, 212/300 (70 %), ~25 min left (until ~15:40) ...
    /flow keep did every task get a score?
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

try:
    import logtools as L                         # 1bcoder's own module (/tail uses it too)
except ImportError:                              # an older 1bcoder without it
    L = None

KEEP_DIR = os.path.join(".1bcoder", "keep")
DRAIN_DIR = os.path.join(".1bcoder", "drain")
PROGRESS = r"(?<![\d/.:-])(\d+)\s*/\s*(\d+)(?![\d/.:-])"     # 140/400, [3/8]; not 2026/11/17 or 1.5/2
STALL = 600              # quiet limit when the log's rhythm is not known yet (too few pulses)
QUIET_X = 3              # quiet more than 3x the longest wait seen (and > 60 s) = far longer than ever before
EVERY = 60
SYSTEM = ("You keep watch over a long-running process for a person. You see a digest of its log: its structure "
          "(templates: the kinds of lines, how often, where; a slot's values counted), the first and last "
          "lines, and at the bottom PYTHON FACTS - measured by a program, exact: trust them over your own "
          "reading of the lines. 'now' is the current date and time. Answer the question from what you see, "
          "and quote the log lines (with their numbers) or the facts your answer rests on - never a bare yes or "
          "no. What a line means - an error, a skipped item, a normal message - is for you to judge. If a note "
          "says what the run should do, check the log against it. If the digest does not show what is asked, "
          "say so plainly.")


# ── jobs on disk ─────────────────────────────────────────────────────────────

def _dir(name):
    return os.path.join(KEEP_DIR, name)


def _jobs():
    """Every job, newest first."""
    if not os.path.isdir(KEEP_DIR):
        return []
    out = []
    for n in os.listdir(KEEP_DIR):
        j = _load(n)
        if j:
            out.append(j)
    return sorted(out, key=lambda j: j.get("start", 0), reverse=True)


def _load(name):
    try:
        with open(os.path.join(_dir(name), "job.json"), encoding="utf-8") as f:
            j = json.load(f)
    except (OSError, ValueError):
        return None
    j["name"] = name
    try:
        with open(os.path.join(_dir(name), "exit.json"), encoding="utf-8") as f:
            j["exit"] = json.load(f)
    except (OSError, ValueError):
        j["exit"] = None
    return j


def _save(j):
    os.makedirs(_dir(j["name"]), exist_ok=True)
    with open(os.path.join(_dir(j["name"]), "job.json"), "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in j.items() if k not in ("name", "exit")}, f, indent=1)


def _resolve(name):
    """A job by name, or the newest for '' / 'last'; None with a message when there is none."""
    if name and name != "last":
        j = _load(name)
        if not j:
            print(f"[keep] no job '{name}' - /flow keep list")
        return j
    js = _jobs()
    if not js:
        print("[keep] no jobs yet - /flow keep start <name> -- <command>  or  /flow keep attach <name> <log>")
        return None
    return js[0]


def _log_path(j):
    return j.get("log") or os.path.join(_dir(j["name"]), "log.txt")


# ── the process ──────────────────────────────────────────────────────────────

# Runs detached: starts the command, logs it, writes exit.json when it ends; a thread notes every 5 s, while
# the log grows, the time and the lines so far (pulse.txt) - the log's rhythm, measured.
WRAPPER = r'''
import json, os, subprocess, sys, threading, time
job = sys.argv[1]
with open(os.path.join(job, "job.json"), encoding="utf-8") as f:
    cfg = json.load(f)
logp = os.path.join(job, "log.txt")
log = open(logp, "ab", buffering=0)
seen = {"size": 0, "lines": 0}
lock = threading.Lock()
def pulse_once():
    with lock:
        try:
            s = os.path.getsize(logp)
            if s > seen["size"]:
                with open(logp, "rb") as fh:
                    fh.seek(seen["size"])
                    seen["lines"] += fh.read(s - seen["size"]).count(b"\n")
                seen["size"] = s
                with open(os.path.join(job, "pulse.txt"), "a") as o:
                    o.write("%.1f %d\n" % (time.time(), seen["lines"]))
        except OSError:
            pass
def pulse():
    while True:
        pulse_once()
        time.sleep(5)
threading.Thread(target=pulse, daemon=True).start()
env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
try:
    p = subprocess.Popen(cfg["cmd"], shell=True, cwd=cfg["cwd"], stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, env=env, **kw)
    rc = p.wait()
except Exception as e:
    log.write(("[keep] could not start: %s\n" % e).encode("utf-8"))
    rc = -1
pulse_once()                                   # the last lines, also of a run shorter than one pulse
with open(os.path.join(job, "exit.json"), "w", encoding="utf-8") as f:
    json.dump({"rc": rc, "end": time.time()}, f)
'''


def _writers(log):
    """The processes holding the log open - its writers: [(pid, name, command line)], oldest first.
    None = cannot look (no psutil on Windows). A person does not know a pid; Python finds it.
    Those started around or after the log was made are looked at first (few; open_files is slow on Windows),
    then the rest."""
    target = os.path.normcase(os.path.realpath(log))
    try:
        import psutil
    except ImportError:
        psutil = None
    if psutil is None:
        if not os.path.isdir("/proc"):
            return None
        hits = []
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue
            try:
                fds = os.listdir(f"/proc/{d}/fd")
                if any(os.path.normcase(os.path.realpath(f"/proc/{d}/fd/{x}")) == target for x in fds):
                    cmd = open(f"/proc/{d}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
                    hits.append((int(d), cmd.split(" ")[0].rsplit("/", 1)[-1], cmd.strip()))
            except OSError:
                continue
        return hits
    from concurrent.futures import ThreadPoolExecutor
    me = os.getpid()
    procs = [p for p in psutil.process_iter(["pid", "name", "create_time"]) if p.info["pid"] not in (0, 4, me)]
    born = os.path.getctime(log)
    near = [p for p in procs if (p.info["create_time"] or 0) >= born - 600]

    def holds(p):
        try:
            return any(os.path.normcase(os.path.realpath(f.path)) == target for f in p.open_files())
        except Exception:
            return False

    hits = []
    for group in (near, [p for p in procs if p not in near]):
        with ThreadPoolExecutor(16) as ex:
            hits = [p for p, h in zip(group, ex.map(holds, group)) if h]
        if hits:
            break
    out = []
    for p in sorted(hits, key=lambda p: p.info["create_time"] or 0):
        try:
            cmd = " ".join(p.cmdline())
        except Exception:
            cmd = ""
        out.append((p.info["pid"], p.info["name"] or "", cmd))
    return out


def _pids(j):
    return j.get("pids") or ([j["pid"]] if j.get("pid") else [])


def _alive(pid):
    if not pid:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259                # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _start(name, cmd, note="", progress=""):
    if _load(name):
        print(f"[keep] job '{name}' exists - another name, or look at it: /flow keep {name}")
        return None
    j = {"name": name, "cmd": cmd, "cwd": os.getcwd(), "note": note, "progress": progress,
         "start": time.time(), "kind": "started", "samples": []}
    _save(j)
    open(os.path.join(_dir(name), "log.txt"), "wb").close()
    if os.name == "nt":
        kw = {"creationflags": 0x08000000 | 0x00000200}     # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    else:
        kw = {"start_new_session": True}
    p = subprocess.Popen([sys.executable, "-c", WRAPPER, os.path.abspath(_dir(name))],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    j["pid"] = p.pid
    _save(j)
    return j


def _stop(j):
    for pid in _pids(j):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        else:
            import signal
            try:
                os.killpg(os.getpgid(int(pid)), signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass
    if j.get("kind") == "started" and not j.get("exit"):
        with open(os.path.join(_dir(j["name"]), "exit.json"), "w", encoding="utf-8") as f:
            json.dump({"rc": None, "end": time.time(), "stopped": True}, f)


def _delete(names, yes=False, in_agent=False):
    """Remove finished jobs' folders .1bcoder/keep/<name>/ -> the names removed. A running job is refused
    (stop it first); an attached job's log file, outside the folder, is not touched."""
    if not names:
        print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow keep delete <name> [name ...] [-y]")
        return []
    if in_agent:
        print("[keep] an agent does not delete jobs - the person does: /flow keep delete " + " ".join(names))
        return []
    jobs = []
    for n in names:
        if n in (".", "..") or os.path.basename(n) != n:
            print(f"[keep] '{n}' is not a job name")
            continue
        j = _load(n)
        if not j:
            print(f"[keep] no job '{n}' - /flow keep list")
            continue
        state, _ = _state(j)
        if state == "RUNNING":
            print(f"[keep] '{n}' is RUNNING - stop it first: /flow keep stop {n}")
            continue
        jobs.append((j, state))
    if not jobs:
        return []
    for j, state in jobs:
        extra = f" (its log {j['log']} stays)" if j.get("kind") == "attached" and j.get("log") else ""
        print(f"  {j['name']}: {state}, {_dir(j['name'])}{extra}")
    if not yes and input(f"delete {len(jobs)} job(s)? [y/N] ").strip().lower() != "y":
        print("[keep] nothing deleted")
        return []
    done = []
    for j, _ in jobs:
        try:
            shutil.rmtree(_dir(j["name"]))
            done.append(j["name"])
        except OSError as e:
            print(f"[keep] '{j['name']}' not deleted: {e}")
    if done:
        print(f"[keep] deleted {', '.join(done)}")
    return done


def _state(j):
    """RUNNING / FINISHED / FAILED / STOPPED / GONE / UNKNOWN, and a few words."""
    e = j.get("exit")
    if e:
        took = _dur(e["end"] - j["start"])
        if e.get("stopped"):
            return "STOPPED", f"stopped by /flow keep stop after {took}"
        return ("FINISHED" if e["rc"] == 0 else "FAILED"), f"exit code {e['rc']} after {took}, {_ago(e['end'])}"
    live = [p for p in _pids(j) if _alive(p)]
    if live:
        return "RUNNING", f"pid {', '.join(map(str, live))}, {_dur(time.time() - j['start'])} so far"
    if j.get("kind") == "attached" and not _pids(j):
        return "UNKNOWN", "attached log, no process was found writing it - only the log tells"
    return "GONE", "the process is not running and left no exit code (killed, closed, or the machine restarted)"


# ── measured facts ───────────────────────────────────────────────────────────

def _dur(s):
    s = int(max(0, s))
    if s < 90:
        return f"{s} s"
    if s < 5400:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60} min"


def _ago(t):
    return _dur(time.time() - t) + " ago"


def _clock(t):
    """14:32 today, else 2026-11-16 14:32."""
    lt = time.localtime(t)
    return time.strftime("%H:%M" if lt[:3] == time.localtime()[:3] else "%Y-%m-%d %H:%M", lt)


def _progress(rows, j):
    """(done, total, line no, line) of the last progress mark in the last 200 lines, or None."""
    rx = re.compile(j.get("progress") or PROGRESS)
    for i in range(len(rows) - 1, max(-1, len(rows) - 201), -1):
        for m in reversed(list(rx.finditer(rows[i]))):
            try:
                done, total = int(m.group(1)), int(m.group(2))
            except (IndexError, ValueError):
                continue
            if 0 <= done <= total and total > 1:
                return done, total, i + 1, rows[i].strip()
    return None


def _pulses(j, n_lines, running):
    """The log's rhythm: the wrapper's pulse.txt; for an attached job each look adds a pulse."""
    path = os.path.join(_dir(j["name"]), "pulse.txt")
    pts = L.read_pulses(path)
    if j.get("kind") == "attached" and running and os.path.isdir(_dir(j["name"])) and \
            (not pts or pts[-1][1] != n_lines):
        with open(path, "a") as fh:
            fh.write("%.1f %d\n" % (time.time(), n_lines))
        pts.append((time.time(), n_lines))
    return pts


def facts(j, stall=STALL, sample=True, mine=True):
    """Everything Python can measure about a job, as a dict; and the log's lines."""
    path = _log_path(j)
    rows = L.lines(path)
    state, why = _state(j)
    running = state in ("RUNNING", "UNKNOWN")
    f = {"name": j["name"], "state": state, "why": why, "cmd": j.get("cmd", ""), "cwd": j.get("cwd", ""),
         "note": j.get("note", ""), "log": path, "lines": len(rows), "start": j.get("start"), "exit": j.get("exit"),
         "last_line": rows[-1].strip() if rows else ""}
    try:
        st = os.stat(path)
        f["size"], f["quiet"], f["mtime"] = st.st_size, time.time() - st.st_mtime, st.st_mtime
    except OSError:
        f["size"], f["quiet"], f["mtime"] = 0, None, None
    f["rhythm"] = L.gaps(_pulses(j, len(rows), running)) if sample else None
    r = f["rhythm"]
    if not running or f["quiet"] is None:
        f["stalled"] = False
    elif r and r["longest"] > 0:                         # measured against this log's own rhythm
        f["stalled"] = f["quiet"] > max(60, QUIET_X * r["longest"])
    else:                                                # not enough pulses yet: the fixed limit
        f["stalled"] = f["quiet"] > stall
    p = _progress(rows, j)
    f["progress"], f["eta"] = p, None
    if p:
        now = time.time()
        smp = [s for s in j.get("samples", []) if s[2] == p[1]]      # looks at the same total only
        if smp and p[0] > smp[0][1] and now > smp[0][0]:
            rate = (p[0] - smp[0][1]) / (now - smp[0][0])
            f["eta"] = (p[1] - p[0]) / rate if rate > 0 else None
            f["rate"] = rate * 60
        if sample and state == "RUNNING" and (not smp or smp[-1][1] != p[0]):
            j.setdefault("samples", []).append([now, p[0], p[1]])
            j["samples"] = j["samples"][-20:]
            _save(j)
    f["tpl"] = L.templates(rows, os.path.join(_dir(j["name"]), "templates.json") if os.path.isdir(_dir(j["name"]))
                           else None, final=not running) if mine else None
    f["rare"] = L.rare(f["tpl"], len(rows)) if mine else []
    return f, rows


def python_facts(f, max_rare=4):
    """What Python measured - for the person and, as input, for the model. The time is the last line."""
    out = ["PYTHON FACTS (measured by a program - exact):"]
    st = f["state"]
    if st == "RUNNING":
        out.append(f"  state: RUNNING - {f['why']}" + (f", started {_clock(f['start'])}" if f.get("start") else ""))
    elif st in ("FINISHED", "FAILED", "STOPPED") and f.get("exit"):
        out.append(f"  state: {st} - {f['why']} (at {_clock(f['exit']['end'])})")
    else:
        out.append(f"  state: {st} - {f['why']}")
    p = f["progress"]
    if p:
        line = f"  progress: {p[0]}/{p[1]} ({100 * p[0] // p[1]} %) at line {p[2]}"
        if f.get("eta"):
            line += f"; {f['rate']:.1f}/min, ~{_dur(f['eta'])} left (until ~{_clock(time.time() + f['eta'])})"
        out.append(line)
    else:
        out.append("  progress: no N/M mark in the last 200 lines")
    if f["quiet"] is None:
        out.append("  output: no log file yet")
    else:
        out.append(f"  output: {f['lines']} lines, last write {_clock(f['mtime'])} ({_dur(f['quiet'])} ago)")
    r = f.get("rhythm")
    if r:
        line = f"  rhythm: a new line every ~{r['mean']:.1f} s on average, the longest wait so far {_dur(r['longest'])}"
        if st in ("RUNNING", "UNKNOWN") and f["quiet"] is not None and r["longest"] > 0:
            line += f"; quiet now {_dur(f['quiet'])} = {f['quiet'] / r['longest']:.1f}x the longest wait"
        out.append(line)
    if f["stalled"]:
        why = (f"{QUIET_X}x longer than any wait before" if r and r["longest"] > 0 else
               "longer than the limit (the rhythm is not known yet)")
        out.append(f"  QUIET FAR TOO LONG: no output for {_dur(f['quiet'])} (since {_clock(f['mtime'])}), {why}")
    rare = f.get("rare") or []
    if rare:
        out.append(f"  RARE: {len(rare)} thing(s) seen once or twice" + (f", the last {max_rare}" if len(rare) > max_rare else "") + ":")
        out += [f"    {t}" for _, t in rare[-max_rare:]]
    if st not in ("RUNNING", "UNKNOWN") and f["last_line"]:
        out.append(f"  the last line ({f['lines']}): {f['last_line'][:160]}")
    out.append(L.now_line())
    return "\n".join(out)


# ── the digest: sizes from the model's context ───────────────────────────────

CHARS_PER_TOKEN = 2.0      # a log tokenizes poorly (numbers, symbols): measured ~1.8 with gemma3 / qwen3 (exp19)


def sizes(num_ctx, tail=None):
    """How much of the log a model of num_ctx tokens sees: the digest ~55 %, the rest for the system prompt,
    the question and the answer."""
    c = max(1024, int(num_ctx or 4096))
    return {"tail": tail if tail is not None else max(4, min(40, c // 400)),
            "templates": max(5, min(40, c // 350)),
            "rare": max(3, min(15, c // 800)),
            "phases": max(3, min(12, c // 1000)),
            "digest": int(c * CHARS_PER_TOKEN * 0.55)}


def _render(f, rows, sz, head=True):
    out = [f"JOB {f['name']}",
           f"command: {f['cmd']}" if f["cmd"] else "",
           f"folder: {f['cwd']}" if f["cwd"] else "",
           f"note (what the run should do): {f['note']}" if f["note"] else "",
           f"log: {f['log']} - {f['lines']} lines, {f['size'] // 1024} KB"]
    if f.get("tpl") and f["tpl"]["groups"]:
        out.append(L.report(f["tpl"], top=sz["templates"], rare_most=0, phases_most=sz["phases"]))
    if head and len(rows) > sz["tail"] + 3:
        out.append("first lines:\n" + L.squeeze([(i + 1, rows[i]) for i in range(3)]))
    if sz["tail"]:
        out.append(f"last lines:\n{L.tail_of(rows, sz['tail']) or '(empty)'}")
    out.append(python_facts(f, sz["rare"]))               # last: the facts and the time, nearest the question
    return "\n".join(l for l in out if l)


def digest(f, rows, sz=None):
    """The model's input from Python, shrunk to sz['digest'] characters: fewer last lines, then templates."""
    sz = dict(sz or sizes(4096))
    text = _render(f, rows, sz)
    while len(text) > sz["digest"] and (sz["tail"] > 2 or sz["templates"] > 3 or sz["phases"] > 0):
        if sz["tail"] > 2:
            sz["tail"] -= 2
        elif sz["templates"] > 3:
            sz["templates"] -= 2
        else:
            sz["phases"] = 0
        text = _render(f, rows, sz, head=False)
    if len(text) > sz["digest"]:                          # still too long: keep the bottom (facts, time)
        text = "...\n" + text[-sz["digest"]:]
    return text


def card(f):
    """One line for `list` and `watch`."""
    p = f["progress"]
    pr = f" {p[0]}/{p[1]}" if p else ""
    eta = f" ~{_dur(f['eta'])} left" if f.get("eta") else ""
    q = f", quiet {_dur(f['quiet'])}" if f["quiet"] is not None else ""
    st = " QUIET-TOO-LONG" if f["stalled"] else ""
    return f"{f['name']:<20} {f['state']:<8}{st}{pr}{eta}{q}  - {f['cmd'][:60]}"


# ── the model: one call ──────────────────────────────────────────────────────

def ask(chat, j, question, tail=None, num_ctx=None):
    """-> (facts, the Python facts text, the model's reply)."""
    f, rows = facts(j)
    sz = sizes(num_ctx or getattr(chat, "num_ctx", 4096), tail)
    text = digest(f, rows, sz)
    chat._sep("keep: the model")
    reply = chat._stream_chat([{"role": "system", "content": SYSTEM},
                               {"role": "user", "content": f"{text}\n\nQuestion: {question}"}]) or ""
    reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip()
    return f, python_facts(f, sz["rare"]), reply


# ── drain: the structure of any log ──────────────────────────────────────────

def drain(target, tid=None, top=20):
    """The structure of a job's log or of any log file; tid = the lines of one template."""
    j = _load(target) if target else _resolve("last")
    if j:
        path, state_path = _log_path(j), os.path.join(_dir(j["name"]), "templates.json")
        final = _state(j)[0] not in ("RUNNING", "UNKNOWN")
    elif target and os.path.isfile(target):
        path = target
        key = re.sub(r"[^\w.-]", "_", os.path.basename(target)) + "-" + \
            hashlib.md5(os.path.abspath(target).encode()).hexdigest()[:8]
        os.makedirs(os.path.join(DRAIN_DIR, key), exist_ok=True)
        state_path, final = os.path.join(DRAIN_DIR, key, "templates.json"), False
    else:
        return f"[drain] no job and no file '{target}'"
    rows = L.lines(path)
    st = L.templates(rows, state_path, final=final)
    if tid is not None:
        if tid >= len(st["groups"]):
            return f"[drain] no template T{tid}; there are T0-T{len(st['groups']) - 1}"
        return L.template_lines(rows, st["groups"][tid])
    return f"{path}\n" + L.report(st, top=top, total=len(rows))


# ── the command ──────────────────────────────────────────────────────────────

def _opt(args, name, flag=False):
    """Take --name VALUE (or a bare --name) out of args -> (value, rest)."""
    if flag:
        m = re.search(rf"(?:^|\s){name}(?=\s|$)", args)
        return (bool(m), args[:m.start()] + args[m.end():] if m else args)
    m = re.search(rf"(?:^|\s){name}\s+(\"[^\"]*\"|'[^']*'|\S+)", args)
    if not m:
        return None, args
    return m.group(1).strip("\"'"), args[:m.start()] + args[m.end():]


def _out(chat, text, ctx=True):
    if getattr(chat, "_in_agent", False):
        return text
    if ctx:
        chat.messages.append({"role": "user", "content": text})
    return None


def run(chat, args: str):
    if L is None:
        print("[keep] this 1bcoder has no logtools module - update 1bcoder (pip install -U 1bcoder, or "
              "pip install -e <clone>)")
        return
    args = args.strip()
    cmd_part = ""
    if " -- " in f" {args} ":
        args, _, cmd_part = f" {args} ".partition(" -- ")
        args, cmd_part = args.strip(), cmd_part.strip()
    every, args = _opt(args, "--every")
    stall, args = _opt(args, "--stall")
    note, args = _opt(args, "--note")
    prog, args = _opt(args, "--progress")
    pid, args = _opt(args, "--pid")
    tail, args = _opt(args, "--tail")
    ctx, args = _opt(args, "--ctx")
    top, args = _opt(args, "--top")
    yes, args = _opt(args, "-y", flag=True)
    stall = int(stall) if stall else STALL
    tail = int(tail) if tail else None
    ctx = int(ctx) if ctx else None
    words = args.split()
    sub = words[0] if words else "ask"
    rest = words[1:]
    known = {"start", "attach", "list", "status", "ask", "drain", "watch", "stop", "delete"}
    if sub not in known:                                   # /flow keep [name] [question]
        sub, rest = "ask", words

    if sub == "start":
        if not rest or not cmd_part:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow keep start <name> [--note \"...\"] -- <command>")
            return
        j = _start(rest[0], cmd_part, note or "", prog or "")
        if j:
            print(f"[keep] started '{j['name']}' (pid {j['pid']}) in {j['cwd']}\n"
                  f"       log: {_log_path(j)}\n       look: /flow keep {j['name']}   watch: /flow keep watch {j['name']}")
            return _out(chat, f"[keep] started job '{j['name']}': {cmd_part}" + (f" - {note}" if note else ""))
        return

    if sub == "attach":
        if len(rest) < 2:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow keep attach <name> <log file> [--pid N] [--note \"...\"]")
            return
        name, log = rest[0], " ".join(rest[1:]).strip("\"'")
        if _load(name):
            print(f"[keep] job '{name}' exists")
            return
        if not os.path.isfile(log):
            print(f"[keep] no such log file: {log}")
            return
        if pid:
            pids, how = [int(pid)], f"pid {pid} (given)"
        else:
            print("[keep] looking for the process that writes the log ...", flush=True)
            w = _writers(log)
            pids = [x[0] for x in w or []]
            how = ("no process found writing it - its state will come from the log only" if w is not None else
                   "cannot look for its writer here (pip install psutil) - give --pid N, or the log alone tells")
            if w:
                how = "written by " + "; ".join(f"{n} {p}" + (f": {c[:80]}" if c else "") for p, n, c in w)
        _save({"name": name, "cmd": cmd_part, "cwd": os.getcwd(), "note": note or "", "progress": prog or "",
               "start": os.path.getctime(log), "kind": "attached", "log": os.path.abspath(log),
               "pid": pids[-1] if pids else None, "pids": pids, "samples": []})
        print(f"[keep] attached '{name}' -> {os.path.abspath(log)}\n       {how}")
        return

    if sub == "list":
        js = _jobs()
        if not js:
            print("[keep] no jobs yet - /flow keep start <name> -- <command>")
            return
        for j in js:
            print(card(facts(j, sample=False, mine=False)[0]))
        return

    if sub == "drain":                                     # a job or any log file
        tid = next((int(w[1:]) for w in rest if re.fullmatch(r"[Tt]\d+", w)), None)
        target = " ".join(w for w in rest if not re.fullmatch(r"[Tt]\d+", w)).strip("\"'")
        text = drain(target, tid, int(top) if top else 20)
        print(text)
        chat._last_output = text
        return _out(chat, f"[drain {target}]\n{text}")

    if sub == "delete":                                    # names its jobs, never 'the newest'
        _delete(rest, yes, getattr(chat, "_in_agent", False))
        return

    if sub == "stop":                                      # stop names its job, never 'the newest'
        if not rest:
            print("NOT DONE - WRONG COMMAND FORMAT\nusage: /flow keep stop <name> [-y]")
            return
        j = _resolve(rest[0])
    else:                                                  # a first word that names a job is the job
        j = _resolve(rest[0] if rest and _load(rest[0]) else "last")
    if not j:
        return
    if rest and rest[0] == j["name"]:
        rest = rest[1:]

    if sub == "status":
        f, rows = facts(j)
        text = digest(f, rows, sizes(ctx or getattr(chat, "num_ctx", 4096), tail))
        chat._sep("keep")
        print(text)
        chat._last_output = text
        return _out(chat, f"[keep status]\n{text}")

    if sub == "stop":
        state, _ = _state(j)
        if state != "RUNNING":
            print(f"[keep] '{j['name']}' is {state}, nothing to stop")
            return
        if getattr(chat, "_in_agent", False):
            print("[keep] an agent does not stop jobs - the person does: /flow keep stop " + j["name"])
            return
        if not yes and input(f"kill '{j['name']}' (pid {j['pid']}) and its children? [y/N] ").strip().lower() != "y":
            print("[keep] not stopped")
            return
        _stop(j)
        print(f"[keep] stopped '{j['name']}'")
        return

    if sub == "watch":
        if getattr(chat, "_in_agent", False):
            print("[keep] watch blocks - an agent asks /flow keep status instead")
            return
        every_s = int(every) if every else EVERY
        print(f"[keep] watching '{j['name']}' every {every_s} s (Ctrl+C stops watching, not the job)")
        f0, _ = facts(j, stall=stall)
        kinds, event, last = len(f0["tpl"]["groups"]), None, ""
        try:
            while True:
                j = _load(j["name"]) or j
                f, rows = facts(j, stall=stall)
                line = card(f)
                if line != last:
                    print(time.strftime("%H:%M ") + line)
                    last = line
                for g in f["tpl"]["groups"][kinds:]:       # a new kind of line: shown, no model call
                    print(f"       new kind of line T{g['id']} at line {g['a']}: {rows[g['a'] - 1].strip()[:120]}")
                kinds = len(f["tpl"]["groups"])
                if f["state"] not in ("RUNNING", "UNKNOWN"):
                    event = f"The job ended: {f['state']} ({f['why']}). Did it do what it should, and what is the result?"
                elif f["stalled"]:
                    event = f"No output for {_dur(f['quiet'])}, far longer than before. Is it stuck, or in a quiet stage?"
                if event:
                    break
                time.sleep(every_s)
        except KeyboardInterrupt:
            print("\n[keep] stopped watching (the job goes on)")
            return
        question = event
    else:
        question = " ".join(rest).strip() or ("Where are we? State, progress and time left, anything that went "
                                              "wrong, and whether the run looks healthy.")

    f, pf, reply = ask(chat, j, question, tail=tail, num_ctx=ctx)
    chat._sep("keep: python")
    print(pf)                                              # the person sees both: what Python measured
    text = f"[keep {j['name']}] {question}\n{pf}\nthe model: {reply}"   # and what the model made of it
    return _out(chat, text)
