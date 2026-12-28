"""Check factory counts across elaboration and native design imports."""

import sys
from pathlib import Path

DESIGN = Path(__file__).with_name("factory_in_declaration_test.py")
sys.path.insert(0, str(DESIGN.resolve().parents[3]))

import PY_TO_LOGIC
import pypeline_sim


def test_declaration_factories_run_once_per_import():
    expected = ["rst", "answer", "queue", "adder"]
    sub_expected = ["imported_wire", "offset", "payload"]
    elaborated = PY_TO_LOGIC.PARSE_FILE(str(DESIGN)).top_level_module_globals
    assert elaborated["factory_calls"] == expected, elaborated["factory_calls"]
    sub_calls = elaborated["sub"].factory_calls
    assert sorted(sub_calls) == sub_expected, sub_calls

    # Give native simulation a fresh import of the local sub-design too.
    sys.modules.pop(elaborated["sub"].__name__)
    native = pypeline_sim.import_design(str(DESIGN))
    assert native.factory_calls == expected, native.factory_calls
    assert sorted(native.sub.factory_calls) == sub_expected, native.sub.factory_calls


def test_postponed_declaration_factories_run_once_per_import():
    design = str(DESIGN.with_name("postponed_signature_annotations_test.py"))
    # The direct calls (7 and 100), and the two declarations
    expected = ["add 7", "add 9", "count 100", "count 90"]
    elaborated = PY_TO_LOGIC.PARSE_FILE(design).top_level_module_globals
    assert sorted(elaborated["factory_calls"]) == expected, elaborated["factory_calls"]
    native = pypeline_sim.import_design(design)
    assert sorted(native.factory_calls) == expected, native.factory_calls


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
