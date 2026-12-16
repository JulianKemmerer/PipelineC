"""The live-function parser preserves literals, indentation and source lines."""

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import pypeline


def check_source(indent, text):
    source = f'{indent}@decorator\n{indent}def f():\n{indent}    return """{text}"""\n'
    tree = pypeline._parse_func_source(source)
    (fn,) = tree.body
    assert isinstance(fn, ast.FunctionDef)
    assert fn.decorator_list[0].lineno == 1
    assert fn.lineno == 2 and fn.col_offset == len(indent)
    literal = fn.body[0].value
    assert literal.lineno == 3 and literal.end_lineno == 5
    assert literal.value == text
    assert ast.get_source_segment(source, literal) == f'"""{text}"""'


def test_func_source():
    for indent in ("", "    ", "\t"):
        check_source(indent, "first\nleft\nlast")
        check_source(indent, f"first\n{indent}  middle\n{indent}last")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
