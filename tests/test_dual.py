"""/dual: large inputs are condensed for the question, one by one, before it is asked;
the stored messages are never touched."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402

BIG = "[file: folder1/my_file1.txt]\n" + "function_1 calls function_2\n" * 200
BIG2 = "[file: folder1/my_file2.txt]\n" + "CONSTANT_1 is used here\n" * 200


@pytest.fixture
def cli():
    c = object.__new__(chat.CoderCLI)
    c.messages, c._watched, c._agent_watch = [], [], None
    c._ctx_window = {"enabled": False, "first": 0, "last": 0, "mid_algo": None, "mid_limit": 0}
    c.sent, c.replies = [], []

    def stream(messages, hint=""):
        c.sent.append([dict(m) for m in messages])
        return c.replies.pop(0)
    c._stream_chat = stream
    return c


def talk(c, *texts):
    c.messages = [{"role": "user", "content": t} for t in texts]


def test_off_sends_everything_in_one_request(cli):
    talk(cli, BIG, "what is it?")
    cli.replies = ["answer"]
    assert cli._ask_model() == "answer"
    assert cli.sent == [cli.messages]


def test_each_large_input_is_condensed_alone_then_the_question(cli):
    cli._cmd_dual("/dual on")
    talk(cli, BIG, "short note", BIG2, "what is it?")
    before = [dict(m) for m in cli.messages]
    cli.replies = ["- function_1", "<think>hm</think>- CONSTANT_1", "answer"]
    assert cli._ask_model() == "answer"
    first, second, last = cli.sent
    assert len(first) == len(second) == 1
    assert first[0]["content"].startswith(BIG) and BIG2 not in first[0]["content"]
    assert "Task: what is it?" in first[0]["content"]
    assert last[0]["content"].startswith("[file: folder1/my_file1.txt]") and last[0]["content"].endswith("- function_1")
    assert last[1]["content"] == "short note" and "hm" not in last[2]["content"]
    assert last[3]["content"] == "what is it?"
    assert cli.messages == before                       # the context keeps the whole texts


def test_an_input_is_condensed_once_and_off_returns_the_whole(cli):
    cli._cmd_dual("/dual on")
    talk(cli, BIG, "first?")
    cli.replies = ["- function_1", "a", "b", "c"]
    cli._ask_model()
    cli.messages += [{"role": "assistant", "content": "a" * 5000}, {"role": "user", "content": "second?"}]
    cli._ask_model()
    assert len(cli.sent) == 3 and cli.sent[2][2]["content"] == "a" * 5000     # replies as they are
    cli._cmd_dual("/dual off")
    cli._ask_model()
    assert cli.sent[3] == cli.messages


def test_on_again_takes_new_main_points(cli):
    cli._cmd_dual("/dual on")
    talk(cli, BIG, "first?")
    cli.replies = ["- old", "a", "- new", "b"]
    cli._ask_model()
    cli._cmd_dual("/dual on")
    cli._ask_model()
    assert cli.sent[3][0]["content"].endswith("- new")


def test_ctrl_c_while_condensing_asks_nothing_more(cli):
    cli._cmd_dual("/dual on")
    talk(cli, BIG, BIG2, "q?")
    cli.replies = [None]
    assert cli._ask_model() is None and len(cli.sent) == 1


@pytest.mark.parametrize("reply", ["", "x" * 9000])
def test_no_points_or_longer_than_the_input_sends_it_whole(cli, reply):
    cli._cmd_dual("/dual on")
    talk(cli, BIG, "q?")
    cli.replies = [reply, "answer"]
    cli._ask_model()
    assert cli.sent[1][0]["content"] == BIG


def test_status_and_wrong_word(cli, capsys):
    cli._cmd_dual("/dual")
    assert "[dual] off" in capsys.readouterr().out
    cli._cmd_dual("/dual maybe")
    assert "usage: /dual on | off" in capsys.readouterr().out and cli._dual is None
    cli._cmd_dual("/dual on")
    talk(cli, BIG, "q?")
    cli.replies = ["- p", "a"]
    cli._ask_model()
    capsys.readouterr()
    cli._cmd_dual("/dual")
    assert "1 input(s) condensed" in capsys.readouterr().out
