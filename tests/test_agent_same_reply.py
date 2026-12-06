"""The same reply as the last turn, word for word, ends the agent like an empty reply
(granite4.1:3b wrote "/save_code calc.py ... task is done" 20 turns running, exp15.3)."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_action_line import _run, cli  # noqa: F401,E402


def test_a_repeated_reply_stops_the_agent(cli, monkeypatch):
    same = "```python\ndef f():\n    return 1\n```\nACTION: /save_code calc.py\ntask is done."
    _run(cli, monkeypatch, [same, same, same, same])
    assert cli.ran == ["/save_code calc.py"]


def test_a_different_reply_goes_on(cli, monkeypatch):
    _run(cli, monkeypatch, ["ACTION: /read a.py", "ACTION: /read b.py", "task is done."])
    assert cli.ran == ["/read a.py", "/read b.py"]
