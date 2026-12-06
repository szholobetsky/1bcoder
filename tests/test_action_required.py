"""action-required: a reply with code and no ACTION gets the one command that
applies it, with the file — never a placeholder or a tool the agent lacks."""
import json
import os
import subprocess
import sys

import pytest

GATE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "_bcoder_data", "proc", "action-required.py")
CALC = "def divide(a, b):\n    return a / b\n\nif __name__ == \"__main__\":\n    print(divide(10, 2))\n"
CODEX = "read,replace_def,add_def,save_code,mkdir"


def gate(reply, tmp_path, tools=CODEX, task="fix the ZeroDivisionError in calc.py", ctx=None):
    env = dict(os.environ, BCODER_AGENT_TOOLS=tools, BCODER_TASK=task, BCODER_WORKDIR=str(tmp_path), PYTHONIOENCODING="utf-8",
               PYTHONPATH=os.path.dirname(GATE) + "/../..")
    if ctx is not None:
        f = tmp_path / "agent_ctx.json"
        f.write_text(json.dumps(ctx), encoding="utf-8")
        env["BCODER_AGENT_CTX_FILE"] = str(f)
    p = subprocess.run([sys.executable, GATE], input=reply, capture_output=True, text=True,
                       env=env, cwd=str(tmp_path), encoding="utf-8")
    return p.stdout


@pytest.fixture
def calc(tmp_path):
    (tmp_path / "calc.py").write_text(CALC, encoding="utf-8")
    return tmp_path


def test_code_for_an_existing_function_gets_replace_def(calc):
    out = gate("```python\ndef divide(a, b):\n    if b == 0:\n        return None\n    return a / b\n```", calc)
    assert "add this line under the code block: ACTION: /replace_def calc.py" in out
    assert "/tree" not in out


def test_code_for_new_functions_gets_add_def(calc):
    out = gate("```python\ndef add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n```", calc,
               task="add the other arithmetic functions to calc.py")
    assert "ACTION: /add_def calc.py" in out


def test_a_new_file_gets_save_code(calc):
    out = gate("```python\nfrom calc import divide\nprint(divide(1, 2))\n```", calc,
               task="create expr.py that imports calc")
    assert "ACTION: /save_code expr.py" in out


def test_no_code_shows_a_real_tool_of_the_agent(calc):
    out = gate("I will look at the file first.", calc)
    assert "use a line like ACTION: /read calc.py" in out
    out = gate("Let me think.", calc, tools="search_code,grep", task="where is auth")
    assert "ACTION: /search_code" in out and "/tree" not in out


def test_an_action_or_done_passes(calc):
    assert gate("```python\ndef f():\n    pass\n```\nACTION: /replace_def calc.py", calc) == ""
    assert gate("task is done", calc) == ""


TASK = "fix the ZeroDivisionError in calc.py"


def test_done_does_not_excuse_code_not_applied(calc):
    out = gate("```python\ndef add(a, b):\n    return a + b\n```\nThe functions are added. task is done.", calc,
               task="add the other arithmetic functions to calc.py")
    assert "'task is done' but the code is not in the file yet" in out and "ACTION: /add_def calc.py" in out


def test_done_with_a_summary_of_applied_code_passes(calc):
    assert gate("Fixed:\n```python\ndef divide(a, b):\n    return a / b\n```\ntask is done.", calc) == ""


def test_done_without_any_command_in_the_task_fails(calc):
    ctx = [{"role": "system", "content": "sys"}, {"role": "user", "content": TASK},
           {"role": "assistant", "content": "The fix is to return None. task is done."}]
    out = gate("The fix is to return None. task is done.", calc, ctx=ctx)
    assert "no command ran in this task" in out
    assert "ACTION: /replace_def calc.py" in out


def test_done_after_a_command_passes(calc):
    ctx = [{"role": "user", "content": TASK}, {"role": "assistant", "content": "ACTION: /replace_def calc.py"},
           {"role": "user", "content": "[tool result: /replace_def calc.py]\n[replace_def] divide replaced"}]
    assert gate("task is done", calc, ctx=ctx) == ""


def test_a_read_only_agent_may_answer_without_commands(calc):
    ctx = [{"role": "user", "content": TASK}]
    assert gate("It divides. task is done.", calc, tools="read,grep", ctx=ctx) == ""


def test_idle_done_for_a_new_file_points_to_save_code(calc):
    task = "create expr.py that imports calc"
    ctx = [{"role": "user", "content": task}]
    out = gate("task is done", calc, task=task, ctx=ctx)
    assert "ACTION: /save_code expr.py" in out
