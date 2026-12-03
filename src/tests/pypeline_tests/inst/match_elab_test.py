"""Check match lowering and its diagnostics at the hardware graph boundary."""

import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from textwrap import dedent, indent

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))

import PY_TO_LOGIC as py
import SYN


PRELUDE = """from pypeline import MAIN, enum, struct, NamedTuple, uint1_t, uint8_t
@enum
class S:
    A = 0
    B = 1
    C = 2

@enum
class T:
    OTHER = 0

@struct
class Sample(NamedTuple):
    state: S
"""


def function(name, body, args="s: S, a: uint1_t, b: uint1_t"):
    return (
        f"\n@MAIN\ndef {name}({args}) -> uint8_t:\n    result: uint8_t = 0\n"
        + indent(dedent(body).strip(), "    ")
        + "\n    return result\n"
    )


def instances(logic):
    return Counter(
        (name.partition("[")[0], callee)
        for name, callee in logic.submodule_instances.items()
    )


def test_match_hardware():
    # Both names assign the same local so the mux stems can be compared too.
    cases = """
        match s:
            case S.A if a & b:
                result = 1
            case S.A | S.B:
                result = 2
            case S.C:
                result = 3
    """
    chain = """
        if s == S.A and (a & b):
            result = 1
        elif s == S.A or s == S.B:
            result = 2
        else:
            result = 3
    """
    source = PRELUDE + function("matched", cases) + function("chained", chain)
    # Changing the final pattern to a wildcard keeps the hand-written fallback.
    source += function("wildcard", cases.replace("case S.C:", "case _:"))
    source += function("guarded_last", cases.replace("case S.C:", "case S.C if a:"))
    source += function("neq_guard", cases.replace("if a & b:", "if a != b:"))
    source += function("or_condition", chain.replace("and (a & b)", "or (a | b)"))
    partial = """
        match s:
            case S.A:
                result = 1
            case S.B:
                result = 2
    """
    source += function("missing", partial)
    source += function("folded", partial.replace("match s:", "match S.B:"))
    source += function(
        "field",
        partial.replace("match s:", "match sample.state:"),
        args="sample: Sample",
    )
    source += function(
        "guarded_first",
        """
        match s:
            case S.A if a:
                result = 1
            case S.B:
                result = 2
            case S.C:
                result = 3
    """,
    )
    # Equal integer encodings are valid cases but cannot establish coverage
    # of an enum. Preserve the final comparison in both forms.
    source += function("mixed_literal", cases.replace("S.A | S.B", "0 | S.B"))
    source += function("mixed_member", cases.replace("S.A | S.B", "T.OTHER | S.B"))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, "matched_design.py")
        path.write_text(source)
        SYN.SYN_OUTPUT_DIRECTORY = tmp
        funcs = py.PARSE_FILE(str(path)).FuncLogicLookupTable

    for name, count in [
        ("matched", 3),
        ("missing", 2),
        ("guarded_first", 3),
        ("guarded_last", 4),
        ("mixed_literal", 4),
        ("mixed_member", 4),
    ]:
        actual = sum(
            n.startswith("BIN_OP_EQ[") for n in funcs[name].submodule_instances
        )
        assert actual == count, (name, actual, count)
    assert instances(funcs["matched"]) == instances(funcs["chained"])
    assert instances(funcs["wildcard"]) == instances(funcs["chained"])
    assert not funcs["folded"].submodule_instances
    reads = [
        n for n in funcs["field"].submodule_instances if n.startswith("CONST_REF_RD")
    ]
    assert len(reads) == 1 and "_DUPLICATE_" not in reads[0], reads


def test_rejected_patterns():
    patterns = {
        "IDLE": "MatchAs",
        "S.A as member": "MatchAs",
        "None": "MatchSingleton",
        "True": "MatchSingleton",
        "False": "MatchSingleton",
        "[value]": "MatchSequence",
        "[*values]": "MatchSequence",
        '{"x": value}': "MatchMapping",
        "Sample()": "MatchClass",
        "S.A | None": "MatchSingleton",
    }
    with tempfile.TemporaryDirectory() as tmp:
        SYN.SYN_OUTPUT_DIRECTORY = tmp
        for i, (pattern, form) in enumerate(patterns.items()):
            source = PRELUDE + function(
                "top", f"match s:\n    case {pattern}:\n        result = 1"
            )
            path = Path(tmp, f"rejected_{i}.py")
            path.write_text(source)
            line = next(n for n, s in enumerate(source.splitlines(), 1) if "case " in s)
            try:
                py.PARSE_FILE(str(path))
            except py.ElaborationError as err:
                message = str(err)
                for part in (
                    form,
                    "func 'top'",
                    f"{path}:{line}",
                    "values joined by |",
                ):
                    assert part in message, message
                if pattern == "IDLE":
                    assert "case state_t.IDLE:" in message, message
            else:
                raise AssertionError(f"accepted {pattern}")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
