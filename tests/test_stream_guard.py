"""Runaway replies: /param token_timeout (a gap between tokens) and /param loopcheck (a reply repeating itself)."""
import importlib.util
import os
import time

_P = os.path.join(os.path.dirname(__file__), "..", "chat.py")
_spec = importlib.util.spec_from_file_location("_chat_guard", _P)
C = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(C)


def test_loop_cut_finds_a_short_unit_and_cuts_after_its_first_time():
    text = "Let me start. " + "begin" * 500
    assert C._loop_cut(text, 2000) == len("Let me start. begin")


def test_loop_cut_finds_a_block_of_lines_with_growing_numbers():
    block = ("ACTION: /keep_status J\nACTION: /drain J\nACTION: /grep -i \"{w}\" log.txt\n"
             "ACTION: /readln log.txt {a}-{b}\n")
    words = ["error", "exit code", "aborted"]
    text, a = "I will look.\n", 1
    for k in range(60):
        text += block.format(w=words[k % 3], a=a, b=a + 9)
        a += 10
    cut = C._loop_cut(text, 2000)
    assert cut is not None and text[:cut].startswith("I will look.")
    assert text[:cut].count("ACTION:") <= 3 * 4          # one period: three blocks of four


def test_loop_cut_leaves_ordinary_text_alone():
    readme = os.path.join(os.path.dirname(__file__), "..", "README.md")
    assert C._loop_cut(open(readme, encoding="utf-8").read()[:30000], 2000) is None
    # a sentence template with only its numbers changing IS a loop (digits count as one)
    tmpl = " ".join(f"Sentence number {i} says something new about item {i * 7}." for i in range(400))
    assert C._loop_cut(tmpl, 2000) is not None
    assert C._loop_cut(open(_P, encoding="utf-8").read()[:30000], 2000) is None
    assert C._loop_cut("short" * 10, 2000) is None                          # under the limit
    assert C._loop_cut("x" * 5000, 0) is None                               # off


class _Resp:
    """A response whose lines come with the given pauses."""
    def __init__(self, pauses):
        self.pauses, self.closed = pauses, False

    def iter_lines(self):
        for i, p in enumerate(self.pauses):
            time.sleep(p)
            if self.closed:
                return
            yield f"line {i}".encode()

    def close(self):
        self.closed = True


def test_guarded_lines_stops_on_a_gap_after_the_first_line():
    st = {"stopped": ""}
    got = list(C._guarded_lines(_Resp([0.3, 0.01, 0.01, 1.0, 0.01]), 0.3, st))
    assert got == [b"line 0", b"line 1", b"line 2"] and st["stopped"] == "gap"


def test_guarded_lines_waits_for_the_first_line_as_long_as_it_takes():
    st = {"stopped": ""}
    got = list(C._guarded_lines(_Resp([0.5, 0.01]), 0.2, st))   # the first pause is longer than the gap
    assert got == [b"line 0", b"line 1"] and st["stopped"] == ""


def test_guarded_lines_off_is_plain_iter_lines():
    st = {"stopped": ""}
    assert list(C._guarded_lines(_Resp([0.01, 0.2]), 0, st)) == [b"line 0", b"line 1"]


def test_the_new_params_are_never_sent_to_the_model():
    assert {"token_timeout", "loopcheck"} <= C.CoderCLI._LOCAL_PARAMS
