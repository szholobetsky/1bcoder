"""def_span: where one definition starts and ends in any language, without a
parser — the ground of /replace_def and /add_def."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import def_span  # noqa: E402
from def_span import SpanError  # noqa: E402


def _span(src, name, ext):
    lines = src.splitlines()
    h, e = def_span.find(lines, name, ext)
    return lines[h].strip(), lines[e].strip()


@pytest.mark.parametrize("ext,src,name,first,last", [
    (".py", "class A:\n    def f(self):\n        x = {1: 2}\n        return x\n\n    def g(self):\n        pass\n",
     "f", "def f(self):", "return x"),
    (".py", "def f(a,\n      b):\n    return a\n\nend = 5\n", "f", "def f(a,", "return a"),
    (".java", "class A {\n    @Override\n    public int size(List<String> a) {\n        if (a == null) { return 0; }\n"
              "        return a.size(); // }\n    }\n\n    void g() {}\n}\n",
     "size", "public int size(List<String> a) {", "}"),
    (".go", "func (s *Server) Handle(w http.ResponseWriter) {\n\tw.Write(\"}\")\n}\n\nfunc other() {}\n",
     "Handle", "func (s *Server) Handle(w http.ResponseWriter) {", "}"),
    (".rs", "pub fn parse<'a>(s: &'a str) -> Vec<&'a str> {\n    s.split(' ').collect()\n}\n", "parse",
     "pub fn parse<'a>(s: &'a str) -> Vec<&'a str> {", "}"),
    (".kt", "class C {\n    override fun area(): Double {\n        return 1.0\n    }\n}\n", "area",
     "override fun area(): Double {", "}"),
    (".js", "export const sum = (a, b) => {\n  return a + b;\n};\nconst x = 1;\n", "sum",
     "export const sum = (a, b) => {", "};"),
    (".c", "int main(void)\n{\n    printf(\"{\\n\");\n    return 0;\n}\n", "main", "int main(void)", "}"),
    (".cpp", "std::vector<int> Foo::bar(int x) {\n  return {};\n}\n", "bar", "std::vector<int> Foo::bar(int x) {", "}"),
    (".rb", "class A\n  def f(x)\n    if x\n      1\n    end\n  end\n\n  def g; end\nend\n", "f", "def f(x)", "end"),
    (".lua", "local function f(x)\n  for i = 1, x do\n    print(i)\n  end\nend\nreturn f\n", "f",
     "local function f(x)", "end"),
    (".pas", "procedure TForm1.Click(Sender: TObject);\nvar\n  i: Integer;\nbegin\n  i := 1;\nend;\n\n"
             "procedure Other;\nbegin\nend;\n", "Click", "procedure TForm1.Click(Sender: TObject);", "end;"),
    (".bas", "Public Sub Hello()\n    MsgBox \"Hi (\"\nEnd Sub\n\nSub Other()\nEnd Sub\n", "Hello",
     "Public Sub Hello()", "End Sub"),
    (".sql", "CREATE OR REPLACE FUNCTION app.total(a int)\nRETURNS int AS $$\nBEGIN\n  RETURN a;\nEND;\n$$ LANGUAGE plpgsql;\n",
     "total", "CREATE OR REPLACE FUNCTION app.total(a int)", "END;"),
    (".html", "<body>\n<div id=\"menu\">\n  <div>a</div>\n  <br/>\n</div>\n<div id=\"x\"></div>\n</body>\n", "menu",
     "<div id=\"menu\">", "</div>"),
    (".lisp", "(defun sq (x)\n  (* x x))\n\n(defun cube (x) (* x x x))\n", "sq", "(defun sq (x)", "(* x x))"),
])
def test_span_in_many_languages(ext, src, name, first, last):
    assert _span(src, name, ext) == (first, last)


def test_comments_are_not_definitions():
    lines = ["# the function foo does it", "def foo():", "    pass"]
    assert def_span.definitions(lines, ".py") == [(1, "foo")]


def test_calls_are_not_definitions():
    for line in ["    return foo(x)", "    if (ready(x)) {", "x = compute(1)", "    new Foo(1);",
                 "    self.assertEqual(a, b)", "} else if (a) {"]:
        assert def_span.def_name(line, ".java") is None, line


def test_replace_reindents_and_keeps_the_rest():
    src = "class A:\n    def f(self):\n        return 1\n\n    def g(self):\n        return 2\n"
    out, s, e, name = def_span.replace_def(src, "def f(self):\n    return 10\n", "a.py")
    assert out == "class A:\n    def f(self):\n        return 10\n\n    def g(self):\n        return 2\n"
    assert (s, e, name) == (1, 2, "f")


def test_replace_keeps_crlf_and_decorators_the_model_left_out():
    src = "@app.route('/')\r\ndef home():\r\n    return 'a'\r\n"
    out, *_ = def_span.replace_def(src, "def home():\n    return 'b'\n", "app.py")
    assert out == "@app.route('/')\r\ndef home():\r\n    return 'b'\r\n"


def test_replace_with_decorator_replaces_the_old_one():
    src = "class A {\n    @Old\n    void f() {\n    }\n}\n"
    out, *_ = def_span.replace_def(src, "@New\nvoid f() {\n    run();\n}", "A.java")
    assert out == "class A {\n    @New\n    void f() {\n        run();\n    }\n}\n"


def test_replace_refuses_a_cut_definition():
    src = "int f() {\n  if (a) {\n    return 1;\n  }\n  return 0;\n}\n"
    with pytest.raises(SpanError, match="brackets do not match"):
        def_span.replace_def(src, "int f() {\n  if (a) {\n    return 2;\n}", "f.c")


def test_replace_unknown_name_lists_the_definitions():
    with pytest.raises(SpanError, match=r"no definition named 'h'.*f \(1\), g \(4\)"):
        def_span.replace_def("def f():\n    pass\n\ndef g():\n    pass\n", "def h():\n    pass", "m.py")


def test_replace_ambiguous_asks_for_the_line_then_takes_it():
    src = "class A:\n    def f(self):\n        return 1\nclass B:\n    def f(self):\n        return 2\n"
    with pytest.raises(SpanError, match="defined 2 times.*line 2.*line 5"):
        def_span.replace_def(src, "def f(self):\n    return 3", "m.py")
    out, s, *_ = def_span.replace_def(src, "def f(self):\n    return 3", "m.py", target="5")
    assert s == 4 and out.endswith("    def f(self):\n        return 3\n") and "return 1" in out


def test_replace_by_name_when_the_model_renamed_it():
    out, *_ = def_span.replace_def("def old():\n    pass\n", "def new():\n    return 1", "m.py", target="old")
    assert out == "def new():\n    return 1\n"


def test_add_after_a_definition_at_its_indent():
    src = "public class A {\n    void f() {\n    }\n}\n"
    out, at, name = def_span.add_def(src, "void g() {\n    run();\n}", "A.java", after="f")
    assert out == "public class A {\n    void f() {\n    }\n\n    void g() {\n        run();\n    }\n}\n"
    assert name == "g"


def test_add_at_the_end_only_when_the_file_does_not_end_in_a_block():
    out, *_ = def_span.add_def("def f():\n    pass\n", "def g():\n    pass", "m.py")
    assert out == "def f():\n    pass\n\ndef g():\n    pass\n"
    with pytest.raises(SpanError, match="name the definition"):
        def_span.add_def("class A {\n}\n", "void g() {\n}", "A.java")


def test_add_refuses_a_name_that_exists():
    with pytest.raises(SpanError, match="already in the file.*replace_def"):
        def_span.add_def("def f():\n    pass\n", "def f():\n    return 1", "m.py")


def test_add_refuses_unbalanced_code():
    with pytest.raises(SpanError, match="brackets"):
        def_span.add_def("x = 1\n", "def g():\n    return foo(1\n", "m.py")


def test_markup_tags_are_balanced_too():
    src = "<ul id=\"m\">\n  <li>a</li>\n</ul>\n"
    with pytest.raises(SpanError, match="<li>"):
        def_span.replace_def(src, "<ul id=\"m\">\n  <li>a\n</ul>", "p.html")


def test_a_body_that_lost_its_indent_is_the_paragraph():
    src = ("def divide(a, b):\nif b == 0:\n        return a / b\n    else:\n        return None\n\n"
           "if __name__ == \"__main__\":\n    print(divide(10, 2))\n")
    out, s, e, _ = def_span.replace_def(src, "def divide(a, b):\n    if b == 0:\n        return None\n"
                                              "    return a / b\n", "calc.py")
    assert (s, e) == (0, 4)
    assert out.startswith("def divide(a, b):\n    if b == 0:\n        return None\n    return a / b\n\nif __name__")


def test_add_refuses_a_block_that_repeats_an_existing_one():
    with pytest.raises(SpanError, match="'divide' already in the file"):
        def_span.add_def("def divide(a, b):\n    return a / b\n",
                         "def add(a, b):\n    return a + b\n\ndef divide(a, b):\n    return 0\n", "m.py")


CALC = "def divide(a, b):\n    return a / b\n\nif __name__ == \"__main__\":\n    print(divide(10, 2))\n"


def test_replace_drops_the_file_around_the_function():
    block = ("def divide(a, b):\n    if b == 0:\n        return None\n    return a / b\n\n"
             "if __name__ == \"__main__\":\n    print(divide(10, 2))\n")
    out, *_ = def_span.replace_def(CALC, block, "calc.py")
    assert out.count("__main__") == 1 and "return None" in out


def test_replace_refuses_new_code_outside_the_function():
    block = "import math\n\ndef divide(a, b):\n    return math.nan\n"
    with pytest.raises(SpanError, match="'import math'.*save_code"):
        def_span.replace_def(CALC, block, "calc.py")


def test_add_takes_several_functions_and_drops_the_main_block_the_file_has():
    block = ("def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n\n"
             "if __name__ == \"__main__\":\n    print(divide(10, 2))\n")
    out, *_ = def_span.add_def(CALC, block, "calc.py", after="divide")
    assert out.count("__main__") == 1 and "def add" in out and "def sub" in out
    assert out.index("def sub") < out.index("__main__")


def test_add_without_a_name_goes_after_the_last_function():
    out, *_ = def_span.add_def(CALC, "def add(a, b):\n    return a + b\n", "calc.py")
    assert out.index("def add") < out.index("__main__")
    java = "class A {\n    int f() {\n        return 1;\n    }\n}\n"
    out, *_ = def_span.add_def(java, "int g() {\n    return 2;\n}", "A.java")
    assert out == "class A {\n    int f() {\n        return 1;\n    }\n\n    int g() {\n        return 2;\n    }\n}\n"


def test_add_to_a_new_file_writes_the_whole_block():
    block = "import calc\n\ndef main():\n    print(calc.sub(25, 24))\n\nif __name__ == \"__main__\":\n    main()\n"
    out, at, name = def_span.add_def("", block, "expr.py")
    assert out == block and at == 0
