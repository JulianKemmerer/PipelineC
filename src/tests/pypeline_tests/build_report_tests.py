#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wrapper-script tests: each runs pypelinec itself (as a subprocess) and
asserts on its build LOG output or generated artifacts -- yosys/PYRTL cell
counts, "TIMING NOT MET" error text, sweep_history.json, AUTO_FSM schedule
reports. This is a real full build in every case, just with the assertion
living one process layer below the runner instead of being "exit code only"
(that's synth_tests.py).

Each Test's category names the synthesis tool its wrapper's builds use
(build_report_<tool>, one per backend in common.SYN_TOOLS). The wrapper itself
passes the matching --syn_tool (or its design sets a PART that selects the same
tool), and run_all's tool check fails the test if the log shows any other tool. DEVICE_MODELS (sky130) is the default; the few wrappers
that build no synthesis at all (--no_synth, or sim-only) also live under
build_report_device_models.

Run standalone: python3 build_report_tests.py [-j N]
"""

import sys

from common import INST_DIR, Test, main, riscv_gcc, syn_tool_category

DM = syn_tool_category("build_report", "device_models")
VIVADO = syn_tool_category("build_report", "vivado")
PYRTL = syn_tool_category("build_report", "pyrtl")
OPEN_TOOLS = syn_tool_category("build_report", "open_tools")


def get_tests() -> list:
    tests = [
        # Cold sky130, an up-to-date check and two rebuilds naming the edited C/header.
        Test(
            "riscv_firmware_rebuild_test",
            DM,
            [INST_DIR / "riscv_firmware_rebuild_test.py"],
            needs_out_dir=True,
            requires=[riscv_gcc],
        ),
    ]
    tests.append(
        Test(
            name="auto_pipeline_ram_build_test",
            category=OPEN_TOOLS,
            cmd=[
                INST_DIR / "auto_pipeline_ram_build_test.py",
                "--syn_tool",
                "open_tools",
            ],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="auto_pipeline_ram_qor_test",
            category=OPEN_TOOLS,
            cmd=[
                INST_DIR.parent / "auto_pipeline_ram_qor_bench.py",
                "--sizes",
                "65536",
                "--latencies",
                "3",
                "7",
                "9",
                "--seeds",
                "1",
                "-j",
                "1",
                "--require_improvement",
            ],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="auto_pipeline_ram_build_vivado_test",
            category=VIVADO,
            cmd=[INST_DIR / "auto_pipeline_ram_build_test.py", "--syn_tool", "vivado"],
            needs_out_dir=True,
        )
    )
    # make_ram and make_auto_pipeline_ram under reset_registers="all" still map
    # to block RAM (only valid bits reset), on ECP5 and on Vivado
    for tool, category in (("open_tools", OPEN_TOOLS), ("vivado", VIVADO)):
        tests.append(
            Test(
                name=f"ram_reset_inference_{tool}_test",
                category=category,
                cmd=[INST_DIR / "ram_reset_inference_test.py", "--syn_tool", tool],
                needs_out_dir=True,
            )
        )

    tests.append(
        Test(
            name="auto_comb_delay_opt_build_test",
            category=DM,
            cmd=[INST_DIR / "auto_comb_delay_opt_build_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    tests.append(
        Test(
            name="auto_comb_area_opt_build_test",
            category=DM,
            cmd=[INST_DIR / "auto_comb_area_opt_build_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # A native testbench simulated on the hardware built for another top in
    # its --out_dir: no build, built latencies, the value the build read for a
    # tag it never built, and the refusals (an undecided tag, a call of a tag
    # the build only read, a changed parameter or source, another compiler's
    # hardware); the same build again is up to date; --rebuild builds; a new
    # build removes the record. One cold and one warm (--rebuild) sky130 build,
    # an up-to-date run, eight native runs and a --no_synth build.
    tests.append(
        Test(
            name="built_hardware_sim_test",
            category=DM,
            cmd=[INST_DIR / "built_hardware_sim_test.py"],
            needs_out_dir=True,
        )
    )
    # A ROM whose words come from a data file the design declares with
    # depends_on: the build records the file, the same build again is up to
    # date, an edited word builds again into the hardware, a testbench on the
    # earlier build refuses the edited file, and a missing file stops the
    # import naming it. Two small sky130 builds, an up-to-date run, two native
    # runs (one refused) and one failing run.
    tests.append(
        Test(
            name="depends_on_test",
            category=DM,
            cmd=[INST_DIR / "depends_on_test.py"],
            needs_out_dir=True,
        )
    )
    # The design diagram a build writes: MAIN and AUTO_PIPELINE latencies equal
    # built_hardware.json's, measured delays and zero-clock offsets are
    # recorded, the pipelined operators' latencies are recorded, a --no_synth
    # build writes the same structure, and a failed build removes the old
    # page. One sky130 build, one --no_synth build and one failing parse.
    tests.append(
        Test(
            name="diagram_build_test",
            category=DM,
            cmd=[INST_DIR / "diagram_build_test.py"],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="generated_naming_build_test",
            category=DM,
            cmd=[INST_DIR / "generated_naming_build_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # --module_prefix (#400): one source built as VARIANT 2 and 3 declares the
    # same entity, c_structs_pkg and global_wires_pkg names with different
    # text. Seven --comb --no_synth builds (six side by side, two of them
    # with --verilog, then one rebuild; ~40 s): the prefixed pair links in
    # one GHDL library, each core computing its own variant, and in one Yosys
    # design; the unprefixed pair shows the clash; a Vivado-part and a
    # Quartus-part build check their file lists; flag handling around the
    # final files.
    tests.append(
        Test(
            name="module_prefix_build_test",
            category=DM,
            cmd=[INST_DIR / "module_prefix_build_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # Unreachable goal: under sky130 the sweep stops on the
    # prediction-independent plateau. (The wrapper's --syn_tool pyrtl mode,
    # which checks the empirical-floor stop instead, is kept for manual runs
    # but not registered: one tool per test.)
    tests.append(
        Test(
            name="sweep_floor_detect_test",
            category=DM,
            cmd=[
                INST_DIR / "sweep_floor_detect_test.py",
                "--syn_tool",
                "device_models",
            ],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="sweep_unpipelinable_test",
            category=DM,
            cmd=[INST_DIR / "sweep_unpipelinable_test.py"],
            needs_out_dir=True,
        )
    )
    tests.append(
        Test(
            name="sweep_planless_test",
            category=DM,
            cmd=[INST_DIR / "sweep_planless_test.py"],
            needs_out_dir=True,
        )
    )
    # Full-sweep stream_auto_pipeline_test.py at 100 MHz, requiring pipelining.
    # Assert the AUTO_PIPELINE .latency pin-and-confirm loop (pass 2 discovers a
    # real >0 latency, one seeded confirmation syn passes with no fallback
    # sweep and no pass 3, harvested latency appears in sweep_history.json).
    tests.append(
        Test(
            name="auto_pipeline_latency_test",
            category=DM,
            cmd=[INST_DIR / "auto_pipeline_latency_test.py"],
            needs_out_dir=True,
        )
    )
    # Latency memory end to end (sky130, measured 14 min warm; 25 min cold/concurrent):
    # a same-goal rebuild replays
    # every MAIN in one store-hit confirmation; a lower-goal store piece starts
    # a higher goal in another output directory, a higher-goal one is ignored;
    # --no_latency_memory, hints, an edited callee's stale piece, and a failing
    # MAIN keeping its old pieces while a met MAIN records its own
    tests.append(
        Test(
            name="latency_memory_build_test",
            category=DM,
            cmd=[INST_DIR / "latency_memory_build_test.py"],
            needs_out_dir=True,
        )
    )
    # AUTO_PIPELINE latency constraints end to end: latency=2 / start_latency=1
    # call sites built with exactly those counts and the pin-and-confirm pass
    # skipped (every .latency read already matched), plus a max_latency=1 cap
    # that stops an unreachable goal promptly with a warning naming it. Then
    # make_stream_auto_pipeline(..., start_latency=1): a matching seed sizes the
    # bootstrap FIFO and skips pass 2; a too-small seed still grows (pass 2).
    tests.append(
        Test(
            name="auto_pipeline_constraints_test",
            category=DM,
            cmd=[INST_DIR / "auto_pipeline_constraints_test.py"],
            needs_out_dir=True,
        )
    )
    # -D through the drivers: VHDL changes, the printed/recorded parameter
    # table, --list_params, bad values and names, injected globals, native sim
    # from pypeline_sim.py and pypelinec, and identical values in every pass of
    # a re-elaborating sky130 build (~5 min, that one build).
    tests.append(
        Test(
            name="design_params_build_test",
            category=DM,
            cmd=[INST_DIR / "design_params_build_test.py"],
            needs_out_dir=True,
        )
    )
    # The first --sim phase sees simulation-only hardware; the second phase
    # re-elaborates the device design with context.is_sim=False.
    tests.append(
        Test(
            name="context_sim_pins_build_test",
            category=DM,
            cmd=[INST_DIR / "context_sim_pins_build_test.py"],
            needs_out_dir=True,
        )
    )
    # start_latency= is only a starting guess: a repeated helper inside a
    # start_latency=1 region takes the same mini-sweep lock and reaches the
    # same depth as the untagged call site, with delays that are too short on
    # purpose. Then the latency memory: a same-goal rebuild replays from the
    # store with no new synthesis, an edit outside the helper reuses its
    # remembered lock, and a raised goal starts the mini-sweep from it (five
    # builds).
    tests.append(
        Test(
            name="auto_pipeline_region_minisweep_test",
            category=DM,
            cmd=[INST_DIR / "auto_pipeline_region_minisweep_test.py"],
            needs_out_dir=True,
        )
    )
    # An imported function tagged directly is its region's root: its critical
    # path is found by the root instance's label path, the root itself is
    # mini-swept and locked, and it reaches the depth of tagging a one-line
    # wrapper instead (#387), and of a build with the delays as measured, which
    # needs no mini-sweep (three builds).
    tests.append(
        Test(
            name="region_root_minisweep_test",
            category=DM,
            cmd=[INST_DIR / "region_root_minisweep_test.py"],
            needs_out_dir=True,
        )
    )
    # C frontend `#pragma AUTOPIPELINE N`: a fixed latency, built with exactly
    # N clocks even by a --comb build.
    tests.append(
        Test(
            name="auto_pipeline_c_pragma_test",
            category=DM,
            cmd=[INST_DIR / "auto_pipeline_c_pragma_test.py"],
            needs_out_dir=True,
        )
    )
    # A wiring-only helper under a fixed-latency AUTO_PIPELINE region leaves
    # its generated CONST_REF_RD children unmeasured by the delay walk. They
    # must still classify recursively as zero-delay so the real build reaches
    # the requested two-register implementation instead of crashing while
    # constructing the zero-clock pipeline map.
    tests.append(
        Test(
            name="zero_delay_helper_build_test",
            category=DM,
            cmd=[INST_DIR / "zero_delay_helper_build_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # AUTO_MULTI_CYCLE under a real Vivado sweep (Xilinx part): from the default start
    # the sweep raises the multi-cycle count until timing is met, pass 2
    # re-elaborates the handshake and the pipelined native sim asserts it
    # waits latency + 1 cycles; restarting at that count settles immediately
    # with pass 2 skipped; a max_latency=1 cap fails the build naming it.
    tests.append(
        Test(
            name="auto_multi_cycle_sweep_test",
            category=VIVADO,
            cmd=[INST_DIR / "auto_multi_cycle_sweep_test.py"],
            needs_out_dir=True,
        )
    )
    # Per-bit endpoint preservation and real setup/hold coverage with inferred DSPs.
    tests.append(
        Test(
            name="mcp_dsp_packing_test",
            category=VIVADO,
            cmd=[INST_DIR / "mcp_dsp_packing_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # ── AUTO_FSM: pure function -> resource-shared FSM ──
    # Full build of auto_fsm_test.py plus assertions on the schedule: several
    # same-kind operations folded onto fewer shared units, latency matching the
    # state count, and exactly ONE instance of each shared unit in the
    # generated VHDL (the sharing claim, checked in the output rather than
    # trusted from the scheduler's own report).
    tests.append(
        Test(
            name="auto_fsm_latency_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_latency_test.py"],
            needs_out_dir=True,
        )
    )
    # A copy of a warm output directory (what pypeline_sim_debug.py gives each
    # sim run) re-synthesizes no DEVICE_MODELS leaf: no generated file may
    # change between parse passes, and cache identity must not depend on the
    # directory's location.
    tests.append(
        Test(
            name="warm_copy_no_resynth_test",
            category=DM,
            cmd=[INST_DIR / "warm_copy_no_resynth_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # The reason AUTO_FSM exists: builds the same design as parallel
    # combinational logic and as a scheduled FSM, and compares yosys cell
    # counts. Guards against a regression that keeps working and meeting timing
    # while quietly no longer sharing anything.
    tests.append(
        Test(
            name="auto_fsm_resources_compare_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_resources_compare_test.py"],
            needs_out_dir=True,
        )
    )
    # The minimum-area search, built both ways and compared on yosys cell
    # counts. This is the ONLY place a real area number enters the picture: the
    # search itself ranks candidates with an internal model, because timing is
    # the only quantity every synthesis backend reports in a parseable form.
    # So this test is where that model is held to account.
    tests.append(
        Test(
            name="auto_fsm_area_sweep_compare_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_area_sweep_compare_test.py"],
            needs_out_dir=True,
        )
    )
    # Compare the chosen design against real mapped alternatives. Staying at
    # the sharing-everything anchor is valid; no move is required. The default
    # must remain within 3% of the smallest measured implementation.
    # Four sequential full builds (default, share-everything, and two forced
    # points), each verifying a distinct point of the search space -- this is
    # the slowest AUTO_FSM test in the suite (measured 840-1800s across three
    # runs). timeout=2700 documents that cost as known rather than letting it
    # run against the 7200s category default unremarked.
    tests.append(
        Test(
            name="auto_fsm_min_area_verify_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_min_area_verify_test.py"],
            needs_out_dir=True,
            timeout=2700,
        )
    )
    # Same question as the two tests above -- does ranking candidates with a
    # model actually pick the smaller real design? -- but under real sky130
    # synthesis (docs/AUTO_FSM_DESIGN.md section 3.8): real cached leaf/
    # register/multiplexer um2 vs the abstract per-bit model, judged by real
    # measured area rather than yosys cell counts. Three real sky130 builds
    # of qor/divider/auto_fsm.py, so this is the slowest AUTO_FSM build_report
    # test in the file.
    tests.append(
        Test(
            name="auto_fsm_real_area_compare_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_real_area_compare_test.py"],
            needs_out_dir=True,
        )
    )
    # The FSM's CONTROL path, built under both --auto_fsm_ctl modes and compared
    # on yosys cell counts, plus the timing consequence on a design that sits at
    # its clock goal. Guards the constant-table decode that replaced v2's
    # per-state comparator chains -- a regression there is invisible to every
    # correctness test in this suite, since both control paths compute the same
    # thing.
    tests.append(
        Test(
            name="auto_fsm_ctl_compare_test",
            category=PYRTL,
            cmd=[INST_DIR / "auto_fsm_ctl_compare_test.py"],
            needs_out_dir=True,
        )
    )
    # max_latency= as a HARD constraint, both halves: a cap the tool can meet
    # is met (by unsharing, the only thing that shortens a schedule), and a cap
    # it cannot meet fails the build with a message naming the latency actually
    # needed -- rather than quietly returning a slower FSM.
    tests.append(
        Test(
            name="auto_fsm_max_latency_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_max_latency_test.py"],
            needs_out_dir=True,
        )
    )
    # Synthesis iterations that find a critical path inside an AUTO_FSM and fix
    # it: a deliberately loose starting budget over-packs the states, the first
    # build misses the clock, and the driver must tighten the budget and
    # reschedule until it passes -- the AUTO_FSM analogue of the sweep adding
    # pipeline stages.
    tests.append(
        Test(
            name="auto_fsm_timing_iter_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_timing_iter_test.py"],
            needs_out_dir=True,
        )
    )
    # ...and the other half: when rescheduling cannot move the critical path
    # (sky130, a goal above the FSM's input-capture fanout path), the driver
    # stops after the first tightened build that gains no fmax, instead of
    # shrinking the budget into gate-level schedules and a 30-minute hang.
    tests.append(
        Test(
            name="auto_fsm_tighten_stall_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_tighten_stall_test.py"],
            needs_out_dir=True,
        )
    )
    # An AUTO_FSM sized from an AUTO_PIPELINE depth (lanes = depth + 2, the
    # WireGuard Poly1305 shape): the sweep pipelines the divider, and the call
    # site the pin-and-confirm re-elaboration creates must be scheduled before
    # the confirmation synthesis instead of stopping the build. About 5
    # minutes standalone (one sweep plus one confirmation).
    tests.append(
        Test(
            name="auto_fsm_latency_sized_test",
            category=DM,
            cmd=[INST_DIR / "auto_fsm_latency_sized_test.py"],
            needs_out_dir=True,
        )
    )
    # @initial/@final hooks through a sky130 build + native sim, and a --comb
    # build + cocotb+GHDL sim: only simulation runs the hooks, around its clock loop
    tests.append(
        Test(
            name="hooks_order_native_pipelined",
            category=DM,
            cmd=[INST_DIR / "hooks_order_test.py", "--variant", "native_pipelined"],
            needs_out_dir=True,
            requires=["yosys"],
        )
    )
    tests.append(
        Test(
            name="hooks_order_vhdl_comb",
            category=DM,
            cmd=[INST_DIR / "hooks_order_test.py", "--variant", "vhdl_comb"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # Regression guard for src/COCOTB.py's PASS/FAIL reporting: runs one
    # passing and two failing designs through --cocotb --ghdl --run all and
    # asserts each is scored correctly. See COCOTB.py's CHECK_COCOTB_RESULTS
    # docstring for the bug this guards (every --run all sim used to report
    # FAIL in cocotb's own summary regardless of the actual outcome). The
    # second failing design fails a sim_assert on the sim_finish() cycle.
    tests.append(
        Test(
            name="cocotb_verdict_test",
            category=DM,
            cmd=[INST_DIR / "cocotb_verdict_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # A sim_print on the cycle a sim_assert fails appears in the cocotb + GHDL
    # log as in native simulation. The message prints that cycle's values and
    # stops the character-array tag at its first NUL.
    # Both simulations fail on the assertion, so the wrapper compares their
    # output. About 15 seconds: one native and one GHDL run.
    tests.append(
        Test(
            name="sim_assert_fail_print_test",
            category=DM,
            cmd=[INST_DIR / "sim_assert_fail_print_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # --cocotb --ghdl --wave: GHDL writes the .vcd/.fst/.ghw asked for (its
    # --vcd=/--fst=/--wave= option), and cocotb/top.vcd without --wave
    tests.append(
        Test(
            name="waves_ghdl",
            category=DM,
            cmd=[INST_DIR / "waves_test.py", "--variant", "ghdl"],
            needs_out_dir=True,
            requires=["ghdl", "cocotb-config"],
        )
    )
    # Global wires below the root of a pipelined function and VOLATILE ones:
    # per-instance hardware timing self-checked under cocotb+GHDL, and the
    # native sim refusals (SimPipelineModelError) for what it cannot model.
    tests.append(
        Test(
            name="global_wire_pipeline_instance_test",
            category=DM,
            cmd=[INST_DIR / "global_wire_pipeline_instance_test.py"],
            needs_out_dir=True,
            requires=["ghdl"],
        )
    )
    # Subtracts split over pipeline stages match unsplit ones under cocotb +
    # GHDL, in the VHDL written for Yosys flows (the carry is an extra low bit)
    # and in the one for the other tools (a third operand). About 45 seconds each.
    for variant in ("yosys", "no_yosys"):
        tests.append(
            Test(
                name=f"split_minus_{variant}",
                category=PYRTL,
                cmd=[INST_DIR / "split_minus_test.py", "--variant", variant],
                needs_out_dir=True,
                requires=["yosys", "ghdl", "cocotb-config"],
            )
        )
    # AUTO_PIPELINE(latency=N) pipelines of the RISC-V execute unit and smaller
    # functions match the same functions without registers under cocotb + GHDL,
    # comparing the wrong cycle fails, and a second build under another
    # PYTHONHASHSEED writes the same VHDL. About 2 minutes.
    tests.append(
        Test(
            name="scheduled_pipeline_test",
            category=PYRTL,
            cmd=[INST_DIR / "scheduled_pipeline_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl", "cocotb-config"],
        )
    )
    # Coarse sweeps of a MAIN without a clock goal run to their end: one register
    # at a time until another shortens no stage, exactly N registers, and beside a
    # MAIN that can't take any. About 15 seconds.
    tests.append(
        Test(
            name="coarse_sweep_test",
            category=PYRTL,
            cmd=[INST_DIR / "coarse_sweep_test.py"],
            needs_out_dir=True,
            requires=["yosys"],
        )
    )
    # With an empty delay cache, the narrower operators whose delays price the
    # pieces of a split adder are timed once, and the build that times them
    # writes the same VHDL as the next one, which reads them. About 25 seconds.
    tests.append(
        Test(
            name="scheduled_pipeline_cold_cache_test",
            category=DM,
            cmd=[INST_DIR / "scheduled_pipeline_test.py", "--cold_cache"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # The scheduler splits MUXes where their delay depends on their width: the
    # execute unit's pipelines with registers inside MUXes keep their results in
    # GHDL. About 20 seconds.
    tests.append(
        Test(
            name="scheduled_pipeline_split_mux_test",
            category=DM,
            cmd=[INST_DIR / "scheduled_pipeline_test.py", "--split_muxes"],
            needs_out_dir=True,
            requires=["yosys", "ghdl", "cocotb-config"],
        )
    )
    # The top level's global-wire connections are the same under every
    # PYTHONHASHSEED (VHDL.GLOBAL_WIRE_CONNECTIONS, issue #380): two --no_synth
    # builds of one design with wires read by two functions, top.vhd compared.
    tests.append(
        Test(
            name="top_level_reader_order_test",
            category=DM,
            cmd=[INST_DIR / "top_level_reader_order_test.py"],
        )
    )
    # Regression guard for the D1 fix (RAW_VHDL.SPLIT_KIND_1LL leaves -
    # MUX/AND/OR/XOR - expose real operation boundaries without pretending
    # their one logic level has an arbitrary interior): a serial 1LL-only gate
    # chain under real sky130 timing must never let one of them exceed its
    # real slice ceiling, must still get pipelined at all (not collapse
    # into one uncuttable atomic span), and must show up in the fmax floor
    # report as a real bottleneck instead of "no unsliceable spans".
    tests.append(
        Test(
            name="leaf_1ll_cap_test",
            category=DM,
            cmd=[INST_DIR / "leaf_1ll_cap_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # Regression guard for two process-nondeterminism bugs that defeated
    # --continue's synthesis-log reuse on designs with sequential runtime
    # variable-index array writes (found via wireguard-fpga): unstable
    # VAR_REF_ASSIGN/VAR_REF_RD/CONST_REF_RD entity NAMES (a repr memory
    # address leaking through str(ast_node) into a name hash) and unstable
    # entity CONTENT (PYTHONHASHSEED-salted set iteration order leaking into
    # generated VHDL line order). Builds real sky130 synthesis twice into the
    # same out_dir (names + log reuse) and once each into two independent
    # out_dirs (byte-identical content).
    tests.append(
        Test(
            name="var_ref_naming_test",
            category=DM,
            cmd=[INST_DIR / "var_ref_naming_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # Regression guard for a third process-nondeterminism bug in the same
    # family as var_ref_naming_test above, this time in
    # LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE's duplicate-submodule
    # collapsing pass: the "_lNN_lMM" source-coordinate fragment of a
    # collapsed instance's name was built by iterating a set of ASTMeta
    # directly, and ASTMeta.__hash__ is a PYTHONHASHSEED-salted str hash.
    # Pins PYTHONHASHSEED to two seeds confirmed to disagree pre-fix and
    # diffs the resulting VHDL byte-for-byte -- a bare repeat-build only
    # catches a 2-element set flip about half the time. Uses --comb
    # --no_synth so it needs no yosys/ghdl and runs in seconds.
    tests.append(
        Test(
            name="duplicate_collapse_naming_test",
            category=DM,
            cmd=[INST_DIR / "duplicate_collapse_naming_test.py"],
            needs_out_dir=True,
        )
    )
    # Synthesis result reuse (SYN.py): the input manifest, out_dir log
    # validation and the shared store in-process, then PyRTL builds -- an
    # operand swap keeps every name yet must re-synthesize and rewrite the
    # final pipelined VHDL in a reused --out_dir (both failed before), two
    # output directories sharing --syn_cache, earlier runs of f and g used
    # instead of estimates (store, output directory, --no_hier_syn, and
    # --no_stored_measurements off), and a simulation-only -D reusing every
    # result. About a minute.
    tests.append(
        Test(
            name="syn_cache_test",
            category=PYRTL,
            cmd=[INST_DIR / "syn_cache_test.py", "--cases", "pyrtl"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # The same file's --yosys_json case: the netlist export is a yosys run
    # (OPEN_TOOLS), so it sits in that tool's category. It must run even when
    # the store holds an identical export, since a hit restores only a log.
    tests.append(
        Test(
            name="syn_cache_netlist_test",
            category=OPEN_TOOLS,
            cmd=[INST_DIR / "syn_cache_test.py", "--cases", "netlist"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # A design that synthesizes away to nothing (no top-level outputs) must
    # fail its pipelined build with the clear PYRTL "no timing paths" error --
    # not the old divide-by-zero / float-parse failure, and not by getting
    # stuck in the single-stateful-main coarse sweep first.
    tests.append(
        Test(
            name="pyrtl_no_timing_paths_build_report_test",
            category=PYRTL,
            cmd=[INST_DIR / "pyrtl_no_timing_paths_build_report_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # Regression guard for the D2 fix (RAW_VHDL._EQUAL_WIDTH_BITS_PER_STAGE_
    # DICT) and the §6a/§6b reporting fixes, against a real multi-cut sky130
    # build in both the planned sweep and --coarse paths.
    tests.append(
        Test(
            name="split_model_build_report_test",
            category=DM,
            cmd=[INST_DIR / "split_model_build_report_test.py"],
            needs_out_dir=True,
            requires=["yosys", "ghdl"],
        )
    )
    # area_estimate_build_report_test (sky130 area estimate and measurement
    # reporting) is in known_issues_tests.py until #393 is fixed.
    # The generated host module: a real build writes one in <out_dir>/software/
    # whose bytes agree with pypeline's own type_to_bytes for the design's type.
    tests.append(
        Test(
            name="host_types_build_test",
            category=DM,
            cmd=[INST_DIR / "host_types_build_test.py"],
            needs_out_dir=True,
        )
    )
    # The pico-ice i2s_rx_eth_tx example for both boards (--comb --no_synth, no
    # synthesis tool): top-level pins, the RMII pin swap of the pico2-ice,
    # clock crossings, and the generated host module's bytes for a sample pair.
    tests.append(
        Test(
            name="pico_ice_i2s_rx_eth_tx_test",
            category=DM,
            cmd=[INST_DIR / "pico_ice_i2s_rx_eth_tx_test.py"],
            needs_out_dir=True,
        )
    )
    return tests


if __name__ == "__main__":
    sys.exit(
        main(
            get_tests,
            "PipelineC pypeline build-log/artifact wrapper-script tests.",
        )
    )
