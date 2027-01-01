#!/usr/bin/env python3
"""Sweep identity, concrete replay and common timing evidence contracts."""

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../../.."))
import AUTO_PIPELINE
import LOGIC
import SWEEP
import SYN
import VIVADO
from typed_pipeline_placement_test import FakeLogic, FakeParserState


def test_concrete_lock_replays_identical_descendants_after_model_refresh():
    marker = SWEEP.LOGIC.SUBMODULE_MARKER
    root = FakeLogic("helper")
    mul = FakeLogic("mul")
    add = FakeLogic("add")
    reducer = FakeLogic("reducer")
    root.submodule_instances = {"m": "mul", "a": "add", "r": "reducer"}
    ps = FakeParserState(
        {
            "main": root,
            "main" + marker + "m": mul,
            "main" + marker + "a": add,
            "main" + marker + "r": reducer,
        }
    )
    table = {
        i: AUTO_PIPELINE.TimingParams(i, l) for i, l in ps.LogicInstLookupTable.items()
    }
    for local, cycles in [("m", 1), ("a", 1), ("r", 4)]:
        table["main" + marker + local].SET_SLICES(
            [(n + 1) / (cycles + 1) for n in range(cycles)]
        )
    expected = table["main"].GET_HASH_EXT(table, ps)
    snapshot = AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE("main", table, ps)
    old_model = SWEEP.SUBTREE_MODEL_FINGERPRINT("main", ps)
    reducer.delay = 10000
    assert old_model != SWEEP.SUBTREE_MODEL_FINGERPRINT("main", ps)
    fresh = {
        i: AUTO_PIPELINE.TimingParams(i, l) for i, l in ps.LogicInstLookupTable.items()
    }
    plan = SWEEP.MainSweepPlan("main", 80)
    plan.locked["main"] = SWEEP.MiniSweepLock(
        [0.2, 0.4, 0.6, 0.8],
        concrete=snapshot,
        model_fingerprint=old_model,
        winner_hash=expected,
    )
    from unittest.mock import patch

    with patch.object(AUTO_PIPELINE, "CHECK_ADDED_LATENCY_CONTEXT"), patch.object(
        SWEEP, "APPLY_PIPELINE_PLACEMENTS", side_effect=lambda _, ps, t: t
    ), patch.object(
        AUTO_PIPELINE,
        "ADD_SLICES_DOWN_HIERARCHY_TIMING_PARAMS_AND_WRITE_VHDL_PACKAGES",
        side_effect=AssertionError("fractional replay"),
    ):
        SWEEP.APPLY_LOCKS(plan, ps, fresh)
    assert fresh["main"].GET_HASH_EXT(fresh, ps) == expected
    assert [len(fresh["main" + marker + x]._slices) for x in ("m", "a", "r")] == [
        1,
        1,
        4,
    ]


def test_input_identity_follows_tool_inputs_not_location_or_provenance():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        manifests = []
        for name in ("a", "b"):
            p = root / name
            p.mkdir()
            (p / "logic.vhd").write_text("entity logic is end;")
            (p / "clock.xdc").write_text("create_clock -period 10 [get_ports clk]")
            tcl = f"read_vhdl -vhdl2008 -library work {{{p}/logic.vhd}}\nread_xdc {{{p}/clock.xdc}}\nwrite_checkpoint {p}/top.dcp\n"
            manifests.append(VIVADO.INPUT_MANIFEST(tcl, "part", "2019.2", p))
        assert manifests[0]["signature"] == manifests[1]["signature"]
        (p / "clock.xdc").write_text("create_clock -period 25 [get_ports clk]")
        changed = VIVADO.INPUT_MANIFEST(tcl, "part", "2019.2", p)
        assert changed["signature"] != manifests[1]["signature"]
        assert (
            VIVADO.INPUT_MANIFEST(tcl + "report_timing\n", "part", "2019.2", p)[
                "signature"
            ]
            != changed["signature"]
        )


def test_requested_overflow_survives_final_table_at_capacity():
    header = "| Site Type | Used | Fixed | Available | Util% |\n"
    text = (
        "WARNING: [Synth 8-3323] Resources of type DSP have been overutilized. Used = 768, Available = 740.\n"
        + header
        + "| DSPs | 740 | 0 | 740 | 100.00 |\n"
    )
    report = VIVADO.PARSE_UTILIZATION(text)
    assert report["status"] == "over_capacity"
    assert report["resources"]["DSPs"]["used"] == 740
    assert report["overutilization"][0]["used"] == 768
    assert (
        VIVADO.PARSE_UTILIZATION(text.replace("DSP", "LUT"))["status"]
        == "over_capacity"
    )
    assert VIVADO.PARSE_UTILIZATION("")["status"] == "unknown"
    # Verbatim from the shared WireGuard 70 MHz confirmation (latency-sized
    # MAC lanes C=7): Vivado remaps the excess into LUTs and its table caps
    # at the device's 740, but the requested 960 is the fit evidence.
    real = (
        "WARNING: [Synth 8-3323] Resources of type DSP have been overutilized. "
        "Used = 960, Available = 740. Use report_utilization command for details.\n"
        + header
        + "| DSPs | 740 | 0 | 740 | 100.00 |\n"
    )
    report = VIVADO.PARSE_UTILIZATION(real)
    assert report["status"] == "over_capacity"
    assert report["resources"]["DSPs"]["used"] == 740
    assert report["overutilization"][0]["used"] == 960
    assert report["overutilization"][0]["available"] == 740


def test_utilization_tables_are_read_by_header_columns():
    # Vivado 2019.2 (5 columns) and newer releases (extra Prohibited column).
    old = "| Site Type | Used | Fixed | Available | Util% |\n| DSPs | 512 | 0 | 740 | 69.19 |\n"
    new = "| Site Type | Used | Fixed | Prohibited | Available | Util% |\n| DSPs | 800 | 0 | 0 | 740 | 108.11 |\n"
    assert VIVADO.PARSE_UTILIZATION(old)["resources"]["DSPs"] == dict(used=512, available=740)
    report = VIVADO.PARSE_UTILIZATION(new)
    assert report["resources"]["DSPs"] == dict(used=800, available=740)
    assert report["status"] == "over_capacity"
    # Rows under other tables (e.g. primitives) are never read as capacity.
    other = "| Ref Name | Used | Functional Category |\n| DSP48E1 | 740 | Block Arithmetic |\n"
    assert VIVADO.PARSE_UTILIZATION(other)["status"] == "unknown"


def test_bank_dedup_keeps_fields_and_pipeline_stage():
    bank = SYN.PATH_REGISTER_BANK
    assert bank("m/reg[field][2][17]") == bank("m/reg[field][7][22]")
    assert bank("m/reg[field][17]") != bank("m/reg[other][17]")
    assert bank("m/reg[raw_hdl_pipeline][1][return_output][45]") != bank(
        "m/reg[raw_hdl_pipeline][2][return_output][45]"
    )
    paths = [
        SimpleNamespace(
            start_reg_name="m/launch[%d]" % i,
            end_reg_name="m/capture[%d]" % i,
            path_group="clk",
            slack_ns=-i,
        )
        for i in range(649)
    ]
    groups = SYN.DISTINCT_PATHS(paths)
    assert (
        len(groups) == 1
        and groups[0]["member_count"] == 649
        and groups[0]["path"].slack_ns == -648
    )


def test_incomplete_and_errored_logs_are_not_accepted():
    for content in [
        "",
        "Exiting Vivado",
        "ERROR: failed\nPYPELINEC_SYNTHESIS_COMPLETE\n",
    ]:
        try:
            VIVADO.REQUIRE_COMPLETE_LOG(content, "preserve.log")
        except RuntimeError as error:
            assert "No automatic rerun" in str(error)
        else:
            raise AssertionError("accepted incomplete or errored log")
    VIVADO.REQUIRE_COMPLETE_LOG("PYPELINEC_SYNTHESIS_COMPLETE\n", "ok.log")
    # A place-and-route failure on an over-capacity design names the overflow.
    try:
        VIVADO.REQUIRE_COMPLETE_LOG(
            "WARNING: [Synth 8-3323] Resources of type DSP have been overutilized. "
            "Used = 768, Available = 740.\nERROR: [Place 30-640] Place Check\n",
            "pnr.log",
        )
    except RuntimeError as error:
        assert "DOES NOT FIT: requested DSP 768/740" in str(error), str(error)
        assert "No automatic rerun" in str(error)
    else:
        raise AssertionError("accepted an errored place-and-route log")


def test_optional_compact_paths_preserve_mcp_normalization_and_coverage():
    import VIVADO

    paths, coverage = VIVADO.PARSE_EXTRA_PATHS(
        "PYPELINEC_COVERAGE\tfailing\t4096\t4096\n"
        "PYPELINEC_PATH\tmcp:holder:launch:capture\tclk\t-7.357\t50\t57.311\t198\t25\tm/launch[4]/C\tm/capture[4]/D\tFDRE\tFDRE\n"
    )
    assert len(paths) == 1 and abs(paths[0].path_delay_ns - 28.6785) < 1e-6
    assert paths[0].requirement_ns - paths[0].slack_ns == 57.357
    assert paths[0].ncycles == 2 and paths[0].check_type == "setup"
    assert paths[0].frequency_mhz == 1000.0 / paths[0].path_delay_ns
    assert coverage["failing"]["truncated"] and not coverage["failing"]["complete"]
    assert VIVADO.PARSE_EXTRA_PATHS("legacy report") == ([], {})


def test_mcp_seed_uses_raw_endpoint_evidence_and_honors_caps():
    import AUTO_MULTI_CYCLE as mcp
    from unittest.mock import patch

    groups = {}
    logic = FakeLogic(
        "holder", wire_to_c_type={"launch": "uint32_t", "capture": "uint32_t"}
    )
    logic.submodule_instances = {"body": "arithmetic_shape"}
    ps = FakeParserState({"a": logic, "b": logic})
    for name in ("a", "b"):
        group = mcp.AutoMultiCycleGroup(
            name, SWEEP.LOGIC.AutoMultiCycleConstraint(name)
        )
        group.paths = [(name, "launch", "capture")]
        groups[name] = group
    params = SimpleNamespace(auto_multi_cycle_ncycles={})
    evidence = {
        (key, mcp.MCP_SHAPE(group, ps)): delay
        for (key, group), delay in zip(groups.items(), (57.8, 45.0))
    }
    with patch.object(
        mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", return_value=groups
    ), patch.object(mcp, "ISOLATED_MCP_EVIDENCE", evidence), patch.object(
        mcp, "PROVISIONAL_MCP_SEEDS", {}
    ), patch.object(
        mcp, "ELABORATED_AUTO_MULTI_CYCLE_NCYCLES", return_value={"a": 2, "b": 1}
    ), patch.object(SWEEP.SYN, "GET_TARGET_MHZ", return_value=40), patch.object(
        SWEEP.LOGIC,
        "RECURSIVE_FIND_MAIN_FUNC_FROM_INST",
        side_effect=lambda i, p: i,
    ):
        assert mcp.SEED_COUNTS(ps, params) == {"a": 3, "b": 2}
        groups["a"].constraint.max_latency = 2
        params.auto_multi_cycle_ncycles = {}
        assert mcp.SEED_COUNTS(ps, params) == {"a": 2, "b": 2}


def test_fit_stop_records_evidence_before_any_timing_feedback():
    from unittest.mock import patch
    import SYN

    logic = FakeLogic("main")
    ps = FakeParserState({"main": logic})
    ps.main_mhz = {"main": 40}
    table = {"main": AUTO_PIPELINE.TimingParams("main", logic)}
    params = SimpleNamespace(TimingParamsLookupTable=table, auto_multi_cycle_ncycles={})
    report = SimpleNamespace(
        path_reports={},
        utilization=VIVADO.PARSE_UTILIZATION(
            "Resources of type DSP have been overutilized. Used = 768, Available = 740."
        ),
    )
    with patch.object(SYN, "GET_TARGET_MHZ", return_value=40), patch.object(
        SWEEP, "STOP_ON_OVER_CAPACITY", True
    ), patch.object(SWEEP, "SYNTHESIS_OBSERVATIONS", []), patch.object(
        SWEEP, "SWEEP_OUTCOMES", {}
    ), patch.object(SWEEP, "WRITE_SWEEP_HISTORY") as writer:
        try:
            SWEEP.RECORD_SYNTHESIS_OBSERVATION(ps, params, report, 1)
        except SystemExit as error:
            assert "DOES NOT FIT" in str(error)
        else:
            raise AssertionError("fit stop failed")
        assert writer.call_count == 1
        assert params.sweep_timing_failures[0][2] is None
        assert (
            SWEEP.SYNTHESIS_OBSERVATIONS[0]["utilization"]["status"] == "over_capacity"
        )


def test_region_latency_changes_survive_renamed_wrappers():
    """The 40 MHz fit-stop record showed previous: null for the Poly1305
    bodies because re-elaboration renamed their lane wrappers. Region depths
    are keyed by owning MAIN and canonical key; physical paths are evidence."""
    from unittest.mock import patch
    import SYN

    M = SWEEP.LOGIC.SUBMODULE_MARKER

    def observe(wrapper, depth):
        ps = FakeParserState({"m": FakeLogic("m"), "m" + M + wrapper: FakeLogic(wrapper),
                              "m" + M + wrapper + M + "core": FakeLogic("core")})
        ps.LogicInstLookupTable["m" + M + wrapper].sub_inst_to_auto_pipeline_key = {"core": "body_key"}
        ps.main_mhz = {"m": 40}
        tp = lambda n: SimpleNamespace(GET_TOTAL_LATENCY=lambda *a: n)
        table = {"m": tp(depth + 2), "m" + M + wrapper: tp(depth), "m" + M + wrapper + M + "core": tp(depth)}
        params = SimpleNamespace(TimingParamsLookupTable=table, auto_multi_cycle_ncycles={})
        report = SimpleNamespace(path_reports={}, utilization=dict(status="within_reported_limits", resources={}, overutilization=[]))
        return SWEEP.RECORD_SYNTHESIS_OBSERVATION(ps, params, report, 1)

    with patch.object(SYN, "GET_TARGET_MHZ", return_value=40), patch.object(
        SWEEP, "SYNTHESIS_OBSERVATIONS", []
    ), patch.object(SWEEP, "IMPLEMENTATION_SIGNATURE", return_value="sig"):
        observe("lanes_2", 0)
        second = observe("lanes_5", 3)
    key = "AUTO_PIPELINE:m:body_key"
    assert second["latency_changes_since_fit"][key] == dict(previous=0, current=3), second["latency_changes_since_fit"]
    assert second["auto_pipeline_instances"][key] == ["m" + M + "lanes_5" + M + "core"]


def test_scripted_shared_clock_freezes_unimplicated_and_skips_noops():
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN

    marker = SWEEP.LOGIC.SUBMODULE_MARKER

    def run(order, multiple):
        # Each MAIN holds one helper; like the real mini-sweep, the lock is on
        # the helper, never on the MAIN/subtree root (see LOCK_BLOCKED_REASON).
        insts = {}
        for m in order:
            main = FakeLogic(m)
            main.submodule_instances = {"h": "h_" + m}
            insts[m] = main
            insts[m + marker + "h"] = FakeLogic("h_" + m)
        ps = FakeParserState(insts)
        ps.main_mhz = {m: 100 for m in order}
        ps.FuncToInstances = {l.func_name: {i} for i, l in insts.items()}
        for logic in ps.LogicInstLookupTable.values():
            logic.delay = 200
            logic.delay_is_estimated = False
        helper = {m: m + marker + "h" for m in order}

        def fresh(_):
            return {
                i: AUTO_PIPELINE.TimingParams(i, l)
                for i, l in ps.LogicInstLookupTable.items()
            }

        params = SimpleNamespace(
            TimingParamsLookupTable=fresh(ps), auto_multi_cycle_ncycles={}
        )
        built = []

        def rule(ps, params):
            cuts = {m: len(params.TimingParamsLookupTable[helper[m]]._slices) for m in order}
            built.append(cuts)
            return [
                path(m, 15 if m != "quiet" and cuts[m] == 0 else 5)
                for m in sorted(order)
            ]

        backend = ScriptedBackend(rule, multiple)

        def landscape(root, *args):
            view = SWEEP.SliceLandscape(root, 20, 0.1)
            view.finalize({})
            return view

        def mini(func, plan, ps):
            table = fresh(ps)
            target = helper[plan.main_inst]
            table[target].SET_SLICES([0.5])
            plan.locked[target] = SWEEP.MiniSweepLock(
                [0.5],
                concrete=AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(target, table, ps),
                model_fingerprint=SWEEP.SUBTREE_MODEL_FINGERPRINT(target, ps),
            )
            return True

        noop = lambda *a, **k: None
        with tempfile.TemporaryDirectory() as out, ExitStack() as stack:
            patches = [
                (SYN, "SYN_TOOL", backend),
                (SYN, "SYN_OUTPUT_DIRECTORY", out),
                (SYN, "GET_TARGET_MHZ", lambda m, p: 100),
                (SYN, "LOGIC_IS_ZERO_DELAY", lambda *a, **k: False),
                (SYN, "WRITE_REGISTERS_ESTIMATE_FILE", noop),
                (SYN, "WRITE_AREA_ESTIMATE_FILE", noop),
                (SYN, "ESTIMATE_DESIGN_AREA", lambda *a: {"total_area": 0}),
                (SYN, "PRINT_MEASURED_AREA_IF_AVAILABLE", noop),
                (LOGIC, "FUNC_SRC_LOC_STR", lambda *a: ""),
                (AUTO_PIPELINE, "GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP", fresh),
                (AUTO_PIPELINE, "COLLECT_AUTO_PIPELINE_REGIONS", lambda *a: []),
                (AUTO_PIPELINE, "CHECK_ADDED_LATENCY_CONTEXT", noop),
                (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES", noop),
                (
                    AUTO_PIPELINE,
                    "INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES",
                    lambda *a: set(),
                ),
                (AUTO_PIPELINE, "CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED", noop),
                (AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", lambda *a: None),
                (
                    AUTO_PIPELINE.TimingParams,
                    "GET_TOTAL_LATENCY",
                    lambda self, _ps, t: sum(
                        len(t[i]._slices)
                        for i in t
                        if i == self.inst_name or i.startswith(self.inst_name + marker)
                    ),
                ),
                (
                    AUTO_PIPELINE,
                    "FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL",
                    lambda *a: True,
                ),
                (AUTO_PIPELINE, "COLLECT_CUT_SUBTREES", lambda m, p: [m]),
                (SWEEP, "BUILD_SLICE_LANDSCAPE", landscape),
                (SWEEP, "PLAN_PIPELINE_PLACEMENTS", lambda *a, **k: ([], [])),
                (
                    SWEEP,
                    "RESOLVE_PIPELINABLE_HOTSPOT",
                    lambda path, plan, ps: ("h_" + plan.main_inst, None, ""),
                ),
                (SWEEP, "RUN_HOTSPOT_MINISWEEP", mini),
                (SWEEP, "RUN_AS_WRITTEN_CHECKS", lambda *a: {}),
                (
                    SWEEP,
                    "GET_MAIN_INSTS_FOR_PATH_REPORT",
                    lambda p, *a: {p.start_reg_name.split("/")[0]},
                ),
                (
                    SWEEP,
                    "SUMMARIZE_SUBTREE_PIPELINE",
                    lambda m, st, t, p: (False, [], len(t[helper[m]]._slices)),
                ),
                (
                    SWEEP,
                    "GET_SUBTREE_PIPELINE_STAGES",
                    lambda plan, t, p: len(t[helper[plan.main_inst]]._slices),
                ),
                (SWEEP, "WRITE_PIPELINE_PLACEMENT_TRACE", noop),
                (SWEEP, "WRITE_SWEEP_HISTORY", noop),
                (SWEEP, "LOAD_INTERNAL_PLACEMENT_CONFIG", lambda: None),
                (SWEEP, "PRINT_FLOOR_REPORT", noop),
                (SWEEP, "SWEEP_HISTORY", {}),
                (SWEEP, "SWEEP_OUTCOMES", {}),
                (SWEEP, "SYNTHESIS_OBSERVATIONS", []),
                (SWEEP, "CARRIED_LOCKS", {}),
                (SWEEP, "PIPELINE_MIN_EFFORT", 0),
            ]
            for obj, key, value in patches:
                stack.enter_context(patch.object(obj, key, value))
            result = SWEEP.DO_PLANNED_THROUGHPUT_SWEEP(ps, params)
            assert not result.sweep_timing_failures, result.sweep_timing_failures
            assert all(row["quiet"] == 0 for row in built), built
            assert all(
                len(result.TimingParamsLookupTable[helper[m]]._slices) == 1
                for m in ("a", "b")
            )
            # The initial densify realizes no change, so the mini-sweep ladder
            # consumes the same observation instead of asking the backend again.
            attempts = max(
                r["iter"]
                for records in SWEEP.SWEEP_HISTORY.values()
                for r in records["iterations"]
            )
            assert attempts > len(backend.calls)
            hashes = {
                m: result.TimingParamsLookupTable[m].GET_HASH_EXT(
                    result.TimingParamsLookupTable, ps
                )
                for m in order
            }
            # A fresh re-elaboration gets the same concrete locks without
            # rediscovering them. No stale Logic object is carried over.
            second = ScriptedBackend(rule, multiple)
            params2 = SimpleNamespace(
                TimingParamsLookupTable=fresh(ps), auto_multi_cycle_ncycles={}
            )
            with patch.object(SYN, "SYN_TOOL", second), patch.object(
                SWEEP,
                "RUN_HOTSPOT_MINISWEEP",
                side_effect=AssertionError("lock rediscovered"),
            ):
                result2 = SWEEP.DO_PLANNED_THROUGHPUT_SWEEP(ps, params2)
            assert len(second.calls) == 1
            assert hashes == {
                m: result2.TimingParamsLookupTable[m].GET_HASH_EXT(
                    result2.TimingParamsLookupTable, ps
                )
                for m in order
            }
            return len(backend.calls), hashes, built, backend.calls

    single = run(["quiet", "a", "b"], False)
    multi = run(["quiet", "a", "b"], True)
    reversed_multi = run(["b", "a", "quiet"], True)
    assert multi[0] < single[0]
    assert multi == reversed_multi
    import json

    print(
        "TRAJECTORIES " + json.dumps(dict(single=single, multi=multi), sort_keys=True)
    )


def test_mcp_only_confirmation_repairs_all_groups_in_one_feedback_round():
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN, VHDL, AUTO_MULTI_CYCLE as mcp

    ps = FakeParserState({m: FakeLogic(m) for m in ("a", "b", "quiet")})
    ps.main_mhz = {m: 100 for m in ps.LogicInstLookupTable}
    ps.part = "scripted"
    table = {
        m: AUTO_PIPELINE.TimingParams(m, l) for m, l in ps.LogicInstLookupTable.items()
    }
    for tp in table.values():
        tp.SET_SLICES([0.3, 0.7])
    params = SimpleNamespace(
        TimingParamsLookupTable=table, auto_multi_cycle_ncycles={"a": 1, "b": 1}
    )
    hashes = {m: t.GET_HASH_EXT(table, ps) for m, t in table.items()}
    groups = {
        m: mcp.AutoMultiCycleGroup(m, SWEEP.LOGIC.AutoMultiCycleConstraint(m))
        for m in ("a", "b")
    }

    def rule(ps, params):
        rows = []
        for main, raw in (("a", 21.0), ("b", 31.0)):
            n = params.auto_multi_cycle_ncycles[main]
            row = path(main, raw / n)
            row.requirement_ns = n * 10
            row.slack_ns = n * 10 - raw
            rows.append(row)
        rows.append(path("quiet", 5))
        return rows

    backend = ScriptedBackend(rule, True)
    noop = lambda *a, **kw: None
    with ExitStack() as stack:
        patches = [
            (SYN, "SYN_TOOL", backend),
            (SYN, "PART_SET_TOOL", noop),
            (SYN, "GET_TARGET_MHZ", lambda m, p: 100),
            (SYN, "LOGIC_IS_ZERO_DELAY", lambda *a, **kw: False),
            (SYN, "WRITE_BLACK_BOX_FILES", noop),
            (SYN, "WRITE_REGISTERS_ESTIMATE_FILE", noop),
            (SYN, "WRITE_AREA_ESTIMATE_FILE", noop),
            (SYN, "ESTIMATE_DESIGN_AREA", lambda *a: {"total_area": 0}),
            (SYN, "PRINT_MEASURED_AREA_IF_AVAILABLE", noop),
            (VHDL, "WRITE_CLK_CROSS_ENTITIES", noop),
            (VHDL, "WRITE_MULTIMAIN_TOP", noop),
            (
                AUTO_PIPELINE,
                "INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES",
                lambda *a: set(),
            ),
            (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES", noop),
            (AUTO_PIPELINE, "COLLECT_CUT_SUBTREES", lambda *a: []),
            (SWEEP, "RECORD_CONFIRMATION_RESULTS", noop),
            (SWEEP, "SYNTHESIS_OBSERVATIONS", []),
            (
                SWEEP,
                "GET_MAIN_INSTS_FOR_PATH_REPORT",
                lambda p, *a: {p.start_reg_name.split("/")[0]},
            ),
            (
                SWEEP,
                "DO_PLANNED_THROUGHPUT_SWEEP",
                lambda *a: (_ for _ in ()).throw(
                    AssertionError("MCP failure restarted placement")
                ),
            ),
            (mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", lambda p: groups),
            (mcp, "SEED_COUNTS", noop),
            (mcp, "PROPOSE_CONFIRM_DOWN", lambda *a: {}),
            (
                mcp,
                "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT",
                lambda path, *a: groups.get(path.start_reg_name.split("/")[0]),
            ),
        ]
        for obj, name, value in patches:
            stack.enter_context(patch.object(obj, name, value))
        result, met = SWEEP.DO_SEEDED_CONFIRM_OR_SWEEP(ps, params)
        assert met and not result.sweep_timing_failures
        assert result.auto_multi_cycle_ncycles == {"a": 3, "b": 4}
        assert len(backend.calls) == 2
        assert hashes == {m: t.GET_HASH_EXT(table, ps) for m, t in table.items()}


def test_locked_internal_endpoints_skip_boundary_policies():
    from unittest.mock import patch
    import VHDL

    marker = SWEEP.LOGIC.SUBMODULE_MARKER
    ps = FakeParserState(
        {"main": FakeLogic("main"), "main" + marker + "hot": FakeLogic("hot")}
    )
    plan = SWEEP.MainSweepPlan("main", 80)
    plan.locked["main" + marker + "hot"] = SWEEP.MiniSweepLock([0.5])
    path = SimpleNamespace(
        start_reg_name="main_entity/hot/mul/register_a[0]",
        end_reg_name="main_entity/hot/mul/register_b[0]",
    )
    with patch.object(VHDL, "GET_ENTITY_NAME", return_value="main_entity"):
        assert SWEEP.PATH_INSIDE_LOCK(path, plan, ps, {})
        path.start_reg_name = "main_entity/hot/input_regs[0]"
        assert not SWEEP.PATH_INSIDE_LOCK(path, plan, ps, {})


def test_mcp_shape_ignores_reelaborated_handshake_but_tracks_arithmetic():
    import subprocess

    design = Path(__file__).with_name("auto_multi_cycle_sweep_design.py").resolve()
    code = r"""
import sys
import PY_TO_LOGIC, AUTO_MULTI_CYCLE as mcp, pypeline
ps = PY_TO_LOGIC.PARSE_FILE(sys.argv[1])
group = next(iter(mcp.COLLECT_AUTO_MULTI_CYCLE_GROUPS(ps).values()))
original = mcp.MCP_SHAPE(group, ps)
pypeline.SET_AUTO_MULTI_CYCLE_LATENCY_CACHE({group.key: 6})
ps2 = PY_TO_LOGIC.PARSE_FILE(sys.argv[1])
group2 = next(iter(mcp.COLLECT_AUTO_MULTI_CYCLE_GROUPS(ps2).values()))
assert original == mcp.MCP_SHAPE(group2, ps2)
# A real data type change must invalidate the shape even with the same name.
ps2.FuncLogicLookupTable['mix'].wire_to_c_type['x'] = 'uint64_t'
assert original != mcp.MCP_SHAPE(group2, ps2)
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(design)],
        env=dict(os.environ, PYTHONPATH=str(Path(SWEEP.__file__).parent)),
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_mcp_provisional_confirm_down_once_restores_failed_trial():
    from unittest.mock import patch
    import AUTO_MULTI_CYCLE as mcp
    from scripted_sweep_backend import path

    logic = FakeLogic(
        "holder", wire_to_c_type={"launch": "uint32_t", "capture": "uint32_t"}
    )
    ps = FakeParserState({"a": logic})
    ps.main_mhz = {"a": 100}
    group = mcp.AutoMultiCycleGroup("a", SWEEP.LOGIC.AutoMultiCycleConstraint("a"))
    group.paths = [("a", "launch", "capture")]
    shape = mcp.MCP_SHAPE(group, ps)
    params = SimpleNamespace(auto_multi_cycle_ncycles={"a": 6})
    passing = path("a", 4.0)
    passing.scope = "mcp:a:launch:capture"
    passing.requirement_ns = 60
    passing.slack_ns = 36
    passing.source_ns_per_clock = 10
    report = SimpleNamespace(path_reports={"clk": passing}, extra_paths=[passing])
    failed = path("a", 11.0)
    trial = SimpleNamespace(path_reports={"clk": failed}, extra_paths=[])
    with patch.object(
        mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", return_value={"a": group}
    ), patch.object(
        mcp, "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT", return_value=group
    ), patch.object(
        mcp, "PROVISIONAL_MCP_SEEDS", {("a", shape): {"floor": 1, "seeded": 6}}
    ), patch.object(mcp, "CONFIRM_DOWN_USED", set()), patch.object(
        SWEEP.SYN,
        "SYN_TOOL",
        SimpleNamespace(SYN_AND_REPORT_TIMING_MULTIMAIN=lambda *a: trial),
    ), patch.object(SWEEP.SYN, "GET_TARGET_MHZ", return_value=100), patch.object(
        SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", return_value={"a"}
    ), patch.object(SWEEP, "RECORD_SYNTHESIS_OBSERVATION"):
        retained = SWEEP.CONFIRM_PROVISIONAL_MCP_SEEDS(report, ps, params)
        assert retained is report
        assert params.auto_multi_cycle_ncycles == {"a": 6}
        assert mcp.PROPOSE_CONFIRM_DOWN(report, ps, params) == {}
        # The budget is per shape, not per invocation or current count.
        params.auto_multi_cycle_ncycles["a"] = 7
        assert mcp.PROPOSE_CONFIRM_DOWN(report, ps, params) == {}


def test_optional_report_errors_do_not_block_the_log():
    import VIVADO

    ok = (
        "PYPELINEC_OPTIONAL_BEGIN\n"
        "ERROR: [Common 17-161] Invalid option value specified\n"
        "PYPELINEC_OPTIONAL_ERROR\tinvalid option\n"
        "PYPELINEC_OPTIONAL_END\n"
        "PYPELINEC_SYNTHESIS_COMPLETE\n"
    )
    VIVADO.REQUIRE_COMPLETE_LOG(ok, "optional.log")
    # An error outside the optional section still blocks reuse.
    try:
        VIVADO.REQUIRE_COMPLETE_LOG("ERROR: synth\n" + ok, "bad.log")
    except RuntimeError:
        pass
    else:
        raise AssertionError("accepted a required-step error")
    paths, coverage = VIVADO.PARSE_EXTRA_PATHS(ok)
    assert paths == [] and coverage["optional_error"]["error"] == "invalid option"
    # Non-positive requirement-minus-slack is not setup evidence.
    paths, _ = VIVADO.PARSE_EXTRA_PATHS(
        "PYPELINEC_PATH\tfailing\tclk\t12\t10\t1\t1\t10\ta/r[0]/C\tb/r[0]/D\tFDRE\tFDRE\n"
    )
    assert paths == []


def test_optional_tcl_is_caught_and_mcp_pairs_use_constraint_pins():
    import VIVADO, VHDL, AUTO_MULTI_CYCLE as mcp
    from unittest.mock import patch

    ps = FakeParserState({"main": FakeLogic("main")})
    ps.main_mhz = {"main": 40}
    params = SimpleNamespace(TimingParamsLookupTable={})
    with patch.object(VHDL, "GET_ENTITY_NAME", return_value="main_e"), patch.object(
        mcp,
        "GET_MCP_CELL_PATHS",
        return_value=[(("x", "launch", "capture"), "main_e/l_reg[*]", "main_e/c_reg[*]", None)],
    ):
        tcl = VIVADO.EXTRA_PATHS_TCL(params, ps)
    assert tcl.index("PYPELINEC_OPTIONAL_BEGIN") < tcl.index("catch") < tcl.index(
        "PYPELINEC_OPTIONAL_END"
    )
    assert "get_pins -quiet {main_e/l_reg[*]/C}" in tcl
    assert "get_pins -quiet {main_e/c_reg[*]/D}" in tcl
    assert "get_cells -quiet {main_e/l_reg[*]}" not in tcl
    assert tcl.count("{") == tcl.count("}")


def test_failing_evidence_sorts_first_and_planless_keeps_worst():
    from unittest.mock import patch
    import AUTO_MULTI_CYCLE as mcp
    from scripted_sweep_backend import path

    fast = path("fast", 6.0, period=5.0)  # 200 MHz goal: failing
    slow = path("slow", 8.0)  # 100 MHz goal: passing, larger delay
    report = SimpleNamespace(path_reports={}, extra_paths=[slow, fast])
    goals = {"fast": 200, "slow": 100}
    with patch.object(mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", return_value={}), patch.object(
        mcp, "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT", return_value=None
    ), patch.object(SWEEP.SYN, "GET_TARGET_MHZ", side_effect=lambda m, p: goals[m]), patch.object(
        SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", side_effect=lambda p, *a: {p.start_reg_name.split("/")[0]}
    ):
        ordered = SWEEP.FEEDBACK_PATHS(report, None, None)
    assert [p.start_reg_name.split("/")[0] for p in ordered] == ["fast", "slow"]
    results = {}
    assert SWEEP._KEEP_WORST_PLANLESS(results, "m", 90.0, False, 100)
    assert not SWEEP._KEEP_WORST_PLANLESS(results, "m", 150.0, True, 100)
    assert results["m"] == (90.0, False, 100)


def _scripted_sweep_patches(backend, fresh, extra=()):
    import SYN

    noop = lambda *a, **k: None

    def landscape(root, *args):
        view = SWEEP.SliceLandscape(root, 20, 0.1)
        view.finalize({})
        return view

    return [
        (SYN, "SYN_TOOL", backend),
        (SYN, "GET_TARGET_MHZ", lambda m, p: 100),
        (SYN, "LOGIC_IS_ZERO_DELAY", lambda *a, **k: False),
        (SYN, "WRITE_REGISTERS_ESTIMATE_FILE", noop),
        (SYN, "WRITE_AREA_ESTIMATE_FILE", noop),
        (SYN, "ESTIMATE_DESIGN_AREA", lambda *a: {"total_area": 0}),
        (SYN, "PRINT_MEASURED_AREA_IF_AVAILABLE", noop),
        (LOGIC, "FUNC_SRC_LOC_STR", lambda *a: ""),
        (AUTO_PIPELINE, "GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP", fresh),
        (AUTO_PIPELINE, "COLLECT_AUTO_PIPELINE_REGIONS", lambda *a: []),
        (AUTO_PIPELINE, "CHECK_ADDED_LATENCY_CONTEXT", noop),
        (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES", noop),
        (AUTO_PIPELINE, "INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES", lambda *a: set()),
        (AUTO_PIPELINE, "CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED", noop),
        (AUTO_PIPELINE, "COLLECT_CUT_SUBTREES", lambda m, p: [m]),
        (SWEEP, "BUILD_SLICE_LANDSCAPE", landscape),
        (SWEEP, "PLAN_PIPELINE_PLACEMENTS", lambda *a, **k: ([], [])),
        (SWEEP, "RESOLVE_PIPELINABLE_HOTSPOT", lambda path, plan, ps: (None, None, "")),
        (SWEEP, "RUN_AS_WRITTEN_CHECKS", lambda *a: {}),
        (SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", lambda p, *a: {p.start_reg_name.split("/")[0]}),
        (SWEEP, "SUMMARIZE_SUBTREE_PIPELINE", lambda m, st, t, p: (False, [], len(t[m]._slices))),
        (SWEEP, "GET_SUBTREE_PIPELINE_STAGES", lambda plan, t, p: len(t[plan.main_inst]._slices)),
        (SWEEP, "WRITE_PIPELINE_PLACEMENT_TRACE", noop),
        (SWEEP, "WRITE_SWEEP_HISTORY", noop),
        (SWEEP, "LOAD_INTERNAL_PLACEMENT_CONFIG", lambda: None),
        (SWEEP, "PRINT_FLOOR_REPORT", noop),
        (SWEEP, "SWEEP_HISTORY", {}),
        (SWEEP, "SWEEP_OUTCOMES", {}),
        (SWEEP, "SYNTHESIS_OBSERVATIONS", []),
        (SWEEP, "CARRIED_LOCKS", {}),
        (SWEEP, "PIPELINE_MIN_EFFORT", 0),
    ] + list(extra)


def test_passing_optional_path_never_erases_a_capped_mcp_failure():
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN, AUTO_MULTI_CYCLE as mcp

    order = ["a", "b"]
    ps = FakeParserState({m: FakeLogic(m) for m in order})
    ps.main_mhz = {m: 100 for m in order}
    ps.FuncToInstances = {m: {m} for m in order}
    for logic in ps.LogicInstLookupTable.values():
        logic.delay = 5
        logic.delay_is_estimated = False

    def fresh(_):
        return {m: AUTO_PIPELINE.TimingParams(m, ps.LogicInstLookupTable[m]) for m in order}

    group = mcp.AutoMultiCycleGroup("g", SWEEP.LOGIC.AutoMultiCycleConstraint("g"))
    group.constraint.max_latency = 1  # capped: the failure cannot be repaired
    params = SimpleNamespace(TimingParamsLookupTable=fresh(ps), auto_multi_cycle_ncycles={"g": 1})

    def rule(ps, params):
        return [path("a", 30.0, pair="mcp"), path("a", 5.0), path("b", 5.0)]

    backend = ScriptedBackend(rule, multiple=True)
    with tempfile.TemporaryDirectory() as out, ExitStack() as stack:
        extra = [
            (SYN, "SYN_OUTPUT_DIRECTORY", out),
            (mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", lambda p: {"g": group}),
            (mcp, "SEED_COUNTS", lambda *a: None),
            (mcp, "PROPOSE_CONFIRM_DOWN", lambda *a: {}),
            (
                mcp,
                "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT",
                lambda p, *a: group if "/mcp/" in p.start_reg_name else None,
            ),
        ]
        for obj, key, value in _scripted_sweep_patches(backend, fresh, extra):
            stack.enter_context(patch.object(obj, key, value))
        result = SWEEP.DO_PLANNED_THROUGHPUT_SWEEP(ps, params)
    failing = {f[0]: f[3] for f in result.sweep_timing_failures}
    assert "a" in failing and failing["a"].startswith("auto_multi_cycle_latency_limit"), failing
    assert "b" not in failing, failing


def test_carried_locks_belong_to_their_main_and_obey_lock_rules():
    from unittest.mock import patch

    m = SWEEP.LOGIC.SUBMODULE_MARKER
    helper = FakeLogic("helper")
    enc, dec = FakeLogic("enc"), FakeLogic("dec")
    enc.submodule_instances = dec.submodule_instances = {"h": "helper"}
    ps = FakeParserState({"enc": enc, "dec": dec, "enc" + m + "h": helper, "dec" + m + "h": helper})
    ps.FuncToInstances = {"helper": {"enc" + m + "h", "dec" + m + "h"}}
    helper.delay, helper.delay_is_estimated = 5, False
    zero = lambda: {i: AUTO_PIPELINE.TimingParams(i, l) for i, l in ps.LogicInstLookupTable.items()}
    built = zero()
    built["dec" + m + "h"].SET_SLICES([0.5])
    inst = "dec" + m + "h"
    lock = SWEEP.MiniSweepLock(
        [0.5],
        concrete=AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(inst, built, ps),
        model_fingerprint=SWEEP.SUBTREE_MODEL_FINGERPRINT(inst, ps),
    )
    with patch.object(SWEEP, "CARRIED_LOCKS", {}), patch.object(
        AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", return_value=None
    ), patch.object(
        AUTO_PIPELINE, "FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL", return_value=True
    ), patch.object(SWEEP, "SET_MINISWEEP_BOUNDARY_STRATEGY"):
        owner = SWEEP.MainSweepPlan("dec", 40)
        owner.locked[inst] = lock
        SWEEP.STORE_CARRIED_LOCKS({"dec": owner}, ps)
        assert len(SWEEP.CARRIED_LOCKS) == 1
        # Independent MAIN depths: another MAIN's instances never inherit it.
        other = SWEEP.MainSweepPlan("enc", 40)
        SWEEP.LOAD_CARRIED_LOCKS(other, ps, zero())
        assert other.locked == {}
        again = SWEEP.MainSweepPlan("dec", 40)
        SWEEP.LOAD_CARRIED_LOCKS(again, ps, zero())
        assert set(again.locked) == {inst}
        # Same rules as the mini-sweep: never on or inside a constrained
        # region, while an uncapped region's root takes it (#387).
        region = SWEEP.MainSweepPlan("dec", 40)
        region.regions = [
            SimpleNamespace(inst=inst, constraint=SWEEP.LOGIC.AutoPipelineLatency(max_latency=3))
        ]
        SWEEP.LOAD_CARRIED_LOCKS(region, ps, zero())
        assert region.locked == {}
        region = SWEEP.MainSweepPlan("dec", 40)
        region.regions = [
            SimpleNamespace(inst=inst, constraint=SWEEP.LOGIC.AutoPipelineLatency(start_latency=1))
        ]
        SWEEP.LOAD_CARRIED_LOCKS(region, ps, zero())
        assert set(region.locked) == {inst}
        # A preserved MAIN keeps the lock only if its snapshot built it.
        kept = SWEEP.MainSweepPlan("dec", 40)
        SWEEP.LOAD_CARRIED_LOCKS(kept, ps, zero(), AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE("dec", zero(), ps))
        assert kept.locked == {}
        SWEEP.LOAD_CARRIED_LOCKS(kept, ps, zero(), AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE("dec", built, ps))
        assert set(kept.locked) == {inst}
        # A retained implementation without the lock prunes the stale entry.
        SWEEP.STORE_CARRIED_LOCKS({"dec": SWEEP.MainSweepPlan("dec", 40)}, ps)
        assert SWEEP.CARRIED_LOCKS == {}


def test_locked_interior_match_uses_marker_prefix_and_hotspot():
    from unittest.mock import patch
    import VHDL

    marker = SWEEP.LOGIC.SUBMODULE_MARKER
    ps = FakeParserState({"main": FakeLogic("main"), "main" + marker + "_hot_": FakeLogic("hot")})
    plan = SWEEP.MainSweepPlan("main", 80)
    plan.locked["main" + marker + "_hot_"] = SWEEP.MiniSweepLock([0.5])
    local = VHDL.WIRE_TO_VHDL_NAME("_hot_", ps)
    path = SimpleNamespace(
        start_reg_name=f"main_entity/{local}/mul/register_a[0]",
        end_reg_name=f"main_entity/{local}/mul/register_b[0]",
    )
    with patch.object(VHDL, "GET_ENTITY_NAME", return_value="main_entity"):
        assert SWEEP.PATH_INSIDE_LOCK(path, plan, ps, {})
        assert SWEEP.PATH_INSIDE_LOCK(path, plan, ps, {}, "hot")
        assert not SWEEP.PATH_INSIDE_LOCK(path, plan, ps, {}, "other")


def test_mcp_confirmation_repair_is_bounded():
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN, VHDL, AUTO_MULTI_CYCLE as mcp

    ps = FakeParserState({"a": FakeLogic("a")})
    ps.main_mhz = {"a": 100}
    ps.part = "scripted"
    table = {"a": AUTO_PIPELINE.TimingParams("a", ps.LogicInstLookupTable["a"])}
    params = SimpleNamespace(TimingParamsLookupTable=table, auto_multi_cycle_ncycles={"a": 1})
    groups = {"a": mcp.AutoMultiCycleGroup("a", SWEEP.LOGIC.AutoMultiCycleConstraint("a"))}

    def rule(ps, params):
        n = params.auto_multi_cycle_ncycles["a"]
        row = path("a", 30.0)  # grows with the count: never repairable
        row.requirement_ns, row.slack_ns = n * 10, n * 10 - 30.0 * n
        return [row]

    backend = ScriptedBackend(rule, True)
    noop = lambda *a, **kw: None
    with ExitStack() as stack:
        for obj, name, value in [
            (SYN, "SYN_TOOL", backend),
            (SYN, "PART_SET_TOOL", noop),
            (SYN, "GET_TARGET_MHZ", lambda m, p: 100),
            (SYN, "LOGIC_IS_ZERO_DELAY", lambda *a, **kw: False),
            (SYN, "WRITE_BLACK_BOX_FILES", noop),
            (SYN, "WRITE_REGISTERS_ESTIMATE_FILE", noop),
            (SYN, "WRITE_AREA_ESTIMATE_FILE", noop),
            (SYN, "ESTIMATE_DESIGN_AREA", lambda *a: {"total_area": 0}),
            (SYN, "PRINT_MEASURED_AREA_IF_AVAILABLE", noop),
            (VHDL, "WRITE_CLK_CROSS_ENTITIES", noop),
            (VHDL, "WRITE_MULTIMAIN_TOP", noop),
            (AUTO_PIPELINE, "INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES", lambda *a: set()),
            (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES", noop),
            (AUTO_PIPELINE, "COLLECT_CUT_SUBTREES", lambda *a: []),
            (SWEEP, "RECORD_CONFIRMATION_RESULTS", noop),
            (SWEEP, "SYNTHESIS_OBSERVATIONS", []),
            (SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", lambda p, *a: {"a"}),
            (mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", lambda p: groups),
            (mcp, "SEED_COUNTS", noop),
            (mcp, "PROPOSE_CONFIRM_DOWN", lambda *a: {}),
            (mcp, "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT", lambda p, *a: groups["a"]),
        ]:
            stack.enter_context(patch.object(obj, name, value))
        _result, met = SWEEP.DO_SEEDED_CONFIRM_OR_SWEEP(ps, params)
    assert not met
    assert len(backend.calls) == SWEEP.MAX_CONFIRMATION_MCP_REPAIRS + 1


def test_confirm_down_reuses_an_observed_candidate():
    from unittest.mock import patch
    import AUTO_MULTI_CYCLE as mcp
    from scripted_sweep_backend import path

    trial = SimpleNamespace(path_reports={"clk": path("a", 11.0)}, extra_paths=[])
    report = SimpleNamespace(path_reports={"clk": path("a", 4.0)}, extra_paths=[])
    params = SimpleNamespace(auto_multi_cycle_ncycles={"a": 6})
    seen = {"candidate": trial}
    with patch.object(mcp, "PROPOSE_CONFIRM_DOWN", return_value={"a": 3}), patch.object(
        SWEEP, "IMPLEMENTATION_SIGNATURE", return_value="candidate"
    ), patch.object(
        SWEEP.SYN,
        "SYN_TOOL",
        SimpleNamespace(
            SYN_AND_REPORT_TIMING_MULTIMAIN=lambda *a: (_ for _ in ()).throw(
                AssertionError("re-synthesized an observed candidate")
            )
        ),
    ), patch.object(SWEEP.SYN, "GET_TARGET_MHZ", return_value=100), patch.object(
        SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", return_value={"a"}
    ):
        assert SWEEP.CONFIRM_PROVISIONAL_MCP_SEEDS(report, None, params, seen) is report
    assert params.auto_multi_cycle_ncycles == {"a": 6}


def test_isolated_mcp_evidence_keeps_the_worst_replica():
    from unittest.mock import patch
    import VHDL, AUTO_MULTI_CYCLE as mcp
    from scripted_sweep_backend import path

    group = mcp.AutoMultiCycleGroup("g", SWEEP.LOGIC.AutoMultiCycleConstraint("g"))
    group.paths = [("top", "launch", "capture")]
    ps = FakeParserState({"top": FakeLogic("top")})

    def report(raw):
        row = path("top", raw / 2, pair="x")
        row.start_reg_name, row.end_reg_name = "top/x/launch_reg[0]", "top/x/capture_reg[0]"
        row.requirement_ns, row.slack_ns, row.end_pin_name = 20.0, 20.0 - raw, "D"
        return SimpleNamespace(path_reports={"clk": row}, extra_paths=[])

    evidence = {}
    with patch.object(mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", return_value={"g": group}), patch.object(
        VHDL, "GET_ENTITY_NAME", return_value="top"
    ), patch.object(
        mcp, "GET_MCP_CELL_PATHS", return_value=[(("x", "launch", "capture"), "top/x/launch_reg[*]", "top/x/capture_reg[*]", group.constraint)]
    ), patch.object(mcp, "MCP_EFFECTIVE_NCYCLES", return_value=2), patch.object(
        mcp, "MCP_SHAPE", return_value="shape"
    ), patch.object(mcp, "ISOLATED_MCP_EVIDENCE", evidence):
        group.constraint.key = "g"
        mcp.REMEMBER_ISOLATED_REPORTS(report(57.0), ps, SimpleNamespace(TimingParamsLookupTable={}), "top")
        mcp.REMEMBER_ISOLATED_REPORTS(report(45.0), ps, SimpleNamespace(TimingParamsLookupTable={}), "top")
    assert evidence == {("g", "shape"): 57.0}


def test_lock_survives_real_reelaboration_with_resized_lanes():
    """A real two-pass parse (like pin-and-confirm): pass 2 resizes the
    latency-sized lanes and adds helper instances. The owning MAIN reuses the
    concrete interior on every instance; the other MAIN inherits nothing."""
    import subprocess

    design = Path(__file__).with_name("c_structs_pkg_relayout_design.py").resolve()
    code = r"""
import sys, copy, tempfile
import LOGIC, PY_TO_LOGIC, SYN, AUTO_PIPELINE, SWEEP, pypeline
SYN.SYN_OUTPUT_DIRECTORY = tempfile.mkdtemp()
m = LOGIC.SUBMODULE_MARKER
enc, dec = "c_structs_pkg_relayout_encrypt", "c_structs_pkg_relayout_decrypt"
def parse(cache):
    pypeline.SET_AUTO_PIPELINE_LATENCY_CACHE(cache)
    return PY_TO_LOGIC.PARSE_FILE(sys.argv[1])
ps1 = parse({})
func = [f for f in ps1.FuncToInstances if f.startswith("body_v_direction_encrypt")][0]
table1 = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(ps1)
plan1 = SWEEP.MainSweepPlan(enc, 100)
targets, _ = SWEEP.MINISWEEP_LOCK_TARGETS(func, plan1, ps1)
assert len(targets) == 2 and SWEEP.LOCK_BLOCKED_REASON(func, plan1, targets, ps1) is None
isolated = copy.deepcopy(table1)
leaf = [i for i in isolated if i.startswith(targets[0] + m) and "MULT" in i][0]
isolated[leaf].SET_SLICES([0.5])
concrete = AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(targets[0], isolated, ps1)
for inst in targets:
    plan1.locked[inst] = SWEEP.MiniSweepLock(
        [0.5], concrete=concrete,
        model_fingerprint=SWEEP.SUBTREE_MODEL_FINGERPRINT(inst, ps1))
SWEEP.STORE_CARRIED_LOCKS({enc: plan1}, ps1)
keys = {k for l in ps1.FuncLogicLookupTable.values()
        for k in l.sub_inst_to_auto_pipeline_key.values()}
ps2 = parse({k: 3 for k in keys})  # lanes 2 -> 5 in both directions
table2 = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(ps2)
plan2 = SWEEP.MainSweepPlan(enc, 100)
SWEEP.LOAD_CARRIED_LOCKS(plan2, ps2, table2)
new_targets, _ = SWEEP.MINISWEEP_LOCK_TARGETS(func, plan2, ps2)
assert len(new_targets) == 5 and sorted(plan2.locked) == sorted(new_targets)
table2 = SWEEP.APPLY_LOCKS(plan2, ps2, table2)
strip = lambda c: {r: {k: v for k, v in rec.items() if k != "fixed"} for r, rec in c.items()}
for inst in new_targets:
    assert strip(AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(inst, table2, ps2)) == strip(concrete), inst
other = SWEEP.MainSweepPlan(dec, 100)
SWEEP.LOAD_CARRIED_LOCKS(other, ps2, table2)
assert other.locked == {}
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(design)],
        env=dict(os.environ, PYTHONPATH=str(Path(SWEEP.__file__).parent)),
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-3000:]


def test_seed_replays_entity_hash_after_real_reelaboration():
    """A resized lane wrapper and renamed call sites preserve heterogeneous
    placements in repeated helpers, including the deliberately empty calls."""
    import subprocess
    source = Path(__file__).with_name("c_structs_pkg_relayout_design.py").read_text()
    source = source.replace("def make_mac(direction: str):", "@hw_func\ndef seed_step(x: uint32_t) -> uint32_t:\n    return x * x\n\n\ndef make_mac(direction: str):")
    source = source.replace("return x * x + salt", "return seed_step(seed_step(x)) + salt")
    code = r"""
import sys, tempfile
from pathlib import Path
import PY_TO_LOGIC, SYN, AUTO_PIPELINE, pypeline, LOGIC
SYN.SYN_OUTPUT_DIRECTORY = tempfile.mkdtemp()
file = Path(sys.argv[1])
pypeline.SET_AUTO_PIPELINE_LATENCY_CACHE({})
a = PY_TO_LOGIC.PARSE_FILE(str(file))
ta = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(a)
m = LOGIC.SUBMODULE_MARKER
roots = [i + m + local for i,logic in a.LogicInstLookupTable.items()
         for local in logic.sub_inst_to_auto_pipeline_key]
for root in roots:
    leaves = sorted(i for i in ta if i.startswith(root + m)
                    and a.LogicInstLookupTable[i].func_name == "seed_step")
    assert len(leaves) == 2, leaves
    ta[leaves[0]].SET_HAS_OUT_REGS(True)
    # One exact bit split in the final add must also survive.
    adds = [i for i in ta if i.startswith(root + m)
            and a.LogicInstLookupTable[i].func_name.startswith("BIN_OP_PLUS")]
    assert len(adds) == 1, adds
    ta[adds[0]].SET_EXACT_BIT_BOUNDARIES((9,), 32)
    ta[adds[0]].params_are_fixed = True
latencies, divergent = AUTO_PIPELINE.HARVEST_AUTO_PIPELINE_LATENCIES(a, ta)
assert not divergent
saved = {a.LogicInstLookupTable[root].func_name: (AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(root,ta,a),ta[root].GET_HASH_EXT(ta,a),ta[root].GET_TOTAL_LATENCY(a,ta)) for root in roots}
# Move only the caller source locations; function/type identity is unchanged.
file.write_text(file.read_text().replace("\n@MAIN", "\n\n\n@MAIN"))
pypeline.SET_AUTO_PIPELINE_LATENCY_CACHE(latencies)
b = PY_TO_LOGIC.PARSE_FILE(str(file))
tb = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(b)
tb, missing = AUTO_PIPELINE.SEED_TIMING_PARAMS_FROM_PREVIOUS(a,ta,b,tb)
assert not missing
new_roots = [i + m + local for i,logic in b.LogicInstLookupTable.items()
             for local in logic.sub_inst_to_auto_pipeline_key]
assert set(roots).isdisjoint(new_roots), (roots,new_roots)
assert len(new_roots) > len(roots), (roots,new_roots)
for root in new_roots:
    concrete, entity_hash, depth = saved[b.LogicInstLookupTable[root].func_name]
    assert AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(root,tb,b) == concrete
    assert tb[root].GET_HASH_EXT(tb,b) == entity_hash
    assert tb[root].GET_TOTAL_LATENCY(b,tb) == depth
print("Exact region parameters, entity hashes and depths preserved after resized/renamed re-elaboration")
"""
    with tempfile.TemporaryDirectory() as directory:
        design = Path(directory) / "seed_replay_design.py"
        design.write_text(source)
        result = subprocess.run([sys.executable, "-c", code, str(design)],
            env=dict(os.environ, PYTHONPATH=str(Path(SWEEP.__file__).parent)),
            text=True, capture_output=True)
        assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-4000:]


def test_confirmation_prints_one_worst_value_per_main():
    import io
    from contextlib import redirect_stdout
    from unittest.mock import patch
    from scripted_sweep_backend import path
    import SYN
    ps = SimpleNamespace(LogicInstLookupTable={"m": FakeLogic("m")})
    rows = [path("m", 12.0), path("m", 11.0), path("m", 13.0)]
    with patch.object(SWEEP, "FEEDBACK_PATHS", return_value=rows), patch.object(
        SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", return_value={"m"}
    ), patch.object(SYN, "GET_TARGET_MHZ", return_value=80), redirect_stdout(io.StringIO()) as captured:
        met, measured, failures = SWEEP.REPORT_CONFIRMATION_RESULTS(None, ps, None)
    assert not met and measured == {"m": 1000.0 / 13.0}
    assert len(failures) == 1
    lines = captured.getvalue().splitlines()
    assert len(lines) == 1 and lines[0].startswith("FAIL m: 76.92 MHz")
    assert "worst reported path" in lines[0]


def test_final_run_fails_on_any_late_clock():
    import io
    from contextlib import redirect_stdout
    from unittest.mock import patch
    from scripted_sweep_backend import path
    import SYN

    def verdict(check, **delays):
        """check's result and failures for a report with a path per clock. A clock
        that names no MAIN has a path the sweep can't place in the design."""
        rows = [path(clock, delay) for clock, delay in delays.items()]
        for row, clock in zip(rows, delays):
            row.path_group, row.target_mhz = clock, 80.0
        with (
            patch.object(SWEEP, "FEEDBACK_PATHS", return_value=rows),
            patch.object(
                SWEEP,
                "GET_MAIN_INSTS_FOR_PATH_REPORT",
                side_effect=lambda row, *_: {row.path_group} & {"fast", "slow"},
            ),
            patch.object(SYN, "GET_TARGET_MHZ", return_value=80.0),
            redirect_stdout(io.StringIO()),
        ):
            return check(None, parser_state, params), params.sweep_timing_failures

    parser_state = SimpleNamespace(
        LogicInstLookupTable={name: FakeLogic(name) for name in ("fast", "slow")}
    )
    params = SimpleNamespace(sweep_timing_failures=None)
    final_run, name = SWEEP.FINAL_RUN_MEETS_TIMING, "final --pins run"
    assert verdict(final_run, fast=9.0, slow=20.0) == (
        False,
        [("slow", 80.0, 50.0, name)],
    )
    assert verdict(final_run, fast=9.0, orphan=20.0) == (
        False,
        [("orphan", 80.0, 50.0, name)],
    )
    # A clock with no path at all isn't a miss.
    assert verdict(final_run, fast=9.0) == (True, [])
    # The sweep has nothing to change for a path in no MAIN, so its own runs pass.
    (met, _measured, failures), _ = verdict(
        SWEEP.REPORT_CONFIRMATION_RESULTS, fast=9.0, orphan=20.0
    )
    assert met and failures == []


def test_estimated_unsliceable_span_is_not_an_impossibility_verdict():
    import io
    from contextlib import redirect_stdout
    blame = SimpleNamespace(inst_path="main____mux", reason="inside_state_regs_container", hard=True)
    landscape = SimpleNamespace(total_units=2361, units_to_ns=0.1,
        floor_mhz=lambda: 46.5, floor_blame=blame, floor_ns=21.5)
    plan = SimpleNamespace(main_inst="main", subtrees=["main"], landscapes={"main":landscape},
        target_period_ns=12.5, target_mhz=80)
    ps = SimpleNamespace(LogicInstLookupTable={"main":FakeLogic("main")})
    with redirect_stdout(io.StringIO()) as captured:
        SWEEP.PRINT_FLOOR_REPORT(plan, ps)
    text = captured.getvalue()
    assert "estimated frequency ceiling" in text and "not a timing verdict" in text
    assert "cannot be met" not in text and "predicted floor" not in text


def test_pipelined_confirmation_failure_preserves_unaffected_mains():
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN, VHDL, AUTO_MULTI_CYCLE as mcp

    ps = FakeParserState({m: FakeLogic(m) for m in ("a", "b")})
    ps.main_mhz = {"a": 100, "b": 100}
    ps.part = "scripted"
    table = {m: AUTO_PIPELINE.TimingParams(m, l) for m, l in ps.LogicInstLookupTable.items()}
    table["b"].SET_SLICES([0.5])
    params = SimpleNamespace(TimingParamsLookupTable=table, auto_multi_cycle_ncycles={})
    seen = {}

    def fallback(ps_, params_):
        seen.update(params_.confirmation_preserved_mains)
        return params_

    backend = ScriptedBackend(lambda ps, p: [path("a", 15.0), path("b", 5.0)], True)
    noop = lambda *a, **kw: None
    with ExitStack() as stack:
        for obj, name, value in [
            (SYN, "SYN_TOOL", backend),
            (SYN, "PART_SET_TOOL", noop),
            (SYN, "GET_TARGET_MHZ", lambda m, p: 100),
            (SYN, "LOGIC_IS_ZERO_DELAY", lambda *a, **kw: False),
            (SYN, "WRITE_BLACK_BOX_FILES", noop),
            (SYN, "WRITE_REGISTERS_ESTIMATE_FILE", noop),
            (SYN, "WRITE_AREA_ESTIMATE_FILE", noop),
            (SYN, "ESTIMATE_DESIGN_AREA", lambda *a: {"total_area": 0}),
            (SYN, "PRINT_MEASURED_AREA_IF_AVAILABLE", noop),
            (VHDL, "WRITE_CLK_CROSS_ENTITIES", noop),
            (VHDL, "WRITE_MULTIMAIN_TOP", noop),
            (AUTO_PIPELINE, "INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES", lambda *a: set()),
            (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES", noop),
            # Both MAINs are pipelined (a fallback sweep can replan them)
            (AUTO_PIPELINE, "COLLECT_CUT_SUBTREES", lambda m, p: [m]),
            (SWEEP, "SUMMARIZE_SUBTREE_PIPELINE", lambda *a: (False, [], 0)),
            (SWEEP, "RECORD_CONFIRMATION_RESULTS", noop),
            (SWEEP, "SYNTHESIS_OBSERVATIONS", []),
            (SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", lambda p, *a: {p.start_reg_name.split("/")[0]}),
            (SWEEP, "DO_PLANNED_THROUGHPUT_SWEEP", fallback),
            (mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", lambda p: {}),
            (mcp, "SEED_COUNTS", noop),
            (mcp, "PROPOSE_CONFIRM_DOWN", lambda *a: {}),
            (mcp, "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT", lambda *a: None),
        ]:
            stack.enter_context(patch.object(obj, name, value))
        _result, met = SWEEP.DO_SEEDED_CONFIRM_OR_SWEEP(ps, params)
    assert not met and len(backend.calls) == 1
    # Only the failing MAIN is replanned; the passing one keeps what was built.
    assert set(seen) == {"b"} and seen["b"][""]["slices"] == [0.5]


def test_confirmation_skipped_when_mcp_seed_changes_consumed_count():
    """A consumed AUTO_MULTI_CYCLE count sets the handshake's compare
    constant, so a changed seed means re-elaboration is certain. Only a
    count that matches the consumed hardware is worth a confirmation."""
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN, VHDL, AUTO_MULTI_CYCLE as mcp

    def run(seeded):
        ps = FakeParserState({"a": FakeLogic("a")})
        ps.main_mhz = {"a": 100}
        ps.part = "scripted"
        table = {"a": AUTO_PIPELINE.TimingParams("a", ps.LogicInstLookupTable["a"])}
        params = SimpleNamespace(TimingParamsLookupTable=table, auto_multi_cycle_ncycles={})
        backend = ScriptedBackend(lambda ps, p: [path("a", 5.0)], True)
        noop = lambda *a, **kw: None
        with ExitStack() as stack:
            for obj, name, value in [
                (SYN, "SYN_TOOL", backend),
                (SYN, "PART_SET_TOOL", noop),
                (SYN, "GET_TARGET_MHZ", lambda m, p: 100),
                (SYN, "LOGIC_IS_ZERO_DELAY", lambda *a, **kw: False),
                (SYN, "WRITE_BLACK_BOX_FILES", noop),
                (SYN, "WRITE_REGISTERS_ESTIMATE_FILE", noop),
                (SYN, "WRITE_AREA_ESTIMATE_FILE", noop),
                (SYN, "ESTIMATE_DESIGN_AREA", lambda *a: {"total_area": 0}),
                (SYN, "PRINT_MEASURED_AREA_IF_AVAILABLE", noop),
                (VHDL, "WRITE_CLK_CROSS_ENTITIES", noop),
                (VHDL, "WRITE_MULTIMAIN_TOP", noop),
                (AUTO_PIPELINE, "INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES", lambda *a: set()),
                (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES", noop),
                (AUTO_PIPELINE, "COLLECT_CUT_SUBTREES", lambda *a: []),
                (SWEEP, "RECORD_CONFIRMATION_RESULTS", noop),
                (SWEEP, "SYNTHESIS_OBSERVATIONS", []),
                (SWEEP, "GET_MAIN_INSTS_FOR_PATH_REPORT", lambda p, *a: {"a"}),
                (mcp, "COLLECT_AUTO_MULTI_CYCLE_GROUPS", lambda p: {}),
                (mcp, "SEED_COUNTS", lambda ps_, params_: dict(seeded)),
                (mcp, "ELABORATED_AUTO_MULTI_CYCLE_NCYCLES", lambda p: {"k": 3}),
                (mcp, "PROPOSE_CONFIRM_DOWN", lambda *a: {}),
                (mcp, "AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT", lambda *a: None),
            ]:
                stack.enter_context(patch.object(obj, name, value))
            _result, met = SWEEP.DO_SEEDED_CONFIRM_OR_SWEEP(ps, params)
        return met, len(backend.calls)

    assert run({"k": 7}) == (None, 0)
    assert run({"k": 3}) == (True, 1)


def _run_trim_sweep(stage_delays_by_cuts, effort=2, uncut_delay=None, initial_cuts=4,
                    report_hook=None, extra_patches=()):
    """Script stage delays independently of cut count, with a second uncut
    subtree in the same MAIN. Use real path attribution over both landscapes.
    Only the planner/lowering and backend are replaced; trimming, retention,
    implementation identity and the synthesis budget use the real sweep loop.
    """
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN

    marker = SWEEP.LOGIC.SUBMODULE_MARKER
    pipe, side = "a" + marker + "pipe", "a" + marker + "side"
    main, pipe_logic, side_logic = FakeLogic("a"), FakeLogic("pipe_root"), FakeLogic("side_root")
    main.submodule_instances = {"pipe": "pipe_root", "side": "side_root"}
    ps = FakeParserState({"a": main, pipe: pipe_logic, side: side_logic})
    ps.main_mhz = {"a": 100}
    ps.FuncToInstances = {l.func_name: {i} for i, l in ps.LogicInstLookupTable.items()}
    for logic in ps.FuncLogicLookupTable.values():
        logic.delay, logic.delay_is_estimated = 40, False

    def fresh(_):
        return {i: AUTO_PIPELINE.TimingParams(i, l) for i, l in ps.LogicInstLookupTable.items()}

    def landscape(root, *args):
        view = SWEEP.SliceLandscape(root, 20, 0.1)
        func = "pipe_op" if root == pipe else "side_op"
        segment = SWEEP.Segment(root + marker + "op", func, 0, 20, SWEEP.Segment.SLICEABLE)
        segment.ancestor_funcs = {ps.LogicInstLookupTable[root].func_name, func}
        view.segments.append(segment)
        view.finalize({})
        return view

    def placements(view, budget, fixed_placements=()):
        if view.subtree_root_inst == side:
            return [], []
        # Give the real loop distinct candidates at successively lower budgets.
        n = max(0, min(initial_cuts, round(initial_cuts * view.budget_units_for_period(10.0) / budget)))
        cuts = [round(20 * (i + 1) / (n + 1)) for i in range(n)]
        return cuts, [SimpleNamespace(axis_unit=c, to_dict=lambda c=c: {"axis_unit": c}) for c in cuts]

    def apply(placed, ps_, tpl, **kw):
        tpl[pipe].SET_SLICES([(i + 1) / (len(placed) + 1.0) for i in range(len(placed))])
        return tpl

    observed_cuts = []

    def rule(ps_, params_):
        table = params_.TimingParamsLookupTable
        n = len(table[pipe]._slices)
        assert table[side].IS_EMPTY(), table[side]._slices
        observed_cuts.append(n)
        reports = [path("a", max(stage_delays_by_cuts[n]), pair="pipe/pipe_op")]
        if uncut_delay is not None:
            reports.append(path("a", uncut_delay, pair="side/side_op"))
        if report_hook is not None:
            report_hook(n, params_, reports)
        return reports

    backend = ScriptedBackend(rule, multiple=report_hook is not None)
    params = SimpleNamespace(TimingParamsLookupTable=fresh(ps), auto_multi_cycle_ncycles={})
    with tempfile.TemporaryDirectory() as out, ExitStack() as stack:
        extra = [
            (SYN, "SYN_OUTPUT_DIRECTORY", out),
            (SWEEP, "PIPELINE_MIN_EFFORT", effort),
            (AUTO_PIPELINE, "COLLECT_CUT_SUBTREES", lambda *a: [pipe, side]),
            (SWEEP, "BUILD_SLICE_LANDSCAPE", landscape),
            (SWEEP, "PLAN_PIPELINE_PLACEMENTS", placements),
            (SWEEP, "CHUNK_SELECTED_MUX_OUTPUT_BANKS", lambda placed, *a: placed),
            (SWEEP, "APPLY_PIPELINE_PLACEMENTS", apply),
            (SWEEP, "CHECK_PIPELINE_PLACEMENTS_REALIZED", lambda *a: None),
            (SWEEP, "DROP_NON_DEEPENING_PLACEMENTS", lambda root, cuts, placed, *a: (cuts, placed)),
            (SWEEP, "PIPELINE_PLACEMENT_FINGERPRINT", lambda placed, locked: repr(sorted((k, len(v)) for k, v in placed.items()))),
            (SWEEP, "SUMMARIZE_SUBTREE_PIPELINE", lambda m, st, t, p: (False, [], len(t[pipe]._slices))),
            (SWEEP, "GET_SUBTREE_PIPELINE_STAGES", lambda plan, t, p: len(t[pipe]._slices)),
            (AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", lambda *a: None),
            (AUTO_PIPELINE.TimingParams, "GET_TOTAL_LATENCY", lambda self, ps_, t: sum(
                len(t[i]._slices) for i in t if i == self.inst_name or i.startswith(self.inst_name + marker))),
        ]
        for obj, key, value in _scripted_sweep_patches(backend, fresh, extra + list(extra_patches)):
            stack.enter_context(patch.object(obj, key, value))
        result = SWEEP.DO_PLANNED_THROUGHPUT_SWEEP(ps, params)
        signature = SWEEP.IMPLEMENTATION_SIGNATURE(ps, result)
    assert not result.sweep_timing_failures, result.sweep_timing_failures
    retained_cuts = len(result.TimingParamsLookupTable[pipe]._slices)
    # Restoration must use the actual passing implementation, not just its count.
    assert signature in [sig for n, sig in zip(observed_cuts, backend.calls) if n == retained_cuts]
    # Snapshots share the parse's Logic rather than copying a Logic graph per
    # instance (SWEEP_DESIGN.md#floor, restoring the best-seen result).
    for inst, timing_params in result.TimingParamsLookupTable.items():
        assert timing_params.logic is ps.LogicInstLookupTable[inst], inst
    return observed_cuts, retained_cuts


def test_trim_probes_uneven_stages_despite_small_timing_margin():
    # Merging two 2 ns stages leaves the 9.95 ns bottleneck unchanged.
    # A cut-count ratio incorrectly predicted an 80.4 MHz ceiling for 3 cuts.
    stages = {4: [9.95, 2, 2, 2, 2], 3: [9.95, 4, 2, 2], 2: [11.95, 4, 2]}
    assert _run_trim_sweep(stages) == ([4, 3, 2], 3)


def test_trim_probes_when_worst_path_is_in_an_uncut_subtree():
    # The side path sets 100.5 MHz throughout. Removing pipe registers cannot
    # scale that path's delay. Both probes pass; stop at the two-probe budget.
    stages = {4: [2, 2, 2, 2, 2], 3: [4, 2, 2, 2], 2: [4, 4, 2]}
    assert _run_trim_sweep(stages, uncut_delay=9.95) == ([4, 3, 2], 2)


def test_trim_failed_probe_restores_passing_implementation():
    stages = {4: [9.95, 2, 2, 2, 2], 3: [11.95, 2, 2, 2]}
    assert _run_trim_sweep(stages) == ([4, 3], 4)


def test_trim_zero_effort_accepts_first_passing_implementation():
    assert _run_trim_sweep({4: [9.95, 2, 2, 2, 2]}, effort=0) == ([4], 4)


def test_trim_probes_removing_the_last_optional_cut():
    stages = {1: [9.95, 2], 0: [9.95]}
    assert _run_trim_sweep(stages, initial_cuts=1) == ([1, 0], 0)


def test_trim_failed_zero_cut_probe_restores_the_passing_registers():
    stages = {1: [9.95, 2], 0: [11.95]}
    assert _run_trim_sweep(stages, initial_cuts=1) == ([1, 0], 1)


def test_infinite_budget_needs_no_optional_cut_before_an_atomic_tail():
    view = SWEEP.SliceLandscape("a", 20, 0.1)
    view.segments = [
        SWEEP.Segment("a____op", "op", 0, 10, SWEEP.Segment.SLICEABLE),
        SWEEP.Segment("a____tail", "tail", 10, 20, SWEEP.Segment.ATOMIC),
    ]
    view.finalize({})
    assert SWEEP.PLAN_CUTS(view, float("inf")) == []


def test_infinite_budget_retains_required_placement_units():
    view = SWEEP.SliceLandscape("a", 20, 0.1)
    view.segments = [
        SWEEP.Segment("a____op1", "op1", 0, 6, SWEEP.Segment.SLICEABLE_1LL),
        SWEEP.Segment("a____op2", "op2", 6, 13, SWEEP.Segment.SLICEABLE_1LL),
        SWEEP.Segment("a____op3", "op3", 13, 20, SWEEP.Segment.SLICEABLE_1LL),
    ]
    view.finalize({})
    assert SWEEP.PLAN_CUTS(view, float("inf"), required_units={5, 12}) == [5, 12]


def test_zero_density_trim_preserves_fixed_latency_region_count():
    region = SimpleNamespace(constraint=SimpleNamespace(is_fixed=lambda: True, latency=2))
    assert AUTO_PIPELINE._AUTO_PIPELINE_REGION_COUNT(region, 10.0, 1.0, zero_cut_probe=True) == (2, False)


def test_zero_density_trim_removes_optional_region_cuts():
    view = SWEEP.SliceLandscape("a", 20, 0.1)
    view.segments = [SWEEP.Segment("a____op", "op", 0, 20, SWEEP.Segment.SLICEABLE)]
    view.finalize({})
    region = SimpleNamespace(
        constraint=SimpleNamespace(is_fixed=lambda: False, max_latency=None),
        landscape=view, start_pending=False, scale=1.0,
    )
    assert AUTO_PIPELINE._AUTO_PIPELINE_REGION_COUNT(region, 10.0, 1.0, zero_cut_probe=True) == (0, False)


def test_unresolved_region_keeps_zero_cut_probe_during_mcp_repair():
    from unittest.mock import patch

    region = AUTO_PIPELINE.AutoPipelineRegion(
        "a", SWEEP.LOGIC.AutoPipelineLatency(max_latency=3), None, "core"
    )
    region.count = 0
    view = SWEEP.SliceLandscape("a", 20, 0.1)
    view.segments = [SWEEP.Segment("a____op", "op", 0, 20, SWEEP.Segment.SLICEABLE)]
    view.finalize({})
    lowered_counts = []

    def lower(region, count, ps, tpl, *args, **kwargs):
        lowered_counts.append(count)
        return tpl

    with patch.object(SWEEP, "BUILD_SLICE_LANDSCAPE", return_value=view), patch.object(
        AUTO_PIPELINE, "_ENFORCE_ONE_AUTO_PIPELINE_REGION", side_effect=lower
    ):
        AUTO_PIPELINE.ENFORCE_AUTO_PIPELINE_REGIONS(
            [region], None, {"a": SimpleNamespace(params_are_fixed=False)},
            period_ns=10.0, zero_cut_probe=True, unresolved=True,
        )
    # An unrelated MCP count may need another iteration before the trim can
    # finish. Keep testing the zero-cut implementation in that iteration.
    assert lowered_counts == [0], lowered_counts


def test_replayed_plan_keeps_the_landscape_its_cuts_came_from():
    """A met MAIN replays its snapshot while a delay-model refresh shrinks the
    landscape (the measured fallback). Its cut offsets must not be evaluated
    against the rebuilt axis (the 40 MHz WireGuard run's IndexError)."""
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN

    order = ["a", "b"]
    ps = FakeParserState({m: FakeLogic(m) for m in order})
    ps.main_mhz = {m: 100 for m in order}
    ps.FuncToInstances = {m: {m} for m in order}
    for logic in ps.LogicInstLookupTable.values():
        logic.delay, logic.delay_is_estimated = 5, False

    def fresh(_):
        return {m: AUTO_PIPELINE.TimingParams(m, ps.LogicInstLookupTable[m]) for m in order}

    built = {}

    def landscape(root, *args):
        # First build per root: 20 units; after a "model refresh": 5 units.
        units = 20 if root not in built else 5
        built[root] = built.get(root, 0) + 1
        view = SWEEP.SliceLandscape(root, units, 0.1)
        view.finalize({})
        return view

    def planner(landscape, budget, **kwargs):
        return [landscape.total_units - 2], []

    backend = ScriptedBackend(lambda ps, p: [path("a", 15.0), path("b", 5.0)], True)
    params = SimpleNamespace(TimingParamsLookupTable=fresh(ps), auto_multi_cycle_ncycles={})
    with tempfile.TemporaryDirectory() as out, ExitStack() as stack:
        extra = [
            (SYN, "SYN_OUTPUT_DIRECTORY", out),
            (SWEEP, "BUILD_SLICE_LANDSCAPE", landscape),
            (SWEEP, "PLAN_PIPELINE_PLACEMENTS", planner),
        ]
        for obj, key, value in _scripted_sweep_patches(backend, fresh, extra):
            stack.enter_context(patch.object(obj, key, value))
        result = SWEEP.DO_PLANNED_THROUGHPUT_SWEEP(ps, params)
    assert built["b"] == 1, built  # the replaying MAIN kept its first landscape
    assert built["a"] > 1, built  # the failing MAIN replanned on the new model
    failing = {f[0] for f in result.sweep_timing_failures}
    assert failing == {"a"}, result.sweep_timing_failures


def test_fresh_concrete_candidate_is_tried_before_measured_fallback():
    """A stagnant MAIN that just received a new concrete lock is not yet
    stagnant: the lock is synthesized first, and the broad measured fallback
    runs only if stagnation persists (the 40 MHz run measured 25 functions
    before trying two fresh locks that then met)."""
    from unittest.mock import patch
    from contextlib import ExitStack
    from scripted_sweep_backend import ScriptedBackend, path
    import SYN

    marker = SWEEP.LOGIC.SUBMODULE_MARKER
    main, helper = FakeLogic("a"), FakeLogic("h_a")
    main.submodule_instances = {"h": "h_a"}
    child = "a" + marker + "h"
    ps = FakeParserState({"a": main, child: helper})
    ps.main_mhz = {"a": 100}
    ps.FuncToInstances = {"a": {"a"}, "h_a": {child}}
    main.delay, main.delay_is_estimated = 200, False
    helper.delay, helper.delay_is_estimated = 150, True  # an estimate is in play

    def fresh(_):
        return {i: AUTO_PIPELINE.TimingParams(i, l) for i, l in ps.LogicInstLookupTable.items()}

    def mini(func, plan, ps_):
        table = fresh(ps_)
        table[child].SET_SLICES([0.5])
        plan.locked[child] = SWEEP.MiniSweepLock(
            [0.5],
            concrete=AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(child, table, ps_),
            model_fingerprint=SWEEP.SUBTREE_MODEL_FINGERPRINT(child, ps_),
        )
        return True

    measured = []

    def measure(funcs, ps_, refine_opaque=False):
        measured.append(list(funcs))
        for f in funcs:
            ps_.FuncLogicLookupTable[f].delay_is_estimated = False
        return set(funcs)

    def rule(ps_, params):
        locked = len(params.TimingParamsLookupTable[child]._slices) > 0
        return [path("a", 5.0 if locked else 15.0)]

    backend = ScriptedBackend(rule, True)
    params = SimpleNamespace(TimingParamsLookupTable=fresh(ps), auto_multi_cycle_ncycles={})
    with tempfile.TemporaryDirectory() as out, ExitStack() as stack:
        extra = [
            (SYN, "SYN_OUTPUT_DIRECTORY", out),
            (SYN, "MEASURE_DELAYS", measure),
            # Scheduling policy is covered by synthesis_scope_test; this
            # scripted fixture tests when an eligible fallback is attempted.
            (SYN, "PATH_DELAY_IS_MEASURABLE", lambda l, ps_: l is helper),
            (SYN, "HIER_SYN_MODE", "leaf"),
            (SWEEP, "RUN_HOTSPOT_MINISWEEP", mini),
            (SWEEP, "RESOLVE_PIPELINABLE_HOTSPOT", lambda p_, plan, ps_: ("h_a", None, "")),
            (AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", lambda *a: None),
            (AUTO_PIPELINE, "FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL", lambda *a: True),
            (
                AUTO_PIPELINE.TimingParams,
                "GET_TOTAL_LATENCY",
                lambda self, _ps, t: sum(
                    len(t[i]._slices) for i in t
                    if i == self.inst_name or i.startswith(self.inst_name + marker)
                ),
            ),
            (
                SWEEP,
                "SUMMARIZE_SUBTREE_PIPELINE",
                lambda m, st, t, p_: (False, [], len(t[child]._slices)),
            ),
            (
                SWEEP,
                "GET_SUBTREE_PIPELINE_STAGES",
                lambda plan, t, p_: len(t[child]._slices),
            ),
        ]
        for obj, key, value in _scripted_sweep_patches(backend, fresh, extra):
            stack.enter_context(patch.object(obj, key, value))
        result = SWEEP.DO_PLANNED_THROUGHPUT_SWEEP(ps, params)
    assert not result.sweep_timing_failures, result.sweep_timing_failures
    assert len(result.TimingParamsLookupTable[child]._slices) == 1
    # The fresh lock met: the broad fallback was never needed.
    assert measured == [], measured
    assert len(backend.calls) == 2, backend.calls


def test_untimed_region_warning_names_regions_their_depth_cannot_meet():
    """WireGuard's perf testbench: synthesis removed a region fed by constants,
    the design met 80 MHz, and the sweep trimmed the region to 0 stages though
    its own 30.7 ns delay needs about 3. A stale latency-memory piece later
    started WireGuard's decrypt coefficient region at 2 stages: 37.1 ns is
    1.48 periods per stage at 80 MHz, which must be flagged too."""
    import pypeline

    marker = LOGIC.SUBMODULE_MARKER
    main = FakeLogic("main")
    timed, untimed = FakeLogic("timed"), FakeLogic("untimed")
    near, stale = FakeLogic("near"), FakeLogic("stale")
    main.submodule_instances = {"t": "timed", "u": "untimed", "n": "near", "s": "stale"}
    main.sub_inst_to_auto_pipeline_key = {
        "t": "timed_key", "u": "untimed_key", "n": "near_key", "s": "stale_key"
    }
    for region, delay_ns in ((timed, 30.7), (untimed, 30.7), (near, 30.7), (stale, 37.1)):
        region.sub_inst_to_auto_pipeline_key = {}
        region.delay = int(delay_ns * SYN.DELAY_UNIT_MULT)
        region.delay_is_estimated = False
    ps = FakeParserState(
        {
            "main": main,
            "main" + marker + "t": timed,
            "main" + marker + "u": untimed,
            "main" + marker + "n": near,
            "main" + marker + "s": stale,
        }
    )
    ps.main_mhz = {"main": 80.0}
    table = {
        i: AUTO_PIPELINE.TimingParams(i, l) for i, l in ps.LogicInstLookupTable.items()
    }
    # 4 stages of ~7.7 ns meet 12.5 ns; 1 stage of 30.7 ns cannot. 2 stages of
    # 15.35 ns (1.23 periods) can, with optimization across the boundary;
    # 2 stages of 18.55 ns (1.48 periods) cannot.
    table["main" + marker + "t"].SET_SLICES([0.25, 0.5, 0.75])
    table["main" + marker + "n"].SET_SLICES([0.5])
    table["main" + marker + "s"].SET_SLICES([0.5])
    timing = SimpleNamespace(TimingParamsLookupTable=table, sweep_timing_failures=[])
    mode = pypeline.AUTO_PIPELINE_BUILD_MODE()
    try:
        pypeline.SET_AUTO_PIPELINE_BUILD_MODE("sweep")
        assert SWEEP.WARN_UNTIMED_REGIONS(ps, timing) == {
            "untimed_key": "main", "stale_key": "main"
        }
        # A failing MAIN already reports its problem
        timing.sweep_timing_failures = [("main", 80.0, 32.6, "timing")]
        assert SWEEP.WARN_UNTIMED_REGIONS(ps, timing) == {}
        timing.sweep_timing_failures = []
        # An estimate is not evidence that the region cannot meet the goal
        untimed.delay_is_estimated = True
        stale.delay_is_estimated = True
        assert SWEEP.WARN_UNTIMED_REGIONS(ps, timing) == {}
        untimed.delay_is_estimated = False
        stale.delay_is_estimated = False
        # A --comb build leaves regions unpipelined on purpose
        pypeline.SET_AUTO_PIPELINE_BUILD_MODE("fixed_only")
        assert SWEEP.WARN_UNTIMED_REGIONS(ps, timing) == {}
    finally:
        pypeline.SET_AUTO_PIPELINE_BUILD_MODE(mode)


def test_timing_evidence_complete_paths_and_multiple_clocks():
    report = SimpleNamespace(
        path_reports={
            "clk_b": SimpleNamespace(
                scope="clock_worst",
                path_group="clk_b",
                source_ns_per_clock=20.0,
                requirement_ns=20.0,
                slack_ns=0.25,
                path_delay_ns=19.75,
                start_reg_name="top/b_reg",
                end_reg_name="top/c_reg",
                start_pin_name="Q",
                end_pin_name="D",
                start_cell_type="DFF",
                end_cell_type="DFF",
                path_elements=[],
                coverage_status={"steps": "complete"},
                netlist_resources={"top/z", "top/a"},
            ),
            "clk_a": SimpleNamespace(
                scope="failing",
                path_group="clk_a",
                tool_clock_name="renamed_clock_net",
                source_ns_per_clock=10.0,
                launch_clock="clk_a",
                capture_clock="clk_a",
                launch_edge="rise",
                capture_edge="rise",
                requirement_ns=10.0,
                slack_ns=-1.994,
                path_delay_ns=11.994,
                data_path_ns=0.0,
                start_reg_name="top/a_reg",
                end_reg_name="top/ram",
                start_pin_name="C",
                end_pin_name="ENARDEN",
                start_cell_type="FDRE",
                end_cell_type="RAMB36E1",
                path_elements=[{"resource": "top/alu", "increment_ns": 0.0}],
                netlist_resources={"top/z", "top/a"},
            ),
        },
        extra_paths=[],
        cache_hit=False,
        input_signature="run-id",
        log_path="synth.log",
    )
    evidence = SYN.SERIALIZE_TIMING_EVIDENCE(
        report,
        {
            "tool": "vivado",
            "part": "xc7a100tcsg324-1",
            "measured_instance": "top",
            "purpose": "whole_design",
            "timing_variant": "comb",
        },
    )
    assert evidence["schema_version"] == 1
    assert evidence["run"] == {
        "tool": "vivado",
        "part": "xc7a100tcsg324-1",
        "measured_instance": "top",
        "purpose": "whole_design",
        "fmax_measurement": False,
        "timing_variant": "comb",
        "identity": "run-id",
        "cache_origin": "fresh",
        "artifact": "synth.log",
        "cache_hit": False,
    }
    assert [clock["constrained_name"] for clock in evidence["clocks"]] == [
        "clk_a",
        "clk_b",
    ]
    path = evidence["paths"][0]
    assert path["clock"] == "clk_a"
    assert path["timing"]["slack_ns"] == -1.994
    assert path["timing"]["reported_data_delay_ns"] == 0.0
    assert path["endpoints"]["capture"]["primitive_type"] == "RAMB36E1"
    assert path["endpoints"]["capture"]["pin_role"] == "RAM enable (port A)"
    assert path["endpoints"]["launch"]["pin_role"] == "register clock"
    assert path["steps"] == [{"resource": "top/alu", "increment_ns": 0.0}]
    assert evidence["paths"][1]["evidence_status"]["steps"] == "empty"
    assert evidence["paths"][1]["backend"]["raw_path"]["netlist_resources"] == [
        "top/a",
        "top/z",
    ]


def test_advice_path_order_and_clock_domain_resolution():
    from unittest.mock import patch

    targets = [
        {"main": main, "constrained_name": name, "target_mhz": 100}
        for main, name in (("a", "clk_a"), ("b", "clk_a"), ("c", "clk_c"))
    ]
    context = {"clock_targets": targets}
    assert SYN.TIMING_CLOCK_TARGET(context, "clk_a")["mains"] == {"a", "b"}
    assert SYN.TIMING_CLOCK_TARGET(context, "clk") is None
    shared = {"clock_targets": targets[:2]}
    assert SYN.TIMING_CLOCK_TARGET(shared, "clk")["target_mhz"] == 100
    assert SYN.TIMING_CLOCK_TARGET(shared, "unrelated") is None
    paths = [
        SimpleNamespace(
            path_group="clk_a", start_reg_name=name, end_reg_name="out", slack_ns=-1
        )
        for name in ("z", "a", "b")
    ]
    report = SimpleNamespace(path_reports={"clk_a": paths[0]}, extra_paths=paths[1:])

    def trace(ordered, run_context, rows):
        assert run_context["clock_targets"] == targets
        return {i: {"launch": path.start_reg_name} for i, path in enumerate(ordered)}

    with patch.object(SYN, "TIMING_PATH_ANALYZER", trace):
        for _ in range(2):
            evidence = SYN.SERIALIZE_TIMING_EVIDENCE(report, context)
            assert evidence["analysis_status"] == "complete"
            for row in evidence["paths"]:
                assert row["advice"]["launch"] == row["endpoints"]["launch"]["name"]
            assert [
                (c["constrained_name"], c["target_mhz"], c["result"])
                for c in evidence["clocks"]
            ] == [("clk_a", 100, "reported"), ("clk_c", 100, "missing")]
            report.extra_paths.reverse()


def test_characterization_and_missing_domain_are_distinct_from_design_misses():
    import io
    from contextlib import redirect_stdout
    from unittest.mock import patch

    path = SimpleNamespace(
        path_group="clk",
        source_ns_per_clock=1.0,
        slack_ns=-2.0,
        end_cell_name="left_SB_DFFESR_Q_D_SB_LUT4_O_LC",
        end_pin_name="CEN",
        start_pin_name="unmapped",
        logic_delay=1.2,
    )
    report = SimpleNamespace(path_reports={"clk": path})
    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", directory),
        patch.object(SYN, "TIMING_CONSOLE", "all"),
    ):
        output = io.StringIO()
        with redirect_stdout(output):
            files = SYN.PUBLISH_TIMING_REPORT(
                report, {"tool": "OPEN_TOOLS", "measured_instance": "alu"}
            )
        detail = (Path(directory) / files["text"]).read_text()
        evidence = json.loads((Path(directory) / files["json"]).read_text())
        for rendered in (detail, output.getvalue()):
            assert "characterization" in rendered and "isolated constraint" in rendered
            assert "register enable" in rendered and "None MHz" not in rendered
        assert "0 miss(es)" in output.getvalue()
        assert "pin_role" not in evidence["paths"][0]["endpoints"]["launch"]
        assert evidence["paths"][0]["timing"]["reported_data_delay_ns"] is None
        path.path_group = "clk_a"
        context = {
            "clock_targets": [
                {"constrained_name": c, "target_mhz": 100} for c in ("clk_a", "clk_b")
            ]
        }
        with redirect_stdout(output):
            files = SYN.PUBLISH_TIMING_REPORT(report, context)
        assert "clock clk_b: missing" in output.getvalue()
        assert "[missing] clk_b" in (Path(directory) / files["text"]).read_text()


def test_invalid_optional_vivado_rows_cannot_establish_coverage():
    header = "PYPELINEC_COVERAGE\tfailing\t1\t4096\n"
    for slack in ("nan", "", "unavailable", "inf"):
        paths, coverage = VIVADO.PARSE_EXTRA_PATHS(
            header
            + f"PYPELINEC_PATH\tfailing\tclk\t{slack}\t10\t8\t3\t10\ta/C\tb/D\tFDRE\tFDRE"
        )
        assert not paths and not coverage["failing"]["complete"]


def test_timing_contributions_keep_launch_setup_and_routing_separate():
    path = SimpleNamespace(
        combinational_delay_ns=2.5,
        path_elements=[
            {"kind": "clock_to_q", "delay_ns": 0.5},
            {"kind": "combinational", "instance": "top/alu", "delay_ns": 2.0},
            {"kind": "routing", "resource": "top/net", "increment_ns": 1.0},
            {"kind": "setup", "delay_ns": 0.1},
        ],
    )
    attribution = {
        "steps": [
            {
                "index": 1,
                "name": "top/alu",
                "match": {
                    "matches": [
                        {
                            "instance": "main__SUBMODULE__alu",
                            "function": "alu",
                            "source": {"call_sites": [{"path": "alu.py", "line": 4}]},
                        }
                    ]
                },
            }
        ]
    }
    contributions = SYN.TIMING_PATH_CONTRIBUTIONS(path, attribution)
    assert contributions["functions"][0]["function"] == "alu"
    assert contributions["functions"][0]["delay_ns"] == 2.0
    assert contributions["other_delay_ns"] == 0.5
    assert contributions["launch_clock_to_q_steps_ns"] == 0.5
    assert contributions["routing_steps_ns"] == 1.0
    assert contributions["setup_steps_ns"] == 0.1
    assert (
        contributions["accounting_status"] == "reconciled_to_reported_logic_component"
    )


def test_timing_contributions_preserve_visits_zero_and_ambiguity():
    steps = [{"kind": "logic", "delay_ns": 1.0} for _ in range(4)]
    steps.append({"kind": "routing", "delay_ns": 0.0})
    path = SimpleNamespace(path_elements=steps, combinational_delay_ns=4.0)
    attribution = {
        "steps": [
            {"index": i, "match": {"matches": [{"instance": name} for name in owners]}}
            for i, owners in enumerate((["z"], ["a"], ["z"], ["a", "z"]))
        ]
    }
    data = SYN.TIMING_PATH_CONTRIBUTIONS(path, attribution)
    assert [row["instance"] for row in data["functions"]] == ["z", "a", "z"]
    assert data["routing_steps_ns"] == 0.0 and data["other_delay_ns"] == 1.0
    path.combinational_delay_ns = 2.0
    data = SYN.TIMING_PATH_CONTRIBUTIONS(path, attribution)
    assert data["status"] == "inconsistent" and not data["functions"]


def test_timing_evidence_partial_paths_frequency_and_older_contract():
    frequency_path = SimpleNamespace(
        path_group="clk",
        source_ns_per_clock=12.5,
        frequency_mhz=80.0,
        path_delay_ns=None,
    )
    older_report = SimpleNamespace(path_reports={"clk": frequency_path})
    evidence = SYN.SERIALIZE_TIMING_EVIDENCE(older_report, {"tool": "older"})
    assert evidence["paths"][0]["timing"]["frequency_mhz"] == 80.0
    assert evidence["paths"][0]["timing"]["delay_ns"] is None
    assert evidence["paths"][0]["endpoints"]["launch"] == {
        "kind": "name",
        "name": None,
        "cell": None,
        "net": None,
        "pin": None,
        "port": None,
        "primitive_type": None,
        "aliases": [],
    }
    assert evidence["paths"][0]["evidence_status"]["steps"] == "absent"
    assert evidence["backend"]["input_signature"] is None


def test_timing_evidence_optional_query_failure_and_deterministic_serialization():
    report = SimpleNamespace(
        path_reports={
            "clk": SimpleNamespace(
                path_group="clk",
                path_delay_ns=0.0,
                path_elements=[],
                coverage_status={"steps": "parse_error"},
                netlist_resources={"z", "a", "m"},
            )
        },
        coverage={
            "detailed_paths": {
                "status": "parse_error",
                "count": 0,
                "truncated": False,
            }
        },
        optional_query_error="detailed path query failed",
    )
    first = SYN.SERIALIZE_TIMING_EVIDENCE(report)
    second = SYN.SERIALIZE_TIMING_EVIDENCE(report)
    assert first == second
    assert first["paths"][0]["timing"]["delay_ns"] == 0.0
    assert first["paths"][0]["evidence_status"]["steps"] == "parse_error"
    assert first["paths"][0]["evidence_status"]["coverage"] == {"steps": "parse_error"}
    assert first["coverage"]["detailed_paths"]["status"] == "parse_error"
    assert first["optional_query_error"] == "detailed path query failed"
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


def test_vivado_path_keeps_clocks_mcp_and_labeled_data_breakdown():
    report_text = """\
Slack (VIOLATED) :        -1.994ns  (required time - arrival time)
  Source:                 top/start_reg/Q
                            (rising edge-triggered cell FDRE clocked by clk_100p0  {rise@0.000ns fall@5.000ns period=10.000ns})
  Destination:            top/ram_reg/ENARDEN
                            (rising edge-triggered cell RAMB36E1 clocked by clk_100p0  {rise@0.000ns fall@5.000ns period=10.000ns})
  Path Group:             clk_100p0
  Path Type:              Setup (Max at Slow Process Corner)
  Requirement:            10.000ns  (clk_100p0 rise@10.000ns - clk_100p0 rise@0.000ns)
  Data Path Delay:        11.467ns  (logic 3.892ns (33.941%)  route 7.575ns (66.059%))
  Logic Levels:           2  (CARRY4=1 LUT6=1)
"""
    path = VIVADO.PathReport(report_text)
    assert path.check_type == "setup"
    assert path.launch_clock == path.capture_clock == "clk_100p0"
    assert path.clock_relationship == "same_clock"
    assert path.launch_edge == path.capture_edge == "rise"
    assert path.start_cell_type == "FDRE"
    assert path.end_cell_type == "RAMB36E1"
    assert path.end_pin_name == "ENARDEN"
    assert path.requirement_ns == 10.0
    assert path.ncycles == 1
    assert path.data_path_ns == 11.467
    assert path.logic_delay == 3.892
    assert path.routing_delay_ns == 7.575
    evidence = SYN.SERIALIZE_TIMING_EVIDENCE(
        SimpleNamespace(path_reports={"clk_100p0": path}),
        {"clock_targets": [{"constrained_name": "clk_100p0", "target_mhz": 100.0}]},
    )
    assert evidence["paths"][0]["timing"]["reported_data_delay_ns"] == 11.467
    assert evidence["paths"][0]["components"]["routing_ns"] == 7.575


def test_vivado_wrapped_capture_clock_is_excluded_from_data():
    header = "    Location             Delay type                Incr(ns)  Path(ns)    Netlist Resource(s)"
    column = header.index("Netlist Resource")

    def arc(label, increment, arrival, signal=""):
        return f"{label:<48}{increment:9.3f}{arrival:10.3f} r".ljust(column) + signal

    text = "\n".join(
        [
            "Slack (MET) : 0.980ns  (required time - arrival time)",
            "  Source:                 top/ff/C",
            "  (rising edge-triggered cell FDRE clocked by clk {rise@0.000ns fall@5.000ns period=10.000ns})",
            "  Requirement:            10.000ns",
            "  Data Path Delay:        8.493ns  (logic 1.757ns (20.688%)  route 6.736ns (79.312%))",
            header,
            arc("net (fo=1432, unset)", 0.973, 0.973),
            arc("FDRE (Prop_fdre_C_Q)", 0.478, 1.451, "top/ff/Q"),
            arc("net (fo=15, unplaced)", 6.736, 8.187, "top/data"),
            arc("LUT6 (Prop_lut6_I0_O)", 1.279, 9.466, "top/lut/O"),
            "                         (clock clk rise edge)",
            arc("", 10, 10),
            arc("net (fo=1432, unset)", 0.924, 10.924),
            arc("clock uncertainty", -0.035, 10.889),
            "                         RAMB36E1 (Setup_ramb36e1_CLKARDCLK_ENARDEN)",
            arc("", -0.443, 10.446, "top/ram"),
            "                         arrival time                          -9.466",
        ]
    )
    path = VIVADO.PathReport(text)
    c = SYN.TIMING_PATH_CONTRIBUTIONS(path, None)
    assert c["launch_clock_to_q_steps_ns"] == 0.478
    assert c["routing_steps_ns"] == 6.736 and c["setup_steps_ns"] == 0.443 == path.setup_ns
    assert abs(c["ordered_step_total_ns"] - 1.279) < 1e-6
    assert c["status"] == "available"
    assert [step["phase"] for step in path.path_elements[-4:]] == ["capture"] * 4


def test_timing_publication_modes_save_atomic_json_and_text():
    import io
    from contextlib import redirect_stdout

    paths = [
        SimpleNamespace(
            path_group="clk_100p0",
            scope="failing",
            path_delay_ns=11.0,
            slack_ns=-1.0,
            requirement_ns=10.0,
            start_reg_name="top/start_reg",
            end_reg_name="top/fail_reg",
            start_pin_name="Q",
            end_pin_name="D",
            path_elements=[{"resource": "top/alu", "increment_ns": 10.0}],
            coverage_status={"steps": "complete"},
        ),
        SimpleNamespace(
            path_group="clk_100p0",
            scope="clock_worst",
            path_delay_ns=9.5,
            slack_ns=0.5,
            requirement_ns=10.0,
            start_reg_name="top/start_reg",
            end_reg_name="top/pass_reg",
            start_pin_name="Q",
            end_pin_name="D",
            path_elements=[],
            coverage_status={"steps": "complete"},
        ),
    ]
    report = SimpleNamespace(
        path_reports={"clk_100p0": paths[0]},
        extra_paths=[paths[1]],
        log_path=None,
        cache_hit=False,
        input_signature="1234567890abcdef",
    )
    previous_dir = SYN.SYN_OUTPUT_DIRECTORY
    previous_console = SYN.TIMING_CONSOLE
    try:
        with tempfile.TemporaryDirectory() as directory:
            SYN.SYN_OUTPUT_DIRECTORY = directory
            console = {}
            for mode in ("misses", "all", "off"):
                SYN.TIMING_CONSOLE = mode
                captured = io.StringIO()
                with redirect_stdout(captured):
                    artifacts = SYN.PUBLISH_TIMING_REPORT(
                        report,
                        {
                            "tool": "test_backend",
                            "part": "test-part",
                            "purpose": "sweep_iteration",
                            "clock_targets": [
                                {
                                    "constrained_name": "clk_100p0",
                                    "target_mhz": 100.0,
                                }
                            ],
                        },
                    )
                assert artifacts is not None
                evidence = json.loads((Path(directory) / artifacts["json"]).read_text())
                detail = (Path(directory) / artifacts["text"]).read_text()
                assert evidence["clocks"][0]["target_mhz"] == 100.0
                assert sorted(p["timing"]["slack_ns"] for p in evidence["paths"]) == [
                    -1.0,
                    0.5,
                ]
                assert "arrival     delay  type      name" in detail
                console[mode] = captured.getvalue()
            assert "fail_reg" in console["misses"]
            assert "pass_reg" not in console["misses"]
            assert "pass_reg" in console["all"]
            assert "[timing]" not in console["off"]
            assert report.timing_artifacts == artifacts
    finally:
        SYN.SYN_OUTPUT_DIRECTORY = previous_dir
        SYN.TIMING_CONSOLE = previous_console


def test_console_prints_one_critical_path_per_missed_clock():
    # A late bus reports every bit. The default console names the slowest path of
    # each missed clock and counts the rest; --timing_console all lists them.
    import io
    from contextlib import redirect_stdout
    from unittest.mock import patch

    def path(clock, bit, slack):
        return SimpleNamespace(
            path_group=clock,
            scope="failing",
            slack_ns=slack,
            requirement_ns=10.0,
            start_reg_name="top/a_reg",
            end_reg_name=f"top/{clock}_reg[{bit}]",
            start_pin_name="C",
            end_pin_name="D",
        )

    report = SimpleNamespace(
        path_reports={},
        extra_paths=[path("slow", bit, -1.0 - bit / 100) for bit in range(40)]
        + [path("other", 0, -0.5), path("met", 0, 0.5)],
    )
    context = {
        "purpose": "whole_design",
        "clock_targets": [
            {"constrained_name": name, "target_mhz": 100}
            for name in ("slow", "other", "met")
        ],
    }

    def publish(mode, extra=()):
        with (
            patch.object(SYN, "TIMING_CONSOLE", mode),
            redirect_stdout(io.StringIO()) as printed,
        ):
            files = SYN.PUBLISH_TIMING_REPORT(report, {**context, **dict(extra)})
        return printed.getvalue(), files

    with (
        tempfile.TemporaryDirectory() as directory,
        patch.object(SYN, "SYN_OUTPUT_DIRECTORY", directory),
        patch.object(SYN, "_TIMING_PUBLICATION_ATTEMPTS", {}),
    ):
        text, first = publish("misses")
        assert text.count(" -> ") == 2, text
        assert "slow_reg[39]" in text and "other_reg[0]" in text, text
        assert "39 more late path(s) of slow" in text, text
        assert "clock met: pass" in text and "met_reg" not in text, text
        evidence = json.loads((Path(directory) / first["json"]).read_text())
        assert len(evidence["paths"]) == 42
        # A Vivado endpoint is a cell pin. Its cell name is not a net.
        assert {p["endpoints"]["capture"]["net"] for p in evidence["paths"]} == {None}

        text, _files = publish("all")
        assert text.count(" -> ") == 42 and "more late path" not in text, text

        # An isolated measurement has no design goal, so only `all` prints it.
        isolated = {"measured_instance": "alu", "purpose": "delay_measurement"}
        text, files = publish("misses", isolated)
        assert text == "" and (Path(directory) / files["text"]).exists()
        assert "characterization" in publish("all", isolated)[0]

        # Each name counts its own attempts, so another run's order of finished
        # synthesis jobs can't rename a report.
        assert first["json"].endswith("_whole_design_0001.timing.json")
        assert files["json"].endswith("_delay_measurement_0001.timing.json")
        assert publish("off")[1]["json"].endswith("_whole_design_0003.timing.json")


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
