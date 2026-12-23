# This file contains timing models, and other estimation tools that characterize devices
# The goal to is reduce time spent calling on or iterating with slow synthesis+pnr tools
# Primarily this begins with modelings timing delays, but could model resource usage too in future

# In line with issues like:
# https://github.com/JulianKemmerer/PipelineC/issues/46
# https://github.com/JulianKemmerer/PipelineC/issues/48
# https://github.com/JulianKemmerer/PipelineC/issues/64

# NOTE: only for integer operations (not floats)

import hashlib
import os, re
import shlex
import time

from utilities import GET_SHELL_CMD_OUTPUT


# ═══════════════════════════════════════════════════════════════════════════
# Section (a): sky130 liberty NLDM data load + delay/setup table lookups.
#
# Real, load-dependent cell delay -- the missing physics behind PyRTL's flat
# per-gate-type/width-only cost model (see docs/DEVICE_MODELS_DESIGN.md and
# the plan this was built from). Reads a small condensed JSON data pack
# (src/liberty_data/, generated offline by a scratchpad script from a real
# sky130_fd_sc_hvl__tt_025C_3v30.lib -- see that script's docstring), not the
# raw multi-MB liberty file, so there is no runtime PDK dependency.
#
# Deliberately depends on nothing but the stdlib (os, json, math) -- no SYN,
# VHDL, or OPEN_TOOLS import anywhere in this section or section (b) below,
# so both can be imported and driven standalone (e.g. by a V6-style
# validation script run directly against latchup's own exported netlists)
# with zero PipelineC compiler integration. Only section (c) (the actual
# SYN_TOOL surface, further down) is allowed to depend on the rest of the
# compiler, and it does so via imports local to its own functions for
# exactly this reason.
# ═══════════════════════════════════════════════════════════════════════════

import json as _json

_LIBERTY_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "liberty_data")
DEFAULT_LIBRARY = "sky130_fd_sc_hvl"
DEFAULT_CORNER = "tt_025C_3v30"

# No clock-tree or interconnect model (matches latchup's own timing.log,
# which reports zero net delay throughout -- see plan finding 7): every
# primary input and the idealized global clock source both settle with this
# transition. Real per-cell delay tables are dominated by output LOAD
# capacitance, not input transition (e.g. dfxtp_1's own Q-arc varies ~6x
# across its full load range at a *fixed* input transition, but only a few
# percent across its full transition range at fixed load) -- so this
# constant is a second-order simplification, not the dominant error term.
DEFAULT_TRANSITION_NS = 0.03

_liberty_cache = {}  # (library, corner) -> {cell_name: CellModel}


def _bilinear(table, x, y):
    """2D NLDM table lookup: x against index_1, y against index_2, with
    linear EXTRAPOLATION past either axis's bounds (not clamping) -- a real
    out-of-characterized-range load is real and must still get a
    worse-than-table-edge delay. Clamping was measured (V1, prior session)
    to silently underpredict exactly the cells whose real load exceeds their
    characterized range, which is the decisive cliff mechanism this whole
    model exists to capture.
    """
    idx1 = table["index_1"]
    idx2 = table["index_2"]
    rows = table["values"]

    def bracket(arr, v):
        if len(arr) == 1:
            return 0, 0, 0.0
        if v <= arr[0]:
            return 0, 1, (v - arr[0]) / (arr[1] - arr[0]) if arr[1] != arr[0] else 0.0
        if v >= arr[-1]:
            n = len(arr) - 1
            m = n - 1
            return m, n, (v - arr[m]) / (arr[n] - arr[m]) if arr[n] != arr[m] else 0.0
        for i in range(len(arr) - 1):
            if arr[i] <= v <= arr[i + 1]:
                frac = (v - arr[i]) / (arr[i + 1] - arr[i]) if arr[i + 1] != arr[i] else 0.0
                return i, i + 1, frac
        return len(arr) - 1, len(arr) - 1, 0.0

    i0, i1, fx = bracket(idx1, x)
    j0, j1, fy = bracket(idx2, y)
    v00, v01 = rows[i0][j0], rows[i0][j1]
    v10, v11 = rows[i1][j0], rows[i1][j1]
    v0 = v00 + (v01 - v00) * fy
    v1 = v10 + (v11 - v10) * fy
    return v0 + (v1 - v0) * fx


class CellModel:
    """One liberty cell's pins, arcs (combinational delay/transition tables,
    keyed by (out_pin, related_pin)), and setup/hold constraints (keyed by
    (in_pin, related_pin, timing_type)). Pure data + table lookups -- no
    graph/STA logic lives here, that's section (b) below.
    """

    def __init__(self, name, cell_json):
        self.name = name
        self.input_pins = cell_json["input_pins"]  # pin -> {"cap":.., "is_clock":..}
        self.output_pins = cell_json["output_pins"]  # pin -> {"max_capacitance":..}
        self.max_transition = cell_json.get("max_transition")
        self.is_sequential = cell_json.get("is_sequential", False)
        self._arcs = {}  # (out_pin, related_pin) -> arc dict
        for arc in cell_json.get("arcs", []):
            self._arcs[(arc["out_pin"], arc["related_pin"])] = arc
        self._constraints = {}  # (in_pin, related_pin, timing_type) -> entry dict
        for c in cell_json.get("constraints", []):
            self._constraints[(c["in_pin"], c["related_pin"], c["timing_type"])] = c
        self._clock_pins = {p for p, v in self.input_pins.items() if v.get("is_clock")}

    def is_clock_pin(self, pin):
        return pin in self._clock_pins

    def clock_pin(self):
        return next(iter(self._clock_pins), None)

    def input_pin_cap(self, pin):
        v = self.input_pins.get(pin)
        return v["cap"] if v else 0.0

    def timing_sense(self, out_pin, related_pin):
        arc = self._arcs.get((out_pin, related_pin))
        return arc.get("timing_sense") if arc else None

    def table_lookup(self, out_pin, related_pin, kind, in_trans, load_cap):
        """kind in ('cell_rise','cell_fall'). Returns (delay_ns, out_transition_ns,
        violates_max_capacitance) or None if this cell has no such arc."""
        arc = self._arcs.get((out_pin, related_pin))
        if arc is None:
            return None
        tbl = arc.get(kind)
        if tbl is None:
            return None
        delay = _bilinear(tbl, in_trans, load_cap)
        trans_kind = "rise_transition" if kind == "cell_rise" else "fall_transition"
        ttbl = arc.get(trans_kind)
        trans = _bilinear(ttbl, in_trans, load_cap) if ttbl is not None else in_trans
        if self.max_transition is not None:
            trans = min(trans, self.max_transition)
        mc = self.output_pins.get(out_pin, {}).get("max_capacitance")
        violates = mc is not None and load_cap > mc
        return delay, trans, violates

    def setup_requirement(self, in_pin, related_pin, data_trans, clk_trans):
        """Worst-case (rise/fall) setup_rising/setup_falling requirement in ns
        for this (in_pin, related_pin), or 0.0 if this cell declares none
        (e.g. not the data pin, or a cell type with no setup constraint)."""
        best = None
        for (ip, rp, ttype), entry in self._constraints.items():
            if ip != in_pin or rp != related_pin or "setup" not in ttype:
                continue
            for kind in ("rise_constraint", "fall_constraint"):
                tbl = entry.get(kind)
                if tbl is None:
                    continue
                v = _bilinear(tbl, data_trans, clk_trans)
                if best is None or v > best:
                    best = v
        return best if best is not None else 0.0


def LOAD_LIBERTY(library=DEFAULT_LIBRARY, corner=DEFAULT_CORNER):
    """Returns {cell_name: CellModel} for (library, corner), cached. Raises if
    no data pack has been generated for that pair -- see
    src/liberty_data/README (generator script lives in scratchpad, not
    shipped; this repo only ships the one pack currently validated)."""
    key = (library, corner)
    if key in _liberty_cache:
        return _liberty_cache[key]
    path = os.path.join(_LIBERTY_DATA_DIR, f"{library}__{corner}.json")
    if not os.path.exists(path):
        raise Exception(
            f"No liberty data pack for library={library} corner={corner} "
            f"(expected {path}). Only {DEFAULT_LIBRARY}/{DEFAULT_CORNER} ships today."
        )
    data = _json.load(open(path))
    models = {name: CellModel(name, c) for name, c in data["cells"].items()}
    _liberty_cache[key] = models
    return models


# Unit every area number in this file/its caches is expressed in. Not yet a
# knob -- see docs/DEVICE_MODELS_DESIGN.md's area section for why an FPGA
# regime is deliberately not built here, and GET_AREA_CACHE_DIR/leaf cache
# files in SYN.py for where this string travels alongside the number.
AREA_UNIT = "um2"

_cell_area_cache = {}  # (library, corner) -> {cell_name: area_um2}


def LOAD_CELL_AREAS(library=DEFAULT_LIBRARY, corner=DEFAULT_CORNER):
    """Returns {cell_name: area} parsed directly from the raw vendored
    liberty file's per-cell `area:` attribute. Unlike delay, area is an
    unconditional per-cell constant (no NLDM table lookup), so this reads the
    same raw .lib synthesis already maps against rather than the condensed
    JSON pack.

    Deliberately NOT folded into that condensed pack
    (src/liberty_data/<lib>__<corner>.json): three committed QoR evidence
    matrices pin that pack's sha256 as provenance, and area is not on
    delay's hot per-arc lookup path -- adding a field to it would be exactly
    the kind of change that should bump a cache-identity version for no
    reason area actually needs. See src/liberty_data/README.
    """
    key = (library, corner)
    if key in _cell_area_cache:
        return _cell_area_cache[key]
    path = os.path.join(_LIBERTY_DATA_DIR, f"{library}__{corner}.lib")
    if not os.path.exists(path):
        raise Exception(
            f"No raw liberty file for library={library} corner={corner} "
            f"(expected {path}). Only {DEFAULT_LIBRARY}/{DEFAULT_CORNER} ships today."
        )
    text = open(path).read()
    areas = {}
    starts = [
        (m.start(), m.group(1).strip('"'))
        for m in re.finditer(r'^\s*cell \((\S+?)\)\s*\{', text, re.M)
    ]
    for i, (start, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        m = re.search(r'^\s*area\s*:\s*([\d.]+)\s*;', text[start:end], re.M)
        if m:
            areas[name] = float(m.group(1))
    _cell_area_cache[key] = areas
    return areas


# ═══════════════════════════════════════════════════════════════════════════
# Section (b): netlist graph + rise/fall-aware static timing analysis.
#
# Operates on a yosys `write_json` netlist that has already been mapped to
# real liberty cells (dfflibmap + abc -liberty) -- this section does no
# synthesis itself, see section (c) for the yosys recipe that produces its
# input. Three fixes vs. the parked prior-session prototype
# (scratchpad/latchup_divider/local_liberty_sta.py), all measured causes of
# that prototype's pessimism on adder carry chains:
#
#  1. Rise and fall are propagated as SEPARATE arrival times per net, using
#     each arc's `timing_sense` to pick which input polarity feeds which
#     output polarity (positive_unate: rise<-rise, fall<-fall; negative_unate:
#     rise<-fall, fall<-rise). The old code took worst-of-rise/fall at every
#     hop, which double-counts on inverting chains -- real signal transitions
#     physically alternate fast/slow edges, and real STA never charges the
#     worst edge twice in a row. (non_unate arcs -- in practice only
#     sequential clk->Q here -- keep the conservative "either polarity might
#     produce either output edge" treatment, since that's what non-unate
#     actually means and no functional/value simulation is done to resolve
#     it.)
#  2. Register clk->Q is a real modeled arc (idealized clock: arrival 0,
#     DEFAULT_TRANSITION_NS slew), not an assumed-zero seed. dfxtp_1's own
#     clk->Q is 0.678 ns at light load and 2.627 ns at fanout 64 in this
#     library, and latchup's own timing.log always starts a path with
#     exactly that arc.
#  3. Register data-pin endpoints add a real setup_rising/setup_falling
#     requirement (looked up the same way as any other 2D table) instead of
#     stopping at the combinational arrival alone.
#
# Sequential-cell classification comes from the liberty pack's own
# `is_sequential` flag (any cell with an `ff` or `latch` group), not a
# hardcoded name-substring list -- this is what makes "all 57 cells, not just
# the ones this one divider happens to use" (user direction) actually pay off
# structurally: every DFF/latch/scan variant in the corner is handled
# uniformly, including ones no test design here exercises.
# ═══════════════════════════════════════════════════════════════════════════

from collections import deque as _deque


class _ArrivalState:
    """One rise/fall arrival with enough provenance to explain the winner.

    ``prev`` is a back-pointer rather than a copied path list. Keeping this
    representation O(number of nets) matters for full-divider netlists while
    still allowing the one critical path to be reconstructed after timing.
    """

    __slots__ = (
        "time_ns",
        "transition_ns",
        "root_inst",
        "launch_clock_to_q_ns",
        "combinational_delay_ns",
        "prev",
        "arc",
        "start_port",
    )

    def __init__(
        self,
        time_ns,
        transition_ns,
        root_inst,
        launch_clock_to_q_ns=0.0,
        combinational_delay_ns=0.0,
        prev=None,
        arc=None,
        start_port=None,
    ):
        self.time_ns = time_ns
        self.transition_ns = transition_ns
        self.root_inst = root_inst
        self.launch_clock_to_q_ns = launch_clock_to_q_ns
        self.combinational_delay_ns = combinational_delay_ns
        self.prev = prev
        self.arc = arc
        # On a primary input's own arrival only: that input port's bit, as
        # `name` or `name[i]` (see run_sta's start_port_name)
        self.start_port = start_port


def _arc_diagnostic(
    kind,
    inst,
    cell_type,
    in_pin,
    out_pin,
    in_polarity,
    out_polarity,
    delay_ns,
    input_transition_ns,
    output_transition_ns,
    load_cap_pf,
    max_capacitance_pf,
    fanout,
):
    return {
        "kind": kind,
        "instance": inst,
        "cell_type": cell_type,
        "input_pin": in_pin,
        "output_pin": out_pin,
        "input_polarity": in_polarity,
        "output_polarity": out_polarity,
        "delay_ns": delay_ns,
        "input_transition_ns": input_transition_ns,
        "output_transition_ns": output_transition_ns,
        "load_capacitance_pf": load_cap_pf,
        "max_capacitance_pf": max_capacitance_pf,
        "fanout": fanout,
        "violates_max_capacitance": (
            max_capacitance_pf is not None and load_cap_pf > max_capacitance_pf
        ),
    }


def _reconstruct_critical_path(state):
    arcs = []
    while state is not None:
        if state.arc is not None:
            arcs.append(state.arc)
        state = state.prev
    arcs.reverse()
    return arcs


def _strip_bs(name):
    return name.lstrip("\\") if isinstance(name, str) else name


def _load_netlist_json(json_path, top=None):
    d = _json.load(open(json_path))
    if top is None:
        top = next(iter(d["modules"]))
    mod = d["modules"][top]
    cells = {_strip_bs(k): v for k, v in mod.get("cells", {}).items()}
    ports = {_strip_bs(k): v for k, v in mod.get("ports", {}).items()}
    return cells, ports


def _build_graph(cells, models):
    """bit -> (inst,pin) driver; bit -> [(inst,pin),...] non-clock sinks;
    bit -> [(inst,pin),...] clock-pin sinks (excluded from graph edges and
    from load capacitance -- a global clock net's fanout is a clock-tree
    property with its own dedicated buffering in real synthesis, not a
    data-path load; see rung 2's identical fix for the same bug in a purely
    structural fanout count last session); bit -> summed real load pF.
    """
    driver_of = {}
    sinks_of = {}
    clk_sinks_of = {}
    load_cap = {}
    n_unmapped = 0
    for inst, c in cells.items():
        ctype = c.get("type", "")
        model = models.get(ctype)
        conns = c.get("connections", {})
        if model is None:
            n_unmapped += 1
            continue
        for pin, bits in conns.items():
            is_out = pin in model.output_pins
            is_clk = model.is_clock_pin(pin)
            for b in bits:
                if not isinstance(b, int):
                    continue
                if is_out:
                    driver_of[b] = (inst, pin)
                elif is_clk:
                    clk_sinks_of.setdefault(b, []).append((inst, pin))
                else:
                    sinks_of.setdefault(b, []).append((inst, pin))
                    load_cap[b] = load_cap.get(b, 0.0) + model.input_pin_cap(pin)
    return driver_of, sinks_of, clk_sinks_of, load_cap, n_unmapped


def _build_cell_graph(cells, models, driver_of):
    """Cell-instance dependency DAG for the COMBINATIONAL portion only:
    sequential cells' inputs are endpoints (never walked through) and their
    outputs are sources (seeded directly, never a predecessor to walk into).
    """
    preds = {inst: set() for inst in cells}
    succs = {inst: set() for inst in cells}
    for inst, c in cells.items():
        model = models.get(c.get("type", ""))
        if model is None or model.is_sequential:
            continue
        conns = c.get("connections", {})
        for pin, bits in conns.items():
            if pin in model.output_pins:
                continue
            for b in bits:
                if not isinstance(b, int):
                    continue
                d = driver_of.get(b)
                if d is None:
                    continue
                drv_inst, _ = d
                drv_model = models.get(cells[drv_inst].get("type", ""))
                if drv_model is not None and drv_model.is_sequential:
                    continue
                if drv_inst != inst:
                    preds[inst].add(drv_inst)
                    succs[drv_inst].add(inst)
    return preds, succs


def _source_polarities(sense, out_pol):
    """Which input polarity/polarities can produce this output polarity."""
    if sense == "positive_unate":
        return (out_pol,)
    if sense == "negative_unate":
        return ("fall" if out_pol == "rise" else "rise",)
    return ("rise", "fall")  # non_unate / unspecified -- conservative


def run_sta(
    json_path,
    top=None,
    library=DEFAULT_LIBRARY,
    corner=DEFAULT_CORNER,
    default_trans=DEFAULT_TRANSITION_NS,
):
    """Real topological STA over a liberty-mapped yosys JSON netlist.

    In addition to the historical worst period and endpoint names, the result
    separates launch clock-to-Q, combinational, and setup delay and includes
    a structured cell-arc trace for the winning path. These are diagnostics;
    their sum is the same period used by the sweep.
    """
    models = LOAD_LIBERTY(library, corner)
    cells, ports = _load_netlist_json(json_path, top)
    driver_of, sinks_of, clk_sinks_of, load_cap, n_unmapped = _build_graph(
        cells, models
    )
    preds, succs = _build_cell_graph(cells, models, driver_of)

    indeg = {inst: len(preds[inst]) for inst in cells}
    order = []
    dq = _deque(inst for inst in cells if indeg[inst] == 0)
    while dq:
        inst = dq.popleft()
        order.append(inst)
        for successor in succs[inst]:
            indeg[successor] -= 1
            if indeg[successor] == 0:
                dq.append(successor)
    incomplete_topo = len(order) != len(cells)

    # root_inst is the originating register instance (or None for a primary
    # input). Back-pointers provide path provenance without copying whole
    # lists at each propagated net.
    arrival = {}
    all_bits = set(driver_of) | set(sinks_of) | set(clk_sinks_of)
    input_port_bit = {}
    for name, port in ports.items():
        bits = port.get("bits", ())
        all_bits.update(bit for bit in bits if isinstance(bit, int))
        if port.get("direction") == "input":
            for i, bit in enumerate(bits):
                if isinstance(bit, int):
                    input_port_bit[bit] = name if len(bits) == 1 else f"{name}[{i}]"
    for bit in all_bits:
        if bit not in driver_of:
            port_bit = input_port_bit.get(bit)
            arrival[bit] = {
                "rise": _ArrivalState(0.0, default_trans, None, start_port=port_bit),
                "fall": _ArrivalState(0.0, default_trans, None, start_port=port_bit),
            }

    n_violations = 0

    # Seed sequential-cell outputs via their ideal-clock clk->Q arc.
    for inst, cell in cells.items():
        model = models.get(cell.get("type", ""))
        if model is None or not model.is_sequential:
            continue
        conns = cell.get("connections", {})
        clk_pin = model.clock_pin()
        for out_pin in model.output_pins:
            bits = conns.get(out_pin, [])
            if not bits or not isinstance(bits[0], int):
                continue
            out_bit = bits[0]
            if clk_pin is None:
                arrival[out_bit] = {
                    "rise": _ArrivalState(0.0, default_trans, inst),
                    "fall": _ArrivalState(0.0, default_trans, inst),
                }
                continue
            load = load_cap.get(out_bit, 0.0)
            max_cap = model.output_pins.get(out_pin, {}).get("max_capacitance")
            fanout = len(sinks_of.get(out_bit, ()))
            result = {}
            for table_kind, polarity in (
                ("cell_rise", "rise"),
                ("cell_fall", "fall"),
            ):
                lookup = model.table_lookup(
                    out_pin, clk_pin, table_kind, default_trans, load
                )
                if lookup is None:
                    result[polarity] = _ArrivalState(0.0, default_trans, inst)
                    continue
                delay, transition, violates = lookup
                if violates:
                    n_violations += 1
                arc = _arc_diagnostic(
                    "clock_to_q",
                    inst,
                    cell.get("type", ""),
                    clk_pin,
                    out_pin,
                    None,
                    polarity,
                    delay,
                    default_trans,
                    transition,
                    load,
                    max_cap,
                    fanout,
                )
                result[polarity] = _ArrivalState(
                    delay,
                    transition,
                    inst,
                    launch_clock_to_q_ns=delay,
                    arc=arc,
                )
            arrival[out_bit] = result

    # Propagate through combinational cells in topological order.
    for inst in order:
        cell = cells[inst]
        model = models.get(cell.get("type", ""))
        if model is None or model.is_sequential:
            continue
        conns = cell.get("connections", {})
        for out_pin in model.output_pins:
            out_bits = conns.get(out_pin, [])
            if not out_bits or not isinstance(out_bits[0], int):
                continue
            out_bit = out_bits[0]
            load = load_cap.get(out_bit, 0.0)
            max_cap = model.output_pins.get(out_pin, {}).get("max_capacitance")
            fanout = len(sinks_of.get(out_bit, ()))
            best = {"rise": None, "fall": None}
            for in_pin in model.input_pins:
                in_bits = conns.get(in_pin, [])
                if not in_bits or not isinstance(in_bits[0], int):
                    continue
                in_state = arrival.get(in_bits[0])
                if in_state is None:
                    continue
                sense = model.timing_sense(out_pin, in_pin)
                for table_kind, out_polarity in (
                    ("cell_rise", "rise"),
                    ("cell_fall", "fall"),
                ):
                    for in_polarity in _source_polarities(sense, out_polarity):
                        source = in_state.get(in_polarity)
                        if source is None:
                            continue
                        lookup = model.table_lookup(
                            out_pin,
                            in_pin,
                            table_kind,
                            source.transition_ns,
                            load,
                        )
                        if lookup is None:
                            continue
                        delay, out_transition, violates = lookup
                        candidate = source.time_ns + delay
                        if (
                            best[out_polarity] is None
                            or candidate > best[out_polarity].time_ns
                        ):
                            arc = _arc_diagnostic(
                                "combinational",
                                inst,
                                cell.get("type", ""),
                                in_pin,
                                out_pin,
                                in_polarity,
                                out_polarity,
                                delay,
                                source.transition_ns,
                                out_transition,
                                load,
                                max_cap,
                                fanout,
                            )
                            best[out_polarity] = _ArrivalState(
                                candidate,
                                out_transition,
                                source.root_inst,
                                launch_clock_to_q_ns=(
                                    source.launch_clock_to_q_ns
                                ),
                                combinational_delay_ns=(
                                    source.combinational_delay_ns + delay
                                ),
                                prev=source,
                                arc=arc,
                            )
                            if violates:
                                n_violations += 1
            if best["rise"] is None and best["fall"] is None:
                continue
            if best["rise"] is None:
                best["rise"] = best["fall"]
            if best["fall"] is None:
                best["fall"] = best["rise"]
            arrival[out_bit] = best

    # Endpoints: sequential-cell non-clock inputs and true primary outputs.
    worst_period = 0.0
    start_reg_name = None
    end_reg_name = None
    worst_state = None
    worst_setup = 0.0
    critical_path_polarity = None
    critical_endpoint_kind = None
    critical_endpoint_pin = None
    critical_output_port = None

    for inst, cell in cells.items():
        model = models.get(cell.get("type", ""))
        if model is None or not model.is_sequential:
            continue
        conns = cell.get("connections", {})
        clk_pin = model.clock_pin()
        for in_pin in model.input_pins:
            if in_pin == clk_pin:
                continue
            bits = conns.get(in_pin, [])
            if not bits or not isinstance(bits[0], int):
                continue
            state = arrival.get(bits[0])
            if state is None:
                continue
            if state["rise"].time_ns >= state["fall"].time_ns:
                endpoint_state = state["rise"]
                endpoint_polarity = "rise"
            else:
                endpoint_state = state["fall"]
                endpoint_polarity = "fall"
            setup = (
                model.setup_requirement(
                    in_pin,
                    clk_pin,
                    endpoint_state.transition_ns,
                    default_trans,
                )
                if clk_pin
                else 0.0
            )
            total = endpoint_state.time_ns + setup
            if total > worst_period:
                worst_period = total
                start_reg_name = endpoint_state.root_inst
                end_reg_name = inst
                worst_state = endpoint_state
                worst_setup = setup
                critical_path_polarity = endpoint_polarity
                critical_endpoint_kind = "register"
                critical_endpoint_pin = in_pin
                critical_output_port = None

    for port_name, port in ports.items():
        if port.get("direction") != "output":
            continue
        for bit in port.get("bits", []):
            if not isinstance(bit, int):
                continue
            state = arrival.get(bit)
            if state is None:
                continue
            if state["rise"].time_ns >= state["fall"].time_ns:
                endpoint_state = state["rise"]
                endpoint_polarity = "rise"
            else:
                endpoint_state = state["fall"]
                endpoint_polarity = "fall"
            if endpoint_state.time_ns > worst_period:
                worst_period = endpoint_state.time_ns
                start_reg_name = endpoint_state.root_inst
                end_reg_name = None
                worst_state = endpoint_state
                worst_setup = 0.0
                critical_path_polarity = endpoint_polarity
                critical_endpoint_kind = "primary_output"
                critical_endpoint_pin = None
                critical_output_port = port_name

    critical_path = _reconstruct_critical_path(worst_state)
    critical_path_cap_violations = sum(
        1 for arc in critical_path if arc["violates_max_capacitance"]
    )
    # A path from a top-level input has no start register: name the input
    # port instead, as other tools name it in their start point (a reset
    # pin's fanout, say: SWEEP.RESET_DISTRIBUTION_PATH)
    start_port_name = None
    root = worst_state
    while root is not None and root.prev is not None:
        root = root.prev
    if root is not None and root.root_inst is None:
        start_port_name = root.start_port

    return {
        "worst_period_ns": worst_period,
        "start_reg_name": start_reg_name,
        "start_port_name": start_port_name,
        "end_reg_name": end_reg_name,
        "launch_clock_to_q_ns": (
            worst_state.launch_clock_to_q_ns if worst_state is not None else 0.0
        ),
        "combinational_delay_ns": (
            worst_state.combinational_delay_ns if worst_state is not None else 0.0
        ),
        "setup_ns": worst_setup,
        "critical_path_polarity": critical_path_polarity,
        "critical_endpoint_kind": critical_endpoint_kind,
        "critical_endpoint_pin": critical_endpoint_pin,
        "critical_output_port": critical_output_port,
        "critical_path": critical_path,
        "critical_path_arc_count": len(critical_path),
        "critical_path_max_capacitance_violations": (
            critical_path_cap_violations
        ),
        "n_cells": len(cells),
        "n_unmapped_cells": n_unmapped,
        "incomplete_topo": incomplete_topo,
        "n_max_capacitance_violations": n_violations,
    }


def MEASURE_NETLIST_AREA(json_path, top=None, library=DEFAULT_LIBRARY, corner=DEFAULT_CORNER):
    """Exact area of a liberty-mapped yosys write_json netlist: sum each
    instance's real per-cell area, split into sequential (is_sequential
    cells, e.g. dfxtp_1) and combinational. No STA, no graph walk -- unlike
    delay, area does not propagate through paths, so this is just a
    histogram times a per-cell-type constant. Ground truth against
    latchup.app: this exact computation reproduced their reported area to
    0.00% error on 4 hash-verified designs (see docs/DEVICE_MODELS_DESIGN.md).
    """
    cells, _ports = _load_netlist_json(json_path, top)
    areas = LOAD_CELL_AREAS(library, corner)
    models = LOAD_LIBERTY(library, corner)
    histogram = {}
    combinational_area = 0.0
    sequential_area = 0.0
    n_sequential_cells = 0
    n_unpriced_cells = 0
    for c in cells.values():
        ctype = c.get("type", "")
        histogram[ctype] = histogram.get(ctype, 0) + 1
        area = areas.get(ctype)
        if area is None:
            n_unpriced_cells += 1
            continue
        model = models.get(ctype)
        if model is not None and model.is_sequential:
            sequential_area += area
            n_sequential_cells += 1
        else:
            combinational_area += area
    return {
        "total_cell_area": combinational_area + sequential_area,
        "combinational_cell_area": combinational_area,
        "sequential_cell_area": sequential_area,
        "n_sequential_cells": n_sequential_cells,
        "n_unpriced_cells": n_unpriced_cells,
        "area_unit": AREA_UNIT,
        "cell_area_histogram": histogram,
    }


# ═══════════════════════════════════════════════════════════════════════════
# Section (c): the SYN_TOOL surface SYN.py actually calls.
#
# Modelled directly on src/PYRTL.py, the smallest working example of the
# contract SYN.py requires (see docs/DEVICE_MODELS_DESIGN.md for the full
# interface list). Selected via PART("sky130...") or --syn_tool device_models (see
# SYN.PART_SET_TOOL / src/pipelinec) -- never the part-less default, so every
# existing PyRTL-estimated design is completely unaffected by this section
# existing at all.
#
# Deliberately imports SYN/VHDL/OPEN_TOOLS/C_TO_LOGIC *inside* these
# functions rather than at module top, unlike PYRTL.py -- so that sections
# (a) and (b) above stay importable with zero PipelineC dependency (stdlib
# only), which is what let V6 validate them directly against latchup's own
# exported netlists before any of this section existed.
#
# Unlike PyRTL's per-leaf-isolated `SYN_AND_REPORT_TIMING`, whole-design
# `SYN_AND_REPORT_TIMING_MULTIMAIN` here maps and STAs the ENTIRE design at
# once -- that's what lets cross-instance net sharing (the documented cliff
# mechanism) show up at all, since it can only exist in a netlist where more
# than one leaf's logic is visible simultaneously.
# ═══════════════════════════════════════════════════════════════════════════

# Which liberty library/corner every synth + STA call in this process uses.
# Settable like PYRTL.TECH_IN_NM/FF_OVERHEAD; joins the cache/delay key
# (SYN.GET_PATH_DELAY_CACHE_DIR) so a change here can never silently reuse a
# stale leaf delay measured under a different corner.
SELECTED_LIBRARY = DEFAULT_LIBRARY
SELECTED_CORNER = DEFAULT_CORNER

# Part used when this tool is selected without a part (--syn_tool/SYN_TOOL()
# with no --part/PART()). See SYN.RESOLVE_PART_AND_TOOL. Safe to be a real
# string (unlike PYRTL.DEFAULT_PART): the part is only ever a selector that
# routes here, and GET_PATH_DELAY_CACHE_DIR deliberately never appends it for
# DEVICE_MODELS -- the library/corner above already key the cache.
DEFAULT_PART = "sky130"

# Bump whenever run_sta()'s algorithm or the production synth recipe
# (including the abc flags, GET_ABC_EXTRA_ARGS below) changes in a way that
# could change a cached leaf delay. Alternate experimental recipes also carry
# their own versioned suffix. Both identities join SYN.GET_PATH_DELAY_CACHE_DIR
# alongside the library/corner, so no recipe can silently replay another
# recipe's delay.
#
# One version per abc script, picked by GET_MODEL_VERSION(): the committed
# cache/delay holds the `abc -fast` one; a Yosys without `-fast` (0.72+) gets
# the next version, whose cache starts empty and fills on the user's machine.
FAST_ABC_MODEL_VERSION = 4
PLAIN_ABC_MODEL_VERSION = 5

# Separate from the model version on purpose: leaf AREA depends only on which
# cells the synthesis recipe maps to (MEASURE_NETLIST_AREA is a flat sum,
# not a graph algorithm), not on run_sta()'s own STA physics. A future
# STA-only model version bump must not discard an otherwise-still-valid
# committed cache/area, and vice versa -- see SYN.GET_AREA_CACHE_DIR, which
# joins GET_AREA_MODEL_VERSION() alongside library/corner/recipe the same way
# GET_PATH_DELAY_CACHE_DIR joins GET_MODEL_VERSION(). The abc script decides
# which cells get mapped, so the plain-abc script has its own area version.
#
# 1 -> 2: v1 cached total_cell_area, which includes the dont_touch STA
# harness registers VHDL.WRITE_LOGIC_TOP wraps every isolated leaf in to give
# it a register-to-register path. That harness was 60-91% of a v1 leaf's
# cached area on narrow operators (confirmed against LOAD_CELL_AREAS: the
# residual after subtracting 48.84*port_bits lands exactly on the leaf's real
# library cell, e.g. BIN_OP_AND_uint16_t_uint16_t's 2563.1232 == 218.8032
# (16-bit and2_1) + 2344.32 (48 harness flip-flops: 2 x 16-bit inputs + one
# 16-bit output)). v2 caches
# combinational_cell_area instead, which MEASURE_NETLIST_AREA already
# reports split out by each cell's own is_sequential flag -- no new
# measurement. See SYN.ADD_PATH_DELAY_TO_LOOKUP's WRITE_CACHED_LEAF_AREA call.
FAST_ABC_AREA_MODEL_VERSION = 2
PLAIN_ABC_AREA_MODEL_VERSION = 3

# The one cell dfflibmap actually maps every D flip-flop to for this
# library/corner+recipe. Confirmed, not assumed: it is what every one of
# latchup.app's own mapped netlists uses for 100% of their sequential cells
# (docs/DEVICE_MODELS_DESIGN.md's area calibration table). Used only by
# SYN.ESTIMATE_DESIGN_AREA's cheap whole-hierarchy estimate (FF count times
# one cell's area) -- MEASURE_NETLIST_AREA above never assumes this; it sums
# real area off each cell's own is_sequential flag regardless of name, so it
# stays correct even if a future recipe or yosys version picks a different
# FF cell.
SEQUENTIAL_CELL_NAME = "sky130_fd_sc_hvl__dfxtp_1"


def GET_SEQUENTIAL_CELL_AREA(library=None, corner=None):
    """(area, unit) of SEQUENTIAL_CELL_NAME for (library, corner)."""
    library = library or SELECTED_LIBRARY
    corner = corner or SELECTED_CORNER
    areas = LOAD_CELL_AREAS(library, corner)
    return areas[SEQUENTIAL_CELL_NAME], AREA_UNIT


# The `abc -fast` flag selects the classic `map {D}` technology mapper instead
# of the modern `&nf {D}` default; it matches latchup's Yosys 0.48-0.55 netlists
# far better (docs/DEVICE_MODELS_DESIGN.md, "The -fast finding"). Yosys 0.72+
# removed the flag, so it is used only when the Yosys in use still lists it:
# probed once per process, and the model versions above follow the answer.
# PYPELINEC_INTERNAL_ABC_FAST=0 or 1 overrides the probe (to test the other
# script); it is not a user setting.
_ABC_FAST_ENV = "PYPELINEC_INTERNAL_ABC_FAST"

# None until ABC_SUPPORTS_FAST() has probed Yosys (cached for the process).
_ABC_SUPPORTS_FAST = None


def _abc_help_lists_fast(help_text):
    """True if `yosys -p "help abc"` output lists the -fast option."""
    return re.search(r"^\s+-fast\b", help_text, re.MULTILINE) is not None


def ABC_SUPPORTS_FAST():
    """True if `abc -fast` is available (also when Yosys can't be probed, so
    machines without Yosys keep the committed-cache identity)."""
    global _ABC_SUPPORTS_FAST
    if _ABC_SUPPORTS_FAST is None:
        forced = os.environ.get(_ABC_FAST_ENV)
        if forced in ("0", "1"):
            _ABC_SUPPORTS_FAST = forced == "1"
        else:
            _ABC_SUPPORTS_FAST = _probe_abc_supports_fast()
    return _ABC_SUPPORTS_FAST


def _probe_abc_supports_fast():
    import subprocess

    import OPEN_TOOLS

    if OPEN_TOOLS.YOSYS_BIN_PATH is None:
        return True
    try:
        result = subprocess.run(
            [os.path.join(OPEN_TOOLS.YOSYS_BIN_PATH, "yosys"), "-p", "help abc"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    if "abc" not in result.stdout:
        return True
    return _abc_help_lists_fast(result.stdout)


def GET_ABC_EXTRA_ARGS():
    """Extra flags for yosys' `abc` pass (see _run_synth_and_sta)."""
    return "-fast" if ABC_SUPPORTS_FAST() else ""


def GET_MODEL_VERSION():
    """Delay model version for the abc script in use (see above)."""
    return FAST_ABC_MODEL_VERSION if ABC_SUPPORTS_FAST() else PLAIN_ABC_MODEL_VERSION


def GET_AREA_MODEL_VERSION():
    """Area model version for the abc script in use."""
    if ABC_SUPPORTS_FAST():
        return FAST_ABC_AREA_MODEL_VERSION
    return PLAIN_ABC_AREA_MODEL_VERSION


# Fixed, internal-only recipe matrix used by the opt-in QoR benchmark. The
# environment selector intentionally accepts names from this closed set: it
# is not a public arbitrary-yosys-flags interface.
#
# ``early_flatten_noabc`` is the production recipe. It was selected by
# reproducing latchup.app's own post-early-flatten mapped netlists: on three
# of four hash-verified designs it lands on their cell histogram EXACTLY
# (all 19 cell types, 13,873/13,873 at 33 stages), and it predicts their
# reported period with MAE 5.42%/worst 6.52% where the previously-default
# ``early_flatten_opt`` scored 11.12%/21.29%. See
# docs/DEVICE_MODELS_DESIGN.md. The historical pre-flatten recipe remains
# available as the ``current`` control ID.
_SYNTHESIS_RECIPE_ENV = "PYPELINEC_INTERNAL_SKY130_RECIPE"
_DEFAULT_SYNTHESIS_RECIPE = "early_flatten_noabc"
_SELECTED_SYNTHESIS_RECIPE = os.environ.get(
    _SYNTHESIS_RECIPE_ENV, _DEFAULT_SYNTHESIS_RECIPE
)
_SYNTHESIS_RECIPE_CACHE_TAGS = {
    "current": "current_v1",
    "synth_flatten": "synth_flatten_v1",
    "synth_flatten_noabc": "synth_flatten_noabc_v1",
    "early_flatten_opt": "early_flatten_opt_v1",
    "early_flatten_noabc": "early_flatten_noabc_v1",
}


def _get_synthesis_recipe_name(recipe_name=None):
    name = (
        _SELECTED_SYNTHESIS_RECIPE
        if recipe_name is None
        else recipe_name
    )
    if name not in _SYNTHESIS_RECIPE_CACHE_TAGS:
        choices = ", ".join(sorted(_SYNTHESIS_RECIPE_CACHE_TAGS))
        raise ValueError(
            f"Unknown internal sky130 synthesis recipe {name!r}; "
            f"expected one of: {choices}"
        )
    return name


def GET_SYNTHESIS_RECIPE_CACHE_SUFFIX(recipe_name=None):
    """Stable cache/artifact suffix for a non-production experiment.

    The production recipe deliberately returns an empty recipe suffix. The
    model version bump on promotion invalidates older machine-local caches.
    Every alternate recipe gets a distinct versioned suffix, preventing
    leaf-delay, min-period, log, and mapped-netlist replay across recipes.
    """

    name = _get_synthesis_recipe_name(recipe_name)
    if name == _DEFAULT_SYNTHESIS_RECIPE:
        return ""
    return "__recipe_" + _SYNTHESIS_RECIPE_CACHE_TAGS[name]


def GET_MODEL_CACHE_IDENTITY(
    library=None, corner=None, recipe_name=None
):
    """Machine-readable identity shared by caches and benchmark manifests."""

    library = library or SELECTED_LIBRARY
    corner = corner or SELECTED_CORNER
    return (
        f"device_models_{library}_{corner}_v{GET_MODEL_VERSION()}"
        + GET_SYNTHESIS_RECIPE_CACHE_SUFFIX(recipe_name)
    )


def GET_MODEL_ARTIFACT_SUFFIX(recipe_name=None):
    """Filename-safe identity for synthesis outputs and timing reports.

    Recipe-only filenames allowed a later model version to replay an old
    mapped netlist or text timing log in a reused output directory.  Keep the
    public/cache identity as the single source of truth and put all of it in
    every generated artifact name.
    """

    return "__model_" + GET_MODEL_CACHE_IDENTITY(recipe_name=recipe_name)


def _get_synthesis_recipe_commands(top_entity_name, lib_path, recipe_name=None):
    name = _get_synthesis_recipe_name(recipe_name)
    extra_args = GET_ABC_EXTRA_ARGS()
    abc_args = f" {extra_args}" if extra_args else ""
    liberty_map = (
        f"dfflibmap -liberty {lib_path}; "
        f"abc -liberty {lib_path}{abc_args}; "
    )
    if name == "current":
        return f"synth -top {top_entity_name}; " + liberty_map + "flatten; "
    if name == "synth_flatten":
        return (
            f"synth -top {top_entity_name} -flatten; "
            + liberty_map
            + "flatten; "
        )
    if name == "synth_flatten_noabc":
        return (
            f"synth -top {top_entity_name} -flatten -noabc; "
            "opt -full; "
            + liberty_map
            + "flatten; "
        )
    if name == "early_flatten_opt":
        return (
            f"synth -top {top_entity_name}; "
            "flatten; opt -full; "
            + liberty_map
            + "flatten; "
        )
    if name == "early_flatten_noabc":
        # Production. Same shape as early_flatten_opt, but `-noabc` skips
        # synth's own internal gate-level abc pass so the single
        # `abc -liberty` below is the only structural mapping step, working
        # on the flattened+optimised design. That is what reproduces
        # latchup's real netlists (see _SYNTHESIS_RECIPE_CACHE_TAGS above).
        return (
            f"synth -top {top_entity_name} -noabc; "
            "flatten; opt -full; "
            + liberty_map
            + "flatten; "
        )
    raise AssertionError(name)  # guarded by _get_synthesis_recipe_name


# Per-path-component limit (ext4 and most Linux filesystems).
_MAX_FILENAME_BYTES = 255
_ARTIFACT_EXTS = ("_liberty.json", "_synth.log", "_syn.sh", "_syn.ys")
# _run_synth_and_sta's temp netlist tail: ".tmp.<pid>.<time_ns>" (pid_max is
# at most 4194304, time_ns is 19 digits until 2286; one spare digit).
_TMP_TAIL_RESERVE = len(".tmp.") + 7 + 1 + 20


def _artifact_file_stem(top_entity_name, recipe_name=None):
    """Filename stem (no directory) shared by every synthesis artifact.

    Generated factory entity names (soft_cmp prefix-tree leaves,
    make_stream_auto_pipeline FIRs, soft_div, ...) are ~200 bytes on their
    own; with the model suffix, an extension and the temp tail they exceeded
    the 255-byte filename limit ("File name too long"). An over-budget name is
    collapsed to a readable prefix plus a hash of the FULL name, so the stem
    stays a pure function of the entity name and model identity. Names that
    fit keep their exact historical filenames. Only the filename changes:
    yosys/GHDL and the synthesis input identity still use the real
    top_entity_name.
    """
    import pypeline

    suffix = GET_MODEL_ARTIFACT_SUFFIX(recipe_name)
    budget = (
        _MAX_FILENAME_BYTES
        - len(suffix)
        - max(len(ext) for ext in _ARTIFACT_EXTS)
        - _TMP_TAIL_RESERVE
    )
    return pypeline.collapse_overflow_name(top_entity_name, "top", budget) + suffix


def _get_synthesis_recipe_artifact_paths(
    top_entity_name, work_dir, recipe_name=None
):
    """Return stable paths used by the frozen-VHDL benchmark runner.

    Basenames are bounded by _artifact_file_stem so even the longest one plus
    the temp-netlist tail fits in _MAX_FILENAME_BYTES.
    """

    work_dir = os.path.abspath(work_dir)
    stem = os.path.join(work_dir, _artifact_file_stem(top_entity_name, recipe_name))
    return {
        "mapped_json": stem + "_liberty.json",
        "synthesis_log": stem + "_synth.log",
        "synthesis_script": stem + "_syn.sh",
        "synthesis_yosys_script": stem + "_syn.ys",
    }


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _vhdl_input_record(vhdl_files_texts, work_dir, path_root=None):
    """Hash the exact ordered VHDL bytes consumed by the GHDL frontend.

    Files under path_root (the build's output directory) are recorded by
    their path relative to it, so a copy of a warm output directory keeps
    matching its cached reports. Other files keep their absolute path.
    """

    records = []
    aggregate = hashlib.sha256()
    root = os.path.abspath(path_root) if path_root is not None else None
    for token in shlex.split(vhdl_files_texts):
        path = token if os.path.isabs(token) else os.path.join(work_dir, token)
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"missing synthesis VHDL input: {path}")
        size = os.path.getsize(path)
        sha256 = _sha256_file(path)
        recorded_path = path
        if root is not None and os.path.commonpath([root, path]) == root:
            recorded_path = os.path.relpath(path, root)
        records.append({"path": recorded_path, "bytes": size, "sha256": sha256})
        # Length-prefix each digest so ordering and duplicate files are part
        # of the identity without depending on their machine-local roots.
        aggregate.update(size.to_bytes(8, "big"))
        aggregate.update(bytes.fromhex(sha256))
    if not records:
        raise ValueError("synthesis requires at least one VHDL input")
    return {
        "ordered_file_count": len(records),
        "ordered_aggregate_sha256": aggregate.hexdigest(),
        "files": records,
    }


def _synthesis_input_identity(
    vhdl_files_texts,
    top_entity_name,
    work_dir,
    lib_path,
    yosys_path,
    recipe_name=None,
    path_root=None,
):
    """Return exact source/model/tool provenance for cache validation.

    path_root: see _vhdl_input_record.
    """

    recipe_name = _get_synthesis_recipe_name(recipe_name)
    condensed_path = os.path.join(
        _LIBERTY_DATA_DIR,
        f"{SELECTED_LIBRARY}__{SELECTED_CORNER}.json",
    )
    if not os.path.isfile(condensed_path):
        raise FileNotFoundError(f"missing condensed STA liberty data: {condensed_path}")
    record = {
        "top_entity": top_entity_name,
        "model_cache_identity": GET_MODEL_CACHE_IDENTITY(recipe_name=recipe_name),
        "synthesis_recipe": recipe_name,
        "recipe_commands_sha256": hashlib.sha256(
            _get_synthesis_recipe_commands(top_entity_name, lib_path, recipe_name).encode()
        ).hexdigest(),
        "vhdl": _vhdl_input_record(vhdl_files_texts, work_dir, path_root),
        "mapping_liberty": {
            "path": os.path.abspath(lib_path),
            "bytes": os.path.getsize(lib_path),
            "sha256": _sha256_file(lib_path),
        },
        "sta_condensed_json": {
            "path": os.path.abspath(condensed_path),
            "bytes": os.path.getsize(condensed_path),
            "sha256": _sha256_file(condensed_path),
        },
        "yosys": {
            "path": os.path.abspath(yosys_path),
            "bytes": os.path.getsize(yosys_path),
            "sha256": _sha256_file(yosys_path),
        },
    }
    canonical = _json.dumps(record, sort_keys=True, separators=(",", ":"))
    record["identity_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    return record


def _cached_timing_mismatch_reason(
    log_path, synthesis_inputs, recipe_name=None, verified_mapped_json=None
):
    """Why a structured report can't be reused, or None when it matches.

    Fail closed: anything unreadable or different is a reason. The text is
    printed with the "remeasuring" message so an unexpected cache miss says
    which input changed.
    """

    timing_json_path = os.path.splitext(log_path)[0] + "_timing.json"
    try:
        with open(timing_json_path) as f:
            structured = _json.load(f)
    except (OSError, ValueError) as exc:
        return f"unreadable {os.path.basename(timing_json_path)} ({exc.__class__.__name__})"
    if structured.get("mapping_succeeded") is not True:
        return "cached run did not map successfully"
    if "start_port_name" not in structured:
        # Reused, it would hide where a path from a top-level input starts
        # (Start port:), which the sweep reads for a reset pin's fanout
        return "report predates input-port startpoints"
    if structured.get("model_cache_identity") != GET_MODEL_CACHE_IDENTITY(
        recipe_name=recipe_name
    ):
        return "model cache identity changed"
    if structured.get("synthesis_recipe") != _get_synthesis_recipe_name(recipe_name):
        return "synthesis recipe changed"
    cached_inputs = structured.get("synthesis_inputs") or {}
    if cached_inputs.get("identity_sha256") != synthesis_inputs.get("identity_sha256"):
        return "synthesis inputs changed: " + _synthesis_inputs_difference(
            cached_inputs, synthesis_inputs
        )
    mapped_json_path = structured.get("mapped_json_path")
    if mapped_json_path is not None:
        # Stored relative to the log's directory (older reports: absolute).
        mapped_json_path = os.path.join(
            os.path.dirname(os.path.abspath(log_path)), mapped_json_path
        )
    if mapped_json_path is None or not os.path.isfile(mapped_json_path):
        return "mapped JSON netlist missing"
    try:
        with open(mapped_json_path, "rb") as source:
            mapped_contents = source.read()
    except OSError:
        return "mapped JSON netlist unreadable"
    mapped_digest = hashlib.sha256(mapped_contents).hexdigest()
    if structured.get("mapped_json_sha256") != mapped_digest:
        return "mapped JSON netlist hash changed"
    if verified_mapped_json is not None:
        verified_mapped_json.update(
            {
                "path": os.path.abspath(mapped_json_path),
                "sha256": mapped_digest,
                "contents": mapped_contents,
            }
        )
    return None


def _synthesis_inputs_difference(cached, current):
    """Name the first differing part of two _synthesis_input_identity records."""

    cached_files = (cached.get("vhdl") or {}).get("files") or []
    current_files = (current.get("vhdl") or {}).get("files") or []
    for old, new in zip(cached_files, current_files):
        if old != new:
            if old.get("path") != new.get("path"):
                return f"VHDL file list differs at {old.get('path')} vs {new.get('path')}"
            return f"VHDL file content changed: {new.get('path')}"
    if len(cached_files) != len(current_files):
        return (
            f"VHDL file count {len(cached_files)} -> {len(current_files)}"
        )
    for key in sorted(set(cached) | set(current)):
        if key in ("identity_sha256", "vhdl"):
            continue
        if cached.get(key) != current.get(key):
            return f"{key} changed"
    return "identity hash differs"


def _cached_timing_matches(log_path, synthesis_inputs, recipe_name=None):
    """Fail closed unless a structured report matches exact current inputs."""

    return (
        _cached_timing_mismatch_reason(log_path, synthesis_inputs, recipe_name)
        is None
    )

# Real per-cell synthesis (dfflibmap/abc costing) needs the actual, full
# liberty file -- unlike sections (a)/(b), which only ever read the small
# committed JSON pack. Unlike a real tool install (VIVADO.py/QUARTUS.py),
# the one library/corner this repo currently supports (see LOAD_LIBERTY's
# DEFAULT_LIBRARY/DEFAULT_CORNER) is vendored directly in src/liberty_data/
# (see src/liberty_data/README for provenance/license) -- no PDK manager
# required out of the box. The legacy override/volare discovery below is
# retained for compatibility, but synthesis now accepts a discovered file
# only when it resolves to the vendored raw liberty paired with the condensed
# STA data. Supporting another corner requires plumbing its raw liberty and
# condensed JSON as one versioned model; mixing them fails closed.
LIBERTY_RAW_LIB_PATH = None
_VOLARE_GLOB = os.path.expanduser(
    "~/.volare/volare/{library_family}/versions/*/{library_family}A/libs.ref/{library}/lib/{library}__{corner}.lib"
)


def _library_family(library):
    # "sky130_fd_sc_hvl" -> "sky130" -- the volare PDK family name, one
    # directory level above where per-library .lib files live.
    return library.split("_")[0]


def _find_raw_liberty_lib(library=None, corner=None):
    import glob

    library = library or SELECTED_LIBRARY
    corner = corner or SELECTED_CORNER
    if LIBERTY_RAW_LIB_PATH is not None and os.path.exists(LIBERTY_RAW_LIB_PATH):
        return LIBERTY_RAW_LIB_PATH
    env_path = os.environ.get("PYPELINEC_SKY130_LIB_PATH")
    if env_path and os.path.exists(env_path):
        return env_path
    vendored_path = os.path.join(_LIBERTY_DATA_DIR, f"{library}__{corner}.lib")
    if os.path.exists(vendored_path):
        return vendored_path
    pattern = _VOLARE_GLOB.format(library_family=_library_family(library), library=library, corner=corner)
    matches = sorted(glob.glob(pattern))
    return matches[-1] if matches else None


def IS_INSTALLED():
    import OPEN_TOOLS

    if OPEN_TOOLS.YOSYS_BIN_PATH is None or OPEN_TOOLS.GHDL_PREFIX is None:
        return False
    try:
        LOAD_LIBERTY(SELECTED_LIBRARY, SELECTED_CORNER)
    except Exception:
        return False
    if _find_raw_liberty_lib() is None:
        return False
    return True


class PathReport:
    """Parsed from our own text log format (below) -- either freshly written
    this run, or read back from a cached log file, matching the pattern
    every other SYN_TOOL in this codebase uses for the
    `use_existing_log_file` fast path."""

    def __init__(self, path_report_text):
        self.path_delay_ns = None
        self.source_ns_per_clock = None
        self.path_group = "clk"
        self.netlist_resources = set()
        self.start_reg_name = None
        # The input port a path from a top-level input starts at (no start
        # register); other tools name the port in start_reg_name
        self.start_port_name = None
        self.end_reg_name = None
        self.launch_clock_to_q_ns = None
        self.combinational_delay_ns = None
        self.setup_ns = None
        self.critical_path_arc_count = None
        self.critical_path_max_capacitance_violations = None
        # Design-wide count (every cell, not just the critical path) -- see
        # "N max_capacitance violations:" below. This is what actually
        # distinguished a select-fanout-overloaded plan from a merely-slow
        # one in the mux select-fanout cliff: on that real path the
        # critical-path-only count was 1 while this was 4.
        self.n_max_capacitance_violations = None
        self.synthesis_recipe = None
        self.model_cache_identity = None
        self.synthesis_input_identity = None
        self.mapping_succeeded = None
        self.total_cell_area = None
        self.combinational_cell_area = None
        self.sequential_cell_area = None
        self.n_sequential_cells = None
        self.n_unpriced_cells = None
        self.area_unit = None
        self.area_model_version = None
        self.path_elements = None
        self.critical_endpoint_pin = None
        self.critical_output_port = None
        self.critical_endpoint_kind = None
        self.start_reg_aliases = []
        self.end_reg_aliases = []
        self.start_aliases = []
        self.end_aliases = []
        self.start_cell_name = None
        self.end_cell_name = None
        self.start_pin_name = None
        self.end_pin_name = None
        self.start_cell_type = None
        self.end_cell_type = None
        self.timing_artifact_status = "not_loaded"

        def _val(line, tok):
            return line.split(tok, 1)[1].strip()

        def _val_and_unit(line, tok):
            number_str, unit = _val(line, tok).rsplit(" ", 1)
            return float(number_str), unit

        for line in path_report_text.split("\n"):
            if "Worst period (ns):" in line:
                self.path_delay_ns = float(_val(line, "Worst period (ns):"))
            elif "Start reg:" in line:
                v = _val(line, "Start reg:")
                self.start_reg_name = None if v == "None" else v
            elif "Start port:" in line:
                v = _val(line, "Start port:")
                self.start_port_name = None if v == "None" else v
            elif "End reg:" in line:
                v = _val(line, "End reg:")
                self.end_reg_name = None if v == "None" else v
            elif "Launch clock-to-Q (ns):" in line:
                self.launch_clock_to_q_ns = float(
                    _val(line, "Launch clock-to-Q (ns):")
                )
            elif "Combinational delay (ns):" in line:
                self.combinational_delay_ns = float(
                    _val(line, "Combinational delay (ns):")
                )
            elif "Setup (ns):" in line:
                self.setup_ns = float(_val(line, "Setup (ns):"))
            elif "Critical path arcs:" in line:
                self.critical_path_arc_count = int(
                    _val(line, "Critical path arcs:")
                )
            elif "Critical path max_capacitance violations:" in line:
                self.critical_path_max_capacitance_violations = int(
                    _val(line, "Critical path max_capacitance violations:")
                )
            elif "N max_capacitance violations:" in line:
                self.n_max_capacitance_violations = int(
                    _val(line, "N max_capacitance violations:")
                )
            elif "Synthesis recipe:" in line:
                self.synthesis_recipe = _val(line, "Synthesis recipe:")
            elif "Model cache identity:" in line:
                self.model_cache_identity = _val(line, "Model cache identity:")
            elif "Synthesis input identity:" in line:
                v = _val(line, "Synthesis input identity:")
                self.synthesis_input_identity = None if v == "None" else v
            elif "Mapping succeeded:" in line:
                self.mapping_succeeded = (
                    _val(line, "Mapping succeeded:").lower() == "true"
                )
            elif "Total cell area:" in line:
                self.total_cell_area, self.area_unit = _val_and_unit(
                    line, "Total cell area:"
                )
            elif "Combinational cell area:" in line:
                self.combinational_cell_area, _unit = _val_and_unit(
                    line, "Combinational cell area:"
                )
            elif "Sequential cell area:" in line:
                self.sequential_cell_area, _unit = _val_and_unit(
                    line, "Sequential cell area:"
                )
            elif "N sequential cells:" in line:
                self.n_sequential_cells = int(_val(line, "N sequential cells:"))
            elif "N unpriced cells:" in line:
                self.n_unpriced_cells = int(_val(line, "N unpriced cells:"))
            elif "Area model version:" in line:
                self.area_model_version = int(_val(line, "Area model version:"))


class ParsedTimingReport:
    def __init__(self, log_text):
        self.orig_text = log_text
        self.path_reports = {}
        if "Worst period (ns):" not in log_text:
            return  # a failed/incomplete run's raw log -- SYN.py checks len(path_reports)==0 and prints orig_text
        path_report = PathReport(log_text)
        self.path_reports[path_report.path_group] = path_report


def _MAPPED_ENDPOINT_DETAILS(contents, endpoint_names=None):
    """Extract Q/QN aliases and optional cell types from verified netlist bytes."""
    modules = _json.loads(contents)["modules"].values()
    if endpoint_names is None:
        result = {}
        for module in modules:
            aliases_of_bit = {}
            for name, net in module.get("netnames", {}).items():
                for bit in net.get("bits", ()):
                    aliases_of_bit.setdefault(bit, set()).add(_strip_bs(name))
            for name, cell in module.get("cells", {}).items():
                bits = cell.get("connections", {}).get("Q", []) + cell.get(
                    "connections", {}
                ).get("QN", [])
                if bits:
                    result[_strip_bs(name)] = sorted(
                        {alias for bit in bits for alias in aliases_of_bit.get(bit, ())}
                    )
        return result, {}

    targets = {_strip_bs(name) for name in endpoint_names if name}
    target_cells = {}
    target_bits = set()
    for module in modules:
        for name, cell in module.get("cells", {}).items():
            normalized = _strip_bs(name)
            if normalized not in targets:
                continue
            target_cells[normalized] = cell
            target_bits.update(
                cell.get("connections", {}).get("Q", [])
                + cell.get("connections", {}).get("QN", [])
            )
    aliases_of_bit = {}
    for module in modules:
        for name, net in module.get("netnames", {}).items():
            for bit in net.get("bits", ()):
                if bit in target_bits:
                    aliases_of_bit.setdefault(bit, set()).add(_strip_bs(name))
    aliases = {}
    cell_types = {}
    for name, cell in target_cells.items():
        bits = cell.get("connections", {}).get("Q", []) + cell.get(
            "connections", {}
        ).get("QN", [])
        aliases[name] = sorted(
            {alias for bit in bits for alias in aliases_of_bit.get(bit, ())}
        )
        cell_types[name] = cell.get("type")
    return aliases, cell_types


def MAPPED_ENDPOINT_ALIASES(observation):
    """Return every mapped Q/QN net alias after verifying its retained digest.

    `observation` is the retained SWEEP observation. A stale or missing mapped
    netlist yields no aliases, so diagnostics never claim names from a
    different synthesis result.
    """
    log_path = (observation or {}).get("log_path")
    if not log_path:
        return {}, "no retained netlist path"
    try:
        with open(os.path.splitext(log_path)[0] + "_timing.json") as source:
            timing = _json.load(source)
        mapped = timing["mapped_json_path"]
        mapped = os.path.join(os.path.dirname(os.path.abspath(log_path)), mapped)
        with open(mapped, "rb") as source:
            contents = source.read()
        if hashlib.sha256(contents).hexdigest() != timing["mapped_json_sha256"]:
            return {}, "retained mapped-netlist digest differs"
        aliases, _cell_types = _MAPPED_ENDPOINT_DETAILS(contents)
        return aliases, "retained mapped-netlist digest verified"
    except (OSError, KeyError, TypeError, ValueError):
        return {}, "retained mapped-netlist aliases unavailable"


def _attach_structured_timing(path_report, log_path, verified_mapped_json=None):
    """Attach the authenticated ordered STA path to a text-log path report."""
    timing_path = os.path.splitext(log_path)[0] + "_timing.json"
    try:
        with open(timing_path) as source:
            timing = _json.load(source)
        path_report.path_elements = timing.get("critical_path")
        path_report.critical_endpoint_pin = timing.get("critical_endpoint_pin")
        path_report.critical_output_port = timing.get("critical_output_port")
        path_report.critical_endpoint_kind = timing.get("critical_endpoint_kind")
        mapped_path = timing.get("mapped_json_path")
        if mapped_path is not None:
            mapped_path = os.path.join(
                os.path.dirname(os.path.abspath(log_path)), mapped_path
            )
        if mapped_path and os.path.isfile(mapped_path):
            expected_digest = timing.get("mapped_json_sha256")
            validated = verified_mapped_json or {}
            if os.path.abspath(mapped_path) == validated.get(
                "path"
            ) and expected_digest == validated.get("sha256"):
                contents = validated["contents"]
                digest_verified = True
            else:
                with open(mapped_path, "rb") as source:
                    contents = source.read()
                digest_verified = False
            if (
                not digest_verified
                and hashlib.sha256(contents).hexdigest() != expected_digest
            ):
                path_report.timing_artifact_status = "mapped_netlist_digest_mismatch"
                path_report.path_elements = None
                return
            start = _strip_bs(path_report.start_reg_name)
            end = _strip_bs(path_report.end_reg_name)
            path_report.start_cell_name = path_report.start_reg_name
            path_report.end_cell_name = path_report.end_reg_name
            path_report.data_path_ns = (
                path_report.launch_clock_to_q_ns + path_report.combinational_delay_ns
                if path_report.launch_clock_to_q_ns is not None
                and path_report.combinational_delay_ns is not None
                else path_report.data_path_ns
            )
            aliases, cell_types = _MAPPED_ENDPOINT_DETAILS(contents, (start, end))
            path_report.start_cell_type = cell_types.get(start)
            path_report.end_cell_type = cell_types.get(end)
            path_report.end_pin_name = path_report.critical_endpoint_pin
            path_report.start_reg_aliases = aliases.get(start, [])
            path_report.end_reg_aliases = aliases.get(end, [])
            path_report.start_aliases = path_report.start_reg_aliases
            path_report.end_aliases = path_report.end_reg_aliases
            path_report.timing_artifact_status = (
                "retained mapped-netlist digest verified"
            )
        else:
            path_report.timing_artifact_status = "mapped_netlist_missing"
            path_report.path_elements = None
    except (OSError, KeyError, TypeError, ValueError):
        path_report.timing_artifact_status = "structured_timing_missing_or_invalid"


def _timing_report_has_components(parsed_timing_report):
    """Whether a cached report can drive component-based planner geometry."""

    if len(parsed_timing_report.path_reports) != 1:
        return False
    path_report = next(iter(parsed_timing_report.path_reports.values()))
    return all(
        getattr(path_report, field, None) is not None
        for field in (
            "launch_clock_to_q_ns",
            "combinational_delay_ns",
            "setup_ns",
        )
    )


def _write_sta_log(
    log_path,
    sta_result,
    library,
    corner,
    recipe_name=None,
    synthesis_inputs=None,
):
    period_ns = sta_result["worst_period_ns"]
    fmax_mhz = (1000.0 / period_ns) if period_ns else 0.0
    lines = [
        "DEVICE_MODELS liberty STA report",
        f"Library: {library}",
        f"Corner: {corner}",
        f"Worst period (ns): {period_ns:.6f}",
        f"Fmax (MHz): {fmax_mhz:.6f}",
        f"Start reg: {sta_result['start_reg_name']}",
        f"Start port: {sta_result.get('start_port_name')}",
        f"End reg: {sta_result['end_reg_name']}",
        f"Launch clock-to-Q (ns): {sta_result.get('launch_clock_to_q_ns', 0.0):.6f}",
        f"Combinational delay (ns): {sta_result.get('combinational_delay_ns', 0.0):.6f}",
        f"Setup (ns): {sta_result.get('setup_ns', 0.0):.6f}",
        f"Critical path arcs: {sta_result.get('critical_path_arc_count', 0)}",
        "Critical path max_capacitance violations: "
        f"{sta_result.get('critical_path_max_capacitance_violations', 0)}",
        f"Synthesis recipe: {_get_synthesis_recipe_name(recipe_name)}",
        f"Model cache identity: {GET_MODEL_CACHE_IDENTITY(library, corner, recipe_name)}",
        "Synthesis input identity: "
        f"{(synthesis_inputs or {}).get('identity_sha256')}",
        f"Mapping succeeded: {sta_result.get('mapping_succeeded', True)}",
        f"N cells: {sta_result['n_cells']}",
        f"N unmapped cells: {sta_result['n_unmapped_cells']}",
        f"N max_capacitance violations: {sta_result['n_max_capacitance_violations']}",
        f"Incomplete topo: {sta_result['incomplete_topo']}",
    ]
    area_unit = sta_result.get("area_unit")
    if area_unit is not None:
        lines += [
            f"Total cell area: {sta_result['total_cell_area']:.6f} {area_unit}",
            "Combinational cell area: "
            f"{sta_result['combinational_cell_area']:.6f} {area_unit}",
            f"Sequential cell area: {sta_result['sequential_cell_area']:.6f} {area_unit}",
            f"N sequential cells: {sta_result['n_sequential_cells']}",
            f"N unpriced cells: {sta_result['n_unpriced_cells']}",
            f"Area model version: {GET_AREA_MODEL_VERSION()}",
        ]
    with open(log_path, "w") as f:
        f.write("\n".join(lines) + "\n")


def _write_sta_json(
    log_path,
    sta_result,
    library,
    corner,
    recipe_name=None,
    synthesis_inputs=None,
):
    structured = dict(sta_result)
    period_ns = structured.get("worst_period_ns", 0.0)
    structured["fmax_mhz"] = (1000.0 / period_ns) if period_ns else 0.0
    structured["library"] = library
    structured["corner"] = corner
    structured["synthesis_recipe"] = _get_synthesis_recipe_name(recipe_name)
    structured["model_version"] = GET_MODEL_VERSION()
    structured["model_cache_identity"] = GET_MODEL_CACHE_IDENTITY(
        library, corner, recipe_name
    )
    structured["mapping_succeeded"] = sta_result.get("mapping_succeeded", True)
    structured["synthesis_inputs"] = synthesis_inputs
    if structured.get("area_unit") is not None:
        structured["area_model_version"] = GET_AREA_MODEL_VERSION()
    timing_json_path = os.path.splitext(log_path)[0] + "_timing.json"
    with open(timing_json_path, "w") as f:
        _json.dump(structured, f, indent=2, sort_keys=True)
        f.write("\n")
    return timing_json_path


def _run_synth_and_sta(
    vhdl_files_texts,
    top_entity_name,
    work_dir,
    log_path,
    recipe_name=None,
    synthesis_inputs=None,
):
    """Run one fixed synthesis recipe, map to liberty, and run local STA."""
    import OPEN_TOOLS

    recipe_name = _get_synthesis_recipe_name(recipe_name)
    lib_path = _find_raw_liberty_lib()
    if lib_path is None:
        raise Exception(
            f"No sky130 liberty file found for library={SELECTED_LIBRARY} corner={SELECTED_CORNER}. "
            f"The default library/corner ({DEFAULT_LIBRARY}/{DEFAULT_CORNER}) ships in "
            f"src/liberty_data/ and needs no install. Another corner is not "
            f"accepted until its raw liberty and condensed STA JSON are "
            f"provided together as one versioned model."
        )

    # The local STA data pack is generated from the vendored raw liberty.
    # Mapping against an override while timing against that pack would mix
    # corners silently, so fail closed until a matching raw+condensed pair is
    # plumbed as one explicit model.
    vendored_lib_path = os.path.abspath(
        os.path.join(
            _LIBERTY_DATA_DIR,
            f"{SELECTED_LIBRARY}__{SELECTED_CORNER}.lib",
        )
    )
    if os.path.abspath(lib_path) != vendored_lib_path:
        raise RuntimeError(
            "DEVICE_MODELS mapping and STA must use the same pinned vendored "
            f"liberty; resolved mapping liberty was {os.path.abspath(lib_path)}"
        )

    # Absolute so write_json's target and the bash script's `cwd=` agree
    # regardless of the caller's own working directory (matches the
    # already-validated prior-session prototype, local_liberty_sta.py).
    work_dir = os.path.abspath(work_dir)
    os.makedirs(work_dir, exist_ok=True)
    artifact_paths = _get_synthesis_recipe_artifact_paths(
        top_entity_name, work_dir, recipe_name
    )
    json_path = artifact_paths["mapped_json"]
    synth_log_path = artifact_paths["synthesis_log"]
    yosys_path = os.path.join(OPEN_TOOLS.YOSYS_BIN_PATH, "yosys")
    if synthesis_inputs is None:
        synthesis_inputs = _synthesis_input_identity(
            vhdl_files_texts,
            top_entity_name,
            work_dir,
            lib_path,
            yosys_path,
            recipe_name,
        )
    temp_json_path = (
        json_path + f".tmp.{os.getpid()}.{time.time_ns()}"
    )
    timing_json_path = os.path.splitext(log_path)[0] + "_timing.json"
    # Each run must prove it produced a fresh mapped netlist. Exact generated
    # outputs are safe to clear; unrelated/user files are never touched.
    yosys_script_path = artifact_paths["synthesis_yosys_script"]
    for stale_path in (
        json_path,
        temp_json_path,
        synth_log_path,
        log_path,
        timing_json_path,
        yosys_script_path,
    ):
        if os.path.isfile(stale_path):
            os.unlink(stale_path)
    m_ghdl = OPEN_TOOLS.GET_GHDL_PLUGIN_FLAGS()
    # Recipe commands text is also the cache-identity input hashed into
    # recipe_commands_sha256 above -- unaffected by whether it reaches yosys
    # via -p or a script file, so cache identity is unchanged by this.
    recipe_commands = _get_synthesis_recipe_commands(
        top_entity_name, lib_path, recipe_name
    )
    yosys_script_arg = OPEN_TOOLS.WRITE_YOSYS_SCRIPT(
        [
            f"ghdl --std=08 {vhdl_files_texts} -e {top_entity_name}",
            recipe_commands,
            f"write_json {temp_json_path}",
        ],
        yosys_script_path,
    )
    sh_path = artifact_paths["synthesis_script"]
    with open(sh_path, "w") as f:
        f.write(
            "#!/usr/bin/env bash\nset -euo pipefail\n"
            f'export GHDL_PREFIX="{OPEN_TOOLS.GHDL_PREFIX}"\n'
            f"{shlex.quote(yosys_path)} {m_ghdl}{yosys_script_arg} "
            f"> {shlex.quote(os.path.basename(synth_log_path))} 2>&1\n"
        )
    mapping_error = None
    try:
        GET_SHELL_CMD_OUTPUT(
            "bash " + shlex.quote(os.path.basename(sh_path)), cwd=work_dir
        )
        if not os.path.isfile(temp_json_path) or os.path.getsize(temp_json_path) == 0:
            raise RuntimeError("yosys exited successfully without a mapped JSON netlist")
        # Parse once before publication so malformed/truncated output can
        # never replace a previously valid artifact.
        with open(temp_json_path) as f:
            mapped = _json.load(f)
        if top_entity_name not in mapped.get("modules", {}):
            raise RuntimeError(
                f"mapped JSON does not contain requested top {top_entity_name!r}"
            )
        os.replace(temp_json_path, json_path)
        # run_sta() loads the published JSON again with its own compact
        # provenance structures. Do not retain a second full decoded netlist
        # across that call for large whole-design mappings.
        del mapped
    except Exception as exc:
        mapping_error = str(exc)
        for failed_path in (temp_json_path, json_path):
            if os.path.isfile(failed_path):
                os.unlink(failed_path)

    synth_log_text = (
        open(synth_log_path).read() if os.path.exists(synth_log_path) else ""
    )
    if mapping_error is not None or not os.path.exists(json_path):
        failed_result = {
            "worst_period_ns": 0.0,
            "start_reg_name": None,
            "start_port_name": None,
            "end_reg_name": None,
            "launch_clock_to_q_ns": 0.0,
            "combinational_delay_ns": 0.0,
            "setup_ns": 0.0,
            "critical_path_polarity": None,
            "critical_endpoint_kind": None,
            "critical_endpoint_pin": None,
            "critical_output_port": None,
            "critical_path": [],
            "critical_path_arc_count": 0,
            "critical_path_max_capacitance_violations": 0,
            "n_cells": 0,
            "n_unmapped_cells": None,
            "n_max_capacitance_violations": 0,
            "incomplete_topo": True,
            "mapping_succeeded": False,
            "mapping_error": mapping_error or "no JSON netlist produced",
            "mapped_json_sha256": None,
            "mapped_json_path": None,
        }
        _write_sta_log(
            log_path,
            failed_result,
            SELECTED_LIBRARY,
            SELECTED_CORNER,
            recipe_name,
            synthesis_inputs,
        )
        _write_sta_json(
            log_path,
            failed_result,
            SELECTED_LIBRARY,
            SELECTED_CORNER,
            recipe_name,
            synthesis_inputs,
        )
        raise RuntimeError(
            "DEVICE_MODELS synth/mapping failed: "
            + failed_result["mapping_error"]
        )
    sta_result = run_sta(json_path, top=top_entity_name, library=SELECTED_LIBRARY, corner=SELECTED_CORNER)
    sta_result["mapping_succeeded"] = True
    sta_result["mapped_json_sha256"] = _sha256_file(json_path)
    # Relative to the log's directory, so a copied output directory's report
    # refers to its own netlist.
    sta_result["mapped_json_path"] = os.path.relpath(
        json_path, os.path.dirname(os.path.abspath(log_path))
    )
    # Free alongside the STA above: area is a flat histogram sum over the
    # same mapped netlist, no separate synthesis pass. This is what makes
    # both an isolated leaf's cacheable area (mode 1, SYN.GET_AREA_CACHE_DIR)
    # and a whole design's exact measured area (mode 2, the multimain
    # confirmation run) come from this one call.
    sta_result.update(
        MEASURE_NETLIST_AREA(
            json_path, top=top_entity_name, library=SELECTED_LIBRARY, corner=SELECTED_CORNER
        )
    )
    _write_sta_log(
        log_path,
        sta_result,
        SELECTED_LIBRARY,
        SELECTED_CORNER,
        recipe_name,
        synthesis_inputs,
    )
    _write_sta_json(
        log_path,
        sta_result,
        SELECTED_LIBRARY,
        SELECTED_CORNER,
        recipe_name,
        synthesis_inputs,
    )
    return synth_log_text + "\n" + open(log_path).read()


def SYN_AND_REPORT_TIMING(
    inst_name,
    Logic,
    parser_state,
    TimingParamsLookupTable,
    total_latency=None,
    hash_ext=None,
    use_existing_log_file=True,
    is_final_top=False,
):
    import AUTO_PIPELINE

    multimain_timing_params = AUTO_PIPELINE.MultiMainTimingParams()
    multimain_timing_params.TimingParamsLookupTable = TimingParamsLookupTable
    return SYN_AND_REPORT_TIMING_NEW(
        parser_state,
        multimain_timing_params,
        inst_name,
        total_latency,
        hash_ext,
        use_existing_log_file,
    )


def SYN_AND_REPORT_TIMING_MULTIMAIN(parser_state, multimain_timing_params):
    return SYN_AND_REPORT_TIMING_NEW(parser_state, multimain_timing_params)


def SYN_AND_REPORT_TIMING_NEW(
    parser_state,
    multimain_timing_params,
    inst_name=None,
    total_latency=None,
    hash_ext=None,
    use_existing_log_file=True,
):
    import SYN
    import VHDL
    import OPEN_TOOLS

    if inst_name:
        Logic = parser_state.LogicInstLookupTable[inst_name]
        timing_params = multimain_timing_params.TimingParamsLookupTable[inst_name]
        output_directory = SYN.GET_OUTPUT_DIRECTORY(Logic)
        if hash_ext is None:
            hash_ext = timing_params.GET_HASH_EXT(multimain_timing_params.TimingParamsLookupTable, parser_state)
        if total_latency is None:
            total_latency = timing_params.GET_TOTAL_LATENCY(parser_state, multimain_timing_params.TimingParamsLookupTable)
        entity_file_ext = "_" + str(total_latency) + "CLK" + hash_ext
        log_file_name = (
            "device_models"
            + entity_file_ext
            + GET_MODEL_ARTIFACT_SUFFIX()
            + ".log"
        )
    else:
        output_directory = SYN.SYN_OUTPUT_DIRECTORY + "/" + SYN.TOP_LEVEL_MODULE
        hash_ext = multimain_timing_params.GET_HASH_EXT(parser_state)
        log_file_name = (
            "device_models"
            + hash_ext
            + GET_MODEL_ARTIFACT_SUFFIX()
            + ".log"
        )

    if not os.path.exists(output_directory):
        os.makedirs(output_directory)
    log_path = output_directory + "/" + log_file_name

    # Render before considering reuse. TimingParams/model identity alone does
    # not prove emitter output stayed byte-identical, so the structured timing
    # sibling is validated against exact ordered VHDL, liberty, recipe, and
    # mapping-tool hashes on every cache hit.
    if inst_name:
        VHDL.WRITE_LOGIC_ENTITY(inst_name, Logic, output_directory, parser_state, multimain_timing_params.TimingParamsLookupTable)
        VHDL.WRITE_LOGIC_TOP(inst_name, Logic, output_directory, parser_state, multimain_timing_params.TimingParamsLookupTable)
    else:
        VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params)

    SYN.WRITE_CLK_CONSTRAINTS_FILE(multimain_timing_params, parser_state, inst_name)
    SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(parser_state, inst_name)
    vhdl_files_texts, top_entity_name = SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP(
        multimain_timing_params, parser_state, inst_name
    )

    if not IS_INSTALLED():
        raise Exception("DEVICE_MODELS (sky130 liberty STA) not installed/available -- see IS_INSTALLED()")
    lib_path = _find_raw_liberty_lib()
    yosys_path = os.path.join(OPEN_TOOLS.YOSYS_BIN_PATH, "yosys")
    synthesis_inputs = _synthesis_input_identity(
        vhdl_files_texts,
        top_entity_name,
        output_directory,
        lib_path,
        yosys_path,
        path_root=SYN.SYN_OUTPUT_DIRECTORY,
    )

    reuse_existing_log = os.path.exists(log_path) and use_existing_log_file
    mismatch_reason = None
    verified_mapped_json = {}
    if reuse_existing_log:
        mismatch_reason = _cached_timing_mismatch_reason(
            log_path, synthesis_inputs, verified_mapped_json=verified_mapped_json
        )
        reuse_existing_log = mismatch_reason is None
    # The same inputs synthesized for another output directory (--syn_cache):
    # the log, its structured report and the mapped netlist it names, restored
    # under this run's own names, then validated like any other cached report
    store_files = {
        "log": log_path,
        "timing_json": os.path.splitext(log_path)[0] + "_timing.json",
        "mapped_json": _get_synthesis_recipe_artifact_paths(top_entity_name, output_directory)[
            "mapped_json"
        ],
    }
    from_store = False
    if (
        not reuse_existing_log
        and use_existing_log_file
        and SYN.SYNTHESIS_STORE_FETCH(
            "device_models",
            synthesis_inputs["identity_sha256"],
            store_files,
            synthesis_inputs,
        )
    ):
        mismatch_reason = _cached_timing_mismatch_reason(
            log_path, synthesis_inputs, verified_mapped_json=verified_mapped_json
        )
        reuse_existing_log = from_store = mismatch_reason is None
    if reuse_existing_log:
        if from_store:
            print("Reading log", log_path, f"(from synthesis store {SYN.SYNTHESIS_STORE_DIR})")
        else:
            SYN.COUNT_SYNTHESIS_RESULT("out_dir")
            print("Reading log", log_path)
        log_text = open(log_path).read()
        # Component-planner caches have a distinct identity in SYN.py, while
        # an output directory may still contain a V2 log written before
        # component fields existed. That log remains valid for ordinary
        # total-delay use. Under the explicit experiment only, remeasure it
        # once so the requested geometry cannot silently use total delay.
        if (
            SYN.USE_COMBINATIONAL_PLANNER_WEIGHTS
            and not _timing_report_has_components(ParsedTimingReport(log_text))
        ):
            reuse_existing_log = False
            print(
                "Cached timing log lacks planner timing components; "
                "remeasuring:",
                log_path,
                flush=True,
            )
    elif os.path.exists(log_path) and use_existing_log_file:
        print(
            f"Cached timing identity/input mismatch ({mismatch_reason}); remeasuring:",
            log_path,
            flush=True,
        )
    if not reuse_existing_log:
        # A store hit that failed validation above still runs: not during a
        # lookup (SYN.STORED_MEASUREMENT)
        SYN.REUSE_ONLY_MISS()
        print("Running:", log_path, flush=True)
        log_text = _run_synth_and_sta(
            vhdl_files_texts,
            top_entity_name,
            output_directory,
            log_path,
            synthesis_inputs=synthesis_inputs,
        )
        SYN.COUNT_SYNTHESIS_RESULT("run")
        SYN.SYNTHESIS_STORE_INSERT(
            "device_models",
            synthesis_inputs["identity_sha256"],
            store_files,
            synthesis_inputs,
        )

    parsed = ParsedTimingReport(log_text)
    for path_report in parsed.path_reports.values():
        _attach_structured_timing(
            path_report,
            log_path,
            verified_mapped_json if reuse_existing_log else None,
        )
    # Sweep observations keep these, so consumers can reopen the retained
    # mapped netlist named by the structured timing sibling of this log.
    parsed.log_path = log_path
    parsed.input_signature = synthesis_inputs["identity_sha256"]
    parsed.cache_hit = reuse_existing_log
    # A mapped netlist with a zero worst period has no timing paths left to
    # measure (logic synthesized away, ex. no top-level outputs). Always an
    # error, never a zero-delay measurement -- same rule as PYRTL's
    # NO_TIMING_PATHS_MARKER, which would otherwise surface further on as a
    # division by zero (1000/period, measured/estimated area).
    for path_report in parsed.path_reports.values():
        if path_report.path_delay_ns is not None and path_report.path_delay_ns <= 0:
            raise Exception(
                "DEVICE_MODELS (sky130): the synthesized netlist has no timing "
                "paths (zero worst period) - there is nothing left to measure "
                "an Fmax for. Does the design drive any top-level output? "
                "Logic with no effect on outputs is optimized away by "
                "synthesis. If this logic is intentionally pure wiring, mark "
                f"it @wires. Log: {log_path}"
            )
    return parsed
