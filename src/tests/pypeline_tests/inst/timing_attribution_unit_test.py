#!/usr/bin/env python3
"""Source mapping and diagnostic planner callback contracts."""

import copy
import json
import os
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../")
)

import AUTO_PIPELINE
import LOGIC
import SWEEP
import SYN
import VHDL


def _logic(name):
    logic = LOGIC.Logic()
    logic.func_name = name
    return logic


def test_predicted_stage_delays_keep_each_stage_and_worst_stage_api():
    landscape = SimpleNamespace(
        total_units=8,
        weight=[1.0, 2.0, 3.0, 4.0, 1.0, 2.0, 1.0, 1.0],
        units_to_ns=1.0,
        stage_overhead_ns=0.5,
    )
    stage_delays = SWEEP.PREDICTED_STAGE_DELAYS_NS([2, 5], landscape)
    assert stage_delays == [6.5, 7.5, 2.5], stage_delays
    assert SWEEP.PREDICTED_STAGE_NS([2, 5], landscape) == 7.5


def test_measured_path_stage_estimate_requires_complete_ordered_accounting():
    first = "main" + LOGIC.SUBMODULE_MARKER + "first"
    second = "main" + LOGIC.SUBMODULE_MARKER + "second"
    path_evidence = {
        "steps": [
            {"instance": "first/add", "delay_ns": 2.0},
            {"instance": "second/mux", "delay_ns": 3.0},
            {"instance": "second/add", "delay_ns": 4.0},
        ],
        "attribution": {
            "steps": [
                {
                    "index": 0,
                    "match": {"matches": [{"instance": first}]},
                },
                {
                    "index": 1,
                    "match": {"matches": [{"instance": second}]},
                },
                {
                    "index": 2,
                    "match": {"matches": [{"instance": second}]},
                },
            ]
        },
        "contributions": {
            "status": "available",
            "other_delay_ns": 0.0,
            "routing_steps_ns": 0.0,
            "ordered_step_total_ns": 9.0,
            "accounting_status": "reconciled_to_reported_logic_component",
        },
        "components": {"routing_ns": 0.0},
    }
    landscape = SimpleNamespace(
        uses_combinational_stage_budget=True,
        stage_overhead_ns=0.5,
    )
    estimate = SWEEP.MEASURED_PATH_STAGE_DELAYS_NS(
        path_evidence,
        [
            SimpleNamespace(
                kind=SWEEP.PipelinePlacement.INSTANCE_OUTPUT,
                inst_path=first,
            )
        ],
        landscape,
    )
    assert estimate["status"] == "available", estimate
    assert estimate["stage_delays_ns"] == [2.5, 7.5], estimate
    assert estimate["scope"] == "measured_path_only"

    routed = dict(path_evidence, components={"routing_ns": 0.4})
    unavailable = SWEEP.MEASURED_PATH_STAGE_DELAYS_NS(
        routed,
        [
            SimpleNamespace(
                kind=SWEEP.PipelinePlacement.INSTANCE_OUTPUT,
                inst_path=first,
            )
        ],
        landscape,
    )
    assert unavailable["status"] == "unavailable", unavailable
    assert unavailable["reason"] == "routing_delay_not_assigned_to_stages"


def test_path_hierarchy_keeps_source_origins_and_unmatched_suffix():
    with tempfile.TemporaryDirectory() as temp:
        source = os.path.join(temp, "project with spaces", "filter.py")
        os.makedirs(os.path.dirname(source))
        parent = _logic("top")
        child = _logic("filter")
        child.ast_meta = LOGIC.ASTMeta(src_file=source, line=10, col=0, end_col=20)
        parent.submodule_instance_to_source_origins = {
            "child": {
                (source, 40, 4, 40, 31),
                (source, 52, 8, 52, 37),
            }
        }
        parser_state = SimpleNamespace(
            LogicInstLookupTable={
                "main": parent,
                "main" + LOGIC.SUBMODULE_MARKER + "child": child,
            },
            main_mhz={"main": 100},
        )
        path = SimpleNamespace(
            start_reg_name="top_entity/child/start_reg/Q",
            end_reg_name="top_entity/child/end_reg/D",
            netlist_resources=set(),
            path_elements=[{"instance": "top_entity/child/subtract"}],
        )
        with (
            patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda n, _ps: n),
            patch.object(VHDL, "GET_ENTITY_NAME", return_value="top_entity"),
        ):
            attribution = SYN.TIMING_PATH_ATTRIBUTION(path, parser_state, {}, temp)
        launch = attribution["endpoints"]["launch"]["matches"][0]
        assert launch["instance"] == "main" + LOGIC.SUBMODULE_MARKER + "child"
        assert launch["unmatched_suffix"] == "start_reg/Q"
        assert launch["source"]["definition"]["path"] == "project with spaces/filter.py"
        assert launch["source"]["definition"]["line"] == 10
        assert [location["line"] for location in launch["source"]["call_sites"]] == [
            40,
            52,
        ]
        assert attribution["steps"][0]["match"]["status"] == "matched"


def test_generated_main_output_aliases_resolve_only_exact_outputs():
    first = _logic("top")
    first.outputs = ["return_output"]
    first.state_regs = {"cycle": object()}
    second = _logic("top")
    second.outputs = ["return_output"]
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"main_a": first, "main_b": second},
        main_mhz={"main_a": 100, "main_b": 100},
    )
    output_alias = "top_entity_a_return_output_output_reg"
    function_alias = "top_return_output"
    with (
        patch.object(
            VHDL,
            "GET_ENTITY_NAME",
            side_effect=lambda inst, *_args: "top_entity_a"
            if inst == "main_a"
            else "top_entity_b",
        ),
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _logic: name),
    ):
        indexed = SYN.PATH_CELLS_BY_MAIN(
            SimpleNamespace(
                start_reg_name="$auto$ff$1",
                end_reg_name=output_alias,
                netlist_resources=[
                    function_alias,
                    "top_entity_a.cycle",
                    "top_entity_a_unlisted",
                ],
            ),
            parser_state,
            {},
            diagnostic=True,
        )
        legacy = SYN.PATH_CELLS_BY_MAIN(
            SimpleNamespace(
                start_reg_name="top_entity_a.cycle", end_reg_name=output_alias
            ),
            parser_state,
            {},
        )
        assert legacy == {}, "diagnostic aliases must not change sweep ownership"
    assert indexed["main_a"]["end"] == "main_a", indexed
    assert (output_alias, "main_a") in indexed["main_a"]["cells"], indexed
    assert (function_alias, "main_a") not in indexed["main_a"]["cells"], indexed
    assert indexed["main_a"]["state_aliases"] == [
        {"name": "top_entity_a.cycle", "kind": "state_register", "wire": "cycle"}
    ], indexed
    assert "main_b" not in indexed, indexed


def test_graph_advice_uses_verified_state_and_output_aliases():
    marker = LOGIC.SUBMODULE_MARKER
    main = _logic("top")
    main.outputs = ["return_output"]
    main.state_regs = {"cycle": object()}
    main.submodule_instances = {"child": "child"}
    main.wire_driven_by = {
        "child" + marker + "in": "cycle",
        "return_output": "child" + marker + "out",
    }
    child = _logic("child")
    child.inputs = ["in"]
    child.outputs = ["out"]
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"main": main, "main" + marker + "child": child},
        main_mhz={"main": 100},
    )
    path = SimpleNamespace(
        path_group="clk",
        start_reg_name="$auto$ff$start",
        end_reg_name="$auto$ff$end",
        start_aliases=["top_entity.cycle"],
        end_aliases=["top_entity_return_output_output_reg"],
        path_elements=[],
    )
    report = SimpleNamespace(path_reports={"clk": path})
    context = {
        "_parser_state": parser_state,
        "_timing_lookup": {"main": object()},
        "clock_targets": [
            {"main": "main", "constrained_name": "clk", "target_mhz": 100}
        ],
    }
    serialized_path = {
        "clock": "clk",
        "timing": {"check": None, "cycles": None, "slack_ns": -1.0, "delay_ns": 11.0},
    }
    with (
        patch.object(VHDL, "GET_ENTITY_NAME", return_value="top_entity"),
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _logic: name),
        patch.object(SWEEP, "BUILD_SLICE_LANDSCAPE", return_value=None),
    ):
        advice = SWEEP.ANALYZE_TIMING_EVIDENCE(
            SYN.TIMING_REPORT_PATHS(report), context, [serialized_path]
        )
    interval = advice[0]["graph_interval"]
    assert advice[0]["status"] == "no_legal_slice_landscape", advice
    assert interval["status"] == "confirmed_interval", interval
    assert interval["start_node"] == "main" + marker + "@state:cycle", interval


def test_report_reuses_pipeline_and_graph_records_across_bit_lanes():
    marker = LOGIC.SUBMODULE_MARKER
    child = "main" + marker + "child"
    logic = _logic("top")
    logic.submodule_instances = {"child": "child"}
    ps = SimpleNamespace(
        main_mhz={"main": 100},
        LogicInstLookupTable={"main": logic, child: _logic("child")},
    )
    context = {
        "_parser_state": ps,
        "_timing_lookup": {child: object()},
        "clock_targets": [
            {"main": "main", "constrained_name": "clk", "target_mhz": 100}
        ],
    }
    paths = [
        SimpleNamespace(
            path_group="clk",
            start_reg_name=f"top_entity/child/a[{bit}]",
            end_reg_name=f"top_entity/child/b[{bit}]",
            slack_ns=-1,
            path_elements=[],
        )
        for bit in (1, 0)
    ]
    report = SimpleNamespace(path_reports={"clk": paths[0]}, extra_paths=paths[1:])
    with (
        patch.object(VHDL, "GET_ENTITY_NAME", return_value="top_entity"),
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _ps: name),
        patch.object(
            AUTO_PIPELINE, "CAPTURE_CONCRETE_PIPELINE", return_value={}
        ) as capture,
        patch.object(
            SWEEP, "TIMING_GRAPH_INTERVAL", wraps=SWEEP.TIMING_GRAPH_INTERVAL
        ) as interval,
        patch.object(SYN, "TIMING_PATH_ANALYZER", SWEEP.ANALYZE_TIMING_EVIDENCE),
    ):
        doc = SYN.SERIALIZE_TIMING_EVIDENCE(report, context)
    assert doc["analysis_status"] == "complete"
    assert len(doc["paths"]) == 2
    assert capture.call_count == interval.call_count == 1
    assert list(doc["pipeline_boundaries"]) == [child]
    assert len(doc["graph_intervals"]) == 1
    for row in doc["paths"]:
        launch = row["attribution"]["endpoints"]["launch"]["matches"][0]
        assert launch["source"]["pipeline_instance"] == child
        ref = row["advice"]["graph_interval"]["id"]
        assert doc["graph_intervals"][ref]["root_instance"] == child
    # The two bits have equal advice inputs: one record, computed and stored once.
    assert doc["paths"][0]["advice"] is doc["paths"][1]["advice"]
    record = SYN.TIMING_JSON_RECORD(doc)
    assert list(record["cut_advice"]) == ["advice_0000"]
    stored = record["cut_advice"]["advice_0000"]
    assert stored == doc["paths"][0]["advice"]
    for row in record["paths"]:
        assert row["advice"] == {"id": "advice_0000", "status": stored["status"]}


def test_advice_inputs_ignore_bit_names_and_keep_measured_delays():
    def lane(bit, delay):
        pin = f"a[{bit}]"
        net = {"delay_type": f"net (fo={bit + 1})", "resource": pin}
        logic = {"kind": "logic", "resource": pin, "increment_ns": delay}
        match = {"name": pin, "matches": [{"instance": "main", "name": pin}]}
        return SWEEP.TIMING_ADVICE_INPUTS(
            {
                "steps": [{**net, "kind": "net", "increment_ns": 0.2}, logic],
                "attribution": {"steps": [{"index": 1, "match": match}]},
            }
        )

    assert lane(0, 0.5) == lane(1, 0.5)
    assert lane(0, 0.5) != lane(0, 0.7)
    # A reduced step classifies as the whole one did.
    for step in (
        {"delay_type": "net (fo=3)", "increment_ns": 0.2},
        {"kind": "setup", "phase": "capture", "increment_ns": -0.1},
        {"kind": "source", "phase": "launch", "incremental_delay_ns": 0.3},
        {"kind": "clock", "phase": "capture", "delay_ns": 10.0},
        {"delay_type": "LUT6 (Prop_lut6_I0_O)", "resource_kind": "cell", "delay": 0.1},
        "not a step",
    ):
        assert SYN.TIMING_STEP(SYN.TIMING_STEP_INPUTS(step)) == SYN.TIMING_STEP(step)


def test_json_record_writes_repeated_data_once():
    # A late path repeats its endpoint names, and its instance's source record,
    # for every bit of a register; a WireGuard result has thousands of them.
    root, inst = "main", "main____child"
    names = [f"main_entity/child/{kind}_reg[{bit}]" for bit in (0, 1) for kind in "ab"]
    source = {"call_sites": [{"path": "alu.py", "line": 4}], "definition": None}

    def endpoint(name):
        return {"name": name, "cell": name, "pin": "D"}

    def match(name, **extra):
        found = {"instance": inst, "source": {**source, **extra}}
        return {"name": name, "matches": [found], "alias_matches": []}

    paths = [
        {
            "endpoints": {"launch": endpoint(start), "capture": endpoint(end)},
            "backend": {"raw_path": {"start_reg_name": start, "end_reg_name": "other"}},
            "attribution": {
                "endpoints": {
                    "launch": match(start, pipeline_instance=inst),
                    "capture": match(end),
                },
                "steps": [{"index": 0, "name": "lut", "match": match("lut")}],
            },
        }
        for start, end in (names[:2], names[2:])
    ]
    nodes = [f"{root}____a", f"{root}____b", f"{root}____b____@input:x"]
    interval = {
        "root_instance": root,
        "start_node": nodes[0],
        "path_nodes": nodes,
        "path_edges": [(nodes[0], nodes[2]), (nodes[2], nodes[1])],
        "route_branches": [],
        "barriers": {nodes[1]: ["state_register"]},
    }
    evidence = {"paths": paths, "graph_intervals": {"interval_0000": interval}}
    before = copy.deepcopy(evidence)
    record = SYN.TIMING_JSON_RECORD(evidence)
    assert evidence == before  # the text report still reads the full rows
    assert record["instance_sources"] == {inst: {**source, "pipeline_instance": inst}}
    text = json.dumps(record["paths"])
    assert "alu.py" not in text
    assert [text.count(json.dumps(name)) for name in names] == [1] * 4
    assert record["paths"][0]["backend"]["raw_path"] == {"end_reg_name": "other"}
    stored = record["graph_intervals"]["interval_0000"]
    assert stored == {
        "root_instance": root,
        "start_node": "a",
        "path_nodes": ["a", "b", "b____@input:x"],
        "path_edges": [[0, 2], [2, 1]],
        "barriers": {"b": ["state_register"]},
    }


def test_intermediate_wrapper_is_distinct_from_a_step_in_its_core():
    marker = LOGIC.SUBMODULE_MARKER
    wrapper = "main" + marker + "execute"
    core = wrapper + marker + "calculate"
    top = _logic("top")
    top.submodule_instances = {"execute": "wrapper"}
    execute = _logic("wrapper")
    execute.pipeline_io_registers = (False, True)
    execute.submodule_instances = {"calculate": "calculate"}
    execute.sub_inst_to_auto_pipeline_latency = {"calculate": object()}
    state = SimpleNamespace(
        main_mhz={"main": 100},
        LogicInstLookupTable={"main": top, wrapper: execute, core: _logic("calculate")},
    )
    outer = "top_entity/execute/enable"
    inner = "top_entity/execute/calculate/add"
    path = SimpleNamespace(
        path_group="clk",
        start_reg_name="top_entity/fetch/Q",
        end_reg_name="top_entity/memory/EN",
        path_elements=[{"cell": outer, "net": outer + "_n"}],
    )
    report = SimpleNamespace(path_reports={"clk": path})
    context = {
        "_parser_state": state,
        "_timing_lookup": {core: SimpleNamespace(GET_TOTAL_LATENCY=lambda *_: 0)},
    }
    with (
        patch.object(VHDL, "GET_ENTITY_NAME", return_value="top_entity"),
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _ps: name),
    ):
        for inside in (False, True):
            if inside:
                path.path_elements.append({"cell": inner})
            with (
                tempfile.TemporaryDirectory() as tmp,
                patch.object(SYN, "SYN_OUTPUT_DIRECTORY", tmp),
            ):
                artifacts = SYN.PUBLISH_TIMING_REPORT(report, context)
                with open(os.path.join(tmp, artifacts["json"])) as source:
                    evidence = json.load(source)
                with open(os.path.join(tmp, artifacts["text"])) as source:
                    text = source.read()
            [region] = evidence["paths"][0]["attribution"]["pipeline_regions"]
            assert region["pipeline_instance"] == core
            assert region["matched_steps"] == ([0, 1] if inside else [0])
            assert region["core_steps"] == ([1] if inside else [])
            boundary = evidence["pipeline_boundaries"][core]
            assert boundary["internal_cut_positions"] == []
            assert boundary["explicit_wrapper"]["forward_latency_cycles"] == 1
            assert (
                "input Reg=False, core cycles=0, output Reg=True, forward cycles=1"
                in text
            )
            assert ("Wrapper names alone" in text) is (not inside)


def test_graph_advice_falls_back_to_one_auto_pipeline_region():
    marker = LOGIC.SUBMODULE_MARKER
    main = _logic("top")
    main.outputs = ["return_output"]
    main.state_regs = {"cycle": object()}
    main.submodule_instances = {"pipeline": "pipeline"}
    main.sub_inst_to_auto_pipeline_latency = {"pipeline": object()}
    main.wire_driven_by = {
        "pipeline" + marker + "in": "cycle",
        "return_output": "pipeline" + marker + "out",
    }
    pipeline = _logic("pipeline")
    pipeline.inputs = ["in"]
    pipeline.outputs = ["out"]
    pipeline.submodule_instances = {"work": "work"}
    pipeline.wire_driven_by = {
        "work" + marker + "in": "in",
        "out": "work" + marker + "out",
    }
    work = _logic("work")
    work.inputs = ["in"]
    work.outputs = ["out"]
    parser_state = SimpleNamespace(
        LogicInstLookupTable={
            "main": main,
            "main" + marker + "pipeline": pipeline,
            "main" + marker + "pipeline" + marker + "work": work,
        },
        main_mhz={"main": 100},
    )
    path = SimpleNamespace(
        path_group="clk",
        start_reg_name="$auto$ff$start",
        end_reg_name="$auto$ff$end",
        start_aliases=["top_entity.cycle"],
        end_aliases=["top_entity_return_output_output_reg"],
        path_elements=[],
    )
    report = SimpleNamespace(path_reports={"clk": path})
    context = {
        "_parser_state": parser_state,
        "_timing_lookup": {
            "main" + marker + "pipeline": SimpleNamespace(
                _has_input_regs=False, _has_output_regs=False, _slices=[]
            )
        },
        "clock_targets": [
            {"main": "main", "constrained_name": "clk", "target_mhz": 100}
        ],
    }
    placement = SWEEP.PipelinePlacement(
        SWEEP.PipelinePlacement.INSTANCE_OUTPUT,
        "main" + marker + "pipeline" + marker + "work",
        "work",
        0,
        0.5,
    )
    landscape = SimpleNamespace(
        total_units=1,
        candidates=[],
        stage_overhead_ns=0.5,
        budget_units_for_period=lambda _period: 1.0,
    )
    serialized_path = {
        "clock": "clk",
        "timing": {"check": None, "cycles": None, "slack_ns": -1.0, "delay_ns": 11.0},
    }

    def build_landscape(root, *_args):
        return landscape if root == "main" + marker + "pipeline" else None

    with (
        patch.object(VHDL, "GET_ENTITY_NAME", return_value="top_entity"),
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _logic: name),
        patch.object(SWEEP, "BUILD_SLICE_LANDSCAPE", side_effect=build_landscape),
        patch.object(
            SWEEP, "PLAN_PIPELINE_PLACEMENTS", return_value=([0.5], [placement])
        ),
        patch.object(SWEEP, "PREDICTED_STAGE_DELAYS_NS", return_value=[5.5, 5.5]),
        patch.object(AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", return_value=None),
    ):
        advice = SWEEP.ANALYZE_TIMING_EVIDENCE(
            SYN.TIMING_REPORT_PATHS(report), context, [serialized_path]
        )
    assert advice[0]["analysis_scope"] == "automatic_pipeline_region", advice
    assert advice[0]["path_root_instance"] == "main", advice
    assert advice[0]["root_instance"] == "main" + marker + "pipeline", advice
    assert advice[0]["placements"][0]["instance"] == placement.inst_path, advice
    assert advice[0]["prediction_scope"] == (
        "automatic_pipeline_region_planner_estimate_surrounding_logic_unpriced"
    ), advice
    assert advice[0]["measured_path_meets_target"] is None, advice


def test_unconnected_auto_pipeline_wrapper_does_not_offer_a_cut():
    marker = LOGIC.SUBMODULE_MARKER
    producer = "main" + marker + "producer"
    consumer = "main" + marker + "consumer"
    wrapper = "main" + marker + "calculate_wrapper"
    start = "top_entity/producer/input_reg/Q"
    end = "top_entity/consumer/output_reg/D"
    main = _logic("top")
    main.submodule_instances = {
        "producer": "producer",
        "consumer": "consumer",
        "calculate_wrapper": "wrapper",
    }
    main.sub_inst_to_auto_pipeline_latency = {"calculate_wrapper": object()}
    producer_logic = _logic("producer")
    producer_logic.inputs = ["in"]
    producer_logic.outputs = ["out"]
    consumer_logic = _logic("consumer")
    consumer_logic.inputs = ["in"]
    consumer_logic.outputs = ["out"]
    wrapper_logic = _logic("calculate")
    wrapper_logic.inputs = ["in"]
    wrapper_logic.outputs = ["out"]
    parser_state = SimpleNamespace(
        LogicInstLookupTable={
            "main": main,
            producer: producer_logic,
            consumer: consumer_logic,
            wrapper: wrapper_logic,
        }
    )
    path = SimpleNamespace(
        path_group="clk_100",
        tool_clock_name="clk_100",
        check_type="setup",
        ncycles=None,
        slack_ns=-2.0,
        path_delay_ns=12.0,
        start_reg_name=start,
        end_reg_name=end,
        path_elements=None,
    )
    report = SimpleNamespace(path_reports={"clk_100": path})
    context = {
        "_parser_state": parser_state,
        "_timing_lookup": {main: object(), producer: object(), consumer: object()},
        "clock_targets": [
            {"main": "main", "constrained_name": "clk_100", "target_mhz": 100}
        ],
    }
    evidence = [{"clock": "clk_100", "timing": {"check": "setup", "delay_ns": 12.0}}]
    rows = {"main": {"cells": [(start, producer), (end, consumer)]}}
    with patch.object(SYN, "PATH_CELLS_BY_MAIN", return_value=rows):
        advice = SWEEP.ANALYZE_TIMING_EVIDENCE(
            SYN.TIMING_REPORT_PATHS(report), context, evidence
        )[0]
    assert advice["status"] == "graph_interval_unresolved", advice
    assert advice["graph_interval"]["status"] == "no_confirmed_dataflow_route", advice


def test_yosys_primitive_names_skip_main_entity_latency_maps():
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"main": _logic("top")},
        main_mhz={"main": 100},
    )
    path = SimpleNamespace(
        start_reg_name="$auto$ff.cc:266:slice$548",
        end_reg_name="$auto$ff.cc:266:slice$3048",
        netlist_resources={"$auto$logic.cc:44:cell$12", "$_AND_"},
    )
    with patch.object(
        VHDL, "GET_ENTITY_NAME", side_effect=AssertionError("no hierarchy to resolve")
    ):
        assert SYN.PATH_CELLS_BY_MAIN(path, parser_state, {}) == {}


def test_isolated_delay_evidence_keeps_backend_path_without_hierarchy_walk():
    path = SimpleNamespace(
        path_group="clk",
        scope="function",
        start_reg_name="$auto$ff.cc:266:slice$7",
        end_reg_name="$auto$ff.cc:266:slice$9",
        path_delay_ns=2.5,
        path_elements=[{"instance": "$auto$logic.cc:44:cell$12", "delay_ns": 2.5}],
    )
    report = SimpleNamespace(path_reports={"clk": path})
    context = {"tool": "DEVICE_MODELS", "purpose": "path_delay_measurement"}
    with patch.object(
        SYN,
        "TIMING_PATH_ATTRIBUTION",
        side_effect=AssertionError("isolated evidence should not resolve hierarchy"),
    ):
        evidence = SYN.SERIALIZE_TIMING_EVIDENCE(report, context)
    path_evidence = evidence["paths"][0]
    assert path_evidence["attribution"] == {
        "status": "deferred_for_isolated_measurement",
        "reason": "raw_backend_path_preserved",
    }
    assert path_evidence["backend"]["raw_path"]["path_elements"] == path.path_elements


def test_yosys_escaped_hierarchy_resolves_deepest_instance_and_aliases():
    marker = LOGIC.SUBMODULE_MARKER
    main = _logic("top")
    child = _logic("child")
    inner = _logic("inner")
    parser_state = SimpleNamespace(
        LogicInstLookupTable={
            "main": main,
            "main" + marker + "child": child,
            "main" + marker + "child" + marker + "inner": inner,
        },
        main_mhz={"main": 100},
    )
    endpoint = "$flatten\\top_entity.\\child.\\inner.$auto$ff.cc:1:slice$7"
    alias = "top_entity.child.inner.result_reg"
    with (
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _state: name),
        patch.object(VHDL, "GET_ENTITY_NAME", return_value="top_entity"),
        patch.object(
            SYN,
            "INSTANCE_LABEL_POSITION",
            side_effect=AssertionError("escaped hierarchy must use the instance trie"),
        ),
    ):
        indexed = SYN.PATH_CELLS_BY_MAIN(
            SimpleNamespace(
                start_reg_name=endpoint,
                end_reg_name=endpoint,
                netlist_resources=(),
            ),
            parser_state,
            {},
            diagnostic=True,
        )
    expected_inner = "main" + marker + "child" + marker + "inner"
    assert indexed["main"]["cells"] == [(endpoint, expected_inner)]
    path = SimpleNamespace(
        start_reg_name=endpoint,
        end_reg_name=endpoint,
        start_aliases=[alias],
        end_aliases=[alias],
        netlist_resources=set(),
        path_elements=[{"instance": endpoint}],
    )
    with (
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda n, _ps: n),
        patch.object(VHDL, "GET_ENTITY_NAME", return_value="top_entity"),
    ):
        attribution = SYN.TIMING_PATH_ATTRIBUTION(path, parser_state, {}, os.getcwd())
    matches = attribution["endpoints"]["launch"]["matches"]
    assert (
        matches[0]["instance"] == "main" + marker + "child" + marker + "inner"
    ), matches
    assert attribution["endpoints"]["launch"]["alias_matches"][0]["status"] == "matched"
    assert attribution["steps"][0]["match"]["status"] == "matched"
    alias_match = attribution["endpoints"]["launch"]["alias_matches"][0]["matches"][0]
    assert alias_match["instance"] == expected_inner
    assert alias_match["unmatched_suffix"] == "result_reg"


def test_measured_main_uses_emitted_flattened_prefix_without_rehashing():
    marker = LOGIC.SUBMODULE_MARKER
    main = _logic("top")
    child = _logic("child")
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"main": main, "main" + marker + "child": child},
        main_mhz={"main": 100},
    )
    endpoint = "$flatten\\top_0clk_1c2d3e4f.\\child.$auto$ff.cc:1:slice$7"
    path = SimpleNamespace(
        start_reg_name=endpoint,
        end_reg_name=endpoint,
        start_aliases=[],
        end_aliases=[],
        netlist_resources=(),
        path_elements=[{"instance": endpoint}],
    )
    with (
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _state: name),
        patch.object(
            VHDL,
            "GET_ENTITY_NAME",
            side_effect=AssertionError(
                "the emitted entity prefix is already in the path"
            ),
        ),
    ):
        attribution = SYN.TIMING_PATH_ATTRIBUTION(
            path,
            parser_state,
            {},
            os.getcwd(),
            main_instance_hint="main",
        )
    matches = attribution["endpoints"]["launch"]["matches"]
    assert matches[0]["instance"] == "main" + marker + "child", matches
    assert attribution["steps"][0]["match"]["status"] == "matched"


def test_single_clock_report_uses_its_main_for_flattened_hierarchy():
    marker = LOGIC.SUBMODULE_MARKER
    main = _logic("top")
    child = _logic("child")
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"main": main, "main" + marker + "child": child},
        main_mhz={"main": 100},
    )
    endpoint = "$flatten\\top_0clk_1c2d3e4f.\\child.$auto$ff.cc:1:slice$7"
    path = SimpleNamespace(
        path_group="clk",
        scope="whole_design",
        start_reg_name=endpoint,
        end_reg_name=endpoint,
        start_aliases=[],
        end_aliases=[],
        netlist_resources=(),
        path_elements=[{"instance": endpoint}],
    )
    report = SimpleNamespace(path_reports={"clk": path})
    context = {
        "tool": "DEVICE_MODELS",
        "purpose": "sweep_iteration",
        "_parser_state": parser_state,
        "_timing_lookup": {"main": object()},
        "clock_targets": [
            {"main": "main", "constrained_name": "clk_100", "target_mhz": 100}
        ],
    }
    with (
        patch.object(VHDL, "WIRE_TO_VHDL_NAME", side_effect=lambda name, _state: name),
        patch.object(
            VHDL,
            "GET_ENTITY_NAME",
            side_effect=AssertionError("single-clock entity is present in the path"),
        ),
    ):
        evidence = SYN.SERIALIZE_TIMING_EVIDENCE(report, context)
    matches = evidence["paths"][0]["attribution"]["endpoints"]["launch"]["matches"]
    assert matches[0]["instance"] == "main" + marker + "child", matches


def test_main_hint_does_not_claim_a_longer_function_name():
    # The clock's only MAIN is `top`; the path is in `top_tx`, on another clock.
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"top": _logic("top"), "top_tx": _logic("top_tx")},
        main_mhz={"top": 100, "top_tx": 50},
    )
    endpoint = "$flatten\\top_tx_0clk_1c2d3e4f.\\r_reg"
    path = SimpleNamespace(start_reg_name=endpoint, end_reg_name=endpoint)
    with patch.object(
        VHDL,
        "GET_ENTITY_NAME",
        side_effect=lambda inst, *_args: inst + "_0CLK_1c2d3e4f",
    ):
        by_main = SYN.PATH_CELLS_BY_MAIN(
            path, parser_state, {}, main_instance_hint="top", diagnostic=True
        )
    assert list(by_main) == ["top_tx"], by_main


def test_pipeline_boundary_snapshot_uses_existing_stage_and_register_lifetimes():
    logic = _logic("pipelined")
    logic.state_regs = {"state": object()}
    logic.feedback_vars = {"hold": object()}
    params = SimpleNamespace(
        _has_input_regs=True,
        _slices=[0.5],
        _exact_bit_boundaries={"return_output": [8, 16]},
        _has_output_regs=True,
        params_are_fixed=True,
        GET_TOTAL_LATENCY=lambda *_args: 3,
    )
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"main": logic},
        func_fixed_latency={"pipelined": 2},
    )
    lookup = {"main": params}
    with (
        patch.object(
            AUTO_PIPELINE,
            "CAPTURE_CONCRETE_PIPELINE",
            return_value={"": {"func": "pipelined", "slices": [0.5]}},
        ),
        patch.object(
            AUTO_PIPELINE,
            "GET_PIPELINE_MAP",
            return_value=SimpleNamespace(num_stages=3),
        ),
        patch.object(
            AUTO_PIPELINE,
            "PiplineHDLParams",
            return_value=SimpleNamespace(
                wire_to_reg_stage_start_end={"input": [0, 1], "alias": [None, None]}
            ),
        ),
    ):
        evidence = SYN.TIMING_PIPELINE_BOUNDARIES("main", parser_state, lookup)
    assert evidence["total_latency_cycles"] == 3
    assert evidence["input_registers"] and evidence["output_registers"]
    assert evidence["internal_cut_positions"] == [0.5]
    assert evidence["fixed_function_latency"] == 2
    assert evidence["explicit_state_registers"] == ["state"]
    assert evidence["feedback_variables"] == ["hold"]
    assert evidence["wire_register_lifetimes"] == [
        {"wire": "input", "start_stage": 0, "end_stage": 1}
    ]
    assert evidence["pipeline_map_status"] == "available"


def test_graph_interval_keeps_reconvergent_routes():
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.outputs = ["return"]
    root.submodule_instances = {
        "launch": "launch_func",
        "left": "left_func",
        "right": "right_func",
        "join": "join_func",
    }
    root.wire_driven_by = {
        "left" + marker + "in": "launch" + marker + "out",
        "right" + marker + "in": "launch" + marker + "out",
        "join" + marker + "left_in": "left" + marker + "out",
        "join" + marker + "right_in": "right" + marker + "out",
        "return": "join" + marker + "out",
    }
    children = {}
    for local, func in root.submodule_instances.items():
        child = _logic(func)
        child.inputs = [
            port
            for target, port in (
                ("left", "in"),
                ("right", "in"),
                ("join", "left_in"),
                ("join", "right_in"),
            )
            if target == local
        ]
        child.outputs = ["out"]
        children["main" + marker + local] = child
    children["main"] = root
    parser_state = SimpleNamespace(LogicInstLookupTable=children)
    interval = SWEEP.TIMING_GRAPH_INTERVAL(
        "main", "main" + marker + "launch", "main" + marker + "join", parser_state
    )
    assert interval["status"] == "confirmed_interval", interval
    assert interval["reconvergent"] is True, interval
    assert interval["instances"] == [
        "main" + marker + "left",
        "main" + marker + "right",
    ]
    assert len(interval["route_branches"]) == 1, interval["route_branches"]
    placements = [
        SimpleNamespace(inst_path="main" + marker + "left"),
        SimpleNamespace(inst_path="main" + marker + "right"),
    ]
    assert SWEEP.TIMING_GRAPH_CUTS_INTERVAL(interval, placements, parser_state)
    left = "main" + marker + "left"
    right = "main" + marker + "right"
    assert SWEEP.TIMING_GRAPH_MINIMUM_CUTSET(interval, {left, right}) == [left, right]
    assert SWEEP.TIMING_GRAPH_MINIMUM_CUTSET(interval, {left}) is None
    assert not SWEEP.TIMING_GRAPH_CUTS_INTERVAL(interval, placements[:1], parser_state)


def test_graph_arrivals_and_ranked_cut_cover_parallel_routes():
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.inputs = ["source"]
    root.outputs = ["return"]
    root.submodule_instances = {
        "launch": "launch",
        "left": "left",
        "right": "right",
        "join": "join",
    }
    root.wire_driven_by = {
        "launch" + marker + "in": "source",
        "left" + marker + "in": "launch" + marker + "out",
        "right" + marker + "in": "launch" + marker + "out",
        "join" + marker + "left_in": "left" + marker + "out",
        "join" + marker + "right_in": "right" + marker + "out",
        "return": "join" + marker + "out",
    }
    children = {"main": root}
    for local, inputs, delay in (
        ("launch", ["in"], 0.3),
        ("left", ["in"], 6.0),
        ("right", ["in"], 2.0),
        ("join", ["left_in", "right_in"], 1.0),
    ):
        child = _logic(local)
        child.inputs = inputs
        child.outputs = ["out"]
        child.delay_components = {"combinational_delay_ns": delay}
        children["main" + marker + local] = child
    parser_state = SimpleNamespace(LogicInstLookupTable=children)
    interval = SWEEP.TIMING_GRAPH_INTERVAL("main", "main", "main", parser_state)
    arrivals = SWEEP.TIMING_GRAPH_ARRIVAL_ESTIMATE(interval, parser_state)
    assert arrivals["status"] == "available", arrivals
    assert arrivals["total_combinational_delay_ns"] == 7.3, arrivals
    assert "main" + marker + "left" in arrivals["critical_route"], arrivals
    assert "main" + marker + "right" not in arrivals["critical_route"], arrivals
    assert arrivals["critical_route"][0] == "main" + marker + "@input", arrivals
    assert (
        arrivals["critical_route"][-1] == "main" + marker + "@output:return"
    ), arrivals

    cutset = SWEEP.TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET(
        interval,
        {
            "main" + marker + "left",
            "main" + marker + "right",
            "main" + marker + "join",
        },
        arrivals,
        stage_overhead_ns=0.5,
    )
    assert cutset["cut_instances"] == [
        "main" + marker + "left",
        "main" + marker + "right",
    ], cutset
    assert cutset["added_cycles"] == 1, cutset
    assert cutset["stage_delays_ns"] == [6.8, 1.5], cutset
    assert cutset["worst_stage_ns"] == 6.8, cutset
    evaluated = SWEEP.TIMING_GRAPH_PLACEMENT_STAGE_ESTIMATE(
        interval,
        cutset["cut_instances"],
        arrivals,
        stage_overhead_ns=0.5,
    )
    assert evaluated["added_cycles"] == 1, evaluated
    assert evaluated["stage_delays_ns"] == [6.8, 1.5], evaluated
    assert evaluated["alignment_required"] is False, evaluated
    ranked = SWEEP.TIMING_GRAPH_RANK_PLACEMENT_SETS(
        interval,
        [
            {
                "kind": "planner_output_placements",
                "instances": ["main" + marker + "join"],
            },
            {
                "kind": "best_single_stage_cutset",
                "instances": cutset["cut_instances"],
            },
        ],
        arrivals,
        stage_overhead_ns=0.5,
    )
    assert [candidate["candidate_kind"] for candidate in ranked] == [
        "best_single_stage_cutset",
        "planner_output_placements",
    ], ranked
    assert [candidate["worst_stage_ns"] for candidate in ranked] == [6.8, 7.8], ranked

    misaligned = SWEEP.TIMING_GRAPH_PLACEMENT_STAGE_ESTIMATE(
        interval,
        {"main" + marker + "left", "main" + marker + "join"},
        arrivals,
        stage_overhead_ns=0.5,
    )
    assert misaligned["added_cycles"] == 2, misaligned
    assert misaligned["alignment_required"] is True, misaligned

    children["main" + marker + "right"].delay_components = None
    unknown = SWEEP.TIMING_GRAPH_ARRIVAL_ESTIMATE(interval, parser_state)
    assert unknown["status"] == "unavailable", unknown
    assert unknown["reason"] == "unpriced_parallel_route", unknown
    assert "main" + marker + "right" in unknown["unpriced_instances"], unknown
    assert (
        SWEEP.TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET(
            interval,
            {"main" + marker + "left", "main" + marker + "right"},
            unknown,
        )
        is None
    )
    partial_path = {
        "steps": [{"kind": "logic", "increment_ns": 2.0}],
        "attribution": {
            "steps": [
                {
                    "index": 0,
                    "match": {"matches": [{"instance": "main" + marker + "right"}]},
                }
            ]
        },
        "contributions": {
            "status": "available",
            "other_delay_ns": 0.0,
            "routing_steps_ns": 0.0,
            "ordered_step_total_ns": 7.0,
            "accounting_status": "ordered_step_total_only",
        },
        "components": {"routing_ns": 0.0},
    }
    partial = SWEEP.TIMING_GRAPH_ARRIVAL_ESTIMATE(interval, parser_state, partial_path)
    assert partial["status"] == "unavailable", partial
    assert "main" + marker + "right" in partial["unpriced_instances"], partial


def test_ranked_cut_of_a_wide_bus_does_not_try_every_combination():
    # 200 parallel bit lanes with three legal cuts each have 3**200 cut surfaces.
    # Only the last lane is critical, so no other lane's choice can be ruled out
    # by the worst stage alone.
    lanes = 200
    edges = []
    delays = {"start": 0.0, "end": 0.0}
    arrivals = {"start": 0.0}
    for lane in range(lanes):
        previous = "start"
        for step, delay in enumerate(
            (4.0, 1.0, 4.0) if lane == lanes - 1 else (2.0, 1.0, 1.0)
        ):
            node = f"lane{lane:03d}_{step}"
            edges.append((previous, node))
            delays[node] = delay
            arrivals[node] = arrivals[previous] + delay
            previous = node
        edges.append((previous, "end"))
    arrivals["end"] = 9.0
    interval = {
        "status": "confirmed_interval",
        "start_node": "start",
        "end_node": "end",
        "path_nodes": sorted(delays),
        "path_edges": edges,
    }
    cutset = SWEEP.TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET(
        interval,
        set(delays) - {"start", "end"},
        {
            "status": "available",
            "latest_arrivals_ns": arrivals,
            "node_delays_ns": delays,
        },
        stage_overhead_ns=0.5,
    )
    assert cutset["worst_stage_ns"] == 5.5, cutset
    assert cutset["registered_output_count"] == lanes, cutset


def test_unresolved_interval_keeps_only_what_stopped_its_trace():
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.inputs = ["source"]
    root.outputs = ["return"]
    children = {"main": root}
    # first -> blocked -> last, beside an unrelated register and open input.
    for local, driver in (
        ("first", "source"),
        ("blocked", "first" + marker + "out"),
        ("last", "blocked" + marker + "out"),
        ("unrelated", None),
    ):
        child = _logic(local)
        child.inputs = ["in"]
        child.outputs = ["out"]
        children["main" + marker + local] = child
        root.submodule_instances[local] = local
        if driver is not None:
            root.wire_driven_by[local + marker + "in"] = driver
    root.wire_driven_by["return"] = "last" + marker + "out"
    children["main" + marker + "blocked"].state_regs = {"saved": object()}
    children["main" + marker + "unrelated"].state_regs = {"saved": object()}
    interval = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "first",
        "main" + marker + "last",
        SimpleNamespace(LogicInstLookupTable=children),
    )
    assert interval["status"] == "no_confirmed_dataflow_route", interval
    assert set(interval["barriers"]) == {"main" + marker + "blocked"}, interval
    assert interval["unresolved_connections"] == [], interval


def test_ranked_graph_cut_splits_serial_function_chain():
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("chain")
    root.inputs = ["source"]
    root.outputs = ["return"]
    root.submodule_instances = {"subtract": "subtract", "add": "add"}
    root.wire_driven_by = {
        "subtract" + marker + "in": "source",
        "add" + marker + "in": "subtract" + marker + "out",
        "return": "add" + marker + "out",
    }
    subtract = _logic("subtract")
    subtract.inputs = ["in"]
    subtract.outputs = ["out"]
    subtract.delay_components = {"combinational_delay_ns": 6.0}
    add = _logic("add")
    add.inputs = ["in"]
    add.outputs = ["out"]
    add.delay_components = {"combinational_delay_ns": 4.0}
    parser_state = SimpleNamespace(
        LogicInstLookupTable={
            "main": root,
            "main" + marker + "subtract": subtract,
            "main" + marker + "add": add,
        }
    )
    interval = SWEEP.TIMING_GRAPH_INTERVAL("main", "main", "main", parser_state)
    arrivals = SWEEP.TIMING_GRAPH_ARRIVAL_ESTIMATE(interval, parser_state)
    cutset = SWEEP.TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET(
        interval,
        {"main" + marker + "subtract", "main" + marker + "add"},
        arrivals,
        stage_overhead_ns=0.5,
    )
    assert cutset["cut_instances"] == ["main" + marker + "subtract"], cutset
    assert cutset["stage_delays_ns"] == [6.5, 4.5], cutset
    assert cutset["worst_stage_ns"] == 6.5, cutset
    multi_stage = SWEEP.TIMING_GRAPH_PLACEMENT_STAGE_ESTIMATE(
        interval,
        {"main" + marker + "subtract", "main" + marker + "add"},
        arrivals,
        stage_overhead_ns=0.5,
    )
    assert multi_stage["added_cycles"] == 2, multi_stage
    assert multi_stage["stage_delays_ns"] == [6.5, 4.5], multi_stage
    assert multi_stage["alignment_required"] is False, multi_stage
    ranked = SWEEP.TIMING_GRAPH_RANK_PLACEMENT_SETS(
        interval,
        [
            {"kind": "one_cycle_misses_goal", "instances": ["main" + marker + "add"]},
            {
                "kind": "two_cycles_meet_goal",
                "instances": [
                    "main" + marker + "subtract",
                    "main" + marker + "add",
                ],
            },
        ],
        arrivals,
        stage_overhead_ns=0.5,
        target_period_ns=7.0,
    )
    assert [candidate["candidate_kind"] for candidate in ranked] == [
        "two_cycles_meet_goal",
        "one_cycle_misses_goal",
    ], ranked
    assert ranked[0]["added_cycles"] == 2, ranked
    assert ranked[0]["meets_target"] is True, ranked
    assert ranked[1]["added_cycles"] == 1, ranked
    assert ranked[1]["meets_target"] is False, ranked
    no_candidate_meets = SWEEP.TIMING_GRAPH_RANK_PLACEMENT_SETS(
        interval,
        [
            {"kind": "one_cycle_misses_goal", "instances": ["main" + marker + "add"]},
            {
                "kind": "two_cycles_miss_goal",
                "instances": [
                    "main" + marker + "subtract",
                    "main" + marker + "add",
                ],
            },
        ],
        arrivals,
        stage_overhead_ns=0.5,
        target_period_ns=6.0,
    )
    assert [candidate["candidate_kind"] for candidate in no_candidate_meets] == [
        "one_cycle_misses_goal",
        "two_cycles_miss_goal",
    ], no_candidate_meets
    assert all(candidate["meets_target"] is False for candidate in no_candidate_meets)


def test_nested_graph_tracks_operation_routes_and_output_cuts():
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.inputs = ["source"]
    root.outputs = ["return"]
    root.submodule_instances = {"outer": "outer"}
    root.wire_driven_by = {
        "outer" + marker + "in": "source",
        "return": "outer" + marker + "out",
    }

    outer = _logic("outer")
    outer.inputs = ["in"]
    outer.outputs = ["out"]
    outer.submodule_instances = {
        "first": "first",
        "middle": "middle",
        "last": "last",
    }
    outer.wire_driven_by = {
        "first" + marker + "in": "in",
        "middle" + marker + "in": "first" + marker + "out",
        "last" + marker + "in": "middle" + marker + "out",
        "out": "last" + marker + "out",
    }

    logic_by_instance = {"main": root, "main" + marker + "outer": outer}
    for local in ("first", "middle", "last"):
        child = _logic(local)
        child.inputs = ["in"]
        child.outputs = ["out"]
        logic_by_instance["main" + marker + "outer" + marker + local] = child
    parser_state = SimpleNamespace(LogicInstLookupTable=logic_by_instance)
    first = "main" + marker + "outer" + marker + "first"
    middle = "main" + marker + "outer" + marker + "middle"
    last = "main" + marker + "outer" + marker + "last"

    interval = SWEEP.TIMING_GRAPH_INTERVAL("main", first, last, parser_state)
    assert interval["status"] == "confirmed_interval", interval
    assert middle in interval["instances"], interval
    assert interval["dependency_model"].startswith("recursive_hierarchy_"), interval
    placement = SimpleNamespace(kind="instance_output", inst_path=middle)
    assert SWEEP.TIMING_GRAPH_CUTS_INTERVAL(interval, [placement], parser_state)
    bit_placement = SimpleNamespace(
        kind=SWEEP.PipelinePlacement.BIT_INTERNAL, inst_path=middle
    )
    assert not SWEEP.TIMING_GRAPH_CUTS_INTERVAL(interval, [bit_placement], parser_state)

    logic_by_instance[middle].state_regs = {"saved": object()}
    blocked = SWEEP.TIMING_GRAPH_INTERVAL("main", first, last, parser_state)
    assert blocked["status"] == "no_confirmed_dataflow_route", blocked
    assert blocked["barriers"][middle] == ["state_registers"]


def test_graph_tracks_control_ports_and_stops_at_memory_and_fixed_boundaries():
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.inputs = ["data", "valid", "ready", "enable", "select"]
    root.outputs = ["return"]
    root.submodule_instances = {"gate": "gate"}
    root.wire_driven_by = {"gate" + marker + port: port for port in root.inputs}
    root.wire_driven_by["return"] = "gate" + marker + "out"
    gate = _logic("gate")
    gate.inputs = list(root.inputs)
    gate.outputs = ["out"]
    parser_state = SimpleNamespace(
        LogicInstLookupTable={"main": root, "main" + marker + "gate": gate}
    )
    interval = SWEEP.TIMING_GRAPH_INTERVAL(
        "main", "main", "main" + marker + "gate", parser_state
    )
    assert interval["status"] == "confirmed_interval", interval
    assert {item["port"] for item in interval["input_connections"]} == {
        "data",
        "valid",
        "ready",
        "enable",
        "select",
    }

    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.submodule_instances = {
        "launch": "launch",
        "blocked": "blocked",
        "capture": "capture",
    }
    root.wire_driven_by = {
        "blocked" + marker + "in": "launch" + marker + "out",
        "capture" + marker + "in": "blocked" + marker + "out",
    }
    launch = _logic("launch")
    launch.outputs = ["out"]
    blocked = _logic("blocked")
    blocked.inputs = ["in"]
    blocked.outputs = ["out"]
    capture = _logic("capture")
    capture.inputs = ["in"]
    lookup = {
        "main": root,
        "main" + marker + "launch": launch,
        "main" + marker + "blocked": blocked,
        "main" + marker + "capture": capture,
    }
    parser_state = SimpleNamespace(
        LogicInstLookupTable=lookup,
        func_fixed_latency={"blocked": 2},
    )
    fixed = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "launch",
        "main" + marker + "capture",
        parser_state,
    )
    assert fixed["status"] == "no_confirmed_dataflow_route", fixed
    assert fixed["barriers"]["main" + marker + "blocked"] == ["fixed_latency"]

    parser_state.func_fixed_latency = {}
    root.sub_inst_to_auto_pipeline_latency = {"blocked": object()}
    automatic = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "launch",
        "main" + marker + "capture",
        parser_state,
    )
    assert automatic["status"] == "no_confirmed_dataflow_route", automatic
    assert automatic["barriers"]["main" + marker + "blocked"] == [
        "automatic_latency_boundary"
    ]

    root.sub_inst_to_auto_pipeline_latency = {}
    blocked.is_clock_crossing = True
    crossing = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "launch",
        "main" + marker + "capture",
        parser_state,
    )
    assert crossing["status"] == "no_confirmed_dataflow_route", crossing
    assert crossing["barriers"]["main" + marker + "blocked"] == ["clock_crossing"]

    blocked.is_clock_crossing = False
    blocked.ast_meta = SimpleNamespace(src_file="mem.h")
    memory = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "launch",
        "main" + marker + "capture",
        parser_state,
    )
    assert memory["status"] == "no_confirmed_dataflow_route", memory
    assert memory["barriers"]["main" + marker + "blocked"] == ["memory"]

    blocked.ast_meta = None
    blocked.vhdl_module_text = "opaque module"
    opaque = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "launch",
        "main" + marker + "capture",
        parser_state,
    )
    assert opaque["status"] == "no_confirmed_dataflow_route", opaque
    assert opaque["barriers"]["main" + marker + "blocked"] == ["opaque_hdl_boundary"]


def test_graph_uses_concrete_auto_pipeline_boundaries():
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.submodule_instances = {
        "launch": "launch",
        "pipeline": "pipeline",
        "capture": "capture",
    }
    root.sub_inst_to_auto_pipeline_latency = {"pipeline": object()}
    root.wire_driven_by = {
        "pipeline" + marker + "in": "launch" + marker + "out",
        "capture" + marker + "in": "pipeline" + marker + "out",
    }
    launch = _logic("launch")
    launch.outputs = ["out"]
    pipeline = _logic("pipeline")
    pipeline.inputs = ["in"]
    pipeline.outputs = ["out"]
    capture = _logic("capture")
    capture.inputs = ["in"]
    parser_state = SimpleNamespace(
        LogicInstLookupTable={
            "main": root,
            "main" + marker + "launch": launch,
            "main" + marker + "pipeline": pipeline,
            "main" + marker + "capture": capture,
        }
    )
    params = SimpleNamespace(_has_input_regs=False, _has_output_regs=False, _slices=[])
    lookup = {"main" + marker + "pipeline": params}
    graph = SWEEP.TIMING_DEPENDENCY_GRAPH("main", parser_state, lookup)
    interval = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "launch",
        "main" + marker + "capture",
        parser_state,
        graph=graph,
    )
    assert interval["status"] == "confirmed_interval", interval
    assert "main" + marker + "pipeline" not in graph["barriers"], graph

    params._slices = [0.5]
    graph = SWEEP.TIMING_DEPENDENCY_GRAPH("main", parser_state, lookup)
    interval = SWEEP.TIMING_GRAPH_INTERVAL(
        "main",
        "main" + marker + "launch",
        "main" + marker + "capture",
        parser_state,
        graph=graph,
    )
    assert interval["status"] == "no_confirmed_dataflow_route", interval
    assert graph["barriers"]["main" + marker + "pipeline"] == [
        "automatic_latency_boundary"
    ], graph

    root.sub_inst_to_auto_pipeline_latency.clear()
    for boundary in (
        {"_has_output_regs": True},
        {"_has_input_regs": True},
        {"_slices": [0.5]},
        {"_exact_bit_boundaries": (8,)},
    ):
        lookup["main" + marker + "pipeline"] = SimpleNamespace(**boundary)
        interval = SWEEP.TIMING_GRAPH_INTERVAL(
            "main",
            "main" + marker + "launch",
            "main" + marker + "capture",
            parser_state,
            timing_lookup=lookup,
        )
        assert interval["status"] == "no_confirmed_dataflow_route", boundary
        assert interval["barriers"]["main" + marker + "pipeline"] == [
            "pipeline_registers"
        ]


def _state_mux_parser(connected_saved_value=True, downstream_state_mux=False):
    marker = LOGIC.SUBMODULE_MARKER
    root = _logic("top")
    root.inputs = ["sel", "sample"]
    root.outputs = ["return"]
    root.state_regs = {"saved": "uint8_t"}
    root.submodule_instances = {
        "producer": "producer",
        "mux": "MUX_uint8_t",
        "sink": "sink",
    }
    root.wire_driven_by = {
        "producer" + marker + "in": "sample",
        "saved": "mux" + marker + "out",
        "mux" + marker + "cond": "sel",
        "mux" + marker + "iftrue": "producer" + marker + "out",
        "sink" + marker + "enable": "mux" + marker + "out",
        "return": "sink" + marker + "out",
    }
    if connected_saved_value:
        root.wire_driven_by["mux" + marker + "iffalse"] = "saved"
    if downstream_state_mux:
        root.inputs.append("state_select")
        root.submodule_instances["state_update"] = "MUX_uint8_t"
        root.wire_driven_by["saved"] = "state_update" + marker + "out"
        root.wire_driven_by["state_update" + marker + "cond"] = "state_select"
        root.wire_driven_by["state_update" + marker + "iftrue"] = "mux" + marker + "out"
        root.wire_driven_by["state_update" + marker + "iffalse"] = "saved"

    producer = _logic("producer")
    producer.inputs = ["in"]
    producer.outputs = ["out"]
    mux = _logic("MUX_uint8_t")
    mux.inputs = ["cond", "iftrue", "iffalse"]
    mux.outputs = ["out"]
    sink = _logic("sink")
    sink.inputs = ["enable"]
    sink.outputs = ["out"]
    lookup = {
        "main": root,
        "main" + marker + "producer": producer,
        "main" + marker + "mux": mux,
        "main" + marker + "sink": sink,
    }
    if downstream_state_mux:
        state_update = _logic("MUX_uint8_t")
        state_update.inputs = ["cond", "iftrue", "iffalse"]
        state_update.outputs = ["out"]
        lookup["main" + marker + "state_update"] = state_update
    return (
        SimpleNamespace(LogicInstLookupTable=lookup),
        "main" + marker + "producer",
        "main" + marker + "mux",
        "main" + marker + "sink",
    )


def test_live_result_mux_requires_separately_traced_state_driver():
    parser_state, producer, mux, sink = _state_mux_parser()
    interval = SWEEP.TIMING_GRAPH_INTERVAL("main", producer, sink, parser_state)
    assert interval["status"] == "confirmed_interval", interval
    mux_inputs = {
        connection["port"]: connection
        for connection in interval["input_connections"]
        if connection["instance"] == mux
    }
    assert mux_inputs["iftrue"]["driver_reaches_start"] is True, mux_inputs
    assert mux_inputs["iffalse"]["state_sources"] == [
        "main" + LOGIC.SUBMODULE_MARKER + "@state:saved"
    ], mux_inputs
    with patch.object(
        SYN,
        "TIMING_INSTANCE_SOURCE_LOCATIONS",
        return_value={"definition": {"path": "mux.py", "line": 7}},
    ):
        candidates = SWEEP.TIMING_GRAPH_BYPASS_CANDIDATES(interval, parser_state)
    assert len(candidates) == 1, candidates
    assert candidates[0]["status"] == "possible_live_result_bypass"
    assert candidates[0]["entered_by"] == "live value"
    assert candidates[0]["selector"]["port"] == "cond"
    assert candidates[0]["live_result"]["port"] == "iftrue"
    assert candidates[0]["state_derived_value"]["port"] == "iffalse"
    assert candidates[0]["designer_review_required"] is True

    unresolved_state, unresolved_producer, _mux, unresolved_sink = _state_mux_parser(
        connected_saved_value=False
    )
    unresolved_interval = SWEEP.TIMING_GRAPH_INTERVAL(
        "main", unresolved_producer, unresolved_sink, unresolved_state
    )
    assert not SWEEP.TIMING_GRAPH_BYPASS_CANDIDATES(
        unresolved_interval, unresolved_state
    )


def test_mux_select_path_needs_measured_mux_name_and_preserves_state_alternative():
    parser_state, producer, mux, sink = _state_mux_parser()
    marker = LOGIC.SUBMODULE_MARKER
    root = parser_state.LogicInstLookupTable["main"]
    root.wire_driven_by[mux[len("main" + marker) :] + marker + "cond"] = (
        "producer" + marker + "out"
    )
    root.wire_driven_by[mux[len("main" + marker) :] + marker + "iftrue"] = "sample"
    interval = SWEEP.TIMING_GRAPH_INTERVAL("main", producer, sink, parser_state)
    mux_inputs = {
        connection["port"]: connection
        for connection in interval["input_connections"]
        if connection["instance"] == mux
    }
    assert mux_inputs["cond"]["port_on_measured_route"] is True, mux_inputs
    assert mux_inputs["iftrue"]["driver_reaches_start"] is False, mux_inputs
    with patch.object(
        SYN,
        "TIMING_INSTANCE_SOURCE_LOCATIONS",
        return_value={"definition": {"path": "mux.py", "line": 9}},
    ):
        assert not SWEEP.TIMING_GRAPH_BYPASS_CANDIDATES(
            interval, parser_state, measured_mux_instances=()
        )
        [candidate] = SWEEP.TIMING_GRAPH_BYPASS_CANDIDATES(
            interval, parser_state, measured_mux_instances={mux}
        )
    assert candidate["entered_by"] == "select", candidate
    assert candidate["state_derived_value"]["port"] == "iffalse", candidate
    assert candidate["live_result"]["port"] == "iftrue", candidate


def test_mux_can_feed_a_register_through_another_mux():
    parser_state, producer, mux, sink = _state_mux_parser(downstream_state_mux=True)
    graph = SWEEP.TIMING_DEPENDENCY_GRAPH("main", parser_state)
    interval = SWEEP.TIMING_GRAPH_INTERVAL(
        "main", producer, sink, parser_state, graph=graph
    )
    with patch.object(
        SYN,
        "TIMING_INSTANCE_SOURCE_LOCATIONS",
        return_value={"definition": {"path": "mux.py", "line": 11}},
    ):
        [candidate] = SWEEP.TIMING_GRAPH_BYPASS_CANDIDATES(
            interval, parser_state, graph=graph
        )
    assert candidate["mux_instance"] == mux, candidate
    assert candidate["state_derived_value"]["update_driver"].endswith(
        LOGIC.SUBMODULE_MARKER + "state_update"
    ), candidate


def test_measured_mux_bypass_starts_and_ends_at_any_block_with_registers():
    # The path starts and ends at registers inside these blocks, so opaque HDL such as a
    # RAM's is no obstacle there. A block it passes through between them still is.
    for middle in (False, True):
        parser_state, producer, mux, sink = _state_mux_parser(downstream_state_mux=True)
        lookup = parser_state.LogicInstLookupTable
        for block in (producer, sink):
            lookup[block].state_regs = {"ram_read": "uint8_t"}
            lookup[block].vhdl_module_text = "entity ram_core is end entity;"
        graph = SWEEP.TIMING_DEPENDENCY_GRAPH("main", parser_state)
        assert "opaque_hdl_boundary" in graph["barriers"][producer], graph["barriers"]
        launch = "main" if middle else producer
        visits = [
            {"instance": producer, "function": "producer"},
            {"instance": mux, "function": "MUX_uint8_t"},
        ]
        with patch.object(
            SYN,
            "TIMING_INSTANCE_SOURCE_LOCATIONS",
            return_value={"definition": {"path": "mux.py", "line": 13}},
        ):
            candidates = SWEEP._MEASURED_MUX_BYPASSES(
                "main",
                graph,
                launch,
                sink,
                {"contributions": {"functions": visits}},
                parser_state,
                None,
            )
        if middle:
            assert not candidates, candidates
        else:
            [candidate] = candidates
            assert candidate["launch_boundary"] == producer, candidate
            assert candidate["mux_instance"] == mux, candidate


def test_segment_between_stateful_children_needs_measured_mux_and_its_own_state():
    ps, producer, mux, sink = _state_mux_parser()
    marker = LOGIC.SUBMODULE_MARKER
    for name in (producer, sink):
        ps.LogicInstLookupTable[name].state_regs = {"boundary": "uint8_t"}
    ps.main_mhz = {"main": 100}
    path = SimpleNamespace(start_reg_name="start", end_reg_name="end", path_group="clk")
    rows = {"main": {"cells": [("start", "main"), ("end", sink + marker + "memory")]}}
    context = {
        "_parser_state": ps,
        "_timing_lookup": {},
        "clock_targets": [
            {"main": "main", "constrained_name": "clk", "target_mhz": 100}
        ],
    }
    visits = [
        {"instance": producer + marker + "add", "function": "add"},
        {"instance": mux, "function": "MUX_uint8_t"},
    ]

    def analyze(functions):
        row = {
            "clock": "clk",
            "timing": {"slack_ns": -1.0},
            "contributions": {"functions": functions},
        }
        with patch.object(SYN, "PATH_CELLS_BY_MAIN", return_value=rows):
            result = SWEEP.ANALYZE_TIMING_EVIDENCE([path], context, [row])[0]
        assert (
            result["status"] == "graph_interval_unresolved"
            and "placements" not in result
        )
        return result["bypass_candidates"]

    [hint] = analyze(visits)
    assert hint["capture_input"] == sink + marker + "@input:enable"
    assert hint["state_derived_value"]["update_driver"] == mux
    assert not analyze(visits[:1])
    ps.LogicInstLookupTable["main"].wire_driven_by["saved"] = "sample"
    assert not analyze(visits)


def test_state_held_only_mux_path_does_not_suggest_live_result_bypass():
    parser_state, _producer, _mux, sink = _state_mux_parser()
    state_node = "main" + LOGIC.SUBMODULE_MARKER + "@state:saved"
    interval = SWEEP.TIMING_GRAPH_INTERVAL("main", state_node, sink, parser_state)
    assert interval["status"] == "confirmed_interval", interval
    candidates = SWEEP.TIMING_GRAPH_BYPASS_CANDIDATES(interval, parser_state)
    assert not candidates, candidates


def test_timing_report_publishes_graph_supported_mux_bypass():
    parser_state, producer, mux, sink = _state_mux_parser()
    parser_state.main_mhz = {"main": 100}
    path = SimpleNamespace(
        tool_clock_name="clk_100",
        check_type="setup",
        ncycles=None,
        slack_ns=-2.0,
        path_delay_ns=12.0,
        start_reg_name="start",
        end_reg_name="end",
    )
    report = SimpleNamespace(path_reports={"clk_100": path})
    context = {
        "_parser_state": parser_state,
        "_timing_lookup": {
            "main": object(),
            producer: object(),
            mux: object(),
            sink: object(),
        },
        "clock_targets": [
            {"main": "main", "constrained_name": "clk_100", "target_mhz": 100}
        ],
    }
    placement = SWEEP.PipelinePlacement(
        SWEEP.PipelinePlacement.INSTANCE_OUTPUT,
        mux,
        "MUX_uint8_t",
        4,
        4.5,
        registered_bits=8,
    )
    landscape = SimpleNamespace(
        candidates=[placement],
        floor_blame=SimpleNamespace(inst_path=mux, func_name="MUX_uint8_t"),
        floor_ns=12.0,
        budget_units_for_period=lambda _period: 8.0,
    )
    rows = {"main": {"cells": [("start", producer), ("end", sink)]}}
    evidence = [{"clock": "clk_100", "timing": {"check": "setup", "delay_ns": 12.0}}]
    with (
        patch.object(SYN, "PATH_CELLS_BY_MAIN", return_value=rows),
        patch.object(SWEEP, "BUILD_SLICE_LANDSCAPE", return_value=landscape),
        patch.object(
            SWEEP, "PLAN_PIPELINE_PLACEMENTS", return_value=([4], [placement])
        ),
        patch.object(SWEEP, "PREDICTED_STAGE_DELAYS_NS", return_value=[8.0]),
        patch.object(AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", return_value=None),
        patch.object(SYN, "TIMING_INSTANCE_SOURCE_LOCATIONS", return_value={}),
    ):
        advice = SWEEP.ANALYZE_TIMING_EVIDENCE(
            SYN.TIMING_REPORT_PATHS(report), context, evidence
        )[0]
    assert advice["status"] == "graph_interval_planner_estimate", advice
    assert advice["bypass_analysis"] == "graph_supported_candidate", advice
    assert advice["bypass_candidates"][0]["status"] == ("possible_live_result_bypass")
    assert advice["bypass_candidates"][0]["state_derived_value"]["state_sources"] == [
        "main" + LOGIC.SUBMODULE_MARKER + "@state:saved"
    ]


def test_timing_advice_explains_possible_non_transfer_path():
    advice = {
        "root_instance": "main",
        "bypass_candidates": [
            {
                "mux_instance": "main____mux",
                "entered_by": "select",
                "selector": {"driver_wire": "arriving"},
                "live_result": {"driver_wire": "arrived"},
                "state_derived_value": {"state_sources": ["main____@state:held"]},
                "source": {
                    "call_sites": [
                        {"path": "include/pypeline/riscv/staged_core.py", "line": 430}
                    ],
                    # The first MUX of this type in the design, not this one.
                    "definition": {"path": "include/pypeline/other.py", "line": 12},
                },
            }
        ],
    }
    lines = SYN._TIMING_ADVICE_TEXT(advice)
    assert not any("other.py" in line for line in lines), lines
    assert (
        "possible path no transfer takes, at include/pypeline/riscv/staged_core.py:430"
        in lines
    )
    assert "  This picks between the register held and the live value." in lines
    assert "  The path enters by the select." in lines
    assert (
        "  If the design always waits a clock edge here, read the register instead."
        in lines
    )
    assert "  A register stage added elsewhere will not cut this path." in lines


def test_timing_report_finds_minimum_graph_cutset_outside_root_plan():
    parser_state, producer, mux, sink = _state_mux_parser()
    parser_state.main_mhz = {"main": 100}
    path = SimpleNamespace(
        tool_clock_name="clk_100",
        check_type="setup",
        ncycles=None,
        slack_ns=-2.0,
        path_delay_ns=12.0,
        start_reg_name="start",
        end_reg_name="end",
    )
    report = SimpleNamespace(path_reports={"clk_100": path})
    context = {
        "_parser_state": parser_state,
        "_timing_lookup": {
            "main": object(),
            producer: object(),
            mux: object(),
            sink: object(),
        },
        "clock_targets": [
            {"main": "main", "constrained_name": "clk_100", "target_mhz": 100}
        ],
    }
    bit_placement = SWEEP.PipelinePlacement(
        SWEEP.PipelinePlacement.BIT_INTERNAL,
        mux,
        "MUX_uint8_t",
        4,
        4.5,
        registered_bits=8,
        bit_width=8,
        bit_split_ordinal=1,
        bit_split_count=1,
        bit_boundary=4,
        bit_boundaries=(4,),
        leaf_axis_start=4.0,
        leaf_axis_end=5.0,
    )
    output_placement = SWEEP.PipelinePlacement(
        SWEEP.PipelinePlacement.INSTANCE_OUTPUT,
        mux,
        "MUX_uint8_t",
        4,
        4.5,
        registered_bits=8,
    )
    landscape = SimpleNamespace(
        candidates=[bit_placement, output_placement],
        floor_blame=SimpleNamespace(inst_path=mux, func_name="MUX_uint8_t"),
        floor_ns=12.0,
        uses_combinational_stage_budget=True,
        stage_overhead_ns=0.5,
        budget_units_for_period=lambda _period: 8.0,
    )
    rows = {"main": {"cells": [("start", producer), ("end", sink)]}}
    evidence = [
        {
            "clock": "clk_100",
            "timing": {"check": "setup", "delay_ns": 12.0},
            "steps": [
                {"instance": "producer/add", "delay_ns": 2.0},
                {"instance": "mux/mux", "delay_ns": 3.0},
                {"instance": "sink/enable", "delay_ns": 4.0},
            ],
            "attribution": {
                "steps": [
                    {"index": 0, "match": {"matches": [{"instance": producer}]}},
                    {"index": 1, "match": {"matches": [{"instance": mux}]}},
                    {"index": 2, "match": {"matches": [{"instance": sink}]}},
                ]
            },
            "contributions": {
                "status": "available",
                "other_delay_ns": 0.0,
                "routing_steps_ns": 0.0,
                "ordered_step_total_ns": 9.0,
                "accounting_status": "reconciled_to_reported_logic_component",
            },
            "components": {"routing_ns": 0.0},
        }
    ]
    with (
        patch.object(SYN, "PATH_CELLS_BY_MAIN", return_value=rows),
        patch.object(SWEEP, "BUILD_SLICE_LANDSCAPE", return_value=landscape),
        patch.object(SWEEP, "PLAN_PIPELINE_PLACEMENTS", return_value=([], [])),
        patch.object(SWEEP, "PREDICTED_STAGE_DELAYS_NS", return_value=[12.0]),
        patch.object(AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", return_value=None),
        patch.object(SYN, "TIMING_INSTANCE_SOURCE_LOCATIONS", return_value={}),
    ):
        advice = SWEEP.ANALYZE_TIMING_EVIDENCE(
            SYN.TIMING_REPORT_PATHS(report), context, evidence
        )[0]
    assert advice["status"] == "graph_cutset_all_routes_estimate", advice
    assert advice["minimum_added_boundaries"] == 1
    cut = advice["minimum_graph_cutset"][0]
    assert cut["instance"] == mux
    assert cut["placements"][0]["kind"] == SWEEP.PipelinePlacement.INSTANCE_OUTPUT
    assert cut["unverified_internal_split_options"][0]["bit_boundaries"] == [4]
    assert cut["stage_delay_ns"] == 5.5
    assert advice["graph_ranked_cutset"]["stage_delays_ns"] == [5.5, 4.5]
    assert advice["measured_path_stage_estimate"]["stage_delays_ns"] == [5.5, 4.5]
    assert advice["prediction_scope"] == "all_represented_routes_latest_arrival"


def test_failed_path_uses_graph_supported_read_only_slice_planner():
    marker = LOGIC.SUBMODULE_MARKER
    producer = "main" + marker + "producer"
    consumer = "main" + marker + "consumer"
    start = "top_entity/producer/input_reg/Q"
    end = "top_entity/consumer/output_reg/D"
    path = SimpleNamespace(
        path_group="clk_100",
        tool_clock_name="clk_100",
        check_type="setup",
        ncycles=None,
        slack_ns=-2.0,
        path_delay_ns=12.0,
        start_reg_name=start,
        end_reg_name=end,
        path_elements=None,
    )
    report = SimpleNamespace(path_reports={"clk_100": path})
    root_logic = _logic("top")
    root_logic.outputs = ["return"]
    root_logic.submodule_instances = {"producer": "producer", "consumer": "consumer"}
    root_logic.wire_driven_by = {
        "consumer" + marker + "in": "producer" + marker + "out",
        "return": "consumer" + marker + "out",
    }
    producer_logic = _logic("producer")
    producer_logic.outputs = ["out"]
    consumer_logic = _logic("consumer")
    consumer_logic.inputs = ["in"]
    consumer_logic.outputs = ["out"]
    parser_state = SimpleNamespace(
        LogicInstLookupTable={
            "main": root_logic,
            producer: producer_logic,
            consumer: consumer_logic,
        }
    )
    placement = SimpleNamespace(
        kind="instance_output",
        inst_path=producer,
        func_name="producer",
        candidate_id="producer-output",
        axis_unit=3,
        registered_bits=32,
    )
    landscape = SimpleNamespace(
        floor_blame=SimpleNamespace(inst_path=producer, func_name="producer"),
        floor_ns=12.0,
        budget_units_for_period=lambda _period: 8.0,
    )
    context = {
        "_parser_state": parser_state,
        "_timing_lookup": {"main": object(), producer: object(), consumer: object()},
        "clock_targets": [
            {"main": "main", "constrained_name": "clk_100", "target_mhz": 100}
        ],
        "invocation_directory": os.getcwd(),
    }
    evidence = [{"clock": "clk_100", "timing": {"check": "setup", "delay_ns": 12.0}}]
    rows = {"main": {"cells": [(start, producer), (end, consumer)]}}
    with (
        patch.object(SYN, "PATH_CELLS_BY_MAIN", return_value=rows),
        patch.object(SWEEP, "BUILD_SLICE_LANDSCAPE", return_value=landscape),
        patch.object(
            SWEEP, "PLAN_PIPELINE_PLACEMENTS", return_value=([3], [placement])
        ),
        patch.object(SWEEP, "PREDICTED_STAGE_DELAYS_NS", return_value=[7.25]),
        patch.object(AUTO_PIPELINE, "ADDED_LATENCY_BLOCKER", return_value=None),
        patch.object(SYN, "TIMING_INSTANCE_SOURCE_LOCATIONS", return_value={}),
    ):
        advice = SWEEP.ANALYZE_TIMING_EVIDENCE(
            SYN.TIMING_REPORT_PATHS(report), context, evidence
        )[0]
    assert advice["status"] == "graph_interval_planner_estimate", advice
    assert advice["root_instance"] == "main"
    assert advice["target_period_ns"] == 10.0
    assert advice["planner_predicted_root_stage_ns"] == 7.25
    assert advice["planner_stage_delays_ns"] == [7.25]
    assert advice["prediction_scope"] == "graph_cutset_found_but_interval_cost_unknown"
    assert advice["added_cut_count"] == 1
    assert advice["graph_interval"]["status"] == "confirmed_interval"
    assert advice["placements"][0]["affected_outputs"] == ["out"]
    assert advice["placements"][0]["latency_blocker"] is None
    assert advice["bypass_analysis"] == "not_established"


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
