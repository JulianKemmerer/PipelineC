# pyright: reportInvalidTypeForm=none
import ast
import functools
import inspect
import math
import re
import os
import sys
import typing
from types import ModuleType

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)
sys.path.insert(
    0,
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..",
        "..",
        "..",
        "..",
        "include",
        "pypeline",
    ),
)

import PY_TO_LOGIC as P
import pypeline as PL

# Regression tests for readable, hierarchical canonical names of factory-
# closure functions (replacing opaque SHA-256 hashes for callable-valued
# closure params) -- see docs/PY_TO_LOGIC_DESIGN.md "Canonical function name
# format". These are pure-unit tests against _canonical_func_name /
# _callable_canonical_name / _collapse_overflow_name directly, since the bug
# being guarded against is silent/semantic (an uninformative-but-otherwise-
# valid name), not a syntax/toolchain rejection.


def round_a(x):
    return x + 1


def round_b(x):
    return x * 2 + 3


def make_quarter_round(a, b, c, d):
    def quarter_round(s):
        return s + a + b + c + d

    return quarter_round


def make_wrapper(func):
    def func_stream(x):
        return func(x)

    return func_stream


def make_negative_offset(amount):
    def offset_adder(s):
        return s + amount

    return offset_adder


def make_dot(coeffs):
    n = len(coeffs)

    def dot(arr):
        acc = 0
        for j in range(n):
            acc = acc + arr[j] * coeffs[j]
        return acc

    return dot


_module_level_lambda = lambda x: x + 1  # noqa: E731


MODULE_GLOBALS = {
    "round_a": round_a,
    "round_b": round_b,
    "make_quarter_round": make_quarter_round,
    "make_wrapper": make_wrapper,
    "make_negative_offset": make_negative_offset,
    "make_dot": make_dot,
}


def _readable_key(name):
    return re.sub(r"_s[0-9a-f]{12}$", "", name)


def _closure_ns(fn):
    ns = {}
    if fn.__code__.co_freevars and fn.__closure__:
        for var, cell in zip(fn.__code__.co_freevars, fn.__closure__):
            ns[var] = cell.cell_contents
    return ns


def test_nested_factory_instances_get_distinct_readable_names():
    # The chacha20.py shape: two instantiations of the same inner factory,
    # closed over by nothing else -- must be distinct AND readable (not a
    # bare hash), matching quarter_round.py's now-removed manual __name__
    # override.
    qr1 = make_quarter_round(0, 4, 8, 12)
    qr2 = make_quarter_round(1, 5, 9, 13)
    name1 = P._canonical_func_name(qr1, _closure_ns(qr1), MODULE_GLOBALS)
    name2 = P._canonical_func_name(qr2, _closure_ns(qr2), MODULE_GLOBALS)
    assert _readable_key(name1) == "quarter_round_a_0_b_4_c_8_d_12", name1
    assert _readable_key(name2) == "quarter_round_a_1_b_5_c_9_d_13", name2
    assert name1 != name2
    print("test_nested_factory_instances_get_distinct_readable_names PASS")


def test_top_level_callable_closure_param_is_readable():
    # func_stream(func=round_a)-shaped case: the closed-over callable is a
    # plain top-level function -- its own name must appear, not a hash.
    fw_a = make_wrapper(round_a)
    fw_b = make_wrapper(round_b)
    name_a = P._canonical_func_name(fw_a, _closure_ns(fw_a), MODULE_GLOBALS)
    name_b = P._canonical_func_name(fw_b, _closure_ns(fw_b), MODULE_GLOBALS)
    assert "round_a" in name_a, name_a
    assert "round_b" in name_b, name_b
    assert name_a != name_b
    assert "_" + P._callable_hash(round_a) not in name_a  # no hash-only fallback
    print("test_top_level_callable_closure_param_is_readable PASS")


def test_nested_callable_closure_param_recurses_and_stays_unique():
    # func_stream(func=<quarter_round instance>)-shaped case (the actual
    # wireguard-fpga stream_auto_pipeline shape): the closed-over callable is
    # ITSELF a differently-parameterized factory closure -- two different
    # instances must still be distinguishable through the outer name.
    qr1 = make_quarter_round(0, 4, 8, 12)
    qr2 = make_quarter_round(1, 5, 9, 13)
    fw1 = make_wrapper(qr1)
    fw2 = make_wrapper(qr2)
    name1 = P._canonical_func_name(fw1, _closure_ns(fw1), MODULE_GLOBALS)
    name2 = P._canonical_func_name(fw2, _closure_ns(fw2), MODULE_GLOBALS)
    assert "quarter_round_a_0_b_4_c_8_d_12" in name1, name1
    assert "quarter_round_a_1_b_5_c_9_d_13" in name2, name2
    assert name1 != name2
    print("test_nested_callable_closure_param_recurses_and_stays_unique PASS")


def make_shared_typed_helper(T):
    def shared_typed_helper(x: T) -> T:
        return x

    return shared_typed_helper


def test_function_type_params_are_not_mistaken_for_hardware_annotations():
    T = typing.TypeVar("T")

    def generic_identity(value):
        return value

    generic_identity.__type_params__ = (T,)
    func_def = ast.parse("def generic_identity(value: T) -> T: pass").body[0]
    assert not P._is_hardware_func(
        func_def, {"generic_identity": generic_identity}
    )

    if hasattr(typing, "override"):
        override_def = P._parsed_func_def(typing.override)
        assert not P._is_hardware_func(override_def, vars(typing))
    print("test_function_type_params_are_not_mistaken_for_hardware_annotations PASS")


def test_annotation_only_param_recovered_into_closure_ns():
    # Regression: a factory param used only in annotations (never in the
    # function body, e.g. the T in "x: T") is not captured as a Python
    # closure cell -- only _recover_annotation_closure_vars's AST-based
    # recovery finds it. A prior version of _callable_canonical_name's
    # recursive closure_ns construction skipped this step entirely, silently
    # dropping such params from nested names.
    helper = make_shared_typed_helper(PL.uint32_t)
    closure_ns = P._closure_cells_ns(helper)
    assert closure_ns == {}, closure_ns  # T not referenced in the body
    func_def = P._parsed_func_def(helper)
    P._recover_annotation_closure_vars(func_def, helper, closure_ns)
    assert closure_ns == {"T": PL.uint32_t}, closure_ns
    print("test_annotation_only_param_recovered_into_closure_ns PASS")


def _make_narrowing_copy(local_t):
    # local_t appears only in a local annotation: Python before 3.14 makes it a
    # closure cell, 3.14 keeps no reference to it (#417)
    @PL.hw_func
    def narrowing_copy(x: PL.uint8_t) -> PL.uint8_t:
        y: local_t = x
        return y

    return narrowing_copy


def test_local_annotation_only_name_kept_in_closure():
    # Regression (#417): on Python 3.14 the factory variable named only in a
    # local annotation reached neither the closure nor the native-sim
    # namespace, so two products differing only in it had one identity and
    # the typed local was not cast. _capture_annotation_closure records it
    # when @hw_func decorates; _closure_values merges it back in.
    u4 = PL.make_uint_t(4)
    narrow4 = _make_narrowing_copy(u4)
    narrow8 = _make_narrowing_copy(PL.uint8_t)
    values = PL._closure_values(inspect.unwrap(narrow4))
    assert values.get("local_t") is u4, values
    assert P._closure_cells_ns(inspect.unwrap(narrow4))["local_t"] is u4
    assert PL._name_identity(narrow4) != PL._name_identity(narrow8)
    assert int(PL.sim_call(narrow4, 0x1F)) == 0xF
    assert int(PL.sim_call(narrow8, 0x1F)) == 0x1F
    print("test_local_annotation_only_name_kept_in_closure PASS")


def test_hw_func_wrapper_keeps_annotations_of_its_definition():
    # Regression: on Python 3.14 functools.wraps copies the lazy __annotate__,
    # so a wrapper made in a loop read its annotations late, with the loop
    # variable's last value (pypeline._wraps pins the evaluated dict).
    made = []
    for t in (PL.uint8_t, PL.uint16_t):

        @PL.hw_func
        def ident(x: t) -> t:
            return x

        made.append(ident)
    # The wrapper's own annotations, as any reader that does not unwrap sees them
    assert [f.__annotations__ for f in made] == [
        {"x": PL.uint8_t, "return": PL.uint8_t},
        {"x": PL.uint16_t, "return": PL.uint16_t},
    ], [f.__annotations__ for f in made]
    print("test_hw_func_wrapper_keeps_annotations_of_its_definition PASS")


def test_module_annotations_read_while_module_runs():
    # Python 3.14 keeps a running module's annotations behind __annotate__
    # (no __annotations__ in its globals), which native sim's global wire
    # discovery read directly. _module_annotations gives the declarations
    # executed so far on every version.
    mod_ns = {"__name__": "lazy_annotations_fixture"}
    exec(
        "import pypeline\n"
        "from pypeline import Wire, uint8_t\n"
        "a: Wire[uint8_t]\n"
        "seen_after_a = sorted(pypeline._module_annotations(globals()))\n"
        "b: Wire[uint8_t]\n",
        mod_ns,
    )
    assert mod_ns["seen_after_a"] == ["a"], mod_ns["seen_after_a"]
    anns = PL._module_annotations(mod_ns)
    assert sorted(anns) == ["a", "b"], anns
    assert all(isinstance(v, PL._WireType) for v in anns.values()), anns
    print("test_module_annotations_read_while_module_runs PASS")


def test_module_annotations_first_read_through_copied_globals():
    # Generated MAINs hold a copy, but Python evaluates with the original globals.
    mod_ns = {"read_annotations": PL._module_annotations}
    exec(
        "seen = []\n"
        "def make(name):\n"
        "    seen.append((name, tuple(read_annotations(globals()))))\n"
        "    return object()\n"
        "a: make('a')\n"
        "b: make('b')\n"
        "c: make('c')\n",
        mod_ns,
    )
    anns = PL._module_annotations(dict(mod_ns))
    assert tuple(anns) == ("a", "b", "c"), anns
    assert PL._module_annotations(mod_ns) == anns
    assert mod_ns["seen"] == [
        ("a", ()),
        ("b", ("a",)),
        ("c", ("a", "b")),
    ], mod_ns["seen"]


def test_module_annotations_retry_a_failed_evaluation():
    if sys.version_info < (3, 14):
        return  # Eager annotations raise when the module runs.
    mod_ns = {}
    exec(
        "calls = []\n"
        "ready = False\n"
        "def make(name):\n"
        "    calls.append(name)\n"
        "    if name == 'b' and not ready:\n"
        "        raise RuntimeError('annotation not ready')\n"
        "    return object()\n"
        "a: make('a')\n"
        "b: make('b')\n"
        "c: make('c')\n",
        mod_ns,
    )
    try:
        PL._module_annotations(mod_ns)
    except RuntimeError as exc:
        assert str(exc) == "annotation not ready", exc
    else:
        raise AssertionError("annotation evaluation did not raise")
    assert mod_ns["calls"] == ["a", "b"], mod_ns["calls"]
    mod_ns["ready"] = True
    assert tuple(PL._module_annotations(mod_ns)) == ("a", "b", "c")
    assert mod_ns["calls"] == ["a", "b", "b", "c"], mod_ns["calls"]


def test_module_annotations_later_declaration_wins():
    mod_ns = {"read_annotations": PL._module_annotations}
    exec(
        "calls = []\n"
        "def make(annotation):\n"
        "    calls.append(annotation)\n"
        "    return annotation\n"
        "value: make(int)\n"
        "first = read_annotations(globals())['value']\n"
        "value: make(float)\n",
        mod_ns,
    )
    assert mod_ns["first"] is int
    assert PL._module_annotations(mod_ns)["value"] is float
    assert mod_ns["calls"] == [int, float], mod_ns["calls"]


def test_module_annotations_survive_a_python_annotations_read():
    module = ModuleType("python_annotations_fixture")
    exec("value: object()\n", vars(module))
    first = PL._module_annotations(vars(module))["value"]
    python_value = module.__annotations__["value"]
    assert (python_value is first) == (sys.version_info < (3, 14))
    assert PL._module_annotations(vars(module))["value"] is first


def _make_undecorated_widen(n):
    wide_t = PL.make_uint_t(2 * n)

    def widen(a: PL.uint8_t) -> PL.uint16_t:
        w: wide_t = a
        return w

    return widen


def test_undecorated_local_annotation_only_name():
    # An undecorated nested function has no decoration point: on Python 3.14+
    # the factory variable it names only in a local annotation is gone, and
    # elaboration says to add @hw_func instead of treating the name as a type.
    # Earlier Pythons keep it as a closure cell.
    widen = _make_undecorated_widen(8)
    func_def = P._parsed_func_def(widen)
    closure_ns = P._closure_cells_ns(widen)
    if sys.version_info >= (3, 14):
        assert "wide_t" not in closure_ns, closure_ns
        try:
            P._check_annotation_names_kept(func_def, widen, closure_ns)
        except P.ElaborationError as e:
            assert "Decorate 'widen' with @hw_func" in str(e), e
        else:
            raise AssertionError("an unresolvable annotation name passed")
    else:
        assert str(closure_ns["wide_t"]) == "uint16_t", closure_ns
        P._check_annotation_names_kept(func_def, widen, closure_ns)
    print("test_undecorated_local_annotation_only_name PASS")


def test_recursive_naming_uses_callables_own_globals_and_recovers_annotations():
    # Regression: found via the full synth_tests.py suite (float32_add_test),
    # where a closed-over callable (make_abs's abs_val, imported from a
    # different module than the one currently being elaborated) got TWO
    # different names depending on whether it was named via the recursive
    # callable-closure path (using the CALLER's module_globals, which didn't
    # contain make_abs) or via its own direct top-level elaboration (using
    # its OWN module's globals, which did) -- a naming-consistency bug, not
    # just a readability one. Fixed by resolving the factory in the
    # callable's OWN __globals__, not whatever module_globals the caller
    # passes in. Also exercises annotation-only recovery (T is never
    # referenced in shared_typed_helper's body).
    helper = make_shared_typed_helper(PL.uint32_t)
    fw = make_wrapper(helper)
    # Deliberately empty module_globals: must not matter, since helper's own
    # __globals__ (this test module, which has make_shared_typed_helper) is
    # used instead.
    name = P._canonical_func_name(fw, _closure_ns(fw), {})
    assert "shared_typed_helper" in name, name
    assert "uint32_t" in name, name
    print(
        "test_recursive_naming_uses_callables_own_globals_and_recovers_annotations PASS"
    )


def test_same_factory_same_args_dedups():
    # Same factory + same args from two call sites must still produce the
    # SAME canonical name (cache-hit / dedup behavior unchanged).
    qr1a = make_quarter_round(0, 4, 8, 12)
    qr1b = make_quarter_round(0, 4, 8, 12)
    name1a = P._canonical_func_name(qr1a, _closure_ns(qr1a), MODULE_GLOBALS)
    name1b = P._canonical_func_name(qr1b, _closure_ns(qr1b), MODULE_GLOBALS)
    assert name1a == name1b
    print("test_same_factory_same_args_dedups PASS")


def test_functools_partial_closure_param_no_crash():
    p = functools.partial(round_a)
    fw_p = make_wrapper(p)
    name = P._canonical_func_name(fw_p, _closure_ns(fw_p), MODULE_GLOBALS)
    assert "round_a" in name, name
    print("test_functools_partial_closure_param_no_crash PASS")


def test_lambda_closure_param_is_valid_identifier_with_hash():
    # Module-level (short-qualname) lambda so the outer name doesn't overflow
    # _MAX_MANGLE_NAME_LEN and get hash-collapsed for an unrelated reason.
    fw_lam = make_wrapper(_module_level_lambda)
    name = P._canonical_func_name(fw_lam, _closure_ns(fw_lam), MODULE_GLOBALS)
    assert name.isidentifier(), name
    # Lambdas carry no distinguishing readable name, so a hash suffix is
    # expected here (the one deliberate remaining fallback case).
    assert P._callable_hash(_module_level_lambda) in name, name
    print("test_lambda_closure_param_is_valid_identifier_with_hash PASS")


@PL.hw_func
def hw_round_a(x: PL.uint32_t) -> PL.uint32_t:
    return x + 1


def test_hw_func_wrapped_closure_param_unwraps_before_recursing():
    # Regression for a real bug caught by the full synth suite (float32_add_test):
    # a closed-over @hw_func-decorated callable is the _sim_type_wrap WRAPPER, not
    # the original function -- the wrapper is itself a '.<locals>.'-qualified
    # closure (over _sim_type_wrap's own locals like 'ann', an annotations dict),
    # which is NOT a factory-closure param and must never be treated as one.
    # _callable_canonical_name must inspect.unwrap() before recursing, exactly
    # like _elaborate_live_func does for the top-level func.
    fw = make_wrapper(hw_round_a)
    name = P._canonical_func_name(fw, _closure_ns(fw), MODULE_GLOBALS)
    assert "hw_round_a" in name, name
    assert name.isidentifier(), name
    print("test_hw_func_wrapped_closure_param_unwraps_before_recursing PASS")


def test_builtin_closure_param_is_readable():
    fw_sqrt = make_wrapper(math.sqrt)
    name = P._canonical_func_name(fw_sqrt, _closure_ns(fw_sqrt), MODULE_GLOBALS)
    assert "sqrt" in name, name
    print("test_builtin_closure_param_is_readable PASS")


def test_cycle_guard_falls_back_to_hash_not_infinite_recursion():
    fw_a = make_wrapper(round_a)
    seen_containing_self = {id(fw_a)}
    result = P._callable_canonical_name(
        fw_a, MODULE_GLOBALS, _seen=seen_containing_self, _depth=0
    )
    assert result.isidentifier(), result
    print("test_cycle_guard_falls_back_to_hash_not_infinite_recursion PASS")


def test_overflow_collapse_keeps_readable_prefix():
    full = "inner_" + ("param_value_" * 20)
    collapsed = P._collapse_overflow_name(full, "inner")
    assert len(collapsed) <= P._MAX_MANGLE_NAME_LEN
    assert collapsed.startswith("inner")
    import hashlib

    expected_hash = hashlib.sha256(full.encode()).hexdigest()[:8]
    assert collapsed.endswith(expected_hash), collapsed
    print("test_overflow_collapse_keeps_readable_prefix PASS")


def test_negative_int_closure_param_has_no_bare_minus():
    # Regression: a negative-valued named closure constant used to bake a
    # bare '-' into the canonical name (invalid inside a VHDL basic
    # identifier) -- see the 'neg' prefix fix in _canonical_func_name and the
    # BIAS_PLUS_M_LEN workaround it replaces in floating_point.py.
    neg_instance = make_negative_offset(-5)
    name = P._canonical_func_name(
        neg_instance, _closure_ns(neg_instance), MODULE_GLOBALS
    )
    assert "-" not in name, name
    assert name.isidentifier(), name
    assert _readable_key(name) == "offset_adder_amount_neg5", name
    print("test_negative_int_closure_param_has_no_bare_minus PASS")


def test_list_closure_param_is_readable_and_distinct():
    # The FIR-library shape: a factory parameterized by a coefficient list
    # (make_fir(coeffs)-style). Two instantiations with different coefficient
    # lists must get distinct, readable canonical names instead of the
    # elaborator rejecting list-valued closure params outright.
    dot_a = make_dot([3, -5, 7, 2])
    dot_b = make_dot([1, 1, -1, 4])
    name_a = P._canonical_func_name(dot_a, _closure_ns(dot_a), MODULE_GLOBALS)
    name_b = P._canonical_func_name(dot_b, _closure_ns(dot_b), MODULE_GLOBALS)
    assert _readable_key(name_a) == "dot_coeffs_3_neg5_7_2", name_a
    assert _readable_key(name_b) == "dot_coeffs_1_1_neg1_4", name_b
    assert name_a != name_b
    print("test_list_closure_param_is_readable_and_distinct PASS")


def test_list_closure_param_same_values_dedups():
    dot_a = make_dot([3, -5, 7, 2])
    dot_a2 = make_dot([3, -5, 7, 2])
    name_a = P._canonical_func_name(dot_a, _closure_ns(dot_a), MODULE_GLOBALS)
    name_a2 = P._canonical_func_name(dot_a2, _closure_ns(dot_a2), MODULE_GLOBALS)
    assert name_a == name_a2
    print("test_list_closure_param_same_values_dedups PASS")


def test_nested_list_closure_param_is_valid_identifier():
    dot_2d = make_dot([[1, 2], [3, -4]])
    name = P._canonical_func_name(dot_2d, _closure_ns(dot_2d), MODULE_GLOBALS)
    assert _readable_key(name) == "dot_coeffs_1_2_3_neg4", name
    assert name.isidentifier(), name
    print("test_nested_list_closure_param_is_valid_identifier PASS")


def test_empty_list_closure_param_no_crash():
    dot_empty = make_dot([])
    name = P._canonical_func_name(dot_empty, _closure_ns(dot_empty), MODULE_GLOBALS)
    assert _readable_key(name) == "dot_coeffs_empty", name
    print("test_empty_list_closure_param_no_crash PASS")


def test_tuple_closure_param_encoded_same_as_list():
    dot_list = make_dot([3, -5, 7, 2])
    dot_tuple = make_dot((3, -5, 7, 2))
    name_list = P._canonical_func_name(dot_list, _closure_ns(dot_list), MODULE_GLOBALS)
    name_tuple = P._canonical_func_name(
        dot_tuple, _closure_ns(dot_tuple), MODULE_GLOBALS
    )
    assert (
        _readable_key(name_list) == _readable_key(name_tuple) == "dot_coeffs_3_neg5_7_2"
    )
    assert (
        name_list != name_tuple
    ), "Typed specialization keys distinguish lists and tuples"
    print("test_tuple_closure_param_encoded_same_as_list PASS")


def test_list_closure_param_float_element_is_readable():
    # Regression: a list element that isn't an int/bool/nested list (e.g. a
    # float) used to raise ElaborationError from _canonical_func_name --
    # encode_param_value now supports float directly (see
    # docs/PY_TO_LOGIC_DESIGN.md), so a float-valued coefficient list gets a
    # readable, distinct name instead of failing to elaborate at all.
    dot_float = make_dot([1, 2.5, 3])
    name = P._canonical_func_name(dot_float, _closure_ns(dot_float), MODULE_GLOBALS)
    assert _readable_key(name) == "dot_coeffs_1_2p5_3", name
    assert name.isidentifier(), name
    print("test_list_closure_param_float_element_is_readable PASS")


def test_unencodable_closure_param_gets_labeled_hash_not_error():
    # A closure value of a type encode_param_value has no dedicated encoding
    # for (e.g. an arbitrary object) must still produce a valid identifier --
    # a labeled digest of its typed snapshot -- rather than raising, so
    # an unusual factory parameter type never blocks elaboration outright.
    class Weird:
        pass

    def make_weird_holder(w):
        def weird_holder(x):
            return (x, w)  # reference w so it's captured as a closure cell

        return weird_holder

    local_globals = dict(MODULE_GLOBALS, make_weird_holder=make_weird_holder)
    holder = make_weird_holder(Weird())
    name = P._canonical_func_name(holder, _closure_ns(holder), local_globals)
    assert name.isidentifier(), name
    assert name.startswith("weird_holder_w_Weird_"), name
    print("test_unencodable_closure_param_gets_labeled_hash_not_error PASS")


def test_ast_meta_src_file_and_line_point_to_true_definition():
    # Regression for the _elaborate_live_func ast_meta bug: for a factory
    # closure, Logic.ast_meta.src_file/.line must point at the closure's own
    # true defining file/line (used by SYN.GET_OUTPUT_DIRECTORY to place
    # generated VHDL), not the enclosing elaboration context's file or a
    # snippet-relative line number.
    import tempfile

    import SYN
    from stream.stream_multi_cycle import make_stream_multi_cycle  # noqa: F401

    SYN.SYN_OUTPUT_DIRECTORY = tempfile.mkdtemp(prefix="factory_closure_naming_test_")
    test_file = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "two_factory_wrappers_test.py")
    )
    parser_state = P.PARSE_FILE(test_file)

    import stream.stream_multi_cycle as stream_multi_cycle
    expected_file = os.path.abspath(inspect.getsourcefile(stream_multi_cycle))
    _, expected_line = inspect.getsourcelines(stream_multi_cycle.make_stream_multi_cycle)
    # func_mcp is defined a few lines into make_stream_multi_cycle's body; just
    # assert the file matches and the line falls within that function's body
    # (not, e.g., a snippet-relative line 1, and not the test
    # file that called make_stream_multi_cycle).
    found = False
    for logic in parser_state.FuncLogicLookupTable.values():
        if logic.ast_meta is not None and "func_mcp" in (logic.func_name or ""):
            assert logic.ast_meta.src_file == expected_file, logic.ast_meta.src_file
            assert logic.ast_meta.line > expected_line, (
                logic.ast_meta.line,
                expected_line,
            )
            # Its column is the file's too, as are those of the instance
            # names inside it (_loc_str): not 0 from a dedented snippet.
            if isinstance(logic.ast_meta.raw, ast.FunctionDef):
                def_line = (
                    open(expected_file).read().split("\n")[logic.ast_meta.line - 1]
                )
                assert logic.ast_meta.col == len(def_line) - len(def_line.lstrip()), (
                    logic.ast_meta.col,
                    def_line,
                )
            found = True
    assert found, "no func_mcp-derived Logic() found in FuncLogicLookupTable"
    print("test_ast_meta_src_file_and_line_point_to_true_definition PASS")


# Regression tests for struct()'s automatic canonical-name disambiguation --
# a struct defined directly inside a factory function gets its canonical name
# suffixed, unconditionally, with that factory's own declared parameters
# (mirroring _canonical_func_name's closure-param handling for @hw_func
# factories -- a pure function of the call's own inputs, with no shared
# state, so the result never depends on elaboration order). This fixes the
# case where two distinct parameter combinations collapse to the same field
# type (e.g. a fixed-point factory where int_bits+frac_bits alone sizes the
# only field, so (4, 8) and (8, 4) would otherwise produce identical struct
# names) without requiring any change at the @struct call site itself.


def _make_split_struct(int_bits, frac_bits):
    val_t = PL.make_int_t(int_bits + frac_bits)

    @PL.struct
    class split_t(PL.NamedTuple):
        val: val_t

    return split_t


def test_struct_factory_param_suffix_disambiguates_colliding_field_types():
    a = _make_split_struct(4, 8)
    b = _make_split_struct(8, 4)
    # Without the param suffix, both would collapse to split_t_val_int12_t.
    # Params appear in the factory's own DECLARATION order (int_bits then
    # frac_bits), not alphabetical -- see docs/PY_TO_LOGIC_DESIGN.md.
    assert (
        a._pypeline_ctype_name == "split_t_val_int12_t_int_bits_4_frac_bits_8"
    ), a._pypeline_ctype_name
    assert (
        b._pypeline_ctype_name == "split_t_val_int12_t_int_bits_8_frac_bits_4"
    ), b._pypeline_ctype_name
    assert a._pypeline_ctype_name != b._pypeline_ctype_name
    print("test_struct_factory_param_suffix_disambiguates_colliding_field_types PASS")


def test_struct_factory_param_suffix_deterministic_regardless_of_order():
    # Elaborate a bunch of unrelated "noise" structs first, then the same
    # (int_bits, frac_bits) combination as above -- the exact-string
    # assertions above already prove this is a pure function of the call's
    # own inputs (no registry / no shared state to be order-sensitive), but
    # this test pins that guarantee explicitly rather than relying on
    # reading the implementation.
    for i in range(5):
        _make_split_struct(i + 1, i + 2)
    a = _make_split_struct(8, 4)
    b = _make_split_struct(4, 8)
    assert (
        a._pypeline_ctype_name == "split_t_val_int12_t_int_bits_8_frac_bits_4"
    ), a._pypeline_ctype_name
    assert (
        b._pypeline_ctype_name == "split_t_val_int12_t_int_bits_4_frac_bits_8"
    ), b._pypeline_ctype_name
    print("test_struct_factory_param_suffix_deterministic_regardless_of_order PASS")


def test_struct_factory_param_suffix_same_args_same_name():
    a = _make_split_struct(4, 8)
    b = _make_split_struct(4, 8)
    assert a._pypeline_ctype_name == b._pypeline_ctype_name
    print("test_struct_factory_param_suffix_same_args_same_name PASS")


def test_struct_bare_decorator_unaffected():
    @PL.struct
    class point_t(PL.NamedTuple):
        x: PL.uint32_t
        y: PL.uint32_t

    assert (
        point_t._pypeline_ctype_name == "point_t_x_uint32_t_y_uint32_t"
    ), point_t._pypeline_ctype_name
    print("test_struct_bare_decorator_unaffected PASS")


def _make_elem_wrapper_struct(elem_t):
    @PL.struct
    class wrapper_t(PL.NamedTuple):
        elem: elem_t

    return wrapper_t


def test_struct_factory_param_suffix_scalar_ctype_value():
    a = _make_elem_wrapper_struct(PL.uint8_t)
    b = _make_elem_wrapper_struct(PL.uint16_t)
    assert (
        a._pypeline_ctype_name == "wrapper_t_elem_uint8_t_elem_t_uint8_t"
    ), a._pypeline_ctype_name
    assert (
        b._pypeline_ctype_name == "wrapper_t_elem_uint16_t_elem_t_uint16_t"
    ), b._pypeline_ctype_name
    print("test_struct_factory_param_suffix_scalar_ctype_value PASS")


def _make_offset_struct(offset):
    val_t = PL.make_int_t(16)

    @PL.struct
    class offset_t(PL.NamedTuple):
        val: val_t

    return offset_t


def test_struct_factory_param_suffix_negative_value_safe():
    t = _make_offset_struct(-5)
    assert "-" not in t._pypeline_ctype_name, t._pypeline_ctype_name
    assert t._pypeline_ctype_name.isidentifier(), t._pypeline_ctype_name
    assert (
        t._pypeline_ctype_name == "offset_t_val_int16_t_offset_neg5"
    ), t._pypeline_ctype_name
    print("test_struct_factory_param_suffix_negative_value_safe PASS")


def _make_many_param_struct(p0, p1, p2, p3, p4, p5, p6, p7, p8, p9):
    @PL.struct
    class overflow_t(PL.NamedTuple):
        val: PL.uint32_t

    return overflow_t


def test_struct_factory_param_suffix_overflow_collapses_safely():
    t = _make_many_param_struct(*range(10))
    assert len(t._pypeline_ctype_name) <= PL._MAX_MANGLE_NAME_LEN
    assert t._pypeline_ctype_name.isidentifier(), t._pypeline_ctype_name
    assert t._pypeline_ctype_name.startswith("overflow_t")
    print("test_struct_factory_param_suffix_overflow_collapses_safely PASS")


def _make_callable_struct(func):
    @PL.struct
    class callable_t(PL.NamedTuple):
        val: PL.uint8_t

    return callable_t


def _make_branch_def(first):
    # One qualname, two bodies
    if first:

        def pick(x):
            return x + 1

    else:

        def pick(x):
            return x + 2

    return pick


class _Gain:
    # A callable object: no qualname of its own, its state is its attributes
    def __init__(self, k):
        self.k = k

    def __call__(self, x):
        return x * self.k


class _Settings:
    # Its default repr is the same for every instance once the address goes
    def __init__(self, k):
        self.k = k


def test_struct_factory_callable_args_that_differ_get_distinct_names():
    # Each pair shares what a readable encoding shows (a module and qualname,
    # or a type name) and differs in captured values, code or attributes.
    # #437: each pair named one struct type with two identities, which
    # registration rejects as conflicting definitions.
    pairs = {
        "closures": (make_negative_offset(1), make_negative_offset(2)),
        "lambdas": (lambda x: x + 1, lambda x: x + 2),
        "branch defs": (_make_branch_def(True), _make_branch_def(False)),
        "callable objects": (_Gain(2), _Gain(3)),
        "objects": (_Settings(2), _Settings(3)),
        "closures in lists": ([make_negative_offset(1)], [make_negative_offset(2)]),
    }
    for label, (a, b) in pairs.items():
        ta, tb = _make_callable_struct(a), _make_callable_struct(b)
        assert ta._pypeline_name_info.identity != tb._pypeline_name_info.identity
        assert ta._pypeline_ctype_name != tb._pypeline_ctype_name, (
            label,
            ta._pypeline_ctype_name,
        )
        assert ta._pypeline_ctype_name.isidentifier(), ta._pypeline_ctype_name
    print("test_struct_factory_callable_args_that_differ_get_distinct_names PASS")


def test_struct_factory_callable_args_that_match_share_a_name():
    # Two closures capturing equal values are one specialization
    a = _make_callable_struct(make_negative_offset(1))
    b = _make_callable_struct(make_negative_offset(1))
    assert a._pypeline_ctype_name == b._pypeline_ctype_name, (
        a._pypeline_ctype_name,
        b._pypeline_ctype_name,
    )
    # A module-level function is its module and qualname, with no digest
    t = _make_callable_struct(round_a)
    assert t._pypeline_ctype_name.endswith("_round_a"), t._pypeline_ctype_name
    print("test_struct_factory_callable_args_that_match_share_a_name PASS")


# ─────────────────────────────────────────────────────────────────────────
# Regression tests for the naming patterns found by auditing a real build's
# own output (wireguard-fpga generated-files-sim-pipe-shared-native/) -- see
# docs/PY_TO_LOGIC_DESIGN.md's "Canonical function name format" and
# "Submodule Instance Names" sections.
# ─────────────────────────────────────────────────────────────────────────


def test_hw_func_name_elides_redundant_module_prefix():
    # The stuttering "append_auth_tag_append_auth_tag" shape (a module's own
    # entry-point function sharing the module's name) drops its prefix.
    assert P.HW_FUNC_NAME("append_auth_tag", "append_auth_tag") == "append_auth_tag"
    # A prefix-of shape also elides.
    assert P.HW_FUNC_NAME("chacha20", "chacha20_block") == "chacha20_block"
    # A genuinely distinct pair still gets prefixed.
    assert P.HW_FUNC_NAME("chacha20", "quarter_round") == "chacha20_quarter_round"
    print("test_hw_func_name_elides_redundant_module_prefix PASS")


def test_enum_sequential_values_elided_sparse_kept():
    import enum as _enum_mod

    @PL.enum
    class seq_state_t(_enum_mod.IntEnum):
        IDLE = 0
        RUNNING = 1
        DONE = 2

    @PL.enum
    class sparse_state_t(_enum_mod.IntEnum):
        A = 0
        B = 5

    assert seq_state_t._pypeline_ctype_name == "seq_state_t_IDLE_RUNNING_DONE", (
        seq_state_t._pypeline_ctype_name
    )
    assert sparse_state_t._pypeline_ctype_name == "sparse_state_t_A_0_B_5", (
        sparse_state_t._pypeline_ctype_name
    )
    assert seq_state_t._pypeline_ctype_name != sparse_state_t._pypeline_ctype_name
    print("test_enum_sequential_values_elided_sparse_kept PASS")


def test_overflow_collapse_never_lands_mid_token():
    # Regression for real garbage found in a build's own output: a
    # fixed-character-offset truncation used to cut a name right after the
    # first digit of an unrelated trailing hash, or mid-word.
    full_a = "cast_stream_if_t_data_t_chacha_shared_pipeline_out_t_8d070d63_fe_b1dab4d2"
    collapsed_a = P._collapse_overflow_name(full_a, "cast_stream_if_t")
    assert "_8_" not in collapsed_a, collapsed_a
    assert not collapsed_a.split("_")[-2].isdigit() or len(collapsed_a.split("_")[-2]) != 1, (
        collapsed_a
    )
    full_b = "cast_stream_if_t_data_t_ndarray_fragment_t_a0f67613_feedback_t_uint1_t_76c61b8e"
    collapsed_b = P._collapse_overflow_name(full_b, "cast_stream_if_t")
    assert "_fe_" not in collapsed_b, collapsed_b
    print("test_overflow_collapse_never_lands_mid_token PASS")


def test_generic_call_site_alias_labels_instance_with_callee_name():
    # stream_multi_cycle.make_stream_multi_cycle's generated wrapper calls the
    # caller-supplied function through a closure variable literally named
    # `func` -- real production code exercising exactly the generic-alias
    # shape _elab_submodule_instance now substitutes. Reuses
    # two_factory_wrappers_test.py (round_a/round_b via make_stream_multi_cycle)
    # rather than building a new design, since it already elaborates this
    # exact shape.
    import tempfile

    import SYN

    SYN.SYN_OUTPUT_DIRECTORY = tempfile.mkdtemp(prefix="generic_alias_test_")
    test_file = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "two_factory_wrappers_test.py")
    )
    parser_state = P.PARSE_FILE(test_file)

    inst_labels = set()
    for logic in parser_state.FuncLogicLookupTable.values():
        inst_labels.update(logic.submodule_instances.keys())

    bare_func_labels = [l for l in inst_labels if l.startswith("func[")]
    assert not bare_func_labels, (
        f"expected no bare 'func[...]' instance labels, got {bare_func_labels}"
    )
    assert any(l.startswith("round_a[") for l in inst_labels), sorted(inst_labels)
    assert any(l.startswith("round_b[") for l in inst_labels), sorted(inst_labels)
    print("test_generic_call_site_alias_labels_instance_with_callee_name PASS")


def test_loc_str_omits_el_for_single_line_keeps_for_multiline():
    import types as _types_mod

    single = _types_mod.SimpleNamespace(
        lineno=10, col_offset=4, end_lineno=10, end_col_offset=20
    )
    multi = _types_mod.SimpleNamespace(
        lineno=10, col_offset=4, end_lineno=12, end_col_offset=8
    )
    single_str = P._loc_str("myfile.py", single)
    multi_str = P._loc_str("myfile.py", multi)
    assert single_str == "myfile_py_l10_c4_ec20", single_str
    assert "_el" not in single_str, single_str
    assert multi_str == "myfile_py_l10_c4_el12_ec8", multi_str
    # Two distinct nodes (different end_lineno) must never collide, even
    # though both start at the same (line, col) -- the original bug this
    # location suffix format guards against.
    other_multi = _types_mod.SimpleNamespace(
        lineno=10, col_offset=4, end_lineno=13, end_col_offset=8
    )
    assert P._loc_str("myfile.py", other_multi) != multi_str
    print("test_loc_str_omits_el_for_single_line_keeps_for_multiline PASS")


# ─────────────────────────────────────────────────────────────────────────
# Regression tests for built-in operator entity naming (_bin_func_name /
# _unary_func_name, PY_TO_LOGIC.py:1044-1063) -- not factory-closure
# canonical names like the rest of this file, but the smallest existing home
# for a pure-unit test against a private PY_TO_LOGIC naming helper. Array-typed
# operands (e.g. uint1_t[16] == / != uint1_t[16]) used to f-string-interpolate
# the raw C type string unsanitized into the BIN_OP_*/UNARY_OP_* entity name,
# producing e.g. "BIN_OP_EQ_uint1_t[16]_uint1_t[16]" -- illegal in a VHDL
# entity declaration. Real-synthesis regression:
# inst/array_compare_bracket_name_test.py (synth_tests.py). In-process check:
# operator_scope_test.py's test_array_equality_operator_names_are_bracket_free.
# ─────────────────────────────────────────────────────────────────────────


def test_bin_func_name_sanitizes_array_brackets():
    name = P._bin_func_name("EQ", "uint1_t[16]", "uint1_t[16]")
    assert "[" not in name and "]" not in name, name
    assert name.isidentifier(), name
    assert name == "BIN_OP_EQ_uint1_t_16_uint1_t_16", name
    print("test_bin_func_name_sanitizes_array_brackets PASS")


def test_unary_func_name_sanitizes_array_brackets():
    name = P._unary_func_name("NOT", "uint1_t[16]")
    assert "[" not in name and "]" not in name, name
    assert name.isidentifier(), name
    assert name == "UNARY_OP_NOT_uint1_t_16", name
    print("test_unary_func_name_sanitizes_array_brackets PASS")


def test_bin_func_name_scalar_types_unaffected():
    # Sanitization must be a no-op for the common scalar case -- guards
    # against a fix that reshapes every built-in operator's entity name,
    # not just array operands.
    name = P._bin_func_name("PLUS", "uint32_t", "uint32_t")
    assert name == "BIN_OP_PLUS_uint32_t_uint32_t", name
    print("test_bin_func_name_scalar_types_unaffected PASS")


def test_bin_func_name_builtin_op_info_keeps_unsanitized_types():
    # parser_state.pypeline_builtin_op_info's value tuple must keep the TRUE
    # (unsanitized) operand C type strings -- AUTO._soft_equivalent_callable
    # (AUTO_FSM.py:1061) reads this back out to ask the soft-operator library
    # for a decomposable equivalent; a bracket-stripped string is not a valid
    # C type to look up.
    class _FakeParserState:
        def __init__(self):
            self.pypeline_builtin_op_info = {}

    ps = _FakeParserState()
    name = P._bin_func_name("EQ", "uint1_t[16]", "uint1_t[16]", ps)
    op_name, operand_types = ps.pypeline_builtin_op_info[name]
    assert op_name == "EQ", op_name
    assert operand_types == ["uint1_t[16]", "uint1_t[16]"], operand_types
    print("test_bin_func_name_builtin_op_info_keeps_unsanitized_types PASS")


# ── User names (name=) ──────────────────────────────────────────────────────


def test_factory_name_none_is_not_captured():
    # Adding name=None to a factory must rename none of its products
    def make_tagged(width, name=None):
        @PL.hw_func
        def tagged(x: PL.uint8_t) -> PL.uint8_t:
            return x + width

        return tagged

    unnamed = make_tagged(3)
    assert list(unnamed._pypeline_factory_args) == ["width"], unnamed._pypeline_factory_args
    named = make_tagged(3, name="three")
    assert named._pypeline_factory_args == {"width": 3, "name": "three"}
    key = P.CANONICAL_CALLABLE_KEY(unnamed)
    assert "name" not in key.replace("_s" + key.rsplit("_s", 1)[1], ""), key
    # _exec_generated_func's frame capture follows the same rule
    def make_generated(width, name=None):
        src = "def gen(x: T) -> T:\n    return x\n"
        return PL._exec_generated_func("gen", src, {"T": PL.uint8_t})

    params = dict(inspect.unwrap(make_generated(4))._pypeline_name_info.params)
    assert "width" in params and "name" not in params, params
    params = dict(inspect.unwrap(make_generated(4, name="g"))._pypeline_name_info.params)
    assert params.get("name") == "g", params


def make_named_adder(k, label):
    @PL.hw_func(name=label)
    def adder(x: PL.uint8_t) -> PL.uint8_t:
        return x + k

    return adder


def make_plain_adder(k):
    @PL.hw_func
    def adder(x: PL.uint8_t) -> PL.uint8_t:
        return x + k

    return adder


def test_named_hw_func_key_is_name_plus_digest_of_unnamed_key():
    fn = make_named_adder(3, "add_three")
    inner = inspect.unwrap(fn)
    closure_ns = P._closure_cells_ns(inner)
    unnamed = P._canonical_func_name(inner, closure_ns, globals(), user_names=False)
    key = P.CANONICAL_CALLABLE_KEY(fn)
    assert key == "add_three_s" + PL._name_digest(unnamed), (key, unnamed)
    assert unnamed.startswith("adder_k_3_label_add_three_s"), unnamed
    assert inner._pypeline_name_info.render() == "add_three"
    assert inner._pypeline_name_info.render(user=False).startswith("adder_from_")
    # One name on two specializations: two keys, both starting with the name
    other = P.CANONICAL_CALLABLE_KEY(make_named_adder(5, "add_three"))
    assert other != key and other.startswith("add_three_s"), (key, other)
    # Deterministic
    assert P.CANONICAL_CALLABLE_KEY(make_named_adder(3, "add_three")) == key


def test_named_hw_func_errors():
    def top_level(x: PL.uint8_t) -> PL.uint8_t:
        return x

    top_level.__qualname__ = "top_level"
    for fn, expected in (
        (top_level, "top-level function"),
        (make_plain_adder(1), "already a hardware function"),
    ):
        try:
            PL.hw_func(fn, name="named")
        except TypeError as e:
            assert expected in str(e), str(e)
        else:
            raise AssertionError(f"{fn!r} accepted name=")
    try:
        make_named_adder(1, "bad__name")
    except ValueError as e:
        assert "single underscores" in str(e), str(e)
    else:
        raise AssertionError("bad__name accepted")


def test_named_struct_and_enum_type_names():
    from enum import IntEnum

    def make_pair_t(n):
        @PL.struct(name=f"pair{n}_t")
        class pair_t(typing.NamedTuple):
            a: PL.uint8_t
            b: PL.uint8_t

        return pair_t

    four, eight = make_pair_t(4), make_pair_t(8)
    assert four._pypeline_ctype_name.startswith("pair4_t_s"), four._pypeline_ctype_name
    assert four._pypeline_ctype_name == "pair4_t_s" + PL._name_digest(
        four._pypeline_unnamed_ctype_name
    )
    assert four._pypeline_unnamed_ctype_name == "pair_t_a_uint8_t_b_uint8_t_n_4"
    assert four._pypeline_name_info.render() == "pair4_t"
    assert eight._pypeline_ctype_name.startswith("pair8_t_s")
    assert make_pair_t(4)._pypeline_ctype_name == four._pypeline_ctype_name

    @PL.enum(name="mode_t")
    class mode_e(IntEnum):
        IDLE = 0
        RUN = 1

    assert mode_e._pypeline_ctype_name == "mode_t_s" + PL._name_digest("mode_e_IDLE_RUN")
    assert mode_e._pypeline_name_info.render() == "mode_t"


def test_stream_factory_names_unchanged_and_forwarded():
    # Interpreter-independent parts of the names every existing
    # make_stream_auto_pipeline / make_stream_auto_multi_cycle product had
    # before name= existed (the _s digest covers bytecode, so it is checked
    # for shape only)
    from stream.stream_auto_pipeline import make_stream_auto_pipeline
    from stream.stream_multi_cycle import make_stream_auto_multi_cycle

    PL.RESET_AUTO_MULTI_CYCLE_TRACKING()
    sap = make_stream_auto_pipeline(round_a_hw)
    assert re.fullmatch(
        r"stream_auto_pipeline_func_v_main_round_a_hw_latency_None_start_latency_None"
        r"_max_latency_None_s[0-9a-f]{12}",
        P.CANONICAL_CALLABLE_KEY(sap),
    ), P.CANONICAL_CALLABLE_KEY(sap)
    assert inspect.unwrap(sap)._pypeline_name_info.render(192) == (
        "stream_auto_pipeline_from_stream_stream_auto_pipeline_latency_None"
        "_start_latency_None_max_latency_None_func_round_a_hw"
    )
    mcp = make_stream_auto_multi_cycle(round_a_hw)
    # An unnamed tag's key is the function it wraps, never the library line
    # it is built on
    assert mcp.mcp.canonical_key == (
        P.CANONICAL_CALLABLE_KEY(round_a_hw) + "_mcp"
    ), mcp.mcp.canonical_key
    assert inspect.unwrap(mcp)._pypeline_name_info.render(192) == (
        "func_mcp_from_stream_stream_multi_cycle_make_stream_auto_multi_cycle"
        "_latency_None_start_latency_None_max_latency_None_func_round_a_hw"
    )
    # A name reaches the tag, and shows in the products' own names
    named = make_stream_auto_pipeline(round_a_hw, name="round_a", start_latency=2)
    assert "_name_round_a_" in P.CANONICAL_CALLABLE_KEY(named)
    mcp = make_stream_auto_multi_cycle(round_a_hw, name="round_a_mcp", max_latency=4)
    assert mcp.mcp.canonical_key == "round_a_mcp_max_latency_4"
    PL.RESET_AUTO_MULTI_CYCLE_TRACKING()


def test_goal_split_component_only_for_split_keys():
    # Two identical factory calls build products with one name, so they share
    # hardware. Once their tags' key is split (used at several clock goals,
    # PY_TO_LOGIC.PARSE_FILE), each tag's site, then its goals, joins its
    # identity: the products part at different goals and merge again at one.
    # The component reaches a tag held in a list, a dict, a bundle's
    # attributes or a factory argument.
    import types

    from stream.stream_auto_pipeline import make_stream_auto_pipeline

    PL.RESET_AUTO_MULTI_CYCLE_TRACKING()
    a = make_stream_auto_pipeline(round_a_hw)
    b = make_stream_auto_pipeline(round_a_hw)
    tag_a, tag_b = a.auto_pipeline, b.auto_pipeline
    key = ("AUTO_PIPELINE", tag_a.canonical_key)
    assert tag_a.canonical_key == tag_b.canonical_key

    def make_wrapper(inner):
        @PL.hw_func
        def wrapped(x: PL.uint8_t) -> PL.uint8_t:
            return inner(x)

        return wrapped

    def holders(product, tag):
        return [
            P.CANONICAL_CALLABLE_KEY(product),
            P.CANONICAL_CALLABLE_KEY(make_wrapper(product)),
            PL._name_identity([tag]),
            PL._name_identity({"t": tag}),
            PL._name_identity(types.SimpleNamespace(t=tag)),
        ]

    try:
        assert holders(a, tag_a) == holders(b, tag_b)
        assert "split" not in PL._name_identity(tag_a)
        PL.SET_AUTO_GOAL_TABLES({}, {key: "site"})
        split_a, split_b = holders(a, tag_a), holders(b, tag_b)
        assert all(x != y for x, y in zip(split_a, split_b)), (split_a, split_b)
        PL.SET_AUTO_GOAL_TABLES({}, {key: {tag_a.site: (50.0,), tag_b.site: (50.0,)}})
        assert holders(a, tag_a) == holders(b, tag_b)
        PL.SET_AUTO_GOAL_TABLES({}, {key: {tag_a.site: (50.0,), tag_b.site: (100.0,)}})
        assert all(x != y for x, y in zip(holders(a, tag_a), holders(b, tag_b)))
        assert "50p0mhz" in PL._name_identity(tag_a)
        # Another key's split leaves these alone
        PL.SET_AUTO_GOAL_TABLES({}, {("AUTO_PIPELINE", "other"): "site"})
        assert holders(a, tag_a) == holders(b, tag_b)
    finally:
        PL.SET_AUTO_GOAL_TABLES({}, {})
        PL.RESET_AUTO_MULTI_CYCLE_TRACKING()


@PL.hw_func
def round_a_hw(x: PL.uint8_t) -> PL.uint8_t:
    return x + 1


if __name__ == "__main__":
    test_nested_factory_instances_get_distinct_readable_names()
    test_top_level_callable_closure_param_is_readable()
    test_nested_callable_closure_param_recurses_and_stays_unique()
    test_function_type_params_are_not_mistaken_for_hardware_annotations()
    test_annotation_only_param_recovered_into_closure_ns()
    test_local_annotation_only_name_kept_in_closure()
    test_hw_func_wrapper_keeps_annotations_of_its_definition()
    test_module_annotations_read_while_module_runs()
    test_module_annotations_first_read_through_copied_globals()
    test_module_annotations_retry_a_failed_evaluation()
    test_module_annotations_later_declaration_wins()
    test_module_annotations_survive_a_python_annotations_read()
    test_undecorated_local_annotation_only_name()
    test_recursive_naming_uses_callables_own_globals_and_recovers_annotations()
    test_same_factory_same_args_dedups()
    test_functools_partial_closure_param_no_crash()
    test_hw_func_wrapped_closure_param_unwraps_before_recursing()
    test_lambda_closure_param_is_valid_identifier_with_hash()
    test_builtin_closure_param_is_readable()
    test_cycle_guard_falls_back_to_hash_not_infinite_recursion()
    test_overflow_collapse_keeps_readable_prefix()
    test_negative_int_closure_param_has_no_bare_minus()
    test_list_closure_param_is_readable_and_distinct()
    test_list_closure_param_same_values_dedups()
    test_nested_list_closure_param_is_valid_identifier()
    test_empty_list_closure_param_no_crash()
    test_tuple_closure_param_encoded_same_as_list()
    test_list_closure_param_float_element_is_readable()
    test_unencodable_closure_param_gets_labeled_hash_not_error()
    test_ast_meta_src_file_and_line_point_to_true_definition()
    test_struct_factory_param_suffix_disambiguates_colliding_field_types()
    test_struct_factory_param_suffix_deterministic_regardless_of_order()
    test_struct_factory_param_suffix_same_args_same_name()
    test_struct_bare_decorator_unaffected()
    test_struct_factory_param_suffix_scalar_ctype_value()
    test_struct_factory_param_suffix_negative_value_safe()
    test_struct_factory_param_suffix_overflow_collapses_safely()
    test_struct_factory_callable_args_that_differ_get_distinct_names()
    test_struct_factory_callable_args_that_match_share_a_name()
    test_hw_func_name_elides_redundant_module_prefix()
    test_enum_sequential_values_elided_sparse_kept()
    test_overflow_collapse_never_lands_mid_token()
    test_generic_call_site_alias_labels_instance_with_callee_name()
    test_loc_str_omits_el_for_single_line_keeps_for_multiline()
    test_bin_func_name_sanitizes_array_brackets()
    test_unary_func_name_sanitizes_array_brackets()
    test_bin_func_name_scalar_types_unaffected()
    test_bin_func_name_builtin_op_info_keeps_unsanitized_types()
    test_factory_name_none_is_not_captured()
    test_named_hw_func_key_is_name_plus_digest_of_unnamed_key()
    test_named_hw_func_errors()
    test_named_struct_and_enum_type_names()
    test_stream_factory_names_unchanged_and_forwarded()
    test_goal_split_component_only_for_split_keys()
    print("All factory_closure_naming tests passed.")
