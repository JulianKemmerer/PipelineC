#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reproducers for known, unfixed compiler bugs -- every Test here has
expect_fail=True (its underlying command is expected to exit nonzero), so a
passing run means the bug is still present (reported as XFAIL) and a CLEAN
run means it got fixed without anyone updating this file (reported as XPASS,
which run_all.py treats as a FAILURE -- promote that test out of
known_issues into whichever category now fits it).

Deliberately EXCLUDED from run_all.py's default category set (see
run_all.py's module docstring) -- run explicitly:
    python3 known_issues_tests.py [-j N]
    python3 run_all.py --category known_issues

Do not fix these bugs as part of touching this file. If you fix one
elsewhere, this file's XPASS (or, for the exit-code entry, its own FAIL) will
tell you to move its test out.
"""

import sys

from common import (
    EXAMPLES_PYPELINE_DIR,
    INST_DIR,
    PYPELINE_SIM,
    PYPELINE_SIM_DEBUG,
    PYPELINEC,
    SYN_TOOL_ARGS,
    Test,
    main,
)

# Backends the per-SYN_TOOL sweep matrix cannot run on this machine. Each is a
# real, reproducible failure of that tool -- none of them is a PipelineC bug,
# which is why the fix is not in this repo:
#
#   gowin     gw_sh exits "License verification failed  License hostid not
#             match." The IDE is installed; its license is not valid for this
#             host.
#   diamond   "Error: License checkout failed. FlexNet Licensing error:-10,32"
#             from diamondc. Same situation.
#   cc_tools  yosys synthesis succeeds and writes the netlist, then CologneChip
#             p_r crashes inside itself: "Exception Handler called. ExitCode:
#             112, Exception Class: ERangeError". The design presents 357
#             inputs / 480 outputs to p_r, far past a CCGM1A1's real I/O count,
#             and the tool range-errors instead of reporting that.
#
# These stay registered so the matrix documents every backend, and so a fixed
# license or a working part/tool combination shows up as an XPASS telling
# someone to move the entry back into synth_<tool>.
SWEEP_FLOAT32_BLOCKED = {
    "gowin": "gw_sh license hostid mismatch",
    "diamond": "diamondc FlexNet license checkout failed (-10,32)",
    "cc_tools": "CologneChip p_r crashes (ERangeError, exit 112)",
}


def get_tests() -> list:
    tests = [
        # Issue #192's Python form. The unassigned arm of a conditional
        # Feedback has no drive in VHDL. Native sim reads its initial zero.
        Test(
            "feedback_missing_default_known_issue",
            "known_issues",
            [
                PYPELINE_SIM_DEBUG,
                INST_DIR / "feedback_missing_default_design.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        ),
        # Issue #441. A design global overrides a generated module's identically
        # named callee.
        Test(
            "top_global_shadows_library_known_issue",
            "known_issues",
            [
                PYPELINEC,
                INST_DIR / "top_global_shadows_library_design.py",
                "--comb",
                "--no_synth",
            ],
            needs_out_dir=True,
            expect_fail=True,
        ),
        # Issue #411. A local first assigned inside a runtime if (if/else or ternary) is
        # unknown after the if; native simulation runs both as a mux.
        Test(
            "if_branch_local_known_issue",
            "known_issues",
            [PYPELINEC, INST_DIR / "if_branch_local_design.py", "--comb", "--no_synth"],
            needs_out_dir=True,
            expect_fail=True,
        ),
    ]
    # Issue #411's silent forms: a local assigned a constant in each arm of a
    # runtime if (if/else or ternary), or bound to a constant before an if that
    # assigns it (rebound_*), holds one constant in hardware; native simulation
    # runs the arm taken. pypeline_sim_debug reports MISMATCH.
    for form in (
        "if",
        "ternary",
        "rebound_const",
        "rebound_one_arm",
        "rebound_both_arms",
    ):
        tests.append(
            Test(
                name=f"if_branch_const_{form}_known_issue",
                category="known_issues",
                cmd=[PYPELINE_SIM_DEBUG, INST_DIR / "if_branch_const_design.py",
                     "--sim", "--comb", "--run", "all", "-D", f"FORM={form}"],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # Issue #441's silent forms: the design's names replace an imported module's
    # own in a factory's function (a constant, a callee), a function that reads
    # `context`, a struct method and a factory-made @MAIN. The design's `plain`
    # form is the control.
    for form in ("constant", "callee", "context", "method", "main"):
        tests.append(
            Test(
                name=f"top_global_shadows_module_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "top_global_shadows_module_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # Look-alike plain factory arguments ("1" and 1, a list and a tuple, strings
    # equal after sanitizing) give a factory's struct one canonical name with two
    # identities, and elaboration stops with "Conflicting definitions". Each form
    # stops elaboration, so each has its own registration. Issue #442.
    for form in ("str_int", "list_tuple", "sanitized_str"):
        tests.append(
            Test(
                f"struct_plain_value_alias_{form}_known_issue",
                "known_issues",
                [
                    PYPELINEC,
                    INST_DIR / "struct_plain_value_alias_design.py",
                    "--no_synth",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # A @sim_input's once-per-cycle cache is keyed by the function alone: its
    # calls in one cycle all get the first call's result, whatever their
    # arguments, and a body with Reg state advances only the registers of the
    # call site that ran first. Both forms are reported in one run. Issue #355.
    tests.append(
        Test(
            name="sim_input_cache_key_known_issue",
            category="known_issues",
            cmd=[PYPELINE_SIM, INST_DIR / "sim_input_cache_key_test.py", "--run", "20"],
            expect_fail=True,
        )
    )
    # A module-level struct or array constant, typed by its class or an
    # annotation, used directly in a hardware function does not elaborate:
    # passing K.lanes to a function, writing K or T to a port, indexing T
    # with a signal, or assigning a struct taken from a module-level table by
    # a loop each stop the build. A typed local (`t: uint8_t[2] = T`) works.
    # Native simulation runs the design. Issue #402.
    tests.append(
        Test(
            name="module_compound_const_known_issue",
            category="known_issues",
            cmd=[
                PYPELINEC,
                INST_DIR / "module_compound_const_design.py",
                "--comb",
                "--no_synth",
            ],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # sky130 area estimate/measurement reporting, both operating modes: mode 1
    # (--no_hier_syn --no_sweep) must leave every leaf area-cached, but a
    # primitive whose delay is modeled from measured widths is never
    # synthesized, so its area is never cached and the test exits at mode 1;
    # modes 2 and 3 (measured area, stored measurements) do not run until it is
    # fixed. Issue #393. On XPASS move it back to build_report_device_models.
    tests.append(
        Test(
            name="area_estimate_build_report_test",
            category="known_issues",
            cmd=[INST_DIR / "area_estimate_build_report_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
            expect_fail=True,
        )
    )
    # A path inside an imported helper: the call is labeled with the bare
    # name, the func_name module-prefixed, so attribution never finds the
    # helper and blames the region root around it. Issue #389.
    tests.append(
        Test(
            name="imported_helper_attribution_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "imported_helper_attribution_test.py"],
            expect_fail=True,
        )
    )
    # A function on the failing path that is also used in another AUTO_PIPELINE
    # (`shared`) or outside any (`outside`) gives the sweep no region to grow, so
    # it raises that function's cost everywhere. Issue #496.
    for form in ("shared", "outside"):
        tests.append(
            Test(
                name=f"shared_function_region_{form}_known_issue",
                category="known_issues",
                cmd=[INST_DIR / "shared_function_region_test.py", "--form", form],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # Native sim after a build looks up the build's pipeline placements by
    # instance name, but live elaboration labels a sub-module MAIN's call to a
    # same-module function without the module prefix the build gives it
    # (h[...] vs pl_sub_h[...]), so those placements are dropped. Issue #379.
    tests.append(
        Test(
            name="live_root_submodule_labels_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "live_root_submodule_labels_test.py"],
            expect_fail=True,
        )
    )
    # The C front end's INST_ARRAY connections in the top level
    # (VHDL.WRITE_MULTIMAIN_TOP) loop over unsorted sets, so top.vhd changes
    # with PYTHONHASHSEED: two --no_synth builds, top.vhd compared. Issue #403
    # (the C part of #380).
    tests.append(
        Test(
            name="c_inst_array_order_known_issue",
            category="known_issues",
            cmd=[
                INST_DIR / "top_level_reader_order_test.py",
                INST_DIR / "c_inst_array_order_design.c",
            ],
            expect_fail=True,
        )
    )
    # After the sweep meets timing, a failing trim trial whose path ends at an
    # output port (blamed on MAINs nothing can pipeline) ends the build TIMING
    # NOT MET instead of restoring the passing implementation. Issue #381.
    # About 75 seconds on device_models.
    tests.append(
        Test(
            name="sweep_failed_trim_known_issue",
            category="known_issues",
            cmd=[PYPELINEC, INST_DIR / "sweep_failed_trim_design.py"]
            + SYN_TOOL_ARGS["device_models"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # Factory specializations that differ only inside a numpy array argument
    # over 1000 elements share one identity (numpy's repr elides the middle),
    # so the second elaborates as a DUPLICATE of the first: wrong hardware.
    # Issue #370.
    tests.append(
        Test(
            name="numpy_factory_arg_identity_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "numpy_factory_arg_identity_test.py"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # A pipelined top-level function folding a .latency-derived module value
    # keeps pass 1's entity file in pin-and-confirm pass 2 when the folded
    # constant keeps its width and the slices are replayed: wrong hardware.
    # Issue #369.
    tests.append(
        Test(
            name="latency_constant_entity_reuse_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "latency_constant_entity_reuse_test.py"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # @enum members are emitted into VHDL unchanged. A reserved-word member,
    # and a member hidden by a same-named port of the function using it (VHDL
    # names ignore case), each pass native sim and fail GHDL analysis. One
    # registration per case, so fixing one shows up as an XPASS. Issue #358.
    for case in ("reserved_word", "port_name"):
        tests.append(
            Test(
                name=f"enum_{case}_known_issue",
                category="known_issues",
                cmd=[PYPELINEC, INST_DIR / f"enum_{case}_design.py",
                     "--comb", "--sim", "--cocotb", "--ghdl", "--run", "all"],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # The @enum field of a struct that Python computes is written into VHDL as the
    # member's integer value, and GHDL rejects it. Issue #491.
    for form in ("struct", "field"):
        tests.append(
            Test(
                name=f"computed_struct_enum_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "computed_struct_enum_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # Two names of one scope that become one VHDL name are accepted. Struct
    # fields or global wires that differ only in case: GHDL rejects the record
    # holding both (VHDL names ignore case). Locals, struct fields or global
    # wires equal once made legal VHDL (x and x_): merged into one, so the
    # hardware disagrees with native simulation. Each form parses in process
    # and asserts the elaboration error case-only locals already get. One
    # registration per form, so fixing one shows up as an XPASS. Issue #456.
    for form in (
        "case_fields",
        "case_wires",
        "sanitized_locals",
        "sanitized_fields",
        "sanitized_wires",
    ):
        tests.append(
            Test(
                name=f"vhdl_name_collision_{form}_known_issue",
                category="known_issues",
                cmd=[INST_DIR / "vhdl_name_collision_test.py", "--form", form],
                expect_fail=True,
            )
        )
    # @pipeline_latency(N >= 1) (C: FUNC_LATENCY) on a wire-only body renders a
    # process sensitivity list ending in a dangling comment: illegal VHDL that
    # GHDL rejects. Issue #371.
    tests.append(
        Test(
            name="pipeline_latency_wire_body_known_issue",
            category="known_issues",
            cmd=[PYPELINEC, INST_DIR / "pipeline_latency_wire_body_design.py",
                 "--comb", "--sim", "--cocotb", "--ghdl", "--run", "all"],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # AUTO_FSM and AUTO_COMB_AREA_OPT stop on a constant whose text isn't an integer:
    # the zero of a struct local not written in full (`unwritten`, `branch`), and an
    # enum member (`enum`). `area` is `unwritten` through AUTO_COMB_AREA_OPT. Each
    # stops the build. Issue #493.
    for form in ("unwritten", "branch", "enum", "area"):
        tests.append(
            Test(
                name=f"auto_fsm_constant_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "auto_fsm_constant_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # C float-format conversion (float -> float_5_10_t) is the inline VHDL
    # function resize_float_e_m_t, not an operator: out-of-range values wrap
    # (GHDL), and its logic sits in user function bodies where no delay
    # measurement sees it. Issue #376.
    tests.append(
        Test(
            name="float_format_cast_wraps_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "float_format_cast_test.py", "--check", "values"],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    tests.append(
        Test(
            name="float_format_cast_inline_logic_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "float_format_cast_test.py", "--check", "inline"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # An operator implementation with Reg state, used twice through `/`:
    # elaboration fails with a KeyError on the instance's CLOCK_ENABLE, and
    # native sim gives both uses one register (each is called from the same
    # line of SimVal._dispatch_binary). pypeline_sim_debug.py fails at
    # elaboration, then reports MISMATCH until both are fixed. Issue #414.
    tests.append(
        Test(
            name="stateful_operator_known_issue",
            category="known_issues",
            cmd=[PYPELINE_SIM_DEBUG, INST_DIR / "stateful_operator_design.py",
                 "--sim", "--comb", "--run", "all"],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # scope= registrations: ignored on a plain top-level @hw_func (PARSE_FILE
    # Step 7), a callee shared by a scoped and an unscoped caller is one
    # entity built under whichever came first, and a scoped matcher loses to
    # the exact-type memo of an earlier unscoped lookup of the same types.
    # Issue #385.
    tests.append(
        Test(
            name="scoped_operator_registration_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "scoped_operator_registration_test.py"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # register_inferred_ops(cmp=True) pins the comparisons to INFERRED, which
    # has no lowering for them, so LOGIC.PYPELINE_NO_SW_LIB_GUARD stops the
    # build. A few seconds, --no_synth. Issue #445.
    tests.append(
        Test(
            name="inferred_cmp_pin_known_issue",
            category="known_issues",
            cmd=[
                PYPELINEC,
                INST_DIR / "inferred_cmp_pin_design.py",
                "--comb",
                "--no_synth",
            ],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # A sim_print or sim_assert inside a called function is trimmed with the
    # call: removed when the call's result is unused, merged when two calls
    # have the same inputs. Native simulation runs every call, so the cycle
    # diff fails while either happens. Issue #410.
    tests.append(
        Test(
            name="sim_statement_call_trim_known_issue",
            category="known_issues",
            cmd=[PYPELINE_SIM_DEBUG, INST_DIR / "sim_statement_call_trim_design.py",
                 "--sim", "--comb", "--run", "all"],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # Native simulation and an FPGA start an AUTO_PIPELINE's stage registers at 0.
    # The generated VHDL gives them no initial value, so GHDL reads them as
    # undefined and stops at a sim_assert on the first clock edge. `no_reset` is a
    # pipeline that no reset clears. Issue #487.
    for form in ("valid", "data", "no_reset"):
        tests.append(
            Test(
                name=f"pipeline_stage_initial_value_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "pipeline_stage_initial_value_design.py",
                    "--sim",
                    "--comb",
                    "--cocotb",
                    "--ghdl",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # _elab_compound_init elaborates a string literal inside a struct
    # constructor or a list of rows as an untyped constant, raising
    # NotImplementedError before it can use the char array type. One
    # registration per form: elaboration stops at the first error.
    for form in ("struct", "grid"):
        tests.append(
            Test(
                name=f"char_array_compound_literal_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "char_array_compound_literal_design.py",
                    "--comb",
                    "--no_synth",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # A register's initial value takes the integers in a struct's char_t field for
    # characters. GHDL rejects a string (`text`). A field left out (`left_out`) builds,
    # and starts at 48 ('0') instead of 0. Issue #492.
    for form in ("text", "left_out"):
        tests.append(
            Test(
                name=f"char_field_reg_init_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "char_field_reg_init_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # Issue #439. A whole char grid infers %s, whose to_string accepts only one
    # row. GHDL rejects the call while native simulation prints a list of rows.
    tests.append(
        Test(
            name="sim_print_char_array_grid_known_issue",
            category="known_issues",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "sim_print_char_array_grid_design.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # #416: a wire that only a simulation-only @MAIN reads gets no top-level port, and
    # one that only such a @MAIN drives stops elaboration. The test runs both
    # --no_synth builds before it reports.
    tests.append(
        Test(
            name="sim_only_wire_ports_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "sim_only_wire_ports_test.py"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # A bit slice or a single bit of an array element reaches the scalar-as-array
    # reference path (#362).
    for form in ("high_first", "low_first", "single_bit"):
        tests.append(
            Test(
                name=f"array_element_bit_slice_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "array_element_bit_slice_design.py",
                    "--comb",
                    "--no_synth",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # Native `not` is logical, but VHDL complements all bits of a multi-bit value,
    # so `if not value:` runs its body for a nonzero value too. One registration
    # per form, since each stops at its sim_assert. Issue #482.
    for form in ("value", "condition"):
        tests.append(
            Test(
                name=f"logical_not_multibit_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "logical_not_multibit_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # Hardware keeps only the first comparison of `1 < value < 6`. Issue #482.
    tests.append(
        Test(
            name="chained_comparison_known_issue",
            category="known_issues",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "chained_comparison_design.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # Hardware inverts a plain integer in the smallest type that holds it (`~4` is
    # 3), and native simulation as Python does (-5), so `x & ~4` differs (#485). The
    # hardware is right.
    tests.append(
        Test(
            name="inverted_literal_known_issue",
            category="known_issues",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "inverted_literal_design.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # An omitted typed parameter takes Python's untyped default in native simulation.
    # Issue #486.
    tests.append(
        Test(
            name="typed_parameter_default_known_issue",
            category="known_issues",
            cmd=[
                PYPELINEC,
                INST_DIR / "typed_parameter_default_design.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # `==` on an @enum member, a struct or an array is that Python type's own
    # and returns a bool in native simulation, so `~` of such a comparison is
    # -1 or -2 instead of a one-bit NOT: true in an `if`. The native/GHDL
    # comparison of the printed values differs while the bug is present.
    # Needs GHDL. Issue #444 (SimVal comparisons are fixed).
    tests.append(
        Test(
            name="invert_enum_struct_array_comparison_known_issue",
            category="known_issues",
            cmd=[PYPELINE_SIM_DEBUG,
                 INST_DIR / "invert_enum_struct_array_comparison_design.py",
                 "--sim", "--comb", "--run", "all"],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # --sim --comb --verilator --run all stops with a TypeError in
    # VERILATOR.DO_SIM (args.run is "all"), and the Verilator model ignores
    # sim_finish(). Fails while the crash is present; passes when the run
    # exits 0 by the cycle after sim_finish(). About 40 s. Issue #406.
    tests.append(
        Test(
            name="verilator_run_all_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "verilator_run_all_test.py"],
            expect_fail=True,
            requires=["ghdl", "yosys", "verilator"],
        )
    )
    # Efinity's synthesis retiming (EFINITY.py writes retiming=1) moves a
    # timing top's output register back through mask_and_add's adder, so on
    # Trion T8F81 the 32-bit mask_and_add measures less than its adder alone.
    # The wrapper compares the two "Path delay" lines, from an empty delay
    # cache of its own; exit 2 (no Efinity, a failed build) is not this bug,
    # so read the log for the FAIL line. About 1 min. Issue #447.
    tests.append(
        Test(
            name="efinity_retiming_timing_top_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "efinity_retiming_timing_top_test.py"],
            needs_out_dir=True,
            expect_fail=True,
            syn_tool="efinity",
        )
    )
    # The timing top of a 64-bit operator has 193 port bits. GateMate's p_r
    # gives each a package pin, the CCGM1A1 has 144, and the build fails with
    # "Pin count to high". At 32 bits the same design builds for the iCE40
    # UP5K, whose timing tops lose their ports
    # (synth_open_tools:ice40_wide_operator_ports_test). Needs Yosys and p_r:
    # without them the build also fails, so read the operator's log for that
    # line. About 10 s. Issue #446.
    tests.append(
        Test(
            name="gatemate_wide_operator_ports_known_issue",
            category="known_issues",
            cmd=[
                PYPELINEC,
                INST_DIR / "ice40_wide_operator_ports_test.py",
                "--comb",
                "-D",
                "DEVICE=CCGM1A1",
                "-D",
                "BITS=64",
            ],
            needs_out_dir=True,
            expect_fail=True,
            syn_tool="cc_tools",
        )
    )
    # A space in the output directory path: the VHDL file list is one string
    # of paths separated by spaces, so its readers name files that don't exist
    # ("vhdl_files.txt references a missing file"). One registration per way
    # the space gets there: --out_dir (built and simulated through GHDL, about
    # 10 s) and, without --out_dir, a design file name with a space, which
    # names the default output directory. Issue #451.
    for form, requires in (("out_dir", ["ghdl"]), ("default_out_dir", [])):
        tests.append(
            Test(
                name=f"space_in_path_{form}_known_issue",
                category="known_issues",
                cmd=[INST_DIR / "space_in_path_test.py", "--form", form],
                needs_out_dir=True,
                expect_fail=True,
                requires=requires,
            )
        )
    # (native_bit_store_known_issue was here while native sim raised on a
    # bit-slice assignment, x[hi:lo] = v (#408). Fixed: it is
    # native_vs_vhdl_sim's bit_store_test.py, which also covers the
    # single-bit store, x[i] = v, that stopped elaboration (#362).)
    # (operator_library_predicate_never_fires_known_issue was here while
    # SYN._IS_PYPELINE_OPERATOR_LIBRARY_CODE, meant to put operator-library
    # delays in the name-keyed cache/delay, never fired (#364). The predicate
    # is removed: those synthesis runs are reused by their exact inputs
    # instead, see SYN.LOGIC_PATH_DELAY_IS_CACHEABLE.)
    # (pdw_tb was here while Path B's delay line was misaligned. That is
    # fixed -- make_delay_line is now self-timed off the FSM's gate_advance --
    # so it lives in native_sim_tests.py as a normal passing test.)
    # (global_wire_nested_split_known_issue was here while the multi-writer
    # overlap check misread a soft_cmp_prefix helper as a second whole-wire
    # writer of Global Output 'combined'. That no longer reproduces, so
    # global_wire_nested_split_test.py is back in synth_tests.py as a normal
    # --comb entry.)
    # Per-SYN_TOOL sweep matrix entries whose backend cannot run here. Same
    # design and goal as the synth_<tool> entries in synth_tests.py; only the
    # category and expect_fail differ. See SWEEP_FLOAT32_BLOCKED above.
    from synth_tests import SWEEP_FLOAT32_MHZ

    for tool, why in SWEEP_FLOAT32_BLOCKED.items():
        tests.append(
            Test(
                name=f"sweep_float32_{tool}_known_issue",
                category="known_issues",
                cmd=[PYPELINEC, INST_DIR / "sweep_float32_test.py",
                     "-D", f"SWEEP_FLOAT32_MHZ={SWEEP_FLOAT32_MHZ[tool]}"]
                + SYN_TOOL_ARGS[tool],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # A local has one type, and a declaration executed again starts it fresh
    # (issues_inventory.md#issue-425).
    # A struct declared again in an unrolled loop keeps the previous iteration's
    # fields in hardware; an unannotated local bound to a wider value keeps the
    # wider value in native simulation. One native/GHDL comparison per form,
    # each asserting the intended answer. The scalar forms pass, in
    # native_vs_vhdl_sim's local_scalar_zero_test.py.
    for form in ("fresh_struct", "wider_value"):
        tests.append(
            Test(
                f"local_one_type_{form}_known_issue",
                "known_issues",
                [
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "local_one_type_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
                requires=["ghdl"],
            )
        )
    # The same entry's forms that should stop elaboration with an error naming
    # the local and both types. The fix is an error, so exit status can't tell
    # it from the bug: the module asserts each message in process.
    tests.append(
        Test(
            "local_one_type_errors_known_issue",
            "known_issues",
            [INST_DIR / "local_one_type_test.py"],
            expect_fail=True,
        )
    )
    # #359: a value of another type written to an array or struct target (an
    # array of another length, or a plain integer) passes elaboration, and
    # GHDL or VHDL generation stops. Each form should be an elaboration error
    # naming the target and its type; the fix is an error, so the module
    # asserts each message in process (issues_inventory.md#issue-359).
    tests.append(
        Test(
            "compound_target_type_known_issue",
            "known_issues",
            [INST_DIR / "compound_target_type_test.py"],
            expect_fail=True,
        )
    )
    # Scoped operator registrations are keyed by id(scope) and outlive the
    # scope function, so a later function at the same address inherits them
    # (#436, issues_inventory.md#issue-436). Fails on the stale id on every
    # run.
    tests.append(
        Test(
            "scoped_registration_id_reuse_known_issue",
            "known_issues",
            [INST_DIR / "scoped_registration_id_reuse_test.py"],
            expect_fail=True,
        )
    )
    # #436 seen from AUTO_COMB_DELAY_OPT: a function at a dead scope's address
    # is reported "scoped operator implementations retained" and not optimized,
    # so the file's family and repeat-parse checks pass or fail from run to run
    # with memory layout (the checkout's location, the output root, how the test
    # is started): XFAIL or XPASS while #436 is open, XPASS on every run once it
    # is fixed. scoped_registration_id_reuse_known_issue fails on every run and
    # is the one to check. Once #436 is fixed, register the file in
    # elab_introspect again as auto_comb_delay_opt_test.
    tests.append(
        Test(
            "auto_comb_delay_opt_known_issue",
            "known_issues",
            [INST_DIR / "auto_comb_delay_opt_test.py"],
            expect_fail=True,
        )
    )
    # A module whose port halves come from two make_stream_interface(T) calls
    # with one T pairs at decoration and in Inst[f] (by type name), but an
    # interface function instantiating it rejects it ("mixes two different
    # interfaces"): callee_ports compares the interfaces by identity. The test
    # asserts one rule: rejected at decoration, or composed and simulated.
    # Issue #455.
    tests.append(
        Test(
            name="interface_func_twin_interface_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "interface_func_twin_interface_test.py"],
            expect_fail=True,
        )
    )
    # Issue #488. An interface function strips the whitespace out of each call
    # argument and return value: a string loses its spaces, `not v` becomes `notv`,
    # and a comment inside an argument swallows the rest of it. One registration per
    # form, since each stops the run its own way. Native sim runs the same generated
    # source as elaboration, so it shows the bug.
    for form in ("string", "not", "comment", "return"):
        tests.append(
            Test(
                name=f"interface_func_argument_spaces_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "interface_func_argument_spaces_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # Issue #481. INTRF_ASSIGN called as pypeline.INTRF_ASSIGN or through a renamed
    # import elaborates between ports, but native simulation doesn't rewrite it.
    # Between global wires, the module-qualified call also stops elaboration.
    for name, form, args in (
        ("module_qualified", "port", ["--sim", "--comb", "--run", "all"]),
        ("module_qualified_wire", "wire", ["--comb", "--no_synth"]),
        ("renamed", "renamed", ["--sim", "--comb", "--run", "all"]),
    ):
        tests.append(
            Test(
                name=f"intrf_assign_{name}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "intrf_assign_module_qualified_design.py",
                    *args,
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # A plain Python helper's call inside an expression, or as an annotated
    # local's value, is elaborated as a hardware function and stops the build;
    # it folds only as the whole value of an untyped local or as an `if`
    # condition. Native simulation runs every form. One registration per form,
    # since the first stops the build. Issue #458.
    for form in ("typed_add", "cast", "typed_local", "return", "hw_func_arg"):
        tests.append(
            Test(
                name=f"helper_in_expression_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "helper_in_expression_design.py",
                    "--comb",
                    "--no_synth",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # native_sim registrations that run pypelinec with no --out_dir write into
    # the directory run_all.py started from: pdw_tb leaves a
    # pipelinec_output_* folder there on every run. Checks the registrations,
    # without running them. Issue #459.
    tests.append(
        Test(
            name="native_sim_output_dir_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "native_sim_output_dir_test.py"],
            expect_fail=True,
        )
    )
    # A stateful function in a ternary arm or `and`/`or` operand that Python
    # skips advances in hardware anyway. Issue #460.
    tests.append(
        Test(
            name="stateful_unselected_operand_known_issue",
            category="known_issues",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "stateful_in_unselected_operand_design.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            expect_fail=True,
            requires=["ghdl"],
        )
    )
    # A field of a hardware function's result, `make_pair(x).y`, fails to
    # elaborate wherever make_pair is defined; native simulation runs it. Issue
    # #71; inst/later_callee_test.py's other forms (native_vs_vhdl_sim) check
    # #463's fix.
    tests.append(
        Test(
            name="later_callee_field_known_issue",
            category="known_issues",
            cmd=[
                PYPELINEC,
                INST_DIR / "later_callee_test.py",
                "--comb",
                "--no_synth",
                "-D",
                "FORM=field",
            ],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # Issue #477. Native simulation of a function with a typed local stops with a
    # NameError when the function calls one defined after it: the rewritten
    # function runs with a copy of its module's globals, taken before the
    # later function is defined. Elaboration builds the same design
    # (elab:later_callee_typed_local).
    tests.append(
        Test(
            name="later_callee_typed_local_native_known_issue",
            category="known_issues",
            cmd=[
                PYPELINEC,
                INST_DIR / "later_callee_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
                "-D",
                "FORM=typed_local",
            ],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # Issue #477's other forms: each kind of function native simulation rewrites,
    # using a name bound below it. `rebound` runs with the name's old value and
    # fails its sim_assert; the others stop with a NameError, so each form has its
    # own registration. GHDL runs every form.
    for form in (
        "main",
        "loop",
        "element",
        "method",
        "wire",
        "constant",
        "rebound",
    ):
        tests.append(
            Test(
                name=f"native_later_name_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "native_later_name_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # Elaboration-only failures; native simulation runs each design. One
    # registration per form, since the first failure stops the build. Issues
    # #464 (constructor at a runtime index).
    for name, design, forms in (
        ("ctor_var_index_write", "ctor_var_index_write", (None,)),
    ):
        for form in forms:
            tests.append(
                Test(
                    name="_".join(filter(None, (name, form, "known_issue"))),
                    category="known_issues",
                    cmd=[
                        PYPELINEC,
                        INST_DIR / f"{design}_design.py",
                        "--comb",
                        "--no_synth",
                        *(["-D", f"FORM={form}"] if form else []),
                    ],
                    needs_out_dir=True,
                    expect_fail=True,
                )
            )
    # Issue #472. A clock the tool returns no same-clock path for gets neither
    # a PASS nor a FAIL line and the build still succeeds: here a 50 MHz clock
    # whose only register samples another clock's. Quartus does the same to a
    # clock made by logic, whose create_clock it ignores (#137).
    tests.append(
        Test(
            name="untimed_clock_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "untimed_clock_test.py"],
            needs_out_dir=True,
            expect_fail=True,
            syn_tool="open_tools",
        )
    )
    # Issue #494. Quartus and Efinity write a MAIN's port register as
    # ENTITY_PORT_output_reg.field, and the report's name keeps only the field.
    tests.append(
        Test(
            name="port_register_name_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "port_register_name_test.py"],
            expect_fail=True,
        )
    )
    # Issue #495. Efinity rejects `create_clock -add`, so it constrains no clock
    # and reports timing against its own 1 ns default.
    tests.append(
        Test(
            name="efinity_clock_goal_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "efinity_clock_goal_test.py"],
            needs_out_dir=True,
            expect_fail=True,
            syn_tool="efinity",
        )
    )
    # Issue #475. A struct method that reads context.clock, used on two clocks:
    # the build stops, or both clocks silently share the first one's instance.
    # One registration per form, since each fails its own way.
    for form in ("read", "write", "helper", "func", "method", "factory"):
        tests.append(
            Test(
                name=f"method_context_clock_{form}_known_issue",
                category="known_issues",
                cmd=[INST_DIR / "method_context_clock_test.py", form],
                expect_fail=True,
            )
        )
    # Issue #476. Raw-mode native sim (SIM_RAW_INTS) hands a hardware function's
    # string argument or result on as a Python string, so comparing an element
    # is silently false; strict, loose and the hardware convert it.
    tests.append(
        Test(
            name="raw_mode_string_arg_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "raw_mode_string_arg_test.py"],
            expect_fail=True,
        )
    )
    # Issue #419. Native sim doesn't scan a module imported only with
    # `from module import name`: its reset is "bound to no wire" (reset), its
    # wire has no value to read (wire), and its global instance never runs
    # (inst). -D BY_NAME=0 imports the module itself and passes.
    for form in ("reset", "wire", "inst"):
        tests.append(
            Test(
                name=f"import_by_name_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "import_by_name_design.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # Issue #479. `**ins: ins_t`, for one input port per field of a struct:
    # elaboration doesn't know the name (elaborate), and native sim runs it as
    # plain Python, without converting the values to their types (convert).
    for form, args in (
        ("elaborate", ["--comb", "--no_synth"]),
        ("convert", ["--sim", "--comb", "--run", "all"]),
    ):
        tests.append(
            Test(
                name=f"separate_input_ports_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "separate_input_ports_design.py",
                    *args,
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # A module-level object that answers every attribute name, as unittest.mock's
    # do, ends elaboration in a RecursionError: the search for struct types
    # follows its `_elem_ctype` forever. The object is in a module that the
    # design imports a name from (import) or in the design itself (object).
    for form in ("import", "object"):
        tests.append(
            Test(
                name=f"module_level_mock_{form}_known_issue",
                category="known_issues",
                cmd=[
                    PYPELINEC,
                    INST_DIR / "module_level_mock_design.py",
                    "--comb",
                    "--no_synth",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
                expect_fail=True,
            )
        )
    # --comb --fmax prints a warning instead of the highest clock with a tool
    # whose reports have a delay and no frequency. About 10 s on sky130.
    tests.append(
        Test(
            name="fmax_without_frequency_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "fmax_without_frequency_test.py"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    # Issue #499. A Gowin --pins build judges only the synthesis estimate, so it
    # leaves a bitstream with no routed timing read. Needs no Gowin license: the
    # test stands in for gw_sh.
    tests.append(
        Test(
            name="gowin_pins_routed_timing_known_issue",
            category="known_issues",
            cmd=[INST_DIR / "gowin_pins_routed_timing_test.py"],
            needs_out_dir=True,
            expect_fail=True,
        )
    )
    return tests


if __name__ == "__main__":
    sys.exit(
        main(get_tests, "PipelineC pypeline known-issue (expected-to-fail) reproducers.")
    )
