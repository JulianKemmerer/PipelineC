#!/usr/bin/env python3
"""Sweep recovery, fresh locks, opaque refinement and flattened STA attribution.

No vendor tools run. The actual sweep loop handles placement, feedback, fallback,
floor stops and snapshots; only backend timing is scripted.
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import AUTO_MULTI_CYCLE as MCP
import SYN
import SWEEP
import VHDL
from scripted_sweep_backend import (
    FAKE_LOCK,
    SCRIPTED_SWEEP,
    FakeLogic,
    FakeParserState,
    ScriptedBackend,
    path,
)
from sweep_evidence_test import _run_trim_sweep


def test_flattened_device_model_paths_still_check_every_main():
    ps = FakeParserState({name: FakeLogic(name) for name in ("heavy", "light")})
    ps.main_mhz = {"heavy": 30, "light": 30}
    ps.clk_cross_var_info = {}
    params = SimpleNamespace(TimingParamsLookupTable={})
    report = path("unused", 33.9745)
    report.start_reg_name = "$auto$ff.cc:266:slice$336"
    report.end_reg_name = "$auto$ff.cc:266:slice$341"
    report.netlist_resources = {"$abc$2194$auto$blifparse.cc:396:parse_blif$4643"}
    with patch.object(VHDL, "GET_ENTITY_NAME", lambda inst, *a: inst):
        with patch.object(SYN, "SYN_TOOL", SYN.DEVICE_MODELS):
            assert SWEEP.GET_MAIN_INSTS_FOR_PATH_REPORT(report, ps, params) == {
                "heavy", "light"
            }
        # A vendor path outside the MAINs can belong to a built-in FIFO.
        with patch.object(SYN, "SYN_TOOL", SYN.VIVADO):
            assert SWEEP.GET_MAIN_INSTS_FOR_PATH_REPORT(report, ps, params) == set()


def test_failed_zero_cut_probe_recovers_after_mcp_count_repair():
    group = MCP.AutoMultiCycleGroup("g", SWEEP.LOGIC.AutoMultiCycleConstraint("g"))

    def reports(cuts, params, paths, main):
        if cuts == 0 and params.auto_multi_cycle_ncycles["g"] == 1:
            paths.append(path(main, 12.0, pair="mcp"))

    def seed(ps, params):
        params.auto_multi_cycle_ncycles["g"] = 1

    patches = [
        (MCP, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", lambda ps: {"g": group}),
        (MCP, "SEED_COUNTS", seed),
        (MCP, "PROPOSE_CONFIRM_DOWN", lambda *a: {}),
        (
            MCP,
            "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT",
            lambda p, *a: group if "/mcp/" in p.start_reg_name else None,
        ),
    ]
    observed, retained = _run_trim_sweep(
        {1: [9.95, 2], 0: [11.95]},
        effort=1,
        initial_cuts=1,
        report_hook=reports,
        extra_patches=lambda ps, pipe: patches,
    )
    assert observed == [1, 0, 1], observed
    assert retained == 1


def test_failed_trim_tests_a_new_helper_lock_before_restoring_the_met_snapshot():
    def patches(ps, pipe):
        def minisweep(func, plan, ps_):
            assert func == "pipe_root"
            plan.locked[pipe] = FAKE_LOCK(pipe, ps, fixed=True)
            plan.last_failing_total_cuts = None
            return True

        return [
            (SWEEP, "RESOLVE_PIPELINABLE_HOTSPOT", lambda *a: ("pipe_root", None, "")),
            (SWEEP, "TRY_HOTSPOT_MINISWEEP", minisweep),
        ]

    observed, retained = _run_trim_sweep(
        {4: [9.0], 3: [12.0], 1: [8.0]}, effort=1, extra_patches=patches
    )
    assert observed == [4, 3, 1], observed
    assert retained == 1


def test_opaque_path_is_refined_after_combinational_fallback_before_floor_stop():
    """'a' fails at the 15 ns its stateful FIFO is modeled with, first by a path in a
    helper, then by one in opaque text. The sweep stops at that floor only once the
    delays on the path are measured: the helper's, then the text's, which are what
    makes 'a' meet."""
    marker = SWEEP.LOGIC.SUBMODULE_MARKER
    main, helper, opaque = (FakeLogic(n) for n in ["a", "helper", "opaque"])
    fifo = FakeLogic("fifo", state=True)
    main.CALL("h", helper)
    main.CALL("o", opaque)
    main.CALL("f", fifo)
    ps = FakeParserState(
        {
            "a": main,
            "a" + marker + "h": helper,
            "a" + marker + "o": opaque,
            "a" + marker + "f": fifo,
        }
    )
    ps.main_mhz = {"a": 100}
    for logic in ps.FuncLogicLookupTable.values():
        logic.delay, logic.delay_is_estimated = 150, logic in (helper, opaque)
    opaque.delay, opaque.vhdl_module_text = 0, "opaque implementation"

    measured = []

    def measure(funcs, ps_, refine_opaque=False):
        measured.append(set(funcs))
        assert "opaque" not in funcs or refine_opaque
        for f in funcs:
            ps.FuncLogicLookupTable[f].delay_is_estimated = False
        return set(funcs)

    def rule(ps_, params):
        if not opaque.delay_is_estimated:
            return [path("a", 5.0, pair="opaque")]
        return [
            path("a", 15.0, pair="helper" if helper.delay_is_estimated else "opaque")
        ]

    # Every decision is a build of its own, as if each changed the hardware
    signatures = iter(range(100))
    result = SCRIPTED_SWEEP(
        ps,
        ScriptedBackend(rule),
        [
            (SYN, "HIER_SYN_MODE", "leaf"),
            (SYN, "MEASURE_DELAYS", measure),
            (
                SYN,
                "PATH_DELAY_IS_MEASURABLE",
                lambda l, ps_, refine_opaque=False: l is helper
                or (l is opaque and refine_opaque),
            ),
            (SWEEP, "RUN_HOTSPOT_MINISWEEP", lambda *a: False),
            (SWEEP, "IMPLEMENTATION_SIGNATURE", lambda *a: next(signatures)),
            (SWEEP, "MAX_SWEEP_ITERS", 2),
        ],
    )
    assert measured == [{"helper"}, {"opaque"}], measured
    assert not result.sweep_timing_failures, result.sweep_timing_failures


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
