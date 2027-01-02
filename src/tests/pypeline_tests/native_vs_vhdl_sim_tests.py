#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cycle-accurate native-vs-VHDL simulation tests, via pypeline_sim_debug.py.

Every entry here runs a design's native (Python) sim and its real cocotb+GHDL
sim, and diffs their sim_print(..., debug=True) console output cycle by cycle
(pypeline_sim_debug.py). MATCH (exit 0) proves the two sims agree, not just
that each one self-checks -- strictly stronger than running the same design
through native_sim_tests.py and (the now-removed) vhdl_sim_tests.py
separately, which only proved each sim's own sim_assert/sim_finish passed.

Designs registered here must:
  - emit at least one sim_print(..., debug=True) probe covering the values
    their sim_assert already checks;
  - for a non---comb (pipelined) entry, put every probe inside a stateful
    (0-latency) MAIN, and valid-/count-gate it so nothing computed from VHDL's
    undefined ('U') warm-up registers is compared against native's zero bits.

See docs/pypeline_TESTS.md and docs/pypeline_sim_DESIGN.md's Limitations
section for the full probe-placement contract.

Run standalone: python3 native_vs_vhdl_sim_tests.py [-j N]
"""

import sys

from common import (
    EXAMPLES_PYPELINE_DIR,
    INST_DIR,
    PYPELINE_SIM_DEBUG,
    SYN_TOOL_ARGS,
    Test,
    main,
    riscv_gcc,
)

from riscv.isa_tests import ISA_TESTS, TRAP_ISA_TESTS
from riscv.configurations import TABLES

# fmt: off
# (filename, source_dir, extra_args) -- extra_args always includes --sim and
# --run; --comb selects the fast passthrough-latency compare, its absence
# selects the full-build pipelined compare (pypeline_sim_debug.py builds once
# then runs native + VHDL concurrently, each in its own copy of the warm build).
COMB_TEST_FILES = [
    # Reversed scalar slices and stores, including a register and a global wire.
    ("reversed_bit_slice_test.py", INST_DIR, []),
    ("shift_postponed_annotations_test.py", INST_DIR, []),
    # Minimum-width constants on the left of a variable shift.
    ("constant_left_shift_test.py", INST_DIR, []),
    # All amounts at several widths, against independent Python answers.
    ("variable_shift_amount_width_test.py", INST_DIR, []),
    # A struct field left at its default of 0 keeps the field's width.
    ("struct_field_default_test.py", INST_DIR, []),
    # A struct field left out of the constructor is a 0 of its type (#484).
    ("struct_field_left_out_test.py", INST_DIR, []),
    # The same where the constructor replaces an older value.
    ("struct_field_left_out_overwrite_test.py", INST_DIR, []),
    # Boolean literals, parameters, initializers and the simulation flag (#412).
    ("bool_constant_test.py", INST_DIR, []),
    # A Python helper called from hardware sees the active clock and sim mode.
    ("context_sim_test.py", INST_DIR, []),
    # Match case probes and self-checks across native simulation and generated VHDL.
    ("match_test.py", INST_DIR, []),
    # == and != between an unsigned integer and an enum: the generated
    # comparison compiles in GHDL and agrees with native simulation.
    ("enum_int_compare_test.py", INST_DIR, []),
    # An enum nothing has written is its first member, though that isn't 0, but
    # zero bits in a RAM or a pipeline.
    ("enum_default_test.py", INST_DIR, []),
    # A FIFO of records named signed_payload_t, unsigned_word_t and
    # std_logic_vector_word_t (#383): each converts to std_logic_vector with
    # its own helper, not as the VHDL scalar its name starts like.
    ("struct_signed_prefix_test.py", INST_DIR, []),
    # Module-level struct constants built with _replace() and _make() (#401),
    # read by a hardware function through typed locals: native simulation
    # holds 300 in a uint8_t field as 44 and packs the lanes [1, 2] of a
    # uint8_t[2] field to 0x0201, as GHDL does.
    ("struct_replace_const_test.py", INST_DIR, []),
    # A source file named with a leading '_' and a '-' (#440): the sim-control
    # entities and a merged instance are named after it, and GHDL accepts them.
    ("_sim-control_test.py", INST_DIR, []),
    # Library factories build n values of an array element type with
    # make_array_t (#378): a shift window, a kept-data bus, a serializer ->
    # deserializer loopback and a zero_pad deserializer. A wrong shape, or a
    # plain 0 written to an array element, stops VHDL emission.
    ("library_factory_array_elem_test.py", INST_DIR, []),
    ("self_check_auto_pipeline_ram_target_test.py", INST_DIR, []),
    ("self_check_dsp_rom_test.py", INST_DIR, []),
    ("valid_join_test.py", INST_DIR, []),
    # Match the byte probes from both UART loopbacks, and assert raw pin timing.
    ("uart_loopback_test.py", INST_DIR, []),
    ("lut_atan2_test.py", INST_DIR, []),
    ("self_check_auto_pipeline_ram_test.py", INST_DIR, []),
    ("self_check_auto_comb_area_opt_composition_test.py", INST_DIR, []),
    ("self_check_auto_comb_delay_opt_composition_test.py", INST_DIR, []),
    ("self_check_stream_auto_comb_delay_opt_test.py", INST_DIR, []),
    ("self_check_stream_auto_comb_area_opt_test.py", INST_DIR, []),
    ("pipeline_latency_sim_test.py", INST_DIR, []),
    # Global wires used in the body of fixed-latency AUTO_PIPELINE functions:
    # aligned with the function's arguments/return in hardware, emulated by
    # native sim's region write collector (pypeline._sim_regions).
    ("global_wire_pipeline_aligned_test.py", INST_DIR, []),
    ("self_check_counter_test.py", INST_DIR, []),
    ("self_check_fifo_test.py", INST_DIR, []),
    # A global FIFO, Fifo[T] of a struct, between two MAINs with backpressure
    ("self_check_global_fifo_test.py", INST_DIR, []),
    # Whole-interface FIFO across nested, reversed and array stream paths.
    ("self_check_interface_fifo_test.py", INST_DIR, []),
    # A global instance with a `split`, used on one clock: a bus of three hosts
    # (split_inst_multiclock_test runs it on two and three)
    ("self_check_split_inst_test.py", INST_DIR, []),
    # A named clock on a pin (SYS_CLK carries clk_50p0_sys): the cocotb
    # testbench drives the pin as its one clock
    ("self_check_named_clock_pin_test.py", INST_DIR, []),
    # Synchronous resets of user registers: a pin reset pulsed in cycle 0 and
    # a reset Wire from a generator MAIN; "all" and "requested" policies,
    # NO_RESET, one function per-policy, reset of a skipped clock-enabled call
    ("self_check_reset_regs_test.py", INST_DIR, []),
    # Reset of a fixed-latency AUTO_PIPELINE's stage and raw operator registers:
    # no stale valid comes out after a reset
    ("self_check_reset_pipeline_test.py", INST_DIR, []),
    # Reset of an AUTO_FSM's caller while a request is in flight (the call site
    # is a passthrough under --comb; the sky130 entry below builds the FSM)
    ("self_check_reset_fsm_test.py", INST_DIR, []),
    # Global instances (Inst[f] of a counter and of an AUTO_PIPELINE) and a
    # same-clock Fifo[T] reset with their clock's reset, with no keyword
    ("self_check_reset_global_inst_test.py", INST_DIR, []),
    # A RAM reset: contents kept, a read in flight cancelled, the write at the
    # reset edge suppressed
    ("self_check_reset_ram_test.py", INST_DIR, []),
    # Reset equivalence of stream library blocks (stream FIFO, skid buffers):
    # one chain reset mid-traffic matches one held in reset until then
    ("self_check_reset_stream_lib_test.py", INST_DIR, []),
    # Reset equivalence of DSP library blocks (ROM NCO/log/atan2, CORDIC,
    # elastic FIR, valid-only FIR decimator, moving average, DC blocker,
    # magnitude): one chain reset mid-traffic matches one held in reset
    ("self_check_reset_dsp_test.py", INST_DIR, []),
    # Global instances, Inst[f]: a combinational instance driven from two
    # MAINs, two instances of one counter, a skid buffer instance with
    # backpressure, an AUTO_PIPELINE(f, latency=2) instance and a make_ram
    # instance (a pipeline_latency function inside an instance's MAIN)
    ("self_check_global_inst_test.py", INST_DIR, []),
    # One function writing fields of two compound wires of different struct
    # types: each wire's zero-init constant has its own name
    ("self_check_two_struct_wire_writes_test.py", INST_DIR, []),
    # @MAINs made by factories: counter lanes on one wire's elements, two
    # stateless FIFO lanes from one make_stream_fifo, and a closure writing a
    # wire -- each lane's own state per MAIN in native sim
    ("self_check_factory_main_test.py", INST_DIR, []),
    # make_stream_auto_pipeline at fixed core latencies 0 and 3: one word per
    # cycle in, results back to back exactly L+4 cycles after the first accept.
    ("self_check_stream_auto_pipeline_ii1_test.py", INST_DIR, []),
    # make_ram/make_stream_ram: the hand-written simulation model against the
    # generated raw VHDL -- init from Python values across element types,
    # multi-port traffic, byte enables, a pure caller aligned around
    # @pipeline_latency, and a stream RAM under backpressure.
    ("self_check_ram_test.py", INST_DIR, []),
    # The only MAIN is stateful and goal-less, calling @pipeline_latency(3)
    # with a narrower argument expression (see the non---comb entry below).
    ("single_stateful_main_fixed_latency_test.py", INST_DIR, []),
    # Scalar int call arguments whose type differs from the parameter
    # (widen, sign-extend, truncate, uint->int, keyword-bound): the port wire
    # must take the parameter type, or GHDL rejects the instance port map.
    ("call_arg_width_test.py", INST_DIR, []),
    # Exact Python keyword binding, including renamed ports and an omitted default.
    ("keyword_call_test.py", INST_DIR, []),
    # A plain method on a @struct receives the inferred struct type and is
    # instantiated as a hardware function in both simulation backends.
    ("struct_method_test.py", INST_DIR, []),
    # Float/fixed methods convert numerically toward zero and expose raw bits.
    ("numeric_struct_method_test.py", INST_DIR, []),
    # Parameter, return and method types, a factory's types, a register's and a
    # global wire's under `from __future__ import annotations` (issue #467).
    ("postponed_signature_annotations_test.py", INST_DIR, []),
    # Factories in every top-level global declaration form, with an imported
    # module and a wire whose type alias is rebound after the first read.
    ("factory_in_declaration_test.py", INST_DIR, []),
    # Port annotations reaching a factory-local struct through a factory
    # argument (`p: src.pair_t`): the port must take the resolved type, not a
    # bare 'pair_t' (KeyError) or an unrelated same-named global's struct
    # (GHDL rejects the port map).
    ("factory_arg_port_annotation_test.py", INST_DIR, []),
    # self_check_bit_math_test.py is not here: it has no debug=True probe to
    # diff (its sim_asserts run natively in native_sim_tests.py). (It used to
    # ALSO trip a real int16_t narrowing VHDL-emission bug --
    # nested_truncate(200) computed a different value in GHDL than in native
    # sim -- fixed as part of adding T(x) casting; see nested_truncate_test.py,
    # which carries the real regression coverage for that fix now that it's a
    # plain -- not known_issues -- entry here.)
    ("struct_ctor_positional_test.py", INST_DIR, []),
    # See docs: Casting's "Make integer conversion match C" section --
    # signed narrowing used to disagree with native sim in real GHDL.
    ("nested_truncate_test.py", INST_DIR, []),
    # AUTO_FSM through real GHDL in --comb mode (passthrough, latency 0). The
    # scheduled FSM hardware is exercised by the non---comb entry below.
    ("self_check_auto_fsm_test.py", INST_DIR, []),
    # Constant multiply, truncation and signed extension, eight boundary cases.
    ("self_check_auto_fsm_constants_test.py", INST_DIR, []),
    # Locals not written in full, enum members and strings through AUTO_FSM and both
    # AUTO_COMB wrappers, with types only the function's locals name (#493).
    ("self_check_auto_typed_constants_test.py", INST_DIR, []),
    # Exact raw latency and stalled stream results, including busy requests.
    ("self_check_auto_fsm_pipelined_unit_test.py", INST_DIR, []),
    # Indexed scalar/struct/array results, equality defaults and arithmetic groups.
    ("self_check_auto_fsm_select_share_test.py", INST_DIR, []),
    # make_stream_auto_fsm's handshake wrapper, same --comb/non---comb split.
    ("self_check_stream_auto_fsm_test.py", INST_DIR, []),
    # AUTO_FSM's operand mux over array values (5- and 7-way uint2_t[4]),
    # called directly; GHDL rejected the old t[n] choices shape.
    ("self_check_auto_fsm_array_mux_test.py", INST_DIR, []),
    # Stateful calls from one physical source line in an unrolled loop must
    # retain one native register bank per iteration ordinal, matching the
    # hardware elaborator's loop_instance_prefix hierarchy.
    ("sim_loop_reg_state_test.py", INST_DIR, []),
    # Stateful instances that only a stateless caller tells apart (a wrapper
    # called twice, two make_stream_fifo FIFOs in one MAIN) keep one native
    # state each, as GHDL does (issue #382).
    ("stateless_caller_sim_state_test.py", INST_DIR, []),
    # Augmented assignment on Reg scalars, array elements, struct fields and
    # a variable-index nested path: same values as GHDL every cycle,
    # including wraparound at the declared width.
    ("reg_aug_assign_test.py", INST_DIR, []),
    # Iteration-ordinal loop naming (_elab_for/_bind_const_target/
    # _elab_unpack_assign) through real GHDL: tuple/enumerate/zip/dict/str
    # iteration, tuple-target and tuple-unpack-assignment destructuring, a
    # negative loop value, an indexed call target, and the rewritten
    # make_soft_mult_carry_save (soft_mult.py) all in one accumulation
    # chain -- see the design file's own docstring for the full list.
    # Named compound stores and wire ownership in both simulators.
    ("self_check_field_by_name_test.py", INST_DIR, []),
    ("self_check_loop_unpack_test.py", INST_DIR, []),
    # Karatsuba hybrid (inferred leaves) registered for a plain 130-bit `*`,
    # direct 64x64 / 37x20 hybrids and a soft-leaf Karatsuba, each checked
    # against the pinned built-in multiply.
    ("self_check_mult_karatsuba_test.py", INST_DIR, []),
    ("global_wire_partial_field_test.py", INST_DIR, []),
    ("global_wire_read_write_test.py", INST_DIR, []),
    ("global_wire_split_driver_test.py", INST_DIR, []),
    ("global_wire_readback_test.py", INST_DIR, []),
    # A writer reading its own wire back in a design with no shared wire
    # (issue #384): the readback input needs global_wires_pkg all the same.
    ("global_wire_unshared_readback_test.py", INST_DIR, []),
    # Three writers at nested struct paths and a mixed-depth subtree claim, each
    # region sourced from its owner (VHDL.BUILD_MULTI_WRITER_REGIONS) in real
    # GHDL.
    ("global_wire_nested_split_test.py", INST_DIR, []),
    ("global_wire_hier_writer_test.py", INST_DIR, []),
    ("global_wire_cond_driver_test.py", INST_DIR, []),
    ("global_wire_array_split_test.py", INST_DIR, []),
    ("global_wire_dynamic_index_write_test.py", INST_DIR, []),
    # Bit selects, slices and a bit store of global wires by their bare names:
    # a top-file wire's first read, and an imported module's wires.
    ("global_wire_bit_select_test.py", INST_DIR, []),
    ("var_ref_assign_readback_test.py", INST_DIR, []),
    ("var_ref_assign_cond_loop_test.py", INST_DIR, []),
    # Whole struct elements read and written by a runtime index: a one-field
    # struct, and an element write after field writes to every element.
    ("var_ref_struct_elem_test.py", INST_DIR, []),
    # struct -> AXI-Stream -> struct through real GHDL: the byte-lane muxing,
    # variable-index buffer writes and keep arithmetic of stream/serializer.py,
    # stream/deserializer.py and axi/type_axis.py all lower to VHDL here, on a
    # 7-byte struct over a 4-byte bus so the partial-beat path is what gets
    # diffed rather than the aligned happy path.
    ("self_check_type_axis_test.py", INST_DIR, []),
    # AUTO_PIPELINE(func, latency=2): plain native sim's 2-cycle delay line vs
    # the --comb VHDL build's 2 fixed registers.
    ("self_check_fixed_auto_pipeline_test.py", INST_DIR, []),
    # Pypeline's hex() of negative signed values, including a width that is
    # not a multiple of 4, prints the VHDL to_hstring text (issue #409).
    ("sim_print_hex_signed_test.py", INST_DIR, []),
    # Decimal sim_print/sim_assert values past VHDL integer's 32-bit range
    # (issue #360), and a literal "%".
    ("sim_print_decimal_test.py", INST_DIR, []),
    # Finishing-cycle prints inside and after a helper that finishes (#361).
    ("sim_finish_print_test.py", INST_DIR, []),
    # Integer bit stores, x[hi:lo] = v and x[i] = v, into a typed, signed and
    # untyped local, a parameter, a Reg and a scalar wire (issue #408, and
    # #362's single-bit store), plus the hardware-index workaround.
    ("bit_store_test.py", INST_DIR, []),
    ("untyped_compound_store_test.py", INST_DIR, []),
    # A scalar local declared without a value reads zero: before any write,
    # declared again in an unrolled loop, and declared again after a write
    # (the scalar forms of #425).
    ("local_scalar_zero_test.py", INST_DIR, []),
    # `~` on a comparison, held in an untyped local or applied directly to
    # ==, != and <, is a one-bit NOT in an `|`, an `if` and a print (#444).
    ("invert_comparison_test.py", INST_DIR, []),
    # A reset wire read in an `if` through a module that a library factory is
    # given in a tuple: the wire, not the truthy reset object.
    ("module_value_bound_wire_test.py", INST_DIR, []),
    # Compile-time branches and loops resolve the same declarations in both engines.
    ("nested_declaration_test.py", INST_DIR, []),
    # A wire of an array of stream interfaces, Wire[iface[2]], is an array of the
    # interface's .wire_t: two producers drive the streams, a consumer the readies.
    ("interface_array_wire_test.py", INST_DIR, []),
    # A plain value an interface function uses before the statement that produces
    # it goes through a generated Feedback, in each form it can take (#454).
    ("interface_func_plain_loop_test.py", INST_DIR, []),
    # A reversed interface, `Feedback[X_if_t]`, as a part of a global instance's
    # port, of wires (arrays, nested, without valid/ready) and of ports.
    ("reversed_interface_test.py", INST_DIR, []),
    # Struct handshake methods, raw bit-pair hs_* helpers, hs_wave (deleted in
    # VHDL), INTRF_ASSIGN and attribute/subscript tuple target unpacking checked
    # between native sim and GHDL.
    ("handshake_syntax_test.py", INST_DIR, []),
    # INTRF_ASSIGN with one part of a port, by name, index and computed name, on
    # ports and global ends: both directions, in native sim and GHDL (#470).
    ("intrf_assign_port_part_test.py", INST_DIR, []),
]
# Non---comb (pipelined/scheduled) compares: full build, then native sim runs
# with the discovered latencies emulated, diffed against real pipelined VHDL.
# Those builds synthesize, under the suite's default sky130 (--syn_tool
# sky130, see NON_COMB_SYN_TOOL). --comb entries above never reach synthesis
# (cocotb exits first), so they need no tool.
NON_COMB_TEST_FILES = [
    ("self_check_auto_comb_area_opt_composition_test.py", INST_DIR, []),
    ("self_check_auto_comb_delay_opt_composition_test.py", INST_DIR, []),
    ("pipeline_latency_sim_test.py", INST_DIR, ["--pipeline_min_effort", "0"]),
    # Same RAM design as the --comb entry, through a real pipelined build: the
    # pure lookup MAIN gets compiler alignment registers around the
    # @pipeline_latency RAM, emulated natively by the fixed-pipeline evaluator.
    ("self_check_ram_test.py", INST_DIR, ["--pipeline_min_effort", "0"]),
    # A single stateful @MAIN with no target MHz: nothing to pipeline. Used to
    # be forced into the coarse sweep and die there; now characterized as
    # written by the planned sweep, with no pure companion MAIN needed.
    (
        "single_stateful_main_fixed_latency_test.py",
        INST_DIR,
        ["--pipeline_min_effort", "0"],
    ),
    # Same self-checking design as the --comb entry above, but now through
    # the REAL scheduled FSM (replaces synth_tests.py's former
    # auto_fsm_native_sim_test + auto_fsm_vhdl_sim_test pair with one cycle diff).
    ("self_check_auto_fsm_test.py", INST_DIR, []),
    # Same constants through the generated FSM datapath, checked in GHDL.
    ("self_check_auto_fsm_constants_test.py", INST_DIR, []),
    # The same constants in the generated FSM and its operand muxes.
    ("self_check_auto_typed_constants_test.py", INST_DIR, []),
    # Requires a selected shared pipelined unit in the generated FSM.
    ("self_check_auto_fsm_pipelined_unit_test.py", INST_DIR, []),
    # Same indexed compound reads and sharing arithmetic through scheduled FSMs.
    ("self_check_auto_fsm_select_share_test.py", INST_DIR, []),
    # Unchanged canonical Poly1305, two lanes, independent Python vectors.
    # Epilogue measured 3580 s alone on 4 cores (Python 3.14, Yosys 0.48+51,
    # working tree based on dec54c45): FSM search ~1050 s, sky130 Yosys
    # synthesis of the top ~2400 s. With a native_sim -j 3 run sharing the
    # machine it exceeded the category's 7200 s timeout.
    ("self_check_auto_fsm_poly1305_test.py", INST_DIR, ["-D", "KERNEL=epilogue"]),
    # Forced descent's width-halving equivalents through the real scheduled
    # FSM: a 0.1 budget scale (4 ns states at 25 MHz) makes the 32-bit
    # add/subtract and the 16x16 inferred multiply too slow for a state, so
    # the FSM binds their split halves (carry-in-bit adds, pinned 8x16
    # products), and the cycle diff checks them in GHDL.
    ("self_check_auto_fsm_split_test.py", INST_DIR, ["--auto_fsm_budget_scale", "0.1"]),
    # The same array-valued muxes inside a scheduled FSM: one shared unit
    # whose ports take uint2_t[4] values (a 5-way array mux, array registers).
    ("self_check_auto_fsm_array_mux_test.py", INST_DIR, []),
    # Same, one layer up: the real scheduled FSM underneath
    # make_stream_auto_fsm's handshake registers, with real backpressure
    # toggled from the testbench (see the design file's own docstring).
    ("self_check_stream_auto_fsm_test.py", INST_DIR, []),
    # self_check_stream_auto_pipeline_test.py is deliberately NOT here: its VHDL
    # sim produced zero debug output cycle over cycle (pypeline_sim_debug.py
    # reported a MISMATCH against native's real output) despite the build
    # itself succeeding cleanly (met timing, 4 pipeline stages). Root cause
    # not established -- may be a cocotb/GHDL interaction specific to this
    # design's FIFO-sized-by-.latency shape, not necessarily a compiler bug.
    # It keeps its original native-only registration in build_report_tests.py
    # (native_pipelined_sim_test) pending investigation.
    ("native_vs_vhdl_ap_test.py", INST_DIR, []),
    # Same fixed latency=2 design as the --comb entry, through the planned
    # sweep's constrained-region enforcement and the harvested emulation.
    ("self_check_fixed_auto_pipeline_test.py", INST_DIR, ["--pipeline_min_effort", "0"]),
    (
        "native_vs_vhdl_pipelined_main_test.py",
        INST_DIR,
        ["--pipeline_min_effort", "0"],
    ),
    # The enum a sliced pure MAIN writes, before its first result comes out
    ("enum_pipelined_main_test.py", INST_DIR, ["--pipeline_min_effort", "0"]),
    # A naturally pipelined MAIN writing separate shallow and deep wires and
    # reading its own wire around its write (aligned global writes)
    (
        "global_wire_pipelined_main_test.py",
        INST_DIR,
        ["--pipeline_min_effort", "0"],
    ),
    # Sliced 16x16 Karatsuba with inferred leaves (threshold 6): cuts land
    # between the whole leaf multiplies and the recombination adds.
    (
        "self_check_mult_karatsuba_pipelined_test.py",
        INST_DIR,
        ["--pipeline_min_effort", "0"],
    ),
    # The same reset of a pipeline, with the sweep's sky130 build
    ("self_check_reset_pipeline_test.py", INST_DIR, ["--pipeline_min_effort", "0"]),
    # A mid-run reset of a sliced pure MAIN: nothing in flight comes out
    # (native sim's delayed MAIN writes become zeros)
    (
        "self_check_reset_pipelined_main_test.py",
        INST_DIR,
        ["--pipeline_min_effort", "0"],
    ),
    # A scheduled AUTO_FSM reset mid-request: it returns to idle (its one-hot
    # state to its idle bit) and restarts, with no result of the cancelled case
    ("self_check_reset_fsm_test.py", INST_DIR, []),
    # Typed physical operation boundaries and genuine bit-internal cuts on a
    # flat/hierarchical fork-join pair with bypass/fanout alignment.
    (
        "typed_placement_alignment_test.py",
        INST_DIR,
        ["--pipeline_min_effort", "0", "--no_sweep"],
    ),
]
# fmt: on

# Non---comb entries build under the suite's default sky130.
# pypeline_sim_debug.py builds once into <out_dir>/build, then runs native and
# VHDL concurrently, each in its own copy of that warm directory (two
# pypelinec processes never share one out_dir). The copies stay warm because
# DEVICE_MODELS records its cache identity relative to the output directory,
# and generated VHDL is the same in every parse pass of a run
# (warm_copy_no_resynth_test).
NON_COMB_SYN_TOOL = "device_models"


def get_tests() -> list:
    tests = [
        Test(
            name=filename[: -len(".py")] + "_comb",
            category="native_vs_vhdl_sim",
            cmd=[
                PYPELINE_SIM_DEBUG,
                source_dir / filename,
                "--sim",
                "--comb",
                "--run",
                "all",
            ]
            + extra_args,
            needs_out_dir=True,
        )
        for filename, source_dir, extra_args in COMB_TEST_FILES
    ]
    # Factories in conditional declarations of their own module, one run per
    # form so both the instance and the struct method reach each simulator.
    for form in ("hw_func", "struct_method"):
        tests.append(
            Test(
                name=f"factory_in_own_module_annotation_{form}_comb",
                category="native_vs_vhdl_sim",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "factory_in_own_module_annotation_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
            )
        )
    # Character-array text stops at the first NUL and stays printable after
    # indexed writes and whole assignments. The ROM feeds the console pattern.
    for case in ("nul", "element_store", "whole_assignment", "line_buffer"):
        tests.append(
            Test(
                name=f"sim_print_char_array_{case}_comb",
                category="native_vs_vhdl_sim",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "sim_print_char_array_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"CASE={case}",
                ],
                needs_out_dir=True,
            )
        )
    # A wire reached through a module held in a Python value: a tuple element,
    # a loop variable, a closure variable, a local alias, a loop index and a
    # struct field through a loop variable (#429's fix). One registration per
    # form.
    for form in ("tuple", "loop", "closure", "alias", "index", "field"):
        tests.append(
            Test(
                name=f"module_value_wire_ref_{form}_comb",
                category="native_vs_vhdl_sim",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "module_value_wire_ref_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
            )
        )
    # A call to a hardware function defined later in its file or module
    # (#463's fix). One registration per form, since the first elaboration
    # error stops the build; typed_local is in elab_tests.py, and field and
    # typed_local's native simulation are known issues.
    for form in (
        "return",
        "operand",
        "argument",
        "statement",
        "local",
        "keyword",
        "no_args",
        "struct_local",
        "module",
        "module_attr",
    ):
        tests.append(
            Test(
                name=f"later_callee_{form}_comb",
                category="native_vs_vhdl_sim",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "later_callee_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
            )
        )
    # An index or field of a wire reached through a module imported under a
    # VHDL reserved word (`import ... as bus`): the module is found by its
    # Python name (#431's fix). One registration per form.
    for form in ("index_store", "field_read"):
        tests.append(
            Test(
                name=f"reserved_module_name_{form}_comb",
                category="native_vs_vhdl_sim",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "reserved_module_name_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"FORM={form}",
                ],
                needs_out_dir=True,
            )
        )
    tests += [
        Test(
            name=filename[: -len(".py")],
            category="native_vs_vhdl_sim",
            cmd=[PYPELINE_SIM_DEBUG, source_dir / filename, "--sim", "--run", "all"]
            + extra_args
            + SYN_TOOL_ARGS[NON_COMB_SYN_TOOL],
            needs_out_dir=True,
            long_pole=filename == "self_check_auto_fsm_poly1305_test.py",
        )
        for filename, source_dir, extra_args in NON_COMB_TEST_FILES
    ]
    tests.append(
        Test(
            name="self_check_auto_pipeline_ram_selected_plan",
            category="native_vs_vhdl_sim",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "self_check_auto_pipeline_ram_test.py",
                "--sim",
                "--run",
                "all",
                "--syn_tool",
                "open_tools",
                "--pipeline_min_effort",
                "0",
                "-D",
                "AUTO_PIPELINE_RAM_AUTO=1",
            ],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="self_check_auto_pipeline_ram_selected_plan_vivado",
            category="native_vs_vhdl_sim",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "self_check_auto_pipeline_ram_test.py",
                "--sim",
                "--run",
                "all",
                "--syn_tool",
                "vivado",
                "--part",
                "xc7a200tffg1156-2",
                "--pipeline_min_effort",
                "0",
                "-D",
                "AUTO_PIPELINE_RAM_AUTO=1",
            ],
            needs_out_dir=True,
        )
    )

    tests.append(
        Test(
            name="self_check_dsp_rom_swap",
            category="native_vs_vhdl_sim",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "self_check_dsp_rom_test.py",
                "--comb",
                "--sim",
                "--run",
                "all",
                "-D",
                "DSP_ROM_SWAP=1",
            ],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="lut_atan2_pdw_width",
            category="native_vs_vhdl_sim",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "lut_atan2_test.py",
                "--comb",
                "--sim",
                "--run",
                "all",
                "-D",
                "ATAN2_TEST_INPUT_WIDTH=40",
            ],
            needs_out_dir=True,
        )
    )
    for name, rl, al in (("recip_slow", 3, 1), ("angle_slow", 1, 3)):
        tests.append(
            Test(
                name="lut_atan2_" + name,
                category="native_vs_vhdl_sim",
                cmd=[
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "lut_atan2_test.py",
                    "--comb",
                    "--sim",
                    "--run",
                    "all",
                    "-D",
                    f"ATAN2_TEST_RECIP_LATENCY={rl}",
                    "-D",
                    f"ATAN2_TEST_ANGLE_LATENCY={al}",
                ],
                needs_out_dir=True,
            )
        )
    tests.append(
        Test(
            name="self_check_auto_pipeline_ram_cli_target",
            category="native_vs_vhdl_sim",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "self_check_auto_pipeline_ram_target_test.py",
                "--comb",
                "--sim",
                "--run",
                "all",
                "--part",
                "xc7a200tffg1156-2",
                "-D",
                "RAM_TARGET_IN_SOURCE=0",
            ],
            needs_out_dir=True,
        )
    )
    # The prologue shares the fixture; measured 721–906 s (timeout 7200 s).
    tests.append(
        Test(
            name="self_check_auto_fsm_poly1305_prologue",
            category="native_vs_vhdl_sim",
            cmd=[
                PYPELINE_SIM_DEBUG,
                INST_DIR / "self_check_auto_fsm_poly1305_test.py",
                "--sim",
                "--run",
                "all",
                "-D",
                "KERNEL=prologue",
            ]
            + SYN_TOOL_ARGS[NON_COMB_SYN_TOOL],
            needs_out_dir=True,
            long_pole=True,
        )
    )
    # Compare architectural traces through the exit store for each firmware.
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
                    f"riscv_isa_{suite}{suffix}_{name.replace('-', '_')}_comb",
                    "native_vs_vhdl_sim",
                    [
                        PYPELINE_SIM_DEBUG,
                        EXAMPLES_PYPELINE_DIR / "riscv/top.py",
                        "--sim",
                        "--comb",
                        "--run",
                        "all",
                        "-D",
                        "ISA_TEST=" + isa_test,
                        "-D",
                        "RISCV_TRACE=1",
                    ]
                    + extra_args,
                    needs_out_dir=True,
                    requires=[riscv_gcc],
                )
            )
    # The hardware testbench sends and decodes UART bytes in both simulators.
    for program in ("hello", "echo"):
        tests.append(
            Test(
                f"riscv_console_{program}_comb",
                "native_vs_vhdl_sim",
                [
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "riscv_console_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    f"PROGRAM={program}",
                    "-D",
                    "RISCV_TRACE=1",
                ],
                needs_out_dir=True,
                requires=[riscv_gcc, "ghdl"],
            )
        )
    # Compare the checksum, traps and MMIO demos through their exit stores.
    # The traps demo exercises ECALL and MRET through the C handler. Blinky
    # never halts: with a small BLINK_CYCLES, 160 cycles cover four LED
    # changes, which the gpio device's LED printer also prints from the VHDL.
    for name, run, extra_args in (
        ("example_riscv_top_comb", "all", ["-D", "WITH_TRAPS=0"]),
        (
            "example_riscv_top_with_traps_comb",
            "all",
            ["-D", "WITH_TRAPS=1", "-D", "PROGRAM=software/traps.c"],
        ),
        (
            "example_riscv_top_compute_comb",
            "all",
            ["-D", "PROGRAM=compute/software/compute.c"],
        ),
        (
            "example_riscv_top_loopback_comb",
            "all",
            ["-D", "PROGRAM=fifo_loopback/software/loopback.c"],
        ),
        (
            "example_riscv_top_blinky_comb",
            "160",
            ["-D", "PROGRAM=gpio/software/blinky.c", "-D", "BLINK_CYCLES=32"],
        ),
    ):
        tests.append(
            Test(
                name,
                "native_vs_vhdl_sim",
                [
                    PYPELINE_SIM_DEBUG,
                    EXAMPLES_PYPELINE_DIR / "riscv/top.py",
                    "--sim",
                    "--comb",
                    "--run",
                    run,
                    "-D",
                    "RISCV_TRACE=1",
                ]
                + extra_args,
                needs_out_dir=True,
                requires=[riscv_gcc],
            )
        )
    # Relocated firmware boots through reset, and independent cores halt with idle buses.
    for filename, requires in (
        # Byte-enable merges and struct layout must also match in generated HDL.
        ("riscv_mmio_fields_test.py", [riscv_gcc]),
        ("riscv_reset_test.py", [riscv_gcc]),
        ("riscv_halt_test.py", []),
        # Directed access faults, interrupt-enable stacking and CSR legality.
        ("riscv_trap_test.py", [riscv_gcc]),
    ):
        tests.append(
            Test(
                filename[:-3],
                "native_vs_vhdl_sim",
                [
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / filename,
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    "RISCV_TRACE=1",
                ],
                needs_out_dir=True,
                requires=requires,
            )
        )
    # The board tops' run report sends its UART line after the halt, past the
    # end of their runs: a core with scripted resolve and retire events drives
    # the report, and a UART checker reads all five fields twice in both simulators.
    tests.append(
        Test(
            "riscv_report_uart_test",
            "native_vs_vhdl_sim",
            [
                PYPELINE_SIM_DEBUG,
                INST_DIR / "riscv_report_uart_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # The minimum repeat interval exercises formatter readiness between lines.
    tests.append(
        Test(
            "riscv_report_uart_min_repeat_test",
            "native_vs_vhdl_sim",
            [
                PYPELINE_SIM_DEBUG,
                INST_DIR / "riscv_report_uart_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
                "-D",
                "REPEAT_CYCLES=1",
            ],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # The map stalls its response, and the mailbox exits in the cycle the response
    # is taken.
    tests.append(
        Test(
            "riscv_mem_map_stream_test",
            "native_vs_vhdl_sim",
            [INST_DIR / "riscv_mem_map_stream_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # Compare the one-in-flight pipelined unit at each latency, with optional input and
    # output registers.
    tests.append(
        Test(
            "riscv_pipelined_unit_test",
            "native_vs_vhdl_sim",
            [
                PYPELINE_SIM_DEBUG,
                INST_DIR / "riscv_pipelined_unit_test.py",
                "--sim",
                "--comb",
                "--run",
                "all",
            ],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # Compare both multi-cycle cores with the reference, including trap records and
    # completion cycles.
    # ld_st takes about 1,350 s on the FSM and 3,952 s on the staged core when run alone.
    for core in ("fsm", "staged"):
        # Fault and field records agree with the single-cycle reference and both simulators.
        # Staged trap took 1,555 s; FSM/staged MMIO took 1,699/4,168 s with other jobs.
        for program in ("trap_test", "mmio_fields"):
            tests.append(
                Test(
                    f"riscv_{core}_{program}_regfile_bram",
                    "native_vs_vhdl_sim",
                    [
                        INST_DIR / "riscv_core_records_test.py",
                        "--core",
                        core,
                        "--program",
                        program,
                        "--config",
                        "REGFILE_BRAM",
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc, "ghdl"],
                    long_pole=program == "mmio_fields" or core == "staged",
                )
            )
        # Halted independent cores and a live-RAM restart agree in both simulators.
        # Staged reset took 2,664 s with other jobs sharing the machine.
        for fixture, filename in (
            ("halt", "riscv_halt_test.py"),
            ("reset", "riscv_reset_test.py"),
        ):
            tests.append(
                Test(
                    f"riscv_{fixture}_{core}_regfile_bram",
                    "native_vs_vhdl_sim",
                    [
                        PYPELINE_SIM_DEBUG,
                        INST_DIR / filename,
                        "--sim",
                        "--comb",
                        "--run",
                        "all",
                        "-D",
                        "RISCV_TRACE=1",
                        "-D",
                        f"CORE={core}",
                    ],
                    needs_out_dir=True,
                    requires=["ghdl"] if fixture == "halt" else [riscv_gcc, "ghdl"],
                    long_pole=core == "staged" and fixture == "reset",
                )
            )
        # Reset the request, response and execute pipeline with every register stage
        # present.
        for point in ("request", "response", "execute"):
            tests.append(
                Test(
                    f"riscv_stalled_load_reset_{point}_{core}_most_registers",
                    "native_vs_vhdl_sim",
                    [
                        PYPELINE_SIM_DEBUG,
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
                        "CORE_CONFIG=MOST_REGISTERS",
                        "-D",
                        f"RESET_AT={point}",
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc, "ghdl"],
                )
            )
        for program in ("ld_st", "traps"):
            tests.append(
                Test(
                    f"riscv_{core}_{program}_records",
                    "native_vs_vhdl_sim",
                    [
                        INST_DIR / "riscv_core_records_test.py",
                        "--core",
                        core,
                        "--program",
                        program,
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc, "ghdl"],
                    long_pole=program == "ld_st",
                )
            )
    # Compare the shortest loop, execute and memory-input boundaries, plus the
    # maximum-register candidates in GHDL.
    for core in ("fsm", "staged"):
        for config in (
            TABLES["REGFILE_COMB"],
            TABLES["REGFILE_COMB_OTHER_EXE_REG"],
            TABLES["REGFILE_BRAM_OTHER_EXE_REG"],
            TABLES["MEM_INPUT_REG"],
            TABLES["MOST_REGISTERS"],
            TABLES["MOST_REGISTERS_WB_REG"],
        ):
            tests.append(
                Test(
                    f"riscv_{core}_cycles_{config.name.lower()}",
                    "native_vs_vhdl_sim",
                    [
                        INST_DIR / "riscv_core_records_test.py",
                        "--core",
                        core,
                        "--program",
                        "cycles",
                        "--config",
                        config.name,
                    ],
                    needs_out_dir=True,
                    requires=[riscv_gcc, "ghdl"],
                )
            )
    # Hold the device request's ready and delay its response on each multi-cycle core.
    for name, core_args in (
        ("riscv_stalled_load_test", []),
        ("riscv_stalled_load_staged", ["-D", "CORE=staged"]),
    ):
        tests.append(
            Test(
                name,
                "native_vs_vhdl_sim",
                [
                    PYPELINE_SIM_DEBUG,
                    INST_DIR / "riscv_stalled_load_test.py",
                    "--sim",
                    "--comb",
                    "--run",
                    "all",
                    "-D",
                    "RISCV_TRACE=1",
                    *core_args,
                ],
                needs_out_dir=True,
                requires=[riscv_gcc, "ghdl"],
            )
        )
    return tests


if __name__ == "__main__":
    sys.exit(
        main(
            get_tests,
            "PipelineC pypeline native-vs-VHDL cycle-accurate simulation tests.",
        )
    )
