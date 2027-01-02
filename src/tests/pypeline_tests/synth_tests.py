#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pypelinec elaboration + auto-pipelining + synthesis tests (no --no_synth).

"Does it build" -- exit code is the entire verdict. Every entry names its
synthesis tool, which picks its run_all category (synth_device_models,
synth_vivado or synth_pyrtl -- see common.SYN_TOOLS). DEVICE_MODELS (sky130)
is the default: measured several times faster than PyRTL. Vivado is only for
designs that need it (multi-cycle path constraints, Xilinx board parts,
automatic RAM inference). See build_report_tests.py
for wrapper scripts that run pypelinec themselves and assert on its log
output/artifacts, and native_vs_vhdl_sim_tests.py for the AUTO_FSM/AUTO_PIPELINE
cycle-accuracy compares that used to live here (auto_fsm_native_sim_test +
auto_fsm_vhdl_sim_test, native_vs_vhdl_pipelined_ap_test,
native_vs_vhdl_pipelined_main_test).

Run standalone: python3 synth_tests.py [-j N]
"""

import subprocess
import sys

from common import (
    EXAMPLES_PYPELINE_DIR,
    INST_DIR,
    PYPELINEC,
    QOR_DIR,
    REPO_ROOT,
    SYN_TOOL_ARGS,
    Test,
    main,
    riscv_gcc,
    syn_tool_category,
)

# Tool per entry -- picks the run_all category AND the --syn_tool the
# registration appends (common.SYN_TOOL_ARGS). A design may also set its own
# PART, but it must select this same tool: a part and a tool that disagree are
# a hard error, not an override (SYN.RESOLVE_PART_AND_TOOL).
DM = "device_models"  # real sky130 liberty STA; the default for tool-neutral designs
VIVADO = "vivado"  # Vivado-specific features; these designs set PART("xc...") too
OPEN_TOOLS = "open_tools"  # ECP5 by default; explicit parts also select OpenXC7

# fmt: off
# (filename, source_dir, extra_args, tool)
SYNTH_TEST_FILES = [
    ("self_check_stream_auto_comb_area_opt_test.py", INST_DIR, [], DM),
    ("self_check_stream_auto_comb_delay_opt_test.py", INST_DIR, [], DM),
    # The slowest synth_device_models test (a ~48-stage unrolled float32
    # divider, ~8 minutes of sky130 synth+STA; over 25 minutes under PyRTL, see
    # float_ops_div_test.py's own comment) -- listed early so run_all.py's FIFO dispatch starts it
    # building at t=0, concurrent with the rest of the suite, instead of
    # gating on whatever alphabetically/positionally precedes it.
    ("float_ops_div_test.py", INST_DIR, ["--comb"], DM),
    # stream_auto_pipeline_test.py's full-sweep build runs inside the
    # auto_pipeline_latency_test wrapper (added in get_tests below), which also
    # asserts on the AUTO_PIPELINE .latency pin-and-confirm output -- not
    # listed here so the same sweep isn't paid for twice.
    # Planned throughput sweep tests (full sweep, no --comb)
    ("sweep_comb_test.py", INST_DIR, [], DM),
    ("sweep_two_mains_test.py", INST_DIR, [], DM),
    ("sweep_fsm_auto_pipeline_test.py", INST_DIR, [], DM),
    ("sweep_stateful_boundary_test.py", INST_DIR, [], DM),
    # sim_assert and sim_print in functions that the sweep puts registers in
    ("sim_builtins_pipelined_test.py", INST_DIR, [], DM),
    ("fir_sweep_test.py", INST_DIR, [], DM),  # FIR blob retimes to a @MAIN goal
    # Non---comb build: proves make_stream_auto_fsm elaborates and synthesises
    # with a real AUTO_FSM schedule installed underneath its handshake
    # registers, independent of the native-vs-VHDL cycle diff registered in
    # native_vs_vhdl_sim_tests.py. Under sky130 this is also the real-toolchain
    # regression for DEVICE_MODELS' long-filename fix: its soft_cmp prefix-tree
    # leaves have ~190-byte generated entity names, which used to overflow the
    # 255-byte filename limit in DEVICE_MODELS' synthesis artifact names.
    ("self_check_stream_auto_fsm_test.py", INST_DIR, [], DM),
    # Non---comb build (a --comb build measures nothing): AUTO_FSM's
    # per-entity measurement in a design with no pins or shared wires, whose
    # isolated measurement state must not be asked the design's
    # global_wires_pkg question (SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP)
    ("auto_fsm_no_pins_test.py", INST_DIR, [], DM),
    # MULTI_CYCLE path constraints are Vivado-only
    # (AUTO_MULTI_CYCLE.GET_MCP_PATH_CONSTRAINTS), so these need their Xilinx PART.
    ("stream_multi_cycle_test.py", INST_DIR, ["--comb"], VIVADO),
    ("stream_auto_multi_cycle_test.py", INST_DIR, ["--comb"], VIVADO),
    # vga_donut stays on its board's Vivado part: under sky130 its whole-design
    # yosys run sat in `opt -full` for over an hour on the flattened
    # int28*int28 / int21*int16 multipliers (Vivado: ~30 minutes).
    ("vga_donut.py", EXAMPLES_PYPELINE_DIR, ["--comb"], VIVADO),
    # Board imports select a Xilinx PART, so the backend must agree.
    ("vga_test_pattern.py", EXAMPLES_PYPELINE_DIR, ["--comb"], VIVADO),
    ("float32_add_test.py", INST_DIR, ["--comb"], DM),
    ("float_ops_test.py", INST_DIR, ["--comb"], DM),
    # Every register device kind in the composed map.
    ("mem_map_synth_top.py", INST_DIR, ["--comb"], DM),
    # The stream map and completion-timed mailbox with observable device ports.
    ("mem_map_stream_synth_top.py", INST_DIR, ["--comb"], DM),
    # RV32I execute with a pipeline cut and both boundary registers.
    ("pipelined_unit_synth_top.py", INST_DIR, ["--comb"], DM),
    # Serial pins and backpressured byte ports at a board-rate UART divisor.
    ("uart_synth_top.py", INST_DIR, ["--comb"], DM),
    ("fixed_point_test.py", INST_DIR, ["--comb"], DM),
    # DSP primitives added for the PDW measurement engine. Native sim never
    # emits VHDL, so a synthesis run is the only thing that can catch e.g. a
    # local variable whose name is a VHDL reserved word (the PDW blocks were
    # bitten by exactly that, three times).
    #
    # dsp/cordic.py is deliberately NOT listed here: its own --comb build took
    # ~21 minutes under the PyRTL timing model -- an unrolled 14-iteration
    # pipeline, twice. The PDW example's synth tops build it by hand (see
    # examples/pypeline/dsp/pdw/README.md). Keep the portable manual log ROM
    # API covered on device_models.
    ("log2_db_test.py", INST_DIR, ["--comb", "-D", "LOG2_DB_AUTO_RAM=0"], DM),
    ("pypeline_test.py", INST_DIR, ["--comb"], DM),
    ("reg_init_test.py", INST_DIR, ["--comb"], DM),
    ("if_test.py", INST_DIR, ["--comb"], DM),
    ("var_ref_test.py", INST_DIR, ["--comb"], DM),
    ("bit_math_test.py", INST_DIR, ["--comb"], DM),
    ("old_sw_lib_ops.py", INST_DIR, ["--comb"], DM),
    ("vhdl_text_test.py", INST_DIR, ["--comb"], DM),
    ("fifo_test.py", INST_DIR, ["--comb"], DM),
    ("stream_fifo_test.py", INST_DIR, ["--comb"], DM),
    # make_interface_fifo, as a Fifo[X_if_t] with reversed, nested and array streams
    ("self_check_interface_fifo_test.py", INST_DIR, ["--comb"], DM),
    # Every make_ram / make_stream_ram shape in these files is its own @MAIN:
    # the generated raw VHDL (memory inference, init aggregates, struct and
    # array element conversions) only meets a synthesis tool here.
    ("ram_test.py", INST_DIR, ["--comb"], DM),
    ("stream_ram_test.py", INST_DIR, ["--comb"], DM),
    # All four skid-buffer modes plus the AXIS face are separate @MAIN tops in
    # this one file, so this entry elaborates every generated body.
    ("skid_buffer_test.py", INST_DIR, ["--comb"], DM),
    # The stream performance probes are @sim_output calls the elaborator must
    # delete (argument tuples included) inside probed FIFOs, skid buffers,
    # FSMs and Feedback-closed chains.
    ("stream_perf_probe_test.py", INST_DIR, ["--comb"], DM),
    ("stream_perf_tb_test.py", INST_DIR, ["--comb"], DM),
    ("interface_factory_two_widths_test.py", INST_DIR, ["--comb"], DM),
    ("axis_test.py", INST_DIR, ["--comb"], DM),
    ("dwidth_converter_test.py", INST_DIR, ["--comb"], DM),
    ("axis_byte_stream_test.py", INST_DIR, ["--comb"], DM),
    # One --comb synth entry per new byte-stream/AXIS module: native sim never
    # emits VHDL, so these are what catch reserved words, mismatched operand
    # widths and the rest of the VHDL-only error class.
    ("serdes_test.py", INST_DIR, ["--comb"], DM),
    ("type_byte_stream_test.py", INST_DIR, ["--comb"], DM),
    ("axis_max_len_limiter_test.py", INST_DIR, ["--comb"], DM),
    ("type_axis_test.py", INST_DIR, ["--comb"], DM),
    ("type_axis_synth_test.py", INST_DIR, ["--comb"], DM),
    ("enum_test.py", INST_DIR, ["--comb"], DM),
    ("char_array_test.py", INST_DIR, ["--comb"], DM),
    ("sim_print_test.py", INST_DIR, ["--comb"], DM),
    ("sim_assert_finish_test.py", INST_DIR, ["--comb"], DM),
    # Contains make_stream_multi_cycle: Vivado-only MULTI_CYCLE constraints.
    ("two_factory_wrappers_mixed_test.py", INST_DIR, ["--comb"], VIVADO),
    ("underscore_name_test.py", INST_DIR, ["--comb"], DM),
    ("array_compare_bracket_name_test.py", INST_DIR, ["--comb"], DM),
    ("fir_test.py", INST_DIR, ["--comb"], DM),
    ("fir_decim_test.py", INST_DIR, ["--comb"], DM),
    ("fir_interp_test.py", INST_DIR, ["--comb"], DM),
    ("magnitude_test.py", INST_DIR, ["--comb"], DM),
    ("dc_block_test.py", INST_DIR, ["--comb"], DM),
    ("moving_avg_test.py", INST_DIR, ["--comb"], DM),
    ("interface_test.py", INST_DIR, ["--comb"], DM),
    ("interface_func_test.py", INST_DIR, ["--comb"], DM),
    ("interface_func_loop_test.py", INST_DIR, ["--comb"], DM),
    ("interface_boundary_test.py", INST_DIR, ["--comb"], DM),
    ("interface_array_port_test.py", INST_DIR, ["--comb"], DM),
    ("interface_mixing_rules_test.py", INST_DIR, ["--comb"], DM),
    ("fm_radio_decim.py", EXAMPLES_PYPELINE_DIR / "dsp", ["--comb"], VIVADO),
    # Structurally richest multi-writer global wire design: 3 writers splitting
    # nested struct leaves + a mixed-depth whole-subtree claim + readback.
    ("global_wire_nested_split_test.py", INST_DIR, ["--comb"], DM),
    # A global FIFO: its compiler-made FIFO MAIN and the three-writer FIFO wire
    ("self_check_global_fifo_test.py", INST_DIR, ["--comb"], DM),
    # Global instances: their compiler-made <key>_INST MAINs and instance wires
    ("self_check_global_inst_test.py", INST_DIR, ["--comb"], DM),
    # @MAINs made by factories: lane entities named by name=, a closure
    # writing a wire
    ("self_check_factory_main_test.py", INST_DIR, ["--comb"], DM),
]
# fmt: on


# Clock goal (MHz) for the per-SYN_TOOL sweep matrix, per backend. See the
# registration loop in get_tests() for what these are and why they differ.
#
# Tuned per tool from that tool's MEASURED comb fmax for this design, at
# roughly 3x it. Lower and the sweep meets the goal in a single cut-step
# (two operating points, one of them unpipelined -- nothing about pipelining
# is really exercised); much higher and it runs out of room and fails
# TIMING NOT MET. At ~3x each tool does the comb build plus 2-3 sweep
# iterations, which is also what makes sweep_float32_tool_compare.py's
# fmax-vs-latency curve worth plotting.
#
# Re-measure with:  pypelinec inst/sweep_float32_test.py --syn_tool <tool> --comb
SWEEP_FLOAT32_MHZ = {
    # comb fmax -> goal -> what the sweep settles on. Measured 2026-09-19.
    "pyrtl": 40.0,  # comb 12.8 -> 46.0 MHz @ 5 stages
    "device_models": 60.0,  # comb 28.1 -> 80.5 MHz @ 4 stages
    "quartus": 60.0,  # comb 41.6 -> 71.7 MHz @ 2 stages
    "open_tools": 60.0,  # comb 28.8 -> 61.0 MHz @ 4 stages
    "vivado": 130.0,  # comb 47.8 -> 167.3 MHz @ 5 stages
    "efinity": 500.0,  # comb 286.2 -> 510.4 MHz @ 11 stages (16nm Titanium)
    "gowin": 25.0,
    "cc_tools": 25.0,
    "diamond": 15.0,
}

# Extra pypelinec args for particular backends in the matrix.
#
# efinity: efx_pnr rebuilds the whole 218x322 Titanium routing graph for every
# leaf and peaks near 3.5GB resident doing it. At the default 4 parallel jobs
# that is ~14GB, which OOMs a 16GB machine -- and the OOM killer picks by
# oom_score, so what dies is usually an editor or browser rather than the
# build, which then fails confusingly on a missing .timing.rpt. Capping the
# jobs also made each run FASTER, not just survivable: without the memory
# thrash, per-leaf BuildGraph dropped from 226s to 53s.
SWEEP_FLOAT32_EXTRA_ARGS = {
    "efinity": ["-j", "2"],
}


def arty_a7_100t_chipdb():
    """Install OpenXC7 with the A7-100T's chip database, xc7a100tcsg324
    (docs/README.md)."""
    # Asks the backend in its own process: the test suite doesn't import the compiler
    check = (
        "import sys; sys.path.insert(0, sys.argv[1]); import C_TO_LOGIC, OPEN_TOOLS; "
        "sys.exit(not OPEN_TOOLS.GET_XC7_CHIPDB_PATH('xc7a100tcsg324-1'))"
    )
    return not subprocess.run(
        [sys.executable, "-c", check, str(REPO_ROOT / "src")], capture_output=True
    ).returncode


def _synth_test(name, args, tool, **kwargs) -> Test:
    return Test(
        name=name,
        category=syn_tool_category("synth", tool),
        cmd=[PYPELINEC] + args + SYN_TOOL_ARGS[tool],
        needs_out_dir=True,
        **kwargs,
    )


def get_tests() -> list:
    tests = [
        _synth_test(filename[: -len(".py")], [source_dir / filename] + extra_args, tool)
        for filename, source_dir, extra_args, tool in SYNTH_TEST_FILES
    ]
    # docs/README.md's getting-started examples. Native simulation never emits
    # VHDL, so these are what catch a documented example whose hardware stops
    # building (pipeline.py's bare `float` once did, unnoticed). The board
    # tops' PART()s pick their backends: iCE40 open tools and Artix-7 Vivado.
    # ice40_bitstream_test builds the pico-ice blink, pico_ice/top.py.
    # Named explicitly: "counter" and "top" are too generic for the registry.
    # pipeline.py takes its clock rate as -D MHZ=..., as docs/README.md shows.
    for name, path, extra_args, tool in [
        ("example_counter", EXAMPLES_PYPELINE_DIR / "counter.py", [], DM),
        ("example_fsm", EXAMPLES_PYPELINE_DIR / "fsm.py", [], DM),
        ("example_pipeline", EXAMPLES_PYPELINE_DIR / "pipeline.py", ["-D", "MHZ=100"], DM),
        ("example_stream_pipeline", EXAMPLES_PYPELINE_DIR / "stream_pipeline.py", [], DM),
        (
            "example_pico_ice_vga_top",
            EXAMPLES_PYPELINE_DIR / "pico_ice" / "vga_top.py",
            [],
            OPEN_TOOLS,
        ),
        # Two clocks (the 22.579 MHz I2S master clock and the PHY's 50 MHz):
        # I2S MAC, ethernet framing, RMII MACs and their FIFOs on iCE40.
        (
            "example_pico_ice_i2s_rx_eth_tx",
            EXAMPLES_PYPELINE_DIR / "pico_ice" / "i2s_rx_eth_tx" / "i2s_rx_eth_tx_top.py",
            [],
            OPEN_TOOLS,
        ),
        ("example_arty_top", EXAMPLES_PYPELINE_DIR / "arty" / "top.py", [], VIVADO),
        (
            "example_arty_pll_top",
            EXAMPLES_PYPELINE_DIR / "arty" / "pll_top.py",
            [],
            VIVADO,
        ),
    ]:
        tests.append(_synth_test(name, [path, "--comb"] + extra_args, tool))
    # A MAIN whose registers are reached only through paths with no timing
    # requirement: Vivado reports them with an empty slack, which
    # VIVADO.PARSE_EXTRA_PATHS must skip (issue #420). One build per form,
    # since the first crash ends the run: async_wire (one register sampling an
    # async wire from another clock) and mmcm (an MMCM in raw vhdl(), whose
    # feedback path is unconstrained). About 1.5 min each on the A7-100T part.
    for form in ("async_wire", "mmcm"):
        tests.append(
            _synth_test(
                f"vivado_unconstrained_main_path_{form}_test",
                [
                    INST_DIR / "vivado_unconstrained_main_path_test.py",
                    "-D", f"FORM={form}",
                    "--comb",
                    "--part", "xc7a100tcsg324-1",
                ],
                VIVADO,
            )
        )
    # Route the short ROM program on pico-ice and synthesize it for Arty A7-35T.
    for name, part, tool in (
        ("riscv_fit_pico_ice", "ICE40UP5K-SG48", OPEN_TOOLS),
        ("riscv_fit_arty", "xc7a35ticsg324-1l", VIVADO),
    ):
        tests.append(
            _synth_test(
                name,
                [
                    EXAMPLES_PYPELINE_DIR / "riscv/top.py",
                    "--comb", "--part", part,
                    "-D", "WITH_TRAPS=0",
                    "-D", "ISA_TEST=rv32ui/lui",
                    "-D", "IMEM_SIZE=256",
                    "-D", "DMEM_SIZE=16",
                ],
                tool,
                requires=[riscv_gcc],
            )
        )
    # The Arty A7-100T board top of the CPU bench: the checksum demo with traps,
    # the run report, its VGA digits and the board's pins, on the A7-100T's
    # committed cache.
    tests.append(
        _synth_test(
            "riscv_board_arty",
            [EXAMPLES_PYPELINE_DIR / "arty/riscv/riscv_top.py", "--comb"],
            VIVADO,
            requires=[riscv_gcc],
        )
    )
    # The pico-ice board top of the CPU bench with the run report: the README's
    # rv32ui/lui build, placed on the UP5K with unconstrained pins.
    tests.append(
        _synth_test(
            "riscv_board_pico_ice",
            [
                EXAMPLES_PYPELINE_DIR / "pico_ice/riscv/riscv_top.py",
                "--comb",
                "-D", "PLL_CLK_MHZ=16.0",
                "-D", "WITH_TRAPS=0",
                "-D", "ISA_TEST=rv32ui/lui",
                "-D", "IMEM_SIZE=256",
                "-D", "DMEM_SIZE=16",
            ],
            OPEN_TOOLS,
            requires=[riscv_gcc],
        )
    )
    # The stream map's handshake-registered request and completion-timed mailbox.
    tests.append(
        _synth_test(
            "mem_map_registered_stream_synth_top",
            [INST_DIR / "mem_map_stream_synth_top.py", "--comb", "-D", "REGISTER_REQUEST=1"],
            DM,
        )
    )
    # The Arty measurement top on the A7-100T's committed cache.
    tests.append(
        _synth_test(
            "riscv_measure_arty",
            [
                EXAMPLES_PYPELINE_DIR / "arty/riscv/measure_top.py",
                "--comb",
                "-D",
                "PROGRAM=software/capacity.c",
                "-D",
                "IMEM_SIZE=65536",
                "-D",
                "DMEM_SIZE=32768",
            ],
            VIVADO,
            requires=[riscv_gcc],
        )
    )
    # Check each multi-cycle core with the capacity program and full memories on the UP5K.
    # Both place and route on the default REGFILE_BRAM; a clock below the 12 MHz pin
    # clock is reported, not failed.
    for core in ("fsm", "staged"):
        tests.append(
            _synth_test(
                f"riscv_measure_pico_ice_{core}",
                [
                    EXAMPLES_PYPELINE_DIR / "pico_ice/riscv/measure_top.py",
                    "--comb",
                    "-D",
                    f"CORE={core}",
                    "-D",
                    "PROGRAM=software/capacity.c",
                    "-D",
                    "WITH_TRAPS=0",
                    "-D",
                    "IMEM_SIZE=4096",
                    "-D",
                    "DMEM_SIZE=2048",
                ],
                OPEN_TOOLS,
                requires=[riscv_gcc],
            )
        )
    # End-to-end combinational sky130 timing, including both initialized memories.
    # The trap build runs the traps demo, whose CSR accesses keep the trap unit.
    for name, extra_args in (
        ("example_riscv_top", ["-D", "WITH_TRAPS=0"]),
        (
            "example_riscv_top_with_traps",
            ["-D", "WITH_TRAPS=1", "-D", "PROGRAM=software/traps.c"],
        ),
    ):
        tests.append(
            _synth_test(
                name,
                [EXAMPLES_PYPELINE_DIR / "riscv/top.py", "--comb"] + extra_args,
                DM,
                requires=[riscv_gcc],
            )
        )
    # Pipelined (non---comb) NATIVE simulation: full build first, then the
    # native sim runs with the discovered latencies emulated. Self-checking
    # elastic stream design -- proves build -> harvest -> latency-emulated
    # native sim end to end (including the .latency-sized FIFO). Not in
    # native_vs_vhdl_sim_tests.py: its VHDL/cocotb run produced no debug
    # output at all despite the build succeeding cleanly -- see that file's
    # own comment for what's known about the discrepancy.
    tests.append(
        _synth_test(
            "native_pipelined_sim_test",
            [
                INST_DIR / "self_check_stream_auto_pipeline_test.py",
                "--sim",
                "--run",
                "all",
            ],
            DM,
        )
    )
    # AUTO_PIPELINE -> make_stream_auto_fsm conversions of the qor/ QoR designs
    # (real valid/ready handshake, ready genuinely wired -- not a constant 1).
    # Each lives at qor/<domain>/auto_fsm.py -- named explicitly here rather
    # than through the SYNTH_TEST_FILES comprehension above, since that
    # derives a Test's name from the bare filename and all three share the
    # name "auto_fsm". Clock goals are lowered from each design's AUTO_PIPELINE
    # original: AUTO_FSM shares hardware across states instead of spreading it
    # across pipeline stages, so the goal that mattered for a free-running
    # pipeline does not carry over -- what matters here is a clean
    # synthesizing build, not matching the pipelined design's fmax (each
    # file's own comment records its measured floor). The multiplier is also
    # what exposed and pins the _TypeResolver array-reconstruction fix in
    # AUTO_FSM.py (an AUTO_FSM over a descended soft multiplier's local
    # partial-products array used to crash codegen with "cannot reconstruct a
    # live Python type for C type 'uint8_t[8]'").
    #
    # timeout=1800: these are the only registered tests that run AUTO_FSM's
    # min-area search (see AUTO_FSM.py's Area sweep constants), whose cost is
    # superlinear in folds-per-shared-unit -- when register_soft_mult()'s
    # default switched to a 30-level carry-save multiplier, this design (then
    # uint16 x uint16) folded 247 adds onto one unit and hung for hours with
    # no output before the fix (uint16 -> uint8) landed. Measured after the
    # fix: divider ~30-50s, sqrt ~100-200s, multiplier (the slowest, and the
    # only one of the three that actually opens up an operator) ~400-450s.
    # 1800s keeps real headroom without hiding a real regression behind the
    # 7200s category default.
    for qor_name in ("multiplier", "divider", "sqrt"):
        tests.append(
            _synth_test(
                f"qor_{qor_name}_auto_fsm_test",
                [QOR_DIR / qor_name / "auto_fsm.py"],
                DM,
                timeout=1800,
            )
        )
    # ── Per-SYN_TOOL AUTO_PIPELINE sweep matrix ──
    # One part-neutral design ("sweep_float32_test.py", a float32 adder @MAIN),
    # registered once per backend so every synthesis tool pypelinec can select
    # is proven to still run a real planned throughput sweep end to end. Before
    # this, six of the nine backends had no test at all and a refactor could
    # break them silently.
    #
    # Each entry passes only --syn_tool <tool>; the tool's own DEFAULT_PART
    # (src/<TOOL>.py) supplies the part, which is what keeps it to ONE design
    # file instead of one near-duplicate per tool.
    #
    # The goal per tool is set through Test.env, low enough to settle in a few
    # sweep iterations but above the design's unpipelined fmax so the sweep
    # must actually place cuts. Tuned by running them; see
    # docs/pypeline_TESTS.md "Per-SYN_TOOL sweep coverage".
    from known_issues_tests import SWEEP_FLOAT32_BLOCKED

    for tool, goal_mhz in SWEEP_FLOAT32_MHZ.items():
        if tool in SWEEP_FLOAT32_BLOCKED:
            # That backend cannot run here at all (license / vendor tool
            # crash, see SWEEP_FLOAT32_BLOCKED). Its entry lives in
            # known_issues_tests.py with expect_fail=True instead, so a
            # default run does not pay for a failure nobody can fix here.
            continue
        tests.append(
            _synth_test(
                f"sweep_float32_{tool}",
                [
                    INST_DIR / "sweep_float32_test.py",
                    "-D",
                    f"SWEEP_FLOAT32_MHZ={goal_mhz}",
                ]
                + SWEEP_FLOAT32_EXTRA_ARGS.get(tool, []),
                tool,
            )
        )

    # OPEN_TOOLS defaults to ECP5, so the generic entry above cannot also
    # exercise its Xilinx 7-series path. Keep that coverage and add an
    # explicit OpenXC7 sibling: this is a real characterization + iterative
    # auto-pipeline + nextpnr-xilinx timing run, not only command generation.
    tests.append(
        _synth_test(
            "sweep_float32_openxc7",
            [
                INST_DIR / "sweep_float32_test.py",
                "--part",
                "xc7a35tcpg236-1",
                "-D",
                "SWEEP_FLOAT32_MHZ=200.0",
            ],
            OPEN_TOOLS,
        )
    )
    # An AUTO_PIPELINE around 32-bit logic for the iCE40 UP5K: the timing top of
    # each function in it has 97 port bits, and the package has 39 pins (#446).
    tests.append(
        _synth_test(
            "ice40_wide_operator_ports_test",
            [INST_DIR / "ice40_wide_operator_ports_test.py", "--comb"],
            OPEN_TOOLS,
        )
    )
    # Three small iCE40 --comb builds: the feedback on an edit that doesn't cut
    # the worst path, and --fmax with --timing_compare.
    tests.append(
        Test(
            name="timing_feedback_build_test",
            category="synth_open_tools",
            cmd=[INST_DIR / "timing_feedback_build_test.py"],
            needs_out_dir=True,
        )
    )
    # --pins on iCE40: the pico-ice blink's top.bin with the board's pins, up to
    # date and missing-bitstream reruns, a port the pin file leaves out, and a
    # final build that misses its clock.
    tests.append(
        Test(
            name="ice40_bitstream_test",
            category="synth_open_tools",
            cmd=[INST_DIR / "ice40_bitstream_test.py"],
            needs_out_dir=True,
        )
    )
    # One command that simulates, then builds a bitstream: the first --sim phase
    # sees simulation-only hardware, and the second re-elaborates the device
    # design with context.is_sim=False.
    tests.append(
        Test(
            name="context_sim_pins_build_test",
            category="synth_open_tools",
            cmd=[INST_DIR / "context_sim_pins_build_test.py"],
            needs_out_dir=True,
        )
    )
    # --pins on OpenXC7: a full and a --comb build of blink.py, each checked
    # for a top.bit with the part's IDCODE and the XDC's pins placed.
    tests.append(
        Test(
            name="openxc7_bitstream_test",
            category="synth_open_tools",
            cmd=[INST_DIR / "openxc7_bitstream_test.py", "--syn_tool", "open_tools"],
            needs_out_dir=True,
        )
    )
    # The Arty example's one-command bitstream (examples/pypeline/arty/README.md).
    # The A7-100T's chip database is a separate download.
    tests.append(
        Test(
            name="openxc7_arty_bitstream_test",
            category="synth_open_tools",
            cmd=[INST_DIR / "openxc7_bitstream_test.py", "--board", "arty"],
            needs_out_dir=True,
            requires=[arty_a7_100t_chipdb],
        )
    )
    # The stage number that a report gives each pipeline register, against an
    # iCE40 netlist: the previous stage's registers must feed it.
    tests.append(
        Test(
            name="pipeline_register_names_build_test",
            category="synth_open_tools",
            cmd=[INST_DIR / "pipeline_register_names_build_test.py"],
            needs_out_dir=True,
        )
    )
    # OpenXC7 --pins builds that miss timing in the sweep or in the final run
    # exit 1 without a bitstream. Changes the frequency nextpnr reports.
    tests.append(
        Test(
            name="openxc7_final_timing_test",
            category="synth_open_tools",
            cmd=[INST_DIR / "openxc7_final_timing_test.py"],
            needs_out_dir=True,
        )
    )
    return tests


if __name__ == "__main__":
    sys.exit(main(get_tests, "PipelineC pypeline full elaboration + synthesis tests."))
