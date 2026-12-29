#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Native (Python-only) simulation tests -- no VHDL/GHDL involved. See
native_vs_vhdl_sim_tests.py for the self-checking designs that ALSO run
through real cocotb+GHDL, with the two sims' sim_print(debug=True) output
diffed cycle by cycle.

Run standalone: python3 native_sim_tests.py [-j N]
"""

import sys

from common import (
    EXAMPLES_PYPELINE_DIR,
    INST_DIR,
    NO_TIMEOUT_S,
    PYPELINEC,
    PYPELINE_SIM,
    Test,
    main,
    riscv_gcc,
)

from riscv.isa_tests import ISA_TESTS, TRAP_ISA_TESTS
from riscv.configurations import TABLES

# fmt: off
PLAIN_PYTHON_TEST_FILES = [
    # Direct calls check enum, guarded and indexed match cases.
    "match_test.py",
    # Raw RV32I encodings, including reserved fields before trap-side write cancellation.
    "riscv_decode_legality_test.py",
    "stream_auto_pipeline_test.py",
    "stream_ii1_throughput_test.py",
    "auto_pipeline_test.py",
    "auto_pipeline_fixed_latency_sim_test.py",
    "auto_fsm_test.py",
    "stream_auto_fsm_test.py",
    "stream_multi_cycle_test.py",
    "stream_auto_multi_cycle_test.py",
    "float32_add_test.py",
    "float_ops_test.py",
    "fixed_point_test.py",
    "cordic_test.py",
    "lut_nco_test.py",
    "lut_atan2_test.py",
    "log2_db_test.py",
    "pypeline_test.py",
    "sim_loop_reg_state_test.py",
    "reg_init_test.py",
    "reg_bitwise_mask_test.py",
    "struct_ctor_narrow_test.py",
    "cast_test.py",
    "cast_interface_test.py",
    "cast_hw_func_test.py",
    "reg_undefined_width_test.py",
    "feedback_reeval_test.py",
    "reg_aug_assign_test.py",
    # The bit-store rewrite (Rule 7) leaves a list local's subscript store
    # as Python, and a bit store into an array element is a clear error;
    # its @MAINs are the native_vs_vhdl_sim entry.
    "bit_store_test.py",
    "bit_math_test.py",
    "vhdl_text_test.py",
    "fifo_test.py",
    "stream_fifo_test.py",
    "valid_join_test.py",
    "self_timed_factory_test.py",
    "skid_buffer_test.py",
    "stream_perf_test.py",
    # Excluded occupancy probes remain no-ops before/after sim reset (#399).
    "stream_perf_disabled_occupancy_test.py",
    "ram_test.py",
    "stream_ram_test.py",
    "axis_test.py",
    "dwidth_converter_test.py",
    "axis_byte_stream_test.py",
    "func_wires_test.py",
    "pipeline_latency_test.py",
    "factory_arg_port_annotation_test.py",
    "live_root_default_ops_test.py",
    "if_test.py",
    "enum_test.py",
    "char_array_test.py",
    "sim_print_test.py",
    "sim_assert_finish_test.py",
    "hooks_test.py",
    "type_bytes_test.py",
    "type_bytes_sw_test.py",
    "host_types_test.py",
    "serdes_test.py",
    "type_byte_stream_test.py",
    "axis_max_len_limiter_test.py",
    "type_axis_test.py",
    "sim_model_test.py",
    "array_2d_order_test.py",
    "pylist_value_context_test.py",
    "fir_test.py",
    "fir_decim_test.py",
    "fir_interp_test.py",
    "magnitude_test.py",
    "dc_block_test.py",
    "moving_avg_test.py",
    "interface_test.py",
    "interface_func_test.py",
    "interface_func_loop_test.py",
    "interface_boundary_test.py",
    "interface_array_port_test.py",
    "interface_mixing_rules_test.py",
    "interface_hw_func_pairing_error_test.py",
    "soft_ops_test.py",
    # Every write to a global wire is cast to the wire's type: `~q` of a
    # comparison, a list of ints packed at the element width, wrap on a wider
    # value or `+=`, unpacking into leaves of different types.
    "native_invert_compare_wire_test.py",
    # A struct built with _replace() or _make() has its fields typed like one
    # built with the constructor, on a wire, in a typed local and in a Reg.
    "native_struct_replace_cast_test.py",
    # @struct and @interface field types postponed by
    # `from __future__ import annotations` are the types they name (issue #462).
    "struct_postponed_annotations_test.py",
    # A store through an untyped local casts, raises and copies as the same
    # store through a typed local does (issue #438).
    "untyped_compound_store_forms_test.py",
]
# fmt: on


def get_tests() -> list:
    tests = [
        Test(
            name=filename[: -len(".py")],
            category="native_sim",
            cmd=[INST_DIR / filename],
        )
        for filename in PLAIN_PYTHON_TEST_FILES
    ]
    tests.append(
        Test(
            name="global_wires_sim_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "global_wires_sim_test.py", "--run", "10"],
        )
    )
    tests.append(
        Test(
            name="untyped_compound_store_test",
            category="native_sim",
            cmd=[
                PYPELINE_SIM,
                INST_DIR / "untyped_compound_store_test.py",
                "--run",
                "all",
            ],
        )
    )
    # The pico-ice i2s_rx_eth_tx example's blocks (single clock; the example's
    # async FIFO is not in either chain). The ADC model decodes into the sample
    # pairs the I2S MAC receives, including a negative one.
    tests.append(
        Test(
            name="i2s_mac_rx_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "i2s_mac_rx_test.py", "--run", "6000"],
        )
    )
    # Pin timing and two independent UART loopbacks at small divisors.
    tests.append(
        Test(
            name="uart_loopback_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "uart_loopback_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
        )
    )
    # The bytes of the frames the example sends, sample pair to RMII dibits: a
    # device on the other end decodes them and cannot change.
    tests.append(
        Test(
            name="eth_8_tx_frame_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "eth_8_tx_frame_test.py", "--run", "4000"],
        )
    )
    # Instance identity is arithmetic-mode independent.  Strict mode is
    # covered by the native-vs-GHDL compares (and, for loops, the direct
    # sim_call regression above); exercise loose mode and the raw-int wrapper
    # through the multi-MAIN clock-cycle runner as well.
    for stem, modes in (
        # One register bank per loop iteration.
        ("sim_loop_reg_state", ("loose", "raw")),
        # One state per instance that only a stateless caller tells apart
        # (issue #382).
        ("stateless_caller_sim_state", ("loose", "raw")),
        # `Feedback[X_if_t]` parts of ports, wires, instances and FIFO ends.
        ("reversed_interface", ("loose", "raw")),
    ):
        for mode in modes:
            tests.append(
                Test(
                    name=f"{stem}_{mode}_test",
                    category="native_sim",
                    cmd=[
                        PYPELINE_SIM,
                        INST_DIR / f"{stem}_test.py",
                        "--run",
                        "all",
                        "--mode",
                        mode,
                    ],
                )
            )
    # Augmented assignment through the multi-evaluation clock runner
    # (convergence loop + final pass): a `reg[i] += 1` must not reach the
    # committed register before the clock edge.
    tests.append(
        Test(
            name="reg_aug_assign_convergence_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "reg_aug_assign_test.py", "--run", "all"],
        )
    )
    # Raw mode (SIM_RAW_INTS) drops the casts, not the zero-init of bare
    # locals or the whole-value field and element writes (issue #415).
    tests.append(
        Test(
            name="raw_mode_compound_local_test",
            category="native_sim",
            cmd=[INST_DIR / "raw_mode_compound_local_test.py"],
        )
    )
    # @MAIN arguments are undriven top-level input ports: native sim passes
    # typed zeros (it used to call every MAIN with no arguments and crash).
    tests.append(
        Test(
            name="main_args_sim_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "main_args_sim_test.py", "--run", "all"],
        )
    )
    # In-design stream performance probes under the real multi-MAIN runner:
    # MAIN-qualified tap names, one count per cycle through Feedback[T]
    # convergence, and the bottleneck verdict (checked in its @final hook).
    tests.append(
        Test(
            name="stream_perf_probe_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "stream_perf_probe_test.py",
                "--sim",
                "--comb",
                "--run",
                "200",
            ],
            needs_out_dir=True,
        )
    )
    # A complete stream performance testbench (PhaseRunner, converged AXIS
    # source/sink, probed FIFO + skid buffer), checked in its @final hook.
    tests.append(
        Test(
            name="stream_perf_tb_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "stream_perf_tb_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
        )
    )
    # pypelinec --sim --comb --wave on waves_design.py: every port, Wire,
    # return, sim_wave signal and probe at every cycle time, the clock and the
    # sim_finish() end time; standalone pypeline_sim.py writes the same VCD.
    # The FST variant reads the vcd2fst result back through fst2vcd.
    tests.append(
        Test(
            name="waves_native_vcd",
            category="native_sim",
            cmd=[INST_DIR / "waves_test.py", "--variant", "native_vcd"],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="waves_native_fst",
            category="native_sim",
            cmd=[INST_DIR / "waves_test.py", "--variant", "native_fst"],
            needs_out_dir=True,
            requires=["vcd2fst", "fst2vcd"],
        )
    )
    # An interface function feeds back a plain value used before the call that
    # produces it: the running sum it gives (issue #454). The elab test of the
    # same name runs the elaboration form.
    tests.append(
        Test(
            name="interface_func_plain_loop_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "interface_func_plain_loop_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="sim_model_convergence_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "sim_model_test.py", "--run", "20"],
        )
    )
    tests.append(
        Test(
            name="fifo_sim_model_convergence_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "fifo_sim_model_test.py", "--run", "16"],
        )
    )
    # make_ram's model shares one memory list between evaluations; this runs a
    # RAM accumulator closed through wires so every cycle re-evaluates it with
    # stale inputs, and checks each write still lands exactly once.
    tests.append(
        Test(
            name="ram_sim_model_convergence_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "ram_sim_model_test.py", "--run", "30"],
        )
    )
    tests.append(
        Test(
            name="pipelinec_native_sim_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "global_wires_sim_test.py",
                "--sim",
                "--comb",
                "--run",
                "10",
            ],
        )
    )
    tests.append(
        Test(
            name="wire_discovery_passthrough_sim_test",
            category="native_sim",
            cmd=[
                PYPELINE_SIM,
                INST_DIR / "wire_discovery_passthrough_sim_test.py",
                "--run",
                "3",
            ],
        )
    )
    tests.append(
        Test(
            name="wire_discovery_passthrough_native_sim_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "wire_discovery_passthrough_sim_test.py",
                "--sim",
                "--comb",
                "--run",
                "3",
            ],
        )
    )
    tests.append(
        Test(
            name="sim_output_direct_wire_test",
            category="native_sim",
            cmd=[
                PYPELINE_SIM,
                INST_DIR / "sim_output_direct_wire_test.py",
                "--run",
                "20",
            ],
        )
    )
    tests.append(
        Test(
            name="sim_input_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "sim_input_test.py", "--run", "25"],
        )
    )
    tests.append(
        Test(
            # A @MAIN over @sim_input (stimulus) and over @sim_output (checker,
            # and a MAIN(fn, name=) finisher) around one hardware @MAIN: each
            # sim-only MAIN runs once per cycle, in registration order.
            name="sim_only_main_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "sim_only_main_test.py", "--run", "20"],
        )
    )
    tests.append(
        Test(
            # sim_print, a failing sim_assert, a @sim_output call and
            # sim_finish() in a @sim_input body all take effect, though the
            # body runs from a convergence pass.
            name="sim_input_sim_statements_test",
            category="native_sim",
            cmd=[
                PYPELINE_SIM,
                INST_DIR / "sim_input_sim_statements_test.py",
                "--run",
                "20",
            ],
        )
    )
    tests.append(
        Test(
            # Reg state in @sim_output/@sim_input bodies: per call site, @hw_func
            # instance and loop iteration, once per cycle, held when a call is
            # skipped, and reset by the calling MAIN's policy.
            name="sim_only_reg_state_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "sim_only_reg_state_test.py", "--run", "20"],
        )
    )
    tests.append(
        Test(
            # dsp/fir_tb.py testbench-library end-to-end (@sim_input driver +
            # @sim_output checker); --run must exceed both tbs' deadlines.
            name="fir_sim_tb_test",
            category="native_sim",
            cmd=[PYPELINE_SIM, INST_DIR / "fir_sim_tb_test.py", "--run", "1400"],
        )
    )
    # The dsp/ library's worked examples, run as tests. They are demos first --
    # each is cited by name in include/pypeline/dsp/pypeline_dsp_guide.md, and
    # the library's real unit tests live in inst/ (magnitude_test.py,
    # dc_block_test.py, fir_test.py, ...) -- but running them here is what
    # keeps a documented example from rotting unnoticed. The dsp_tb.py three
    # each drive two @MAINs (elastic + valid_only), and the fir_tb.py three one
    # each, so --run must exceed every tb's own deadline; each count is the one
    # in that file's own "Run the simulation:" line.
    DSP_DIR = EXAMPLES_PYPELINE_DIR / "dsp"
    for fname, run_n in [
        ("magnitude_tb.py", 1000),
        ("dc_block_tb.py", 4000),
        ("moving_avg_tb.py", 3000),
        ("fir_lowpass_tb.py", 2400),
        ("fir_decim_tb.py", 1800),
        ("fir_interp_tb.py", 1600),
    ]:
        tests.append(
            Test(
                name=fname[: -len(".py")],
                category="native_sim",
                cmd=[
                    PYPELINEC,
                    DSP_DIR / fname,
                    "--sim",
                    "--comb",
                    "--run",
                    str(run_n),
                ],
            )
        )
    # docs/README.md's getting-started examples, for the same reason. Each run
    # count is the one in that file's README command (pipeline.py has none, and
    # its @MAIN arguments read as zero here, so 2 cycles just checks it runs).
    for fname, run_n in [
        ("blink.py", 3),
        ("counter.py", 3),
        ("fsm.py", 7),
        ("pipeline.py", 2),
        ("stream_pipeline.py", 20),
    ]:
        tests.append(
            Test(
                name=f"example_{fname[: -len('.py')]}_sim",
                category="native_sim",
                cmd=[
                    PYPELINEC,
                    EXAMPLES_PYPELINE_DIR / fname,
                    "--sim",
                    "--comb",
                    "--run",
                    str(run_n),
                ],
                needs_out_dir=True,
            )
        )
    # PDW project: the suite's only PDW test, the most current whole design.
    # Its block-level tests (examples/pypeline/dsp/pdw/*_test.py, *_tb.py) run
    # by hand; see that directory's README. Top-level testbench (top.py) -- exact
    # golden model of the WHOLE pipeline, pulse_gen -> pulse_detect -> pulse_measure -> pulse_extract,
    # across eight pulse settings: released ones, two that Path A never
    # detects, two that it detects and the engine then rejects (glitch and
    # CW), and an LFM chirp. Also the acceptance test for Path B's
    # sample-exact delay-line alignment, for every measured field (frequency,
    # dB power, noise floor, PRI) against a bit-exact model, and -- since every
    # top-level port is now a flattened AXI-Stream -- for the control-frame
    # write path, both record serializers and the released-packet broadcast.
    tests.append(
        Test(
            name="pdw_tb",
            category="native_sim",
            # The longest single test in the suite. Its category is
            # second-to-last in run_all.py's order, so without this it starts
            # once nearly everything else has been submitted and lands in the
            # tail. Once measured at 1435 s; with native sim executing
            # matcher-registered soft operators by default it measured
            # ~523 ms/cycle alone (~148 with PYPELINE_SIM_SOFT_OPS=none) and
            # reached only 5846 of its 7323 cycles in 7200 s under run_all -j 5
            # (~1.23 s/cycle, ~9000 s projected; those figures are for the
            # cordic atan2, this runs the default rom). It once ran past a
            # 4-hour timeout on a loaded machine, so it has none: it ends
            # itself (sim_finish or its deadline assert, below).
            long_pole=True,
            timeout=NO_TIMEOUT_S,
            cmd=[
                PYPELINEC,
                EXAMPLES_PYPELINE_DIR / "dsp" / "pdw" / "pdw_tb.py",
                "--sim",
                "--comb",
                # Ends itself: sim_finish() once every output has arrived, or
                # its deadline assert; its @final hook checks the run finished
                "--run",
                "all",
                # The design's default PDW_ATAN2_METHOD (rom)
            ],
        )
    )
    # @initial/@final hooks around a --sim --comb run, through the driver
    # (build variants: elab_tests.py, build_report_tests.py)
    tests.append(
        Test(
            name="hooks_order_native_comb",
            category="native_sim",
            cmd=[INST_DIR / "hooks_order_test.py", "--variant", "native_comb"],
            needs_out_dir=True,
        )
    )
    # Self-checking sim_assert/sim_finish designs -- no external Python
    # sim_call/assert harness needed. Same source files are also registered in
    # native_vs_vhdl_sim_tests.py, where the native and cocotb+GHDL sims are
    # run together and their debug output diffed cycle by cycle.
    tests.append(
        Test(
            name="self_check_counter_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_counter_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="self_check_fifo_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_fifo_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="self_check_stream_auto_pipeline_ii1_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_stream_auto_pipeline_ii1_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="self_check_ram_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_ram_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="self_check_loop_unpack_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_loop_unpack_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    # AUTO_FSM in --comb mode: the call site is still the combinational
    # passthrough (latency 0), so this also proves the self-checking testbench
    # is latency-agnostic -- the same source is correct whether the FSM is
    # scheduled or not, which is what lets it be reused unchanged in both of
    # native_vs_vhdl_sim_tests.py's entries (--comb and full-build).
    tests.append(
        Test(
            name="self_check_auto_fsm_comb_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_auto_fsm_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    # Same reasoning as self_check_auto_fsm_comb_test above, one layer up: the
    # make_stream_auto_fsm wrapper's handshake never reads .latency, so the
    # same source is correct whether the FSM underneath it is scheduled or
    # still the --comb passthrough -- reused unchanged in both of
    # native_vs_vhdl_sim_tests.py's entries below.
    tests.append(
        Test(
            name="self_check_stream_auto_fsm_comb_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_stream_auto_fsm_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="self_check_bit_math_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "self_check_bit_math_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="struct_ctor_positional_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "struct_ctor_positional_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="global_wire_partial_field_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "global_wire_partial_field_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="global_wire_read_write_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "global_wire_read_write_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    tests.append(
        Test(
            name="global_wire_split_driver_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "global_wire_split_driver_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    # Flattened-leaf semantics probes added by the multi-writer review pass:
    # cross-writer readback, 3-writer nested struct splits, hierarchy-buried
    # writers, conditionally (clock-enable style) driven fields, and
    # constant-index array element splits. Each also runs through real GHDL in
    # native_vs_vhdl_sim_tests.py so native sim and hardware are held to the same
    # golden behavior.
    for fname in [
        "global_wire_readback_test.py",
        "global_wire_nested_split_test.py",
        "global_wire_hier_writer_test.py",
        "global_wire_cond_driver_test.py",
        "global_wire_array_split_test.py",
        "global_wire_dynamic_index_write_test.py",
    ]:
        tests.append(
            Test(
                name=fname[: -len(".py")],
                category="native_sim",
                cmd=[
                    PYPELINEC,
                    INST_DIR / fname,
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                ],
            )
        )
    # Global FIFOs, Fifo[T]: order and backpressure through each initializer
    # kind (global_fifo, global_sync_fifo, make_stream_fifo, make_skid_buffer)
    # and a FIFO declared in an imported module.
    tests.append(
        Test(
            name="global_fifo_sim_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "global_fifo_sim_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    # Global instances, Inst[f]: a combinational instance with two drivers
    # and two readers, two instances of one stateful function, a skid buffer
    # instance under backpressure, an AUTO_PIPELINE(f, latency=2) instance and
    # an imported module's instance.
    tests.append(
        Test(
            name="global_inst_sim_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "global_inst_sim_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
        )
    )
    # Native sim refuses @MAINs that name more than one rate (#354), through
    # pypeline_sim.py and pypelinec --sim --comb; a bare MAIN still simulates.
    tests.append(
        Test(
            name="multi_rate_sim_refusal_test",
            category="native_sim",
            cmd=[INST_DIR / "multi_rate_sim_refusal_test.py"],
        )
    )
    # The native reset timeline under pypeline_sim.py: the cycle-0 pulse of a
    # reset pin, no pulse for a Python-driven one, a reset Wire from its
    # logic, an unchanged reset-free timeline, sim_call with resets off, and
    # the error for a Reg[T, RESET] in a simulation-only MAIN with no reset.
    tests.append(
        Test(
            name="reset_sim_timeline_test",
            category="native_sim",
            cmd=[INST_DIR / "reset_sim_timeline_test.py"],
        )
    )
    # @MAINs made in code under pypeline_sim.py: lanes from one factory keep
    # their own registers, wire elements and FIFO model state; duplicate MAIN
    # names stop the run; the multi-rate refusal names made MAINs; MAIN() in a
    # sim hook is an error.
    tests.append(
        Test(
            name="factory_main_sim_test",
            category="native_sim",
            cmd=[INST_DIR / "factory_main_sim_test.py"],
        )
    )
    # Two factory-made lanes calling one @pipeline_latency helper from one
    # source line, with build timing that differs per lane: each lane's call
    # dispatches to its own stage graph (by its MAIN's root frame).
    tests.append(
        Test(
            name="factory_main_pipeline_latency_test",
            category="native_sim",
            cmd=[INST_DIR / "factory_main_pipeline_latency_test.py"],
        )
    )
    # One deadline-checked native firmware run per upstream ISA test.
    for isa_tests, with_traps in (
        (ISA_TESTS, False),
        (ISA_TESTS + TRAP_ISA_TESTS, True),
    ):
        extra_args = ["-D", "WITH_TRAPS=%d" % with_traps]
        for isa_test in isa_tests:
            suite, name = isa_test.split("/")
            suffix = "_p" if with_traps else ""
            tests.append(
                Test(
                    f"riscv_isa_{suite}{suffix}_{name.replace('-', '_')}",
                    "native_sim",
                    [
                        PYPELINEC,
                        EXAMPLES_PYPELINE_DIR / "riscv/top.py",
                        "--sim",
                        "--comb",
                        "--run",
                        "all",
                        "-D",
                        "ISA_TEST=" + isa_test,
                    ]
                    + extra_args,
                    needs_out_dir=True,
                    requires=[riscv_gcc],
                )
            )
    # The checksum demo runs without traps, and the traps demo takes an ECALL
    # through its C handler. The MMIO demos check compute and FIFO accesses.
    # Blinky never halts: with a small BLINK_CYCLES, 160 cycles cover the four
    # LED changes the gpio device prints.
    for name, run, extra_args in (
        ("example_riscv_top_sim", "all", ["-D", "WITH_TRAPS=0"]),
        (
            "example_riscv_top_with_traps_sim",
            "all",
            ["-D", "WITH_TRAPS=1", "-D", "PROGRAM=software/traps.c"],
        ),
        (
            "example_riscv_top_compute_sim",
            "all",
            ["-D", "PROGRAM=compute/software/compute.c"],
        ),
        (
            "example_riscv_top_loopback_sim",
            "all",
            ["-D", "PROGRAM=fifo_loopback/software/loopback.c"],
        ),
        (
            "example_riscv_top_blinky_sim",
            "160",
            ["-D", "PROGRAM=gpio/software/blinky.c", "-D", "BLINK_CYCLES=32"],
        ),
    ):
        tests.append(
            Test(
                name,
                "native_sim",
                [
                    PYPELINEC,
                    EXAMPLES_PYPELINE_DIR / "riscv/top.py",
                    "--sim",
                    "--comb",
                    "--run",
                    run,
                ]
                + extra_args,
                needs_out_dir=True,
                requires=[riscv_gcc],
            )
        )
    # The standalone compute device uses the firmware's inputs without a CPU or GCC.
    tests.append(
        Test(
            "example_riscv_compute_tb_sim",
            "native_sim",
            [
                PYPELINEC,
                EXAMPLES_PYPELINE_DIR / "riscv/compute/compute_tb.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
        )
    )
    # Firmware exercises all byte lanes, nested members and native-width fields.
    tests.append(
        Test(
            "riscv_mmio_fields_test",
            "native_sim",
            [
                PYPELINEC,
                INST_DIR / "riscv_mmio_fields_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # The native console's text: line breaks on a CPU-free fixture, and the
    # shared top's hello demo (the README command) with its printed lines checked.
    tests.append(
        Test(
            "riscv_console_print_test",
            "native_sim",
            [INST_DIR / "riscv_console_print_test.py"],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # The board tops' VGA run report: every font pixel of 40 digits, the
    # backgrounds and blanking, and one frame written to the out_dir as a PNG.
    tests.append(
        Test(
            "riscv_report_vga_test",
            "native_sim",
            [INST_DIR / "riscv_report_vga_test.py"],
            needs_out_dir=True,
        )
    )
    # The Arty board top's checksum demo to its tohost pass, with the run report
    # and its VGA renderer, the board's pin modules and the simulation-only
    # lock and switch drivers. Native only: the cocotb testbench drives just the
    # clock and reset pins, so the top's pll_locked input would stay undriven.
    tests.append(
        Test(
            "riscv_board_arty_sim",
            "native_sim",
            [
                PYPELINEC,
                EXAMPLES_PYPELINE_DIR / "arty/riscv/riscv_top.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # The Arty traps demo's retirement count excludes the ECALL trap entry.
    tests.append(
        Test(
            "riscv_report_retired_test",
            "native_sim",
            [INST_DIR / "riscv_report_retired_test.py"],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # The pico-ice board top's rv32ui/lui build to its tohost pass, with the run
    # report and its UART line. Native only, for the same reason.
    tests.append(
        Test(
            "riscv_board_pico_ice_sim",
            "native_sim",
            [
                PYPELINEC,
                EXAMPLES_PYPELINE_DIR / "pico_ice/riscv/riscv_top.py",
                "--sim",
                "--comb",
                "--run",
                "all",
                "-D",
                "PLL_CLK_MHZ=16.0",
                "-D",
                "WITH_TRAPS=0",
                "-D",
                "ISA_TEST=rv32ui/lui",
                "-D",
                "IMEM_SIZE=256",
                "-D",
                "DMEM_SIZE=16",
            ],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # Compare each table's instruction records and completion cycles to the reference.
    for core in ("fsm", "staged"):
        # Compare faults and field accesses with every available register stage.
        # FSM trap/MMIO took 327/924 s and staged 764/2,053 s with other jobs.
        for program in ("trap_test", "mmio_fields"):
            tests.append(
                Test(
                    f"riscv_{core}_{program}_most_registers",
                    "native_sim",
                    [
                        INST_DIR / "riscv_core_records_test.py",
                        "--core",
                        core,
                        "--program",
                        program,
                        "--config",
                        "MOST_REGISTERS",
                        "--native_only",
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc],
                    long_pole=True,
                )
            )
        # Independent instances halt while their device keeps running.
        tests.append(
            Test(
                f"riscv_halt_{core}_most_registers",
                "native_sim",
                [
                    PYPELINEC,
                    INST_DIR / "riscv_halt_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"CORE={core}",
                    "-D",
                    "CORE_CONFIG=MOST_REGISTERS",
                ],
                needs_out_dir=True,
            )
        )
        # Compare program records or timed LED transitions against the reference.
        # Staged checksum, compute and blinky took 2,783 s, 1,324 s and 949 s;
        # FSM checksum took 970 s, with other jobs sharing the machine.
        for program in ("checksum", "compute", "blinky"):
            tests.append(
                Test(
                    f"riscv_{core}_{program}_regfile_bram",
                    "native_sim",
                    [
                        INST_DIR / "riscv_core_records_test.py",
                        "--core",
                        core,
                        "--program",
                        program,
                        "--config",
                        "REGFILE_BRAM",
                        "--native_only",
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc],
                    long_pole=core == "staged" or program == "checksum",
                )
            )
        # The FIFO polling program checks the data and its successful exit.
        tests.append(
            Test(
                f"example_riscv_top_loopback_{core}_sim",
                "native_sim",
                [
                    PYPELINEC,
                    EXAMPLES_PYPELINE_DIR / "riscv/top.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"CORE={core}",
                    "-D",
                    "PROGRAM=fifo_loopback/software/loopback.c",
                ],
                needs_out_dir=True,
                requires=[riscv_gcc],
            )
        )
        # Check console output and echo input at the UART pins.
        # Staged hello took 1,229 s with other jobs sharing the machine.
        for program in ("hello", "echo"):
            tests.append(
                Test(
                    f"riscv_console_{program}_{core}_sim",
                    "native_sim",
                    [
                        PYPELINEC,
                        INST_DIR / "riscv_console_test.py",
                        "--sim",
                        "--comb",
                        "--run",
                        "all",
                        "-D",
                        f"PROGRAM={program}",
                        "-D",
                        f"CORE={core}",
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc],
                    long_pole=core == "staged" and program == "hello",
                )
            )
        # Reset during a stalled request or a pending response.
        for point in ("request", "response"):
            tests.append(
                Test(
                    f"riscv_stalled_load_reset_{point}_{core}_regfile_bram",
                    "native_sim",
                    [
                        PYPELINEC,
                        INST_DIR / "riscv_stalled_load_test.py",
                        "--sim",
                        "--comb",
                        "--run",
                        "all",
                        "-D",
                        "RISCV_TRACE=1",
                        "-D",
                        f"CORE={core}",
                        "-D",
                        f"RESET_AT={point}",
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc],
                )
            )
        for config in TABLES:
            if config not in ("REGFILE_COMB", "MOST_REGISTERS"):
                tests.append(
                    Test(
                        f"riscv_{core}_cycles_{config.lower()}",
                        "native_sim",
                        [
                            INST_DIR / "riscv_core_records_test.py",
                            "--core",
                            core,
                            "--program",
                            "cycles",
                            "--config",
                            config,
                            "--native_only",
                        ],
                        needs_out_dir=True,
                        requires=[riscv_gcc],
                    )
                )
        # The two-instruction worked example checks the run report.
        tests.append(
            Test(
                f"riscv_{core}_lw_sw_report",
                "native_sim",
                [
                    INST_DIR / "riscv_core_records_test.py",
                    "--core",
                    core,
                    "--program",
                    "lw_sw",
                    "--config",
                    "REGFILE_COMB",
                    "--native_only",
                ],
                needs_out_dir=True,
                requires=[riscv_gcc],
            )
        )
        # Hold a load request and its response on each non-default table.
        for config in TABLES:
            if config != "REGFILE_BRAM":
                tests.append(
                    Test(
                        f"riscv_stalled_load_{core}_{config.lower()}",
                        "native_sim",
                        [
                            PYPELINEC,
                            INST_DIR / "riscv_stalled_load_test.py",
                            "--sim",
                            "--comb",
                            "--run",
                            "all",
                            "-D",
                            "RISCV_TRACE=1",
                            "-D",
                            f"CORE={core}",
                            "-D",
                            f"CORE_CONFIG={config}",
                        ],
                        needs_out_dir=True,
                        requires=[riscv_gcc],
                    )
                )
    # The Arty measurement top reaches both memory ends and takes one ECALL.
    tests.append(
        Test(
            "riscv_measure_arty_sim",
            "native_sim",
            [INST_DIR / "riscv_measure_top_test.py", "--board", "arty"],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # The pico-ice measurement top reaches both memory ends without traps.
    tests.append(
        Test(
            "riscv_measure_pico_ice_sim",
            "native_sim",
            [INST_DIR / "riscv_measure_top_test.py", "--board", "pico_ice"],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # Each multi-cycle core reaches both memory ends and reports its retirement count.
    for core in ("fsm", "staged"):
        tests.append(
            Test(
                f"riscv_measure_pico_ice_{core}_sim",
                "native_sim",
                [
                    INST_DIR / "riscv_measure_top_test.py",
                    "--board",
                    "pico_ice",
                    "--core",
                    core,
                ],
                needs_out_dir=True,
                requires=[riscv_gcc],
            )
        )
    # The measurement tops' parameter errors name the required and given sizes,
    # and the configuration given: a multi-cycle one with the single-cycle core,
    # and one with registers inside execute on the pico-ice (#446).
    tests.append(
        Test(
            "riscv_measure_top_params_test",
            "native_sim",
            [INST_DIR / "riscv_measure_top_test.py", "--params_error"],
            needs_out_dir=True,
            requires=[riscv_gcc],
        )
    )
    # Check the hello and echo firmware at the UART pins in native simulation.
    for program in ("hello", "echo"):
        tests.append(
            Test(
                f"riscv_console_{program}_sim",
                "native_sim",
                [
                    PYPELINEC,
                    INST_DIR / "riscv_console_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"PROGRAM={program}",
                ],
                needs_out_dir=True,
                requires=[riscv_gcc],
            )
        )
    # Rebuild exported firmware projects, including one that links a device archive.
    tests.append(
        Test(
            "riscv_firmware_makefile_test",
            "native_sim",
            [INST_DIR / "riscv_firmware_makefile_test.py"],
            needs_out_dir=True,
            requires=[riscv_gcc, "make"],
        )
    )
    # Native-only check of named field casts and partial wire writes.
    tests.append(
        Test(
            "self_check_field_by_name_test",
            "native_sim",
            [
                PYPELINEC,
                INST_DIR / "self_check_field_by_name_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
        )
    )
    # #421's docstring form with Reg state: native simulation's Reg rewrite
    # parses the function, and the register works.
    tests.append(
        Test(
            name="indented_func_string_stateful_native",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "indented_func_string_test.py",
                "--sim",
                "--comb",
                "--run",
                "3",
                "-D",
                "FORM=stateful",
            ],
            needs_out_dir=True,
        )
    )
    # Both designs check their results inside MAIN and stop with sim_finish.
    for name in ("struct_method_test", "numeric_struct_method_test"):
        tests.append(
            Test(
                name=name,
                category="native_sim",
                cmd=[PYPELINE_SIM, INST_DIR / f"{name}.py", "--run", "all"],
            )
        )
    # Struct handshake methods, bit-pair hs_* helpers, hs_wave and
    # INTRF_ASSIGN syntax coverage (including Fifo[T] ends), plus tuple target
    # unpacking with attributes/subscripts.
    tests.append(
        Test(
            name="handshake_syntax_test",
            category="native_sim",
            cmd=[
                PYPELINEC,
                INST_DIR / "handshake_syntax_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
        )
    )
    return tests


if __name__ == "__main__":
    sys.exit(
        main(get_tests, "PipelineC pypeline native (Python-only) simulation tests.")
    )
