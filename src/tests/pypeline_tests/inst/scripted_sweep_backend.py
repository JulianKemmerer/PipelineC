"""Fixtures for tests of the sweep's decisions, without a tool or generated HDL:
designs (FakeLogic, FakeParserState, ELABORATED), a backend that reports scripted
paths, and the patches that run SWEEP.DO_PLANNED_THROUGHPUT_SWEEP on them.

Placement is real: AUTO_PIPELINE.PLAN_REGISTERS schedules the design, and
GET_PIPELINE_MAP builds the pipelines the backend is asked about.
"""

import os
import sys
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../.."))

import AUTO_PIPELINE
import LOGIC
import SWEEP
import SYN
from pypeline import AUTO_PIPELINE as AUTO_PIPELINE_TAG
from pypeline import Reg, hw_func, uint32_t

M = LOGIC.SUBMODULE_MARKER


class FakeLogic(LOGIC.Logic):
    """A function of one input that takes any number of registers, but none with
    state=True. It has no operators of its own: a schedule has no use for a register
    in it."""

    def __init__(
        self, func_name, inputs=("x",), outputs=None, wire_to_c_type=None, state=False
    ):
        super().__init__()
        self.func_name = func_name
        self.inputs = list(inputs)
        self.outputs = [LOGIC.RETURN_WIRE_NAME] if outputs is None else list(outputs)
        self.wire_to_c_type.update(
            dict.fromkeys(self.inputs + self.outputs, "uint32_t")
        )
        self.wire_to_c_type.update(wire_to_c_type or {})
        self.wires.update(self.wire_to_c_type)
        self._last_wire = self.inputs[0] if self.inputs else None
        if self.inputs:
            for port in self.outputs:
                self._drive(port)
        self.uses_nonvolatile_state_regs = state

    def CALL(self, local, callee):
        """Append a call to another FakeLogic, on the result of the last one"""
        self.submodule_instances[local] = callee.func_name
        clock_enable = LOGIC.CLOCK_ENABLE_NAME
        for port in callee.inputs + callee.outputs + [clock_enable]:
            self.wires.add(local + M + port)
            self.wire_to_c_type[local + M + port] = callee.wire_to_c_type[port]
        for port in callee.inputs:
            self._drive(local + M + port)
        self._drive(local + M + clock_enable, clock_enable)
        self._last_wire = local + M + callee.outputs[0]
        self._drive(self.outputs[0])

    def _drive(self, wire, driver=None):
        driver = driver or self._last_wire
        driven_before = self.wire_driven_by.get(wire)
        if driven_before is not None:
            self.wire_drives[driven_before].remove(wire)
        self.wire_driven_by[wire] = driver
        self.wire_drives.setdefault(driver, set()).add(wire)


class FakeParserState(LOGIC.ParserState):
    def __init__(self, inst_to_logic):
        super().__init__()
        self.LogicInstLookupTable = dict(inst_to_logic)
        self.FuncLogicLookupTable = {
            logic.func_name: logic for logic in inst_to_logic.values()
        }
        for inst, logic in inst_to_logic.items():
            self.FuncToInstances.setdefault(logic.func_name, set()).add(inst)
        # Scripted fixtures provide complete modeled delays without characterization.
        self.path_delay_funcs = list(self.FuncLogicLookupTable)
        self.path_delay_measure_funcs = set(self.FuncLogicLookupTable)
        self.path_delay_frontier_funcs = set(self.FuncLogicLookupTable)


@hw_func
def one_step(x: uint32_t) -> uint32_t:
    return x ^ 1


def make_steps(count):
    """`count` operators in a row"""

    @hw_func
    def steps(x: uint32_t) -> uint32_t:
        for i in range(count):
            x = one_step(x)
        return x

    return steps


def ELABORATED(roots, delays_ns, goal_mhz=100):
    """The parser state of these Python functions, each a MAIN with this clock goal.
    delays_ns: {start of an operator's or function's name: its delay}, 0 for others"""
    import PY_TO_LOGIC

    state = PY_TO_LOGIC.ELABORATE_LIVE_ROOTS(roots)
    for name, logic in state.FuncLogicLookupTable.items():
        ns = next(
            (ns for start, ns in delays_ns.items() if name.startswith(start)), 0.0
        )
        logic.delay_ns = ns
        logic.delay = int(ns * SYN.DELAY_UNIT_MULT)
        logic.delay_is_estimated = False
    state.main_mhz = dict.fromkeys(state.main_mhz, goal_mhz)
    state.main_syn_mhz = dict(state.main_mhz)
    state.path_delay_funcs = list(state.FuncLogicLookupTable)
    state.path_delay_measure_funcs = set(state.FuncLogicLookupTable)
    state.path_delay_frontier_funcs = set(state.FuncLogicLookupTable)
    return state


def ONE_CALL_SITE(count, goal_mhz=100, **constraint):
    """The parser state of a MAIN that is an AUTO_PIPELINE call of `count` 2 ns
    operators in a row, and its AutoPipelineRegion"""
    pipe = AUTO_PIPELINE_TAG(make_steps(count), **constraint)

    def a(x: uint32_t) -> uint32_t:
        result: Reg[uint32_t]
        y = result
        result = pipe(x)
        return y

    state = ELABORATED([a], {"BIN_OP_XOR": 2.0}, goal_mhz)
    (region,) = AUTO_PIPELINE.COLLECT_AUTO_PIPELINE_REGIONS(state)
    return state, region


def EMPTY_TABLE(parser_state):
    """{instance: TimingParams without registers}"""
    return {
        inst: AUTO_PIPELINE.TimingParams(inst, logic)
        for inst, logic in parser_state.LogicInstLookupTable.items()
    }


def CLOCKS(inst, parser_state, params):
    """The clocks through an instance in a candidate's MultiMainTimingParams"""
    table = params.TimingParamsLookupTable
    return table[inst].GET_TOTAL_LATENCY(parser_state, table)


def FAKE_LOCK(inst, parser_state, clocks=1, fixed=False, **kwargs):
    """A MiniSweepLock on `inst` with all its registers after its last operator"""
    table = EMPTY_TABLE(parser_state)
    table[inst].SET_LEAST_STAGES(clocks + 1)
    table[inst].params_are_fixed = fixed
    return SWEEP.MiniSweepLock(
        clocks,
        AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE(inst, table, parser_state),
        model_fingerprint=SWEEP.SUBTREE_MODEL_FINGERPRINT(inst, parser_state),
        **kwargs,
    )


class ScriptedBackend:
    """Reports the paths rule(parser_state, params) returns for a candidate: only the
    worst of each clock, or all of them if `multiple`. `calls` holds the signature of
    each candidate built, `returned` that of the sweep's result."""

    def __init__(self, rule, multiple=False):
        self.rule = rule
        self.multiple = multiple
        self.calls = []
        self.returned = None
        self.__name__ = "SCRIPTED"

    def SYN_AND_REPORT_TIMING_MULTIMAIN(self, parser_state, params):
        signature = SWEEP.IMPLEMENTATION_SIGNATURE(parser_state, params)
        if signature in self.calls:
            raise AssertionError("Redundant synthesis of " + signature)
        self.calls.append(signature)
        paths = sorted(self.rule(parser_state, params), key=lambda p: -p.path_delay_ns)
        worst = {}
        for path in paths:
            worst.setdefault(path.path_group, path)
        return SimpleNamespace(
            path_reports=worst,
            extra_paths=paths if self.multiple else [],
            orig_text="scripted timing",
            reg_merged_with={},
            coverage={"scripted": {"complete": self.multiple}},
            input_signature=signature,
            cache_hit=False,
        )


def path(main, delay, period=10.0, pair="logic"):
    return SimpleNamespace(
        start_reg_name=main + "/" + pair + "/launch[0]",
        end_reg_name=main + "/" + pair + "/capture[0]",
        path_group="clk_shared",
        path_delay_ns=delay,
        slack_ns=period - delay,
        requirement_ns=period,
        source_ns_per_clock=period,
        netlist_resources=set(),
        logic_levels=1,
    )


def SCRIPTED_SWEEP(parser_state, backend, extra=()):
    """DO_PLANNED_THROUGHPUT_SWEEP's result for a design without registers. extra:
    [(module, name, value)] to patch besides what would write files or run a tool"""
    # Not at the top: ELABORATED follows a module's imports, and unittest.mock's `call`
    # sends the struct discovery into an endless recursion
    from unittest.mock import patch

    noop = lambda *a, **k: None
    params = SimpleNamespace(
        TimingParamsLookupTable=EMPTY_TABLE(parser_state), auto_multi_cycle_ncycles={}
    )
    # Two tests can have a different function of one name
    LOGIC._LOGIC_NEEDS_CLOCK_ENABLE_cache.clear()
    patches = [
        (SYN, "SYN_TOOL", backend),
        (SYN, "GET_PATH_DELAY_CACHE_DIR", lambda *a: None),
        (SYN, "GET_TARGET_MHZ", lambda m, ps, **k: ps.main_mhz[m]),
        (SYN, "LOGIC_IS_ZERO_DELAY", lambda *a, **k: False),
        (SYN, "WRITE_REGISTERS_ESTIMATE_FILE", noop),
        (SYN, "WRITE_AREA_ESTIMATE_FILE", noop),
        (SYN, "ESTIMATE_DESIGN_AREA", lambda *a: {"total_area": 0}),
        (SYN, "PRINT_MEASURED_AREA_IF_AVAILABLE", noop),
        (LOGIC, "FUNC_SRC_LOC_STR", lambda *a: ""),
        (AUTO_PIPELINE, "GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP", EMPTY_TABLE),
        (AUTO_PIPELINE, "WRITE_ALL_NON_ZERO_CLK_VHDL_FILES", noop),
        (SWEEP, "RUN_AS_WRITTEN_CHECKS", lambda *a: {}),
        (
            SWEEP,
            "GET_MAIN_INSTS_FOR_PATH_REPORT",
            lambda p, *a: {p.start_reg_name.split("/")[0]},
        ),
        (SWEEP, "WRITE_PIPELINE_PLACEMENT_TRACE", noop),
        (SWEEP, "WRITE_SWEEP_HISTORY", noop),
        (SWEEP, "SWEEP_HISTORY", {}),
        (SWEEP, "SWEEP_OUTCOMES", {}),
        (SWEEP, "SYNTHESIS_OBSERVATIONS", []),
        (SWEEP, "CARRIED_LOCKS", {}),
        (SWEEP, "PIPELINE_MIN_EFFORT", 0),
    ]
    with tempfile.TemporaryDirectory() as out, ExitStack() as stack:
        for module, name, value in patches + [
            (SYN, "SYN_OUTPUT_DIRECTORY", out),
            *extra,
        ]:
            stack.enter_context(patch.object(module, name, value))
        result = SWEEP.DO_PLANNED_THROUGHPUT_SWEEP(parser_state, params)
        backend.returned = SWEEP.IMPLEMENTATION_SIGNATURE(parser_state, result)
        return result
