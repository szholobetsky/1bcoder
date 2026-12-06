"""file: <plan> — the agent's plan iterator: === lines win; otherwise one step per '## N.' heading
(what /plan writes), the other sections are the plan context."""
import chat

PLAN = """# Plan: add a rule
### Why
Keywords must be upper case.
### Files
- src/rules/CP01.py — the rule
## 1. Read the plugin entry point
Open src/plugin.py, see how rules register.
```python
## 9. not a step — inside a code block
```
## 2) Write the rule
in src/rules/CP02.py
### Check
pytest tests/rules
"""


def _plan(tmp_path, text):
    (tmp_path / "plan.txt").write_text(text, encoding="utf-8")
    return chat._parse_file_arg(str(tmp_path / "plan.txt"))


def test_steps_by_numbered_headings_the_rest_is_context(tmp_path):
    steps, ctx = _plan(tmp_path, PLAN)
    assert len(steps) == 2
    assert steps[0].startswith("## 1. Read the plugin entry point") and "## 9. not a step" in steps[0]
    assert steps[1] == "## 2) Write the rule\nin src/rules/CP02.py"
    assert "### Why" in ctx and "src/rules/CP01.py" in ctx and "pytest tests/rules" in ctx
    assert "Write the rule" not in ctx


def test_equals_lines_win_over_headings(tmp_path):
    steps, _ = _plan(tmp_path, "## 1. a\n## 2. b\n===\n## 3. c\n")
    assert steps == ["## 1. a\n## 2. b", "## 3. c"]


def test_a_plain_numbered_list_from_a_weaker_model_still_gives_steps(tmp_path):
    steps, ctx = _plan(tmp_path, "# Plan: x\nFiles: a.py\n1. read a.py\n   look at f()\n2. fix f\n### Summary\nsmall\n")
    assert steps == ["1. read a.py\n   look at f()", "2. fix f"]
    assert "Files: a.py" in ctx and "small" in ctx


def test_headings_win_over_plain_numbered_lines(tmp_path):
    steps, _ = _plan(tmp_path, "## 1. a\n1. sub-point\n2. sub-point\n## 2. b\n")
    assert steps == ["## 1. a\n1. sub-point\n2. sub-point", "## 2. b"]


def test_no_markers_is_one_step(tmp_path, capsys):
    steps, ctx = _plan(tmp_path, "read a.py\nfix f\n")
    assert steps == ["read a.py\nfix f"] and ctx == ""
    assert "## 1." in capsys.readouterr().out


def test_step_n_headings_are_steps(tmp_path):
    steps, ctx = _plan(tmp_path, "# Plan\n## Why\nx\n## Step 1\n- grep it\n## Step 2: Read it\n- read\n## Summary\ns\n")
    assert [s.splitlines()[0] for s in steps] == ["## Step 1", "## Step 2: Read it"]
    assert "## Why" in ctx and "## Summary" in ctx
    steps, _ = _plan(tmp_path, "## Step 1\n- grep it\n## Step 2\n- read it\n")
    assert len(steps) == 2                                   # no names: not taken for one step twice


def test_a_step_written_twice_runs_once(tmp_path):
    steps, _ = _plan(tmp_path, "## Steps\n### 1. Create the UI\n- a\n### 2. Reset\n- r\n"
                               "## Implementation Plan\n### 1. Create the  UI\n- a, said otherwise\n### 2. Reset\n- r\n")
    assert [s.splitlines()[0] for s in steps] == ["### 1. Create the UI", "### 2. Reset"]
