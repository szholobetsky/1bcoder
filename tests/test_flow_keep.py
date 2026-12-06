"""/flow keep: a detached job, measured facts (no word searched for), the log's structure, one model call."""
import importlib.util
import os
import sys
import time

import logtools as L

_P = os.path.join(os.path.dirname(__file__), "..", "_bcoder_data", "flows", "keep.py")
_spec = importlib.util.spec_from_file_location("_flow_keep", _P)
F = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(F)


class Chat:
    def __init__(self, replies=()):
        self.replies = list(replies)
        self.prompts = []
        self.messages = []
        self.num_ctx = 4096
        self._last_output = ""

    def _sep(self, t=""):
        pass

    def _stream_chat(self, msgs):
        self.prompts.append(msgs[-1]["content"])
        return self.replies.pop(0)


def _job(tmp_path, monkeypatch, log_text, **kw):
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "run.log"
    log.write_bytes(log_text.encode("utf-8"))
    j = {"name": "j1", "cmd": "python run.py", "cwd": str(tmp_path), "note": "", "progress": "",
         "start": time.time() - 120, "kind": "attached", "log": str(log), "pid": None, "samples": []}
    j.update(kw)
    F._save(j)
    return F._load("j1")


def test_progress_skips_dates_and_finds_the_last_mark():
    j = {"progress": ""}
    rows = ["2026/11/17 run", "[3/8] the vocabulary", "task 12/100 done", "1.5/2 ratio"]
    assert F._progress(rows, j)[:3] == (12, 100, 3)
    assert F._progress(["2026/11/17 12:00"], j) is None
    assert F._progress(["step=7 of 9"], {"progress": r"step=(\d+) of (\d+)"})[:2] == (7, 9)


def test_no_word_is_searched_for(tmp_path, monkeypatch):
    j = _job(tmp_path, monkeypatch, "start\nTraceback (most recent call last):\nValueError: bad\nFAILED\n")
    f, rows = F.facts(j)
    text = F.digest(f, rows, F.sizes(8192))
    assert "ERRORS" not in text and "error-like" not in text and not hasattr(F, "ERRORS")


def test_digest_holds_structure_tail_and_ends_with_facts_and_the_time(tmp_path, monkeypatch):
    log = "".join(f"task {i}/50 ok\n" for i in range(1, 21)) + "same\nsame\nsame\n"
    j = _job(tmp_path, monkeypatch, log, note="50 tasks")
    f, rows = F.facts(j)
    text = F.digest(f, rows, F.sizes(8192))
    assert "structure:" in text and "progress: 20/50 (40 %)" in text and "(the line above x3)" in text
    assert "note (what the run should do): 50 tasks" in text
    assert text.splitlines()[-1].startswith("now: ") and "PYTHON FACTS" in text


def test_the_digest_fits_the_context(tmp_path, monkeypatch):
    j = _job(tmp_path, monkeypatch, "".join(f"[run] task {i}/900 hit@10=0.5 map=0.4 " + "x" * 80 + "\n"
                                            for i in range(900)))
    f, rows = F.facts(j)
    for ctx in (2048, 4096, 16384):
        sz = F.sizes(ctx)
        text = F.digest(f, rows, sz)
        assert len(text) <= sz["digest"] + 4 and text.splitlines()[-1].startswith("now: ")
    assert F.sizes(2048)["tail"] < F.sizes(16384)["tail"]


def test_quiet_is_judged_against_the_logs_own_rhythm(tmp_path, monkeypatch):
    j = _job(tmp_path, monkeypatch, "".join(f"line {i}\n" for i in range(30)), pid=os.getpid())
    t = time.time() - 1000
    with open(os.path.join(F._dir("j1"), "pulse.txt"), "w") as fh:     # a new line every 10 s, then quiet
        fh.write("".join(f"{t + 10 * k:.1f} {k}\n" for k in range(31)))
    old = time.time() - 600
    os.utime(j["log"], (old, old))
    f, _ = F.facts(F._load("j1"))
    assert abs(f["rhythm"]["longest"] - 10) < 0.01 and f["stalled"]
    pf = F.python_facts(f)
    assert "QUIET FAR TOO LONG" in pf and "x the longest wait" in pf


def test_a_quiet_spell_like_the_ones_before_is_not_flagged(tmp_path, monkeypatch):
    j = _job(tmp_path, monkeypatch, "".join(f"line {i}\n" for i in range(5)), pid=os.getpid())
    t = time.time() - 2000
    with open(os.path.join(F._dir("j1"), "pulse.txt"), "w") as fh:     # waits of 300 s are this log's way
        fh.write("".join(f"{t + 300 * k:.1f} {k}\n" for k in range(6)))
    old = time.time() - 400
    os.utime(j["log"], (old, old))
    f, _ = F.facts(F._load("j1"))
    assert not f["stalled"]


def test_ask_is_one_call_and_returns_the_facts_too(tmp_path, monkeypatch):
    j = _job(tmp_path, monkeypatch, "".join(f"task {i} ok\n" for i in range(200)))
    chat = Chat(["All 200 ran (line 200)."])
    f, pf, reply = F.ask(chat, j, "did all run?")
    assert len(chat.prompts) == 1 and reply.startswith("All 200")
    assert pf.startswith("PYTHON FACTS") and pf.splitlines()[-1].startswith("now: ")


def test_start_runs_detached_and_writes_the_exit_code_and_pulses(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cmd = f'"{sys.executable}" -c "print(\'1/2\'); print(\'2/2\'); raise SystemExit(3)"'
    F._start("t", cmd)
    for _ in range(150):
        if os.path.exists(os.path.join(F._dir("t"), "exit.json")):
            break
        time.sleep(0.1)
    f, _ = F.facts(F._load("t"))
    assert f["state"] == "FAILED" and "exit code 3" in f["why"]
    assert f["progress"][:2] == (2, 2)
    assert L.read_pulses(os.path.join(F._dir("t"), "pulse.txt"))[-1][1] == 2
    assert F._start("t", cmd) is None                         # a name is used once


def test_run_routes_a_bare_question_to_the_newest_job(tmp_path, monkeypatch):
    _job(tmp_path, monkeypatch, "all good 3/3\n")
    chat = Chat(["Finished all 3."])
    F.run(chat, "is it finished?")
    assert "Question: is it finished?" in chat.prompts[0]
    last = chat.messages[-1]["content"]
    assert "[keep j1] is it finished?" in last and "PYTHON FACTS" in last and "the model: Finished all 3." in last


def test_drain_of_a_job_and_of_any_file(tmp_path, monkeypatch):
    _job(tmp_path, monkeypatch, "load a\n" + "".join(f"task {i} ok\n" for i in range(30)) + "end\n")
    chat = Chat()
    F.run(chat, "drain j1")                               # may still be written: the last line waits
    assert "31 lines -> 2 templates" in chat._last_output
    tid = next(g["id"] for g in F.facts(F._load("j1"))[0]["tpl"]["groups"] if g["t"][0] == "task")
    F.run(chat, f"drain j1 T{tid}")
    assert "30 line(s)" in chat._last_output and "task 29 ok" in chat._last_output
    other = tmp_path / "other.log"
    other.write_text("x 1\nx 2\nx 3\n", encoding="utf-8")
    F.run(chat, f"drain {other}")
    assert "-> 1 templates" in chat._last_output
    assert os.path.isdir(F.DRAIN_DIR)                     # its state in .1bcoder/drain/<name>/


# ── logtools ─────────────────────────────────────────────────────────────────

def test_lines_collapse_progress_bars_and_ansi(tmp_path):
    p = tmp_path / "x.log"
    p.write_bytes(b"start\r\n\x1b[32mgreen\x1b[0m\n 10%|#  | 1/10\r 50%|##| 5/10\r\n")
    assert L.lines(str(p)) == ["start", "green", " 50%|##| 5/10"]


def test_templates_count_a_slots_values_and_find_the_rare_one():
    rows = [f"task {i}/40 hit@10=0.{i:02d}" for i in range(1, 17)] + ["task 17/40 skipped"] + \
           [f"task {i}/40 hit@10=0.{i:02d}" for i in range(18, 41)] + ["MAP 0.41 (39 of 40 tasks)"]
    st = L.templates(rows)
    g = st["groups"][0]
    assert g["n"] == 40 and "skipped x1" in L.tpl_text(g) and "hit@<n>=<n> x39" in L.tpl_text(g)
    rr = L.rare(st, len(rows))
    assert any("value 'skipped' only 1 of 40" in t for _, t in rr) and any(n == 17 for n, _ in rr)


def test_templates_are_mined_incrementally(tmp_path):
    sp = str(tmp_path / "templates.json")
    rows = [f"step {i} ok" for i in range(10)]
    L.templates(rows, sp, final=False)
    rows += [f"step {i} ok" for i in range(10, 30)] + ["Traceback (most recent call last):", "boom"]
    st = L.templates(rows, sp, final=False)
    assert st["done"] == len(rows) - 1                    # the last line waits: a bar may still grow it
    assert st["groups"][0]["n"] == 30 and len(st["phases"]) == 2
    st = L.templates(["another log"] + rows, sp)          # rewritten: started again
    assert st["groups"][0]["t"] == ["another", "log"]


def test_gaps():
    assert L.gaps([(0, 0)]) is None
    g = L.gaps([(0, 0), (5, 2), (10, 2), (40, 3), (45, 10)])
    assert g["longest"] == 35 and abs(g["mean"] - 4.5) < 1e-9


def test_attach_finds_the_process_writing_the_log(tmp_path, monkeypatch, capsys):
    import subprocess
    import pytest
    pytest.importorskip("psutil")
    monkeypatch.chdir(tmp_path)
    log = tmp_path / "run.log"
    code = ("import sys,time\nf=open(sys.argv[1],'a')\nf.write('started\\n');f.flush()\n"
            "print('ready',flush=True)\ntime.sleep(60)\n")
    p = subprocess.Popen([sys.executable, "-c", code, str(log)], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "ready"
        F.run(Chat(), f"attach w1 {log}")
        j = F._load("w1")
        assert p.pid in j["pids"] and F._state(j)[0] == "RUNNING"
        assert "written by" in capsys.readouterr().out
    finally:
        p.kill()
        p.wait()
    assert F._state(F._load("w1"))[0] == "GONE"


def test_attach_with_no_writer_leaves_the_state_to_the_log(tmp_path, monkeypatch):
    import pytest
    pytest.importorskip("psutil")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "old.log").write_text("done\n")
    F.run(Chat(), f"attach w2 {tmp_path / 'old.log'}")
    j = F._load("w2")
    assert j["pids"] == [] and F._state(j)[0] == "UNKNOWN"


def test_delete_removes_a_finished_job_but_not_a_running_one_nor_an_attached_log(tmp_path, monkeypatch):
    j = _job(tmp_path, monkeypatch, "done 1/1\n")                 # attached, no process: UNKNOWN
    F._save({"name": "live", "cmd": "x", "cwd": str(tmp_path), "start": time.time(), "kind": "started",
             "pid": os.getpid(), "samples": []})                   # this test's own process: RUNNING
    chat = Chat()
    F.run(chat, "delete")                                         # a name is required
    assert os.path.isdir(F._dir("j1"))
    chat._in_agent = True
    F.run(chat, "delete j1 -y")                                   # never from an agent
    assert os.path.isdir(F._dir("j1"))
    chat._in_agent = False
    monkeypatch.setattr("builtins.input", lambda *_: "n")
    F.run(chat, "delete j1")                                      # asks; no = kept
    assert os.path.isdir(F._dir("j1"))
    F.run(chat, "delete j1 live ../x nope -y")
    assert not os.path.exists(F._dir("j1")) and os.path.isfile(j["log"])
    assert os.path.isdir(F._dir("live"))                          # running: refused
