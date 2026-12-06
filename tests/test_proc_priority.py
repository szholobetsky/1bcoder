"""A project's proc (.1bcoder/proc) wins over the global one (~/.1bcoder/proc), as
agents and scripts do — also when an agent runs it as a gate (_run_proc)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import chat  # noqa: E402


def test_local_proc_wins(tmp_path, monkeypatch):
    local, glob = tmp_path / "local", tmp_path / "global"
    for d, word in ((local, "local"), (glob, "global")):
        d.mkdir()
        (d / "who.py").write_text(f"print('{word}')\n", encoding="utf-8")
    monkeypatch.setattr(chat, "LOCAL_PROC_DIR", str(local))
    monkeypatch.setattr(chat, "PROC_DIR", str(glob))
    c = object.__new__(chat.CoderCLI)
    c.messages, c.num_ctx, c._current_task, c._in_agent, c._agent_msgs = [], 8192, "", False, []
    assert c._run_proc("who", auto=True, input_text="x").strip() == "local"
    (local / "who.py").unlink()
    assert c._run_proc("who", auto=True, input_text="x").strip() == "global"
