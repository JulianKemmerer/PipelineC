#!/usr/bin/env python
"""
Throughput sweeps: using the synthesis API (SYN.py) to iterate toward a timing
goal. This is the machinery common to every temporal AUTO feature -- the
planned sweep (registers placed by schedule from measured operator delays, plus
synthesis feedback attribution), the coarse sweep, the seeded confirm-or-sweep used by
the `.latency` pin-and-confirm loop, hotspot mini-sweeps, and
sweep_history.json. Feature-specific feedback lives with its feature:
AUTO_PIPELINE.py (schedules, independent tag regions), AUTO_MULTI_CYCLE.py (cycle
counts), AUTO_FSM.py (schedule-and-confirm).

Terminology (see docs/SWEEP_DESIGN.md):
  cut         - one of the registers in a row that a plan gives a pipeline (a cut
                subtree or an AUTO_PIPELINE region): the clocks of its schedule,
                without those of the @pipeline_latency calls and mini-sweep locks
                inside. `cuts=` in the logs adds up a plan's pipelines.
  cut subtree - a maximal subtree of the instance hierarchy that can accept
                added latency: either a sliceable pure-comb function, or a
                region reached through AUTO_PIPELINE tagged call sites
                underneath stateful (feedback/state reg) containers.
  floor       - the predicted maximum achievable fmax of a subtree: set by its
                longest operator that no register can split. Reported up front,
                before any synthesis runs.

The refinement loop runs ONE full-design synthesis per iteration and reacts
using approximate attribution of the critical path (function name fragments in
register/netlist names - post synthesis names below the top level MAIN are
mangled differently by every tool, so exact hierarchical matching is
intentionally never attempted).
"""

import collections
import copy
import hashlib
import heapq
import json
import bisect
import math
import os
import re
import sys
from multiprocessing.pool import ThreadPool

import AUTO_MULTI_CYCLE
import AUTO_PIPELINE
import DEVICE_MODELS
import LOGIC
import OPEN_TOOLS
import RAW_VHDL
import SYN
import VHDL

# Max full-design synthesis runs in the refinement loop
# (generous: budgets start at the fewest-stages guess and converge from
#  below, which takes more, cheaper-to-accept iterations than overshooting)
MAX_SWEEP_ITERS = 12
# Calibration clip ranges: how much a single iteration may scale delay weights
FUNC_SCALE_MIN_STEP = 1.05
FUNC_SCALE_MAX_STEP = 3.0
GLOBAL_SCALE_MIN_STEP = 1.05
GLOBAL_SCALE_MAX_STEP = 2.0
# Consecutive same-hotspot attributions before an isolated mini sweep.
#
# A repeatedly blamed hierarchical helper is stronger evidence than the
# current top-level geometry: its isolated sweep measures the helper before
# choosing any lock, while another global densify step can jump over the
# short, repeatable solution (Wireguard's ten block-step helpers are the
# motivating case).  Two independent full-design failures are enough to
# justify that bounded, measured probe.  The mini sweep remains capped and
# falls back to ordinary densification if it cannot produce an internal cut.
MINISWEEP_HOTSPOT_STREAK = 2
MAX_MINISWEEPS = 2
# Extra single-latency syn runs spent bisecting a mini sweep result down to
# its proven-minimal latency before locking it
MINISWEEP_TRIM_PROBES = 3
# Achieved fmax within this fraction of the predicted floor counts as
# "at the floor" (can't do better by adding registers)
FLOOR_TOLERANCE = 0.95
# Consecutive unmet measured results, flat within noise while the cut count
# grew, that stop the sweep as a plateau (see AT_PLATEAU)
PLATEAU_STREAK = 3
# Pinned confirmation: bounded MCP-count repairs (each is a full synthesis).
# Counts jump straight to ceil(raw/period), so one or two normally suffice.
MAX_CONFIRMATION_MCP_REPAIRS = 4

# Coarse sweep: multiplier limit for individual module coarse register insertion
# (the coarse sweep's give-up point)
MAX_ALLOWED_LATENCY_MULT = 5.0
# Plan the pipelining once from the delay model, write it, and stop -- no
# sweep synthesis iterations verify it meets timing. --no_sweep cmd line flag.
NO_SWEEP = False
# How many extra full-design synthesis iterations the throughput sweep may
# spend reducing pipeline stages after timing is already met (hunting the
# fewest-registers solution). 0 = accept the first met result (fastest).
# --pipeline_min_effort cmd line flag.
PIPELINE_MIN_EFFORT = 2
# Builds in a row that may add registers without beating the best clock before
# them, while the goal is unmet, before the sweep gives up (see STOPPED_IMPROVING).
# 0 never gives up for this. --pipeline_give_up_after cmd line flag.
PIPELINE_GIVE_UP_AFTER = 4


def AT_PREDICTED_FLOOR(curr_mhz, floor, target_mhz, tolerance=FLOOR_TOLERANCE):
    """True if curr_mhz has plateaued NEAR a predicted floor - a symmetric
    band, not merely "at or above" it. A curr_mhz far ABOVE a stale or
    under-predicted floor (seen for real: 124.18 MHz measured against a
    ~71.6 MHz predicted floor, 73% above it) means the prediction was
    simply wrong, not that a real ceiling was reached; without the upper
    bound this mislabeled a real, still-improvable result as a floor
    plateau and stopped the sweep short of goals it was already exceeding
    toward. `floor` must additionally sit below `target_mhz` (a floor above
    the goal is not a reason to stop)."""
    return (
        floor is not None
        and floor < target_mhz
        and curr_mhz >= tolerance * floor
        and curr_mhz <= floor / tolerance
    )


def FAILING_PATH_REACHES_SPAN(path_report, blame, plan, parser_state):
    """Could this measured path run through the blamed unsliceable span?

    The span's containing function must appear in an endpoint or netlist
    resource name (the substring rule of RANK_PATH_FUNC_CANDIDATES). When
    that can't discriminate (no names, no container, or the container is
    the MAIN or a subtree root, which prefix every name), answer True.
    """
    marker = LOGIC.SUBMODULE_MARKER
    inst = getattr(blame, "inst_path", None)
    if inst is None or marker not in inst:
        return True
    container = parser_state.LogicInstLookupTable.get(inst.rsplit(marker, 1)[0])
    if container is None:
        return True
    roots = {plan.main_inst} | set(plan.subtrees)
    if container.func_name in {parser_state.LogicInstLookupTable[r].func_name for r in roots}:
        return True
    names = [n.lower() for n in (path_report.start_reg_name, path_report.end_reg_name) if n]
    names += [r.lower() for r in getattr(path_report, "netlist_resources", ()) or ()]
    if not names:
        return True
    return any(container.func_name.lower() in n for n in names)


def AT_EVIDENCED_HARD_FLOOR(plan, curr_mhz, target_mhz, path_report, parser_state, delays_measured):
    """Stop at a predicted hard floor only with evidence for it.

    The floor is an estimate (seen for real: a 46.5 MHz WireGuard "hard"
    ceiling while the same design measured 81.5 MHz). Being near it counts
    only if the measured failing path can run through the blamed span, or,
    as for soft floors, once delays are measured and the result repeated.
    See AT_PREDICTED_FLOOR for the tolerance band.
    """
    floor, blame = plan.predicted_hard_floor()
    if not AT_PREDICTED_FLOOR(curr_mhz, floor, target_mhz):
        return False
    if FAILING_PATH_REACHES_SPAN(path_report, blame, plan, parser_state):
        return True
    if plan.same_mhz_count >= 1 and delays_measured:
        return True
    print(
        f"[sweep] Near the estimated ~{floor:.1f} MHz ceiling, but the failing path "
        "does not run through its blamed span; continuing.",
        flush=True,
    )
    return False


def AT_PLATEAU(prev_history, curr_mhz, curr_cuts, target_mhz, streak=PLATEAU_STREAK):
    """True if the last `streak` unmet results (the tail of prev_history
    plus the current one) are flat within noise - max-min under 1% of the
    target, the same rule same_mhz_count uses - while the cut count grew
    from the first of them to the current one: more registers bought
    nothing. Unlike the floor stops this never consults a prediction, so it
    still ends a sweep whose soft-floor estimate is simply wrong (seen for
    real under sky130: a flat 51.42 MHz plateau against a ~37 MHz predicted
    soft floor, outside AT_PREDICTED_FLOOR's band, swept to the iteration
    limit with 64 cuts). A result still improving past noise never matches,
    which keeps the band's protection for under-predicted floors.
    prev_history holds sweep_history iteration records ("achieved_mhz",
    "cuts", "met"); the caller passes only records since the last structural
    reset of the window."""
    if streak < 2:
        return False
    window = list(prev_history[-(streak - 1) :])
    if len(window) < streak - 1:
        return False
    for h in window:
        if h.get("met") or h.get("achieved_mhz") is None or h.get("cuts") is None:
            return False
    mhz = [h["achieved_mhz"] for h in window] + [curr_mhz]
    if max(mhz) - min(mhz) >= 0.01 * target_mhz:
        return False
    return curr_cuts > window[0]["cuts"]


def STOPPED_IMPROVING(prev_history, curr_mhz, curr_cuts, builds):
    """The best earlier result, if none of the last `builds` results (the tail
    of prev_history plus the current one) beat it, the current one has more
    registers than it, and none met the goal. Otherwise None, and always for
    builds=0.

    Unlike AT_PLATEAU the results need not be flat: from one placement to the
    next the clock moves by more than AT_PLATEAU's 1%, so a sweep whose added
    registers buy nothing could otherwise run to its build limit. prev_history as
    for AT_PLATEAU; a decision that reused an earlier build's measurement is not
    a build."""
    window = [
        h for h in prev_history if h.get("observation_origin") != "reused_observation"
    ]
    if builds <= 0 or len(window) < builds:
        return None
    if any(
        h.get("met") or h.get("achieved_mhz") is None or h.get("cuts") is None
        for h in window
    ):
        return None
    first_recent = len(window) - (builds - 1)
    best = max(window[:first_recent], key=lambda h: h["achieved_mhz"])
    recent = [h["achieved_mhz"] for h in window[first_recent:]] + [curr_mhz]
    if max(recent) > best["achieved_mhz"] or curr_cuts <= best["cuts"]:
        return None
    return best


def BEST_SNAPSHOT_MET_ALL_GOALS(best_score):
    """True if best_score - the worst-case achieved/target ratio from
    whichever iteration best_tpl/best_plan_pipelines were captured from (both
    are only ever updated together, at the same point in the sweep loop) -
    shows every reported clock group in that snapshot actually met its
    goal. Used when restoring best_tpl as the final result: without this
    check, a build could restore a snapshot that measured well above its
    goal (seen for real: 244.72 MHz against a 147.00 MHz target) and still
    report TIMING NOT MET, because met_timing was last written by a later,
    worse iteration (e.g. one a floor-stop landed on afterward) and never
    re-checked against the snapshot actually being written out."""
    return best_score is not None and best_score >= 1.0
# NOTE on trimming: reported slack is NOT used to detect over-pipelining -
# synthesis tools stop optimizing as soon as slack crosses zero, so a met
# design shows near-zero slack no matter how over-registered it is. Instead
# the trim uses cut-count history: bisect between the last known FAILING cut
# count and the met cut count, or probe below a met count that never had a
# failing data point (minimality unproven).


def WHY_NOT_SLICEABLE(logic, parser_state):
    # Mirror of LOGIC.Logic.CAN_HAVE_ADDED_LATENCY clause by clause

    if logic.func_name in parser_state.func_fixed_latency:
        return "fixed_latency"
    no_added_latency = getattr(parser_state, "func_no_added_latency", {})
    if logic.func_name in no_added_latency:
        return no_added_latency[logic.func_name]
    if logic.vhdl_module_text is not None:
        return "vhdl_module_text"
    if logic.is_vhdl_func:
        return "vhdl_func"
    if logic.is_vhdl_expr:
        return "vhdl_expr"
    if logic.is_clock_crossing:
        return "clock_crossing"
    if logic.uses_nonvolatile_state_regs:
        return "state_regs"
    if LOGIC.IS_MEM(logic):
        return "memory"
    if logic.func_name in parser_state.func_marked_blackbox:
        return "blackbox"
    if len(logic.feedback_vars) > 0:
        return "feedback_vars"
    return "not_sliceable"


# Why an operator stays whole (WholeOperator.reason) when that makes only a SOFT
# floor: a stateful module's
# measured delay mixes internal reg-to-reg paths (uncuttable) with IO paths
# that pipeline registers at the module's boundary CAN cut - so its delay is
# not a guaranteed fmax ceiling (the wireguard append_auth_tag case: 31 ns
# module delay yet the design met 12.5 ns). Hard floors are pure comb logic
# no register can ever land in (raw VHDL text leaves, comb logic trapped
# inside a stateful container between its registers). Estimated delays are
# always soft, regardless of their reason.
#
# "mux" is soft for a different reason than the others: it is not stateful, but
# a MUX stays whole only where one delay is measured for MUXes of every width
# (SYN.GET_MUX_CACHE_KEY), so the floor isn't measured for this one. One logic
# level (SPLIT_KIND_1LL: AND/OR/XOR/NOT/NEGATE/MULT) is measured at its own
# width and stays hard.
SOFT_FLOOR_REASONS = ("state_regs", "feedback_vars", "fixed_latency", "mux")


def TIMING_DEPENDENCY_GRAPH(root_inst, parser_state, timing_lookup=None):
    """Build a conservative, recursive graph of combinational instance paths.

    Each connected input of a combinational child may affect each output.
    Composite children are expanded into their Logic hierarchy, while their
    aggregate output node remains available as a legal register boundary.
    State, fixed latency, automatic latency, and clock-crossing children break
    the input-to-output route. The analysis reads existing Logic connections
    and never edits them.
    """
    marker = LOGIC.SUBMODULE_MARKER
    graph = {
        "nodes": set(),
        "edges": set(),
        "barriers": {},
        "input_connections": [],
        "state_drivers": {},
        "unresolved": [],
    }

    def add_edge(source, target):
        if source is not None and target is not None and source != target:
            graph["nodes"].add(source)
            graph["nodes"].add(target)
            graph["edges"].add((source, target))

    def build_scope(scope_inst, logic, input_nodes, output_node, is_root=False):
        graph["nodes"].update(input_nodes.values())
        if not is_root:
            graph["nodes"].add(output_node)

        children = {}
        child_reasons = {}
        for local, _func_name in sorted(logic.submodule_instances.items()):
            child_inst = scope_inst + marker + local
            child_logic = parser_state.LogicInstLookupTable.get(child_inst)
            if child_logic is None:
                graph["unresolved"].append(
                    {"instance": child_inst, "reason": "missing_logic"}
                )
                continue
            children[local] = (child_inst, child_logic)
            graph["nodes"].add(child_inst)
            reasons = []
            if getattr(child_logic, "state_regs", None):
                reasons.append("state_registers")
            if getattr(child_logic, "feedback_vars", None):
                reasons.append("feedback")
            if LOGIC.IS_MEM(child_logic):
                reasons.append("memory")
            if getattr(child_logic, "uses_nonvolatile_state_regs", False):
                reasons.append("state_registers")
            if getattr(parser_state, "func_fixed_latency", {}).get(
                child_logic.func_name, 0
            ):
                reasons.append("fixed_latency")
            child_params = (
                timing_lookup.get(child_inst) if timing_lookup is not None else None
            )
            automatic = local in getattr(logic, "sub_inst_to_auto_pipeline_latency", {})
            if automatic and (child_params is None or not child_params.IS_EMPTY()):
                reasons.append("automatic_latency_boundary")
            elif child_params is not None and not child_params.IS_EMPTY():
                reasons.append("pipeline_registers")
            if local in getattr(logic, "sub_inst_to_auto_fsm_key", {}):
                reasons.append("automatic_fsm_boundary")
            if getattr(child_logic, "is_clock_crossing", False):
                reasons.append("clock_crossing")
            if getattr(child_logic, "vhdl_module_text", None) is not None:
                reasons.append("opaque_hdl_boundary")
            if reasons:
                child_reasons[child_inst] = sorted(set(reasons))
                graph["barriers"][child_inst] = child_reasons[child_inst]

        def source_for_wire(wire):
            """Resolve aliases to an input, state source, or child output."""
            seen = set()
            current = wire
            while isinstance(current, str) and current not in seen:
                seen.add(current)
                local, separator, port = current.partition(marker)
                if separator and local in children:
                    child_inst, child_logic = children[local]
                    if port in child_logic.outputs:
                        return child_inst
                if current in input_nodes:
                    return input_nodes[current]
                if current in getattr(logic, "state_regs", {}):
                    state_node = scope_inst + marker + "@state:" + current
                    graph["nodes"].add(state_node)
                    graph["barriers"][state_node] = ["state_register"]
                    return state_node
                if current in getattr(logic, "feedback_vars", {}):
                    state_node = scope_inst + marker + "@feedback:" + current
                    graph["nodes"].add(state_node)
                    graph["barriers"][state_node] = ["feedback"]
                    return state_node
                current = logic.wire_driven_by.get(current)
            return None

        # Record the update cone separately. A register's incoming edge must
        # never make its previous-cycle value reachable in this cycle.
        for state in getattr(logic, "state_regs", {}):
            driver = source_for_wire(logic.wire_driven_by.get(state))
            if driver:
                graph["state_drivers"][scope_inst + marker + "@state:" + state] = driver

        for local, (child_inst, child_logic) in children.items():
            child_inputs = {
                input_port: child_inst + marker + "@input:" + input_port
                for input_port in child_logic.inputs
            }
            for input_port in child_logic.inputs:
                target_wire = local + marker + input_port
                source_wire = logic.wire_driven_by.get(target_wire)
                input_node = child_inputs[input_port]
                if source_wire is None:
                    graph["unresolved"].append(
                        {
                            "instance": child_inst,
                            "port": input_port,
                            "reason": "unconnected_input",
                        }
                    )
                    graph["input_connections"].append(
                        {
                            "instance": child_inst,
                            "port": input_port,
                            "node": input_node,
                            "driver_wire": None,
                            "source": None,
                        }
                    )
                    continue
                source = source_for_wire(source_wire)
                if source is None:
                    graph["unresolved"].append(
                        {
                            "instance": child_inst,
                            "port": input_port,
                            "reason": "driver_not_represented",
                        }
                    )
                else:
                    add_edge(source, input_node)
                graph["input_connections"].append(
                    {
                        "instance": child_inst,
                        "port": input_port,
                        "node": input_node,
                        "driver_wire": source_wire,
                        "source": source,
                    }
                )

            if child_inst in child_reasons:
                continue
            nested = getattr(child_logic, "submodule_instances", {})
            if nested:
                build_scope(
                    child_inst,
                    child_logic,
                    child_inputs,
                    child_inst,
                    is_root=False,
                )
            else:
                for child_input in child_inputs.values():
                    add_edge(child_input, child_inst)

        for output_port in logic.outputs:
            source_wire = logic.wire_driven_by.get(output_port)
            source = source_for_wire(source_wire) if source_wire is not None else None
            if is_root:
                output_node = scope_inst + marker + "@output:" + output_port
                graph["nodes"].add(output_node)
                if source is not None:
                    add_edge(source, output_node)
                else:
                    graph["unresolved"].append(
                        {
                            "instance": scope_inst,
                            "port": output_port,
                            "reason": "output_driver_not_represented",
                        }
                    )
            else:
                port_node = scope_inst + marker + "@output:" + output_port
                graph["nodes"].add(port_node)
                if source is not None:
                    add_edge(source, port_node)
                    add_edge(port_node, output_node)
                else:
                    graph["unresolved"].append(
                        {
                            "instance": scope_inst,
                            "port": output_port,
                            "reason": "output_driver_not_represented",
                        }
                    )

    root_logic = parser_state.LogicInstLookupTable[root_inst]
    root_input = root_inst + marker + "@input"
    root_inputs = {
        input_port: root_inst + marker + "@input:" + input_port
        for input_port in root_logic.inputs
    }
    graph["nodes"].add(root_input)
    for input_node in root_inputs.values():
        add_edge(root_input, input_node)
    build_scope(root_inst, root_logic, root_inputs, None, is_root=True)
    graph["edges"] = sorted(graph["edges"])
    graph["nodes"] = sorted(graph["nodes"])
    graph["input_connections"] = sorted(
        graph["input_connections"],
        key=lambda item: (
            item.get("instance", ""),
            item.get("port", ""),
            item.get("source") or "",
        ),
    )
    graph["unresolved"] = sorted(
        graph["unresolved"],
        key=lambda item: (
            item.get("instance", ""),
            item.get("port", ""),
            item.get("reason", ""),
        ),
    )
    return graph


def TIMING_GRAPH_INTERVAL(
    root_inst, start_owner, end_owner, parser_state, graph=None, timing_lookup=None
):
    """Return all graph nodes on any route between attributed endpoints."""
    graph = graph or TIMING_DEPENDENCY_GRAPH(root_inst, parser_state, timing_lookup)
    marker = LOGIC.SUBMODULE_MARKER

    def endpoint_node(owner, is_start):
        if owner in graph["nodes"]:
            return owner
        if owner == root_inst:
            if is_start:
                return root_inst + marker + "@input"
            output_nodes = [
                node
                for node in graph["nodes"]
                if node.startswith(root_inst + marker + "@output:")
            ]
            return output_nodes[0] if len(output_nodes) == 1 else None
        prefix = root_inst + marker
        if owner.startswith(prefix):
            child_local = owner[len(prefix) :].split(marker, 1)[0]
            child_inst = prefix + child_local
            return child_inst if child_inst in graph["nodes"] else None
        return None

    start_node = endpoint_node(start_owner, True)
    end_node = endpoint_node(end_owner, False)
    if start_node is None or end_node is None:
        return {
            "status": "endpoint_not_represented",
            "root_instance": root_inst,
            "start_node": start_node,
            "end_node": end_node,
            "instances": [],
            "path_nodes": [],
            "reconvergent": False,
            "barriers": {},
            "unresolved_connections": [],
        }

    outgoing = {}
    incoming = {}
    for source, target in graph["edges"]:
        outgoing.setdefault(source, set()).add(target)
        incoming.setdefault(target, set()).add(source)

    def closure(seed, adjacency):
        found = {seed}
        todo = [seed]
        while todo:
            node = todo.pop()
            for neighbor in adjacency.get(node, ()):
                if neighbor not in found:
                    found.add(neighbor)
                    todo.append(neighbor)
        return found

    forward = closure(start_node, outgoing)
    backward = closure(end_node, incoming)
    input_marker = marker + "@input:"
    touched = {node.partition(input_marker)[0] for node in forward | backward}
    # A wide design has thousands of barriers and unresolved inputs. Keep the
    # ones that stopped this trace or could hide a route into its capture.
    barriers = {
        node: reasons for node, reasons in graph["barriers"].items() if node in touched
    }
    unresolved = [
        row
        for row in graph["unresolved"]
        if row["instance"] in backward
        or row["instance"] + input_marker + row.get("port", "") in backward
    ]
    route_exists = end_node in forward
    on_route = forward & backward if route_exists else set()
    interval = sorted(on_route - {start_node, end_node})
    instances = sorted(
        node for node in interval if node in parser_state.LogicInstLookupTable
    )
    reconvergent = any(
        len(incoming.get(node, ())) > 1 for node in on_route - {start_node}
    )
    path_edges = sorted(
        (source, target)
        for source, target in graph["edges"]
        if source in on_route and target in on_route
    )
    path_outgoing = {}
    for source, target in path_edges:
        path_outgoing.setdefault(source, []).append(target)
    route_branches = [
        {"node": node, "successors": sorted(successors)}
        for node, successors in sorted(path_outgoing.items())
        if len(successors) > 1
    ]
    path_inputs = []
    for connection in graph.get("input_connections", ()):
        if connection["instance"] not in on_route:
            continue
        source = connection.get("source")
        # Only MUX alternatives need a stored-value trace. Computing every
        # input's transitive fan-in makes long carry chains quadratic.
        state_sources = []
        logic = parser_state.LogicInstLookupTable.get(connection["instance"])
        if (
            source is not None
            and source not in forward
            and logic is not None
            and logic.func_name.startswith(LOGIC.MUX_LOGIC_NAME)
        ):
            state_sources = sorted(
                node
                for node in closure(source, incoming)
                if set(graph["barriers"].get(node, ())) & {"state_register", "feedback"}
            )
        path_inputs.append(
            {
                **connection,
                "port_on_measured_route": connection["node"] in on_route,
                "driver_reaches_start": source in forward,
                "state_sources": state_sources,
                "state_drivers": {
                    node: graph["state_drivers"][node]
                    for node in state_sources
                    if node in graph.get("state_drivers", {})
                },
            }
        )
    status = "confirmed_interval" if route_exists else "no_confirmed_dataflow_route"
    return {
        "status": status,
        "root_instance": root_inst,
        "start_node": start_node,
        "end_node": end_node,
        "instances": instances,
        "path_nodes": sorted(on_route),
        "path_edges": path_edges,
        "route_branches": route_branches,
        "input_connections": path_inputs,
        "reconvergent": reconvergent,
        "barriers": barriers,
        "unresolved_connections": unresolved,
        "dependency_model": "recursive_hierarchy_all_inputs_may_affect_all_outputs",
    }


def TIMING_GRAPH_BYPASS_CANDIDATES(
    graph_interval,
    parser_state,
    base=None,
    *,
    graph=None,
    measured_mux_instances=(),
):
    """Find live MUX alternatives to values held in stateful registers."""
    if graph_interval.get("status") != "confirmed_interval":
        return []
    measured_mux_instances = set(measured_mux_instances)
    incoming = {}
    if graph is not None:
        for source, target in graph.get("edges", ()):
            incoming.setdefault(target, set()).add(source)

    def state_update_reaches_mux(connection, instance):
        state_drivers = connection.get("state_drivers", {})
        if graph is None:
            return instance in state_drivers.values()
        for state_node in connection.get("state_sources", ()):
            driver = state_drivers.get(state_node)
            if driver is None:
                continue
            pending = [driver]
            visited = set()
            while pending:
                node = pending.pop()
                if node == instance:
                    return True
                if node in visited:
                    continue
                visited.add(node)
                pending.extend(incoming.get(node, ()))
        return False

    by_instance = {}
    for connection in graph_interval.get("input_connections", ()):
        by_instance.setdefault(connection["instance"], {})[connection["port"]] = (
            connection
        )
    candidates = []
    for instance, connections in sorted(by_instance.items()):
        logic = parser_state.LogicInstLookupTable.get(instance)
        if logic is None or not logic.func_name.startswith(LOGIC.MUX_LOGIC_NAME):
            continue
        inputs = list(getattr(logic, "inputs", ()) or ())
        if len(inputs) != 3 or any(port not in connections for port in inputs):
            continue
        select_port, first_data_port, second_data_port = inputs
        relevant = [connections[port] for port in inputs]
        if any(connection.get("source") is None for connection in relevant):
            continue
        data_ports = (first_data_port, second_data_port)
        live_inputs = [
            connections[port]
            for port in data_ports
            if connections[port].get("driver_reaches_start")
            and connections[port].get("port_on_measured_route")
        ]
        state_inputs = [
            connections[port]
            for port in data_ports
            if len(connections[port].get("state_sources", ())) == 1
            and not connections[port].get("driver_reaches_start")
            and state_update_reaches_mux(connections[port], instance)
        ]
        if not state_inputs:
            continue
        selector = connections[select_port]
        select_enters_path = (
            instance in measured_mux_instances
            and selector.get("driver_reaches_start")
            and selector.get("port_on_measured_route")
        )
        source_locations = SYN.TIMING_INSTANCE_SOURCE_LOCATIONS(
            instance, parser_state, base
        )
        for state_input in state_inputs:
            alternatives = [
                connections[port]
                for port in data_ports
                if port != state_input["port"]
                and not connections[port].get("state_sources")
            ]
            entering_inputs = (
                [(live_input, "live value") for live_input in live_inputs]
                if not select_enters_path
                else [(alternative, "select") for alternative in alternatives]
            )
            for live_input, entered_by in entering_inputs:
                if live_input["port"] == state_input["port"]:
                    continue
                candidates.append(
                    {
                        "status": "possible_live_result_bypass",
                        "entered_by": entered_by,
                        "mux_instance": instance,
                        "selector": {
                            "port": select_port,
                            "driver_wire": selector["driver_wire"],
                            "source": selector["source"],
                        },
                        "live_result": {
                            "port": live_input["port"],
                            "driver_wire": live_input["driver_wire"],
                            "source": live_input["source"],
                        },
                        "state_derived_value": {
                            "port": state_input["port"],
                            "driver_wire": state_input["driver_wire"],
                            "source": state_input["source"],
                            "state_sources": state_input["state_sources"],
                            "update_driver": state_input["state_drivers"][
                                state_input["state_sources"][0]
                            ],
                        },
                        "source": source_locations,
                        "designer_review_required": True,
                        "interpretation": (
                            "The measured route enters a MUX by its selector or "
                            "live data input. The other data input comes from a "
                            "register updated by this MUX or a downstream MUX. "
                            "Check request timing, state updates and handshake "
                            "semantics."
                        ),
                    }
                )
    return candidates


def _TRACE_STOPS(root, graph, start_owner, end_owner, evidence, names):
    """The calls below root on a measured path that the dependency graph doesn't
    enter, in path order: [{instance, reasons, call}]. `call` is the instance a
    source file wrote: a RAM's own HDL is inside a generated function."""
    visits = (evidence.get("contributions") or {}).get("functions") or ()
    stops = {}
    for instance in (start_owner, *(visit["instance"] for visit in visits), end_owner):
        outermost = None
        while instance and instance != root:
            # A register of root itself is a barrier too, but not a call.
            if instance in graph["barriers"] and "@" not in instance:
                outermost = instance
            instance = instance.rpartition(LOGIC.SUBMODULE_MARKER)[0]
        if outermost is not None:
            stops[outermost] = graph["barriers"][outermost]
    return [
        {
            "instance": instance,
            "reasons": reasons,
            "call": names.written_instance(instance) if names else instance,
        }
        for instance, reasons in stops.items()
    ]


def _MEASURED_MUX_BYPASSES(
    root, graph, start_owner, end_owner, evidence, parser_state, base
):
    """Trace only a measured segment between stateful children, never through them."""
    visits = (evidence.get("contributions") or {}).get("functions") or ()
    if not visits:
        return []
    marker = LOGIC.SUBMODULE_MARKER
    barriers = graph["barriers"]

    def enclosing_boundary(inst, is_endpoint=False):
        while inst and inst != root:
            if inst in barriers:
                # A path starts and ends at registers inside its endpoints' blocks, so
                # nothing passes through those and any kind will do, a RAM or opaque
                # HDL included. Between them, trace only from a plain stateful wrapper.
                if is_endpoint or barriers[inst] == ["state_registers"]:
                    return inst
                return None
            inst = inst.rpartition(marker)[0]
        return None

    sink = enclosing_boundary(end_owner, is_endpoint=True)
    if sink is None:
        return []
    ports = [row for row in graph["input_connections"] if row["instance"] == sink]
    producer = enclosing_boundary(start_owner, is_endpoint=True)
    candidates = {}
    for visit in visits:
        instance = visit["instance"]
        boundary = enclosing_boundary(instance)
        if boundary:
            producer = boundary
            continue
        if (
            not producer
            or producer == sink
            or not (visit.get("function") or "").startswith(LOGIC.MUX_LOGIC_NAME)
        ):
            continue
        for port in ports:
            interval = TIMING_GRAPH_INTERVAL(
                root, producer, port["node"], parser_state, graph=graph
            )
            if instance not in interval["instances"]:
                continue
            for candidate in TIMING_GRAPH_BYPASS_CANDIDATES(
                interval,
                parser_state,
                base,
                graph=graph,
                measured_mux_instances={instance},
            ):
                if candidate["mux_instance"] == instance:
                    candidates[(instance, port["node"])] = {
                        **candidate,
                        "launch_boundary": producer,
                        "capture_input": port["node"],
                        "scope": "measured_segment",
                    }
    return list(candidates.values())


def REGISTER_BYPASSES(registers, run_context):
    """MUXes that pick between one of these registers and the value going into
    it, in the function that declares it: paths through them skip the register.

    Returns rows {register, source}, one per source location.
    """
    parser_state = run_context.get("_parser_state")
    lookup = run_context.get("_timing_lookup")
    marker = LOGIC.SUBMODULE_MARKER
    rows, seen_functions = {}, set()
    for scope, logic in sorted(parser_state.LogicInstLookupTable.items()):
        declared = sorted(registers & set(getattr(logic, "state_regs", None) or ()))
        if not declared or logic.func_name in seen_functions:
            continue
        seen_functions.add(logic.func_name)
        graph = TIMING_DEPENDENCY_GRAPH(scope, parser_state, lookup)
        targets, ports = {}, {}
        for source, target in graph["edges"]:
            targets.setdefault(source, []).append(target)
        for row in graph["input_connections"]:
            ports.setdefault(row["instance"], {})[row["port"]] = row["node"]

        def reached_from(node):
            found, todo = {node}, [node]
            while todo:
                for target in targets.get(todo.pop(), ()):
                    if target not in found:
                        found.add(target)
                        todo.append(target)
            return found

        for register in declared:
            state = scope + marker + "@state:" + register
            driver = graph["state_drivers"].get(state)
            if driver is None:
                continue
            stored, live = reached_from(state), reached_from(driver)
            for local, func_name in logic.submodule_instances.items():
                mux = scope + marker + local
                # Input order: the select, then the two values
                inputs = [
                    ports.get(mux, {}).get(port)
                    for port in parser_state.LogicInstLookupTable[mux].inputs
                ]
                if not func_name.startswith(LOGIC.MUX_LOGIC_NAME) or len(inputs) != 3:
                    continue
                sides = sorted((node in stored) - (node in live) for node in inputs[1:])
                if sides != [-1, 1]:
                    continue
                locations = SYN.TIMING_INSTANCE_SOURCE_LOCATIONS(
                    mux, parser_state, run_context.get("invocation_directory")
                )
                for source in locations["call_sites"][:1]:
                    key = register, source["path"], source["line"]
                    rows[key] = {"register": register, "source": source}
    return [rows[key] for key in sorted(rows)]


def _GRAPH_INTO_STATEFUL_CALLS(root_inst, parser_state, timing_lookup):
    """TIMING_DEPENDENCY_GRAPH with the logic inside stateful calls too, where it
    otherwise stops. Their ports are the same nodes in both graphs."""
    graph = {"edges": [], "barriers": {}, "input_connections": [], "state_drivers": {}}
    todo = [root_inst]
    while todo:
        scope = todo.pop()
        part = TIMING_DEPENDENCY_GRAPH(scope, parser_state, timing_lookup)
        # Only the outermost scope's ports are inputs nothing here drives.
        graph["edges"] += [
            edge
            for edge in part["edges"]
            if scope == root_inst
            or edge[0] != scope + LOGIC.SUBMODULE_MARKER + "@input"
        ]
        graph["input_connections"] += part["input_connections"]
        graph["state_drivers"].update(part["state_drivers"])
        for node, reasons in part["barriers"].items():
            if node in parser_state.LogicInstLookupTable and not (
                set(reasons) - {"state_registers", "feedback"}
            ):
                todo.append(node)
                graph["edges"] += [
                    (scope_output, node)
                    for scope_output in (
                        node + LOGIC.SUBMODULE_MARKER + "@output:" + port
                        for port in parser_state.LogicInstLookupTable[node].outputs
                    )
                ]
            else:
                graph["barriers"][node] = reasons
    return graph


def EARLY_LOGIC(launch, capture, contributions, run_context):
    """Calls and operators between two registers that need nothing but the first
    one's value, so they could run a cycle earlier and be stored beside it.

    launch and capture are SYN.TimingNames records. Returns the field of the
    launch register they read, or None when there are none.
    """
    parser_state = run_context.get("_parser_state")
    table = parser_state.LogicInstLookupTable
    marker = LOGIC.SUBMODULE_MARKER
    root = launch["instance"]
    if launch["state"] is None or root not in table:
        return None
    graph = _GRAPH_INTO_STATEFUL_CALLS(
        root, parser_state, run_context.get("_timing_lookup")
    )
    start = root + marker + "@state:" + launch["state"]
    incoming, outgoing, unknown = {}, {}, set()
    for source, target in graph["edges"]:
        incoming.setdefault(target, []).append(source)
        outgoing.setdefault(source, []).append(target)
    for row in graph["input_connections"]:
        if row["source"] is None:
            # A constant has no node. It can pass through variables first.
            drivers = table[row["instance"].rpartition(marker)[0]].wire_driven_by
            wire = row["driver_wire"]
            while wire in drivers:
                wire = drivers[wire]
            if not wire or not LOGIC.WIRE_IS_CONSTANT(wire):
                unknown.add(row["node"])

    def reached(nodes, edges):
        found, todo = set(nodes), list(nodes)
        while todo:
            for node in edges.get(todo.pop(), ()):
                if node not in found:
                    found.add(node)
                    todo.append(node)
        return found

    if capture["state"] is None:
        ends = [
            row["node"]
            for row in graph["input_connections"]
            if row["instance"] == capture["instance"]
        ]
    else:
        ends = [
            graph["state_drivers"].get(
                f"{capture['instance']}{marker}@state:{capture['state']}"
            )
        ]
    between = reached([start], outgoing) & reached(
        [end for end in ends if end is not None], incoming
    )
    if not between:
        return None

    # What each node depends on: a field path of the launch register, None for
    # constants only, or MIXED for anything else.
    MIXED = "mixed"
    values = {start: ()}

    def combine(rows):
        result = None
        for value in rows:
            if value == MIXED:
                return MIXED
            if value is None or result is None:
                result = value if result is None else result
                continue
            same = 0
            while same < min(len(value), len(result)) and value[same] == result[same]:
                same += 1
            result = value[:same]
        return result

    def field_read(node):
        """The field a constant reference reads out of its one input."""
        parent, _marker, local = node.rpartition(marker)
        tokens = getattr(
            table.get(parent), "ref_submodule_instance_to_ref_toks", {}
        ).get(local, ())
        # Bits of one element are one register to the reader.
        return tuple(token for token in tokens[1:] if isinstance(token, str))

    for wanted in between:
        todo = [wanted]
        while todo:
            node = todo[-1]
            if node in values and values[node] != "open":
                todo.pop()
                continue
            sources = incoming.get(node, ())
            if (
                node in graph["barriers"]
                or node in unknown
                or not (sources or node in table or "@input:" in node)
            ):
                values[node] = MIXED
            elif node not in values:
                values[node] = "open"
                todo += [source for source in sources if source not in values]
                continue
            else:
                # A source still open is a loop through a block's one output.
                value = combine(
                    MIXED if values[source] == "open" else values[source]
                    for source in sources
                )
                if (
                    isinstance(value, tuple)
                    and len(sources) == 1
                    and node in table
                    and table[node].func_name.startswith(
                        LOGIC.CONST_REF_RD_FUNC_NAME_PREFIX
                    )
                ):
                    value += field_read(node)
                values[node] = value
            todo.pop()

    visits = [visit["instance"] for visit in contributions.get("functions") or ()]
    field = tuple(filter(None, launch["field"].split(".")))
    if not field:
        # Some tools name the whole register. The path's first logic says more.
        field = next(
            (values[visit] for visit in visits if isinstance(values.get(visit), tuple)),
            (),
        )
    early = {
        node
        for node in between
        if node in table
        and isinstance(values[node], tuple)
        and values[node][: len(field)] == field
        and not SYN.LOGIC_IS_ZERO_DELAY(table[node], parser_state, True)
    }

    def inside(instance, instances):
        while instance:
            if instance in instances:
                return True
            instance = instance.rpartition(marker)[0]
        return False

    outermost = {
        node for node in early if not inside(node.rpartition(marker)[0], early)
    }
    on_path = {
        node
        for node in outermost
        if any(visit == node or visit.startswith(node + marker) for visit in visits)
    }
    rows = []
    for node in sorted(on_path or outermost):
        logic = table[node]
        sites = SYN.TIMING_INSTANCE_SOURCE_LOCATIONS(
            node, parser_state, run_context.get("invocation_directory")
        )["call_sites"]
        rows.append(
            {
                "instance": node,
                "is_operator": bool(logic.is_c_built_in),
                "source": next(iter(sites), None),
                "output_bits": sum(
                    VHDL.C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(
                        logic.wire_to_c_type[port], parser_state
                    )
                    for port in logic.outputs
                ),
            }
        )
    if not rows:
        return None
    # How many of the path's first steps are in that logic
    first_other = next(
        (index for index, visit in enumerate(visits) if not inside(visit, early)),
        len(visits),
    )
    return {
        "register": {**launch, "field": ".".join(field)},
        "logic": rows,
        "measured_visits": first_other,
    }


def _SCHEDULED_REGISTERS(graph_interval, inst, schedule, parser_state):
    """The registers that a schedule of `inst` places on the routes of an interval, as
    rows by stage: after the calls whose outputs a later stage uses, and inside split
    operators. No rows if both ends of the interval are in one stage."""
    marker = LOGIC.SUBMODULE_MARKER
    logics = parser_state.LogicInstLookupTable
    stages = AUTO_PIPELINE.INSTANCE_STAGES(inst, schedule)

    def stages_of(node):
        """The stage in which a value arrives at this node, and the one it leaves in"""
        call, _, port = node.partition(marker + "@")
        while call != inst and call not in stages:
            call = LOGIC.GET_CONTAINER_INST(call)  # Inside one that was placed whole
        first, last = stages.get(call, (0, schedule.latency))
        if port:
            return (last, last) if port.startswith("output") else (first, first)
        # The node of a call that the graph goes into stands for its outputs
        return (last, last) if logics[call].submodule_instances else (first, last)

    start, end = graph_interval["start_node"], graph_interval["end_node"]
    if stages_of(end)[0] <= stages_of(start)[1]:
        return []
    drivers = {}
    for source, target in graph_interval["path_edges"]:
        drivers.setdefault(target, []).append(source)
    rows = {}
    for source, target in graph_interval["path_edges"]:
        stage = stages_of(source)[1]
        if stage >= stages_of(target)[0]:
            continue
        # An input port only passes on the output that drives it
        outputs = [source]
        for node in outputs:  # Grows in the loop
            if node in logics:
                rows[node] = {"kind": "instance_output", "instance": node, "stage": stage}
            else:
                outputs.extend(drivers.get(node, ()))
    for call in graph_interval["instances"]:
        first, last = stages_of(call)
        if first < last:
            width = RAW_VHDL.GET_LEAF_BIT_WIDTH(logics[call], parser_state)
            rows[call] = {
                "kind": "bit_internal",
                "instance": call,
                "stage": first,
                "bit_width": width,
                "bit_boundaries": RAW_VHDL.GET_EQUAL_WIDTH_BIT_BOUNDARIES(
                    width, last - first
                ),
            }
    return sorted(rows.values(), key=lambda row: (row["stage"], row["instance"]))


def _TIMING_GRAPH_CUT_CANDIDATES(graph_interval, parser_state):
    """The calls on an interval's routes whose outputs the compiler can register"""
    ends = [graph_interval[name] for name in ("start_node", "end_node")]
    logics = parser_state.LogicInstLookupTable
    return [
        inst
        for inst in graph_interval["instances"]
        if inst not in ends
        and logics[inst].delay
        and logics[inst].outputs
        and AUTO_PIPELINE.ADDED_LATENCY_BLOCKER(inst, parser_state) is None
    ]


def _MINIMUM_CUT_SOURCE_SIDE(arcs, source, sink):
    """Return the vertices on the source side of a minimum cut, or None.

    `arcs` holds (tail, head, capacity, reverse capacity) rows, where a None
    capacity can't be cut. None means that no finite cut separates the two.
    """
    residual = {source: [], sink: []}
    for tail, head, capacity, reverse_capacity in arcs:
        forward = residual.setdefault(tail, [])
        backward = residual.setdefault(head, [])
        forward.append([head, capacity, len(backward)])
        backward.append([tail, reverse_capacity, len(forward) - 1])

    while True:
        parents = {source: None}
        queue = collections.deque([source])
        while queue and sink not in parents:
            node = queue.popleft()
            for edge_index, (target, capacity, _reverse) in enumerate(residual[node]):
                if capacity != 0 and target not in parents:
                    parents[target] = (node, edge_index)
                    queue.append(target)
        if sink not in parents:
            return set(parents)
        route = []
        node = sink
        while parents[node] is not None:
            previous, edge_index = parents[node]
            route.append(residual[previous][edge_index])
            node = previous
        finite = [edge[1] for edge in route if edge[1] is not None]
        if not finite:
            return None
        amount = min(finite)
        node = sink
        for edge in route:
            if edge[1] is not None:
                edge[1] -= amount
            reverse = residual[edge[0]][edge[2]]
            if reverse[1] is not None:
                reverse[1] += amount


def TIMING_GRAPH_MINIMUM_CUTSET(graph_interval, candidate_instances):
    """Return a minimum instance-output vertex cut over every represented route."""
    if graph_interval.get("status") != "confirmed_interval" or not candidate_instances:
        return None
    start = graph_interval["start_node"]
    end = graph_interval["end_node"]
    path_nodes = set(graph_interval.get("path_nodes", ()))
    candidates = set(candidate_instances) & path_nodes - {start, end}
    if not candidates:
        return None
    arcs = [
        (("in", node), ("out", node), 1 if node in candidates else None, 0)
        for node in sorted(path_nodes)
    ]
    arcs.extend(
        (("out", source), ("in", target), None, 0)
        for source, target in graph_interval.get("path_edges", ())
    )
    reachable = _MINIMUM_CUT_SOURCE_SIDE(arcs, ("in", start), ("out", end))
    if reachable is None:
        return None
    return (
        sorted(
            node
            for node in candidates
            if ("in", node) in reachable and ("out", node) not in reachable
        )
        or None
    )


def _SINGLE_CROSSING_CUT_ARCS(graph_interval, allowed):
    """Reduce the interval to the cuts that every route crosses exactly once.

    All the drivers of one node must be on the same side of such a cut, and so
    must the input and the output of a node that can't take a register. Merging
    those sides leaves one arc per node in `allowed`. Returns (arcs, side of the
    start, side of the end, {node: its input and output sides}), or None when no
    such cut exists.
    """
    parent = {}

    def find(side):
        parent.setdefault(side, side)
        while parent[side] != side:
            parent[side] = parent[parent[side]]
            side = parent[side]
        return side

    for source, target in graph_interval.get("path_edges", ()):
        parent[find(("out", source))] = find(("in", target))
    for node in graph_interval.get("path_nodes", ()):
        if node not in allowed:
            parent[find(("in", node))] = find(("out", node))
    first = find(("in", graph_interval["start_node"]))
    last = find(("out", graph_interval["end_node"]))
    sides = {
        node: (find(("in", node)), find(("out", node))) for node in sorted(allowed)
    }

    # A register's output can only be on the start side when its input is too.
    # No cut exists when that rule leads from the start back to the end.
    inputs_of = {}
    for before, after in sides.values():
        inputs_of.setdefault(after, []).append(before)
    todo = [first]
    fixed = {first}
    while todo:
        for before in inputs_of.get(todo.pop(), ()):
            if before not in fixed:
                fixed.add(before)
                todo.append(before)
    if last in fixed:
        return None
    arcs = [
        (before, after, 1, None) for before, after in sides.values() if before != after
    ]
    return arcs, first, last, sides


def TIMING_GRAPH_ARRIVAL_ESTIMATE(graph_interval, parser_state, path_evidence=None):
    """Propagate latest known combinational arrivals over every represented route.

    Leaf component measurements price parallel branches independently. Ordered
    steps from the measured path fill a leaf only when no component measurement
    is available. A missing leaf cost makes the complete interval estimate
    unavailable; known partial arrivals are still returned for diagnosis.
    """
    if graph_interval.get("status") != "confirmed_interval":
        return {"status": "unavailable", "reason": "interval_not_confirmed"}

    nodes = set(graph_interval.get("path_nodes", ()))
    start = graph_interval.get("start_node")
    end = graph_interval.get("end_node")
    if start is None or end is None or start not in nodes or end not in nodes:
        return {"status": "unavailable", "reason": "interval_endpoints_missing"}

    outgoing = {node: set() for node in nodes}
    incoming = {node: set() for node in nodes}
    for source, target in graph_interval.get("path_edges", ()):
        if source in nodes and target in nodes:
            outgoing[source].add(target)
            incoming[target].add(source)

    indegree = {node: len(incoming[node]) for node in nodes}
    ready = [node for node, count in indegree.items() if count == 0]
    heapq.heapify(ready)
    topological = []
    while ready:
        node = heapq.heappop(ready)
        topological.append(node)
        for successor in outgoing[node]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                heapq.heappush(ready, successor)
    if len(topological) != len(nodes):
        return {"status": "unavailable", "reason": "dependency_cycle"}

    measured_steps = {}
    if isinstance(path_evidence, dict):
        steps = path_evidence.get("steps")
        attribution = path_evidence.get("attribution") or {}
        attribution_steps = attribution.get("steps") or ()
        contributions = path_evidence.get("contributions") or {}
        components = path_evidence.get("components") or {}
        other_delay = contributions.get("other_delay_ns")
        routing_delay = components.get("routing_ns")
        routing_steps = contributions.get("routing_steps_ns")
        ordered_step_total = contributions.get("ordered_step_total_ns")
        owners_by_index = {}
        if isinstance(steps, list):
            for row in attribution_steps:
                index = row.get("index")
                matches = row.get("match", {}).get("matches", ())
                owners = {
                    match.get("instance")
                    for match in matches
                    if isinstance(match.get("instance"), str)
                }
                if not isinstance(index, int) or index < 0 or index >= len(steps):
                    continue
                owners_by_index.setdefault(index, set()).update(owners)

            candidate_steps = {}
            complete_attribution = True
            for index, step in enumerate(steps):
                kind, delay = SYN.TIMING_STEP(step)
                if kind != "logic" or delay is None:
                    continue
                owners = owners_by_index.get(index, set())
                if len(owners) != 1 or delay < 0.0:
                    complete_attribution = False
                    continue
                owner = next(iter(owners))
                candidate_steps[owner] = candidate_steps.get(owner, 0.0) + float(delay)

            routing_known = routing_delay is not None or routing_steps is not None
            routing_is_zero = not any(
                isinstance(value, (int, float)) and abs(value) > 1e-6
                for value in (routing_delay, routing_steps)
            )
            if (
                contributions.get("status") == "available"
                and isinstance(other_delay, (int, float))
                and abs(other_delay) <= 1e-6
                and routing_known
                and routing_is_zero
                and isinstance(ordered_step_total, (int, float))
                and contributions.get("accounting_status")
                != "attributed_steps_exceed_reported_logic_component"
                and complete_attribution
                and abs(sum(candidate_steps.values()) - ordered_step_total) <= 1e-6
            ):
                measured_steps = candidate_steps

    node_costs = {}
    cost_sources = {}
    unpriced = []
    for node in sorted(nodes - {start, end}):
        logic = parser_state.LogicInstLookupTable.get(node)
        if logic is None:
            node_costs[node] = 0.0
            cost_sources[node] = "graph_wiring"
            continue
        if getattr(logic, "submodule_instances", None):
            node_costs[node] = 0.0
            cost_sources[node] = "expanded_function_boundary"
            continue
        components = getattr(logic, "delay_components", None)
        component_delay = (
            components.get("combinational_delay_ns")
            if isinstance(components, dict)
            else None
        )
        if isinstance(component_delay, (int, float)) and component_delay >= 0.0:
            node_costs[node] = float(component_delay)
            cost_sources[node] = "isolated_combinational_component"
        elif node in measured_steps:
            node_costs[node] = measured_steps[node]
            cost_sources[node] = "ordered_measured_path_steps"
        elif getattr(logic, "delay", None) == 0:
            node_costs[node] = 0.0
            cost_sources[node] = "measured_zero_delay"
        else:
            unpriced.append(node)

    # The measured path can supply an exact leaf cost when the leaf has no
    # isolated component report. Keep routing and endpoint overhead out of it.
    for node in sorted(measured_steps):
        if node in node_costs or node in (start, end):
            continue
        logic = parser_state.LogicInstLookupTable.get(node)
        if logic is not None and not getattr(logic, "submodule_instances", None):
            node_costs[node] = measured_steps[node]
            cost_sources[node] = "ordered_measured_path_steps"
            if node in unpriced:
                unpriced.remove(node)

    for node in (start, end):
        if node in measured_steps:
            node_costs[node] = measured_steps[node]
            cost_sources[node] = "ordered_measured_path_steps"
        elif node in parser_state.LogicInstLookupTable:
            unpriced.append(node)
    unpriced = sorted(set(unpriced))

    arrivals = {start: node_costs.get(start, 0.0)}
    predecessors = {}
    for node in topological:
        if node == start:
            continue
        parent_arrivals = [
            (arrivals[parent], parent)
            for parent in incoming[node]
            if parent in arrivals
        ]
        if not parent_arrivals or node in unpriced:
            continue
        arrival, parent = max(parent_arrivals, key=lambda item: (item[0], item[1]))
        arrivals[node] = arrival + node_costs.get(node, 0.0)
        predecessors[node] = parent

    missing_on_route = sorted(node for node in unpriced if node in nodes)
    if end not in arrivals:
        return {
            "status": "unavailable",
            "reason": "arrival_unresolved",
            "known_latest_arrivals_ns": arrivals,
            "unpriced_instances": missing_on_route,
            "cost_sources": cost_sources,
        }
    route = [end]
    while route[-1] != start:
        parent = predecessors.get(route[-1])
        if parent is None:
            route = []
            break
        route.append(parent)
    route.reverse()
    return {
        "status": "unavailable" if missing_on_route else "available",
        "reason": "unpriced_parallel_route" if missing_on_route else None,
        "total_combinational_delay_ns": arrivals[end],
        "latest_arrivals_ns": arrivals,
        "critical_route": route,
        "node_delays_ns": node_costs,
        "cost_sources": cost_sources,
        "unpriced_instances": missing_on_route,
        "dependency_model": "latest_arrival_over_all_represented_routes",
    }


def TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET(
    graph_interval, candidate_instances, arrival_estimate, stage_overhead_ns=0.0
):
    """Find the best one-cycle output cut surface in a priced interval.

    Every route crosses exactly one proposed boundary. Among those surfaces it
    minimizes the worst stage delay, then the number of registered instance
    outputs. A cut's worst stage is the largest of its nodes' own scores, so
    a binary search finds the lowest score limit that still allows a cut, and
    one minimum cut below that limit gives the fewest registers.
    """
    if arrival_estimate.get("status") != "available":
        return None
    if graph_interval.get("status") != "confirmed_interval":
        return None
    start = graph_interval["start_node"]
    end = graph_interval["end_node"]
    nodes = set(graph_interval.get("path_nodes", ()))
    candidates = set(candidate_instances) & nodes - {start, end}
    if not candidates:
        return None
    overhead = float(stage_overhead_ns)
    arrivals = arrival_estimate["latest_arrivals_ns"]
    outgoing = {node: set() for node in nodes}
    for source, target in graph_interval.get("path_edges", ()):
        if source in nodes and target in nodes:
            outgoing[source].add(target)

    # Longest suffix delay starts after a node's output, matching the physical
    # semantics of an instance-output register placed at that node.
    suffix = {end: 0.0}
    reverse_topological = list(reversed(list(arrivals)))
    for node in reverse_topological:
        if node == end:
            continue
        choices = [
            arrival_estimate["node_delays_ns"].get(successor, 0.0) + suffix[successor]
            for successor in outgoing[node]
            if successor in suffix
        ]
        if choices:
            suffix[node] = max(choices)
    if any(node not in suffix for node in candidates):
        return None

    scores = {
        node: max(arrivals[node], suffix[node]) + overhead
        for node in candidates
        if node in arrivals
    }
    candidates &= set(scores)
    if not candidates:
        return None

    def cut_arcs(limit):
        return _SINGLE_CROSSING_CUT_ARCS(
            graph_interval, {node for node in candidates if scores[node] <= limit}
        )

    limits = sorted(set(scores.values()))
    if cut_arcs(limits[-1]) is None:
        return None
    low, high = 0, len(limits) - 1
    while low < high:
        middle = (low + high) // 2
        if cut_arcs(limits[middle]) is None:
            low = middle + 1
        else:
            high = middle
    arcs, first, last, sides = cut_arcs(limits[low])
    reachable = _MINIMUM_CUT_SOURCE_SIDE(arcs, first, last)
    best_cutset = sorted(
        node
        for node, (before, after) in sides.items()
        if before in reachable and after not in reachable
    )
    stage_delays = [
        max(arrivals[node] for node in best_cutset) + overhead,
        max(suffix[node] for node in best_cutset) + overhead,
    ]
    return {
        "status": "available",
        "cut_instances": best_cutset,
        "added_cycles": 1,
        "stage_delays_ns": stage_delays,
        "worst_stage_ns": max(stage_delays, default=0.0),
        "registered_output_count": len(best_cutset),
        "alignment_required": False,
        "ranking": "fewest_added_cycles_then_lowest_worst_stage",
    }


def TIMING_GRAPH_PLACEMENT_STAGE_ESTIMATE(
    graph_interval, placement_instances, arrival_estimate, stage_overhead_ns=0.0
):
    """Evaluate a complete output-placement set over all represented routes."""
    if arrival_estimate.get("status") != "available":
        return {
            "status": "unavailable",
            "reason": arrival_estimate.get("reason", "arrival_cost_unknown"),
        }
    if graph_interval.get("status") != "confirmed_interval":
        return {"status": "unavailable", "reason": "interval_not_confirmed"}
    start = graph_interval["start_node"]
    end = graph_interval["end_node"]
    nodes = set(graph_interval.get("path_nodes", ()))
    selected = set(placement_instances) & nodes - {start, end}
    if not selected:
        return {"status": "unavailable", "reason": "no_output_placements"}

    outgoing = {node: set() for node in nodes}
    incoming = {node: set() for node in nodes}
    for source, target in graph_interval.get("path_edges", ()):
        if source in nodes and target in nodes:
            outgoing[source].add(target)
            incoming[target].add(source)
    reachable = {start}
    todo = [start]
    while todo:
        node = todo.pop()
        if node in selected:
            continue
        for successor in outgoing[node]:
            if successor not in reachable:
                reachable.add(successor)
                todo.append(successor)
    if end in reachable:
        return {"status": "unavailable", "reason": "placements_leave_a_route_uncut"}

    latest = arrival_estimate["latest_arrivals_ns"]
    node_delays = arrival_estimate["node_delays_ns"]
    cost_sources = arrival_estimate["cost_sources"]
    topological = list(latest)
    stage_states = {start: {0: (node_delays.get(start, 0.0), False)}}
    completed = {}
    alignment_required = False
    overhead = float(stage_overhead_ns)

    for node in topological:
        if node == start:
            continue
        merged = {}
        parent_stage_sets = []
        for parent in incoming[node]:
            parent_states = stage_states.get(parent, {})
            if parent_states:
                parent_stage_sets.append(set(parent_states))
            for stage, (arrival, has_work) in parent_states.items():
                candidate = (arrival + node_delays.get(node, 0.0), has_work)
                previous = merged.get(stage)
                if previous is None:
                    merged[stage] = candidate
                else:
                    merged[stage] = (
                        max(previous[0], candidate[0]),
                        previous[1] or candidate[1],
                    )
        if not merged:
            continue
        if len(set().union(*parent_stage_sets)) > 1:
            alignment_required = True
        has_node_work = cost_sources.get(node) not in (
            None,
            "graph_wiring",
            "expanded_function_boundary",
        )
        merged = {
            stage: (arrival, has_work or has_node_work)
            for stage, (arrival, has_work) in merged.items()
        }
        if node in selected:
            if len(merged) > 1:
                alignment_required = True
            next_states = {}
            for stage, (arrival, has_work) in merged.items():
                if has_work:
                    completed[stage] = max(
                        completed.get(stage, 0.0), arrival + overhead
                    )
                next_stage = stage + 1
                previous = next_states.get(next_stage)
                if previous is None or previous[0] < 0.0:
                    next_states[next_stage] = (0.0, False)
            stage_states[node] = next_states
        else:
            stage_states[node] = merged

    final_states = stage_states.get(end, {})
    if not final_states:
        return {"status": "unavailable", "reason": "placement_route_unresolved"}
    if len(final_states) > 1:
        alignment_required = True
    for stage, (arrival, has_work) in final_states.items():
        if has_work:
            completed[stage] = max(completed.get(stage, 0.0), arrival + overhead)
    stage_delays = [completed[stage] for stage in sorted(completed)]
    return {
        "status": "available",
        "added_cycles": max(final_states),
        "stage_delays_ns": stage_delays,
        "worst_stage_ns": max(stage_delays, default=0.0),
        "cut_instances": sorted(selected),
        "alignment_required": alignment_required,
        "ranking": "latest_arrivals_over_all_represented_routes",
    }


def TIMING_GRAPH_RANK_PLACEMENT_SETS(
    graph_interval,
    placement_sets,
    arrival_estimate,
    stage_overhead_ns=0.0,
    target_period_ns=None,
):
    """Rank target-meeting output cuts before costlier or slower alternatives."""
    ranked = []
    seen = set()
    for candidate in placement_sets:
        instances = tuple(sorted(set(candidate.get("instances", ()))))
        if not instances or instances in seen:
            continue
        seen.add(instances)
        estimate = TIMING_GRAPH_PLACEMENT_STAGE_ESTIMATE(
            graph_interval, instances, arrival_estimate, stage_overhead_ns
        )
        if estimate.get("status") != "available":
            continue
        estimate["target_period_ns"] = target_period_ns
        estimate["meets_target"] = (
            None
            if not isinstance(target_period_ns, (int, float))
            else not estimate["alignment_required"]
            and estimate["worst_stage_ns"] <= target_period_ns
        )
        ranked.append(
            {
                **estimate,
                "candidate_kind": candidate.get("kind", "output_cutset"),
                "cut_instances": list(instances),
            }
        )
    ranked.sort(
        key=lambda estimate: (
            0 if estimate["meets_target"] is not False else 1,
            estimate["added_cycles"],
            estimate["worst_stage_ns"],
            len(estimate["cut_instances"]),
            estimate["cut_instances"],
        )
    )
    return ranked


def MEASURED_PATH_STAGE_DELAYS_NS(path_evidence, registers, stage_overhead_ns):
    """Price ordered measured path increments across registers (_SCHEDULED_REGISTERS)
    after known instance outputs. A stage's launch and setup are 0 if unknown."""

    def unavailable(reason):
        return {
            "status": "unavailable",
            "reason": reason,
            "scope": "measured_path_only",
            "stage_delays_ns": None,
        }

    steps = path_evidence.get("steps")
    if not isinstance(steps, list) or not steps:
        return unavailable("ordered_steps_unavailable")
    contributions = path_evidence.get("contributions") or {}
    if contributions.get("status") != "available":
        return unavailable("path_contributions_unavailable")
    other_delay = contributions.get("other_delay_ns")
    if not isinstance(other_delay, (int, float)) or abs(other_delay) > 1e-6:
        return unavailable("unattributed_path_delay")
    components = path_evidence.get("components") or {}
    routing_delay = components.get("routing_ns")
    routing_steps = contributions.get("routing_steps_ns")
    if routing_delay is None and routing_steps is None:
        return unavailable("routing_delay_unknown")
    if any(
        isinstance(value, (int, float)) and abs(value) > 1e-6
        for value in (routing_delay, routing_steps)
    ):
        return unavailable("routing_delay_not_assigned_to_stages")
    if not stage_overhead_ns:
        return unavailable("launch_setup_overhead_unknown")

    attribution = path_evidence.get("attribution") or {}
    attributed_owners = {}
    for row in attribution.get("steps", ()):
        index = row.get("index")
        matches = row.get("match", {}).get("matches", ())
        owners = attributed_owners.setdefault(index, set())
        owners.update(
            match["instance"]
            for match in matches
            if isinstance(match.get("instance"), str)
        )

    ordered = []
    for index, item in enumerate(steps):
        kind, delay = SYN.TIMING_STEP(item)
        if delay is None:
            continue
        if kind == "routing" and abs(delay) > 1e-6:
            return unavailable("routing_delay_not_assigned_to_stages")
        if kind != "logic":
            continue
        owners = attributed_owners.get(index, set())
        if len(owners) != 1:
            return unavailable("ordered_step_instance_attribution_ambiguous")
        ordered.append((index, float(delay), next(iter(owners))))
    if not ordered:
        return unavailable("no_attributed_logic_steps")
    step_total = sum(delay for _index, delay, _owner in ordered)
    reported_step_total = contributions.get("ordered_step_total_ns")
    if not isinstance(reported_step_total, (int, float)) or not math.isclose(
        step_total, reported_step_total, rel_tol=0.0, abs_tol=1e-6
    ):
        return unavailable("ordered_step_accounting_mismatch")

    marker = LOGIC.SUBMODULE_MARKER
    boundary_indices = {}
    for register in registers:
        if register["kind"] != "instance_output":
            return unavailable("internal_split_bit_alignment_unknown")
        instance = register["instance"]
        matching_indices = [
            index
            for index, _delay, owner in ordered
            if owner == instance or owner.startswith(instance + marker)
        ]
        if not matching_indices:
            return unavailable("placement_not_present_in_measured_steps")
        boundary_index = max(matching_indices)
        if boundary_index in boundary_indices:
            return unavailable("nested_placements_share_unresolved_step")
        boundary_indices[boundary_index] = instance

    stage_delays = []
    current_ns = 0.0
    for index, delay, _owner in ordered:
        current_ns += delay
        if index in boundary_indices:
            stage_delays.append(current_ns + stage_overhead_ns)
            current_ns = 0.0
    if current_ns > 0.0:
        stage_delays.append(current_ns + stage_overhead_ns)
    return {
        "status": "available",
        "scope": "measured_path_only",
        "stage_delays_ns": stage_delays,
        "cut_instances": [
            boundary_indices[index] for index in sorted(boundary_indices)
        ],
        "ordered_step_total_ns": step_total,
        "contribution_accounting": contributions.get("accounting_status"),
    }


def _TIMING_GRAPH_AUTO_PIPELINE_ROOTS(graph_interval, parser_state):
    """Find tagged AUTO_PIPELINE children on a confirmed graph interval."""
    marker = LOGIC.SUBMODULE_MARKER
    table = getattr(parser_state, "LogicInstLookupTable", {})
    roots = set()
    for instance in graph_interval.get("instances", ()):
        if marker not in instance:
            continue
        parent, local = instance.rsplit(marker, 1)
        parent_logic = table.get(parent)
        if local in getattr(parent_logic, "sub_inst_to_auto_pipeline_latency", {}):
            roots.add(instance)
    return sorted(roots, key=lambda item: (item.count(marker), item))


def TIMING_ADVICE_INPUTS(evidence):
    """The part of one path's evidence that cut advice reads.

    The bits of a bus differ in pin and net names but seldom in this, so paths
    between the same instances with equal inputs share one advice record. The
    advice code gets only this, so it can't depend on anything left out.
    """
    steps = evidence.get("steps")
    if isinstance(steps, list):
        steps = [SYN.TIMING_STEP_INPUTS(step) for step in steps]
    owners = []
    for row in (evidence.get("attribution") or {}).get("steps", ()):
        instances = {
            match.get("instance") for match in row.get("match", {}).get("matches", ())
        }
        matches = [
            {"instance": instance}
            for instance in sorted(i for i in instances if isinstance(i, str))
        ]
        owners.append({"index": row.get("index"), "match": {"matches": matches}})
    contributions = evidence.get("contributions") or {}
    kept = {
        key: contributions.get(key)
        for key in (
            "status",
            "accounting_status",
            "other_delay_ns",
            "routing_steps_ns",
            "ordered_step_total_ns",
        )
    }
    kept["functions"] = [
        {"instance": visit["instance"], "function": visit.get("function")}
        for visit in contributions.get("functions") or ()
    ]
    return {
        "steps": steps,
        "attribution": {"steps": owners},
        "contributions": kept,
        "components": {
            "routing_ns": (evidence.get("components") or {}).get("routing_ns")
        },
    }


def ANALYZE_TIMING_EVIDENCE(paths, run_context, serialized_paths):
    """Return read-only cut advice for failing, same-clock setup paths.

    This runs after synthesis through SYN's public callback. It schedules the
    function around a path for the path's goal, as AUTO_PIPELINE would. It runs no
    tool, and never edits live timing parameters or sweep state. Paths with the same
    endpoint instances, goal and TIMING_ADVICE_INPUTS get the same record object.
    """
    parser_state = run_context.get("_parser_state")
    lookup = run_context.get("_timing_lookup")
    if parser_state is None or lookup is None:
        return None
    # SYN passes the raw paths in precisely the order used for the JSON rows.
    if run_context.get("measured_instance") is not None:
        return {}
    advice_by_index = {}
    first_with_inputs = {}
    same_advice = {}  # path index -> the index whose advice it shares
    params = run_context.get("_multimain_params")
    mcp_groups = None
    graph_by_root = {}
    intervals = {}
    schedulers = {}

    def graph_interval_for(root, start, end):
        key = root, start, end
        if key not in intervals:
            if root not in graph_by_root:
                graph_by_root[root] = TIMING_DEPENDENCY_GRAPH(
                    root, parser_state, lookup
                )
            intervals[key] = TIMING_GRAPH_INTERVAL(
                root, start, end, parser_state, graph=graph_by_root[root]
            )
        return graph_by_root[root], intervals[key]

    def scheduler_for(root):
        """Of an instance that was timed and can take registers, else None"""
        if root not in schedulers:
            logic = parser_state.LogicInstLookupTable[root]
            schedulers[root] = None
            if (
                logic.delay
                and AUTO_PIPELINE.ADDED_LATENCY_BLOCKER(root, parser_state) is None
            ):
                schedulers[root] = AUTO_PIPELINE.PipelineScheduler(
                    logic.func_name, parser_state, run_tool=False
                )
        return schedulers[root]

    for index, (path, evidence) in enumerate(zip(paths, serialized_paths, strict=True)):
        timing = evidence.get("timing", {})
        check = timing.get("check")
        if check not in (None, "setup") or timing.get("cycles") not in (None, 1):
            continue
        domain = SYN.TIMING_CLOCK_TARGET(
            run_context, evidence.get("clock"), getattr(path, "tool_clock_name", None)
        )
        target_mhz = domain.get("target_mhz") if domain else None
        if target_mhz is None or target_mhz <= 0:
            continue
        target_period_ns = 1000.0 / target_mhz
        slack = timing.get("slack_ns")
        delay = timing.get("delay_ns")
        if (slack is not None and slack >= 0) or (
            slack is None and (delay is None or delay <= target_period_ns)
        ):
            continue
        if getattr(path, "clock_relationship", None) not in (
            None,
            "same_clock",
            "same",
        ):
            continue

        # A one-cycle seed may still be a tagged multi-cycle path. Respect
        # the same endpoint pins and exception membership as the sweep.
        if getattr(params, "auto_multi_cycle_ncycles", None):
            if mcp_groups is None:
                mcp_groups = AUTO_MULTI_CYCLE.COLLECT_AUTO_MULTI_CYCLE_GROUPS(
                    parser_state
                )
            if (
                AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT(
                    path, mcp_groups, parser_state, params
                )
                is not None
            ):
                continue
        start = getattr(path, "start_cell_name", None) or getattr(
            path, "start_reg_name", None
        )
        end = getattr(path, "end_cell_name", None) or getattr(
            path, "end_reg_name", None
        )
        start_aliases = list(getattr(path, "start_aliases", ()) or ())
        end_aliases = list(getattr(path, "end_aliases", ()) or ())

        class _PathEndpoints:
            start_reg_name = start
            end_reg_name = end
            netlist_resources = tuple(start_aliases + end_aliases)

        try:
            by_main = SYN.PATH_CELLS_BY_MAIN(
                _PathEndpoints(), parser_state, lookup, diagnostic=True
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            continue

        def endpoint_owner(main, row, endpoint_names):
            state_nodes = {
                main
                + LOGIC.SUBMODULE_MARKER
                + "@"
                + ("state" if state["kind"] == "state_register" else state["kind"])
                + ":"
                + state["wire"]
                for state in row.get("state_aliases", ())
                if state["name"] in endpoint_names
            }
            if len(state_nodes) == 1:
                return next(iter(state_nodes))
            if state_nodes:
                return None
            owners = {
                owner
                for name, owner in row["cells"]
                if name in endpoint_names and owner is not None
            }
            if not owners:
                return None
            deepest = [
                owner
                for owner in owners
                if not any(
                    other != owner and other.startswith(owner + LOGIC.SUBMODULE_MARKER)
                    for other in owners
                )
            ]
            return deepest[0] if len(deepest) == 1 else None

        start_names = {start, *start_aliases}
        end_names = {end, *end_aliases}
        owner_pairs = []
        for main, row in sorted(by_main.items()):
            start_owner = endpoint_owner(main, row, start_names)
            end_owner = endpoint_owner(main, row, end_names)
            if start_owner is not None and end_owner is not None:
                owner_pairs.append((main, start_owner, end_owner))
        if len(owner_pairs) != 1:
            continue

        marker = LOGIC.SUBMODULE_MARKER
        main, start_owner, end_owner = owner_pairs[0]
        inputs = TIMING_ADVICE_INPUTS(evidence)
        key = (
            main,
            start_owner,
            end_owner,
            target_period_ns,
            json.dumps(inputs, sort_keys=True),
        )
        first = first_with_inputs.setdefault(key, index)
        if first != index:
            same_advice[index] = first
            continue
        common = []
        for left, right in zip(start_owner.split(marker), end_owner.split(marker)):
            if left != right:
                break
            common.append(left)
        root = marker.join(common)
        if root not in parser_state.LogicInstLookupTable:
            root = main
        graph, graph_interval = graph_interval_for(root, start_owner, end_owner)
        if graph_interval["status"] != "confirmed_interval":
            bypasses = _MEASURED_MUX_BYPASSES(
                root,
                graph,
                start_owner,
                end_owner,
                inputs,
                parser_state,
                run_context.get("invocation_directory"),
            )
            advice_by_index[index] = {
                "status": "graph_interval_unresolved",
                "root_instance": root,
                "stopped_by": _TRACE_STOPS(
                    root,
                    graph,
                    start_owner,
                    end_owner,
                    inputs,
                    run_context.get("_timing_names"),
                ),
                "target_period_ns": target_period_ns,
                "graph_interval": graph_interval,
                "bypass_analysis": "graph_supported_candidate"
                if bypasses
                else "not_established",
                "bypass_candidates": bypasses,
            }
            continue
        path_root = root
        measured_path_graph = graph
        measured_path_graph_interval = graph_interval
        analysis_scope = "measured_interval"
        measured_mux_instances = {
            visit["instance"]
            for visit in (evidence.get("contributions") or {}).get("functions") or ()
            if (visit.get("function") or "").startswith(LOGIC.MUX_LOGIC_NAME)
        }
        bypass_candidates = TIMING_GRAPH_BYPASS_CANDIDATES(
            graph_interval,
            parser_state,
            run_context.get("invocation_directory"),
            graph=graph,
            measured_mux_instances=measured_mux_instances,
        )

        def connected_inputs_for(instance):
            return [
                connection
                for connection in graph_interval.get("input_connections", ())
                if connection.get("instance") == instance
            ]

        scheduler = scheduler_for(root)
        if scheduler is None:
            timed_regions = []
            for region in _TIMING_GRAPH_AUTO_PIPELINE_ROOTS(
                measured_path_graph_interval, parser_state
            ):
                region_scheduler = scheduler_for(region)
                if region_scheduler is None:
                    continue
                region_graph, region_interval = graph_interval_for(
                    region, region, region
                )
                if region_interval.get("status") == "confirmed_interval":
                    timed_regions.append(
                        (region, region_graph, region_interval, region_scheduler)
                    )
            selected_region = None
            if len(timed_regions) == 1:
                selected_region = timed_regions[0]
            elif len(timed_regions) > 1:
                outermost = timed_regions[0][0]
                if all(
                    region == outermost
                    or region.startswith(outermost + LOGIC.SUBMODULE_MARKER)
                    for region, _graph, _interval, _scheduler in timed_regions
                ):
                    selected_region = timed_regions[0]
            if selected_region is not None:
                root, graph, graph_interval, scheduler = selected_region
                analysis_scope = "automatic_pipeline_region"
                bypass_candidates = TIMING_GRAPH_BYPASS_CANDIDATES(
                    graph_interval,
                    parser_state,
                    run_context.get("invocation_directory"),
                    graph=graph,
                    measured_mux_instances=measured_mux_instances,
                )
            else:
                advice_by_index[index] = {
                    "status": (
                        "multiple_auto_pipeline_regions"
                        if timed_regions
                        else "cannot_take_registers"
                    ),
                    "path_root_instance": path_root,
                    "target_period_ns": target_period_ns,
                    "graph_interval": measured_path_graph_interval,
                    "candidate_region_instances": [
                        region
                        for region, _graph, _interval, _scheduler in timed_regions
                    ],
                    "bypass_analysis": (
                        "graph_supported_candidate"
                        if bypass_candidates
                        else "not_established"
                    ),
                    "bypass_candidates": bypass_candidates,
                }
                continue
        try:
            schedule = scheduler.at_budget(target_period_ns)
        except (KeyError, TypeError, ValueError, RuntimeError) as error:
            advice_by_index[index] = {
                "status": "planner_unavailable",
                "reason": error.__class__.__name__,
                "root_instance": root,
                "path_root_instance": path_root,
                "analysis_scope": analysis_scope,
                "target_period_ns": target_period_ns,
                "graph_interval": graph_interval,
                "measured_path_graph_interval": measured_path_graph_interval,
                "bypass_analysis": (
                    "graph_supported_candidate"
                    if bypass_candidates
                    else "not_established"
                ),
                "bypass_candidates": bypass_candidates,
            }
            continue
        stage_delays_ns = [ns for ns, _operator in schedule.longest_paths]
        predicted_ns, slowest_operator = schedule.longest_path()
        stage_overhead_ns = sum(
            SYN.LEAST_LAUNCH_AND_SETUP_NS(scheduler.delays.functions, parser_state)
        )
        cut_candidates = _TIMING_GRAPH_CUT_CANDIDATES(graph_interval, parser_state)
        registers = _SCHEDULED_REGISTERS(graph_interval, root, schedule, parser_state)
        if not registers:
            minimum_cutset = TIMING_GRAPH_MINIMUM_CUTSET(graph_interval, cut_candidates)
            graph_arrivals = TIMING_GRAPH_ARRIVAL_ESTIMATE(
                graph_interval, parser_state, inputs
            )
            ranked_cutset = TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET(
                graph_interval, cut_candidates, graph_arrivals, stage_overhead_ns
            )
            graph_candidate_sets = []
            if ranked_cutset is not None:
                graph_candidate_sets.append(
                    {
                        "kind": "best_single_stage_cutset",
                        "instances": ranked_cutset["cut_instances"],
                    }
                )
            if minimum_cutset:
                graph_candidate_sets.append(
                    {"kind": "minimum_boundary_cutset", "instances": minimum_cutset}
                )
            graph_candidate_ranking = TIMING_GRAPH_RANK_PLACEMENT_SETS(
                graph_interval,
                graph_candidate_sets,
                graph_arrivals,
                stage_overhead_ns,
                target_period_ns,
            )
            graph_cutset_stage_estimate = (
                graph_candidate_ranking[0]
                if graph_candidate_ranking
                else {"status": "unavailable", "reason": "no_priced_cutset"}
            )
            if graph_candidate_ranking:
                minimum_cutset = graph_candidate_ranking[0]["cut_instances"]
            if minimum_cutset:
                measured_cut_estimate = MEASURED_PATH_STAGE_DELAYS_NS(
                    inputs,
                    [
                        {"kind": "instance_output", "instance": instance}
                        for instance in minimum_cutset
                    ],
                    stage_overhead_ns,
                )
                estimate_available = measured_cut_estimate["status"] == "available"
                graph_estimate_available = (
                    graph_cutset_stage_estimate["status"] == "available"
                )
                graph_meets_target = None
                if (
                    graph_estimate_available
                    and not graph_cutset_stage_estimate["alignment_required"]
                ):
                    graph_meets_target = (
                        graph_cutset_stage_estimate["worst_stage_ns"]
                        <= target_period_ns
                    )
                elif not graph_estimate_available and estimate_available:
                    graph_meets_target = (
                        max(measured_cut_estimate["stage_delays_ns"], default=0.0)
                        <= target_period_ns
                    )
                remaining_bottleneck = None
                if (
                    graph_estimate_available
                    and graph_cutset_stage_estimate["worst_stage_ns"] > target_period_ns
                ):
                    remaining_bottleneck = graph_cutset_stage_estimate["worst_stage_ns"]
                elif (
                    not graph_estimate_available
                    and estimate_available
                    and max(measured_cut_estimate["stage_delays_ns"], default=0.0)
                    > target_period_ns
                ):
                    remaining_bottleneck = max(
                        measured_cut_estimate["stage_delays_ns"], default=0.0
                    )
                advice_by_index[index] = {
                    "status": (
                        "graph_cutset_all_routes_estimate"
                        if graph_estimate_available
                        else "graph_cutset_measured_path_estimate"
                        if estimate_available
                        else "graph_cutset_cost_unknown"
                    ),
                    "root_instance": root,
                    "path_root_instance": path_root,
                    "analysis_scope": analysis_scope,
                    "target_period_ns": target_period_ns,
                    "graph_interval": graph_interval,
                    "measured_path_graph_interval": measured_path_graph_interval,
                    "minimum_added_boundaries": len(minimum_cutset),
                    "added_cycles": (
                        graph_cutset_stage_estimate["added_cycles"]
                        if graph_estimate_available
                        else None
                    ),
                    "minimum_graph_cutset": [
                        {
                            "instance": instance,
                            "function": parser_state.LogicInstLookupTable[
                                instance
                            ].func_name,
                            "source": SYN.TIMING_INSTANCE_SOURCE_LOCATIONS(
                                instance,
                                parser_state,
                                run_context.get("invocation_directory"),
                            ),
                            "affected_outputs": list(
                                getattr(
                                    parser_state.LogicInstLookupTable[instance],
                                    "outputs",
                                    (),
                                )
                                or ()
                            ),
                            "connected_inputs": connected_inputs_for(instance),
                            "alignment_review_required": True,
                            "stage_delay_ns": (
                                graph_cutset_stage_estimate["worst_stage_ns"]
                                if graph_estimate_available
                                else None
                            ),
                            "designer_review_required": True,
                        }
                        for instance in minimum_cutset
                    ],
                    "graph_arrival_estimate": graph_arrivals,
                    "graph_ranked_cutset": ranked_cutset,
                    "graph_candidate_ranking": graph_candidate_ranking,
                    "graph_cutset_stage_estimate": graph_cutset_stage_estimate,
                    "alignment_review_required": (
                        graph_cutset_stage_estimate.get("alignment_required", True)
                    ),
                    "planner_predicted_root_stage_ns": predicted_ns,
                    "measured_path_stage_estimate": measured_cut_estimate,
                    "measured_path_meets_target": graph_meets_target,
                    "remaining_bottleneck_ns": remaining_bottleneck,
                    "prediction_scope": (
                        "all_represented_routes_latest_arrival"
                        if graph_estimate_available
                        else "measured_path_only"
                        if estimate_available
                        else "graph_cutset_found_but_interval_cost_unknown"
                    ),
                    "bypass_analysis": (
                        "graph_supported_candidate"
                        if bypass_candidates
                        else "not_established"
                    ),
                    "bypass_candidates": bypass_candidates,
                }
                continue
            advice_by_index[index] = {
                "status": "planner_candidates_do_not_cut_measured_interval",
                "root_instance": root,
                "path_root_instance": path_root,
                "analysis_scope": analysis_scope,
                "target_period_ns": target_period_ns,
                "graph_interval": graph_interval,
                "measured_path_graph_interval": measured_path_graph_interval,
                "planner_predicted_root_stage_ns": predicted_ns,
                "bypass_analysis": (
                    "graph_supported_candidate"
                    if bypass_candidates
                    else "not_established"
                ),
                "bypass_candidates": bypass_candidates,
            }
            continue
        placement_rows = []
        for register in registers:
            instance = register["instance"]
            logic = parser_state.LogicInstLookupTable[instance]
            placement_rows.append(
                {
                    **register,
                    "function": logic.func_name,
                    "affected_outputs": list(logic.outputs),
                    "connected_inputs": connected_inputs_for(instance),
                    "alignment_review_required": True,
                    "source": SYN.TIMING_INSTANCE_SOURCE_LOCATIONS(
                        instance, parser_state, run_context.get("invocation_directory")
                    ),
                    "designer_review_required": True,
                }
            )
        measured_path_stage_estimate = MEASURED_PATH_STAGE_DELAYS_NS(
            inputs, registers, stage_overhead_ns
        )
        graph_arrivals = TIMING_GRAPH_ARRIVAL_ESTIMATE(
            graph_interval, parser_state, inputs
        )
        measured_interval_arrivals = TIMING_GRAPH_ARRIVAL_ESTIMATE(
            measured_path_graph_interval, parser_state, inputs
        )
        planner_output_instances = sorted(
            register["instance"]
            for register in registers
            if register["kind"] == "instance_output"
        )
        measured_interval_stage_estimate = TIMING_GRAPH_PLACEMENT_STAGE_ESTIMATE(
            measured_path_graph_interval,
            planner_output_instances,
            measured_interval_arrivals,
            stage_overhead_ns,
        )
        graph_candidate_sets = []
        if planner_output_instances:
            graph_candidate_sets.append(
                {
                    "kind": "planner_output_placements",
                    "instances": planner_output_instances,
                }
            )
        ranked_single_stage = TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET(
            graph_interval, cut_candidates, graph_arrivals, stage_overhead_ns
        )
        if ranked_single_stage is not None:
            graph_candidate_sets.append(
                {
                    "kind": "best_single_stage_cutset",
                    "instances": ranked_single_stage["cut_instances"],
                }
            )
        graph_candidate_ranking = TIMING_GRAPH_RANK_PLACEMENT_SETS(
            graph_interval,
            graph_candidate_sets,
            graph_arrivals,
            stage_overhead_ns,
            target_period_ns,
        )
        planner_graph_stage_estimate = next(
            (
                candidate
                for candidate in graph_candidate_ranking
                if candidate["candidate_kind"] == "planner_output_placements"
            ),
            {"status": "unavailable", "reason": "planner_output_cost_unknown"},
        )
        if measured_interval_stage_estimate.get("status") == "available":
            prediction_scope = "measured_interval_all_routes_latest_arrival"
        elif analysis_scope == "automatic_pipeline_region":
            prediction_scope = (
                "automatic_pipeline_region_planner_estimate_"
                "surrounding_logic_unpriced"
            )
        elif measured_path_stage_estimate.get("status") == "available":
            prediction_scope = "measured_path_only"
        else:
            prediction_scope = "graph_cutset_found_but_interval_cost_unknown"
        bottleneck = LOGIC.SUBMODULE_MARKER.join((root,) + slowest_operator)
        advice_by_index[index] = {
            "status": "graph_interval_planner_estimate",
            "root_instance": root,
            "path_root_instance": path_root,
            "analysis_scope": analysis_scope,
            "target_period_ns": target_period_ns,
            "graph_interval": graph_interval,
            "measured_path_graph_interval": measured_path_graph_interval,
            "planner_predicted_root_stage_ns": predicted_ns,
            "planner_stage_delays_ns": stage_delays_ns,
            "prediction_scope": prediction_scope,
            "graph_arrival_estimate": graph_arrivals,
            "measured_interval_arrival_estimate": measured_interval_arrivals,
            "measured_interval_stage_estimate": measured_interval_stage_estimate,
            "graph_candidate_ranking": graph_candidate_ranking,
            "recommended_graph_candidate": (
                graph_candidate_ranking[0] if graph_candidate_ranking else None
            ),
            "planner_graph_stage_estimate": planner_graph_stage_estimate,
            "measured_path_stage_estimate": measured_path_stage_estimate,
            "measured_path_meets_target": (
                measured_interval_stage_estimate["worst_stage_ns"] <= target_period_ns
                if measured_interval_stage_estimate.get("status") == "available"
                and not measured_interval_stage_estimate.get("alignment_required")
                else max(measured_path_stage_estimate["stage_delays_ns"], default=0.0)
                <= target_period_ns
                if measured_path_stage_estimate["status"] == "available"
                and analysis_scope != "automatic_pipeline_region"
                else None
            ),
            "planner_added_stage_boundary_count": schedule.latency,
            "added_cut_count": len(registers),
            "placements": placement_rows,
            "bottleneck": (
                {
                    "instance": bottleneck,
                    "function": parser_state.LogicInstLookupTable[bottleneck].func_name,
                    "floor_ns": predicted_ns,
                }
                if predicted_ns > target_period_ns
                else None
            ),
            "bypass_analysis": (
                "graph_supported_candidate" if bypass_candidates else "not_established"
            ),
            "bypass_candidates": bypass_candidates,
            "assumptions": [
                "AUTO_PIPELINE's schedule of the measured operator delays",
                "one target clock and same-clock setup path",
                "parallel/control alignment requires designer review",
                "memory request, state update, and protocol semantics are not inferred; MUX bypass candidates require designer review",
            ],
        }
    for index, first in same_advice.items():
        if first in advice_by_index:
            advice_by_index[index] = advice_by_index[first]
    return advice_by_index


def PIPELINE_PLACEMENT_FINGERPRINT(placements_by_subtree, locks=None):
    """Return a deterministic identity for one realized physical schedule.

    Mini-sweep boundary banks are physical registers too.  They must be in
    the identity or a ``--continue``/in-process dedupe can mistake an
    output-only serial schedule for the historical both-I/O schedule.
    """
    fields = []
    for subtree_root, placements in sorted(placements_by_subtree.items()):
        fields.append(subtree_root)
        fields.extend(sorted(placements))
    if locks:
        fields.append("--mini-sweep-locks--")
        for inst_path, lock in sorted(locks.items()):
            fields.append(inst_path)
            fields.append(
                json.dumps(lock.to_dict(), sort_keys=True, separators=(",", ":"))
            )
    return hashlib.sha256("\n".join(fields).encode("utf-8")).hexdigest()


def SUMMARIZE_SUBTREE_PIPELINE(
    main_inst, subtrees, TimingParamsLookupTable, parser_state
):
    """Describe how many slices the sweep built into a
    main's cut subtrees, and where.

    A main's own GET_TOTAL_LATENCY only counts registers on its *monolithic*
    (non-decoupled) input-to-output path: a flow-controlled/AUTO_PIPELINE
    submodule reports latency 0 to its container by design
    (GET_SUBMODULE_LATENCY), so its stages are invisible there. Reporting only
    the main latency (0 for a pure stream) or only the deepest single instance
    (one block_step, not the whole chacha pipeline) both understate the depth.

    So walk the subtrees and add up every decoupled region's own
    latency alongside the monolithic part:
      monolithic  = slices inserted directly into the cut subtree roots
                    (the disjoint maximal sliceable regions - a pure-comb main
                    is its own subtree; unlabeled naturally-pipelinable logic is
                    sliced here too). A subtree root's own latency already
                    excludes any decoupled child it contains.
      regions     = func_name -> {count, latency, total} for each decoupled
                    (auto-pipeline-tagged) region instance carrying latency
      total_stages= monolithic + sum of every decoupled region instance's
                    latency = total slices inserted for the
                    main (== input-to-output depth when the regions sit in
                    series, as in a stream pipeline)
    Returns (monolithic, regions, total_stages)."""
    marker = LOGIC.SUBMODULE_MARKER
    # Cut subtrees are disjoint maximal sliceable subtrees, so summing their
    # own latencies never double counts. (A decoupled child inside a subtree
    # root reports 0 to it and is added separately below.)
    monolithic = sum(
        TimingParamsLookupTable[d].GET_TOTAL_LATENCY(
            parser_state, TimingParamsLookupTable
        )
        for d in subtrees
    )

    def in_subtree(inst):
        return any(inst == d or inst.startswith(d + marker) for d in subtrees)

    regions = {}
    for inst_name, logic in parser_state.LogicInstLookupTable.items():
        if not logic.sub_inst_to_auto_pipeline_latency:
            continue
        if not in_subtree(inst_name):
            continue
        for local_sub in logic.sub_inst_to_auto_pipeline_latency:
            sub_inst = inst_name + marker + local_sub
            sub_timing_params = TimingParamsLookupTable.get(sub_inst)
            if sub_timing_params is None:
                continue
            latency = sub_timing_params.GET_TOTAL_LATENCY(
                parser_state, TimingParamsLookupTable
            )
            if latency <= 0:
                continue
            sub_func = parser_state.LogicInstLookupTable[sub_inst].func_name
            region = regions.setdefault(
                sub_func, {"count": 0, "latency": latency, "total": 0}
            )
            region["count"] += 1
            region["latency"] = max(region["latency"], latency)
            region["total"] += latency

    total_stages = monolithic + sum(r["total"] for r in regions.values())
    return monolithic, regions, total_stages


def GET_SUBTREE_PIPELINE_STAGES(plan, TimingParamsLookupTable, parser_state):
    # NOTE despite the name (kept for call-site compatibility), this returns
    # total SLICES built into the plan's subtrees, not comb-region
    # pipeline stage count (= slices + 1) - the physically meaningful
    # "how deep did this get pipelined" number - see
    # SUMMARIZE_SUBTREE_PIPELINE for why the main's own latency alone is
    # not it. Callers that
    # report a "pipeline_stages" figure to the user must add 1 themselves
    # (see the sweep iteration print/history entry).
    _monolithic, _regions, total_stages = SUMMARIZE_SUBTREE_PIPELINE(
        plan.main_inst, plan.subtrees, TimingParamsLookupTable, parser_state
    )
    return total_stages


def PRINT_PIPELINE_DEPTH_SUMMARY(parser_state, TimingParamsLookupTable):
    """Print, for every main, how deeply the FINAL emitted design was
    auto-pipelined: total slices and the decoupled regions
    that carry them. Runs at 'Writing Results' on the actually-written table,
    so it reflects the design as built regardless of which path produced it -
    a full sweep, an AUTO_PIPELINE confirmation pass, or the coarse sweep - and
    picks up any deepening the pin-and-confirm re-elaboration introduced.
    Recomputes each main's cut subtrees (path-independent). Mains with nothing
    auto-pipelinable are noted in one line each."""
    printed_header = False
    for main_inst in parser_state.main_mhz:
        main_logic = parser_state.LogicInstLookupTable[main_inst]
        main_func = main_logic.func_name
        # Zero-delay mains (FUNC_WIRES rewiring, bit manipulation, clock
        # crossing, ...) carry no pipeline - omit them so the summary isn't
        # buried under dozens of pmod-wire "connect" mains.
        if SYN.LOGIC_IS_ZERO_DELAY(main_logic, parser_state, allow_none_delay=True):
            continue
        subtrees, monolithic, regions, total_stages = MAIN_PIPELINE_DEPTH(
            main_inst, parser_state, TimingParamsLookupTable
        )
        if not printed_header:
            print("[sweep] Pipeline depth summary:", flush=True)
            printed_header = True
        if len(subtrees) == 0:
            print(
                f"[sweep]   {main_func}: not auto-pipelined "
                "(nothing sliceable; meets its goal as written if at all)",
                flush=True,
            )
            continue
        print(
            f"[sweep]   {main_func}: {total_stages} slice(s) total "
            f"({total_stages + 1} pipeline stages: comb regions separated by "
            "those slices)",
            flush=True,
        )
        if monolithic > 0 and regions:
            print(
                f"[sweep]     {monolithic} in the subtree's own (monolithic) pipeline",
                flush=True,
            )
        for region_func in sorted(regions):
            r = regions[region_func]
            lat_str = (
                f"{r['latency']}"
                if r["total"] == r["latency"] * r["count"]
                else f"up to {r['latency']}"
            )
            print(
                f"[sweep]     {region_func}: {lat_str} clk(s) deep "
                f"x {r['count']} instance(s) = {r['total']} stage(s)",
                flush=True,
            )
        if regions:
            print(
                "[sweep]     (decoupled regions above sum to the end-to-end "
                "pipeline depth when in series, as in a stream pipeline)",
                flush=True,
            )


# An AUTO_PIPELINE region whose measured delay, split evenly over its built
# stages, still exceeds this many clock periods cannot be what met timing
# (WARN_UNTIMED_REGIONS)
UNTIMED_REGION_PERIODS = 1.25


def WARN_UNTIMED_REGIONS(parser_state, multimain_timing_params):
    """One warning per AUTO_PIPELINE region whose MAIN met timing at a depth the
    region's own measured delay rules out: even split evenly over its built
    stages it needs over UNTIMED_REGION_PERIODS clock periods per stage. The
    synthesized design then never timed the region's paths: synthesis removed
    its logic (constant inputs, unused outputs) or left it between unconstrained
    ports. The met result says nothing about it, and the sweep may have removed
    stages it needs. Estimated delays are skipped, and builds without a sweep
    (--comb) leave regions unpipelined on purpose. Returns {warned key: its
    MAIN instance}: the latency memory remembers none of them
    (BUILD_LATENCY_PIECES)."""
    import pypeline

    if pypeline.AUTO_PIPELINE_BUILD_MODE() != "sweep":
        return {}
    tpl = multimain_timing_params.TimingParamsLookupTable
    failing = {
        failure[0]
        for failure in getattr(multimain_timing_params, "sweep_timing_failures", None) or []
    }
    warned = {}
    for inst, logic in sorted(parser_state.LogicInstLookupTable.items()):
        for local_sub, key in sorted((logic.sub_inst_to_auto_pipeline_key or {}).items()):
            if key is None or key in warned or AUTO_PIPELINE._PINNED_AUTO_FSM_UNIT(logic, local_sub):
                continue
            sub_inst = inst + LOGIC.SUBMODULE_MARKER + local_sub
            region = parser_state.LogicInstLookupTable.get(sub_inst)
            params = tpl.get(sub_inst)
            main = sub_inst.split(LOGIC.SUBMODULE_MARKER)[0]
            mhz = parser_state.main_mhz.get(main)
            if (
                region is None
                or params is None
                or region.delay is None
                or region.delay_is_estimated
                or not mhz
                or main in failing
            ):
                continue
            period_ns = 1000.0 / mhz
            delay_ns = region.delay / SYN.DELAY_UNIT_MULT
            stages = params.GET_TOTAL_LATENCY(parser_state, tpl) + 1
            if delay_ns / stages <= UNTIMED_REGION_PERIODS * period_ns:
                continue
            warned[key] = main
            print(
                f"[sweep] WARNING: AUTO_PIPELINE {key} met {mhz} MHz with {stages} "
                f"pipeline stage(s), but its measured delay of {delay_ns:.1f} ns needs "
                f"about {math.ceil(delay_ns / period_ns)} stages. Synthesis never timed its "
                "paths: it removed the logic (constant inputs, unused outputs) or "
                "left it between unconstrained ports, so this result says nothing "
                "about it, and the latency memory will not remember it. Build a top "
                "that drives and uses it through real ports.",
                flush=True,
            )
    return warned


def PRINT_TIMING_FAILURES(parser_state, multimain_timing_params) -> bool:
    """Print one ERROR line per main that missed its timing goal, a global
    instance's or FIFO's MAIN named by its declaration (MAIN_DISPLAY_NAME), or per
    clock whose late path belongs to no main (FINAL_RUN_MEETS_TIMING).
    Returns True if any failure was reported, so the caller can decide
    whether to fail the build -- results are still written for debugging
    either way."""
    timing_failures = getattr(multimain_timing_params, "sweep_timing_failures", None)
    if not timing_failures:
        return False
    print(
        "================== TIMING NOT MET ================================",
        flush=True,
    )
    for main_func_name, goal_mhz, achieved_mhz, why in timing_failures:
        main_func_name = MAIN_DISPLAY_NAME(main_func_name, parser_state)
        achieved_str = (
            f"{achieved_mhz:.2f} MHz" if achieved_mhz is not None else "unknown"
        )
        if why == "device_over_capacity":
            print(
                f"ERROR: DOES NOT FIT: {main_func_name} met its {goal_mhz:.2f} MHz "
                f"goal ({achieved_str}) only in an over-capacity netlist, which "
                "does not establish device timing",
                flush=True,
            )
            continue
        print(
            f"ERROR: TIMING NOT MET: {main_func_name} achieved {achieved_str} "
            f"vs {goal_mhz:.2f} MHz goal ({why})",
            flush=True,
        )
    print(
        "Results were written for debugging; skipping simulation/bitstream.",
        flush=True,
    )
    return True


def MAIN_PIPELINE_DEPTH(main_inst, parser_state, TimingParamsLookupTable):
    """(subtrees, monolithic, regions, total_slices) for one main as built by
    TimingParamsLookupTable. Shared by the printed depth summary and the
    sweep_history.json final record so the two can never disagree. A main
    with nothing cuttable returns no subtrees and zero slices."""
    subtrees = AUTO_PIPELINE.COLLECT_CUT_SUBTREES(main_inst, parser_state)
    if len(subtrees) == 0:
        return subtrees, 0, {}, 0
    monolithic, regions, total_stages = SUMMARIZE_SUBTREE_PIPELINE(
        main_inst, subtrees, TimingParamsLookupTable, parser_state
    )
    return subtrees, monolithic, regions, total_stages


# ─────────────────────────────────────────────
# sweep_history.json
# ─────────────────────────────────────────────
# Per-main iteration records plus a "final" record describing the design
# actually built. The iteration log alone cannot say what a build achieved:
# an assumed-met final iteration (no path report named the main), a restored
# best/met snapshot and a pin-and-confirm confirmation run are all not "the
# last iteration".

SWEEP_HISTORY_SCHEMA_VERSION = 4
STOP_ON_OVER_CAPACITY = False
SYNTHESIS_OBSERVATIONS = []
CARRIED_LOCKS = {}
# Module level, not on a plan or MultiMainTimingParams: the AUTO_PIPELINE
# pin-and-confirm loop re-parses the design and builds fresh timing params
# between passes, and a fallback sweep's iterations must not erase an earlier
# pass's.
# main func name -> {"goal_mhz": float | None, "iterations": [record, ...]}
SWEEP_HISTORY = {}
# main func name -> outcome of whichever run last decided that main
SWEEP_OUTCOMES = {}
# Numbers each deciding run (planned sweep, confirmation run, coarse sweep)
SWEEP_HISTORY_RUN = 0


def NEXT_SWEEP_HISTORY_RUN():
    global SWEEP_HISTORY_RUN
    SWEEP_HISTORY_RUN += 1
    return SWEEP_HISTORY_RUN


def RECORD_SWEEP_ITERATION(main_func_name, goal_mhz, record):
    """Append one iteration record and return it with its "run" and "index"
    (position in the main's iterations list -- unique even where the measured
    fallback re-uses iteration numbers)."""
    entry = SWEEP_HISTORY.setdefault(
        main_func_name, {"goal_mhz": goal_mhz, "iterations": []}
    )
    entry["goal_mhz"] = goal_mhz
    record = dict(record)
    record.setdefault("run", SWEEP_HISTORY_RUN)
    record["index"] = len(entry["iterations"])
    entry["iterations"].append(record)
    return record


def RECORD_SWEEP_OUTCOME(main_func_name, goal_mhz, source, record=None, **fields):
    """Set one main's outcome. source: planned_sweep / confirmation_run /
    as_written / coarse_sweep / no_sweep. record: the iteration record the
    built result came from (None when there is none), supplying run/iter/
    iteration_index and the achieved MHz. Later runs overwrite earlier ones."""
    outcome = {"source": source, "goal_mhz": goal_mhz, "run": SWEEP_HISTORY_RUN}
    if record is not None:
        outcome.update(
            run=record.get("run"),
            iter=record.get("iter"),
            iteration_index=record.get("index"),
            achieved_mhz=record.get("achieved_mhz"),
            input_signature=record.get("input_signature"),
            implementation_signature=record.get("implementation_signature"),
            observation_origin=record.get("observation_origin"),
        )
    outcome.update(fields)
    SWEEP_OUTCOMES[main_func_name] = outcome
    return outcome


def BUILD_FINAL_MAIN_RECORD(goal_mhz, outcome, failure, depth, fit_status=None):
    """One main's sweep_history.json "final" record (pure).

    outcome     its SWEEP_OUTCOMES entry, or None if no run recorded one
    failure     its (name, goal_mhz, achieved_mhz, why) sweep_timing_failures
                tuple, or None. That list gates the build's exit code, so it --
                not the outcome -- decides a failed verdict.
    depth       {"auto_pipelined", "slices_built", "pipeline_stages"} read off
                the final table, or None
    fit_status  the retained observation's utilization status, or None. An
                over-capacity netlist's timing is never a pass: a main that
                would otherwise be met is met=False (device_over_capacity).

    A main that met its goal without any path report naming it never had an
    MHz measured: achieved_mhz stays None and the goal is only a lower bound
    (mhz_is_lower_bound / lower_bound_mhz), never the fmax."""
    rest = dict(outcome or {})
    source = rest.pop("source", None)
    rest.pop("goal_mhz", None)
    achieved_mhz = rest.pop("achieved_mhz", None)
    failure_reason = None
    if failure is not None:
        met = None if failure[3] == "unknown_in_retained_snapshot" else False
        met_basis = "unknown_in_retained_snapshot" if met is None else "timing_failure"
        if failure[3] == "device_over_capacity":
            met_basis = "device_over_capacity"
        failure_reason = failure[3]
        if failure[2] is not None:
            achieved_mhz = round(failure[2], 3)
    elif goal_mhz is None:
        met = None
        met_basis = "no_goal"
    elif source is None or source in ("no_sweep", "comb"):
        # "comb" builds the design as written with no added pipelining, so
        # like --no_sweep they never verified the goal -- claiming "met"
        # because nothing failed would read as a passing timing result.
        met = None
        met_basis = "unverified"
    elif achieved_mhz is not None:
        met = True
        met_basis = "measured"
    else:
        met = True
        met_basis = "no_failing_path_reported"
    if met is True and fit_status == "over_capacity":
        met = False
        met_basis = failure_reason = "device_over_capacity"
    lower_bound = met is True and achieved_mhz is None
    final = {
        "met": met,
        "achieved_mhz": achieved_mhz,
        "mhz_is_lower_bound": lower_bound,
        "lower_bound_mhz": goal_mhz if lower_bound else None,
        "met_basis": met_basis,
        "source": source,
        "run": rest.pop("run", None),
        "iter": rest.pop("iter", None),
        "iteration_index": rest.pop("iteration_index", None),
        "failure_reason": failure_reason,
    }
    final.update(depth or {})
    final.update(rest)
    return final


def WRITE_SWEEP_HISTORY(parser_state, multimain_timing_params, build_complete):
    """Write <out_dir>/<top>/sweep_history.json (SWEEP_HISTORY_SCHEMA_VERSION).

    Runs that decide mains write it provisionally (build_complete=False) so a
    build that dies later still leaves its data; WRITE_SWEEP_RESULTS rewrites
    it at 'Writing Results' (build_complete=True) against the final table and the
    final sweep_timing_failures. Writes nothing when no run recorded anything
    (--comb characterization builds). Returns the written document."""
    if not SWEEP_HISTORY and not SWEEP_OUTCOMES and not SYNTHESIS_OBSERVATIONS:
        return None
    failures = {
        failure[0]: failure
        for failure in (
            getattr(multimain_timing_params, "sweep_timing_failures", None) or []
        )
    }
    tpl = multimain_timing_params.TimingParamsLookupTable
    retained = (
        RETAINED_OBSERVATION(parser_state, multimain_timing_params)
        if SYNTHESIS_OBSERVATIONS
        else None
    )
    # Only the built implementation's own observation says whether it fits; a
    # newer log of another implementation says nothing about it.
    fit_status = retained["utilization"]["status"] if retained else "unknown"
    mains = {}
    for main_inst in parser_state.main_mhz:
        main_logic = parser_state.LogicInstLookupTable[main_inst]
        main_func_name = main_logic.func_name
        goal_mhz = SYN.GET_TARGET_MHZ(main_inst, parser_state)
        recorded = (
            main_func_name in SWEEP_HISTORY
            or main_func_name in SWEEP_OUTCOMES
            or main_func_name in failures
        )
        zero_delay = SYN.LOGIC_IS_ZERO_DELAY(
            main_logic, parser_state, allow_none_delay=True
        )
        if not recorded and (goal_mhz is None or zero_delay):
            continue
        depth = None
        if not zero_delay and main_inst in tpl:
            subtrees, _mono, _regions, total_stages = MAIN_PIPELINE_DEPTH(
                main_inst, parser_state, tpl
            )
            if subtrees:
                depth = {
                    "auto_pipelined": True,
                    "slices_built": total_stages,
                    "pipeline_stages": total_stages + 1,
                }
            else:
                depth = {
                    "auto_pipelined": False,
                    "slices_built": None,
                    "pipeline_stages": None,
                }
        final_record = BUILD_FINAL_MAIN_RECORD(
            goal_mhz,
            SWEEP_OUTCOMES.get(main_func_name),
            failures.get(main_func_name),
            depth,
            fit_status,
        )
        if retained and retained.get("timing_reports"):
            final_record["timing_reports"] = retained["timing_reports"]
        mains[main_func_name] = {
            "goal_mhz": goal_mhz,
            "iterations": SWEEP_HISTORY.get(main_func_name, {}).get("iterations", []),
            "final": final_record,
        }
    doc = {
        "schema_version": SWEEP_HISTORY_SCHEMA_VERSION,
        "build_complete": build_complete,
        "stop_on_over_capacity": STOP_ON_OVER_CAPACITY,
        "observations": SYNTHESIS_OBSERVATIONS,
        "selected_timing_reports": (
            retained.get("timing_reports") if retained else None
        ),
        "fit_status": fit_status,
        "mains": mains,
    }
    if SYNTHESIS_OBSERVATIONS:
        doc["synthesis_cost"] = {
            "observations": len(SYNTHESIS_OBSERVATIONS),
            "new_backend_launches": sum(
                o["cache_hit"] is False for o in SYNTHESIS_OBSERVATIONS
            ),
            "cache_reads": sum(o["cache_hit"] is True for o in SYNTHESIS_OBSERVATIONS),
            "unknown_cache_origin": sum(
                o["cache_hit"] is None for o in SYNTHESIS_OBSERVATIONS
            ),
            "distinct_implementations": len(
                {o["implementation_signature"] for o in SYNTHESIS_OBSERVATIONS}
            ),
            "estimated_registers_added_without_prior_failure": sum(
                sum(o.get("register_growth_without_prior_failure", {}).values())
                for o in SYNTHESIS_OBSERVATIONS
            ),
        }
        doc["retained_observation"] = retained
    auto_multi_cycle = getattr(
        multimain_timing_params, "auto_multi_cycle_ncycles", None
    )
    if auto_multi_cycle:
        doc["auto_multi_cycle_ncycles"] = dict(auto_multi_cycle)
    import AUTO_PIPELINE

    if AUTO_PIPELINE.LATENCY_PASS_RECORDS:
        # Schema 4: the bottom-up values each pin-and-confirm pass read, built
        # and where they were read (AUTO_PIPELINE.RECORD_LATENCY_PASS)
        doc["latency_passes"] = AUTO_PIPELINE.LATENCY_PASS_RECORDS
    if AUTO_PIPELINE.RAM_COLLECT(parser_state):
        doc["auto_pipeline_rams"] = AUTO_PIPELINE.RAM_REPORT_PLANS(parser_state)
        doc["auto_pipeline_ram_iterations"] = getattr(
            multimain_timing_params, "auto_pipeline_ram_history", []
        )
    try:
        out_dir = os.path.join(SYN.SYN_OUTPUT_DIRECTORY, SYN.TOP_LEVEL_MODULE)
        os.makedirs(out_dir, exist_ok=True)
        history_path = os.path.join(out_dir, "sweep_history.json")
        with open(history_path, "w") as f:
            json.dump(doc, f, indent=1)
    except Exception as e:
        print("[sweep] Could not write sweep history:", e)
        return None
    print(f"[sweep] History: {history_path}", flush=True)
    return doc


# ─────────────────────────────────────────────
# Latency memory: starting latencies from past builds and hints files
# ─────────────────────────────────────────────
# Reuse independently matched pieces; every reused implementation is synthesized.
# Hints are unconditional starts. Memory is resolved after the normal parse,
# before synthesis. Independent pieces need one re-parse; dependencies may
# require more, always with already matched served values.
LATENCY_MEMORY_SCHEMA_VERSION = 3
LATENCY_PROFILE_FILE = "latency_profile.json"
LATENCY_MEMORY_FILE = "latency_memory.json"
LATENCY_MEMORY_KINDS = ("AUTO_PIPELINE", "AUTO_MULTI_CYCLE")
LATENCY_PIECE_KINDS = LATENCY_MEMORY_KINDS + ("lock", "main")
# (digest, goal) variants kept per piece file, newest last
LATENCY_MEMORY_MAX_ENTRIES = 16
# Set by the pipelinec driver: False for --no_latency_memory or
# PYPELINEC_INTERNAL_NO_LATENCY_MEMORY=1 (the test suite's default)
LATENCY_MEMORY_ENABLED = True
# (kind, key) -> (value, source) the final parse applied, for the profile
LATENCY_SEEDS_USED = {}
# (kind, key) -> the matched depth/count piece RESOLVE_LATENCY_MEMORY served
LATENCY_MEMORY_SELECTED = {}
# MAIN func name -> its matched implementation piece (TRY_LATENCY_MEMORY_REPLAY)
LATENCY_MEMORY_MAIN_REPLAYS = {}
# key -> count/depth required as a floor by a selected lower-goal piece
LATENCY_MEMORY_MCP_FLOORS = {}
LATENCY_MEMORY_AP_FLOORS = {}
# (MAIN func, locked func, goal) -> depth of a lower-goal mini-sweep lock
MINISWEEP_LOCK_HINTS = {}
# (path, mtime, size) -> parsed pieces: one read per file per build
_LATENCY_MEMORY_READ_CACHE = {}
# Why MAIN replay was skipped, printed once (RAM plan search and AUTO_FSM
# call the sweep once per candidate or schedule)
_LATENCY_MEMORY_REPLAY_SKIPS = set()


def LATENCY_MEMORY_STORE_PATH(tool, part, kind, key):
    """Shared library pieces, independent of the build's output directory."""
    if SYN.SYNTHESIS_STORE_DIR is None:
        return None
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    # A tool with no part (pyrtl) shares one "none" directory, as AUTO_FSM's
    # store does
    return os.path.join(
        SYN.SYNTHESIS_STORE_DIR,
        "latency",
        f"v{LATENCY_MEMORY_SCHEMA_VERSION}",
        tool,
        SYN.PART_CACHE_DIR_NAME(part or "none"),
        kind,
        digest + ".json",
    )


def READ_LATENCY_TABLE(path):
    """({(kind, key): entry}, metadata) from a latency_profile.json, a
    latency_memory.json or a hand-written hints file
    ({"AUTO_PIPELINE": {key: N}, "AUTO_MULTI_CYCLE": {key: N}}). Every entry
    has an int "latency". Raises ValueError on anything malformed."""
    with open(path) as f:
        doc = json.load(f)
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: expected a JSON object")
    meta = {k: doc.get(k) for k in ("part", "tool")}
    rows = []
    if "entries" in doc:  # a latency_profile.json
        for entry in doc["entries"]:
            rows.append((entry.get("kind"), entry.get("key"), dict(entry)))
    else:
        unknown = set(doc) - set(LATENCY_MEMORY_KINDS) - {
            "schema_version",
            "part",
            "tool",
            "out_dir",
        }
        if unknown:
            raise ValueError(
                f"{path}: unknown section(s) {sorted(unknown)}; expected "
                f"{list(LATENCY_MEMORY_KINDS)}"
            )
        for kind in LATENCY_MEMORY_KINDS:
            section = doc.get(kind) or {}
            if not isinstance(section, dict):
                raise ValueError(f"{path}: {kind} must map tag keys to latencies")
            for key, value in section.items():
                entry = dict(value) if isinstance(value, dict) else {"latency": value}
                rows.append((kind, key, entry))
    table = {}
    for kind, key, entry in rows:
        latency = entry.get("latency")
        low = 1 if kind == "AUTO_MULTI_CYCLE" else 0
        if kind not in LATENCY_MEMORY_KINDS or not isinstance(key, str):
            raise ValueError(f"{path}: bad entry {kind!r} {key!r}")
        if not isinstance(latency, int) or isinstance(latency, bool) or latency < low:
            raise ValueError(
                f"{path}: {kind} {key}: latency must be an int >= {low}, got {latency!r}"
            )
        table[(kind, key)] = entry
    return table, meta


def _seed_source_text(where, entry, meta):
    parts = []
    goal, achieved = entry.get("goal_mhz"), entry.get("achieved_mhz")
    if achieved is not None and goal is not None:
        parts.append(f"met {achieved:g} MHz at a {goal:g} MHz goal")
    elif goal is not None:
        parts.append(f"met a {goal:g} MHz goal")
    target = "/".join(str(x) for x in (meta.get("part"), meta.get("tool")) if x)
    if target:
        parts.append(target)
    return where + (": " + ", ".join(parts) if parts else "")


def LOAD_LATENCY_SEEDS(out_dir, hints_files):
    """Hints only for the first parse; memory needs resolved identities/goals.

    Copied latency_profile.json files have exactly the same unconditional
    starting-value meaning as hand-written hints and start_latency=.
    """
    seeds = {}
    LATENCY_MEMORY_SELECTED.clear()
    LATENCY_MEMORY_MAIN_REPLAYS.clear()
    _LATENCY_MEMORY_REPLAY_SKIPS.clear()
    LATENCY_MEMORY_MCP_FLOORS.clear()
    LATENCY_MEMORY_AP_FLOORS.clear()
    MINISWEEP_LOCK_HINTS.clear()
    _LATENCY_MEMORY_READ_CACHE.clear()
    LATENCY_SEEDS_USED.clear()
    for path in hints_files or ():
        try:
            table, _meta = READ_LATENCY_TABLE(path)
        except (OSError, ValueError) as e:
            sys.exit(f"ERROR: --latency_hints {path}: {e}")
        for pair, entry in table.items():
            seeds[pair] = (entry["latency"], f"hints {os.path.basename(path)}")
    return seeds


def INSTALL_LATENCY_HINTS(src_file, hints_files):
    """Before a build's first parse: a synthesizing build of a .py design starts
    its AUTO_PIPELINE / AUTO_MULTI_CYCLE tags from the --latency_hints files
    (LOAD_LATENCY_SEEDS). Matching memory pieces are selected later
    (APPLY_LATENCY_MEMORY), once part, tool, goals and zero-clock hardware
    digests are known. Returns the installed seeds ({} for any other build)."""
    import pypeline

    if src_file.endswith(".py") and pypeline.AUTO_PIPELINE_BUILD_MODE() == "sweep":
        seeds = LOAD_LATENCY_SEEDS(SYN.SYN_OUTPUT_DIRECTORY, hints_files)
        pypeline.SET_LATENCY_SEEDS(seeds)
        return seeds
    if hints_files:
        print(
            "NOTE: --latency_hints only applies to synthesizing builds of Pypeline "
            "designs; ignored.",
            flush=True,
        )
    return {}


def PRINT_LATENCY_SEEDS(part=None, tool=None):
    import pypeline

    applied = pypeline.LATENCY_SEEDS_APPLIED()
    LATENCY_SEEDS_USED.clear()
    LATENCY_SEEDS_USED.update(applied)
    for (kind, key), (value, source) in sorted(applied.items()):
        print(f"[latency memory] {kind} {key}: starts at {value} ({source})", flush=True)
    hints = [u for u in pypeline.LATENCY_SEEDS_UNUSED() if u[3].startswith("hints ")]
    if hints:
        print(f"NOTE: {len(hints)} latency hint(s) matched no AUTO_PIPELINE / "
              "AUTO_MULTI_CYCLE in this build that takes a starting latency "
              "(not in this configuration, renamed, removed or fixed): "
              + ", ".join(f"{key} ({source})" for _kind, key, _value, source in hints),
              flush=True)


def LATENCY_SUBTREE_DIGESTS(parser_state):
    """SHA-256 of (function, SHA-256 of zero-clock VHDL), per subtree.

    Render zero-clock text independently of synthesized ancestor files. Inline
    VHDL functions/expressions use their zero-clock declarations/connections.
    No synthesis or delay estimate participates in this identity.
    """
    cached = getattr(parser_state, "_latency_subtree_digests", None)
    if cached is not None:
        return cached
    table = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
    hashes = {}
    for name in sorted(parser_state.FuncToInstances):
        inst = sorted(parser_state.FuncToInstances[name])[0]
        logic = parser_state.FuncLogicLookupTable[name]
        if logic.is_vhdl_func:
            text = VHDL.RENDER_TEXT(VHDL.GET_VHDL_FUNC_DECL(
                inst, logic, parser_state, table[inst]), parser_state)
        elif logic.is_vhdl_expr:
            parent = LOGIC.GET_CONTAINER_INST(inst)
            local = inst[len(parent + LOGIC.SUBMODULE_MARKER):]
            text = VHDL.RENDER_TEXT(VHDL.GET_VHDL_EXPR_ENTITY_CONNECTION_TEXT(
                logic, local, parent, parser_state.LogicInstLookupTable[parent],
                table, parser_state), parser_state)
        else:
            text = VHDL.WRITE_LOGIC_ENTITY(inst, logic, SYN.SYN_OUTPUT_DIRECTORY,
                                          parser_state, table, return_text=True)
        hashes[name] = hashlib.sha256(text.encode()).hexdigest()
    result = {}
    for name in hashes:
        values = [(child, hashes[child]) for child in SUBTREE_FUNCTIONS(name, parser_state)]
        result[name] = hashlib.sha256(json.dumps(values).encode()).hexdigest()
    parser_state._latency_subtree_digests = result
    return result


def _latency_piece_identities(parser_state):
    digests = LATENCY_SUBTREE_DIGESTS(parser_state)
    identities = {}
    for key, main, constraint, callee in _auto_pipeline_tag_instances(parser_state):
        pair = ("AUTO_PIPELINE", key)
        item = identities.setdefault(pair, {"digest": digests[callee], "mains": set(),
                                           "cap": constraint.max_latency if constraint else None})
        if item["digest"] != digests[callee]:
            item["digest"] = None  # ambiguous tag: never reuse
        item["mains"].add(main)
    for key, group in AUTO_MULTI_CYCLE.COLLECT_AUTO_MULTI_CYCLE_GROUPS(parser_state).items():
        if group.constraint.is_fixed():
            continue
        identities[("AUTO_MULTI_CYCLE", key)] = {
            "digest": AUTO_MULTI_CYCLE.MCP_SHAPE(group, parser_state,
                                                function_digest=lambda n: digests[n]),
            "cap": group.constraint.upper_bound(),
            "mains": {i.split(LOGIC.SUBMODULE_MARKER)[0] for i, _s, _e in group.paths}}
    for main in parser_state.main_mhz:
        name = parser_state.LogicInstLookupTable[main].func_name
        identities[("main", name)] = {"digest": digests[name], "mains": {main}}
    for item in identities.values():
        goals = [SYN.GET_TARGET_MHZ(m, parser_state) for m in item["mains"]]
        item["goal_mhz"] = min(goals) if goals and all(g is not None for g in goals) else None
    return identities


def _read_latency_pieces(path):
    if path is None or not os.path.isfile(path):
        return []
    try:
        stat = os.stat(path)
    except OSError:
        return []
    cache_key = (path, stat.st_mtime_ns, stat.st_size)
    if cache_key in _LATENCY_MEMORY_READ_CACHE:
        return _LATENCY_MEMORY_READ_CACHE[cache_key]
    try:
        with open(path) as f:
            doc = json.load(f)
        if doc.get("schema_version") != LATENCY_MEMORY_SCHEMA_VERSION:
            return []  # Deliberately invalidated: older ones hold other placements
        entries = doc["pieces"]
        if not isinstance(entries, list) or any(not isinstance(e, dict) for e in entries):
            raise ValueError("pieces must be a list of objects")
        entries = [e for e in entries if e.get("kind") in LATENCY_PIECE_KINDS
                   and all(isinstance(e.get(k), str) for k in ("key", "digest", "part", "tool"))
                   and isinstance(e.get("goal_mhz"), (int, float)) and not isinstance(e["goal_mhz"], bool)
                   and math.isfinite(e["goal_mhz"]) and e["goal_mhz"] > 0]
        _LATENCY_MEMORY_READ_CACHE[cache_key] = entries
        return entries
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"NOTE: ignoring unreadable latency memory {path}: {e}", flush=True)
        return []


def SELECT_LATENCY_PIECE(entries, kind, key, digest, goal, part, tool, excluded=()):
    """Current goal first, else highest lower goal; never a higher goal."""
    if digest is None or goal is None:
        return None
    matches = [e for e in entries
               if e.get("kind") == kind and e.get("key") == key
               and e.get("digest") == digest and e.get("part") == part
               and e.get("tool") == tool
               and (kind, key, digest, e.get("goal_mhz")) not in excluded
               and isinstance(e.get("goal_mhz"), (int, float))
               and not isinstance(e["goal_mhz"], bool)
               and 0 < e["goal_mhz"] <= goal
               and (kind != "main" or e["goal_mhz"] == goal)
               and (kind not in LATENCY_MEMORY_KINDS or
                    (isinstance(e.get("latency"), int) and not isinstance(e["latency"], bool)
                     and e["latency"] >= (1 if kind == "AUTO_MULTI_CYCLE" else 0)))]
    return max(matches, key=lambda e: e["goal_mhz"], default=None)


def _select_latency_piece(parser_state, kind, key, digest, goal, excluded=()):
    part, tool = parser_state.part, SYN.TOOL_NAME(SYN.SYN_TOOL)
    out_path = os.path.join(SYN.SYN_OUTPUT_DIRECTORY, LATENCY_MEMORY_FILE)
    candidates = []
    for path, source in ((LATENCY_MEMORY_STORE_PATH(tool, part, kind, key), "store"),
                         (out_path, "out_dir")):
        selected = SELECT_LATENCY_PIECE(_read_latency_pieces(path), kind, key,
                                       digest, goal, part, tool, excluded)
        if selected:
            candidates.append(dict(selected, source=source, path=path))
    # At equal goals the output directory's own record wins.
    return max(candidates, key=lambda e: (e["goal_mhz"], e["source"] == "out_dir"), default=None)


def RESOLVE_LATENCY_MEMORY(parser_state, hints, reparse):
    """Resolve strictly matched pieces, including dependent callee identities.

    An AP depth may change a separately tagged MCP datapath's size. Recompute
    identities after serving matched values, then select newly matching pieces.
    Ordinary independent pieces need one re-parse; dependencies can need more.
    A piece changing its own digest is blocked and removed before synthesis.
    """
    import pypeline

    if not LATENCY_MEMORY_ENABLED:
        return parser_state
    blocked = set()
    previous = {}
    identities = _latency_piece_identities(parser_state)
    limit = max(4, 2 * len(identities) + 2)
    for attempt in range(limit):
        identities = _latency_piece_identities(parser_state)
        for pair, piece in previous.items():
            identity = identities.get(pair)
            if not identity or identity["digest"] != piece["digest"]:
                blocked.add((*pair, piece["digest"], piece["goal_mhz"]))
                print(f"[latency memory] Dropping {pair[0]} {pair[1]}: its digest changed after re-elaboration", flush=True)
        selected = {}
        seeds = dict(hints)
        for (kind, key), item in sorted(identities.items()):
            if kind not in LATENCY_MEMORY_KINDS:
                continue
            piece = _select_latency_piece(parser_state, kind, key, item["digest"],
                                          item["goal_mhz"], blocked)
            if piece and item.get("cap") is not None and piece["latency"] > item["cap"]:
                print(f"NOTE: ignoring latency memory {kind} {key}: remembered count exceeds its cap", flush=True)
                piece = None
            if piece:
                selected[(kind, key)] = piece
                remembered = _seed_source_text(
                    f"latency memory ({piece['source']})", piece, piece)
                hint = hints.get((kind, key))
                if (hint is not None and piece["goal_mhz"] < item["goal_mhz"]
                        and hint[0] > piece["latency"]):
                    # A lower-goal depth is a floor at this goal, not its
                    # answer: a deeper explicit hint is the better start.
                    seeds[(kind, key)] = (
                        hint[0], f"{hint[1]}, above the floor {piece['latency']} "
                                 f"from {remembered}")
                else:
                    seeds[(kind, key)] = (piece["latency"], remembered)
        # A constructed tag need not have a .latency read. Its parser
        # constraint still records what was served, avoiding redundant parses.
        constraints = {("AUTO_PIPELINE", key): constraint
                       for key, _main, constraint, _callee
                       in _auto_pipeline_tag_instances(parser_state)}
        constraints.update({("AUTO_MULTI_CYCLE", key): group.constraint
                            for key, group in AUTO_MULTI_CYCLE.COLLECT_AUTO_MULTI_CYCLE_GROUPS(parser_state).items()
                            if not group.constraint.is_fixed()})
        consumed_mc = AUTO_MULTI_CYCLE.ELABORATED_AUTO_MULTI_CYCLE_NCYCLES(parser_state)
        changed = False
        wanted_values = {}
        for pair, constraint in constraints.items():
            kind, key = pair
            source_start = (constraint.start_latency if constraint else None)
            source_start = source_start if source_start is not None else (1 if kind == "AUTO_MULTI_CYCLE" else 0)
            wanted = seeds.get(pair, (source_start, None))[0]
            cap = constraint.max_latency if constraint else None
            if cap is not None:
                wanted = min(wanted, cap)
            wanted_values[pair] = wanted
            actual = consumed_mc.get(key) if kind == "AUTO_MULTI_CYCLE" else (
                constraint.seed if constraint and constraint.seed is not None else source_start)
            changed |= actual != wanted
        if not changed:
            pypeline.SET_LATENCY_SEEDS(seeds)
            for pair, constraint in constraints.items():
                if constraint is not None:
                    constraint.seed = wanted_values[pair] if pair in seeds else None
                if pair in selected:
                    pypeline._latency_seeds_applied[pair] = (wanted_values[pair], seeds[pair][1])
                elif pair in pypeline._latency_seeds_applied:
                    if pair in hints:
                        pypeline._latency_seeds_applied[pair] = (wanted_values[pair], hints[pair][1])
                    else:
                        pypeline._latency_seeds_applied.pop(pair)
            break
        previous = selected
        print("[latency memory] Re-elaborating with matched starting latencies"
              + (" (dependent pieces)" if attempt else "") + "...", flush=True)
        parser_state = reparse(seeds)
    else:
        print("NOTE: latency memory starting values did not settle; using hints/source starts", flush=True)
        parser_state = reparse(hints)
        identities = _latency_piece_identities(parser_state)
        selected = {}
    LATENCY_MEMORY_SELECTED.update(selected)
    # Only a region's count is enforced (AutoPipelineRegion), so
    # only a region takes a depth floor: a seeded tag whose callee holds
    # another AUTO_PIPELINE, or can't take registers, stays planned as if unseeded.
    region_keys = {r.key for r in AUTO_PIPELINE.COLLECT_AUTO_PIPELINE_REGIONS(parser_state)}
    for (kind, key), piece in selected.items():
        if piece["goal_mhz"] < identities[(kind, key)]["goal_mhz"]:
            if kind == "AUTO_MULTI_CYCLE":
                LATENCY_MEMORY_MCP_FLOORS[key] = piece["latency"]
            elif key in region_keys:
                LATENCY_MEMORY_AP_FLOORS[key] = piece["latency"]
    for (kind, key), item in identities.items():
        if kind != "main":
            continue
        piece = _select_latency_piece(parser_state, kind, key, item["digest"], item["goal_mhz"])
        if piece:
            LATENCY_MEMORY_MAIN_REPLAYS[key] = piece
    for piece in selected.values():
        try:
            os.utime(piece["path"], None)
        except OSError:
            pass
    return parser_state


def APPLY_LATENCY_MEMORY(parser_state, src_file, hints):
    """Resolve the independent memory pieces of a synthesizing .py build, right
    after its zero-clock VHDL is written: part/tool/goals and fresh zero-clock
    digests are available, and no synthesis has run. Each re-parse keeps the
    resolved part and tool and rewrites the zero-clock files. hints are the
    INSTALL_LATENCY_HINTS seeds. Returns the (maybe re-parsed) parser_state;
    other builds, and builds with no synthesis tool, return it unchanged."""
    import pypeline
    import PY_TO_LOGIC

    if not (
        src_file.endswith(".py")
        and pypeline.AUTO_PIPELINE_BUILD_MODE() == "sweep"
        and SYN.SYN_TOOL is not None
    ):
        return parser_state

    def reparse(seeds):
        pypeline.SET_LATENCY_SEEDS(seeds)
        state = PY_TO_LOGIC.PARSE_FILE(src_file)
        state.part = parser_state.part
        state.syn_tool_name = parser_state.syn_tool_name
        AUTO_PIPELINE.WRITE_0_ADDED_CLKS_INIT_FILES(state)
        return state

    parser_state = RESOLVE_LATENCY_MEMORY(parser_state, hints, reparse)
    PRINT_LATENCY_SEEDS(parser_state.part, SYN.TOOL_NAME(SYN.SYN_TOOL))
    return parser_state


def NORMALIZE_CONCRETE_PIPELINE(snapshot):
    """Validate cached parameters and restore JSON wire-type pairs to tuples."""
    if not isinstance(snapshot, dict) or not snapshot:
        raise ValueError("empty or malformed concrete pipeline")
    result = copy.deepcopy(snapshot)
    for rel, record in result.items():
        if not isinstance(rel, str) or not isinstance(record, dict) or not isinstance(record.get("func"), str):
            raise ValueError("malformed concrete instance")
        types = record["types"]
        if not isinstance(types, list) or any(not isinstance(pair, (list, tuple)) or len(pair) != 2 for pair in types):
            raise ValueError("malformed concrete wire types")
        slices = record["slices"]
        if not isinstance(slices, list) or any(not isinstance(v, (int, float)) or isinstance(v, bool)
                or not math.isfinite(v) or not 0 <= v <= 1 for v in slices):
            raise ValueError("malformed concrete slices")
        if any(not isinstance(record[k], bool) for k in ("input", "output", "fixed")):
            raise ValueError("malformed concrete flags")
        start_stages = record.get("start_stages", {})
        if not isinstance(start_stages, dict) or any(
                not isinstance(v, int) or isinstance(v, bool) or v < 1 for v in start_stages.values()):
            raise ValueError("malformed start stages")
        least_stages = record.get("least_stages", 1)
        if not isinstance(least_stages, int) or isinstance(least_stages, bool) or least_stages < 1:
            raise ValueError("malformed number of stages")
        record["types"] = [tuple(pair) for pair in types]
    return result


def LOAD_LATENCY_MEMORY_LOCKS(parser_state):
    if not LATENCY_MEMORY_ENABLED:
        return
    for main in parser_state.main_mhz:
        name = parser_state.LogicInstLookupTable[main].func_name
        goal = SYN.GET_TARGET_MHZ(main, parser_state)
        for func in SUBTREE_FUNCTIONS(main, parser_state):
            instances = sorted(i for i in parser_state.FuncToInstances[func]
                               if i.startswith(main + LOGIC.SUBMODULE_MARKER))
            if not instances:
                continue
            paths = [os.path.join(SYN.SYN_OUTPUT_DIRECTORY, LATENCY_MEMORY_FILE),
                     LATENCY_MEMORY_STORE_PATH(SYN.TOOL_NAME(SYN.SYN_TOOL), parser_state.part,
                                               "lock", name + "/" + func)]
            if not any(e.get("kind") == "lock" and e.get("key") == name + "/" + func
                       for path in paths for e in _read_latency_pieces(path)):
                continue
            fingerprint = MEASURED_LOCK_MODEL(func, instances[0], parser_state)
            piece = _select_latency_piece(parser_state, "lock", name + "/" + func, fingerprint, goal)
            if not piece:
                continue
            try:
                data = piece["lock"]
                lock = MiniSweepLock(int(data["latency"]), NORMALIZE_CONCRETE_PIPELINE(data["concrete"]),
                    float(data["input_ns"]), float(data["output_ns"]),
                    data["input_registers"], data["output_registers"], data["boundary_strategy"],
                    data["model_fingerprint"], data["winner_hash"])
            except (KeyError, TypeError, ValueError) as e:
                print(f"NOTE: ignoring invalid latency lock {piece['key']}: {e}", flush=True)
                continue
            if piece["goal_mhz"] == goal:
                CARRIED_LOCKS[(name, func, goal, fingerprint)] = lock
                what = "concrete lock"
            else:
                MINISWEEP_LOCK_HINTS[(name, func, goal)] = lock.latency
                what = "mini-sweep hint"
            print(f"[latency memory] Applying {what} for {func} in {name}: "
                  f"depth {lock.latency} ({piece['source']}, goal {piece['goal_mhz']:g} MHz)", flush=True)
            try:
                os.utime(piece["path"], None)
            except OSError:
                pass


def TRY_LATENCY_MEMORY_REPLAY(parser_state, args):
    """Conservative all-MAIN replay: no deliberately failing confirmation."""
    if not LATENCY_MEMORY_ENABLED or not LATENCY_MEMORY_MAIN_REPLAYS:
        return None
    import AUTO_FSM

    skip = None
    if AUTO_PIPELINE.RAM_COLLECT(parser_state) or AUTO_FSM.DESIGN_HAS_AUTO_FSM(parser_state):
        skip = "RAM plan search or AUTO_FSM re-parses around the sweep"
    elif getattr(args, "coarse", False):
        # --start/--stop bound the coarse search; a remembered implementation
        # from another search could lie outside them
        skip = "--coarse sweeps choose their own latency range"
    if skip is not None:
        if skip not in _LATENCY_MEMORY_REPLAY_SKIPS:
            _LATENCY_MEMORY_REPLAY_SKIPS.add(skip)
            print(f"NOTE: latency memory MAIN replay skipped: {skip}", flush=True)
        return None
    table = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
    snapshots = {}
    for main in parser_state.main_mhz:
        name = parser_state.LogicInstLookupTable[main].func_name
        if name in parser_state.func_marked_wires:
            # Wire MAINs cannot add latency and are excluded from sweep timing.
            # Keep their fresh zero-clock table; there is no piece to load.
            continue
        piece = LATENCY_MEMORY_MAIN_REPLAYS.get(name)
        try:
            concrete = NORMALIZE_CONCRETE_PIPELINE(piece["concrete"]) if piece else None
            compatible = AUTO_PIPELINE.CONCRETE_PIPELINE_COMPATIBLE(main, concrete, table, parser_state)
        except (KeyError, TypeError, ValueError):
            compatible = False
        if not compatible:
            print("NOTE: latency memory MAIN replay skipped: not every MAIN matches", flush=True)
            return None
        snapshots[main] = concrete
    for main, concrete in snapshots.items():
        AUTO_PIPELINE.RESTORE_CONCRETE_PIPELINE(main, concrete, table, parser_state)
    # Zero-clock VHDL can stay identical when a tag's cap/fixed count changes.
    # Validate the restored implementation before any confirmation synthesis.
    problems = AUTO_PIPELINE.AUTO_PIPELINE_CONSTRAINTS_REALIZED_PROBLEMS(
        parser_state, table, memory_floors=True)
    if problems:
        print("NOTE: latency memory MAIN replay skipped: remembered implementation "
              "violates current AUTO_PIPELINE bounds\n" + "\n".join(problems), flush=True)
        return None
    params = AUTO_PIPELINE.MultiMainTimingParams()
    for main in snapshots:
        piece = LATENCY_MEMORY_MAIN_REPLAYS[parser_state.LogicInstLookupTable[main].func_name]
        print(f"[latency memory] Replaying MAIN {main} ({piece['source']}, goal {piece['goal_mhz']:g} MHz)", flush=True)
        try:
            os.utime(piece["path"], None)
        except OSError:
            pass
    params.TimingParamsLookupTable = table
    params.confirmation_preserved_mains = snapshots
    params, _met = DO_SEEDED_CONFIRM_OR_SWEEP(parser_state, params)
    return params


def _auto_pipeline_tag_instances(parser_state):
    """(binding, main inst, constraint, callee func name) per AUTO_PIPELINE-
    tagged instance, except fixed ones (latency=, @pipeline_latency callees),
    whose latency is never a starting value. The binding is the tag's key, or
    the key at the MAIN's goal when the key is used at several goals
    (AUTO.AUTO_PIPELINE_BINDING): each goal remembers its own depth."""
    import AUTO

    marker = LOGIC.SUBMODULE_MARKER
    fixed_funcs = getattr(parser_state, "func_fixed_latency", {}) or {}
    for inst_name, logic in sorted(parser_state.LogicInstLookupTable.items()):
        for local_sub, key in sorted(logic.sub_inst_to_auto_pipeline_key.items()):
            if key is None:
                continue
            constraint = logic.sub_inst_to_auto_pipeline_latency.get(local_sub)
            callee = logic.submodule_instances.get(local_sub)
            if constraint is not None and constraint.is_fixed():
                continue
            if callee is None or callee in fixed_funcs:
                continue
            main = inst_name.split(marker)[0]
            yield AUTO.AUTO_PIPELINE_BINDING(parser_state, key, main), main, constraint, callee


def _latency_owners(parser_state):
    """{(kind, key): (owning main func names, constraint, shape)} for every
    non-fixed AUTO_PIPELINE / AUTO_MULTI_CYCLE the design elaborated. The shape
    digests the hardware the latency is for: the AUTO_PIPELINE callee's
    AUTO_MULTI_CYCLE.FUNCTION_SHAPE, or the AUTO_MULTI_CYCLE's MCP_SHAPE."""

    def main_func(main_inst):
        logic = parser_state.LogicInstLookupTable.get(main_inst)
        return logic.func_name if logic is not None else main_inst

    owners = {}
    shapes = {}
    for key, main_inst, constraint, callee in _auto_pipeline_tag_instances(parser_state):
        entry = owners.setdefault(
            ("AUTO_PIPELINE", key),
            (set(), constraint, AUTO_MULTI_CYCLE.FUNCTION_SHAPE(callee, parser_state, shapes)),
        )
        entry[0].add(main_func(main_inst))
    for key, group in AUTO_MULTI_CYCLE.COLLECT_AUTO_MULTI_CYCLE_GROUPS(
        parser_state
    ).items():
        if group.constraint.is_fixed():
            continue
        mains = {main_func(inst.split(LOGIC.SUBMODULE_MARKER)[0]) for inst, _s, _e in group.paths}
        owners[("AUTO_MULTI_CYCLE", key)] = (
            mains,
            group.constraint,
            AUTO_MULTI_CYCLE.MCP_SHAPE(group, parser_state),
        )
    return owners


def BUILD_LATENCY_PROFILE(parser_state, multimain_timing_params, history, untimed=()):
    """The latency_profile.json document (pure but for the harvest walks):
    deterministic, sorted, without timestamps or absolute paths."""
    import pypeline

    tpl = multimain_timing_params.TimingParamsLookupTable
    built = {}
    latencies, _divergent = AUTO_PIPELINE.HARVEST_AUTO_PIPELINE_LATENCIES(
        parser_state, tpl
    )
    for key, value in latencies.items():
        built[("AUTO_PIPELINE", key)] = value
    for key, value in AUTO_MULTI_CYCLE.HARVEST_AUTO_MULTI_CYCLE_NCYCLES(
        parser_state, multimain_timing_params
    ).items():
        built[("AUTO_MULTI_CYCLE", key)] = value
    finals = {
        name: (main.get("goal_mhz"), main.get("final") or {})
        for name, main in ((history or {}).get("mains") or {}).items()
    }
    named = {(kind, key): name for kind, name, key, _site in pypeline.USER_NAMED_AUTO_TAGS()}
    entries = []
    for (kind, key), (mains, constraint, shape) in sorted(_latency_owners(parser_state).items()):
        if (kind, key) not in built:
            continue
        verdicts = [finals.get(m) for m in sorted(mains)]
        verified = (
            bool(verdicts)
            and all(
                v is not None
                and v[1].get("met") is True
                and v[1].get("met_basis") in ("measured", "no_failing_path_reported")
                for v in verdicts
            )
            # A met MAIN says nothing about a region synthesis never timed
            and not (kind == "AUTO_PIPELINE" and key in untimed)
        )
        goals = [v[0] for v in verdicts if v is not None and v[0] is not None]
        achieved = [
            v[1].get("achieved_mhz")
            for v in verdicts
            if v is not None and v[1].get("achieved_mhz") is not None
        ]
        seed = LATENCY_SEEDS_USED.get((kind, key))
        entries.append(
            {
                "kind": kind,
                "key": key,
                "name": named.get((kind, key)),
                "constraint": constraint.describe() if constraint is not None else "unconstrained",
                "mains": sorted(mains),
                "goal_mhz": max(goals) if goals else None,
                "achieved_mhz": min(achieved) if achieved else None,
                "latency": built[(kind, key)],
                "verified": verified,
                "seed": {"latency": seed[0], "source": seed[1]} if seed else None,
                "shape": shape,
            }
        )
    return {
        "schema_version": 1,
        "part": parser_state.part,
        "tool": SYN.TOOL_NAME(SYN.SYN_TOOL),
        "mains": {
            name: {
                "goal_mhz": goal,
                "achieved_mhz": final.get("achieved_mhz"),
                "met": final.get("met"),
            }
            for name, (goal, final) in sorted(finals.items())
        },
        "entries": entries,
    }


def BUILD_LATENCY_PIECES(parser_state, params, history, profile, untimed=None):
    """Record each piece only if all of its owning MAINs met timing, and none of
    the AUTO_PIPELINE regions synthesis never timed ({key: MAIN instance},
    WARN_UNTIMED_REGIONS), nor a MAIN or lock containing one."""
    identities = _latency_piece_identities(parser_state)
    finals = (history or {}).get("mains", {})
    untimed = untimed or {}
    untimed_mains = set(untimed.values())

    def verified(mains, whole=False):
        """whole: the piece captures whole MAINs (a MAIN implementation or lock)."""
        if whole and set(mains) & untimed_mains:
            return False
        return bool(mains) and all(
            finals.get(parser_state.LogicInstLookupTable[m].func_name, {}).get("final", {}).get("met") is True
            and finals[parser_state.LogicInstLookupTable[m].func_name]["final"].get("met_basis")
                in ("measured", "no_failing_path_reported") for m in mains)

    part, tool = parser_state.part, SYN.TOOL_NAME(SYN.SYN_TOOL)
    built = {(e["kind"], e["key"]): e for e in profile["entries"]}
    pieces = []
    for (kind, key), identity in sorted(identities.items()):
        if kind == "AUTO_PIPELINE" and key in untimed:
            continue
        if not verified(identity["mains"], whole=kind == "main") or identity["goal_mhz"] is None:
            continue
        piece = dict(kind=kind, key=key, digest=identity["digest"],
                     goal_mhz=identity["goal_mhz"], part=part, tool=tool)
        if kind == "main":
            main = next(iter(identity["mains"]))
            piece["concrete"] = AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(
                main, params.TimingParamsLookupTable, parser_state)
        elif (kind, key) in built:
            piece.update(latency=built[(kind, key)]["latency"],
                         achieved_mhz=built[(kind, key)]["achieved_mhz"])
        else:
            continue
        pieces.append(piece)
    for (main_name, func, goal, fingerprint), lock in sorted(CARRIED_LOCKS.items()):
        mains = {m for m in parser_state.main_mhz
                 if parser_state.LogicInstLookupTable[m].func_name == main_name}
        if not verified(mains, whole=True) or lock.concrete is None:
            continue
        if not any(SYN.GET_TARGET_MHZ(m, parser_state) == goal for m in mains):
            continue
        pieces.append(dict(kind="lock", key=main_name + "/" + func,
            digest=fingerprint, goal_mhz=goal, part=part, tool=tool, lock=lock.to_dict()))
    return pieces


def MERGE_LATENCY_PIECES(previous, pieces):
    """Retain old variants/failing pieces, bound entries per piece file."""
    groups = {}
    for piece in previous + pieces:
        pair = (piece["kind"], piece["key"])
        entries = groups.setdefault(pair, {})
        identity = (piece["part"], piece["tool"], piece["digest"], piece["goal_mhz"])
        entries.pop(identity, None)
        entries[identity] = {k: v for k, v in piece.items() if k not in ("source", "path")}
    return [e for pair in sorted(groups)
            for e in list(groups[pair].values())[-LATENCY_MEMORY_MAX_ENTRIES:]]


def RECORD_LATENCY_PROFILE(parser_state, multimain_timing_params, history, untimed=None):
    """The profile format stays v1; memory v2 stores independently reusable pieces.
    untimed: the regions WARN_UNTIMED_REGIONS found, recorded as unverified."""
    try:
        profile = BUILD_LATENCY_PROFILE(parser_state, multimain_timing_params, history, untimed or {})
        out_dir = SYN.SYN_OUTPUT_DIRECTORY
        SYN._write_json_atomic(os.path.join(out_dir, LATENCY_PROFILE_FILE), profile)
        if not LATENCY_MEMORY_ENABLED:
            print(f"Latency profile: {os.path.join(out_dir, LATENCY_PROFILE_FILE)} (latency memory off)", flush=True)
            return profile
        pieces = BUILD_LATENCY_PIECES(
            parser_state, multimain_timing_params, history, profile, untimed
        )
        out_path = os.path.join(out_dir, LATENCY_MEMORY_FILE)
        doc = {"schema_version": LATENCY_MEMORY_SCHEMA_VERSION,
               "pieces": MERGE_LATENCY_PIECES(_read_latency_pieces(out_path), pieces)}
        SYN._write_json_atomic(out_path, doc)
        for piece in pieces:
            path = LATENCY_MEMORY_STORE_PATH(piece["tool"], piece["part"], piece["kind"], piece["key"])
            if path is None:
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            SYN._write_json_atomic(path, {"schema_version": LATENCY_MEMORY_SCHEMA_VERSION,
                "pieces": MERGE_LATENCY_PIECES(_read_latency_pieces(path), [piece])})
        places = "out_dir, store" if SYN.SYNTHESIS_STORE_DIR else "out_dir"
        print(f"Latency memory: recorded {len(pieces)} pieces ({places})", flush=True)
        return profile
    except Exception as e:
        print(f"WARNING: could not record the latency profile: {e}", flush=True)
        return None


def RETAINED_OBSERVATION(parser_state, multimain_timing_params):
    """The newest SYNTHESIS_OBSERVATIONS entry of the implementation these
    timing params build (same IMPLEMENTATION_SIGNATURE), or None."""
    signature = IMPLEMENTATION_SIGNATURE(parser_state, multimain_timing_params)
    return next(
        (
            o
            for o in reversed(SYNTHESIS_OBSERVATIONS)
            if o["implementation_signature"] == signature
        ),
        None,
    )


def ADD_OVER_CAPACITY_FAILURES(parser_state, multimain_timing_params):
    """Without --stop_on_over_capacity the sweep only warns about an
    over-capacity netlist and keeps going, but the build it ends on must still
    fit to pass. When the retained observation is over capacity, each main
    whose final record would otherwise say met gets a device_over_capacity
    sweep_timing_failures entry, so the exit code agrees with final.met.
    Returns the added entries."""
    if not SYNTHESIS_OBSERVATIONS:
        return []
    retained = RETAINED_OBSERVATION(parser_state, multimain_timing_params)
    if retained is None or retained["utilization"]["status"] != "over_capacity":
        return []
    failures = list(
        getattr(multimain_timing_params, "sweep_timing_failures", None) or []
    )
    failing = {failure[0] for failure in failures}
    added = []
    for main_inst in sorted(parser_state.main_mhz):
        main_func_name = parser_state.LogicInstLookupTable[main_inst].func_name
        if main_func_name in failing:
            continue
        goal_mhz = SYN.GET_TARGET_MHZ(main_inst, parser_state)
        outcome = SWEEP_OUTCOMES.get(main_func_name)
        final = BUILD_FINAL_MAIN_RECORD(
            goal_mhz, outcome, None, None, fit_status="over_capacity"
        )
        if final["met_basis"] == "device_over_capacity":
            added.append(
                (main_func_name, goal_mhz, final["achieved_mhz"], "device_over_capacity")
            )
    multimain_timing_params.sweep_timing_failures = failures + added
    return added


def PRINT_KEPT_TIMING_REPORT(sweep_history):
    """After several whole-design syntheses, name the timing report of the build
    that was kept, which need not be the last one printed. sweep_history:
    WRITE_SWEEP_HISTORY's document, or None."""
    if sweep_history is None or SYN.TIMING_CONSOLE == "off":
        return
    reports = sweep_history["selected_timing_reports"]
    if reports and len(sweep_history["observations"]) > 1:
        print(
            f"[timing] report of the kept build: {reports['text']}",
            flush=True,
        )


def WRITE_SWEEP_RESULTS(parser_state, multimain_timing_params, src_file):
    """'Writing Results of Throughput Sweep', after a synthesizing build
    (AUTO_PIPELINE.DO_PIPELINED_BUILD). Everything here is written before the
    driver's TIMING NOT MET exit, so failing builds get it too: the depth
    summary, over-capacity failures (an over-capacity final netlist fails the
    build even when its timing met), the final sweep_history.json (the
    machine-readable verdict for the design as built) and the timing report it
    selects, the final files, and
    the latency profile (what this build built for each AUTO_PIPELINE /
    AUTO_MULTI_CYCLE, and the verified results remembered for the next
    one)."""
    import pypeline

    # Starting latencies only start the build's own sweep: a --sim import
    # after this uses the built values
    pypeline.SET_LATENCY_SEEDS({})

    print(
        "================== Writing Results of Throughput Sweep ================================",
        flush=True,
    )
    print(f"Throughput sweep done, elapsed time {SYN.ELAPSED_STR()}", flush=True)
    PRINT_PIPELINE_DEPTH_SUMMARY(
        parser_state, multimain_timing_params.TimingParamsLookupTable
    )
    ADD_OVER_CAPACITY_FAILURES(parser_state, multimain_timing_params)
    untimed = WARN_UNTIMED_REGIONS(parser_state, multimain_timing_params)
    sweep_history = WRITE_SWEEP_HISTORY(
        parser_state, multimain_timing_params, build_complete=True
    )
    PRINT_KEPT_TIMING_REPORT(sweep_history)
    SYN.WRITE_FINAL_FILES(multimain_timing_params, parser_state)
    if src_file.endswith(".py") and pypeline.AUTO_PIPELINE_BUILD_MODE() == "sweep":
        RECORD_LATENCY_PROFILE(parser_state, multimain_timing_params, sweep_history, untimed)


def RECORD_CONFIRMATION_RESULTS(
    parser_state, multimain_timing_params, measured_mhz, met
):
    """Pin-and-confirm confirmation run (DO_SEEDED_CONFIRM_OR_SWEEP): one
    iteration record per goal main, and on a pass its outcome. measured_mhz:
    main inst -> MHz for mains a path report named; when every report passed,
    unnamed goal mains are met with no MHz measured. A failed confirmation
    records only its measurements -- the fallback sweep decides outcomes.
    Call after sweep_timing_failures is set (the provisional write reads it)."""
    NEXT_SWEEP_HISTORY_RUN()
    tpl = multimain_timing_params.TimingParamsLookupTable
    signature = IMPLEMENTATION_SIGNATURE(
        parser_state, multimain_timing_params
    )
    observation = RETAINED_OBSERVATION(parser_state, multimain_timing_params) or {}
    for main_inst in parser_state.main_mhz:
        main_logic = parser_state.LogicInstLookupTable[main_inst]
        main_func_name = main_logic.func_name
        goal_mhz = SYN.GET_TARGET_MHZ(main_inst, parser_state)
        if goal_mhz is None or SYN.LOGIC_IS_ZERO_DELAY(
            main_logic, parser_state, allow_none_delay=True
        ):
            continue
        curr_mhz = measured_mhz.get(main_inst)
        if curr_mhz is None and not met:
            continue
        subtrees, _mono, _regions, total_stages = MAIN_PIPELINE_DEPTH(
            main_inst, parser_state, tpl
        )
        record = RECORD_SWEEP_ITERATION(
            main_func_name,
            goal_mhz,
            {
                "iter": 1,
                "implementation_signature": signature,
                "input_signature": observation.get("input_signature"),
                "observation_origin": "cache_hit"
                if observation.get("cache_hit")
                else "synthesis",
                "main": main_func_name,
                "goal_mhz": goal_mhz,
                "achieved_mhz": None if curr_mhz is None else round(curr_mhz, 3),
                "met": True if curr_mhz is None else curr_mhz >= goal_mhz,
                "cuts": total_stages,
                "pipeline_stages": total_stages + 1 if subtrees else None,
                "action": (
                    "confirm"
                    if curr_mhz is not None
                    else "confirm(no failing path reported)"
                ),
            },
        )
        if met:
            prev = SWEEP_OUTCOMES.get(main_func_name) or {}
            carried = {k: prev[k] for k in ("standalone_mhz",) if k in prev}
            RECORD_SWEEP_OUTCOME(
                main_func_name,
                goal_mhz,
                "confirmation_run",
                record=record,
                seeded_from=(
                    {
                        "source": prev.get("source"),
                        "run": prev.get("run"),
                        "iter": prev.get("iter"),
                    }
                    if prev
                    else None
                ),
                **carried,
            )
    WRITE_SWEEP_HISTORY(parser_state, multimain_timing_params, build_complete=False)


def PLACEMENT_RECORD(plan):
    """What a plan built, for placement_trace.json: every pipeline's clocks and the
    places its schedule chose (AUTO_PIPELINE.PLACE_SCHEDULE). Its regions, which
    their callers count no clocks for, apart."""

    def records(pipelines):
        return [
            pipeline.to_dict()
            | {"placements": sorted(pipeline.placements)}
            for pipeline in pipelines
        ]

    return {
        "pipelines": records(plan.pipelines),
        "auto_pipeline_regions": records(plan.regions),
    }


def WRITE_PIPELINE_PLACEMENT_TRACE(plans, parser_state, TimingParamsLookupTable):
    """Write where the sweep put registers, for every build and the one it kept"""
    out_dir = os.path.join(SYN.SYN_OUTPUT_DIRECTORY, SYN.TOP_LEVEL_MODULE)
    os.makedirs(out_dir, exist_ok=True)
    trace_path = os.path.join(out_dir, "placement_trace.json")
    trace = {"schema_version": 8, "mains": {}}
    for plan in plans.values():
        main_func = parser_state.LogicInstLookupTable[plan.main_inst].func_name
        _ff_text, final_estimated_ffs = SYN.GET_REGISTERS_ESTIMATE_TEXT_AND_FFS(
            parser_state.LogicInstLookupTable[plan.main_inst],
            plan.main_inst,
            parser_state,
            TimingParamsLookupTable,
            {},
        )
        # A mini-sweep fixes a helper's *interior*.  Its edge banks are a
        # separate full-design choice and are retained here with the topology
        # evidence that selected them.
        locked_instances = []
        for inst_path, lock in sorted(plan.locked.items()):
            timing_params = TimingParamsLookupTable[inst_path]
            logic = parser_state.LogicInstLookupTable[inst_path]
            clocks = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
            if not (
                timing_params.params_are_fixed
                and timing_params._has_input_regs == lock.has_input_regs
                and timing_params._has_output_regs == lock.has_output_regs
                and clocks == lock.as_held().latency
            ):
                raise RuntimeError(
                    f"Locked pipeline decision did not materialize for {inst_path}"
                )
            locked_instances.append(
                {
                    "instance_path": inst_path,
                    "function": logic.func_name,
                    "interior_latency": lock.latency,
                    "input_registers": lock.has_input_regs,
                    "output_registers": lock.has_output_regs,
                    "boundary_strategy": lock.boundary_strategy,
                    "total_latency": clocks,
                }
            )
        trace["mains"][main_func] = {
            "main_instance": plan.main_inst,
            "target_mhz": plan.target_mhz,
            "final_estimated_total_ffs": final_estimated_ffs,
            "iterations": plan.placement_iterations,
            "attempted_physical_fingerprints": sorted(
                plan.attempted_placement_fingerprints
            ),
            **PLACEMENT_RECORD(plan),
            "locked_instances": locked_instances,
            "mini_sweep_boundary_diagnostics": plan.mini_sweep_boundary_diagnostics,
        }
    with open(trace_path, "w") as f:
        json.dump(trace, f, indent=1, sort_keys=True)
    print(f"[sweep] Placement trace: {trace_path}", flush=True)
    return trace_path


class MiniSweepLock:
    """A proven helper interior plus independently selectable edge banks.

    ``concrete`` holds the measured descendant parameters: ``latency`` clocks,
    whose longest paths up to the first and after the last registers are
    ``input_ns`` and ``output_ns``. Input/output banks are a
    full-design scheduling decision: putting both on every serial instance
    creates an avoidable empty output-to-input cycle.
    """

    def __init__(
        self,
        latency,
        concrete,
        input_ns=0.0,
        output_ns=0.0,
        has_input_regs=False,
        has_output_regs=False,
        boundary_strategy="topology_output",
        model_fingerprint=None, winner_hash=None,
    ):
        self.latency = latency
        self.concrete = copy.deepcopy(concrete)
        self.input_ns = input_ns
        self.output_ns = output_ns
        self.model_fingerprint = model_fingerprint
        self.winner_hash = winner_hash
        self.model_mismatch_reported = False
        self.has_input_regs = bool(has_input_regs)
        self.has_output_regs = bool(has_output_regs)
        self.boundary_strategy = boundary_strategy

    def as_held(self):
        """What a schedule around a locked instance has to work with"""
        return AUTO_PIPELINE.HeldPipeline(
            self.latency + self.has_input_regs + self.has_output_regs,
            0.0 if self.has_input_regs else self.input_ns,
            0.0 if self.has_output_regs else self.output_ns,
        )

    def to_dict(self):
        return {
            "latency": self.latency,
            "input_ns": round(self.input_ns, 6),
            "output_ns": round(self.output_ns, 6),
            "concrete": self.concrete,
            "model_fingerprint": self.model_fingerprint,
            "winner_hash": self.winner_hash,
            "input_registers": self.has_input_regs,
            "output_registers": self.has_output_regs,
            "boundary_strategy": self.boundary_strategy,
        }


# An operator that no register can split, as a floor under the stages around it:
# the delay it adds to one of them, why it stays whole, and whether that is certain
# to limit the clock (SOFT_FLOOR_REASONS)
WholeOperator = collections.namedtuple(
    "WholeOperator", ("inst_path", "func_name", "ns", "reason", "hard")
)


def PLANNED_CALLS(root, whole, parser_state):
    """Every call with a delay below the root of a cut subtree or a region, down to
    those that a plan places no register inside: an instance in `whole`, an operator,
    and what can't absorb latency, unless an AUTO_PIPELINE call is deeper inside.

    Yields (instance, its logic, the functions around it from the root's on, the
    instance that keeps registers out of it or None, True if its own calls follow)."""

    def calls(inst, logic, callers, absorbing, blocker):
        callers = callers + (logic.func_name,)
        for local, func_name in logic.submodule_instances.items():
            callee = parser_state.FuncLogicLookupTable[func_name]
            if not callee.delay:
                continue
            callee_inst = inst + LOGIC.SUBMODULE_MARKER + local
            # Traversal toward a deeper tag does not authorize registers in this
            # callee's own logic. Only a direct tag resets the context.
            can = callee.CAN_HAVE_ADDED_LATENCY(parser_state)
            tagged = local in logic.sub_inst_to_auto_pipeline_latency
            absorbs = can and (tagged or absorbing)
            blocked_by = None if absorbs else callee_inst if not can else blocker
            goes_inside = (
                callee_inst not in whole
                and (absorbs or logic.SUB_HAS_AUTO_PIPELINE_IN_HIER(local, parser_state))
                and not AUTO_PIPELINE.IS_WRITTEN_WHOLE(callee, parser_state)
            )
            yield callee_inst, callee, callers, blocked_by, goes_inside
            if goes_inside:
                yield from calls(callee_inst, callee, callers, absorbs, blocked_by)

    blocker = AUTO_PIPELINE.ADDED_LATENCY_BLOCKER(root, parser_state)
    logic = parser_state.LogicInstLookupTable[root]
    return calls(root, logic, (), blocker is None, blocker)


def LONGEST_WHOLE_OPERATORS(subtree_root, plan, parser_state):
    """(the longest, the longest of the hard ones) of a cut subtree's operators that
    no register can split, each a WholeOperator or None.

    Not looked at: what a mini-sweep locked or an AUTO_PIPELINE region holds, since
    both have registers of their own, and stateful multi-cycle wrappers, whose one
    delay mixes paths of several cycles with single-cycle control."""
    have_registers = set(plan.locked) | {region.inst for region in plan.regions}
    least_overhead = SYN.LEAST_LAUNCH_AND_SETUP_NS(
        SUBTREE_FUNCTIONS(subtree_root, parser_state), parser_state
    )
    found = []
    for inst, logic, callers, blocker, goes_inside in PLANNED_CALLS(
        subtree_root, have_registers, parser_state
    ):
        if goes_inside or inst in have_registers:
            continue
        if blocker is not None:
            # Its caller may be what can't absorb the latency
            reason, _ = AUTO_PIPELINE.DESCRIBE_ADDED_LATENCY_BLOCKER(
                inst, blocker, parser_state
            )
        else:
            reason = {
                RAW_VHDL.SPLIT_KIND_MUX_BITS: "mux",
                RAW_VHDL.SPLIT_KIND_1LL: "1ll_atomic",
            }.get(RAW_VHDL.GET_LEAF_SPLIT_KIND(logic))
            if reason is None or AUTO_PIPELINE.SPLIT_WIDTH(logic, parser_state):
                continue
        if any(
            parser_state.FuncLogicLookupTable[name].auto_multi_cycle_tuples
            for name in SUBTREE_FUNCTIONS(inst, parser_state)
        ):
            continue
        # An estimated delay guides placement, but proves no floor
        hard = reason not in SOFT_FLOOR_REASONS and not logic.delay_is_estimated
        scale = max(
            plan.func_delay_scale.get(func, 1.0) for func in callers + (logic.func_name,)
        )
        ns = AUTO_PIPELINE.SLOWED_DELAY_NS(
            SYN.DELAY_NS(logic), logic, scale, least_overhead
        )
        found.append(WholeOperator(inst, logic.func_name, ns, reason, hard))
    longest = max(found, key=lambda op: op.ns, default=None)
    hard = max((op for op in found if op.hard), key=lambda op: op.ns, default=None)
    return longest, hard


class MainSweepPlan:
    def __init__(self, main_inst, target_mhz):
        self.main_inst = main_inst
        self.target_mhz = target_mhz
        self.target_period_ns = 1000.0 / target_mhz
        self.subtrees = []  # list of subtree root inst names
        # What this plan places registers in: independent AUTO_PIPELINE regions,
        # including clock-driven plain tags, and the rest of the subtrees
        # (AUTO_PIPELINE.PlannedPipeline)
        self.regions = []
        self.pipelines = []
        # subtree root inst -> its LONGEST_WHOLE_OPERATORS
        self.whole_operators = {}
        self.placement_iterations = []  # machine-readable trace snapshots
        # func name -> how many times slower its logic is than measured, as learned
        self.func_delay_scale = {}
        # Divides what of every stage budget is for logic, when attribution fails
        self.global_scale = 1.0
        # inst -> MiniSweepLock.  An isolated mini-sweep proves the interior
        # slices of a repeated helper, but does not prove that every instance
        # needs both external register banks.  Keep those decisions separate
        # so adjacent helpers can share one real boundary register.
        self.locked = {}
        # The other MAINs' plans at this clock goal. A lock or a region-group
        # decision this plan makes holds for their instances too (SHARE_LOCK).
        self.peers = []
        self.mini_sweep_boundary_diagnostics = {}
        self.hotspot_streak = {}  # func name -> consecutive attributions
        self.minisweeps_used = 0
        self.met_timing = False
        self.stopped_reason = None
        self.last_mhz = None
        self.last_achieved_mhz = None  # most recent eval (met or not)
        self.last_worst_path = None  # path_report behind last_achieved_mhz
        self.same_mhz_count = 0
        # Minimality's failing bound counts optional cuts under the current
        # lock/boundary policy; fixed latency regions are not trimmable.
        self.last_failing_total_cuts = None
        # PLAN_TRIMMABLE_CUTS of the last plan built, None before the first
        self.built_cuts = None
        # What the next plan does beyond following the scales: have at most this many
        # trimmable cuts (probing fewer after having met), or keep as many as before
        # in other places
        self.trim_to = None
        self.rebalancing = False
        self.needs_replan = True
        # The last built pipeline of the whole MAIN (CAPTURE_CONCRETE_PIPELINE)
        self.realized_snapshot = None
        self.attempted_placement_fingerprints = set()
        self.current_placement_fingerprint = None
        # (func_name, reason) when the critical path was attributed to a
        # func auto-pipelining cannot subdivide
        self.unpipelinable_blame = None
        # RESET_DISTRIBUTION_DESCRIPTION when a reset's fanout stopped the plan
        self.reset_distribution_blame = None
        self.history = []  # dicts for sweep_history.json
        self.auto_pipeline_limit_blame = None
        # Set when an AUTO_MULTI_CYCLE multi-cycle path that can't take more cycles
        # (latency= / max_latency=) is the critical path
        self.auto_multi_cycle_limit_blame = None
        # history index where AT_PLATEAU's window starts: moved past records
        # measured before a structural experiment (not the measured-delay
        # fallback - a synthesized fmax is real either way)
        self.plateau_window_start = 0
        # soft-floor blame text for a "plateau" stop, None if there is none
        self.plateau_blame = None

    def replays(self):
        """True if the next build has this plan's last pipeline again, unchanged"""
        return (
            self.realized_snapshot is not None
            and not self.needs_replan
            and self.trim_to is None
        )

    def missed_goal(self):
        """True if the last build failed and the next one is to try something else"""
        return (
            self.needs_replan
            and self.trim_to is None
            and not self.met_timing
            and self.stopped_reason is None
            and self.built_cuts is not None
        )

    def predicted_floor(self):
        """(MHz, WholeOperator) of the slowest subtree's longest operator that no
        register can split, Nones if every one can be"""
        return self._floor([longest for longest, _hard in self.whole_operators.values()])

    def predicted_hard_floor(self):
        """The same of the hard ones only: pure comb spans no register can land in"""
        return self._floor([hard for _longest, hard in self.whole_operators.values()])

    def _floor(self, operators):
        blame = max(filter(None, operators), key=lambda op: op.ns, default=None)
        return (None, None) if blame is None else (1000.0 / blame.ns, blame)


def _PIPELINED_FUNCTIONS(plan, parser_state):
    """The functions called in this plan's subtrees and regions that have logic of
    their own. One without registers of the plan inside (a mini-sweep lock, a stateful
    function) stands for everything it calls."""
    locked = getattr(plan, "locked", {})
    regions = {region.inst for region in getattr(plan, "regions", ())}
    return {
        logic.func_name
        for root in set(plan.subtrees) | regions
        if root not in locked
        for _inst, logic, *_ in PLANNED_CALLS(root, regions.union(locked), parser_state)
    }


def RANK_PATH_FUNC_CANDIDATES(path_report, plan, parser_state):
    """Rank candidate funcs for critical-path attribution, best (deepest,
    most specific) guess first. Post synthesis names below the MAIN are
    mangled tool-dependently, so this is intentionally substring scoring,
    never exact hierarchical matching.

    Both endpoint names share their textual prefix down to the lowest
    common ancestor of the two registers, so a candidate func name that is a
    substring of *every available* endpoint name is a true ancestor of the
    path - not just something that happens to appear near it. Ranking those
    by the deepest (rightmost) match position, longest name breaking ties,
    finds the lowest common ancestor without ever needing exact
    hierarchical matching.

    This replaces an earlier version that scored every candidate by summed
    matched-substring length across start/end reg names and netlist
    resources. Because every ancestor func's name is *itself* a substring
    of a descendant register's fully-qualified name (each level just
    prepends its own instance name), that scoring had no depth signal at
    all - it always favored the single longest candidate name, which in
    practice meant long auto-generated hash-suffixed interface-func wrapper
    names beat short, specific, actually-on-the-critical-path names. Seen
    for real on wireguard-fpga's decrypt path: the 58-char wrapper
    ``if8040c842_decrypt_dataflow_core_077e07da383ed36e_inst18`` scored 14112
    and won over the 29-char ``chacha20_chacha20_block_step`` (7056), even
    though the reported critical path ran entirely between two registers
    inside the latter - not merely nearby, but fully bounded within it.

    Returns a list of func names, best first (may be empty)."""
    endpoints = []
    for s in [path_report.start_reg_name, path_report.end_reg_name]:
        if s is not None:
            endpoints.append(s.lower())
    resource_strs = [r.lower() for r in path_report.netlist_resources]
    name_strs = endpoints + resource_strs
    if len(name_strs) == 0:
        return []
    # Candidate funcs = every func inside this plan's subtrees
    # EXCEPT the subtree roots and the main itself: the flattened netlist
    # prefixes every register name with the top/main entity name, so the
    # root would match everything and always win - a meaningless
    # attribution. Only a proper interior func is a usable hotspot; when
    # none matches the caller falls back to global rescaling.
    excluded = set()
    excluded.add(parser_state.LogicInstLookupTable[plan.main_inst].func_name)
    for subtree_root in plan.subtrees:
        excluded.add(parser_state.LogicInstLookupTable[subtree_root].func_name)
    candidates = _PIPELINED_FUNCTIONS(plan, parser_state)
    # The root of an AUTO_PIPELINE region is a meaningful attribution (the path
    # is inside it), a subtree root's too.
    region_root_funcs = {region.func_name for region in getattr(plan, "regions", ())}
    candidates |= region_root_funcs
    candidates -= excluded - region_root_funcs

    def _ranked(keyed):
        # keyed: func_name -> ascending-better sort key tuple. Name itself
        # is always the last key element so a hash-seed-salted set
        # iteration order never changes the result between two candidates
        # that otherwise tie exactly.
        return [
            kv[0] for kv in sorted(keyed.items(), key=lambda kv: kv[1], reverse=True)
        ]

    if len(endpoints) > 0:
        # Tier A: substring of every available endpoint name (both, or the
        # single one when the report only had one usable end) - a true
        # common ancestor of the path.
        both = {}
        for func_name in candidates:
            fl = func_name.lower()
            positions = [e.rfind(fl) for e in endpoints]
            if all(p >= 0 for p in positions):
                both[func_name] = (min(positions), len(fl), fl)
        if len(both) > 0:
            return _ranked(both)
        # Tier B: only reachable with two endpoints available and no
        # candidate spanning both - fall back to whichever endpoint(s) a
        # candidate does match.
        one = {}
        for func_name in candidates:
            fl = func_name.lower()
            positions = [e.rfind(fl) for e in endpoints if fl in e]
            if len(positions) > 0:
                one[func_name] = (max(positions), len(fl), fl)
        if len(one) > 0:
            return _ranked(one)
        # Tiers A and B again for region roots, found by their instances'
        # exact label paths (SYN.INSTANCE_LABEL_POSITION) when no name
        # matched. An AUTO_PIPELINE call is labeled with the wrapped
        # function's own name, and an imported function's func_name is
        # module-prefixed, so a region root's name can be in no register name
        # at all. Only after name matches, so a deeper function found by name
        # still wins.
        root_insts = {}
        for region in getattr(plan, "regions", ()):
            root_insts.setdefault(region.func_name, []).append(region.inst)
        both, one = {}, {}
        for func_name, insts in root_insts.items():
            fl = func_name.lower()
            positions = [
                max(SYN.INSTANCE_LABEL_POSITION(e, inst, parser_state) for inst in insts)
                for e in endpoints
            ]
            if all(p >= 0 for p in positions):
                both[func_name] = (min(positions), len(fl), fl)
            elif any(p >= 0 for p in positions):
                one[func_name] = (max(positions), len(fl), fl)
        if len(both) > 0:
            return _ranked(both)
        if len(one) > 0:
            return _ranked(one)

    # Tier C: no endpoint name usable at all (mangled beyond matching, or
    # the tool reports netlist resources but no register endpoint names) -
    # the pre-existing summed substring-length score, unchanged.
    scores = {}
    for func_name in candidates:
        fl = func_name.lower()
        s = 0
        for st in name_strs:
            if fl in st:
                s += len(fl)
        if s > 0:
            scores[func_name] = (s, len(fl), fl)
    return _ranked(scores)


def _PATH_REPORT_STAGE_INFO(path_report):
    # Entity-local pipeline stage numbers (REG_STAGEn_...) for logging only -
    # stage indices are local to the entity the FF lives in, never global.
    stages = []
    for s in [path_report.start_reg_name, path_report.end_reg_name]:
        if s is not None:
            m = re.search(r"stage(\d+)", s.lower())
            if m:
                stages.append(m.group(1))
    if len(stages) == 0:
        return ""
    return " local_stages=" + "->".join(stages)


def ATTRIBUTE_PATH_TO_FUNC(path_report, plan, parser_state):
    """Best-guess critical path attribution.
    Returns (func_name or None, local_stage_info string for logging)."""
    ranked = RANK_PATH_FUNC_CANDIDATES(path_report, plan, parser_state)
    best = ranked[0] if len(ranked) > 0 else None
    return best, _PATH_REPORT_STAGE_INFO(path_report)


def OPAQUE_PATH_DELAY_REFINEMENTS(path_report, plan, parser_state):
    """Zero-width text on this failing path.

    A stalled plan may need a better width here. Unrelated opaque modules and
    text outside this plan's geometry consumers remain at their zero estimate.
    """
    if SYN.HIER_SYN_MODE != "leaf":
        return set()
    if parser_state.path_delay_funcs is None:
        raise RuntimeError("Initialize delay scope with ADD_PATH_DELAY_TO_LOOKUP before refinement")
    candidates = set()
    roots = list(plan.subtrees) + [r.inst for r in getattr(plan, "regions", ())]
    for root in roots:
        for func in SUBTREE_FUNCTIONS(root, parser_state):
            logic = parser_state.FuncLogicLookupTable[func]
            if (
                logic.vhdl_module_text is not None
                and logic.delay_is_estimated
                and SYN.PATH_DELAY_IS_MEASURABLE(
                    logic, parser_state, refine_opaque=True
                )
                and (
                    ATTRIBUTION_BASIS(path_report, func) is not None
                    or ATTRIBUTION_BASIS(
                        path_report, VHDL.EMITTED_NAME(func, parser_state)
                    )
                    is not None
                )
            ):
                candidates.add(func)
    return candidates


def WHY_HOTSPOT_NOT_PIPELINABLE(func_name, parser_state, plan=None):
    """None if auto-pipelining can help this func; otherwise the reason it
    cannot subdivide the path attributed to it. Mirrors the two-part check
    the sweep uses before declaring a hotspot unpipelinable."""
    if plan is not None:
        targets, excluded = MINISWEEP_LOCK_TARGETS(func_name, plan, parser_state)
        if excluded and not targets:
            inst, blocker = next(iter(excluded.items()))
            return AUTO_PIPELINE.DESCRIBE_ADDED_LATENCY_BLOCKER(
                inst, blocker, parser_state
            )[0]
    h_logic = parser_state.FuncLogicLookupTable[func_name]
    if not h_logic.CAN_HAVE_ADDED_LATENCY(parser_state):
        return WHY_NOT_SLICEABLE(h_logic, parser_state)
    if not AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
        func_name, parser_state
    ):
        return "no sliceable logic beneath it"
    return None


def RESOLVE_PIPELINABLE_HOTSPOT(path_report, plan, parser_state):
    """Rank this path's candidate funcs and pick the deepest one that
    auto-pipelining can actually help - an unsliceable common ancestor (e.g.
    a wrapper with its own feedback_vars) must not mask a deeper-or-sibling
    candidate on the same path that is fully sliceable, or a real hotspot
    reads as unpipelinable and the sweep gives up early.

    Returns (hotspot_func or None, unpipelinable_reason or None,
    stage_info). unpipelinable_reason is only set when every ranked
    candidate was checked and none can be auto-pipelined - the honest
    "nothing here can help" case; hotspot_func is then the deepest (best
    attributed) candidate, for logging/blame purposes."""
    ranked = RANK_PATH_FUNC_CANDIDATES(path_report, plan, parser_state)
    stage_info = _PATH_REPORT_STAGE_INFO(path_report)
    if len(ranked) == 0:
        return None, None, stage_info
    hotspot_func = ranked[0]
    reason = WHY_HOTSPOT_NOT_PIPELINABLE(hotspot_func, parser_state, plan)
    if reason is None:
        return hotspot_func, None, stage_info
    for candidate in ranked[1:]:
        if WHY_HOTSPOT_NOT_PIPELINABLE(candidate, parser_state, plan) is None:
            return candidate, None, stage_info
    return hotspot_func, reason, stage_info


def _INSTS_CONFLICT(inst_a, inst_b):
    m = LOGIC.SUBMODULE_MARKER
    return (
        inst_a == inst_b
        or inst_a.startswith(inst_b + m)
        or inst_b.startswith(inst_a + m)
    )


def _IO_REGISTER_BITS(logic, direction, parser_state):
    """Return the bank width used by the existing VHDL I/O-register path."""
    ports = logic.inputs if direction == "input" else logic.outputs
    bits = 0
    try:
        for port in ports:
            bits += VHDL.C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(
                logic.wire_to_c_type[port], parser_state
            )
    except Exception:
        return None
    return bits


def _PARENT_INST_AND_LOCAL(inst_path):
    marker = LOGIC.SUBMODULE_MARKER
    if marker not in inst_path:
        return None, None
    return inst_path.rsplit(marker, 1)


def _TRACE_TRANSPARENT_DRIVER(logic, wire):
    """Follow only collapsed parent-scope aliases back to their source."""
    seen = set()
    while wire in logic.wire_driven_by and wire not in seen:
        seen.add(wire)
        wire = logic.wire_driven_by[wire]
    return wire


def _LOCKED_SOURCE_INSTANCE(parent_logic, parent_inst, wire, parser_state):
    """Return the immediate child instance driving ``wire``, if any.

    At this point aliases have been collapsed or followed.  Deliberately do
    not walk through a submodule/operator: a register is shared only when two
    locked helpers are connected by parent-scope wire plumbing with no logic
    in between.
    """
    marker = LOGIC.SUBMODULE_MARKER
    if marker not in wire:
        return None
    local_inst, port_expr = wire.split(marker, 1)
    if local_inst not in parent_logic.submodule_instances:
        return None
    source_logic = parser_state.FuncLogicLookupTable[
        parent_logic.submodule_instances[local_inst]
    ]
    if not any(
        port_expr == port
        or port_expr.startswith(port + ".")
        or port_expr.startswith(port + "[")
        for port in source_logic.outputs
    ):
        return None
    return parent_inst + marker + local_inst


def FIND_DIRECT_LOCKED_BOUNDARY_EDGES(plan, hotspot_func, parser_state):
    """Find direct producer->consumer edges among one mini-swept helper set.

    This intentionally uses elaborated connectivity rather than source order
    or a function-name convention.  A serial chain, fanout, and fanin remain
    distinguishable, while an intervening operation prevents false boundary
    coalescing.
    """
    targets = {
        inst
        for inst in plan.locked
        if parser_state.LogicInstLookupTable[inst].func_name == hotspot_func
    }
    edges = set()
    for consumer in sorted(targets):
        parent_inst, local_consumer = _PARENT_INST_AND_LOCAL(consumer)
        if parent_inst is None:
            continue
        parent_logic = parser_state.LogicInstLookupTable.get(parent_inst)
        if parent_logic is None:
            continue
        consumer_logic = parser_state.LogicInstLookupTable[consumer]
        for input_port in consumer_logic.inputs:
            try:
                driver = LOGIC.GET_SUBMODULE_INPUT_PORT_DRIVING_WIRE(
                    parent_logic, local_consumer, input_port
                )
            except KeyError:
                continue
            driver = _TRACE_TRANSPARENT_DRIVER(parent_logic, driver)
            producer = _LOCKED_SOURCE_INSTANCE(
                parent_logic, parent_inst, driver, parser_state
            )
            if producer in targets and producer != consumer:
                edges.add((producer, consumer))
    return sorted(edges)


def _MIN_COST_BIPARTITE_BOUNDARY_COVER(
    edges, output_cost, input_cost, prefer_output
):
    """Exact weighted vertex cover for direct helper connections.

    Each graph edge can be covered by a producer output bank or consumer
    input bank.  This is a bipartite minimum-cut problem; using the exact
    solution avoids an order-dependent greedy policy on branching dataflow.
    """
    forced_outputs = {
        producer
        for producer, consumer in edges
        if producer in output_cost and consumer not in input_cost
    }
    forced_inputs = {
        consumer
        for producer, consumer in edges
        if producer not in output_cost and consumer in input_cost
    }
    remaining_edges = [
        (producer, consumer)
        for producer, consumer in edges
        if producer not in forced_outputs and consumer not in forced_inputs
    ]
    left = sorted(
        {producer for producer, _consumer in remaining_edges if producer in output_cost}
    )
    right = sorted(
        {consumer for _producer, consumer in remaining_edges if consumer in input_cost}
    )
    usable_edges = [
        (producer, consumer)
        for producer, consumer in remaining_edges
        if producer in output_cost and consumer in input_cost
    ]
    uncovered = [
        (producer, consumer)
        for producer, consumer in remaining_edges
        if producer not in output_cost and consumer not in input_cost
    ]
    # A selected bank has a strictly positive integer capacity.  The scale
    # makes width the primary objective, number of banks second, and the
    # requested output/input orientation the deterministic final tie-break.
    scale = 4 * (len(left) + len(right) + 1)

    def capacity(bits, side):
        bits = max(1, int(bits if bits is not None else 1_000_000))
        side_penalty = 0 if (side == "output") == prefer_output else 1
        return bits * scale + 1 + side_penalty

    source = "__source__"
    sink = "__sink__"
    graph = {}

    def add_edge(u, v, cap):
        graph.setdefault(u, {})
        graph.setdefault(v, {})
        graph[u][v] = graph[u].get(v, 0) + cap
        graph[v].setdefault(u, 0)

    for producer in left:
        add_edge(source, ("out", producer), capacity(output_cost[producer], "output"))
    inf = sum(
        capacity(output_cost[p], "output") for p in left
    ) + sum(capacity(input_cost[c], "input") for c in right) + 1
    for producer, consumer in usable_edges:
        add_edge(("out", producer), ("in", consumer), inf)
    for consumer in right:
        add_edge(("in", consumer), sink, capacity(input_cost[consumer], "input"))

    # Edmonds-Karp is adequate here: mini-sweep groups are deliberately
    # bounded repeated helpers, and the implementation stays dependency-free.
    while True:
        parent = {source: None}
        queue = [source]
        for u in queue:
            for v, cap in sorted(graph.get(u, {}).items(), key=lambda item: str(item[0])):
                if cap > 0 and v not in parent:
                    parent[v] = u
                    queue.append(v)
                    if v == sink:
                        break
            if sink in parent:
                break
        if sink not in parent:
            break
        flow = None
        v = sink
        while parent[v] is not None:
            u = parent[v]
            flow = graph[u][v] if flow is None else min(flow, graph[u][v])
            v = u
        v = sink
        while parent[v] is not None:
            u = parent[v]
            graph[u][v] -= flow
            graph[v][u] = graph[v].get(u, 0) + flow
            v = u

    reachable = {source}
    queue = [source]
    for u in queue:
        for v, cap in graph.get(u, {}).items():
            if cap > 0 and v not in reachable:
                reachable.add(v)
                queue.append(v)
    selected_outputs = sorted(
        forced_outputs | {
            producer for producer in left if ("out", producer) not in reachable
        }
    )
    selected_inputs = sorted(
        forced_inputs | {
            consumer for consumer in right if ("in", consumer) in reachable
        }
    )
    return selected_outputs, selected_inputs, uncovered


def SET_MINISWEEP_BOUNDARY_STRATEGY(plan, hotspot_func, strategy, parser_state):
    """Choose boundary banks for one repeated mini-sweep helper group.

    The compact policies cover only direct helper-to-helper edges.  This
    leaves top-level endpoints unregistered by default and lets timing
    feedback request the progressively broader one-sided/both-sided fallback
    policies only when necessary.
    """
    valid = {
        "topology_output",
        "topology_input",
        "all_output",
        "all_input",
        "both",
    }
    if strategy not in valid:
        raise ValueError(f"Unknown mini-sweep boundary strategy: {strategy}")
    target_insts = sorted(
        inst
        for inst in plan.locked
        if parser_state.LogicInstLookupTable[inst].func_name == hotspot_func
    )
    if not target_insts:
        return False
    allow_io = hotspot_func not in parser_state.func_marked_no_add_io_regs
    can_input = {
        inst: allow_io
        and len(parser_state.LogicInstLookupTable[inst].inputs) > 0
        for inst in target_insts
    }
    can_output = {
        inst: allow_io
        and len(parser_state.LogicInstLookupTable[inst].outputs) > 0
        for inst in target_insts
    }
    for inst in target_insts:
        lock = plan.locked[inst]
        lock.has_input_regs = False
        lock.has_output_regs = False
        lock.boundary_strategy = strategy

    edges = FIND_DIRECT_LOCKED_BOUNDARY_EDGES(plan, hotspot_func, parser_state)
    selected_outputs = []
    selected_inputs = []
    uncovered = []
    if strategy == "both":
        selected_outputs = [inst for inst in target_insts if can_output[inst]]
        selected_inputs = [inst for inst in target_insts if can_input[inst]]
    elif strategy == "all_output":
        selected_outputs = [inst for inst in target_insts if can_output[inst]]
    elif strategy == "all_input":
        selected_inputs = [inst for inst in target_insts if can_input[inst]]
    else:
        output_cost = {
            inst: _IO_REGISTER_BITS(
                parser_state.LogicInstLookupTable[inst], "output", parser_state
            )
            for inst in target_insts
            if can_output[inst]
        }
        input_cost = {
            inst: _IO_REGISTER_BITS(
                parser_state.LogicInstLookupTable[inst], "input", parser_state
            )
            for inst in target_insts
            if can_input[inst]
        }
        selected_outputs, selected_inputs, uncovered = _MIN_COST_BIPARTITE_BOUNDARY_COVER(
            edges,
            output_cost,
            input_cost,
            prefer_output=(strategy == "topology_output"),
        )
    for inst in selected_outputs:
        plan.locked[inst].has_output_regs = True
    for inst in selected_inputs:
        plan.locked[inst].has_input_regs = True
    _, excluded = MINISWEEP_LOCK_TARGETS(hotspot_func, plan, parser_state)
    diagnostics = {
        "excluded_instances": {
            inst: {
                "blocker": blocker,
                "reason": AUTO_PIPELINE.DESCRIBE_ADDED_LATENCY_BLOCKER(
                    inst, blocker, parser_state
                )[0],
            }
            for inst, blocker in excluded.items()
        },
        "strategy": strategy,
        "direct_edges": [
            {"producer": producer, "consumer": consumer}
            for producer, consumer in edges
        ],
        "selected_outputs": selected_outputs,
        "selected_inputs": selected_inputs,
        "uncovered_edges": [
            {"producer": producer, "consumer": consumer}
            for producer, consumer in uncovered
        ],
    }
    plan.mini_sweep_boundary_diagnostics[hotspot_func] = diagnostics
    # A failing count before a new interior lock or boundary policy says
    # nothing about the smaller residual cut count around that new hardware.
    plan.last_failing_total_cuts = None
    return True


def TRY_NEXT_MINISWEEP_BOUNDARY_STRATEGY(plan, hotspot_func, parser_state):
    """Advance one bounded full-design boundary-policy A/B candidate."""
    target_locks = [
        plan.locked[inst]
        for inst in sorted(plan.locked)
        if parser_state.LogicInstLookupTable[inst].func_name == hotspot_func
    ]
    if not target_locks:
        return None
    current = target_locks[0].boundary_strategy
    order = [
        "topology_output",
        "topology_input",
        "all_output",
        "all_input",
        "both",
    ]
    try:
        next_index = order.index(current) + 1
    except ValueError:
        next_index = len(order)
    if next_index >= len(order):
        return None
    next_strategy = order[next_index]
    SET_MINISWEEP_BOUNDARY_STRATEGY(
        plan, hotspot_func, next_strategy, parser_state
    )
    return next_strategy


def MINISWEEP_LOCK_TARGETS(hotspot_func, plan, parser_state):
    """Eligible instances in the blamed MAIN, plus in-MAIN context blockers."""
    targets, excluded = [], {}
    marker = LOGIC.SUBMODULE_MARKER
    for inst in sorted(getattr(parser_state, "FuncToInstances", {}).get(hotspot_func, ())):
        if inst != plan.main_inst and not inst.startswith(plan.main_inst + marker):
            continue
        blocker = AUTO_PIPELINE.ADDED_LATENCY_BLOCKER(inst, parser_state)
        if blocker is None:
            targets.append(inst)
        else:
            excluded[inst] = blocker
    return targets, excluded


def DESCRIBE_EXCLUDED_MINISWEEP_INSTANCES(excluded, parser_state):
    if not excluded:
        return ""
    shown = 3
    descriptions = [
        AUTO_PIPELINE.DESCRIBE_ADDED_LATENCY_BLOCKER(inst, blocker, parser_state)[1]
        for inst, blocker in list(excluded.items())[:shown]
    ]
    if len(excluded) > shown:
        descriptions.append(f"... and {len(excluded) - shown} more")
    return f"; left {len(excluded)} instance(s) combinational (" + "; ".join(descriptions) + ")"


def REGION_LOCK_BLOCKER(region, plan, parser_state):
    """Why a mini-sweep lock may not go on `region`'s root or inside it, or
    None.

    A fixed (latency=) or capped (max_latency=) region owns its register
    count, and a lock inside it would decide part of that count.
    Every other member of the region's group is in this plan's MAIN or a
    peer's: a group is one key at one clock goal
    (AUTO.AUTO_PIPELINE_BINDING), and the lock goes into every member
    (SHARE_LOCK), which must realize one .latency. A locked root realizes
    its region from the lock (AUTO_PIPELINE._TAKE_HELD_REGION)."""
    if region.constraint.upper_bound() is not None:
        return "constrained AUTO_PIPELINE region"
    return None


def LOCK_BLOCKED_REASON(func, plan, targets, parser_state):
    """Why `func` may not be locked in this plan, or None.

    Shared by the mini-sweep and cross-pass lock carryover, so a carried lock
    obeys exactly the rules that created it.
    """
    # Never mini-sweep a subtree root (or the main): "isolating" the whole
    # subtree is just this sweep without the rest of the design, and
    # locking the root would freeze the entire plan. A subtree that is an
    # AUTO_PIPELINE region (its caller cannot absorb latency) is planned by
    # region enforcement instead, so its root follows the region rules below.
    region_insts = {region.inst for region in getattr(plan, "regions", ())}
    root_funcs = set(
        parser_state.LogicInstLookupTable[d].func_name
        for d in plan.subtrees
        if d not in region_insts
    )
    root_funcs.add(parser_state.LogicInstLookupTable[plan.main_inst].func_name)
    if func in root_funcs:
        return "subtree root"
    # Never lock around an AUTO_PIPELINE region, nor on or inside one whose
    # register count a constraint owns (latency= / max_latency=: see
    # AUTO_PIPELINE.PLAN_REGISTERS). An uncapped region's count is only
    # planned or a starting guess, so its root and interior take locks like
    # an untagged call site's would.
    for func_inst in targets:
        for region in getattr(plan, "regions", ()):
            if not _INSTS_CONFLICT(func_inst, region.inst):
                continue
            if region.inst.startswith(func_inst + LOGIC.SUBMODULE_MARKER):
                return "contains an AUTO_PIPELINE region"
            reason = REGION_LOCK_BLOCKER(region, plan, parser_state)
            if reason is not None:
                return reason
    func_logic = parser_state.FuncLogicLookupTable[func]
    if not func_logic.CAN_HAVE_ADDED_LATENCY(parser_state):
        return "cannot have added latency"
    if not AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
        func, parser_state
    ):
        return "no hierarchy allowing added latency"
    return None


def SUBTREE_FUNCTIONS(root, parser_state):
    """Deterministic descendants-before-parent order, shared funcs once."""
    result, seen = [], set()

    def visit(name):
        if name in seen:
            return
        seen.add(name)
        logic = parser_state.FuncLogicLookupTable[name]
        for child in sorted(set(logic.submodule_instances.values())):
            visit(child)
        result.append(name)

    visit(root if root in parser_state.FuncLogicLookupTable else
          parser_state.LogicInstLookupTable[root].func_name)
    return result


def SUBTREE_MODEL_FINGERPRINT(root, parser_state):
    """Hash of the subtree's delay model: per-function wire types, and each
    operator's delay, estimate flag and delay components. Without the delays of the
    functions around the operators, which follow from these: a build estimates one or
    takes it from an earlier run (SYN.SET_STORED_DELAY), such as the unregistered one
    of the very mini-sweep that found a lock, which then no longer matched."""
    values = []
    for name in SUBTREE_FUNCTIONS(root, parser_state):
        logic = parser_state.FuncLogicLookupTable[name]
        value = [name, sorted(getattr(logic, "wire_to_c_type", {}).items())]
        if SYN.PATH_DELAY_IS_PRIMITIVE(logic):
            value += [
                getattr(logic, "delay", None),
                getattr(logic, "delay_is_estimated", False),
                getattr(logic, "delay_components", None),
            ]
        values.append(value)
    return hashlib.sha256(
        json.dumps(values, sort_keys=True, default=str).encode()
    ).hexdigest()


def MEASURED_LOCK_MODEL(func, inst, parser_state):
    """Measure the subtree (frontier rules apply), then fingerprint it.

    Used before minimizing a hotspot and before matching a carried lock, so
    both sides of a carryover key see the same measured model.
    """
    descendants = SUBTREE_FUNCTIONS(inst, parser_state)
    if any(
        getattr(parser_state.FuncLogicLookupTable[f], "delay_is_estimated", False)
        for f in descendants
    ):
        SYN.MEASURE_DELAYS(descendants, parser_state)
    return SUBTREE_MODEL_FINGERPRINT(inst, parser_state)


def CARRIED_LOCK_KEY(plan, func, fingerprint, parser_state):
    """Carried locks are kept per owning MAIN. A lock found at one goal is in
    every same-goal MAIN's plan (SHARE_LOCK), so each stores its own copy."""
    main_name = parser_state.LogicInstLookupTable[plan.main_inst].func_name
    return (main_name, func, plan.target_mhz, fingerprint)


def LOAD_CARRIED_LOCKS(plan, parser_state, table, preserved_snapshot=None):
    """Re-bind this MAIN's compatible concrete locks after re-elaboration."""
    main_name = parser_state.LogicInstLookupTable[plan.main_inst].func_name
    funcs = sorted(
        {k[1] for k in CARRIED_LOCKS if k[0] == main_name and k[2] == plan.target_mhz}
    )
    restored_strategies = {}
    for func in funcs:
        targets, _excluded = MINISWEEP_LOCK_TARGETS(func, plan, parser_state)
        if not targets:
            continue
        reason = LOCK_BLOCKED_REASON(func, plan, targets, parser_state)
        if reason is not None:
            print(f"[sweep] Not reusing lock for {func} in {main_name}: {reason}", flush=True)
            continue
        fingerprint = MEASURED_LOCK_MODEL(func, targets[0], parser_state)
        lock = CARRIED_LOCKS.get(CARRIED_LOCK_KEY(plan, func, fingerprint, parser_state))
        if lock is None:
            print(
                f"[sweep] Not reusing lock for {func} in {main_name}: its measured delay model changed",
                flush=True,
            )
            continue
        loaded = []
        for inst in targets:
            if any(_INSTS_CONFLICT(inst, other) for other in plan.locked):
                continue
            if not AUTO_PIPELINE.CONCRETE_PIPELINE_COMPATIBLE(inst, lock.concrete, table, parser_state):
                continue
            if preserved_snapshot is not None and not AUTO_PIPELINE.CONCRETE_PIPELINE_CONTAINS(
                preserved_snapshot, plan.main_inst, inst, lock.concrete
            ):
                continue  # the preserved implementation is not this lock
            plan.locked[inst] = copy.deepcopy(lock)
            loaded.append(inst)
        if loaded:
            restored_strategies[func] = lock.boundary_strategy
            print(
                f"[sweep] Reusing concrete lock for {func} on {len(loaded)} instance(s) in {main_name}",
                flush=True,
            )
    # Boundary banks depend on this pass's topology, not the last instance
    # that populated the carryover cache.
    for func, strategy in sorted(restored_strategies.items()):
        SET_MINISWEEP_BOUNDARY_STRATEGY(plan, func, strategy, parser_state)
    return restored_strategies


def STORE_CARRIED_LOCKS(plans, parser_state):
    """Keep only the retained implementation's locks, keyed by owning MAIN."""
    for plan in plans.values():
        main_name = parser_state.LogicInstLookupTable[plan.main_inst].func_name
        for key in [k for k in CARRIED_LOCKS if k[0] == main_name and k[2] == plan.target_mhz]:
            del CARRIED_LOCKS[key]
        for inst, lock in sorted(plan.locked.items()):
            if lock.concrete is None:
                continue
            func = parser_state.LogicInstLookupTable[inst].func_name
            fingerprint = SUBTREE_MODEL_FINGERPRINT(inst, parser_state)
            CARRIED_LOCKS[CARRIED_LOCK_KEY(plan, func, fingerprint, parser_state)] = (
                copy.deepcopy(lock)
            )


def LINK_PEER_PLANS(plans):
    """Give each plan its peers: the other MAINs' plans at its clock goal."""
    for plan in plans.values():
        plan.peers = sorted(
            (
                other
                for other in plans.values()
                if other is not plan and other.target_mhz == plan.target_mhz
            ),
            key=lambda other: other.main_inst,
        )


def SHARE_LOCK(plan, func, parser_state, only_unlocked=False):
    """Apply this plan's lock on `func` to every eligible instance of `func`
    in its peers, the MAINs at the same clock goal: an interior that meets the
    goal in one instance meets it in all of them, and the instances of one
    AUTO_PIPELINE group must realize one .latency. A peer keeps its own
    boundary banks, chosen from its own topology, and replans with the lock.
    `only_unlocked` (carried locks) leaves a peer that already locks `func`,
    or replays a preserved implementation, as it is. Returns the peers that
    took the lock."""
    lock = next(
        (
            plan.locked[inst]
            for inst in sorted(plan.locked)
            if parser_state.LogicInstLookupTable[inst].func_name == func
        ),
        None,
    )
    if lock is None:
        return []
    took = []
    for peer in plan.peers:
        targets, _excluded = MINISWEEP_LOCK_TARGETS(func, peer, parser_state)
        if not targets or (
            only_unlocked
            and (
                any(inst in peer.locked for inst in targets)
                or getattr(peer, "realized_snapshot", None) is not None
            )
        ):
            continue
        peer_name = parser_state.LogicInstLookupTable[peer.main_inst].func_name
        reason = LOCK_BLOCKED_REASON(func, peer, targets, parser_state)
        if reason is not None:
            print(f"[sweep] Not applying the lock for {func} in {peer_name}: {reason}", flush=True)
            continue
        for inst in targets:
            for locked_inst in list(peer.locked):
                if _INSTS_CONFLICT(inst, locked_inst):
                    del peer.locked[locked_inst]
            peer.locked[inst] = copy.deepcopy(lock)
        SET_MINISWEEP_BOUNDARY_STRATEGY(peer, func, lock.boundary_strategy, parser_state)
        peer.needs_replan = True
        print(
            f"[sweep] Applying the lock for {func} to {len(targets)} instance(s) in "
            f"{peer_name}, also at {plan.target_mhz:g} MHz",
            flush=True,
        )
        took.append(peer)
    return took


def HOTSPOT_IS_LOCKED(hotspot_func, plan, parser_state):
    targets, _ = MINISWEEP_LOCK_TARGETS(hotspot_func, plan, parser_state)
    return bool(targets) and all(inst in plan.locked for inst in targets)


def TRY_HOTSPOT_MINISWEEP(hotspot_func, plan, parser_state):
    """Count one more consecutive attribution to hotspot_func (resetting other
    funcs' streaks); once it repeats MINISWEEP_HOTSPOT_STREAK times and
    mini-sweep budget remains, run the isolated mini-sweep. True if it
    locked the hotspot.

    A repeated, attributed helper is worth an early isolated probe:
    RUN_HOTSPOT_MINISWEEP measures that helper before making a lock, so an
    estimate elsewhere in the hierarchy is not a reason to keep densifying
    past a compact repeated solution. False leaves the caller's ordinary
    feedback (densify, region growth) to run."""
    plan.hotspot_streak[hotspot_func] = plan.hotspot_streak.get(hotspot_func, 0) + 1
    for f in list(plan.hotspot_streak.keys()):
        if f != hotspot_func:
            plan.hotspot_streak[f] = 0
    if (
        ((parser_state.LogicInstLookupTable[plan.main_inst].func_name, hotspot_func,
          plan.target_mhz) not in MINISWEEP_LOCK_HINTS
         and plan.hotspot_streak[hotspot_func] < MINISWEEP_HOTSPOT_STREAK)
        or plan.minisweeps_used >= MAX_MINISWEEPS
    ):
        return False
    plan.minisweeps_used += 1
    if not RUN_HOTSPOT_MINISWEEP(hotspot_func, plan, parser_state):
        return False
    plan.hotspot_streak[hotspot_func] = 0
    return True


def RUN_HOTSPOT_MINISWEEP(hotspot_func, plan, parser_state):
    """Isolated coarse sweep of one hotspot func.

    A nonzero result locks interior slices on eligible instances in this MAIN. Boundary
    registers are selected separately from the real parent dataflow: direct
    serial helpers share one bank instead of every instance receiving the old
    unconditional input-plus-output pair.
    """
    targets, excluded = MINISWEEP_LOCK_TARGETS(hotspot_func, plan, parser_state)
    if not targets:
        print(
            f"[sweep] No eligible instances of {hotspot_func} in {plan.main_inst}"
            + DESCRIBE_EXCLUDED_MINISWEEP_INSTANCES(excluded, parser_state),
            flush=True,
        )
        return False
    if HOTSPOT_IS_LOCKED(hotspot_func, plan, parser_state):
        return False  # already locked, sweeping it again changes nothing
    if LOCK_BLOCKED_REASON(hotspot_func, plan, targets, parser_state) is not None:
        return False
    inst = targets[0]
    # The coarse sweep's initial guess divides this func's delay by the
    # target period and only ever grows from there - an inflated estimated
    # delay would over-pipeline the lock from the start. Measure for real
    # (MEASURE_DELAYS skips stateful-subtree funcs; those keep the estimate
    # for the guess and the coarse loop self-corrects from below).
    # Keep MEASURE_DELAYS' state/frontier restrictions. Measure all the delays
    # its registers are placed by, not just the helper's total delay.
    MEASURED_LOCK_MODEL(hotspot_func, inst, parser_state)
    print(
        f"[sweep] Isolated coarse sweep of hotspot: {hotspot_func}"
        f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} "
        f"(goal {plan.target_mhz:.2f} MHz)",
        flush=True,
    )
    inst_sweep_state = InstSweepState()
    hint = MINISWEEP_LOCK_HINTS.get((
        parser_state.LogicInstLookupTable[plan.main_inst].func_name,
        hotspot_func, plan.target_mhz))
    if hint is not None:
        print(f"[latency memory] Starting mini-sweep of {hotspot_func} at remembered depth {hint}", flush=True)
    inst_sweep_state, met_latency, _tpl = DO_COARSE_THROUGHPUT_SWEEP(
        inst,
        plan.target_mhz,
        inst_sweep_state,
        parser_state,
        starting_guess_latency=hint,
        do_incremental_guesses=True,
        max_allowed_latency_mult=MAX_ALLOWED_LATENCY_MULT,
        stop_at_n_worse_result=4,
    )
    if not inst_sweep_state.met_timing or met_latency is None:
        print(
            f"[sweep] Hotspot {hotspot_func}"
            f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} could not meet "
            "timing in isolation.",
            flush=True,
        )
        return False
    # The lock adds IO register banks around every instance.  If the helper
    # already meets its isolated goal with zero internal cuts, those banks
    # would add latency without subdividing the blamed combinational path.
    # Leave it to normal boundary planning instead.  This is also important
    # for repeated helpers such as Divider's step function, which may already
    # be fast enough in isolation and must not acquire two gratuitous clocks
    # per instance merely because a different path was blamed at top level.
    if met_latency == 0:
        print(
            f"[sweep] Hotspot {hotspot_func}"
            f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} meets timing in "
            "isolation without internal cuts; not locking IO-only latency.",
            flush=True,
        )
        return False
    # Prove (near-)minimality before locking: the coarse loop stops at the
    # first PASSING latency, which may have overshot (its growth steps can
    # jump). Bisect between the largest known-FAILING latency and the met
    # one - reported slack is not usable for this (tools stop optimizing at
    # slack ~0), only pass/fail data points are.
    winner = inst_sweep_state.coarse_results[met_latency]
    initial_guess = inst_sweep_state.initial_guess_latency
    if met_latency > initial_guess:
        lo = initial_guess  # initial guess ran and failed
    else:
        lo = 0  # met on the first try - nothing below is proven
    hi = met_latency
    probes = 0
    while hi - lo > 1 and probes < MINISWEEP_TRIM_PROBES:
        probes += 1
        mid = (lo + hi) // 2
        print(
            f"[sweep] Hotspot minimality probe: {hotspot_func}"
            f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} at {mid} clks "
            f"(known failing: {lo}, met: {hi})",
            flush=True,
        )
        known = inst_sweep_state.coarse_results.get(mid)
        if known is not None:
            print(f"[sweep] Reusing measured hotspot candidate at {mid} cuts", flush=True)
        else:
            probe_state, _latency, _tpl = DO_COARSE_THROUGHPUT_SWEEP(
                inst,
                plan.target_mhz,
                InstSweepState(),
                parser_state,
                starting_guess_latency=mid,
                do_incremental_guesses=False,
                stop_at_latency=mid,
            )
            # @pipeline_latency calls inside can take more clocks than asked for
            mid, known = next(iter(probe_state.coarse_results.items()))
            if mid >= hi:
                break
        if known["met"]:
            hi, winner = mid, known
        else:
            lo = mid
    # Replace any conflicting (nested/containing) older locks
    for func_inst in targets:
        for locked_inst in list(plan.locked.keys()):
            if _INSTS_CONFLICT(func_inst, locked_inst):
                del plan.locked[locked_inst]
    _LOCK_CANDIDATE(plan, targets, winner, "topology_output", parser_state)
    boundary = plan.mini_sweep_boundary_diagnostics[hotspot_func]
    print(
        f"[sweep] Locked {hotspot_func}"
        f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} at "
        f"cuts={hi} "
        f"({len(boundary['selected_inputs'])} input + "
        f"{len(boundary['selected_outputs'])} output boundary bank(s), "
        f"{len(boundary['direct_edges'])} direct edge(s)) on "
        f"{len(targets)} instance(s) in {plan.main_inst}"
        + DESCRIBE_EXCLUDED_MINISWEEP_INSTANCES(excluded, parser_state),
        flush=True,
    )
    return True


def _LOCK_CANDIDATE(plan, insts, candidate, boundary_strategy, parser_state):
    """Lock these instances of one function in this plan to a BUILD_COARSE_CANDIDATE"""
    func_name = parser_state.LogicInstLookupTable[insts[0]].func_name
    fingerprint = SUBTREE_MODEL_FINGERPRINT(insts[0], parser_state)
    held = candidate["held"]
    for inst in insts:
        plan.locked[inst] = MiniSweepLock(
            held.latency,
            candidate["concrete"],
            input_ns=held.input_ns,
            output_ns=held.output_ns,
            boundary_strategy=boundary_strategy,
            model_fingerprint=fingerprint,
            winner_hash=candidate["hash"],
        )
    SET_MINISWEEP_BOUNDARY_STRATEGY(plan, func_name, boundary_strategy, parser_state)


def DEEPEN_LOCK(plan, hotspot_func, parser_state):
    """Lock a helper again with as many more clocks as it takes to shorten its longest
    stage. Timed alone it met the goal, but in the whole design a path between its own
    registers doesn't, and nothing outside the lock can split that path. False if no
    register shortens it."""
    insts = [
        inst
        for inst in sorted(plan.locked)
        if parser_state.LogicInstLookupTable[inst].func_name == hotspot_func
    ]
    lock = plan.locked[insts[0]]
    scheduler = AUTO_PIPELINE.PipelineScheduler(hotspot_func, parser_state)
    longest_ns = scheduler.for_latency(lock.latency).longest_stage_ns()
    deeper = scheduler.at_budget(longest_ns - AUTO_PIPELINE.SCHEDULE_RESOLUTION_NS)
    if deeper.latency <= lock.latency or deeper.longest_stage_ns() >= longest_ns:
        return False
    state = InstSweepState()
    state.coarse_latency = deeper.latency
    _tpl, candidate = BUILD_COARSE_CANDIDATE(insts[0], state, parser_state)
    _LOCK_CANDIDATE(plan, insts, candidate, lock.boundary_strategy, parser_state)
    print(
        f"[sweep] Locked {hotspot_func}"
        f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} deeper, at "
        f"cuts={state.coarse_latency} instead of {lock.latency}, on {len(insts)} "
        f"instance(s) in {plan.main_inst}",
        flush=True,
    )
    return True


def APPLY_LOCKS(plan, parser_state, TimingParamsLookupTable):
    """Give every locked instance its measured interior and the boundary banks chosen
    for it, and fix them."""
    for inst, lock in sorted(plan.locked.items()):
        AUTO_PIPELINE.CHECK_ADDED_LATENCY_CONTEXT(inst, parser_state)
        AUTO_PIPELINE.CHECK_FIXED_LATENCY_BOUNDARY(inst, parser_state)
        logic = parser_state.LogicInstLookupTable[inst]
        TimingParamsLookupTable = AUTO_PIPELINE.RESTORE_CONCRETE_PIPELINE(
            inst, lock.concrete, TimingParamsLookupTable, parser_state
        )
        if (lock.model_fingerprint != SUBTREE_MODEL_FINGERPRINT(inst, parser_state)
                and not lock.model_mismatch_reported):
            print(f"[sweep] Delay model changed for locked {logic.func_name}; "
                  "replaying its measured concrete interior unchanged.", flush=True)
            lock.model_mismatch_reported = True
        timing_params = TimingParamsLookupTable[inst]
        timing_params.SET_HAS_IN_REGS(lock.has_input_regs)
        timing_params.SET_HAS_OUT_REGS(lock.has_output_regs)
        timing_params.params_are_fixed = True
    return TimingParamsLookupTable


def GET_MAIN_INSTS_FOR_PATH_REPORT(path_report, parser_state, multimain_timing_params):
    # Same resolution + degradation behavior as the old sweep: single main
    # designs and tools without reg names (PYRTL) assume all mains
    all_main_insts = list(parser_state.main_mhz.keys())
    if len(all_main_insts) == 1:
        return set(all_main_insts)
    # A global instance's MAIN owns the paths shown to be inside it: those go
    # to it alone. A path with one end in an instance MAIN stays with the
    # other MAINs only, unless something inside the instance can take added
    # latency (GLOBAL_INST_MAIN_CAN_TAKE_LATENCY): a FIFO or a stateful module
    # cannot change the path, the user MAINs can.
    inst_mains = set(GLOBAL_INST_MAINS(parser_state))
    fixed_mains = {
        m
        for m in inst_mains
        if not GLOBAL_INST_MAIN_CAN_TAKE_LATENCY(m, parser_state)
    }
    if path_report.start_reg_name is None or path_report.end_reg_name is None:
        print(
            "WARNING: No start/end reg name in timing report! "
            "Assuming all clock domains had critical paths..."
        )
        return set(all_main_insts) - fixed_mains
    # An async global FIFO's paths inside its clk_cross instance go to its
    # side MAIN on the path's clock (both without a path group)
    for crossing in FIFO_CROSSINGS(parser_state):
        if SYN.PATH_ENDS_IN_INSTANCE(path_report, crossing.name):
            return FIFO_CROSSING_MAINS_FOR_PATH(crossing, path_report, parser_state)
    for main_inst in sorted(inst_mains):
        if SYN.PATH_ENDS_IN_MAIN(
            path_report,
            main_inst,
            parser_state,
            multimain_timing_params.TimingParamsLookupTable,
        ):
            return {main_inst}
    main_insts = SYN.GET_MAIN_INSTS_FROM_PATH_REPORT(
        path_report, parser_state, multimain_timing_params.TimingParamsLookupTable
    )
    # sky130 STA may report only flattened Yosys cell names ($auto/$abc).
    # Those are real endpoints without MAIN attribution, not evidence that
    # the path is outside every MAIN. Keep its measured failure as feedback.
    if not main_insts and SYN.SYN_TOOL is DEVICE_MODELS:
        return set(all_main_insts) - fixed_mains
    # One end inside an async FIFO's clk_cross instance, the other in no
    # MAIN (nextpnr can name an end by a top-level net, global_to_module[..]):
    # the FIFO's path, not one to drop
    if not main_insts:
        for crossing in FIFO_CROSSINGS(parser_state):
            if SYN.NAME_IN_INSTANCE(
                path_report.start_reg_name, crossing.name
            ) or SYN.NAME_IN_INSTANCE(path_report.end_reg_name, crossing.name):
                return FIFO_CROSSING_MAINS_FOR_PATH(crossing, path_report, parser_state)
    return main_insts - fixed_mains or main_insts


def FIFO_CROSSINGS(parser_state):
    """The FIFOs between clocks of the design's global FIFOs: their
    PY_TO_LOGIC.FifoCrossings, one per stream. A crossing's name is its
    clk_cross instance's label."""
    return [
        crossing
        for decl in getattr(parser_state, "pypeline_global_insts", {}).values()
        for crossing in decl.crossings
    ]


def FIFO_CROSSING_MAINS_FOR_PATH(crossing, path_report, parser_state):
    """The MAINs a path inside the FIFO `crossing` belongs to: of the two that
    write and read it, the one on the path's clock (its path group), or both
    without one."""
    group = (getattr(path_report, "path_group", None) or "").lower()
    mains = {crossing.write_main, crossing.read_main}
    on_clock = {
        m
        for m in mains
        if ("clk_" + VHDL.CLK_EXT_STR(m, parser_state)).lower() == group
    }
    return on_clock or mains


def RESET_DISTRIBUTION_PATH(path_report, parser_state, params):
    """(reset, source MAIN inst or None, reset MAIN inst) when a timing path
    can only be a reset's distribution: it ends in a MAIN that resets with
    `reset` (ParserState.main_resets), and it starts at that reset's pin
    (source None, the pin's name outside every MAIN, or the input port a
    tool reports as `start_port_name`) or in the one MAIN that
    drives that reset Wire while no other global wire it drives reaches the
    reset MAIN, directly or through any other MAIN (each taken as passing
    every wire it reads, a writer's read-back of its own wire included, to
    every wire it writes, as its logic may do in the same cycle). The wires
    each MAIN writes and reads come from ParserState.global_wire_access. A
    reset takes no pipeline registers (each register it resets
    sees it in the same cycle), so the sweep reports such a path instead of
    pipelining its MAINs. None for any other path, including one the source
    MAIN's other wires could carry."""
    main_resets = getattr(parser_state, "main_resets", None) or {}
    start, end = path_report.start_reg_name, path_report.end_reg_name
    if start is None:
        # A tool that names no start register for a path from a top-level
        # input reports the input port separately (DEVICE_MODELS)
        start = getattr(path_report, "start_port_name", None)
    if not main_resets or start is None or end is None:
        return None
    tpl = params.TimingParamsLookupTable

    def main_of(name):
        for main_inst in sorted(parser_state.main_mhz, key=len, reverse=True):
            if SYN.NAME_IN_MAIN(name, main_inst, parser_state, tpl):
                return main_inst
        return None

    # The global wires the functions under each MAIN write, and read (a writer
    # that reads its own wire back reads it too)
    writes_of, reads_of = {}, {}
    for wire, uses in parser_state.global_wire_access.items():
        for use in uses.values():
            for main in use.mains:
                if use.writes:
                    writes_of.setdefault(main, set()).add(wire)
                if use.reads or use.readback is not None:
                    reads_of.setdefault(main, set()).add(wire)

    reset_main = main_of(end)
    if reset_main not in main_resets:
        return None
    reset = main_resets[reset_main].source
    start_main = main_of(start)
    if reset in parser_state.input_wires:
        pin = re.escape(reset.lower())
        if start_main is None and re.match(pin + r"($|[^a-z0-9_]|_ibuf)", start.lower()):
            return reset, None, reset_main
        return None
    drivers = writes_of.get(start_main, set()) if start_main else set()
    if start_main is None or start_main == reset_main or reset not in drivers:
        return None
    reads = {m: reads_of.get(m, set()) for m in parser_state.main_mhz}
    carried = frontier = drivers - {reset}
    while frontier:
        reached = set()
        for main_inst in parser_state.main_mhz:
            if main_inst not in (start_main, reset_main) and reads[main_inst] & frontier:
                reached |= writes_of.get(main_inst, set())
        frontier = reached - carried
        carried = carried | frontier
    if carried & (reads[reset_main] - {reset}):
        return None
    return reset, start_main, reset_main


def RESET_PATH_STOPS_PLAN(plan, curr_mhz):
    """Whether a failing RESET_DISTRIBUTION_PATH at curr_mhz stops `plan`:
    unless an earlier iteration of the plan achieved more. Then the reset's
    fanout grew with the registers added since that iteration, and that
    iteration shows the reset is not the MAIN's limit, so the sweep's normal
    feedback goes on (and it keeps its best result)."""
    achieved = round(curr_mhz, 3)
    return not any(
        (record.get("achieved_mhz") or 0.0) > achieved for record in plan.history
    )


def RESET_DISTRIBUTION_DESCRIPTION(reset_path, parser_state):
    """One line naming a RESET_DISTRIBUTION_PATH: the reset, where it comes
    from and the MAIN it resets."""
    reset, source, reset_main = reset_path
    func = parser_state.LogicInstLookupTable[reset_main].func_name
    origin = (
        "its pin" if source is None
        else f"{parser_state.LogicInstLookupTable[source].func_name}, which drives it"
    )
    return f"reset {reset} from {origin}, to the registers it resets in {func}"


def PRINT_RESET_DISTRIBUTION(printed, reset_path, curr_mhz, target_mhz, parser_state):
    """Say once per sweep and reset path why a failing path is not
    pipelined: it is the reset's fanout (RESET_DISTRIBUTION_PATH)."""
    if reset_path in printed:
        return
    printed.add(reset_path)
    reset, source, reset_main = reset_path
    fix = (
        f"bring {reset} in through registers of a MAIN that drives a reset Wire"
        if source is None
        else "register it again in "
        f"{parser_state.LogicInstLookupTable[source].func_name}, nearer its users"
    )
    print(
        f"[sweep] WARNING: a failing {curr_mhz:.2f} MHz path ({target_mhz:.2f} MHz goal) "
        f"is the distribution of {RESET_DISTRIBUTION_DESCRIPTION(reset_path, parser_state)}. "
        f"Pipeline registers cannot be added to a reset: {fix}, or lower the clock "
        "goal. Keeping best result.",
        flush=True,
    )


def GLOBAL_INST_MAINS(parser_state):
    """{MAIN name: PY_TO_LOGIC.GlobalInstDecl} of a design's global instances
    and FIFOs (Inst[f], Fifo[T]): each MAIN holding a declaration's hardware
    (decl.main_names: an async FIFO's two side MAINs, never its crossing)."""
    return {
        name: decl
        for decl in getattr(parser_state, "pypeline_global_insts", {}).values()
        for name in decl.main_names
    }


def GLOBAL_INST_MAIN_CAN_TAKE_LATENCY(main_inst, parser_state):
    """True if something inside a global instance's MAIN, which itself takes
    no added latency, can: an AUTO_PIPELINE call site whose instance
    AUTO_PIPELINE.ADDED_LATENCY_BLOCKER clears, as in Inst[AUTO_PIPELINE(f)].
    A FIFO or another stateful module has none."""
    table = parser_state.LogicInstLookupTable
    stack = [main_inst]
    while stack:
        inst = stack.pop()
        logic = table.get(inst)
        if logic is None:
            continue
        for leaf in logic.submodule_instances:
            child = f"{inst}{LOGIC.SUBMODULE_MARKER}{leaf}"
            if child not in table:
                continue
            if (
                leaf in logic.sub_inst_to_auto_pipeline_latency
                and AUTO_PIPELINE.ADDED_LATENCY_BLOCKER(child, parser_state) is None
            ):
                return True
            stack.append(child)
    return False


def MAIN_DISPLAY_NAME(main_func_name, parser_state):
    """How timing reports name a MAIN: a global instance's or FIFO's MAIN by
    its declaration, `global FIFO rx [top.py:14]`; any other MAIN by its
    function name."""
    decl = GLOBAL_INST_MAINS(parser_state).get(main_func_name)
    return main_func_name if decl is None else decl.describe()


def PATH_MAIN_ROLES(path_report, parser_state, multimain_timing_params):
    """Each MAIN's role on one timing path, read from hierarchical names.

    GET_MAIN_INSTS_FOR_PATH_REPORT implicates every MAIN with a cell on the
    path. A valid/ready handshake between two registers of one MAIN can pass
    through other MAINs' stream wrappers and FSMs: those MAINs are on the path,
    but their auto-pipelining cannot register it. Seen for real (WireGuard,
    shared, 70 MHz): a testbench byte-source path crossed the shared ChaCha
    wrapper and both dataflows' FSMs, then drove all three plans ahead of
    their own paths -- ChaCha grew while its arithmetic already met.

    Returns None without hierarchy evidence (one MAIN, or names no MAIN
    entity prefixes, e.g. PyRTL or sky130 instance names); callers then treat
    every implicated MAIN as owning the path. Otherwise {main inst: role},
    role a dict:
      relation  "endpoint" (owns the start or end register) or "through"
      start/end whether it owns that endpoint
      names     the path's names inside this MAIN
      reach     some of those can hold added latency (ADDED_LATENCY_BLOCKER
                is None for the owning instance), or could not be placed
      blockers  [(func, reason)] of the instances blocking the others
      crossing  "through" without reach while another MAIN with a goal owns
                an endpoint: that owner reports the failure; this MAIN
                cannot change the path and takes no feedback from it
    """
    if len(parser_state.main_mhz) <= 1:
        return None
    by_main = SYN.PATH_CELLS_BY_MAIN(
        path_report, parser_state, multimain_timing_params.TimingParamsLookupTable
    )
    if not by_main:
        return None
    roles = {}
    for main_inst, row in by_main.items():
        reach = False
        blockers = {}
        for _name, owner in row["cells"]:
            if owner is None:
                reach = True
                continue
            blocker = AUTO_PIPELINE.ADDED_LATENCY_BLOCKER(owner, parser_state)
            if blocker is None:
                reach = True
                continue
            logic = parser_state.LogicInstLookupTable[blocker]
            blockers.setdefault(logic.func_name, WHY_NOT_SLICEABLE(logic, parser_state))
        roles[main_inst] = dict(
            relation="endpoint" if row["start"] or row["end"] else "through",
            start=row["start"] is not None,
            end=row["end"] is not None,
            names=[name for name, _owner in row["cells"]],
            reach=reach,
            blockers=sorted(blockers.items()),
            crossing=False,
        )
    owned = any(
        role["relation"] == "endpoint"
        and SYN.GET_TARGET_MHZ(main_inst, parser_state) is not None
        for main_inst, role in roles.items()
    )
    for role in roles.values():
        role["crossing"] = owned and role["relation"] == "through" and not role["reach"]
    return roles


def PATH_OWNING_MAINS(path_report, parser_state, multimain_timing_params):
    """GET_MAIN_INSTS_FOR_PATH_REPORT minus the MAINs the path only crosses
    (PATH_MAIN_ROLES): the MAINs whose verdict and implementation the path
    belongs to."""
    mains = GET_MAIN_INSTS_FOR_PATH_REPORT(
        path_report, parser_state, multimain_timing_params
    )
    if len(mains) <= 1:
        return mains
    roles = PATH_MAIN_ROLES(path_report, parser_state, multimain_timing_params)
    if roles is None:
        return mains
    return {m for m in mains if not (m in roles and roles[m]["crossing"])}


def _SERIALIZE_MAIN_ROLES(path_report, parser_state, params):
    """{"main_roles": {MAIN func: role}} for an observation path record when
    the path implicates several MAINs and names carry hierarchy, else {}."""
    if (
        len(parser_state.main_mhz) <= 1
        or path_report.start_reg_name is None
        or path_report.end_reg_name is None
    ):
        return {}
    if len(GET_MAIN_INSTS_FOR_PATH_REPORT(path_report, parser_state, params)) <= 1:
        return {}
    roles = PATH_MAIN_ROLES(path_report, parser_state, params)
    if roles is None:
        return {}
    return {
        "main_roles": {
            parser_state.LogicInstLookupTable[m].func_name: {
                "relation": r["relation"],
                "crossing": r["crossing"],
                "reach": r["reach"],
                "blocked_by": [f"{f}: {why}" for f, why in r["blockers"]],
            }
            for m, r in sorted(roles.items())
        }
    }


def SCOPED_PATH_REPORT(path_report, main_inst, roles):
    """path_report as seen from one MAIN, for attribution: endpoints and
    netlist resources that belong to OTHER MAINs are dropped (names no MAIN
    prefixes stay). Shared helpers have one func name in every MAIN, so an
    unscoped substring match can blame this MAIN's plan for a cell of another
    MAIN's instance (seen for real: the encrypt plan blamed
    prep_auth_data_fsm from a cell in the decrypt instance). Without roles,
    the report itself."""
    if roles is None or main_inst not in roles:
        return path_report
    others = set()
    for other_inst, role in roles.items():
        if other_inst != main_inst:
            others.update(role["names"])
    scoped = copy.copy(path_report)
    if path_report.start_reg_name in others:
        scoped.start_reg_name = None
    if path_report.end_reg_name in others:
        scoped.end_reg_name = None
    scoped.netlist_resources = {
        name for name in (getattr(path_report, "netlist_resources", None) or ())
        if name not in others
    }
    return scoped


def DESCRIBE_CROSSING(path_report, roles, parser_state):
    """One line naming the MAINs a path only crosses (role "crossing") and
    what blocks registers in each, e.g.
    'chacha20_pipeline_shared (pipeline_func: state_regs)'."""
    parts = []
    for main_inst, role in sorted(roles.items()):
        if not role["crossing"]:
            continue
        name = parser_state.LogicInstLookupTable[main_inst].func_name
        if role["blockers"]:
            name += " (" + ", ".join(f"{f}: {why}" for f, why in role["blockers"]) + ")"
        parts.append(name)
    return ", ".join(parts)


def RECORD_CROSSING(crossings, printed, main_inst, path_report, curr_mhz, roles, parser_state):
    """Keep a failing path that main_inst only crosses (PATH_MAIN_ROLES) for
    its iteration record, and say once per sweep why it does not re-pipeline
    that MAIN. FEEDBACK_PATHS orders failing paths worst first, so the first
    path per register-bank pair is the worst one."""
    key = SYN.PATH_EVIDENCE_KEY(path_report)
    row = crossings.setdefault(main_inst, {})
    if key in row:
        return
    owners = sorted(
        parser_state.LogicInstLookupTable[m].func_name
        for m, r in roles.items()
        if r["relation"] == "endpoint"
    )
    blockers = [f"{f}: {why}" for f, why in roles[main_inst]["blockers"]]
    row[key] = {
        "owner_mains": owners,
        "achieved_mhz": round(curr_mhz, 3),
        "start_reg_name": path_report.start_reg_name,
        "end_reg_name": path_report.end_reg_name,
        "blocked_by": blockers,
    }
    if (main_inst, key) in printed:
        return
    printed.add((main_inst, key))
    name = parser_state.LogicInstLookupTable[main_inst].func_name
    print(
        f"[sweep] NOTE: a failing {curr_mhz:.2f} MHz path between registers of "
        f"{', '.join(owners)} crosses {name}"
        + (f" ({', '.join(blockers)})" if blockers else "")
        + ", whose logic on it cannot hold added latency; it is reported under "
        f"{', '.join(owners)} and does not re-pipeline {name}.",
        flush=True,
    )


def ATTRIBUTION_BASIS(path_report, func_name, plan=None, parser_state=None):
    """How an attribution of path_report to func_name is evidenced, so a
    message can say what was measured and what was guessed:
      "inside"   the name is in every available endpoint (the path's
                 registers are inside func_name)
      "endpoint" in one endpoint name only
      "cells"    only in netlist cell/net names: the path passes through its
                 logic
    None when the name is in none of them (e.g. named from the instance
    hierarchy instead, see PATH_MAIN_ROLES). Given the plan, an endpoint also
    holds a region root of func_name whose instance's label path is in it
    (RANK_PATH_FUNC_CANDIDATES)."""
    if func_name is None:
        return None
    fl = func_name.lower()
    endpoints = [
        e.lower() for e in (path_report.start_reg_name, path_report.end_reg_name) if e
    ]
    root_insts = [
        region.inst
        for region in (getattr(plan, "regions", ()) if plan is not None else ())
        if region.func_name == func_name
    ]

    def holds(e):
        return fl in e or any(
            SYN.INSTANCE_LABEL_POSITION(e, inst, parser_state) >= 0 for inst in root_insts
        )

    if endpoints and all(holds(e) for e in endpoints):
        return "inside"
    if any(holds(e) for e in endpoints):
        return "endpoint"
    if any(fl in r.lower() for r in (getattr(path_report, "netlist_resources", None) or ())):
        return "cells"
    return None


def DESCRIBE_HOTSPOT_LOCATION(basis, func_desc):
    """Where the critical path is, worded by what the attribution rests on
    (ATTRIBUTION_BASIS, or "hierarchy" for an instance-hierarchy blocker)."""
    if basis == "inside":
        return f"the critical path runs inside {func_desc}"
    if basis == "endpoint":
        return f"the critical path starts or ends in {func_desc}"
    if basis == "cells":
        return (
            f"the critical path passes through logic of {func_desc} "
            "(matched by netlist cell names; no register of the path is inside it)"
        )
    if basis == "hierarchy":
        return (
            f"every cell of the critical path in this MAIN sits in {func_desc} "
            "(by instance hierarchy)"
        )
    return f"the critical path was attributed to {func_desc}"


# Two whole-design results whose worst achieved/target ratios differ by less
# than this are the same result (the same 1%-of-target rule same_mhz_count
# uses): another criterion decides between them.
SNAPSHOT_TIE_TOLERANCE = 0.01


def SNAPSHOT_BETTER(candidate, best, tolerance=SNAPSHOT_TIE_TOLERANCE):
    """Is the candidate synthesized implementation a better result to keep than
    the best so far? Each is (whole-design worst ratio, own-path worst ratio
    capped at 1.0, total pipeline stages):
      1. meeting every goal beats not; otherwise a whole-design ratio more
         than `tolerance` higher wins;
      2. within tolerance: meeting every plan's own paths beats not, then a
         plan own-path ratio more than `tolerance` higher;
      3. still tied: fewer pipeline stages (fewer registers, and fewer lanes in
         latency-sized designs);
      4. otherwise the earlier result stays.
    Seen for real (WireGuard, shared, 70 MHz): every iteration failed on the
    same testbench handshake path, 65.407 vs 65.389 MHz. The old
    highest-ratio rule kept the iteration whose ChaCha own path still failed
    and whose deeper Poly1305 body sized 7 multiplier lanes (960 DSPs, over
    capacity) over one with every own path met and 5 lanes."""
    if best is None:
        return True
    (c_all, c_own, c_stages), (b_all, b_own, b_stages) = candidate, best
    if (c_all >= 1.0) != (b_all >= 1.0):
        return c_all >= 1.0
    if abs(c_all - b_all) > tolerance:
        return c_all > b_all
    if (c_own >= 1.0) != (b_own >= 1.0):
        return c_own >= 1.0
    if abs(c_own - b_own) > tolerance:
        return c_own > b_own
    return c_stages < b_stages


def PRINT_FLOOR_REPORT(plan, parser_state):
    for subtree_root, (blame, _hard) in plan.whole_operators.items():
        root_logic = parser_state.LogicInstLookupTable[subtree_root]
        total_ns = SYN.DELAY_NS(root_logic)
        floor = None if blame is None else 1000.0 / blame.ns
        msg = (
            f"[sweep] main={parser_state.LogicInstLookupTable[plan.main_inst].func_name} "
            f"subtree={root_logic.func_name} comb delay ~{total_ns:.1f} ns, "
            f"target {plan.target_period_ns:.1f} ns ({plan.target_mhz:.1f} MHz)"
        )
        if floor is None or floor >= plan.target_mhz:
            msg += ", no estimated span limit below the goal"
        else:
            soft_str = "" if blame.hard else " (soft)"
            msg += (
                f", estimated frequency ceiling{soft_str} ~{floor:.1f} MHz due to "
                f"{blame.inst_path.split(LOGIC.SUBMODULE_MARKER)[-1]} "
                f"({blame.reason}, {blame.ns:.1f} ns unsliceable)"
            )
            if blame.reason == "mux":
                msg += (
                    "\n[sweep] One delay stands for MUXes of every width with this "
                    "tool; this estimate is not a timing verdict"
                )
            elif blame.hard:
                msg += (f"\n[sweep] Estimated unsliceable span exceeds the {plan.target_mhz:.1f} MHz stage budget "
                        "under the current placement model; this estimate is not a timing verdict")
            else:
                msg += (
                    f"\n[sweep] WARNING: estimated soft ceiling {floor:.1f} MHz is below the {plan.target_mhz:.1f} MHz goal - "
                    "stateful delay estimates require in-context measurement; boundary registers may cut IO paths"
                )
        print(msg, flush=True)


def RUN_AS_WRITTEN_CHECKS(goal_mains, parser_state):
    """Optional standalone diagnostics for planless mains in full hierarchy mode.

    Default sweeps use the required full-design reports for their verdicts.
    This diagnostic never assigns the reported internal path to geometry.
    """
    results = {}  # main inst -> standalone MHz
    if len(goal_mains) == 0:
        return results
    zero_clk_tpl = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
    my_thread_pool = ThreadPool(processes=SYN.GET_NUM_PROCESSES())
    main_inst_to_async_result = {}
    for main_inst, target_mhz in goal_mains:
        main_logic = parser_state.LogicInstLookupTable[main_inst]
        print(
            f"Synthesizing function: {main_logic.func_name} (as-written timing check)",
            flush=True,
        )
        main_inst_to_async_result[main_inst] = my_thread_pool.apply_async(
            SYN.RUN_INST_SYN_AND_REPORT_TIMING,
            (main_inst, main_logic, parser_state, zero_clk_tpl),
            {"run_purpose": "as_written_check"},
        )
    for main_inst, target_mhz in goal_mains:
        main_logic = parser_state.LogicInstLookupTable[main_inst]
        parsed_timing_report = main_inst_to_async_result[main_inst].get()
        path_reports = list(parsed_timing_report.path_reports.values())
        if len(path_reports) != 1 or path_reports[0].path_delay_ns is None:
            print(
                f"[sweep] WARNING: as-written check for {main_logic.func_name} "
                "did not report a usable timing path",
                flush=True,
            )
            continue
        mhz = 1000.0 / path_reports[0].path_delay_ns
        results[main_inst] = mhz
        if mhz >= target_mhz:
            verdict = "PASS"
        else:
            verdict = "FAIL: restructure the design or lower the clock goal"
        print(
            f"[sweep] {main_logic.func_name} synthesized as written "
            f"(standalone check): {mhz:.2f} MHz vs {target_mhz:.2f} MHz goal "
            f"- {verdict}",
            flush=True,
        )
    return results


# ─────────────────────────────────────────────
# Plan accounting: cuts, the registers in a row of each pipeline of a plan, and
# how it places them (AUTO_PIPELINE.PLAN_REGISTERS)
# ─────────────────────────────────────────────


def PLAN_TOTAL_CUTS(plan):
    return sum(pipeline.cuts for pipeline in plan.regions + plan.pipelines)


def PLAN_TRIMMABLE_CUTS(plan):
    return sum(
        pipeline.cuts
        for pipeline in plan.regions + plan.pipelines
        if not pipeline.constraint.is_fixed()
    )


def PLAN_PREDICTED_STAGE_NS(plan):
    """The longest stage of the plan's pipelines by the delays as measured, in ns"""
    return max((p.predicted_ns for p in plan.regions + plan.pipelines), default=0.0)


def PLAN_PLACEMENT_FINGERPRINT(plan):
    return PIPELINE_PLACEMENT_FINGERPRINT(
        {p.inst: p.placements for p in plan.regions + plan.pipelines}, plan.locked
    )


@SYN.PHASED("sweep planning")
def DO_PLANNED_THROUGHPUT_SWEEP(parser_state, multimain_timing_params):
    """One full-design synthesis per iteration. AUTO_PIPELINE.PLAN_REGISTERS turns
    the clock goals into registers by schedule; timing report attribution decides
    what to change when timing fails."""
    NEXT_SWEEP_HISTORY_RUN()
    # Build a plan per main that has a target and something cuttable
    plans = {}
    planless_goal_mains = []
    for main_inst in parser_state.main_mhz:
        target_mhz = SYN.GET_TARGET_MHZ(main_inst, parser_state)
        if target_mhz is None:
            continue
        subtrees = AUTO_PIPELINE.COLLECT_CUT_SUBTREES(main_inst, parser_state)
        if len(subtrees) == 0:
            main_logic = parser_state.LogicInstLookupTable[main_inst]
            # A zero-delay main (FUNC_WIRES rewiring, bit manipulation, clock
            # crossing, ...) trivially meets any goal and has no timing path
            # worth synthesizing - skip it silently (no as-written check, no
            # "nothing auto-pipelining can help" note).
            if SYN.LOGIC_IS_ZERO_DELAY(main_logic, parser_state, allow_none_delay=True):
                continue
            print(
                f"[sweep] {main_logic.func_name} has a {target_mhz:.2f} MHz goal but "
                "contains nothing auto-pipelining can help (no sliceable logic and "
                "no AUTO_PIPELINE regions) - the goal is met only if the design "
                "meets timing as written (checked below).",
                flush=True,
            )
            planless_goal_mains.append((main_inst, target_mhz))
            continue
        plan = MainSweepPlan(main_inst, target_mhz)
        plan.subtrees = subtrees
        plans[main_inst] = plan
    LINK_PEER_PLANS(plans)

    # Full-design reports verify planless MAINs. Only explicit full-hierarchy
    # characterization retains the additional informational standalone checks.
    as_written_mhz = (
        RUN_AS_WRITTEN_CHECKS(planless_goal_mains, parser_state)
        if not NO_SWEEP and SYN.HIER_SYN_MODE == "full" else {}
    )

    # NOTE on budget calibration: cut counts are anchored to reality by the
    # eligible combinational frontiers collected in the presynth wave
    # (PipelineScheduler._behind_logic). Surrounding stateful hierarchy and
    # blocked-only helpers stay estimated; nothing is synthesized here.

    # Independent AUTO_PIPELINE call sites belong to their owning MAIN's plan.
    # Explicit constraints/seeds under goal-less MAINs still apply (no period).
    planless_regions = []
    for region in AUTO_PIPELINE.COLLECT_AUTO_PIPELINE_REGIONS(parser_state):
        owner = next(
            (
                plan
                for main_inst, plan in plans.items()
                if region.inst.startswith(main_inst + LOGIC.SUBMODULE_MARKER)
            ),
            None,
        )
        if owner is None:
            planless_regions.append(region)
        else:
            owner.regions.append(region)
    for plan in plans.values():
        plan.pipelines = AUTO_PIPELINE.COLLECT_PLANNED_PIPELINES(
            plan.subtrees, plan.regions, parser_state
        )

    # AUTO_MULTI_CYCLE multi-cycle paths start at their elaborated counts; a failing
    # report whose critical path is one of them raises that count instead of
    # adding pipelining (AUTO_MULTI_CYCLE_FEEDBACK)
    auto_multi_cycle_groups = AUTO_MULTI_CYCLE.COLLECT_AUTO_MULTI_CYCLE_GROUPS(parser_state)
    AUTO_MULTI_CYCLE.SEED_COUNTS(parser_state, multimain_timing_params)
    best_auto_multi_cycle = None
    met_snapshot_auto_multi_cycle = None
    # main inst -> AUTO_MULTI_CYCLE limit blame, for planless mains stopped by a cap
    planless_auto_multi_cycle_blame = {}

    best_tpl = None
    best_score = None
    best_key = None
    # sweep_history.json provenance: main inst -> the record each synthesized
    # iteration appended; snapshots keep a reference to their iteration's
    # dict so a restored table reports the iteration it came from
    iter_records = {}
    best_iter_records = None
    met_snapshot_iter_records = None
    final_iter_records = None
    fallback_attempted_funcs = set()  # Measurements already tried by this sweep.
    iteration = 0
    # main_inst -> (curr_mhz, met, target_mhz) for goal-having mains with no
    # plan (nothing cuttable) - their failing reports must still fail the build
    planless_results = {}
    # Post-met stage trimming state (--pipeline_min_effort)
    trim_iters_used = 0
    met_snapshot_tpl = None
    met_snapshot_cuts = None
    met_snapshot_plan_pipelines = None
    met_snapshot_plan_locks = None
    met_snapshot_plan_boundary_diagnostics = None
    best_plan_pipelines = None
    best_plan_locks = None
    best_plan_boundary_diagnostics = None
    seen_implementations = {}
    synthesis_attempts = 0
    synthesis_budget = MAX_SWEEP_ITERS
    repeated_decisions = 0
    preserved_mains = getattr(multimain_timing_params, "confirmation_preserved_mains", None) or {}
    # Consumed once: a later sweep on these params must not reuse stale snapshots.
    multimain_timing_params.confirmation_preserved_mains = {}
    for plan in plans.values():
        plan.needs_replan = True
        plan.realized_snapshot = preserved_mains.get(plan.main_inst)
        if plan.realized_snapshot is not None:
            plan.needs_replan = False
        LOAD_CARRIED_LOCKS(
            plan,
            parser_state,
            multimain_timing_params.TimingParamsLookupTable,
            plan.realized_snapshot,
        )
    # A carried lock holds for every instance of its module at its goal: a
    # peer with none of its own takes it.
    for plan in sorted(plans.values(), key=lambda plan: plan.main_inst):
        for func in sorted(
            {parser_state.LogicInstLookupTable[inst].func_name for inst in plan.locked}
        ):
            SHARE_LOCK(plan, func, parser_state, only_unlocked=True)

    # (main inst, path evidence key) crossing NOTEs already printed
    printed_crossings = set()
    # RESET_DISTRIBUTION_PATH results already reported
    printed_reset_paths = set()
    while True:
        iteration += 1
        # Did an AUTO_MULTI_CYCLE count change this iteration (needs another syn run)
        auto_multi_cycle_changed = False
        # Planless-main verdicts are per synthesis run: a later run (after an
        # AUTO_MULTI_CYCLE change) supersedes earlier ones
        planless_results = {}
        planless_auto_multi_cycle_blame = {}
        # main inst -> the MAINs its kept failing (as written) path crosses
        planless_crossing = {}
        # main inst -> RESET_DISTRIBUTION_DESCRIPTION of its kept failing path
        planless_reset_distribution = {}
        # Fresh zero-clock table, then locks, then planned registers
        tpl = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
        for plan in plans.values():
            tpl = APPLY_LOCKS(plan, parser_state, tpl)
        retrying = {plan for plan in plans.values() if plan.missed_goal()}
        # Kept for one iteration: the feedback below can measure more delays
        schedulers = {}
        try:
            replanned = AUTO_PIPELINE.PLAN_REGISTERS(
                list(plans.values()), parser_state, tpl, schedulers
            )
            AUTO_PIPELINE.ENFORCE_AUTO_PIPELINE_REGIONS(
                planless_regions, parser_state, tpl
            )
        except AUTO_PIPELINE.AutoPipelineLatencyInfeasible as err:
            sys.exit(str(err))
        for plan in plans.values():
            if plan not in replanned:
                AUTO_PIPELINE.RESTORE_CONCRETE_PIPELINE(
                    plan.main_inst, plan.realized_snapshot, tpl, parser_state
                )
                continue
            plan.whole_operators = {
                subtree_root: LONGEST_WHOLE_OPERATORS(subtree_root, plan, parser_state)
                for subtree_root in plan.subtrees
                if not tpl[subtree_root].params_are_fixed
            }
            plan.current_placement_fingerprint = PLAN_PLACEMENT_FINGERPRINT(plan)
            if (
                plan in retrying
                and plan.current_placement_fingerprint
                in plan.attempted_placement_fingerprints
                and any(r.at_cap() for r in plan.regions)
            ):
                # Identical hardware to an already-synthesized iteration, and
                # a latency constraint is what keeps it from changing
                AUTO_PIPELINE.STOP_AT_AUTO_PIPELINE_LATENCY_LIMIT(
                    plan, parser_state, [r for r in plan.regions if r.at_cap()]
                )
            plan.attempted_placement_fingerprints.add(
                plan.current_placement_fingerprint
            )
            plan.placement_iterations.append(
                {
                    "iteration": iteration,
                    "placement_fingerprint": plan.current_placement_fingerprint,
                    **PLACEMENT_RECORD(plan),
                    "mini_sweep_locks": {
                        inst: lock.to_dict() for inst, lock in sorted(plan.locked.items())
                    },
                }
            )
        if (
            plans
            and all(
                p.met_timing or p.stopped_reason is not None for p in plans.values()
            )
            and any(
                p.stopped_reason == "auto_pipeline_latency_limit"
                for p in plans.values()
            )
            and best_tpl is not None
        ):
            # Nothing left to try: don't re-synthesize an identical schedule
            break
        if iteration == 1:
            for plan in plans.values():
                PRINT_FLOOR_REPORT(plan, parser_state)

        multimain_timing_params.TimingParamsLookupTable = tpl

        # Instances above the modified (sliced/locked) ones still carry stale
        # zero clock hash/latency caches - refresh them and rewrite their
        # entities since the names of their instantiated children changed
        ancestor_insts = AUTO_PIPELINE.INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES(tpl, parser_state)

        # Write output files and run the one full-design synthesis
        print("Updating output files...", flush=True)
        AUTO_PIPELINE.WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(tpl, parser_state, ancestor_insts)
        SYN.WRITE_REGISTERS_ESTIMATE_FILE(parser_state, multimain_timing_params)
        SYN.WRITE_AREA_ESTIMATE_FILE(parser_state, multimain_timing_params)

        if NO_SWEEP:
            # First planned guess only -- no sweep synthesis iterations.
            # Timing is NOT verified; raise the @MAIN mhz target for more
            # pipeline stages.
            print(
                "--no_sweep: writing the first planned guess without "
                "verifying it against real synthesis. Timing is NOT "
                "confirmed -- raise the @MAIN mhz target for more pipeline "
                "stages.",
                flush=True,
            )
            for plan in plans.values():
                main_func_name = parser_state.LogicInstLookupTable[
                    plan.main_inst
                ].func_name
                _mono, _regions, total_stages = SUMMARIZE_SUBTREE_PIPELINE(
                    plan.main_inst, plan.subtrees, tpl, parser_state
                )
                # Nothing measures a --no_sweep plan, so report what the plan
                # itself predicts. Without this, a plan that cannot reach the
                # goal looks identical to one that can: every target from 167 to
                # 250 MHz used to print the same "cuts=33" line while predicting
                # a 7.1 ns stage.
                predicted_ns = PLAN_PREDICTED_STAGE_NS(plan)
                predicted_str = ""
                if predicted_ns > 0.0:
                    predicted_mhz = 1000.0 / predicted_ns
                    predicted_str = (
                        f", predicted worst stage {predicted_ns:.2f}ns "
                        f"(~{predicted_mhz:.1f} MHz vs "
                        f"{plan.target_mhz:.1f} MHz goal)"
                    )
                print(
                    f"[sweep] {main_func_name}: --no_sweep guess, "
                    f"{total_stages} slice(s) built "
                    f"({total_stages + 1} pipeline stages), "
                    f"cuts={PLAN_TOTAL_CUTS(plan)}"
                    f"{predicted_str} (UNVERIFIED)",
                    flush=True,
                )
                RECORD_SWEEP_OUTCOME(
                    main_func_name,
                    plan.target_mhz,
                    "no_sweep",
                    cuts=PLAN_TOTAL_CUTS(plan),
                    predicted_mhz=(
                        round(1000.0 / predicted_ns, 3) if predicted_ns > 0.0 else None
                    ),
                )
                if predicted_ns > 0.0 and 1000.0 / predicted_ns < plan.target_mhz:
                    print(
                        f"[sweep] WARNING: {main_func_name}'s --no_sweep plan "
                        f"is predicted at ~{1000.0 / predicted_ns:.1f} MHz, "
                        f"below its {plan.target_mhz:.1f} MHz goal - the "
                        "delay model cannot place enough registers to reach "
                        "the goal (see the floor report above).",
                        flush=True,
                    )
            WRITE_PIPELINE_PLACEMENT_TRACE(plans, parser_state, tpl)
            multimain_timing_params.sweep_timing_failures = []
            for main_inst, target_mhz in planless_goal_mains:
                RECORD_SWEEP_OUTCOME(
                    parser_state.LogicInstLookupTable[main_inst].func_name,
                    target_mhz,
                    "no_sweep",
                )
            WRITE_SWEEP_HISTORY(
                parser_state, multimain_timing_params, build_complete=False
            )
            return multimain_timing_params

        # What's about to be synthesized, printed BEFORE the long wait below
        # (previously this only appeared after synthesis finished, alongside
        # the achieved MHz - leaving "how many slices/stages did it even try"
        # unknown for the whole duration of a long syn run).
        for plan in plans.values():
            main_logic = parser_state.LogicInstLookupTable[plan.main_inst]
            main_func_name = main_logic.func_name
            if SYN.LOGIC_IS_ZERO_DELAY(main_logic, parser_state, allow_none_delay=True):
                continue
            _mono, _regions, total_stages = SUMMARIZE_SUBTREE_PIPELINE(
                plan.main_inst, plan.subtrees, tpl, parser_state
            )
            print(
                f"[sweep] {main_func_name}: about to synthesize, "
                f"cuts={PLAN_TOTAL_CUTS(plan)}, "
                f"{total_stages} slice(s) "
                f"({total_stages + 1} pipeline stages)",
                flush=True,
            )

        implementation = IMPLEMENTATION_SIGNATURE(parser_state, multimain_timing_params)
        if implementation in seen_implementations:
            # Re-run the feedback ladder on existing evidence; do not spend a
            # synthesis on a quantized-away densification or boundary change.
            timing_report = seen_implementations[implementation]
            repeated_decisions += 1
            print(f"[sweep] No realized HDL/constraint change: reusing observation for decision {iteration}", flush=True)
            if repeated_decisions > 8:
                for p in plans.values():
                    if not p.met_timing:
                        p.stopped_reason = "no_realized_change"
                break
        else:
            repeated_decisions = 0
            synthesis_attempts += 1
            print(f"Running syn w timing params... (sweep iteration {synthesis_attempts}, decision {iteration})", flush=True)
            print(f"Elapsed time: {SYN.ELAPSED_STR()}...", flush=True)
            timing_report = SYN.RUN_MULTIMAIN_SYN(
                parser_state, multimain_timing_params, run_purpose="sweep_iteration"
            )
            seen_implementations[implementation] = timing_report
            RECORD_SYNTHESIS_OBSERVATION(parser_state, multimain_timing_params, timing_report, synthesis_attempts)
        for plan in plans.values():
            plan.realized_snapshot = AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(plan.main_inst, tpl, parser_state)
            plan.needs_replan = False
        # Feedback mutates locks/boundary policies for the NEXT implementation.
        # A best/met snapshot must retain only the policies actually built.
        built_plan_locks = {m:copy.deepcopy(p.locked) for m,p in plans.items()}
        built_plan_boundary_diagnostics = {m:copy.deepcopy(p.mini_sweep_boundary_diagnostics) for m,p in plans.items()}
        built_plan_pipelines = AUTO_PIPELINE.SNAPSHOT_PIPELINES(plans)
        if len(timing_report.path_reports) == 0:
            print(timing_report.orig_text)
            EXPLAIN_NO_PATHS(timing_report)
            sys.exit(-1)
        SYN.PRINT_MEASURED_AREA_IF_AVAILABLE(
            timing_report,
            SYN.ESTIMATE_DESIGN_AREA(parser_state, multimain_timing_params)["total_area"],
        )

        if all(path.path_delay_ns > 0
               and 1000.0 / path.path_delay_ns >= (SYN.GET_TARGET_MHZ(m, parser_state) or 0)
               for path in SYN.TIMING_REPORT_PATHS(timing_report)
               for m in GET_MAIN_INSTS_FOR_PATH_REPORT(path, parser_state, multimain_timing_params)):
            observed_before = len(SYNTHESIS_OBSERVATIONS)
            timing_report = CONFIRM_PROVISIONAL_MCP_SEEDS(
                timing_report, parser_state, multimain_timing_params, seen_implementations
            )
            # A confirm-down trial is a real backend run: it counts.
            synthesis_attempts += len(SYNTHESIS_OBSERVATIONS) - observed_before
            implementation = IMPLEMENTATION_SIGNATURE(parser_state, multimain_timing_params)
            seen_implementations[implementation] = timing_report

        # The AUTO_MULTI_CYCLE counts this run was synthesized with (feedback below
        # may raise them for the next run; snapshots must record these)
        synthesized_auto_multi_cycle = dict(multimain_timing_params.auto_multi_cycle_ncycles)

        # Evaluate each reported clock group
        iter_records = {}
        made_change = False
        overall_score = None
        evaluated_plans = set()  # main insts implicated in some path report
        any_report_failed = False
        handled_plans = set()
        # Plans with a failing multi-cycle path this iteration: a later passing
        # (optional) path must not mark them met or overwrite their record.
        mcp_failed_plans = set()
        # Plans whose next implementation is a new, model-independent candidate
        # (fresh concrete lock, boundary policy, same-depth refinement): their
        # repeated MHz is not stagnation yet - that candidate is observed first.
        new_candidate_plans = set()
        # main inst -> (hotspot func, action) a peer at the same goal already
        # decided for it this iteration (a shared lock or region-group change):
        # it takes no second decision for that hotspot.
        decided_by_peer = {}
        opaque_refinements = set()  # Text evidenced on failing geometry paths only.
        # main inst -> {path evidence key: failing path this MAIN only crosses}
        crossings = {}
        # plan main inst -> worst achieved/target ratio of its own paths
        plan_own_scores = {}
        for path_report in FEEDBACK_PATHS(timing_report, parser_state, multimain_timing_params):
            reported_clock_group = path_report.path_group
            curr_mhz = 1000.0 / path_report.path_delay_ns
            main_insts = GET_MAIN_INSTS_FOR_PATH_REPORT(
                path_report, parser_state, multimain_timing_params
            )
            roles = (
                PATH_MAIN_ROLES(path_report, parser_state, multimain_timing_params)
                if len(main_insts) > 1
                else None
            )
            reset_path = RESET_DISTRIBUTION_PATH(
                path_report, parser_state, multimain_timing_params
            )
            if len(main_insts) == 0:
                print(
                    "Path group:",
                    reported_clock_group,
                    "is likely only limited by built in FIFO implementations...",
                )
                continue
            auto_multi_cycle_group = AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT(
                path_report, auto_multi_cycle_groups, parser_state, multimain_timing_params
            )
            auto_multi_cycle_feedback = None  # computed once per report, if failing
            for main_inst in main_insts:
                main_logic = parser_state.LogicInstLookupTable[main_inst]
                target_mhz = SYN.GET_TARGET_MHZ(main_inst, parser_state)
                if target_mhz is None:
                    continue
                met = curr_mhz >= target_mhz
                if not met:
                    any_report_failed = True
                score = curr_mhz / target_mhz
                if overall_score is None or score < overall_score:
                    overall_score = score
                if main_inst in plans:
                    evaluated_plans.add(main_inst)
                role = roles.get(main_inst) if roles else None
                if role is not None and role["crossing"]:
                    # Only crossed (see PATH_MAIN_ROLES): the endpoint owner
                    # reports this path. Record it; never re-pipeline from it.
                    if not met:
                        RECORD_CROSSING(
                            crossings, printed_crossings, main_inst, path_report,
                            curr_mhz, roles, parser_state,
                        )
                    continue
                if main_inst in plans:
                    plan_own_scores[main_inst] = min(
                        plan_own_scores.get(main_inst, score), score
                    )
                if reset_path is not None and not met and (
                    main_inst not in plans
                    or RESET_PATH_STOPS_PLAN(plans[main_inst], curr_mhz)
                ):
                    # A reset's fanout (RESET_DISTRIBUTION_PATH): no plan can
                    # register it. Report it, stop this MAIN's plan.
                    PRINT_RESET_DISTRIBUTION(
                        printed_reset_paths, reset_path, curr_mhz, target_mhz,
                        parser_state,
                    )
                    blame = RESET_DISTRIBUTION_DESCRIPTION(reset_path, parser_state)
                    fields = {
                        "iter": iteration,
                        "main": main_logic.func_name,
                        "goal_mhz": target_mhz,
                        "achieved_mhz": round(curr_mhz, 3),
                        "met": False,
                        "reset_distribution": blame,
                    }
                    if main_inst not in plans:
                        if _KEEP_WORST_PLANLESS(
                            planless_results, main_inst, curr_mhz, met, target_mhz
                        ):
                            planless_crossing.pop(main_inst, None)
                            planless_reset_distribution[main_inst] = blame
                            iter_records[main_inst] = RECORD_SWEEP_ITERATION(
                                main_logic.func_name, target_mhz,
                                {**fields, "action": "as_written"},
                            )
                        continue
                    if main_inst in handled_plans:
                        continue
                    handled_plans.add(main_inst)
                    plan = plans[main_inst]
                    plan.needs_replan = False
                    plan.met_timing = False
                    plan.last_achieved_mhz = curr_mhz
                    plan.last_worst_path = path_report
                    plan.stopped_reason = "reset_distribution"
                    plan.reset_distribution_blame = blame
                    record = RECORD_SWEEP_ITERATION(
                        main_logic.func_name,
                        target_mhz,
                        {
                            **fields,
                            "cuts": PLAN_TOTAL_CUTS(plan),
                            "action": "stop(reset distribution)",
                        },
                    )
                    plan.history.append(record)
                    iter_records[main_inst] = record
                    continue
                if auto_multi_cycle_group is not None and not met:
                    # The critical path is an AUTO_MULTI_CYCLE multi-cycle path: more
                    # cycles (not more pipelining) is the remedy, and this is
                    # no evidence about the plan's cut count either way
                    if auto_multi_cycle_feedback is None:
                        auto_multi_cycle_feedback = AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_FEEDBACK(
                            auto_multi_cycle_group,
                            path_report,
                            target_mhz,
                            multimain_timing_params,
                        )
                        if auto_multi_cycle_feedback[1]:
                            made_change = True
                            auto_multi_cycle_changed = True
                    action, changed, blame = auto_multi_cycle_feedback
                    if main_inst not in plans:
                        if not _KEEP_WORST_PLANLESS(
                            planless_results, main_inst, curr_mhz, met, target_mhz
                        ):
                            continue
                        if blame is not None:
                            planless_auto_multi_cycle_blame[main_inst] = blame
                        print(
                            f"[sweep] iter={iteration} main={main_logic.func_name} "
                            f"goal={target_mhz:.2f}MHz got={curr_mhz:.2f}MHz "
                            f"({path_report.path_delay_ns:.2f}ns) action={action}",
                            flush=True,
                        )
                        iter_records[main_inst] = RECORD_SWEEP_ITERATION(
                            main_logic.func_name,
                            target_mhz,
                            {
                                "iter": iteration,
                                "main": main_logic.func_name,
                                "goal_mhz": target_mhz,
                                "achieved_mhz": round(curr_mhz, 3),
                                "met": met,
                                "bottleneck": auto_multi_cycle_group.label(),
                                "action": action,
                                "auto_multi_cycle_ncycles": synthesized_auto_multi_cycle,
                            },
                        )
                        continue
                    plan = plans[main_inst]
                    mcp_failed_plans.add(main_inst)
                    plan.last_achieved_mhz = curr_mhz
                    plan.met_timing = False
                    if changed:
                        plan.stopped_reason = None
                        plan.same_mhz_count = 0
                        plan.last_mhz = None
                        plan.plateau_window_start = len(plan.history) + 1
                    else:
                        plan.stopped_reason = "auto_multi_cycle_latency_limit"
                        plan.auto_multi_cycle_limit_blame = blame
                        plan.last_mhz = curr_mhz
                    print(
                        f"[sweep] iter={iteration} main={main_logic.func_name} "
                        f"goal={target_mhz:.2f}MHz got={curr_mhz:.2f}MHz "
                        f"({path_report.path_delay_ns:.2f}ns) "
                        f"cuts={PLAN_TOTAL_CUTS(plan)} action={action}",
                        flush=True,
                    )
                    record = RECORD_SWEEP_ITERATION(
                        main_logic.func_name,
                        target_mhz,
                        {
                            "iter": iteration,
                            "main": main_logic.func_name,
                            "goal_mhz": target_mhz,
                            "achieved_mhz": round(curr_mhz, 3),
                            "met": False,
                            "cuts": PLAN_TOTAL_CUTS(plan),
                            "bottleneck": auto_multi_cycle_group.label(),
                            "action": action,
                            "auto_multi_cycle_ncycles": synthesized_auto_multi_cycle,
                        },
                    )
                    plan.history.append(record)
                    iter_records[main_inst] = record
                    continue
                if main_inst not in plans:
                    # Nothing cuttable for this main
                    if not _KEEP_WORST_PLANLESS(
                        planless_results, main_inst, curr_mhz, met, target_mhz
                    ):
                        continue
                    crossed = DESCRIBE_CROSSING(path_report, roles, parser_state) if roles else ""
                    planless_crossing.pop(main_inst, None)
                    planless_reset_distribution.pop(main_inst, None)
                    if crossed and not met:
                        planless_crossing[main_inst] = crossed
                    iter_records[main_inst] = RECORD_SWEEP_ITERATION(
                        main_logic.func_name,
                        target_mhz,
                        {
                            "iter": iteration,
                            "main": main_logic.func_name,
                            "goal_mhz": target_mhz,
                            "achieved_mhz": round(curr_mhz, 3),
                            "met": met,
                            "action": "as_written",
                            **({"crosses": crossed} if crossed and not met else {}),
                        },
                    )
                    if not met:
                        crossed_str = (
                            f" The path crosses {crossed}, which auto-pipelining "
                            "cannot register either."
                            if crossed
                            else ""
                        )
                        print(
                            f"[sweep] WARNING: "
                            f"{MAIN_DISPLAY_NAME(main_logic.func_name, parser_state)} "
                            f"fails timing "
                            f"({curr_mhz:.2f} MHz vs {target_mhz:.2f} MHz goal) and auto-pipelining "
                            "cannot help it (no sliceable logic and no AUTO_PIPELINE regions in this main) - "
                            f"restructure the design or lower the clock goal.{crossed_str}"
                        )
                        print("START: ", path_report.start_reg_name, "=>")
                        print(" ~", path_report.path_delay_ns, "ns of logic+routing ~")
                        print("END: =>", path_report.end_reg_name, flush=True)
                    continue
                if main_inst in handled_plans:
                    continue
                if met and main_inst in mcp_failed_plans:
                    continue  # its failing multi-cycle path decides this iteration
                handled_plans.add(main_inst)
                plan = plans[main_inst]
                plan.needs_replan = not met
                plan.last_achieved_mhz = curr_mhz
                plan.last_worst_path = path_report
                total_cuts = PLAN_TOTAL_CUTS(plan)
                latency = tpl[main_inst].GET_TOTAL_LATENCY(parser_state, tpl)
                deepest = GET_SUBTREE_PIPELINE_STAGES(plan, tpl, parser_state)
                predicted_ns = PLAN_PREDICTED_STAGE_NS(plan)
                # Attribution sees only this MAIN's names (SCOPED_PATH_REPORT)
                scoped_path = SCOPED_PATH_REPORT(path_report, main_inst, roles)
                path_opaque_refinements = (
                    OPAQUE_PATH_DELAY_REFINEMENTS(scoped_path, plan, parser_state)
                    if not met else set()
                )
                opaque_refinements.update(path_opaque_refinements)
                hotspot_func = None
                hotspot_basis = None
                stage_info = ""
                action = "met" if met else "?"
                if met:
                    plan.met_timing = True
                    plan.stopped_reason = None
                else:
                    plan.met_timing = False
                    # Record largest known-failing cut count (for minimality
                    # bisection after timing is met)
                    failing_cuts = PLAN_TRIMMABLE_CUTS(plan)
                    if (
                        plan.last_failing_total_cuts is None
                        or failing_cuts > plan.last_failing_total_cuts
                    ):
                        plan.last_failing_total_cuts = failing_cuts
                    # Same result twice in a row? (relative tolerance: 1% of
                    # the target - e.g. 62.92 vs 62.99 MHz IS the same result)
                    if (
                        plan.last_mhz is not None
                        and abs(curr_mhz - plan.last_mhz) < 0.01 * target_mhz
                    ):
                        plan.same_mhz_count += 1
                    else:
                        plan.same_mhz_count = 0
                    # At a predicted floor?
                    # Hard floors (pure comb spans) stop immediately; soft
                    # floors (stateful module delays incl. cuttable IO paths)
                    # only stop once the achieved fmax has actually stagnated
                    # there - they are pessimistic estimates, not ceilings.
                    hard_floor, hard_blame = plan.predicted_hard_floor()
                    soft_floor, soft_blame = plan.predicted_floor()
                    # A soft floor built from ESTIMATED spans is not evidence
                    # enough to give up: measure the real delays first (the
                    # ladder's escalation - fallback, minisweep - broke
                    # identical plateaus before). Only stop at a soft floor
                    # once no estimates are in play.
                    any_estimates_in_play = bool(
                        path_opaque_refinements - fallback_attempted_funcs
                    ) or any(
                        l.delay_is_estimated
                        and f not in fallback_attempted_funcs
                        and SYN.PATH_DELAY_IS_MEASURABLE(l, parser_state)
                        for f, l in parser_state.FuncLogicLookupTable.items()
                    )
                    delays_measured = (
                        not any_estimates_in_play
                        # "prim" mode: estimates are always in play and
                        # never measured for real -- treat as if the
                        # fallback already ran so the sweep can still
                        # reach its floor stop instead of densifying
                        # forever.
                        or SYN.HIER_SYN_MODE == "prim"
                    )
                    at_hard_floor = AT_EVIDENCED_HARD_FLOOR(
                        plan, curr_mhz, target_mhz, scoped_path, parser_state,
                        delays_measured,
                    )
                    at_soft_floor = (
                        AT_PREDICTED_FLOOR(curr_mhz, soft_floor, target_mhz)
                        and plan.same_mhz_count >= 1
                        and delays_measured
                    )
                    # Flat measured results while cuts grew, whatever the
                    # prediction says (see AT_PLATEAU). The window may
                    # span the measured fallback, but the current plan must
                    # itself be placed with measured delays.
                    plateau_window = plan.history[plan.plateau_window_start :]
                    at_plateau = delays_measured and AT_PLATEAU(
                        plateau_window, curr_mhz, total_cuts, target_mhz
                    )
                    # Or nothing has beaten an earlier result for too long
                    gave_up_on = None
                    if delays_measured and not repeated_decisions:
                        gave_up_on = STOPPED_IMPROVING(
                            plateau_window,
                            curr_mhz,
                            total_cuts,
                            PIPELINE_GIVE_UP_AFTER,
                        )
                    if at_hard_floor or at_soft_floor:
                        floor = hard_floor if at_hard_floor else soft_floor
                        floor_blame = hard_blame if at_hard_floor else soft_blame
                        blame_str = ""
                        if floor_blame is not None:
                            blame_str = f" due to {floor_blame.inst_path.split(LOGIC.SUBMODULE_MARKER)[-1]} ({floor_blame.reason})"
                        kind_str = "predicted" if at_hard_floor else "empirical (soft)"
                        print(
                            f"[sweep] WARNING: {main_logic.func_name} at {kind_str} frequency ceiling "
                            f"(~{floor:.1f} MHz{blame_str}); cannot improve by adding registers. Keeping best result.",
                            flush=True,
                        )
                        plan.stopped_reason = (
                            "predicted_floor" if at_hard_floor else "empirical_floor"
                        )
                        action = "stop_at_floor"
                    elif at_plateau or gave_up_on:
                        plan.plateau_blame = None
                        if (
                            soft_floor is not None
                            and soft_floor < target_mhz
                            and soft_blame is not None
                        ):
                            blamed = soft_blame.inst_path.split(
                                LOGIC.SUBMODULE_MARKER
                            )[-1]
                            plan.plateau_blame = (
                                f"likely limited by {blamed} ({soft_blame.reason}, "
                                f"estimated soft ceiling ~{soft_floor:.1f} MHz)"
                            )
                        blame_str = (
                            f" {plan.plateau_blame[0].upper()}{plan.plateau_blame[1:]}."
                            if plan.plateau_blame
                            else ""
                        )
                        if at_plateau:
                            first = plateau_window[-(PLATEAU_STREAK - 1)]
                            happened = (
                                f"fmax plateaued at ~{curr_mhz:.2f} MHz over "
                                f"{PLATEAU_STREAK} iterations while cuts grew "
                                f"{first['cuts']}->{total_cuts}; adding registers is "
                                "not helping."
                            )
                        else:
                            happened = (
                                f"fmax has not beaten ~{gave_up_on['achieved_mhz']:.2f} "
                                f"MHz in {PIPELINE_GIVE_UP_AFTER} builds while cuts grew "
                                f"{gave_up_on['cuts']}->{total_cuts}; giving up "
                                "(--pipeline_give_up_after)."
                            )
                        print(
                            f"[sweep] WARNING: {main_logic.func_name} {happened}"
                            f"{blame_str} Keeping best result.",
                            flush=True,
                        )
                        plan.stopped_reason = "plateau"
                        action = "stop(plateau)"
                    else:
                        (
                            hotspot_func,
                            unpipelinable_reason,
                            stage_info,
                        ) = RESOLVE_PIPELINABLE_HOTSPOT(
                            scoped_path, plan, parser_state
                        )
                        if (
                            hotspot_func is None
                            and role is not None
                            and not role["reach"]
                            and role["blockers"]
                        ):
                            # Nothing in this plan's pipelines matched, and
                            # every cell of the path in this MAIN sits in an
                            # instance that cannot hold added latency: name it
                            # instead of blindly rescaling the whole plan.
                            hotspot_func, unpipelinable_reason = role["blockers"][0]
                            hotspot_basis = "hierarchy"
                        else:
                            hotspot_basis = ATTRIBUTION_BASIS(
                                scoped_path, hotspot_func, plan, parser_state
                            )
                        if (
                            hotspot_func is not None
                            and unpipelinable_reason is not None
                        ):
                            # The critical path is somewhere register insertion
                            # cannot reach. Boundary registers placed around the
                            # func can still cut its IO paths, so rescale once -
                            # but if fmax then stagnates, tell the user plainly
                            # that the tool cannot help this path.
                            plan.unpipelinable_blame = (
                                hotspot_func,
                                unpipelinable_reason,
                            )
                            if plan.same_mhz_count >= 1:
                                where = DESCRIBE_HOTSPOT_LOCATION(
                                    hotspot_basis,
                                    f"function {hotspot_func}"
                                    f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)}",
                                )
                                print(
                                    f"[sweep] WARNING: {main_logic.func_name} cannot meet {target_mhz:.2f} MHz: "
                                    f"{where}, which cannot be "
                                    f"auto-pipelined ({unpipelinable_reason}). Adding pipeline registers cannot "
                                    f"subdivide this path - restructure {hotspot_func} or lower the clock goal. "
                                    "Keeping best result.",
                                    flush=True,
                                )
                                print("START: ", path_report.start_reg_name, "=>")
                                print("END: =>", path_report.end_reg_name, flush=True)
                                plan.stopped_reason = "unpipelinable_hotspot"
                                action = f"stop(unpipelinable {hotspot_func})"
                            else:
                                where = DESCRIBE_HOTSPOT_LOCATION(
                                    hotspot_basis,
                                    f"{hotspot_func}"
                                    f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)}",
                                )
                                print(
                                    f"[sweep] NOTE: {main_logic.func_name}: {where}, "
                                    f"which cannot be auto-pipelined internally ({unpipelinable_reason}); "
                                    "registers at its boundaries may still help - replanning.",
                                    flush=True,
                                )
                                step = min(
                                    max(
                                        (target_mhz / curr_mhz) * 1.05,
                                        GLOBAL_SCALE_MIN_STEP,
                                    ),
                                    GLOBAL_SCALE_MAX_STEP,
                                )
                                plan.global_scale *= step
                                action = f"replan(global x{plan.global_scale:.2f}, {hotspot_func} unpipelinable)"
                                made_change = True
                        elif (
                            hotspot_func is not None
                            and decided_by_peer.get(main_inst, (None,))[0] == hotspot_func
                        ):
                            # The next synthesis tries what a peer decided
                            # for every instance of this hotspot.
                            action = decided_by_peer[main_inst][1]
                            made_change = True
                        elif hotspot_func is not None and HOTSPOT_IS_LOCKED(
                            hotspot_func, plan, parser_state
                        ):
                            # Its interior is fixed, but the full design has
                            # not necessarily proved the cheapest side for
                            # each boundary bank.  Try compact output/input
                            # covers and single-sided endpoint variants before
                            # giving up or restoring the historical both-I/O
                            # shape.
                            #
                            # A path between its own registers needs more of
                            # them inside: lock it again, deeper.
                            internal_failure = PATH_INSIDE_LOCK(
                                path_report, plan, parser_state, tpl, hotspot_func
                            )
                            next_boundary_strategy = None if internal_failure else TRY_NEXT_MINISWEEP_BOUNDARY_STRATEGY(
                                plan, hotspot_func, parser_state)
                            deepened = False
                            if internal_failure:
                                plan.same_mhz_count = max(1, plan.same_mhz_count)
                                print("[sweep] Both failing endpoints are inside the concrete lock; boundary registers cannot split this path.", flush=True)
                                deepened = DEEPEN_LOCK(plan, hotspot_func, parser_state)
                            if deepened:
                                plan.same_mhz_count = 0
                                plan.last_mhz = None
                                plan.plateau_window_start = len(plan.history) + 1
                                action = f"refine(deeper lock {hotspot_func})"
                                new_candidate_plans.add(main_inst)
                                made_change = True
                                region = AUTO_PIPELINE.REGION_FOR_HOTSPOT(
                                    hotspot_func, plan, parser_state
                                )
                                if region is not None:
                                    AUTO_PIPELINE.RESET_REGION_CALIBRATION_AFTER_LOCK(
                                        plan, region
                                    )
                                for peer in SHARE_LOCK(plan, hotspot_func, parser_state):
                                    new_candidate_plans.add(peer.main_inst)
                                    decided_by_peer[peer.main_inst] = (
                                        hotspot_func,
                                        f"{action} from {main_logic.func_name}",
                                    )
                            elif next_boundary_strategy is not None:
                                print(
                                    f"[sweep] Locked {hotspot_func}"
                                    f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} remains on "
                                    f"the critical path; trying "
                                    f"{next_boundary_strategy} boundary policy.",
                                    flush=True,
                                )
                                plan.same_mhz_count = 0
                                plan.last_mhz = None
                                plan.plateau_window_start = (
                                    len(plan.history) + 1
                                )
                                action = (
                                    f"refine(minisweep boundary "
                                    f"{next_boundary_strategy})"
                                )
                                new_candidate_plans.add(main_inst)
                                made_change = True
                            elif plan.same_mhz_count >= 1:
                                print(
                                    f"[sweep] WARNING: {main_logic.func_name} limited by "
                                    f"already-locked {hotspot_func}"
                                    f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)} "
                                    "(concrete isolated implementation applied); "
                                    "this search has no further applicable refinement. Keeping best result."
                                    + DESCRIBE_EXCLUDED_MINISWEEP_INSTANCES(
                                        MINISWEEP_LOCK_TARGETS(hotspot_func, plan, parser_state)[1],
                                        parser_state,
                                    ),
                                    flush=True,
                                )
                                plan.stopped_reason = "locked_hotspot_limit"
                                action = f"stop(locked {hotspot_func})"
                            else:
                                step = min(
                                    max(
                                        (target_mhz / curr_mhz) * 1.05,
                                        GLOBAL_SCALE_MIN_STEP,
                                    ),
                                    GLOBAL_SCALE_MAX_STEP,
                                )
                                plan.global_scale *= step
                                action = f"replan(global x{plan.global_scale:.2f}, hotspot {hotspot_func} locked)"
                                made_change = True
                        elif (
                            hotspot_func is not None
                            and AUTO_PIPELINE.REGION_FOR_HOTSPOT(hotspot_func, plan, parser_state)
                            is not None
                        ):
                            region = AUTO_PIPELINE.REGION_FOR_HOTSPOT(
                                hotspot_func, plan, parser_state
                            )
                            # A repeated hotspot in an uncapped region, its
                            # root or a helper inside it, takes the same
                            # measured mini-sweep an untagged call site's
                            # would; a region-wide count change only places
                            # more registers by the same delay model (see
                            # REGION_LOCK_BLOCKER).
                            if (
                                REGION_LOCK_BLOCKER(
                                    region, plan, parser_state
                                )
                                is None
                                and TRY_HOTSPOT_MINISWEEP(
                                    hotspot_func, plan, parser_state
                                )
                            ):
                                AUTO_PIPELINE.RESET_REGION_CALIBRATION_AFTER_LOCK(
                                    plan, region
                                )
                                new_candidate_plans.add(main_inst)
                                action = f"minisweep({hotspot_func})"
                                made_change = True
                                for peer in SHARE_LOCK(plan, hotspot_func, parser_state):
                                    new_candidate_plans.add(peer.main_inst)
                                    decided_by_peer[peer.main_inst] = (
                                        hotspot_func,
                                        f"{action} from {main_logic.func_name}",
                                    )
                            else:
                                action, region_changed = AUTO_PIPELINE.AUTO_PIPELINE_REGION_FEEDBACK(
                                    plan,
                                    region,
                                    hotspot_func,
                                    target_mhz,
                                    curr_mhz,
                                    parser_state,
                                )
                                if region_changed:
                                    made_change = True
                                    for peer in plan.peers:
                                        if any(r.group == region.group for r in peer.regions):
                                            decided_by_peer[peer.main_inst] = (
                                                hotspot_func,
                                                f"{action} from {main_logic.func_name}",
                                            )
                        elif hotspot_func is not None:
                            if TRY_HOTSPOT_MINISWEEP(hotspot_func, plan, parser_state):
                                new_candidate_plans.add(main_inst)
                                action = f"minisweep({hotspot_func})"
                                made_change = True
                                for peer in SHARE_LOCK(plan, hotspot_func, parser_state):
                                    new_candidate_plans.add(peer.main_inst)
                                    decided_by_peer[peer.main_inst] = (
                                        hotspot_func,
                                        f"{action} from {main_logic.func_name}",
                                    )
                            else:
                                # Not yet repeated, or the isolated probe
                                # couldn't fix it: densify
                                step = min(
                                    max(
                                        (target_mhz / curr_mhz) * 1.05,
                                        FUNC_SCALE_MIN_STEP,
                                    ),
                                    FUNC_SCALE_MAX_STEP,
                                )
                                plan.func_delay_scale[hotspot_func] = (
                                    plan.func_delay_scale.get(hotspot_func, 1.0) * step
                                )
                                action = f"densify({hotspot_func} x{plan.func_delay_scale[hotspot_func]:.2f})"
                                made_change = True
                        elif (
                            plan.regions
                            and all(r.at_cap() for r in plan.regions)
                            and not plan.pipelines
                        ):
                            # Every register this main can take is inside a
                            # constrained region already at its limit
                            AUTO_PIPELINE.STOP_AT_AUTO_PIPELINE_LATENCY_LIMIT(
                                plan, parser_state, plan.regions
                            )
                            action = "stop(auto-pipeline latency limit)"
                        else:
                            # No attribution (PYRTL etc.): scale global budget
                            step = min(
                                max(
                                    (target_mhz / curr_mhz) * 1.05,
                                    GLOBAL_SCALE_MIN_STEP,
                                ),
                                GLOBAL_SCALE_MAX_STEP,
                            )
                            plan.global_scale *= step
                            action = f"replan(global x{plan.global_scale:.2f})"
                            made_change = True
                    plan.last_mhz = curr_mhz
                bottleneck_str = (
                    f" bottleneck={hotspot_func}{stage_info}" if hotspot_func else ""
                )
                # deepest = SLICES (see GET_SUBTREE_PIPELINE_STAGES);
                # pipeline_stages is comb regions separated by those slices,
                # i.e. slices + 1 (0 slices = 1 stage, 1 slice = 2
                # stages, ...) - conflating the two here previously made
                # e.g. "cuts=30 main_latency=30 pipeline_stages=30" look like
                # 30 cuts bought 0 extra stages.
                pipeline_stages = deepest + 1
                # Not every SYN_TOOL's PathReport carries this (VIVADO's
                # does not); a fanout overload is not fixed by more stages,
                # which is exactly why the mux select-fanout cliff's 130 MHz
                # plan measured worse than its 104 MHz one with no other
                # visible cause in the rest of this line.
                max_cap_violations = getattr(
                    path_report, "n_max_capacitance_violations", None
                )
                max_cap_str = (
                    f" max_cap_violations={max_cap_violations}"
                    if max_cap_violations
                    else ""
                )
                print(
                    f"[sweep] iter={iteration} main={main_logic.func_name} "
                    f"goal={target_mhz:.2f}MHz got={curr_mhz:.2f}MHz ({path_report.path_delay_ns:.2f}ns) "
                    f"cuts={total_cuts} main_latency={latency} pipeline_stages={pipeline_stages} "
                    f"predicted_stage={predicted_ns:.2f}ns"
                    f"{bottleneck_str}{max_cap_str} action={action}",
                    flush=True,
                )
                record = RECORD_SWEEP_ITERATION(
                    main_logic.func_name,
                    target_mhz,
                    {
                        "iter": iteration,
                        "main": main_logic.func_name,
                        "goal_mhz": target_mhz,
                        "achieved_mhz": round(curr_mhz, 3),
                        "met": met,
                        "cuts": total_cuts,
                        "main_latency": latency,
                        "pipeline_stages": pipeline_stages,
                        "predicted_stage_ns": round(predicted_ns, 3),
                        "bottleneck": hotspot_func,
                        **(
                            {"bottleneck_basis": hotspot_basis}
                            if hotspot_basis is not None
                            else {}
                        ),
                        "max_cap_violations": max_cap_violations,
                        "action": action,
                        **(
                            {
                                "auto_pipeline_regions": [
                                    r.to_dict() for r in plan.regions
                                ]
                            }
                            if plan.regions
                            else {}
                        ),
                        **(
                            {"auto_multi_cycle_ncycles": synthesized_auto_multi_cycle}
                            if synthesized_auto_multi_cycle
                            else {}
                        ),
                    },
                )
                plan.history.append(record)
                iter_records[main_inst] = record

        for main_inst, record in iter_records.items():
            if crossings.get(main_inst):
                record["crossing_paths"] = list(crossings[main_inst].values())
        for record in iter_records.values():
            record.update(decision=iteration, synthesis_observations=synthesis_attempts,
                          implementation_signature=implementation,
                          input_signature=getattr(timing_report, "input_signature", None),
                          observation_origin="reused_observation" if repeated_decisions else
                              "cache" if getattr(timing_report, "cache_hit", False) else "synthesis")
        # Track best result so far: largest worst-case achieved/target ratio,
        # ties (within SNAPSHOT_TIE_TOLERANCE) going to met own paths, then
        # fewer stages -- see SNAPSHOT_BETTER
        candidate_key = None
        if overall_score is not None:
            candidate_key = (
                overall_score,
                min([1.0] + [min(v, 1.0) for v in plan_own_scores.values()]),
                sum(
                    GET_SUBTREE_PIPELINE_STAGES(p, tpl, parser_state)
                    for p in plans.values()
                ),
            )
        if candidate_key is not None and SNAPSHOT_BETTER(candidate_key, best_key):
            best_key = candidate_key
            best_score = overall_score
            best_tpl = AUTO_PIPELINE.COPY_TIMING_PARAMS_LOOKUP(tpl)
            best_auto_multi_cycle = dict(synthesized_auto_multi_cycle)
            best_iter_records = iter_records
            best_plan_pipelines = built_plan_pipelines
            best_plan_locks = copy.deepcopy(built_plan_locks)
            best_plan_boundary_diagnostics = copy.deepcopy(built_plan_boundary_diagnostics)

        # Plans never implicated in a failing path report have no timing
        # signal to react to - when every reported path meets its goal they
        # are done too (the per clock group report only shows the worst path,
        # which can live in a different main of the same clock group)
        # Their history record carries no MHz (none was measured): without
        # it the history of a sweep ending this way stopped one iteration
        # early, its last entry a superseded mid-sweep result.
        if not any_report_failed:
            for main_inst, plan in plans.items():
                if main_inst in evaluated_plans or plan.stopped_reason is not None:
                    continue
                main_func_name = parser_state.LogicInstLookupTable[main_inst].func_name
                if not plan.met_timing:
                    print(
                        f"[sweep] {main_func_name}: "
                        "no failing timing path reported for this main; assuming met.",
                        flush=True,
                    )
                    plan.met_timing = True
                record = RECORD_SWEEP_ITERATION(
                    main_func_name,
                    plan.target_mhz,
                    {
                        "iter": iteration,
                        "main": main_func_name,
                        "goal_mhz": plan.target_mhz,
                        "achieved_mhz": None,
                        "met": True,
                        "cuts": PLAN_TOTAL_CUTS(plan),
                        "main_latency": tpl[main_inst].GET_TOTAL_LATENCY(
                            parser_state, tpl
                        ),
                        "pipeline_stages": GET_SUBTREE_PIPELINE_STAGES(
                            plan, tpl, parser_state
                        )
                        + 1,
                        "action": "met(no failing path reported)",
                        **(
                            {
                                "auto_pipeline_regions": [
                                    r.to_dict() for r in plan.regions
                                ]
                            }
                            if plan.regions
                            else {}
                        ),
                        **(
                            {"auto_multi_cycle_ncycles": synthesized_auto_multi_cycle}
                            if synthesized_auto_multi_cycle
                            else {}
                        ),
                    },
                )
                plan.history.append(record)
                iter_records[main_inst] = record
            for main_inst, target_mhz in planless_goal_mains:
                if main_inst in planless_results:
                    continue
                main_func_name = parser_state.LogicInstLookupTable[main_inst].func_name
                iter_records[main_inst] = RECORD_SWEEP_ITERATION(
                    main_func_name,
                    target_mhz,
                    {
                        "iter": iteration,
                        "main": main_func_name,
                        "goal_mhz": target_mhz,
                        "achieved_mhz": None,
                        "met": True,
                        "action": "as_written(no failing path reported)",
                    },
                )

        # Termination
        all_done = (
            all(p.met_timing or p.stopped_reason is not None or not p.needs_replan for p in plans.values())
            and len(plans) > 0
        )
        if len(plans) == 0 and not auto_multi_cycle_changed:
            # Nothing was cuttable: one syn run characterized the design
            # (plus one per AUTO_MULTI_CYCLE count change)
            break
        if all_done and not auto_multi_cycle_changed:
            all_met = all(p.met_timing for p in plans.values())
            if all_met:
                # Timing met - but with how many registers? Meeting timing by
                # over-pipelining is worse than a few more iterations. Slack
                # is NOT the signal (tools stop optimizing at slack ~0, so a
                # met design reports near-zero slack no matter how many
                # excess registers it carries). Instead use cut-count
                # history: bisect between the last known FAILING cut count
                # and the met count, or probe below a met count whose
                # minimality was never proven by a failing data point.
                total_cuts_now = sum(
                    PLAN_TOTAL_CUTS(p) for p in plans.values()
                )
                if met_snapshot_cuts is None or total_cuts_now < met_snapshot_cuts:
                    met_snapshot_cuts = total_cuts_now
                    met_snapshot_tpl = AUTO_PIPELINE.COPY_TIMING_PARAMS_LOOKUP(tpl)
                    met_snapshot_auto_multi_cycle = dict(synthesized_auto_multi_cycle)
                    met_snapshot_iter_records = iter_records
                    met_snapshot_plan_pipelines = built_plan_pipelines
                    met_snapshot_plan_locks = copy.deepcopy(built_plan_locks)
                    met_snapshot_plan_boundary_diagnostics = copy.deepcopy(built_plan_boundary_diagnostics)
                trim_candidates = []
                for p in plans.values():
                    if p.stopped_reason is not None:
                        continue
                    met_cuts = PLAN_TRIMMABLE_CUTS(p)
                    if met_cuts == 0:
                        continue
                    if p.last_failing_total_cuts is None:
                        # Never seen failing - minimality unproven, probe down
                        desired = met_cuts - max(1, met_cuts // 8)
                    elif met_cuts > p.last_failing_total_cuts + 1:
                        # Bisect the gap toward the fewest passing count
                        desired = (met_cuts + p.last_failing_total_cuts) // 2
                    else:
                        continue  # minimal within one cut - proven
                    if desired < 0 or desired >= met_cuts:
                        continue
                    # A worst-stage measurement and a cut count do not bound
                    # timing after trimming: stages can be uneven, and the
                    # reported path may be in an unchanged subtree. Let the
                    # bounded trim probe measure the smaller implementation.
                    trim_candidates.append((p, met_cuts, desired))
                if (
                    trim_iters_used < PIPELINE_MIN_EFFORT
                    and len(trim_candidates) > 0
                ):
                    trim_iters_used += 1
                    for p, met_cuts, desired in trim_candidates:
                        p.trim_to = desired
                        p.met_timing = False  # must re-prove at fewer cuts
                        print(
                            f"[sweep] Trimming stages: {parser_state.LogicInstLookupTable[p.main_inst].func_name} "
                            f"met at {met_cuts} cuts (known failing: {p.last_failing_total_cuts}), "
                            f"retrying at ~{desired} cuts (trim {trim_iters_used}/{PIPELINE_MIN_EFFORT})",
                            flush=True,
                        )
                    continue
                print("Met timing...", flush=True)
            break
        # Restore a failed trim only after testing any fresh concrete lock or
        # refinement discovered by its feedback. Otherwise a compact measured
        # helper can be discarded without ever reaching whole-design synthesis.
        if (
            met_snapshot_tpl is not None
            and trim_iters_used > 0
            and not auto_multi_cycle_changed
            and not new_candidate_plans
        ):
            print(
                f"[sweep] Trim attempt failed timing; restoring met result with {met_snapshot_cuts} cuts...",
                flush=True,
            )
            tpl = met_snapshot_tpl
            final_iter_records = met_snapshot_iter_records
            multimain_timing_params.TimingParamsLookupTable = tpl
            multimain_timing_params.auto_multi_cycle_ncycles = dict(met_snapshot_auto_multi_cycle)
            AUTO_PIPELINE.RESTORE_PIPELINES(plans, met_snapshot_plan_pipelines)
            for mi, p in plans.items():
                if mi in met_snapshot_plan_locks:
                    p.locked = met_snapshot_plan_locks[mi]
                if mi in met_snapshot_plan_boundary_diagnostics:
                    p.mini_sweep_boundary_diagnostics = (
                        met_snapshot_plan_boundary_diagnostics[mi]
                    )
            ancestor_insts = AUTO_PIPELINE.INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES(
                tpl, parser_state
            )
            AUTO_PIPELINE.WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(tpl, parser_state, ancestor_insts)
            for p in plans.values():
                if p.stopped_reason is None:
                    p.met_timing = True
            print("Met timing...", flush=True)
            break
        # Fmax stuck at the same value while cuts keep growing means the
        # delay model is wrong (registers not landing on the real critical
        # path) - if estimates are in play they are the prime suspect
        # A plan with a new model-independent candidate is not stagnant until
        # that candidate has been synthesized: measuring every estimate first
        # (the fallback below) cannot change a concrete lock or refinement.
        fmax_stagnant = any(
            p.same_mhz_count >= 1
            and not p.met_timing
            and p.stopped_reason is None
            and m not in new_candidate_plans
            for m, p in plans.items()
        )
        if synthesis_attempts >= synthesis_budget or not made_change or fmax_stagnant:
            # Automatic fallback: measure eligible estimates (and opaque text
            # on failing paths) not yet tried by this sweep, then keep
            # sweeping - an estimate must never be the reason the sweep fails
            if SYN.HIER_SYN_MODE == "leaf":
                estimated_funcs = {
                    f
                    for f, l in parser_state.FuncLogicLookupTable.items()
                    if l.delay_is_estimated and SYN.PATH_DELAY_IS_MEASURABLE(l, parser_state)
                }
                estimated_funcs.update(opaque_refinements)
                estimated_funcs.difference_update(fallback_attempted_funcs)
                if len(estimated_funcs) > 0:
                    print(
                        "[sweep] Measuring eligible pipeline geometry: replacing "
                        f"{len(estimated_funcs)} estimated delays with measured results...",
                        flush=True,
                    )
                    changed = SYN.MEASURE_DELAYS(
                        sorted(estimated_funcs), parser_state,
                        refine_opaque=bool(opaque_refinements),
                    )
                    fallback_attempted_funcs.update(estimated_funcs)
                    # Fresh signal: the delay model changed, stagnation
                    # bookkeeping no longer applies. plateau_window_start is
                    # deliberately kept: already-synthesized fmax results
                    # are real regardless of the model that planned them.
                    if changed:
                        for p in plans.values():
                            p.same_mhz_count = 0
                            p.last_mhz = None
                        # An actual model change warrants another plan.
                        synthesis_budget = max(synthesis_budget, synthesis_attempts + 2)
                        continue
            if not (synthesis_attempts >= synthesis_budget or not made_change):
                # Only stagnation brought us here and no untried measurement
                # remains - keep iterating within the normal budget
                continue
            for plan in plans.values():
                if not plan.met_timing and plan.stopped_reason is None:
                    plan.stopped_reason = (
                        "iteration_limit" if made_change else "no_legal_adjustment"
                    )
                    culprit_str = ""
                    if plan.unpipelinable_blame is not None:
                        blamed_func, blame_reason = plan.unpipelinable_blame
                        culprit_str = (
                            f" Critical path was attributed to {blamed_func}, which cannot be "
                            f"auto-pipelined ({blame_reason}) - restructure it or lower the clock goal."
                        )
                    print(
                        f"[sweep] WARNING: {parser_state.LogicInstLookupTable[plan.main_inst].func_name} "
                        f"stopped without meeting timing ({plan.stopped_reason}). Keeping best result.{culprit_str}",
                        flush=True,
                    )
            break

    # Use the best seen params if the last iteration wasn't the best
    if best_tpl is not None and not all(p.met_timing for p in plans.values()):
        multimain_timing_params.TimingParamsLookupTable = best_tpl
        multimain_timing_params.auto_multi_cycle_ncycles = dict(best_auto_multi_cycle)
        final_iter_records = best_iter_records
        AUTO_PIPELINE.RESTORE_PIPELINES(plans, best_plan_pipelines)
        for mi, p in plans.items():
            if mi in best_plan_locks:
                p.locked = best_plan_locks[mi]
            if mi in best_plan_boundary_diagnostics:
                p.mini_sweep_boundary_diagnostics = best_plan_boundary_diagnostics[mi]
        best_ancestors = AUTO_PIPELINE.INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES(
            best_tpl, parser_state
        )
        AUTO_PIPELINE.WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(best_tpl, parser_state, best_ancestors)
        if BEST_SNAPSHOT_MET_ALL_GOALS(best_score):
            for p in plans.values():
                p.met_timing = True
                p.stopped_reason = None

    # A retained snapshot can expose fewer MAINs than earlier observations.
    # Only that snapshot's measurement/bound may decide a final MAIN verdict.
    if final_iter_records is None:
        final_iter_records = iter_records
    for plan in plans.values():
        record = final_iter_records.get(plan.main_inst)
        plan.met_timing = bool(record and record.get("met"))
        if record is None:
            plan.stopped_reason = "unknown_in_retained_snapshot"

    # Retain only locks from the implementation actually kept, not abandoned probes.
    STORE_CARRIED_LOCKS(plans, parser_state)
    # Final summary + history dump
    for plan in plans.values():
        main_func_name = parser_state.LogicInstLookupTable[plan.main_inst].func_name
        outcome = (
            "met timing" if plan.met_timing else f"stopped ({plan.stopped_reason})"
        )
        _mono, _regions, total_stages = SUMMARIZE_SUBTREE_PIPELINE(
            plan.main_inst,
            plan.subtrees,
            multimain_timing_params.TimingParamsLookupTable,
            parser_state,
        )
        print(
            f"[sweep] {main_func_name}: {outcome}, {total_stages} slice(s) built "
            f"({total_stages + 1} pipeline stages), "
            f"cuts={PLAN_TOTAL_CUTS(plan)}, "
            f"locked={len(plan.locked)} inst(s), iterations={iteration}",
            flush=True,
        )
        for region in plan.regions:
            print(
                f"[sweep] AUTO_PIPELINE {region.label()} "
                f"({region.constraint.describe()}): {region.realized} clk(s) "
                f"built at {region.inst}",
                flush=True,
            )
    for key, group in sorted(auto_multi_cycle_groups.items()):
        print(
            f"[sweep] AUTO_MULTI_CYCLE {group.label()} ({group.constraint.describe()}): "
            f"{multimain_timing_params.auto_multi_cycle_ncycles.get(key)} cycle(s) "
            f"constrained on {len(group.paths)} multi-cycle path(s)",
            flush=True,
        )
    AUTO_PIPELINE.CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED(
        parser_state, multimain_timing_params.TimingParamsLookupTable
    )
    WRITE_PIPELINE_PLACEMENT_TRACE(
        plans, parser_state, multimain_timing_params.TimingParamsLookupTable
    )

    # Record unmet timing goals so the build can FAIL (non zero exit) instead
    # of silently writing results and running simulation on a design that
    # does not meet its clocks (pipelinec gates on this after writing files)
    timing_failures = []
    for plan in plans.values():
        if plan.met_timing:
            continue
        main_func_name = parser_state.LogicInstLookupTable[plan.main_inst].func_name
        retained_record = (final_iter_records or iter_records).get(plan.main_inst, {})
        achieved = retained_record.get("achieved_mhz")
        why = plan.stopped_reason or "unknown"
        if plan.plateau_blame is not None and plan.stopped_reason == "plateau":
            why += f": {plan.plateau_blame}"
        if plan.auto_pipeline_limit_blame is not None:
            why += f": {plan.auto_pipeline_limit_blame}"
        if plan.auto_multi_cycle_limit_blame is not None and plan.stopped_reason == (
            "auto_multi_cycle_latency_limit"
        ):
            why += f": {plan.auto_multi_cycle_limit_blame}"
        if plan.unpipelinable_blame is not None:
            blamed_func, blame_reason = plan.unpipelinable_blame
            why += f": {blamed_func}, {blame_reason}"
        if plan.stopped_reason == "reset_distribution":
            why += f": {plan.reset_distribution_blame}"
        timing_failures.append((main_func_name, plan.target_mhz, achieved, why))
    # Mains with a goal but no plan (nothing cuttable) whose last timing
    # report failed also count
    for main_inst, (pl_curr, pl_met, pl_target) in planless_results.items():
        if not pl_met:
            timing_failures.append(
                (
                    parser_state.LogicInstLookupTable[main_inst].func_name,
                    pl_target,
                    pl_curr,
                    (
                        f"auto_multi_cycle_latency_limit: {planless_auto_multi_cycle_blame[main_inst]}"
                        if main_inst in planless_auto_multi_cycle_blame
                        else f"reset_distribution: {planless_reset_distribution[main_inst]}"
                        if main_inst in planless_reset_distribution
                        else "nothing_auto_pipelinable"
                        + (
                            f": path crosses {planless_crossing[main_inst]}"
                            if main_inst in planless_crossing
                            else ""
                        )
                    ),
                )
            )
    multimain_timing_params.sweep_timing_failures = timing_failures

    # Outcomes come from the iteration whose table was actually kept: a
    # restored best/met snapshot is not the last iteration
    if final_iter_records is None:
        final_iter_records = iter_records
    for plan in plans.values():
        record = final_iter_records.get(plan.main_inst)
        RECORD_SWEEP_OUTCOME(
            parser_state.LogicInstLookupTable[plan.main_inst].func_name,
            plan.target_mhz,
            "planned_sweep",
            record=record,
            **(
                {"crossing_paths": record["crossing_paths"]}
                if record and record.get("crossing_paths")
                else {}
            ),
            stopped_reason=plan.stopped_reason,
            cuts=PLAN_TOTAL_CUTS(plan),
            locked_instances=len(plan.locked),
            **(
                {"auto_pipeline_regions": [r.to_dict() for r in plan.regions]}
                if plan.regions
                else {}
            ),
        )
    # Planless verdicts are per synthesis run, like planless_results
    for main_inst, target_mhz in planless_goal_mains:
        standalone_mhz = as_written_mhz.get(main_inst)
        RECORD_SWEEP_OUTCOME(
            parser_state.LogicInstLookupTable[main_inst].func_name,
            target_mhz,
            "as_written",
            record=iter_records.get(main_inst),
            standalone_mhz=(
                None if standalone_mhz is None else round(standalone_mhz, 3)
            ),
        )
    WRITE_SWEEP_HISTORY(parser_state, multimain_timing_params, build_complete=False)

    return multimain_timing_params


# ─────────────────────────────────────────────
# Sweep drivers: the throughput sweep entry point, the coarse sweep, and the
# seeded confirm-or-sweep used by the .latency pin-and-confirm loop
# ─────────────────────────────────────────────

# Sweep state for a single pipeline inst of logic
# (a main inst or an isolated hotspot func inst - used by the coarse sweep)
class InstSweepState:
    def __init__(self):
        self.met_timing = False
        self.coarse_results = {}
        self.timing_report = None  # Current timing report with multiple paths
        self.mhz_to_latency = {}  # BEST dict[mhz] = latency
        self.latency_to_mhz = {}  # BEST dict[latency] = mhz
        self.last_mhz = None
        self.last_latency = None

        # Coarse grain sweep
        self.coarse_latency = None
        self.initial_guess_latency = None
        self.last_non_passing_latency = None
        self.last_latency_increase = None
        self.worse_or_same_tries_count = 0
        self.schedulers = {}  # AUTO_PIPELINE._SCHEDULER's, for one set of delays
        # The last candidate as schedules around it see it (AUTO_PIPELINE.HeldPipeline)
        self.coarse_held = None
        self.most_useful_latency = None  # More clocks than this shorten no stage


def REPORT_CONFIRMATION_RESULTS(
    timing_report, parser_state, multimain_timing_params, run_name="confirmation run"
):
    """One worst-path verdict per MAIN; per-MCP detail stays in path evidence.

    Optional MCP paths are cycle-normalized observations, not extra final
    frequencies for the MAIN. Aggregate before printing or recording failure.
    """
    measured_mhz = {}
    for path in FEEDBACK_PATHS(timing_report, parser_state, multimain_timing_params):
        mhz = 1000.0 / path.path_delay_ns
        for main in PATH_OWNING_MAINS(path, parser_state, multimain_timing_params):
            if SYN.GET_TARGET_MHZ(main, parser_state) is not None:
                measured_mhz[main] = min(mhz, measured_mhz.get(main, mhz))
    failures = []
    for main, mhz in sorted(measured_mhz.items()):
        goal = SYN.GET_TARGET_MHZ(main, parser_state)
        name = parser_state.LogicInstLookupTable[main].func_name
        verdict = "PASS" if mhz >= goal else "FAIL"
        print(
            f"{verdict} {name}: {mhz:.2f} MHz vs {goal:.2f} MHz goal; "
            f"worst reported path ({run_name})",
            flush=True,
        )
        if mhz < goal:
            failures.append((name, goal, mhz, run_name))
    return not failures, measured_mhz, failures


def FINAL_RUN_MEETS_TIMING(timing_report, parser_state, multimain_timing_params):
    """Whether the --pins run of the final design meets every goal. Its misses become
    the build's timing failures.

    A path that belongs to no MAIN counts here too, under its clock's name: the sweep
    has nothing to change for one, but the board needs every clock to work.
    """
    run_name = "final --pins run"
    _met, _measured, failures = REPORT_CONFIRMATION_RESULTS(
        timing_report, parser_state, multimain_timing_params, run_name
    )
    for path in FEEDBACK_PATHS(timing_report, parser_state, multimain_timing_params):
        goal = getattr(path, "target_mhz", None)
        mhz = 1000.0 / path.path_delay_ns
        if (
            goal is not None
            and mhz < goal
            and not PATH_OWNING_MAINS(path, parser_state, multimain_timing_params)
        ):
            print(
                f"FAIL {path.path_group}: {mhz:.2f} MHz vs {goal:.2f} MHz goal; "
                f"worst reported path ({run_name})",
                flush=True,
            )
            failures.append((path.path_group, goal, mhz, run_name))
    multimain_timing_params.sweep_timing_failures = failures
    return not failures


def DO_SEEDED_CONFIRM_OR_SWEEP(parser_state, multimain_timing_params):
    """Pin-and-confirm pass 2: with pipelining seeded from the previous
    pass's sweep result (SEED_TIMING_PARAMS_FROM_PREVIOUS), run ONE
    full-design synthesis and check timing instead of a fresh sweep.

    Returns (multimain_timing_params, met). met=True is the expected cheap
    path: the pinned stage counts still meet timing, so the .latency values
    the design's Python consumed equal the stage counts actually built.
    met=None means isolated MCP seeding changed a consumed count, so no
    synthesis ran and the driver re-elaborates with the seeded counts. On
    timing failure, falls back to the full planned sweep -- which replans
    from a fresh zero-clock table each iteration (informed by the disk-cached
    measured path delays), so the seeded table can't corrupt it."""
    SYN.PART_SET_TOOL(parser_state.part)
    # Mirror the planned sweep's per-iteration write sequence for the seeded params
    VHDL.WRITE_CLK_CROSS_ENTITIES(parser_state, multimain_timing_params)
    ancestor_insts = AUTO_PIPELINE.INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES(
        multimain_timing_params.TimingParamsLookupTable, parser_state
    )
    AUTO_PIPELINE.WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(
        multimain_timing_params.TimingParamsLookupTable, parser_state, ancestor_insts
    )
    VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params)
    SYN.WRITE_BLACK_BOX_FILES(parser_state, multimain_timing_params, False)
    SYN.WRITE_REGISTERS_ESTIMATE_FILE(parser_state, multimain_timing_params)
    SYN.WRITE_AREA_ESTIMATE_FILE(parser_state, multimain_timing_params)

    if NO_SWEEP:
        # --no_sweep: skip the confirmation synthesis. The convergence loop's
        # real job (making the .latency ints the Python consumed equal the
        # stage counts actually built) is decided by HARVEST_AUTO_PIPELINE_LATENCIES,
        # not by this timing verdict, so it still works.
        print(
            "--no_sweep: skipping AUTO_PIPELINE confirmation synthesis. "
            "Timing is NOT confirmed.",
            flush=True,
        )
        multimain_timing_params.sweep_timing_failures = []
        return multimain_timing_params, True

    # What's about to be synthesized, printed BEFORE the long wait below --
    # mirrors SWEEP.py's own "about to synthesize" print, but reads directly
    # off the seeded TimingParamsLookupTable (the pinned state actually
    # about to be built) rather than a fresh plan.
    TimingParamsLookupTable = multimain_timing_params.TimingParamsLookupTable
    for main_inst in parser_state.main_mhz:
        main_logic = parser_state.LogicInstLookupTable[main_inst]
        if SYN.LOGIC_IS_ZERO_DELAY(main_logic, parser_state, allow_none_delay=True):
            continue
        subtrees = AUTO_PIPELINE.COLLECT_CUT_SUBTREES(main_inst, parser_state)
        if len(subtrees) == 0:
            continue
        _monolithic, _regions, total_stages = SUMMARIZE_SUBTREE_PIPELINE(
            main_inst, subtrees, TimingParamsLookupTable, parser_state
        )
        print(
            f"[sweep] {main_logic.func_name}: about to synthesize (pinned "
            f"from previous pass), {total_stages} pipeline "
            f"register stage(s) ({total_stages + 1} pipeline stages)",
            flush=True,
        )

    seeded = AUTO_MULTI_CYCLE.SEED_COUNTS(parser_state, multimain_timing_params) or {}
    consumed = AUTO_MULTI_CYCLE.ELABORATED_AUTO_MULTI_CYCLE_NCYCLES(parser_state) if seeded else {}
    stale = {k: (consumed[k], n) for k, n in sorted(seeded.items()) if k in consumed and consumed[k] != n}
    if stale:
        # The handshake compares against the .latency this elaboration
        # consumed, so the driver must re-elaborate with the seeded counts
        # whatever a synthesis now reports. Confirm that hardware instead.
        print(
            "[sweep] Isolated AUTO_MULTI_CYCLE seeds changed counts this elaboration consumed ("
            + ", ".join(f"{k}: {a}->{b}" for k, (a, b) in stale.items())
            + "); re-elaborating before confirmation synthesis.",
            flush=True,
        )
        multimain_timing_params.sweep_timing_failures = []
        return multimain_timing_params, None
    groups = AUTO_MULTI_CYCLE.COLLECT_AUTO_MULTI_CYCLE_GROUPS(parser_state)
    confirmation_iteration = 0
    while True:
        confirmation_iteration += 1
        print("Running confirmation synthesis with pipelining pinned from the previous pass...", flush=True)
        timing_report = SYN.RUN_MULTIMAIN_SYN(
            parser_state, multimain_timing_params, run_purpose="confirmation"
        )
        RECORD_SYNTHESIS_OBSERVATION(parser_state, multimain_timing_params, timing_report,
                                     f"confirmation-{confirmation_iteration}")
        failed_non_mcp = set()
        changed = False
        for path in FEEDBACK_PATHS(timing_report, parser_state, multimain_timing_params):
            # A MAIN the path only crosses keeps its implementation; the
            # endpoint owner carries the failure (PATH_MAIN_ROLES)
            mains = PATH_OWNING_MAINS(path, parser_state, multimain_timing_params)
            goals = [SYN.GET_TARGET_MHZ(m, parser_state) for m in mains]
            goals = [g for g in goals if g is not None]
            if not goals or 1000.0 / path.path_delay_ns >= max(goals):
                continue
            group = AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT(
                path, groups, parser_state, multimain_timing_params)
            if group is None:
                failed_non_mcp.update(mains)
            else:
                _, raised, _ = AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_FEEDBACK(
                    group, path, max(goals), multimain_timing_params)
                changed |= raised
        if changed and not failed_non_mcp:
            if confirmation_iteration > MAX_CONFIRMATION_MCP_REPAIRS:
                print(
                    f"[sweep] MCP-only confirmation still failing after {MAX_CONFIRMATION_MCP_REPAIRS} "
                    "count repairs; stopping this bounded repair (timing not met).",
                    flush=True,
                )
                break
            print("[sweep] MCP-only confirmation failure: preserving all pipelines and re-confirming adjusted constraints.", flush=True)
            continue
        break
    if len(timing_report.path_reports) == 0:
        print(timing_report.orig_text)
        EXPLAIN_NO_PATHS(timing_report)
        sys.exit(-1)
    SYN.PRINT_MEASURED_AREA_IF_AVAILABLE(
        timing_report,
        SYN.ESTIMATE_DESIGN_AREA(parser_state, multimain_timing_params)["total_area"],
    )
    if all(
        SYN.GET_TARGET_MHZ(m, parser_state) is None
        or 1000.0 / path.path_delay_ns >= SYN.GET_TARGET_MHZ(m, parser_state)
        for path in FEEDBACK_PATHS(timing_report, parser_state, multimain_timing_params)
        for m in GET_MAIN_INSTS_FOR_PATH_REPORT(path, parser_state, multimain_timing_params)
    ):
        timing_report = CONFIRM_PROVISIONAL_MCP_SEEDS(timing_report, parser_state, multimain_timing_params)
    met, measured_mhz, confirmation_failures = REPORT_CONFIRMATION_RESULTS(
        timing_report, parser_state, multimain_timing_params
    )
    # Feed the driver's TIMING NOT MET exit gate: the confirmation's verdict
    # is the pass-2 result when it holds; when it fails, the fallback sweep
    # below sets its own sweep_timing_failures, which governs instead.
    multimain_timing_params.sweep_timing_failures = confirmation_failures
    # A passing confirmation runs no sweep, so without this the history would
    # still describe the previous pass's sweep
    RECORD_CONFIRMATION_RESULTS(
        parser_state, multimain_timing_params, measured_mhz, met
    )
    if met:
        return multimain_timing_params, True
    if not failed_non_mcp:
        return multimain_timing_params, False
    if not any(AUTO_PIPELINE.COLLECT_CUT_SUBTREES(m, parser_state) for m in failed_non_mcp):
        # Only MAINs with nothing auto-pipelining can change failed: a
        # fallback sweep could not change their paths either
        print(
            "AUTO_PIPELINE confirmation failed only in MAINs auto-pipelining cannot "
            "change; keeping the confirmed implementation (timing not met).",
            flush=True,
        )
        return multimain_timing_params, False
    # Preserve every unaffected MAIN's realized implementation through fallback.
    multimain_timing_params.confirmation_preserved_mains = {
        m: AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(m, TimingParamsLookupTable, parser_state)
        for m in parser_state.main_mhz if m not in failed_non_mcp
    }
    print("AUTO_PIPELINE confirmation failed: replanning implicated pipelined MAINs; preserving unaffected implementations.", flush=True)
    return DO_PLANNED_THROUGHPUT_SWEEP(
        parser_state, multimain_timing_params
    ), False


def DO_THROUGHPUT_SWEEP(
    parser_state,
    coarse_only=False,
    starting_guess_latency=None,
    do_incremental_guesses=True,
    comb_only=False,
    stop_at_latency=None,
):
    # Make sure syn tool is set
    SYN.PART_SET_TOOL(parser_state.part)

    for main_func in parser_state.main_mhz:
        main_logic = parser_state.FuncLogicLookupTable[main_func]
        if main_logic.delay is not None and main_logic.delay > 0:
            mhz = SYN.GET_TARGET_MHZ(main_func, parser_state, allow_no_syn_tool=True)
            print("Function:", main_func, "Target MHz:", mhz, flush=True)

    # Populate timing lookup table as all 0 clk
    print("Starting with no added pipelining...", flush=True)
    ZeroAddedClocksTimingParamsLookupTable = AUTO_PIPELINE.GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(
        parser_state
    )
    multimain_timing_params = AUTO_PIPELINE.MultiMainTimingParams()
    multimain_timing_params.TimingParamsLookupTable = (
        ZeroAddedClocksTimingParamsLookupTable
    )

    # Write clock cross entities
    VHDL.WRITE_CLK_CROSS_ENTITIES(parser_state, multimain_timing_params)

    # Write multi-main top
    VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params)

    # Re-write black box modules that are no longer in final state starting throughput sweep
    SYN.WRITE_BLACK_BOX_FILES(parser_state, multimain_timing_params, False)

    # Can only do comb. logic with yosys json for now
    if OPEN_TOOLS.YOSYS_JSON_ONLY:
        print(
            "Running Yosys on top level without added pipelining. logic. TODO: Complete feedback for pipeline params..."
        )
        comb_only = True
        SYN.SYN_TOOL = OPEN_TOOLS

    # If comb. logic only
    if comb_only:
        # Fixed AUTO_PIPELINE latency= call sites keep their registers even here
        fixed_timing_params = AUTO_PIPELINE.BUILD_FIXED_AUTO_PIPELINE_TIMING_PARAMS(parser_state)
        if fixed_timing_params is not None:
            multimain_timing_params = fixed_timing_params
            VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params)
        print("Running synthesis on top level without added pipelining...", flush=True)
        for main_func in parser_state.main_mhz:
            main_func_timing_params = multimain_timing_params.TimingParamsLookupTable[
                main_func
            ]
            main_func_latency = main_func_timing_params.GET_TOTAL_LATENCY(
                parser_state, multimain_timing_params.TimingParamsLookupTable
            )
            if main_func_latency > 0:
                print(
                    main_func,
                    ":",
                    main_func_latency,
                    "clocks latency total...",
                    flush=True,
                )
        # Comb logic only AND coarse?
        if coarse_only:
            print("Using --coarse and --comb doesnt make sense? TODO fix?")
            sys.exit(-1)
        else:
            # Regular multi main top comb logic
            timing_report = SYN.RUN_MULTIMAIN_SYN(
                parser_state,
                multimain_timing_params,
                run_purpose="comb_characterization",
            )

        RECORD_SYNTHESIS_OBSERVATION(parser_state, multimain_timing_params, timing_report, "comb")
        # Print a little timing info to characterize comb logic
        clk_to_mhz, constraints_filepath = SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(
            parser_state
        )
        for reported_clock_group, path_report in timing_report.path_reports.items():
            passfail = ""
            mhz = 1000.0 / path_report.path_delay_ns
            if reported_clock_group in clk_to_mhz and not SYN.MEASURE_FMAX:
                target_mhz = clk_to_mhz[reported_clock_group]
                if target_mhz is not None:
                    if mhz >= target_mhz:
                        passfail = "PASS "
                    else:
                        passfail = "FAIL "
            print(
                f"{passfail}Clock {reported_clock_group} FMAX: {mhz:.3f} MHz ({path_report.path_delay_ns:.3f} ns)",
                flush=True,
            )
        SYN.PRINT_MEASURED_AREA_IF_AVAILABLE(
            timing_report,
            SYN.ESTIMATE_DESIGN_AREA(parser_state, multimain_timing_params)["total_area"],
        )

        # sweep_history.json gets a record for every top level synthesis run,
        # and a --comb build is one: the design as written, no added
        # pipelining. Without this the unpipelined point -- the one every
        # sweep starts from, and the only measurement of what the logic costs
        # before any cuts -- was reported to the console and then thrown away.
        NEXT_SWEEP_HISTORY_RUN()
        for main_func in parser_state.main_mhz:
            main_clk = "clk_" + VHDL.CLK_EXT_STR(main_func, parser_state)
            path_report = timing_report.path_reports.get(main_clk)
            if path_report is None and len(timing_report.path_reports) == 1:
                # Single clock: whatever the tool called it is this main's.
                (path_report,) = timing_report.path_reports.values()
            curr_mhz = (
                1000.0 / path_report.path_delay_ns
                if path_report is not None and path_report.path_delay_ns
                else None
            )
            goal_mhz = SYN.GET_TARGET_MHZ(
                main_func, parser_state, allow_no_syn_tool=True
            )
            main_latency = multimain_timing_params.TimingParamsLookupTable[
                main_func
            ].GET_TOTAL_LATENCY(
                parser_state, multimain_timing_params.TimingParamsLookupTable
            )
            record = RECORD_SWEEP_ITERATION(
                main_func,
                goal_mhz,
                {
                    "iter": 0,
                    "main": main_func,
                    "goal_mhz": goal_mhz,
                    "achieved_mhz": None if curr_mhz is None else round(curr_mhz, 3),
                    "met": (
                        None
                        if (curr_mhz is None or goal_mhz is None)
                        else curr_mhz >= goal_mhz
                    ),
                    "cuts": 0,
                    "main_latency": main_latency,
                    # Stage count, not added clocks: +1 like every other
                    # pipeline_stages in this file (see "deepest + 1").
                    "pipeline_stages": main_latency + 1,
                    "action": "comb",
                },
            )
            RECORD_SWEEP_OUTCOME(main_func, goal_mhz, "comb", record=record)
        WRITE_SWEEP_HISTORY(
            parser_state, multimain_timing_params, build_complete=True
        )

        return multimain_timing_params

    # Switch to coase if single main with no target mhz
    # -- but only if the coarse sweep could add latency somewhere under it. A
    # stateful main (Reg/Feedback, no AUTO_PIPELINE below) cannot take added
    # latency. Such a design has nothing to pipeline; the planned sweep skips goal-less
    # mains and characterizes the design as written with one synthesis run.
    if len(parser_state.main_mhz) == 1:
        main_func = list(parser_state.main_mhz.keys())[0]
        target_mhz = SYN.GET_TARGET_MHZ(main_func, parser_state)
        if target_mhz is None:
            if AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
                parser_state.FuncLogicLookupTable[main_func].func_name, parser_state
            ):
                print(
                    "Switching to coarse sweep since only main function has no specified frequency..."
                )
                coarse_only = True
            elif not coarse_only:
                print(
                    f"Main function {main_func} has no specified frequency and "
                    "nothing auto-pipelining can add latency to (ex. stateful, "
                    "no AUTO_PIPELINE regions) - no coarse sweep, characterizing "
                    "the design as written...",
                    flush=True,
                )

    # if coarse only
    if coarse_only:
        print("Doing coarse sweep only...", flush=True)
        for region in AUTO_PIPELINE.COLLECT_AUTO_PIPELINE_REGIONS(parser_state):
            if region.constraint.start() is not None:
                print(
                    f"NOTE: AUTO_PIPELINE {region.label()} "
                    f"start {region.constraint.start()} only sets "
                    "its bootstrap .latency under a coarse sweep, which starts "
                    "from its own latency guess.",
                    flush=True,
                )
        if len(parser_state.main_mhz) == 1:
            main_func = list(parser_state.main_mhz.keys())[0]
            if not AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
                parser_state.FuncLogicLookupTable[main_func].func_name, parser_state
            ):
                # Explicit --coarse (the automatic switch above never picks
                # an ineligible main): say why there is nothing to sweep
                raise Exception(
                    f"No main functions are elligible for pipelining: --coarse "
                    f"main function {main_func} has nothing auto-pipelining can "
                    "add latency to (ex. stateful, no AUTO_PIPELINE regions). "
                    "Drop --coarse to characterize the design as written."
                )
        elif len(parser_state.main_mhz) > 1:
            # Try to guess at main func, find funcs with delay and can be sliced
            possible_mains = []
            for main_func in parser_state.main_mhz:
                main_logic = parser_state.FuncLogicLookupTable[main_func]
                if (
                    main_logic.delay != 0
                    and AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
                        main_logic.func_name, parser_state
                    )
                ):
                    possible_mains.append(main_func)
            if len(possible_mains) == 1:
                main_func = possible_mains[0]
                print("Assuming coarse sweep is for main function:", main_func)
            elif len(possible_mains) == 0:
                raise Exception("No main functions are elligible for pipelining.")
            else:
                raise Exception(
                    f"Cannot do use a single coarse sweep with multiple pipelined main functions. Possible main functions: {possible_mains}"
                )
                sys.exit(-1)
        if parser_state.FuncLogicLookupTable[main_func].delay is None:
            # Only what MAINs with a clock goal pipeline has been measured
            SYN.ADD_PATH_DELAY_TO_LOOKUP(parser_state, root_func_names={main_func})
        target_mhz = SYN.GET_TARGET_MHZ(main_func, parser_state)
        if target_mhz is None:
            print("Main function:", main_func, "does not have a set target frequency.")
            target_mhz = SYN.INF_MHZ
            if starting_guess_latency is None:
                if NO_SWEEP:
                    # The incremental-from-zero strategy needs sweep
                    # iterations to grow the latency; --no_sweep takes the
                    # first guess as-is, which here would be zero added
                    # pipelining. Nothing to grow from - say so plainly
                    # instead of silently emitting an unpipelined design.
                    print(
                        "WARNING: --no_sweep with a coarse sweep of a main "
                        "with no target frequency has no first guess to make "
                        "(the coarse strategy grows incrementally from zero "
                        "added latency, which needs sweep iterations). "
                        "Emitting ZERO added pipelining. Set a @MAIN mhz "
                        "target, or pass --start N for N clocks of latency.",
                        flush=True,
                    )
                else:
                    print(
                        "Starting a coarse sweep incrementally from zero added latency logic.",
                        flush=True,
                    )
                starting_guess_latency = 0
                do_incremental_guesses = False
        max_allowed_latency_mult = None
        stop_at_n_worse_result = None
        inst_sweep_state = InstSweepState()
        (
            inst_sweep_state,
            _working_latency,
            multimain_timing_params.TimingParamsLookupTable,
        ) = DO_COARSE_THROUGHPUT_SWEEP(
            main_func,
            target_mhz,
            inst_sweep_state,
            parser_state,
            starting_guess_latency,
            do_incremental_guesses,
            max_allowed_latency_mult,
            stop_at_n_worse_result,
            stop_at_latency,
        )

        # Do update of top vhdl (not final though)
        is_final_top = False
        VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params, is_final_top)
        AUTO_PIPELINE.CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED(
            parser_state, multimain_timing_params.TimingParamsLookupTable
        )

        # Record unmet timing so the build fails with non zero exit (a coarse
        # sweep with no user target uses INF_MHZ = characterization, no gate).
        # --no_sweep never measured anything, so there is nothing to fail.
        if (
            not NO_SWEEP
            and target_mhz != SYN.INF_MHZ
            and not inst_sweep_state.met_timing
        ):
            achieved = inst_sweep_state.last_mhz
            if len(inst_sweep_state.mhz_to_latency) > 0:
                achieved = max(inst_sweep_state.mhz_to_latency.keys())
            multimain_timing_params.sweep_timing_failures = [
                (main_func, target_mhz, achieved, "coarse_sweep_not_met")
            ]

        NEXT_SWEEP_HISTORY_RUN()
        coarse_mhz = None
        if not NO_SWEEP:
            coarse_mhz = inst_sweep_state.last_mhz
            if not inst_sweep_state.met_timing and inst_sweep_state.mhz_to_latency:
                coarse_mhz = max(inst_sweep_state.mhz_to_latency.keys())
        RECORD_SWEEP_OUTCOME(
            parser_state.LogicInstLookupTable[main_func].func_name,
            None if target_mhz == SYN.INF_MHZ else target_mhz,
            "no_sweep" if NO_SWEEP else "coarse_sweep",
            achieved_mhz=None if coarse_mhz is None else round(coarse_mhz, 3),
        )

        return multimain_timing_params

    # Planned sweep: registers by schedule + one full design syn per iteration
    # with critical path attribution (see docs/SWEEP_DESIGN.md)
    print("Starting planned throughput sweep...", flush=True)
    return DO_PLANNED_THROUGHPUT_SWEEP(parser_state, multimain_timing_params)


def CHECK_INST_TIMING_REPORT_AND_ADJUST(
    inst_name,
    logic,
    inst_sweep_state,
    parser_state,
    TimingParamsLookupTable,
    target_mhz,
    working_latency,
    do_incremental_guesses,
    max_allowed_latency_mult,
    stop_at_n_worse_result,
    stop_at_latency,
):
    # Did it meet timing? Make adjusments as checking
    made_adj = False
    has_paths = len(inst_sweep_state.timing_report.path_reports) > 0
    inst_sweep_state.met_timing = has_paths
    for reported_clock_group in inst_sweep_state.timing_report.path_reports:
        path_report = inst_sweep_state.timing_report.path_reports[reported_clock_group]
        curr_mhz = 1000.0 / path_report.path_delay_ns
        # Oh boy old log files can still be used if target freq changes right?
        # Do a little hackery to get actual target freq right now, not from log
        # Could be a clock crossing too right?

        # Met timing?
        func_logic = parser_state.LogicInstLookupTable[inst_name]
        timing_params = TimingParamsLookupTable[inst_name]
        latency = timing_params.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
        met_timing = curr_mhz >= target_mhz
        if not met_timing:
            inst_sweep_state.met_timing = False

        # Print, log, maybe give up
        # NOTE: cuts (the clocks of the slowest pipeline under the instance) and
        # latency (of the instance) are separate numbers: a caller doesn't count
        # the clocks of an AUTO_PIPELINE call site.
        print(
            "{} Clock Goal: {:.2f} (MHz) Current: {:.2f} (MHz)({:.2f} ns) latency={} clks cuts={} slices".format(
                func_logic.func_name,
                target_mhz,
                curr_mhz,
                path_report.path_delay_ns,
                latency,
                inst_sweep_state.coarse_latency,
            ),
            flush=True,
        )
        best_mhz_so_far = 0.0
        if len(inst_sweep_state.mhz_to_latency) > 0:
            best_mhz_so_far = max(inst_sweep_state.mhz_to_latency.keys())
        better_mhz = curr_mhz >= best_mhz_so_far
        if better_mhz:
            # Log result
            inst_sweep_state.mhz_to_latency[curr_mhz] = latency
            inst_sweep_state.latency_to_mhz[latency] = curr_mhz
            # Log return val best result fmax
            working_latency = inst_sweep_state.coarse_latency
            # Reset count of bad tries
            inst_sweep_state.worse_or_same_tries_count = 0
        else:
            # Same or worse timing result
            inst_sweep_state.worse_or_same_tries_count += 1
            print(
                f"Same or worse timing result... (best={best_mhz_so_far})",
                flush=True,
            )
            if stop_at_n_worse_result is not None:
                if inst_sweep_state.worse_or_same_tries_count >= stop_at_n_worse_result:
                    print(
                        logic.func_name,
                        "giving up after",
                        inst_sweep_state.worse_or_same_tries_count,
                        "bad tries...",
                    )
                    continue

        # Intentionally stopping?
        if (
            stop_at_latency is not None
            and inst_sweep_state.coarse_latency >= stop_at_latency
        ):
            print("Stopping at", stop_at_latency, "clocks latency added...")
            continue

        # Only an explicit --stop asks for registers that shorten no stage
        most_latency = (
            math.inf if stop_at_latency is not None else inst_sweep_state.most_useful_latency
        )
        # Make adjustment if can be sliced
        if (
            not met_timing
            and inst_sweep_state.coarse_latency < most_latency
            and AUTO_PIPELINE.FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
                func_logic.func_name, parser_state
            )
        ):
            # DO incremental guesses based on time report results
            if do_incremental_guesses:
                max_path_delay = path_report.path_delay_ns
                # Given current latency for pipeline and stage delay what new total comb logic delay does this imply?
                total_delay = max_path_delay * (inst_sweep_state.coarse_latency + 1)
                # How many slices for that delay to meet timing
                fake_one_clk_mhz = 1000.0 / total_delay
                mult = target_mhz / fake_one_clk_mhz
                if mult > 1.0:
                    # Divide up into that many clocks
                    clks = int(mult) - 1
                    print("Timing report suggests", clks, "clocks...")
                    # Reached max check again before setting main_inst_to_coarse_latency
                    if max_allowed_latency_mult is not None:
                        if inst_sweep_state.initial_guess_latency == 0:
                            limit = max_allowed_latency_mult
                        else:
                            limit = (
                                inst_sweep_state.initial_guess_latency
                                * max_allowed_latency_mult
                            )
                        if clks >= limit:
                            print(
                                logic.func_name,
                                "reached maximum allowed latency, no more adjustments...",
                                "multiplier =",
                                max_allowed_latency_mult,
                            )
                            continue

                    # If very close to goal suggestion might be same clocks (or less?), still increment
                    if clks <= inst_sweep_state.coarse_latency:
                        clks = inst_sweep_state.coarse_latency + 1
                    clks = min(clks, most_latency)
                    # Calc diff in latency change
                    clk_inc = clks - inst_sweep_state.coarse_latency
                    # Should be getting smaller
                    if (
                        inst_sweep_state.last_latency_increase is not None
                        and clk_inc >= inst_sweep_state.last_latency_increase
                    ):
                        # Clip to last inc size - 1, minus one to always be narrowing down
                        # Extra div by 2 helps?
                        clk_inc = int(inst_sweep_state.last_latency_increase / 2)  # - 1
                        if clk_inc <= 0:
                            clk_inc = 1
                        clks = inst_sweep_state.coarse_latency + clk_inc
                        print("Clipped for decreasing jump size to", clks, "clocks...")

                    # Record
                    inst_sweep_state.last_non_passing_latency = (
                        inst_sweep_state.coarse_latency
                    )
                    inst_sweep_state.coarse_latency = clks
                    inst_sweep_state.last_latency_increase = clk_inc
                    made_adj = True
            else:
                # No guess, dumb increment by 1
                # Record, save non passing latency
                inst_sweep_state.last_non_passing_latency = (
                    inst_sweep_state.coarse_latency
                )
                inst_sweep_state.coarse_latency += 1
                inst_sweep_state.last_latency_increase = 1
                made_adj = True

    return made_adj, working_latency


def DO_COARSE_THROUGHPUT_SWEEP(
    inst_name,
    target_mhz,
    inst_sweep_state,
    parser_state,
    starting_guess_latency=None,
    do_incremental_guesses=True,
    max_allowed_latency_mult=None,
    stop_at_n_worse_result=None,
    stop_at_latency=None,
):
    """Synthesize one instance at more and more clocks until it meets the goal.

    Returns (inst_sweep_state, the clocks of its fastest candidate or None, the timing
    params of the last one). coarse_results has every candidate, by its clocks."""
    working_latency = None
    logic = parser_state.LogicInstLookupTable[inst_name]
    AUTO_PIPELINE.SET_INITIAL_COARSE_LATENCY_GUESS(
        inst_name, target_mhz, inst_sweep_state, parser_state, starting_guess_latency
    )

    # Do loop of:
    #   Reset top to 0 clk
    #   Schedule registers for the latency
    #   Syn multimain top
    #   Course adjust func latency
    # until mhz goals met
    while True:
        TimingParamsLookupTable, candidate = BUILD_COARSE_CANDIDATE(
            inst_name, inst_sweep_state, parser_state
        )
        candidate_latency = inst_sweep_state.coarse_latency

        if NO_SWEEP:
            # First planned guess only -- no sweep synthesis iterations.
            print(
                "--no_sweep: writing the first coarse guess for",
                logic.func_name,
                "without verifying it against real synthesis. Timing is NOT "
                "confirmed -- raise the @MAIN mhz target for more pipeline "
                "stages.",
                flush=True,
            )
            return inst_sweep_state, working_latency, TimingParamsLookupTable

        SYN.RUN_INST_SYN_AND_UPDATE_CACHE(
            inst_name, logic, inst_sweep_state, parser_state, TimingParamsLookupTable
        )

        made_adj, working_latency = CHECK_INST_TIMING_REPORT_AND_ADJUST(
            inst_name,
            logic,
            inst_sweep_state,
            parser_state,
            TimingParamsLookupTable,
            target_mhz,
            working_latency,
            do_incremental_guesses,
            max_allowed_latency_mult,
            stop_at_n_worse_result,
            stop_at_latency,
        )

        inst_sweep_state.coarse_results[candidate_latency] = {
            "met": inst_sweep_state.met_timing,
            **candidate,
        }

        # Intentionally stopping?
        if (
            stop_at_latency is not None
            and inst_sweep_state.coarse_latency >= stop_at_latency
        ):
            return inst_sweep_state, working_latency, TimingParamsLookupTable
        # Passed timing?
        if inst_sweep_state.met_timing:
            return inst_sweep_state, working_latency, TimingParamsLookupTable
        # Stuck?
        if not made_adj:
            if candidate_latency >= inst_sweep_state.most_useful_latency:
                print(
                    f"{logic.func_name}: more than {candidate_latency} clocks of latency "
                    "shorten no stage."
                )
            print(
                "Unable to make further adjustments. Failed coarse grain attempt meet timing for this module."
            )
            return inst_sweep_state, working_latency, TimingParamsLookupTable


def BUILD_COARSE_CANDIDATE(inst_name, inst_sweep_state, parser_state):
    """(timing params, what a MiniSweepLock takes from them) for coarse_latency clocks"""
    logic = parser_state.LogicInstLookupTable[inst_name]
    tpl = AUTO_PIPELINE.BUILD_AND_WRITE_COARSE_TIMING_PARAMS(
        inst_name, logic, inst_sweep_state, parser_state
    )
    return tpl, {
        "held": inst_sweep_state.coarse_held,
        "concrete": AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(inst_name, tpl, parser_state),
        "hash": tpl[inst_name].GET_HASH_EXT(tpl, parser_state),
    }


def FEEDBACK_PATHS(report, parser_state, params):
    """Independent MCP groups plus worst pipelining path per MAIN.

    Dedup bits first. Failing evidence precedes passing evidence so a second
    optional report can never erase a failure in the same implementation.
    """
    groups = AUTO_MULTI_CYCLE.COLLECT_AUTO_MULTI_CYCLE_GROUPS(parser_state)
    mcp, ordinary = {}, []
    for row in SYN.DISTINCT_PATHS(SYN.TIMING_REPORT_PATHS(report)):
        path = row["path"]
        if not path.path_delay_ns > 0:
            continue  # not setup-timing evidence
        group = AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT(
            path, groups, parser_state, params
        )
        if group is None:
            ordinary.append(path)
        elif group.key not in mcp or path.path_delay_ns > mcp[group.key].path_delay_ns:
            mcp[group.key] = path

    def failing(path):
        goals = [
            SYN.GET_TARGET_MHZ(m, parser_state)
            for m in GET_MAIN_INSTS_FOR_PATH_REPORT(path, parser_state, params)
        ]
        return any(g is not None and 1000.0 / path.path_delay_ns < g for g in goals)

    return sorted(
        list(mcp.values()) + ordinary,
        key=lambda p: (not failing(p), -p.path_delay_ns),
    )


def _KEEP_WORST_PLANLESS(results, main_inst, curr_mhz, met, target_mhz):
    """A later, passing optional path never replaces a MAIN's failing verdict."""
    old = results.get(main_inst)
    if old is not None and old[0] / old[2] <= curr_mhz / target_mhz:
        return False
    results[main_inst] = (curr_mhz, met, target_mhz)
    return True


def PATH_INSIDE_LOCK(path, plan, parser_state, tpl, hotspot_func=None):
    """Require two endpoints strictly within the same locked physical instance
    (of `hotspot_func` when given)."""
    if not path.start_reg_name or not path.end_reg_name:
        return False
    root = plan.main_inst
    marker = LOGIC.SUBMODULE_MARKER
    entity = VHDL.GET_ENTITY_NAME(
        root, parser_state.LogicInstLookupTable[root], tpl, parser_state
    )
    for inst in plan.locked:
        if (
            hotspot_func is not None
            and parser_state.LogicInstLookupTable[inst].func_name != hotspot_func
        ):
            continue
        local = inst[len(root) :]
        if local.startswith(marker):
            local = local[len(marker) :]  # a prefix, not a character set
        names = [
            VHDL.WIRE_TO_VHDL_NAME(n, parser_state)
            for n in local.split(LOGIC.SUBMODULE_MARKER)
            if n
        ]
        prefix = "/".join([entity] + names) + "/"
        if all(
            prefix in endpoint for endpoint in (path.start_reg_name, path.end_reg_name)
        ):
            # Input/output banks of the locked root are boundary evidence.
            tails = [
                e.split(prefix, 1)[1] for e in (path.start_reg_name, path.end_reg_name)
            ]
            if all("/" in tail or "raw_hdl_pipeline" in tail for tail in tails):
                return True
    return False


def EXPLAIN_NO_PATHS(report):
    """A report without timing paths: say whether the netlist was over capacity."""
    utilization = getattr(report, "utilization", None) or {}
    if utilization.get("status") == "over_capacity":
        print(
            "[sweep] DOES NOT FIT: the tool reported no timing paths for an over-capacity "
            "netlist; resource overflow: "
            + ", ".join(
                f"{r['resource']} {r['used']}/{r['available']}"
                for r in utilization.get("overutilization", [])
            ),
            flush=True,
        )
    else:
        print("Using a bad syn log file?")


def IMPLEMENTATION_SIGNATURE(parser_state, params):
    """Decision signature: each MAIN's entity hash, its clock and the MCP counts.
    The backend's input-byte/recipe signature is recorded separately."""
    values = []
    for root in sorted(parser_state.main_mhz):
        values.append(
            (
                root,
                params.TimingParamsLookupTable[root].GET_HASH_EXT(
                    params.TimingParamsLookupTable, parser_state
                ),
            )
        )
    values.append(
        (
            "clocks",
            [
                (m, SYN.GET_TARGET_MHZ(m, parser_state))
                for m in sorted(parser_state.main_mhz)
            ],
        )
    )
    values.append(
        ("mcp", sorted(getattr(params, "auto_multi_cycle_ncycles", {}).items()))
    )
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def RECORD_SYNTHESIS_OBSERVATION(parser_state, params, report, iteration):
    utilization = getattr(
        report, "utilization", dict(status="unknown", resources={}, overutilization=[])
    )
    tpl = params.TimingParamsLookupTable
    latencies = {
        "MAIN:" + m: tpl[m].GET_TOTAL_LATENCY(parser_state, tpl)
        for m in sorted(parser_state.main_mhz)
    }
    # Keyed by owning MAIN and canonical key, which survive re-elaboration;
    # physical instance paths (renamed by latency-sized wrappers) are kept
    # separately as evidence. Replicas of one key share one depth, else the
    # harvest fails, so a list here only records that divergence.
    regions = {}
    for inst, logic in sorted(parser_state.LogicInstLookupTable.items()):
        for local, key in sorted(
            getattr(logic, "sub_inst_to_auto_pipeline_key", {}).items()
        ):
            child = inst + LOGIC.SUBMODULE_MARKER + local
            if key is not None and child in tpl:
                owner = child.split(LOGIC.SUBMODULE_MARKER, 1)[0]
                regions.setdefault("AUTO_PIPELINE:" + owner + ":" + key, {})[child] = tpl[
                    child
                ].GET_TOTAL_LATENCY(parser_state, tpl)
    for name, rows in regions.items():
        depths = sorted(set(rows.values()))
        latencies[name] = depths[0] if len(depths) == 1 else depths
    previous = next(
        (
            o
            for o in reversed(SYNTHESIS_OBSERVATIONS)
            if o["utilization"]["status"] == "within_reported_limits"
        ),
        None,
    )
    delta = {
        m: dict(previous=previous["latencies"].get(m), current=v)
        for m, v in latencies.items()
        if previous and previous["latencies"].get(m) != v
    }
    observation = dict(
        run=SWEEP_HISTORY_RUN,
        iteration=iteration,
        auto_pipeline_pass=getattr(AUTO_PIPELINE, "CURRENT_LATENCY_PASS", 1),
        log_path=getattr(report, "log_path", None),
        cache_hit=getattr(report, "cache_hit", None),
        input_signature=getattr(report, "input_signature", None),
        elapsed_seconds=getattr(report, "elapsed_seconds", None),
        optional_report_ms=getattr(report, "optional_report_ms", None),
        timing_reports=getattr(report, "timing_artifacts", None),
        implementation_signature=IMPLEMENTATION_SIGNATURE(
            parser_state, params
        ),
        utilization=utilization,
        latencies=latencies,
        auto_pipeline_instances={name: sorted(rows) for name, rows in regions.items()},
        latency_changes_since_fit=delta,
        auto_multi_cycle_ncycles=dict(
            getattr(params, "auto_multi_cycle_ncycles", {}) or {}
        ),
        coverage=getattr(report, "coverage", {}),
        paths=[
            dict(
                **SYN.SERIALIZE_PATH_REPORT(row["path"]),
                member_count=row["member_count"],
                query_scopes=row["query_scopes"],
                **_SERIALIZE_MAIN_ROLES(row["path"], parser_state, params),
            )
            for row in SYN.DISTINCT_PATHS(SYN.TIMING_REPORT_PATHS(report))
        ],
    )
    observation["estimated_main_ffs"] = dict(getattr(params, "sweep_main_ffs", {}))
    failing = [
        path
        for path in SYN.TIMING_REPORT_PATHS(report)
        if path.path_delay_ns > 0
        and any(
            SYN.GET_TARGET_MHZ(m, parser_state) is not None
            and 1000.0 / path.path_delay_ns < SYN.GET_TARGET_MHZ(m, parser_state)
            for m in GET_MAIN_INSTS_FOR_PATH_REPORT(path, parser_state, params)
        )
    ]
    owning = {path_id: PATH_OWNING_MAINS(path, parser_state, params) for path_id, path in enumerate(failing)}
    observation["mains_with_reported_failure"] = sorted(
        {
            m
            for path_id, path in enumerate(failing)
            for m in owning[path_id]
            if SYN.GET_TARGET_MHZ(m, parser_state) is not None
            and 1000.0 / path.path_delay_ns < SYN.GET_TARGET_MHZ(m, parser_state)
        }
    )
    # MAINs a failing path only crosses (PATH_MAIN_ROLES): on the path, but
    # not its owner and unable to register it
    crossed = sorted(
        {
            m
            for path_id, path in enumerate(failing)
            for m in GET_MAIN_INSTS_FOR_PATH_REPORT(path, parser_state, params)
            if m not in owning[path_id]
        }
    )
    if crossed:
        observation["mains_crossed_by_failure"] = crossed
    last = SYNTHESIS_OBSERVATIONS[-1] if SYNTHESIS_OBSERVATIONS else None
    observation["register_growth_without_prior_failure"] = {}
    if last and last["auto_pipeline_pass"] == observation["auto_pipeline_pass"]:
        observation["register_growth_without_prior_failure"] = {
            m: max(0, value - last["estimated_main_ffs"][m])
            for m, value in observation["estimated_main_ffs"].items()
            if m in last.get("estimated_main_ffs", {})
            and m not in last.get("mains_with_reported_failure", [])
        }
    SYNTHESIS_OBSERVATIONS.append(observation)
    if utilization["status"] != "over_capacity":
        return observation
    first = (
        sum(
            o["utilization"]["status"] == "over_capacity"
            for o in SYNTHESIS_OBSERVATIONS
        )
        == 1
    )
    if first or STOP_ON_OVER_CAPACITY:
        print(
            f"\n[sweep] DOES NOT FIT: pass {observation['auto_pipeline_pass']}, iteration {iteration}",
            flush=True,
        )
        for item in utilization["overutilization"]:
            print(
                f"  {item['resource']}: requested {item['used']}, available {item['available']}",
                flush=True,
            )
        for resource, item in utilization["resources"].items():
            if item["used"] > item["available"]:
                print(
                    f"  {resource}: used {item['used']}, available {item['available']}",
                    flush=True,
                )
        print(
            f"  Latency changes since last netlist within reported capacity: {delta or 'none recorded'}",
            flush=True,
        )
        print(
            "  Over-capacity synthesis timing does not establish achievable device timing.",
            flush=True,
        )
    if STOP_ON_OVER_CAPACITY:
        params.sweep_timing_failures = [
            (
                parser_state.LogicInstLookupTable[m].func_name,
                SYN.GET_TARGET_MHZ(m, parser_state),
                None,
                "device_over_capacity",
            )
            for m in parser_state.main_mhz
        ]
        for m in parser_state.main_mhz:
            RECORD_SWEEP_OUTCOME(
                parser_state.LogicInstLookupTable[m].func_name,
                SYN.GET_TARGET_MHZ(m, parser_state),
                "over_capacity",
            )
        WRITE_SWEEP_HISTORY(parser_state, params, build_complete=False)
        raise SystemExit(
            "DOES NOT FIT: stopped before timing feedback (--stop_on_over_capacity). Artifacts preserved."
        )
    return observation


def CONFIRM_PROVISIONAL_MCP_SEEDS(report, parser_state, params, seen_implementations=None):
    """One batched downward trial of provisional MCP seeds.

    With `seen_implementations` (the sweep's), an already-observed signature
    is reused instead of synthesized; a backend run is recorded (and so counted
    through SYNTHESIS_OBSERVATIONS by the caller).
    """
    proposals = AUTO_MULTI_CYCLE.PROPOSE_CONFIRM_DOWN(report, parser_state, params)
    if not proposals:
        return report
    original = dict(params.auto_multi_cycle_ncycles)
    params.auto_multi_cycle_ncycles.update(proposals)
    print(
        f"[sweep] Confirming provisional MCP seeds down once: {proposals}", flush=True
    )
    signature = None
    if seen_implementations is not None:
        signature = IMPLEMENTATION_SIGNATURE(parser_state, params)
    if signature is not None and signature in seen_implementations:
        print("[sweep] MCP confirm-down candidate already observed; reusing it.", flush=True)
        trial = seen_implementations[signature]
    else:
        trial = SYN.RUN_MULTIMAIN_SYN(
            parser_state, params, run_purpose="mcp_confirm_down"
        )
        RECORD_SYNTHESIS_OBSERVATION(parser_state, params, trial, "mcp-confirm-down")
        if signature is not None:
            seen_implementations[signature] = trial
    for path in SYN.TIMING_REPORT_PATHS(trial):
        mains = GET_MAIN_INSTS_FOR_PATH_REPORT(path, parser_state, params)
        goals = [SYN.GET_TARGET_MHZ(m, parser_state) for m in mains]
        if any(g is not None and 1000.0 / path.path_delay_ns < g for g in goals):
            params.auto_multi_cycle_ncycles = original
            print(
                "[sweep] MCP confirm-down failed; restoring the previous passing counts and observation.",
                flush=True,
            )
            return report
    print(
        "[sweep] MCP confirm-down passed; counts are now grow-only for this datapath shape.",
        flush=True,
    )
    return trial
