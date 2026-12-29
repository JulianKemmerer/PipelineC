#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pypelinec --no_synth (elaboration only, no auto-pipelining/synthesis) tests.

"Does it elaborate" only -- exit code is the entire verdict. See
elab_introspect_tests.py for tests that call PY_TO_LOGIC.PARSE_FILE
in-process and assert on parser_state/FuncLogicLookupTable/raised
ElaborationErrors, and unit_tests.py for pure compiler-helper tests that
don't build a design at all.

Run standalone: python3 elab_tests.py [-j N]
"""

import sys

from common import INST_DIR, PYPELINEC, Test, main

# fmt: off
NO_SYNTH_TEST_FILES = [
    # Only files not already elaborated for free as part of synth_tests.py
    # (which runs full elaboration + synthesis, a superset of --no_synth) belong
    # here -- e.g. designs that don't synthesize well/fast, or aren't in
    # synth_tests.py's SYNTH_TEST_FILES for some other reason. Anything also
    # listed there should NOT be duplicated here.
    "auto_pipeline_test.py",
    "global_wires_test.py",
    "clock_domain_inference_test.py",
    "user_clock_test.py",
    "compound_init_test.py",
    "bit_manip_test.py",
    "import_test.py",
    "func_wires_test.py",
    "dangling_logic_test.py",
    "type_bytes_test.py",
    "type_bytes_sw_test.py",
    "sim_input_output_elab_test.py",
    "array_2d_order_test.py",
    "pylist_value_context_test.py",
    "cast_test.py",
    "cast_interface_test.py",
    "cast_hw_func_test.py",
    "handshake_syntax_test.py",
    "struct_method_writeback_design.py",
]
# fmt: on


def get_tests() -> list:
    tests = [
        Test(
            name=filename[: -len(".py")],
            category="elab",
            cmd=[PYPELINEC, INST_DIR / filename, "--no_synth"],
            needs_out_dir=True,
        )
        for filename in NO_SYNTH_TEST_FILES
    ]
    # sim_wave signals, axis_wave and stream perf probes elaborate away: the
    # waves fixture's top level has only its clock, ports and MAIN return
    tests.append(
        Test(
            name="waves_elab",
            category="elab",
            cmd=[INST_DIR / "waves_test.py", "--variant", "elab"],
            needs_out_dir=True,
        )
    )
    # An omitted @hw_func argument takes its signature default (issue #386).
    tests.append(
        Test(
            name="hw_func_default_arg",
            category="elab",
            cmd=[PYPELINEC, INST_DIR / "hw_func_default_arg_design.py", "--no_synth"],
            needs_out_dir=True,
        )
    )
    # A factory's @struct and @interface specialized on same-qualname closures
    # that capture different constants get one canonical name each (issue #437).
    tests.append(
        Test(
            name="canonical_callable_struct",
            category="elab",
            cmd=[
                PYPELINEC,
                INST_DIR / "canonical_callable_struct_design.py",
                "--no_synth",
            ],
            needs_out_dir=True,
        )
    )
    # An interface function's plain value used before the call that produces it
    # elaborates through a generated Feedback (issue #454).
    tests.append(
        Test(
            name="interface_func_plain_loop_test",
            category="elab",
            cmd=[
                PYPELINEC,
                INST_DIR / "interface_func_plain_loop_test.py",
                "--comb",
                "--no_synth",
            ],
            needs_out_dir=True,
        )
    )
    # A struct declared under `from __future__ import annotations`, as a MAIN's
    # parameter, with arithmetic on a field (issue #462).
    tests.append(
        Test(
            name="postponed_struct_fields",
            category="elab",
            cmd=[
                PYPELINEC,
                INST_DIR / "postponed_struct_fields_design.py",
                "--comb",
                "--no_synth",
            ],
            needs_out_dir=True,
        )
    )
    # A --no_synth build with simulation hooks, and a MAIN calling
    # a hook failing elaboration
    for variant in ("no_synth", "call_from_hw"):
        tests.append(
            Test(
                name=f"hooks_order_{variant}",
                category="elab",
                cmd=[INST_DIR / "hooks_order_test.py", "--variant", variant],
                needs_out_dir=True,
            )
        )
    # #421: a called function defined at an indented level, with a multi-line
    # string whose lines start left of its def, elaborates. One registration
    # per form, since the first error ends the run.
    for form in ("if_block", "factory", "docstring"):
        tests.append(
            Test(
                name=f"indented_func_string_{form}",
                category="elab",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "indented_func_string_test.py",
                    "--comb",
                    "--no_synth",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
            )
        )
    # #463: a typed local holding a call to a function defined later
    # elaborates. Its native simulation is a known issue, so this form of
    # inst/later_callee_test.py is not in native_vs_vhdl_sim_tests.py.
    tests.append(
        Test(
            name="later_callee_typed_local",
            category="elab",
            cmd=[
                PYPELINEC,
                INST_DIR / "later_callee_test.py",
                "--comb",
                "--no_synth",
                "-D",
                "FORM=typed_local",
            ],
            needs_out_dir=True,
        )
    )
    return tests


if __name__ == "__main__":
    sys.exit(main(get_tests, "PipelineC pypeline elaboration-only (--no_synth) tests."))
