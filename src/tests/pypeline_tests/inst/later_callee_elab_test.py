# pyright: reportInvalidTypeForm=none
"""A top-level def that PARSE_FILE Step 7 has yet to reach, elaborated first
for a call (#463's fix), is elaborated as in its own turn.

later_callee_test.py checks the call forms that bind the callee by name. These
check what the resulting hardware is made of:

- a call through an alias or a list reaches the def through
  _elaborate_live_func: the def gets its own module's globals and prefix, and
  Step 7 does not elaborate it again;
- a module-qualified call to a context-dependent @MAIN is specialized for the
  caller's clock, as a bare-name call is, whether Step 7 has yet to reach the
  MAIN or has already elaborated it on its own clock;
- the caller's scoped operator registrations (register_operator(...,
  scope=f)) do not reach the callee;
- direct or mutual recursion is an ElaborationError naming the cycle.
"""

import collections
import contextlib
import importlib
import io
import os
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../"))

import PY_TO_LOGIC as py
import SYN

TMP = tempfile.mkdtemp(prefix="later_callee_elab_")
sys.path.insert(0, TMP)
SYN.SYN_OUTPUT_DIRECTORY = os.path.join(TMP, "syn_out")


def _write(name, body):
    path = os.path.join(TMP, f"{name}.py")
    with open(path, "w") as fh:
        fh.write(
            "# pyright: reportInvalidTypeForm=none\n"
            "from pypeline import *\n" + textwrap.dedent(body)
        )
    importlib.invalidate_caches()
    return path


def _parse(path):
    """PARSE_FILE, and how many times each (module prefix, def) was elaborated."""
    counts = collections.Counter()
    elaborate = py.FuncElaborator.elaborate

    def counting(self):
        counts[(self.module_prefix, self.func_def.name)] += 1
        return elaborate(self)

    py.FuncElaborator.elaborate = counting
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            return py.PARSE_FILE(path), counts
    finally:
        py.FuncElaborator.elaborate = elaborate


def _callees(state, func_name):
    return sorted(
        set(state.FuncLogicLookupTable[func_name].submodule_instances.values())
    )


def test_alias_and_list_use_the_defs_module():
    # The top file's SCALE is not hardware; the module's own is 1.
    for form, call in (("alias", "alias(x)"), ("list", "FNS[0](x)")):
        mod = f"lce_{form}"
        _write(
            mod,
            f"""
            SCALE = 1

            @hw_func
            def first(x: uint8_t) -> uint8_t:
                return {call}

            @hw_func
            def second(x: uint8_t) -> uint8_t:
                return x + SCALE

            alias = second
            FNS = [second]
            """,
        )
        top = _write(
            f"lce_{form}_top",
            f"""
            import {mod}

            SCALE = "not_an_int"

            @MAIN
            def top(x: uint8_t) -> uint8_t:
                return {mod}.first(x)
            """,
        )
        state, counts = _parse(top)
        assert _callees(state, f"{mod}_first") == [f"{mod}_second"], form
        assert counts[(mod, "second")] == 1 and counts[(None, "second")] == 0, (
            form,
            counts,
        )


def test_same_file_alias_elaborates_the_def_once():
    top = _write(
        "lce_once",
        """
        @hw_func
        def first(x: uint8_t) -> uint8_t:
            return alias(x)

        @hw_func
        def second(x: uint8_t) -> uint8_t:
            return x + 1

        alias = second

        @MAIN
        def top(x: uint8_t) -> uint8_t:
            return first(x)
        """,
    )
    state, counts = _parse(top)
    assert _callees(state, "first") == ["second"], _callees(state, "first")
    assert counts[(None, "second")] == 1, counts


def test_module_call_specializes_context_dependent_main():
    # lce_ctx_b imports lce_ctx_a back, so its MAIN is elaborated before m2.
    _write(
        "lce_ctx_a",
        """
        import lce_ctx_b

        @MAIN(100.0)
        def m2(x: uint8_t) -> uint8_t:
            return x + uint8_t(int(context.clock.mhz))
        """,
    )
    _write(
        "lce_ctx_b",
        """
        import lce_ctx_a

        @MAIN(50.0)
        def m1(x: uint8_t) -> uint8_t:
            return lce_ctx_a.m2(x)
        """,
    )
    state, _ = _parse(_write("lce_ctx_top", "import lce_ctx_a\n"))
    (callee,) = _callees(state, "lce_ctx_b_m1")
    assert callee.startswith("lce_ctx_a_m2_ctx_"), callee
    assert state.pypeline_context_specializations[callee][0] == (50.0, None), (
        state.pypeline_context_specializations
    )


def test_module_call_specializes_an_elaborated_context_dependent_main():
    # An imported module's defs come first, so m2 already has its own 100 MHz
    # hardware when top calls it.
    _write(
        "lce_done",
        """
        @MAIN(100.0)
        def m2(x: uint8_t) -> uint8_t:
            return x + uint8_t(int(context.clock.mhz))
        """,
    )
    top = _write(
        "lce_done_top",
        """
        import lce_done

        @MAIN(50.0)
        def top(x: uint8_t) -> uint8_t:
            return lce_done.m2(x)
        """,
    )
    state, _ = _parse(top)
    (callee,) = _callees(state, "top")
    assert callee.startswith("lce_done_m2_ctx_"), callee
    identity = state.pypeline_context_specializations[callee]
    assert identity[0] == (50.0, None), identity
    assert state.main_mhz["lce_done_m2"] == 100.0, state.main_mhz


def test_caller_scope_does_not_reach_later_def():
    # w's scoped `+` is alt_add; second, defined after its first caller,
    # gets the built-in `+`, as when it comes first, and w keeps its scope.
    top = _write(
        "lce_scope",
        """
        @hw_func
        def alt_add(a: uint8_t, b: uint8_t) -> uint8_t:
            return a ^ b

        def make_w():
            @hw_func
            def w(x: uint8_t) -> uint8_t:
                return second(x) + x

            register_operator("PLUS", uint8_t, uint8_t, alt_add, scope=w)
            return w

        w = make_w()

        @MAIN
        def top(x: uint8_t) -> uint8_t:
            return w(x) ^ second(x)

        @hw_func
        def second(x: uint8_t) -> uint8_t:
            return x + x
        """,
    )
    state, _ = _parse(top)
    assert _callees(state, "second") == ["BIN_OP_PLUS_uint8_t_uint8_t"], _callees(
        state, "second"
    )
    (w_name,) = [n for n in _callees(state, "top") if n.startswith("w")]
    assert "alt_add" in _callees(state, w_name), _callees(state, w_name)


def test_recursion_is_an_error():
    for name, body, call, cycle in (
        (
            "lce_rec_direct",
            """
            @hw_func
            def a(x: uint8_t) -> uint8_t:
                return a(x)
            """,
            "a(x)",
            "a -> a",
        ),
        (
            "lce_rec_mutual",
            """
            @hw_func
            def a() -> uint8_t:
                return b()

            @hw_func
            def b() -> uint8_t:
                return a()
            """,
            "a()",
            "a -> b -> a",
        ),
    ):
        top = _write(
            name,
            body
            + f"""
            @MAIN
            def top(x: uint8_t) -> uint8_t:
                return {call}
            """,
        )
        try:
            _parse(top)
        except py.ElaborationError as exc:
            assert f"recursive call to 'a' ({cycle})" in str(exc), exc
        else:
            raise AssertionError(f"{name}: recursion was accepted")


if __name__ == "__main__":
    test_alias_and_list_use_the_defs_module()
    test_same_file_alias_elaborates_the_def_once()
    test_module_call_specializes_context_dependent_main()
    test_module_call_specializes_an_elaborated_context_dependent_main()
    test_caller_scope_does_not_reach_later_def()
    test_recursion_is_an_error()
    print("All later callee elaboration tests passed.")
