"""Automatic pipelining: how a design's pipelines are represented and built.

See docs/AUTO_PIPELINE_DESIGN.md. This module owns:

- the pipeline representation: `TimingParams` (per-instance slices and IO
  register flags, total latency) and `MultiMainTimingParams`;
- the pipeline map (`GET_PIPELINE_MAP`) and slicing down the hierarchy,
  including writing the resulting VHDL entities and the pipelined VHDL
  architecture text (stages, stage registers, IO registers);
- the scheduler that places the registers of `latency=N` pipelines
  (`PipelineScheduler`);
- `AUTO_PIPELINE(...)` call sites: fixed `latency=` builds, constrained
  regions (`latency=` / `start_latency=` / `max_latency=`) enforced on sweep
  plans, and the `.latency` pin-and-confirm build loop;
- auto-pipelined RAMs: synchronous BRAM register placement and bank-tree
  candidates, measured through the same throughput sweep.

The search for good slices -- iterating synthesis toward a timing goal -- is
SWEEP.py; the synthesis runs and reports themselves are SYN.py.
"""

import bisect
import copy
from dataclasses import asdict, dataclass, replace
import json
import hashlib
import math
import os
import shutil
import sys
from collections import namedtuple
from pathlib import Path

import AUTO
import AUTO_MULTI_CYCLE
import LOGIC
import OPEN_TOOLS
import PYRTL
import RAW_VHDL
import SYN
import VHDL
from utilities import REPO_ABS_DIR


# Max total elaborate+synthesize passes of the AUTO_PIPELINE .latency
# pin-and-confirm loop in the pipelinec driver (Pypeline designs only):
# pass 1 discovers latencies with a full sweep; pass 2 re-elaborates with the
# real values and, with the previous pipelining pinned as seeds, needs only
# one confirmation synthesis. Passes beyond 2 happen only when a
# .latency-derived design change breaks timing under the pinned pipelining
# and the fallback sweep then lands on different latencies.
AUTO_PIPELINE_MAX_LATENCY_PASSES = 3
CURRENT_LATENCY_PASS = 1


# These are the parameters that describe how multiple pipelines are timed
class MultiMainTimingParams:
    def __init__(self):
        # Pipeline params
        self.TimingParamsLookupTable = {}
        # AUTO_MULTI_CYCLE canonical key -> multi-cycle count the throughput sweep is
        # currently constraining that path with (see MCP_EFFECTIVE_NCYCLES);
        # keys absent use the elaborated count
        self.auto_multi_cycle_ncycles = {}
        # TODO some kind of params for clock crossing

    def GET_HASH_EXT(self, parser_state):
        # Hash of each main's own hash ext, which (via
        # RECURSIVE_GET_IO_REGS_AND_NO_SUBMODULE_SLICES) covers the full
        # design content: descendant func names + io regs + slices. Content
        # awareness matters here: this hash names the multimain top synthesis
        # log, and an existing log is replayed instead of re-synthesizing --
        # a slices-only hash let the AUTO_PIPELINE pass-2 confirmation run
        # replay pass 1's log despite a resized (renamed) FIFO in the design.
        top_level_str = ""
        for main_func in sorted(parser_state.main_mhz.keys()):
            timing_params = self.TimingParamsLookupTable[main_func]
            hash_ext_i = timing_params.GET_HASH_EXT(
                self.TimingParamsLookupTable, parser_state
            )
            top_level_str += hash_ext_i
        # A sweep-chosen AUTO_MULTI_CYCLE count changes only the XDC, not any entity,
        # so it must enter the hash or a same-named log from another count
        # would be replayed. Counts equal to the elaborated ones add nothing:
        # every design without a sweep-raised AUTO_MULTI_CYCLE hashes as before.
        overrides = getattr(self, "auto_multi_cycle_ncycles", None)
        if overrides:
            elaborated = AUTO_MULTI_CYCLE.ELABORATED_AUTO_MULTI_CYCLE_NCYCLES(parser_state)
            changed = sorted(
                (key, n) for key, n in overrides.items() if elaborated.get(key) != n
            )
            if changed:
                top_level_str += "_auto_multi_cycle" + repr(changed)
        s = top_level_str
        hash_ext = "_" + ((hashlib.md5(s.encode("utf-8")).hexdigest())[0:8])
        # Side-record for name_index.log's PIPELINE VARIANTS section -- see
        # the matching comment in TimingParams.BUILD_HASH_EXT.
        hash_ext_info = getattr(parser_state, "pypeline_hash_ext_info", None)
        if hash_ext_info is None:
            hash_ext_info = {}
            parser_state.pypeline_hash_ext_info = hash_ext_info
        hash_ext_info.setdefault(
            hash_ext, ("<multimain top>", sorted(parser_state.main_mhz.keys()))
        )
        return hash_ext


# These are the parameters that describe how a pipeline should be formed
class TimingParams:
    def __init__(self, inst_name, logic):
        self.logic = logic
        self.inst_name = inst_name

        # Have the current params (slices) been fixed,
        # Default to fixed if known cant be sliced
        self.params_are_fixed = False
        # Params, private _ since cached
        self._slices = []  # Where a raw HDL leaf is split, as fractions of it (no submodules)
        # ??Maybe add flag for these fixed slices provide latency, dont rebuild? unecessary?
        self._has_input_regs = False
        self._has_output_regs = False

        # Sometimes slices are between submodules,
        # This can specify where a stage is artificially started by not allowing submodules to be instantiated even if driven in an early state
        # {local submodule instance: stage of this function it is held until}
        self._submodule_to_start_stage = {}
        # UNUSED FOR NOW
        # self.submodule_to_end_stage = {}
        # Stages this function has at least. Those past the last submodule hold
        # registers that no logic is left for.
        self._least_stages = 1

        # Cached stuff
        self.calcd_total_latency = None
        self.hash_ext = None
        # self.timing_report_stage_range = None

    def DEEPCOPY(self):
        rv = copy.copy(self)
        rv._slices = self._slices[:]  # COPY
        rv._submodule_to_start_stage = dict(self._submodule_to_start_stage)
        # Logic ok to be same obj
        # All others immut right now
        return rv

    def INVALIDATE_CACHE(self):
        self.calcd_total_latency = None
        self.hash_ext = None
        # self.timing_report_stage_range = None

    def IS_EMPTY(self):
        return (
            len(self._slices) == 0
            and not self._has_input_regs
            and not self._has_output_regs
            and not self._submodule_to_start_stage
            and self._least_stages <= 1
        )

    # I was dumb and used get latency all over
    # mAKE CACHED VERSION
    def GET_TOTAL_LATENCY(self, parser_state, TimingParamsLookupTable=None):
        if self.calcd_total_latency is None:
            self.calcd_total_latency = self.CALC_TOTAL_LATENCY(
                parser_state, TimingParamsLookupTable
            )
        return self.calcd_total_latency

    def GET_PIPELINE_LOGIC_ADDED_LATENCY(self, parser_state, TimingParamsLookupTable):
        total_latency = self.GET_TOTAL_LATENCY(parser_state, TimingParamsLookupTable)
        # Remove latency added by user
        if self.logic.func_name in parser_state.func_fixed_latency:
            fixed_latency = parser_state.func_fixed_latency[self.logic.func_name]
            if total_latency < fixed_latency:
                raise Exception(
                    f"{total_latency} latency function {self.logic.func_name} has fixed latency less? {fixed_latency}?"
                )
            total_latency = total_latency - fixed_latency
        pipeline_added_latency = total_latency
        if self._has_input_regs:
            if pipeline_added_latency == 0:
                raise Exception(
                    f"Zero latency function {self.logic.func_name} has input regs?"
                )
            pipeline_added_latency -= 1
        if self._has_output_regs:
            if pipeline_added_latency == 0:
                raise Exception(
                    "Zero latency function {self.logic.func_name} has output regs?"
                )
            pipeline_added_latency -= 1
        return pipeline_added_latency

    # Haha why uppercase everywhere ...
    def CALC_TOTAL_LATENCY(self, parser_state, TimingParamsLookupTable=None):
        # Use hard coded pipelined latency
        if self.logic.func_name in parser_state.func_fixed_latency:
            fixed_latency = parser_state.func_fixed_latency[self.logic.func_name]
            pipeline_latency = fixed_latency
        # C built in has multiple shared latencies based on where used
        elif len(self.logic.submodule_instances) <= 0 and self._least_stages <= 1:
            # Just pipeline slices
            pipeline_latency = len(self._slices)
        else:
            # If cant be sliced then latency must be zero right?
            if not self.logic.CAN_HAVE_ADDED_LATENCY(parser_state):
                if self._has_input_regs or self._has_output_regs:
                    raise Exception(
                        f"{self.logic.func_name} cannot have IO regs but has been given them!?"
                    )
                    # print("Bad io regs on non sliceable!")
                    # sys.exit(-1)
                return 0

            if TimingParamsLookupTable is None:
                print(
                    "Need TimingParamsLookupTable for non raw hdl latency",
                    self.logic.func_name,
                )
                print(0 / 0)
                sys.exit(-1)

            pipeline_map = GET_PIPELINE_MAP(
                self.inst_name, self.logic, parser_state, TimingParamsLookupTable
            )
            pipeline_latency = pipeline_map.num_stages - 1

        # Adjut latency for io regs
        latency = pipeline_latency
        if self._has_input_regs:
            latency += 1
        if self._has_output_regs:
            latency += 1

        return latency

    def RECURSIVE_GET_IO_REGS_AND_NO_SUBMODULE_SLICES(
        self, inst_name, Logic, TimingParamsLookupTable, parser_state
    ):
        # All modules include IO reg flags
        timing_params = TimingParamsLookupTable[inst_name]
        rv = (
            timing_params._has_input_regs,
            timing_params._has_output_regs,
        )
        if Logic.mcp_tuples:
            rv += (
                ("mcp", AUTO_MULTI_CYCLE.MCP_IMPLEMENTATION_VERSION,
                 tuple(sorted(Logic.mcp_tuples))),
            )
        # An entity with a RESET port holds its MAIN's reset policy's logic
        # (VHDL.GET_RESET_BLOCK_TEXT): one function reset under one MAIN and
        # not under another is two entities. Reset-free entities add nothing,
        # so their names do not change.
        if VHDL.LOGIC_NEEDS_RESET(inst_name, Logic, parser_state, TimingParamsLookupTable):
            rv += (
                ("reset", VHDL.RESET_IMPLEMENTATION_VERSION,
                 VHDL.GET_INST_RESET_POLICY(inst_name, parser_state)),
            )
        # Only lowest level raw VHDL modules with no submodules include slices
        if len(Logic.submodule_instances) > 0:
            # Not raw hdl, slices dont guarentee describe pipeline structure
            for submodule in sorted(
                Logic.submodule_instances
            ):  # MUST BE SORTED FOR CONSISTENT ORDER!
                sub_inst = inst_name + LOGIC.SUBMODULE_MARKER + submodule
                if sub_inst not in parser_state.LogicInstLookupTable:
                    print("Missing inst_name:", sub_inst)
                    print("has instances:")
                    for inst_i, logic_i in parser_state.LogicInstLookupTable.items():
                        print(inst_i)
                    print(0 / 0, flush=True)
                    sys.exit(-1)
                sub_logic = parser_state.LogicInstLookupTable[sub_inst]
                # Each child contributes its FUNC NAME alongside its subtree
                # tuple. Load-bearing, not informational: this tuple feeds
                # BUILD_HASH_EXT, whose hash names both written VHDL entity
                # files (VHDL.GET_ENTITY_NAME) and synthesis log files
                # (per-func and multimain top), and existing files short-cut
                # rewriting/re-synthesis. A rendered entity's CONTENT embeds
                # its children's entity names, and canonical func names encode
                # elaboration-time values (e.g. an AUTO_PIPELINE
                # .latency-derived FIFO depth) -- so identical slices with a
                # renamed descendant must hash differently, or stale pass-1
                # artifacts get served (the AUTO_PIPELINE pass-2 confirmation
                # replay + the shared wireguard GHDL "unit not found"
                # mixed-name failure). The module's OWN name is deliberately
                # NOT included: it already appears in every filename the hash
                # is combined with, and leaving leaf tuples unchanged keeps
                # previously cached leaf synthesis logs valid.
                rv += (
                    (
                        sub_logic.func_name,
                        self.RECURSIVE_GET_IO_REGS_AND_NO_SUBMODULE_SLICES(
                            sub_inst, sub_logic, TimingParamsLookupTable, parser_state
                        ),
                    ),
                )
        else:
            # Raw HDL
            rv += (tuple(timing_params._slices),)
        # Added only when set, so every other pipeline keeps its name
        if timing_params._submodule_to_start_stage:
            rv += (
                (
                    "start_stages",
                    tuple(sorted(timing_params._submodule_to_start_stage.items())),
                ),
            )
        if timing_params._least_stages > 1:
            rv += (("least_stages", timing_params._least_stages),)

        return rv

    # Hash ext only reflect raw hdl slices (better would be raw hdl bits per stage)
    def BUILD_HASH_EXT(self, inst_name, Logic, TimingParamsLookupTable, parser_state):
        # print("BUILD_HASH_EXT",Logic.func_name, flush=True)
        io_regs_and_slices_tup = self.RECURSIVE_GET_IO_REGS_AND_NO_SUBMODULE_SLICES(
            inst_name, Logic, TimingParamsLookupTable, parser_state
        )
        s = str(io_regs_and_slices_tup)
        full_hash = hashlib.md5(s.encode("utf-8")).hexdigest()
        hash_ext = (
            "_" + (full_hash[0:8])
        )  # 4 chars enough, no you dummy, lets hope 8 is
        # print(f"inst {inst_name} {full_hash} {hash_ext}")
        # Side-record what this hash_ext decodes to (func name + stage count)
        # for name_index.log's PIPELINE VARIANTS section -- generic names like
        # "decrypt_dataflow_decrypt_dataflow_0CLK_6f395802" otherwise carry no
        # decodable meaning for the hash suffix anywhere in the build's own
        # output. First writer wins (same hash_ext recomputed later is the
        # same content by construction). Lazily created so this works
        # identically for a plain C-frontend parser_state.
        hash_ext_info = getattr(parser_state, "pypeline_hash_ext_info", None)
        if hash_ext_info is None:
            hash_ext_info = {}
            parser_state.pypeline_hash_ext_info = hash_ext_info
        hash_ext_info.setdefault(hash_ext, (Logic.func_name, len(self._slices)))
        return hash_ext

    def GET_HASH_EXT(self, TimingParamsLookupTable, parser_state):
        if self.hash_ext is None:
            self.hash_ext = self.BUILD_HASH_EXT(
                self.inst_name, self.logic, TimingParamsLookupTable, parser_state
            )

        return self.hash_ext

    def SET_SLICES(self, value):
        if value != self._slices:
            self._slices = value[:]
            self.INVALIDATE_CACHE()

    def SET_SUBMODULE_START_STAGES(self, start_stages):
        """Hold each submodule in {local instance: stage} until that stage."""
        if start_stages != self._submodule_to_start_stage:
            self._submodule_to_start_stage = dict(start_stages)
            self.INVALIDATE_CACHE()

    def SET_LEAST_STAGES(self, num_stages):
        if num_stages != self._least_stages:
            self._least_stages = num_stages
            self.INVALIDATE_CACHE()

    def SET_HAS_IN_REGS(self, value):
        if value != self._has_input_regs:
            self._has_input_regs = value
            self.INVALIDATE_CACHE()

    def SET_HAS_OUT_REGS(self, value):
        if value != self._has_output_regs:
            self._has_output_regs = value
            self.INVALIDATE_CACHE()

    def GET_SUBMODULE_LATENCY(
        self, submodule_inst_name, parser_state, TimingParamsLookupTable
    ):
        # Auto-pipelined submodules report themselves as zero latency like regular comb logic funcs
        sub_inst = LOGIC.LEAF_NAME(submodule_inst_name)
        if sub_inst in self.logic.sub_inst_to_auto_pipeline_latency or sub_inst in getattr(
            self.logic, "submodule_latencies_are_self_timed", ()
        ):
            return 0
        submodule_timing_params = TimingParamsLookupTable[submodule_inst_name]
        return submodule_timing_params.GET_TOTAL_LATENCY(
            parser_state, TimingParamsLookupTable
        )


def DEL_PIPELINE_CACHES():
    global _GET_ZERO_CLK_HASH_EXT_LOOKUP_cache
    global _FUNC_SUBTREE_HAS_AUTO_PIPELINE_cache
    # global _GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP_cache

    _GET_ZERO_CLK_HASH_EXT_LOOKUP_cache = {}
    _FUNC_SUBTREE_HAS_AUTO_PIPELINE_cache = {}
    # Func-name keyed maps referencing Logic objects: a re-parse (AUTO_PIPELINE
    # pass 2) rebuilds same-named funcs as fresh objects, so entries would be
    # stale (see GET_ZERO_ADDED_CLKS_PIPELINE_MAP's identity check).
    _GET_ZERO_ADDED_CLKS_PIPELINE_MAP_cache.clear()


# (func name, its instance's reset policy) -> the entity hash ext of the
# function at zero added clocks (GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP):
# the hash depends on the policy (RECURSIVE_GET_IO_REGS_AND_NO_SUBMODULE_SLICES)
_GET_ZERO_CLK_HASH_EXT_LOOKUP_cache = {}


_GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP_cache = {}


def COPY_TIMING_PARAMS_LOOKUP(timing_params_lookup):
    """An independent copy of an instance -> TimingParams table that shares
    the Logic objects (TimingParams.DEEPCOPY). copy.deepcopy duplicates Logic
    graphs: a per-instance copy gives every instance its own Logic (about
    30 KB and 14 ms each on the Poly1305 body), and a later snapshot of that
    table copies them all again."""
    return {inst: params.DEEPCOPY() for inst, params in timing_params_lookup.items()}


def DEL_ZERO_ADDED_CLKS_TIMING_PARAMS_CACHE():
    """Clear the zero-added-clocks TimingParams cache. Not part of DEL_PIPELINE_CACHES:
    re-parses (PY_TO_LOGIC) clear it because its TimingParams hold references to the
    previous parse's Logic objects."""
    _GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP_cache.clear()


def GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state):
    # Cached?
    # print("GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP")
    cache_key = str(sorted(set(parser_state.LogicInstLookupTable.keys())))
    if cache_key in _GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP_cache:
        return COPY_TIMING_PARAMS_LOOKUP(
            _GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP_cache[cache_key]
        )

    # Create empty lookup
    ZeroAddedClocksTimingParamsLookupTable = {}
    for logic_inst_name in parser_state.LogicInstLookupTable:
        logic_i = parser_state.LogicInstLookupTable[logic_inst_name]
        timing_params_i = TimingParams(logic_inst_name, logic_i)
        ZeroAddedClocksTimingParamsLookupTable[logic_inst_name] = timing_params_i

    # Calc cached params so they are in cache
    bad_fixed_latency_when_cant_slice_func_names = set()
    for logic_inst_name in parser_state.LogicInstLookupTable:
        logic_i = parser_state.LogicInstLookupTable[logic_inst_name]
        timing_params_i = ZeroAddedClocksTimingParamsLookupTable[logic_inst_name]
        # Sanity check functions that can't be sliced arent showing up with slices/latency in them
        pipeline_added_latency = timing_params_i.GET_PIPELINE_LOGIC_ADDED_LATENCY(
            parser_state, ZeroAddedClocksTimingParamsLookupTable
        )
        if logic_i.func_name not in bad_fixed_latency_when_cant_slice_func_names:
            if (pipeline_added_latency > 0) and not logic_i.CAN_HAVE_ADDED_LATENCY(
                parser_state
            ):
                print(
                    "Error: Zero latency static stateful function",
                    logic_i.func_name,
                    "actually describes a pipeline of non-zero latency/depth. (",
                    pipeline_added_latency + 1,
                    "stages total)",
                )
                bad_fixed_latency_when_cant_slice_func_names.add(logic_i.func_name)
        # Write cache
        hash_key = (
            logic_i.func_name,
            VHDL.GET_INST_RESET_POLICY(logic_inst_name, parser_state),
        )
        if hash_key in _GET_ZERO_CLK_HASH_EXT_LOOKUP_cache:
            timing_params_i.hash_ext = _GET_ZERO_CLK_HASH_EXT_LOOKUP_cache[hash_key]
        else:
            _GET_ZERO_CLK_HASH_EXT_LOOKUP_cache[hash_key] = (
                timing_params_i.GET_HASH_EXT(
                    ZeroAddedClocksTimingParamsLookupTable, parser_state
                )
            )
    if len(bad_fixed_latency_when_cant_slice_func_names) > 0:
        print(
            """Modify one or more of the above functions:
Remove FUNC_LATENCY pragmas specifying fixed pipeline latencies.
OR
Remove stateful static local variables to allow pipelining."""
        )
        raise Exception("Resolve the above unexpected added pipeline latency errors.")

    _GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP_cache[cache_key] = (
        ZeroAddedClocksTimingParamsLookupTable
    )
    return ZeroAddedClocksTimingParamsLookupTable


_GET_ZERO_ADDED_CLKS_PIPELINE_MAP_cache = {}


def GET_ZERO_ADDED_CLKS_PIPELINE_MAP(inst_name, Logic, parser_state, write_files=True):
    key = Logic.func_name

    # Try cache. A same-named entry built against a DIFFERENT Logic object is
    # simply stale (an AUTO_PIPELINE pass-2 re-parse rebuilds same-named funcs
    # as fresh objects): invalidate and rebuild below. (This used to print
    # "Zero clock cache no mactho" and call sys.exit(-1) -- which a
    # surrounding bare except accidentally swallowed, making it noisy
    # dead code.)
    rv = _GET_ZERO_ADDED_CLKS_PIPELINE_MAP_cache.get(key)
    if rv is not None:
        if rv.logic is Logic:
            return rv
        del _GET_ZERO_ADDED_CLKS_PIPELINE_MAP_cache[key]

    has_delay = True
    # Only need to check submodules, not self
    for sub_inst in Logic.submodule_instances:
        func_name = Logic.submodule_instances[sub_inst]
        sub_func_logic = parser_state.FuncLogicLookupTable[func_name]
        if sub_func_logic.delay is None:
            print(Logic.func_name, "/", sub_func_logic.func_name)
            has_delay = False
            break
    if not has_delay:
        raise Exception("Can't get zero clock pipeline map without delay?")

    # Populate table as all 0 added clks
    ZeroAddedClocksLogicInst2TimingParams = GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(
        parser_state
    )

    # Get params for this logic
    # print "Logic.func_name",Logic.func_name

    # Get pipeline map
    zero_added_clks_pipeline_map = GET_PIPELINE_MAP(
        inst_name, Logic, parser_state, ZeroAddedClocksLogicInst2TimingParams
    )

    # Only cache if has delay
    # zero_added_clks_pipeline_map.logic.delay is not None and  Dont need to check self, only submodules
    if zero_added_clks_pipeline_map.zero_clk_max_delay is not None:
        _GET_ZERO_ADDED_CLKS_PIPELINE_MAP_cache[key] = zero_added_clks_pipeline_map
    else:
        # Sanity?
        if has_delay:
            # Seems to early catch designs optimizing away
            raise Exception(
                f"It looks like the function {zero_added_clks_pipeline_map.logic.func_name} reduces to constants/wires in an unexpected way? Missing '#pragma FUNC_WIRES {zero_added_clks_pipeline_map.logic.func_name}' ? "
            )

    return zero_added_clks_pipeline_map


class SubmoduleLevelInfo:
    def __init__(self, level_num):
        self.level_num = level_num

        # Starts with wires driving other wires
        self.driver_driven_wire_pairs = []
        # Ends with submodule logic connections
        self.submodule_insts = []

    def IS_EMPTY(self):
        return (
            len(self.driver_driven_wire_pairs) == 0 and len(self.submodule_insts) == 0
        )


class StageInfo:
    def __init__(self, stage_num):
        self.stage_num = stage_num

        # Submodule output wires first
        self.submodule_output_ports = []
        # Then sequence of per submodule level information
        self.submodule_level_infos = []


# This started off as just code writing VHDL
# Then the logic of how the VHDL was written was highjacked for latency calculation
# Then latency calculations were highjacked for logic delay calculations
class PipelineMap:
    def __init__(self, logic):
        self.logic = logic
        # Any logic will have
        self.num_stages = 1  # Comb logic
        # New per stage info class
        self.stage_infos = []

        # Wires and submodules of const network like another pipeline stage outside pipeline
        self.const_network_stage_info = None  # StageInfo
        # Helper list of wires part of const network just used during prop processes
        self.const_network_wire_to_upstream_vars = {}

        # Read only global wires (might be volatile or not)
        self.read_only_global_network_stage_info = None
        self.read_only_global_network_wire_to_upstream_vars = {}

        # DELAY STUFF ONLY MAKES SENSE TO TALK ABOUT WHEN:
        # - 0 CLKS
        # - >0 delay submodules
        #  ITS NOT CLEAR HOW SLICES ACTUALLY DISTRIBUTE DELAY
        #  Ex. 1 ns split 2 equal clks?
        #    0.3 | 0.3 | 0.3  ?
        #    0   |  1  |  0   ?   Some raw VHDL is like this
        # Also once you are doing fractional stuff you might as well be doing delay ns
        # Doing slicing for multiple clocks shouldnt require multi clk pipeline maps anyway right?
        # HELP ME
        self.zero_clk_per_delay_submodules_map = {}  # dict[delay_offset] => [submodules,at,offset]
        self.zero_clk_submodule_start_offset = {}  # dict[submodule_inst] = start_offset  # In delay units
        self.zero_clk_submodule_end_offset = {}  # dict[submodule_inst] => end_offset # In delay units
        self.zero_clk_max_delay = None


rf"""
___          ___     __   __   ___  __       . ___ 
 |  |  |\/| |__     |  \ /  \ |__  /__` |\ | '  |  
 |  |  |  | |___    |__/ \__/ |___ .__/ | \|    |  
                                                   
 ___        __  ___              ___       ___     
|__  \_/ | /__`  |     | |\ |     |  |__| |__      
|___ / \ | .__/  |     | | \|     |  |  | |___     
                                                   
 __        __   ___        ___      ___            
|__)  /\  /__` |__   |\/| |__  |\ |  |             
|__) /~~\ .__/ |___  |  | |___ | \|  |             
"""


def IS_WRITTEN_WHOLE(logic, parser_state):
    """True if a function's VHDL has no submodules to place in stages: it is raw
    HDL, VHDL text, a black box or a vendor primitive."""
    return (
        LOGIC.LOGIC_IS_RAW_HDL(logic, parser_state)
        or logic.is_vhdl_func
        or logic.is_vhdl_expr
        or logic.vhdl_module_text is not None
        or logic.func_name in parser_state.func_marked_blackbox
        or SYN.FUNC_IS_PRIMITIVE(logic.func_name, parser_state)
    )


# So for ~now the answer is yes, forever
def GET_PIPELINE_MAP(inst_name, logic, parser_state, TimingParamsLookupTable):
    # FORGIVE ME (for this hacked custom graph breadth first thing w/ delays + multiple stages) - never
    LogicInstLookupTable = parser_state.LogicInstLookupTable
    timing_params = TimingParamsLookupTable[inst_name]
    rv = PipelineMap(logic)

    # Non submodule modules like dont need this
    # Dont check just dont call this func in that case?
    if IS_WRITTEN_WHOLE(logic, parser_state):
        return rv

    print_debug = False
    bad_inf_loop = False
    if print_debug:
        print(
            "==============================Getting pipeline map======================================="
        )
        print("GET_PIPELINE_MAP:")
        print("inst_name", inst_name)
        print("logic.func_name", logic.func_name)
        # print "logic.submodule_instances:",logic.submodule_instances

    # Delay stuff was hacked into here and only works for combinatorial logic
    est_total_latency = None
    has_delay = True
    # Only need to check submodules, not self
    for sub_inst in logic.submodule_instances:
        func_name = logic.submodule_instances[sub_inst]
        sub_func_logic = parser_state.FuncLogicLookupTable[func_name]
        if sub_func_logic.delay is None:
            if print_debug:
                print("Submodule", sub_inst, "has None delay")
            has_delay = False
            break

    if print_debug:
        print("timing_params._slices", timing_params._slices)
        print("has_delay", has_delay)

    # Keep track of submodules whos inputs are fully driven
    fully_driven_submodule_inst_2_logic = {}
    # And keep track of which submodules remain
    # as to not keep looping over all submodules (sloo)
    not_fully_driven_submodules = set(logic.submodule_instances.keys())

    # Upon writing a submodule do not
    # add output wire (and driven by output wires) to wires_driven_so_far
    # Intead delay them for N clocks as counted by the clock loop
    #   "Let's pretend we don't exist. Lets pretend we're in Antarctica" - Of Montreal
    wire_to_remaining_clks_before_driven = {}
    # All wires start with invalid latency as to not write them too soon
    for wire in sorted(logic.wires):
        wire_to_remaining_clks_before_driven[wire] = -1

    # Bound on latency for sanity - this isnt used is it?
    if est_total_latency is not None:
        max_possible_latency = est_total_latency
        max_possible_latency_with_extra = max_possible_latency + 2

    # To keep track of 'execution order' do this stupid thing:
    # Keep a list of wires that are have been driven so far
    # Search this list to filter which submodules are in each level
    # Replaced wires_driven_so_far
    wires_driven_by_so_far = {}  # driven wire -> driving wire

    # Readiness worklist bookkeeping. Initialized after constant/read-only
    # network propagation so already-scheduled nodes are excluded from it.
    submodule_waiters_by_wire = None
    submodule_missing_input_count = None
    submodules_ready = None

    def RECORD_DRIVEN_BY(driving_wire, driven_wire_or_wires):
        if type(driven_wire_or_wires) is list:
            driven_wires = driven_wire_or_wires
        elif type(driven_wire_or_wires) is set:
            # Set iteration changes across Python processes.  This order is
            # carried into PipelineMap and eventually VHDL statement order,
            # so stabilize graph frontiers before traversing them.
            driven_wires = sorted(driven_wire_or_wires)
        else:
            driven_wires = [driven_wire_or_wires]
        for driven_wire in driven_wires:
            was_newly_driven = driven_wire not in wires_driven_by_so_far
            wires_driven_by_so_far[driven_wire] = driving_wire
            # Also set clks? Seems right?
            wire_to_remaining_clks_before_driven[driven_wire] = 0
            if was_newly_driven and submodule_waiters_by_wire is not None:
                for waiting_submodule in submodule_waiters_by_wire.pop(driven_wire, ()):
                    submodule_missing_input_count[waiting_submodule] -= 1
                    if submodule_missing_input_count[waiting_submodule] == 0:
                        submodules_ready.add(waiting_submodule)

    # Some wires are driven to start with
    RECORD_DRIVEN_BY(None, logic.inputs)
    RECORD_DRIVEN_BY(None, LOGIC.CLOCK_ENABLE_NAME)
    RECORD_DRIVEN_BY(None, set(logic.state_regs.keys()))
    RECORD_DRIVEN_BY(None, sorted(logic.feedback_vars))

    # Keep track of delay offset when wire is driven
    # ONLY MAKES SENSE FOR 0 CLK RIGHT NOW
    delay_offset_when_driven = {}
    for wire_driven_so_far in list(wires_driven_by_so_far.keys()):
        delay_offset_when_driven[wire_driven_so_far] = (
            0  # Is per stage value but we know is start of stage 0
        )

    # Start with wires that have drivers
    last_wires_starting_level = None
    wires_starting_level = list(wires_driven_by_so_far.keys())[:]
    next_wires_to_follow = []

    # Special handling of wires not directly in pipeline:

    # Propagate network across wires until reaching submodule inputs
    # Append wire driver pairs to submodule_level_info
    # Return submodules reached by wire
    def propagate_wire(
        wire_to_follow,
        upstream_vars,
        submodule_level_info,
        network_wire_to_upstream_vars,
    ):
        if wire_to_follow not in network_wire_to_upstream_vars:
            network_wire_to_upstream_vars[wire_to_follow] = set()
        network_wire_to_upstream_vars[wire_to_follow] |= upstream_vars
        submodules_reached = set()
        # Submodule input port finishes level
        is_submodule_input = False
        if LOGIC.WIRE_IS_SUBMODULE_PORT(wire_to_follow, logic):
            sub_toks = wire_to_follow.split(LOGIC.SUBMODULE_MARKER)
            submodule_inst = sub_toks[0]
            sub_func_name = logic.submodule_instances[submodule_inst]
            sub_logic = parser_state.FuncLogicLookupTable[sub_func_name]
            sub_port_name = sub_toks[1]
            if sub_port_name in sub_logic.inputs:
                is_submodule_input = True
            if sub_port_name in sub_logic.outputs:
                RECORD_DRIVEN_BY(None, wire_to_follow)
        if is_submodule_input:
            sub_toks = wire_to_follow.split(LOGIC.SUBMODULE_MARKER)
            submodule_inst = sub_toks[0]
            submodules_reached.add(submodule_inst)
        else:
            # Otherwise keep following connected wires
            driven_wires = []
            if wire_to_follow in logic.wire_drives:
                driven_wires = sorted(logic.wire_drives[wire_to_follow])
            for driven_wire in driven_wires:
                RECORD_DRIVEN_BY(wire_to_follow, driven_wire)
                submodule_level_info.driver_driven_wire_pairs.append(
                    (wire_to_follow, driven_wire)
                )
                submodules_reached |= propagate_wire(
                    driven_wire,
                    upstream_vars,
                    submodule_level_info,
                    network_wire_to_upstream_vars,
                )
        return submodules_reached

    # Single submodule level of network propagation
    # Fucky since essentially can start with upstream root wires or following modules...
    # Return updated stage_info with new submodule level and return all_in_network_sub_insts_reached
    def propagate_submodule_level(
        things_to_follow,
        things_are_upstream_vars_not_submodules,
        submodule_level_num,
        stage_info,
        network_wire_to_upstream_vars,
    ):
        submodule_level_info = SubmoduleLevelInfo(submodule_level_num)
        # Upstreams vars for these wires depend on if starting off with wires or following submodules
        wire_to_upstream_vars = {}
        if things_are_upstream_vars_not_submodules:
            wires_to_follow = sorted(things_to_follow)
            for wire_to_follow in wires_to_follow:
                # Follow wires marking as mark of network to submodules
                upstream_vars = set([wire_to_follow])
                wire_to_upstream_vars[wire_to_follow] = upstream_vars
        else:
            submodules_to_follow_outputs = things_to_follow
            # Follow submodule outputs adding to wires_to_follow
            wires_to_follow = set()
            for sub_inst_reached in sorted(submodules_to_follow_outputs):
                sub_func_name = logic.submodule_instances[sub_inst_reached]
                sub_logic = parser_state.FuncLogicLookupTable[sub_func_name]
                # Known that this func has all inputs fully driven by network in prev sub level
                # And module can be instantiated in separate network
                prev_submodule_level_info = stage_info.submodule_level_infos[-1]
                prev_submodule_level_info.submodule_insts.append(sub_inst_reached)
                fully_driven_submodule_inst_2_logic[sub_inst_reached] = sub_logic
                not_fully_driven_submodules.remove(sub_inst_reached)
                # Set upstream vars for this output wire to be
                # everything that occurs across inputs
                input_upstream_vars = set()
                if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(sub_logic, parser_state):
                    input_wire = (
                        sub_inst_reached
                        + LOGIC.SUBMODULE_MARKER
                        + LOGIC.CLOCK_ENABLE_NAME
                    )
                    if input_wire in network_wire_to_upstream_vars:
                        input_upstream_vars |= network_wire_to_upstream_vars[input_wire]
                for input_port in sub_logic.inputs:
                    input_wire = (
                        sub_inst_reached + LOGIC.SUBMODULE_MARKER + input_port
                    )
                    input_upstream_vars |= network_wire_to_upstream_vars[input_wire]
                for output_port in sub_logic.outputs:
                    output_wire = (
                        sub_inst_reached + LOGIC.SUBMODULE_MARKER + output_port
                    )
                    wires_to_follow.add(output_wire)
                    wire_to_upstream_vars[output_wire] = input_upstream_vars
        # Follow each wire with associated upstream vars to more submodules
        all_in_network_sub_insts_reached = set()
        for wire_to_follow in sorted(wires_to_follow):
            upstream_vars = wire_to_upstream_vars[wire_to_follow]
            sub_insts_reached = propagate_wire(
                wire_to_follow,
                upstream_vars,
                submodule_level_info,
                network_wire_to_upstream_vars,
            )
            # Are all submodule inputs part of network?
            for sub_inst_reached in sorted(sub_insts_reached):
                if sub_inst_reached in all_in_network_sub_insts_reached:
                    continue
                sub_func_name = logic.submodule_instances[sub_inst_reached]
                sub_logic = parser_state.FuncLogicLookupTable[sub_func_name]
                all_inputs_in_network = True
                for input_port in sub_logic.inputs:
                    input_wire = (
                        sub_inst_reached + LOGIC.SUBMODULE_MARKER + input_port
                    )
                    if input_wire not in network_wire_to_upstream_vars.keys():
                        all_inputs_in_network = False
                        break
                if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(sub_logic, parser_state):
                    input_wire = (
                        sub_inst_reached
                        + LOGIC.SUBMODULE_MARKER
                        + LOGIC.CLOCK_ENABLE_NAME
                    )
                    if input_wire not in network_wire_to_upstream_vars.keys():
                        all_inputs_in_network = False
                if all_inputs_in_network:
                    all_in_network_sub_insts_reached.add(sub_inst_reached)
        # Update and return where ended up
        stage_info.submodule_level_infos.append(submodule_level_info)
        return all_in_network_sub_insts_reached

    # Constant network propagation starts at user constant literals like '2'
    things_to_follow = set()
    for wire in sorted(logic.wires):
        if LOGIC.WIRE_IS_CONSTANT(wire):
            RECORD_DRIVEN_BY(None, wire)
            things_to_follow.add(wire)
    if len(things_to_follow) > 0:
        rv.const_network_stage_info = StageInfo(0)
    submodule_level = 0
    while len(things_to_follow) > 0:
        things_are_upstream_vars_not_submodules = submodule_level == 0
        all_in_network_sub_insts_reached = propagate_submodule_level(
            things_to_follow,
            things_are_upstream_vars_not_submodules,
            submodule_level,
            rv.const_network_stage_info,
            rv.const_network_wire_to_upstream_vars,
        )
        submodule_level += 1
        # Conditionally set submodule outputs as next wires to follow
        things_to_follow = set()
        for sub_inst_reached in sorted(all_in_network_sub_insts_reached):
            sub_func_name = logic.submodule_instances[sub_inst_reached]
            sub_logic = parser_state.FuncLogicLookupTable[sub_func_name]
            # Is this logic something constants propagate over?
            # Any pure function without state should work
            # Use clock/enable? check?
            if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(sub_logic, parser_state):
                continue
            things_to_follow.add(sub_inst_reached)

    # Do read_only_global_wires (non volatile) network prop
    # Starts from read only wires
    things_to_follow = set(logic.read_only_global_wires.keys())
    RECORD_DRIVEN_BY(None, set(logic.read_only_global_wires.keys()))
    if len(things_to_follow) > 0:
        rv.read_only_global_network_stage_info = StageInfo(0)
        # And also includes constant network but does not include its upstream vars/wires - just that is in network
        for const_network_wire in rv.const_network_wire_to_upstream_vars:
            if (
                const_network_wire
                not in rv.read_only_global_network_wire_to_upstream_vars
            ):
                rv.read_only_global_network_wire_to_upstream_vars[
                    const_network_wire
                ] = set()
    submodule_level = 0
    while len(things_to_follow) > 0:
        things_are_upstream_vars_not_submodules = submodule_level == 0
        all_in_network_sub_insts_reached = propagate_submodule_level(
            things_to_follow,
            things_are_upstream_vars_not_submodules,
            submodule_level,
            rv.read_only_global_network_stage_info,
            rv.read_only_global_network_wire_to_upstream_vars,
        )
        submodule_level += 1
        # Conditionally set submodule outputs as next wires to follow
        things_to_follow = set()
        for sub_inst_reached in sorted(all_in_network_sub_insts_reached):
            sub_func_name = logic.submodule_instances[sub_inst_reached]
            sub_logic = parser_state.FuncLogicLookupTable[sub_func_name]
            # Is this logic something non vol read only globals propagate over?
            if not SYN.LOGIC_IS_ZERO_DELAY(sub_logic, parser_state, True):
                continue
            things_to_follow.add(sub_inst_reached)

    # Wires that must be driven before a submodule can be used:
    # CLOCK ENABLE (if needed) + INPUTS. The one readiness definition shared by
    # the worklist and the per level check below.
    def SUBMODULE_PREREQUISITE_WIRES(submodule_inst):
        submodule_inst_name = inst_name + LOGIC.SUBMODULE_MARKER + submodule_inst
        submodule_logic = parser_state.LogicInstLookupTable[submodule_inst_name]
        prerequisite_wires = []
        if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(submodule_logic, parser_state):
            ce_wire = (
                submodule_inst + LOGIC.SUBMODULE_MARKER + LOGIC.CLOCK_ENABLE_NAME
            )
            prerequisite_wires.append(logic.wire_driven_by[ce_wire])
        for input_port_name in submodule_logic.inputs:
            prerequisite_wires.append(
                LOGIC.GET_SUBMODULE_INPUT_PORT_DRIVING_WIRE(
                    logic, submodule_inst, input_port_name
                )
            )
        return prerequisite_wires

    # Do not rediscover readiness by rescanning every remaining submodule on
    # every logic level. Build the dependency frontier once, then let
    # RECORD_DRIVEN_BY advance only affected nodes.
    submodule_waiters_by_wire = {}
    submodule_missing_input_count = {}
    submodules_ready = set()
    for submodule_inst in sorted(not_fully_driven_submodules):
        missing_wires = {
            wire
            for wire in SUBMODULE_PREREQUISITE_WIRES(submodule_inst)
            if wire not in wires_driven_by_so_far
        }
        submodule_missing_input_count[submodule_inst] = len(missing_wires)
        if len(missing_wires) == 0:
            submodules_ready.add(submodule_inst)
        else:
            for wire in missing_wires:
                submodule_waiters_by_wire.setdefault(wire, set()).add(submodule_inst)
    # Likewise do not rescan every wire's remaining clocks on every level:
    # submodule output wires are bucketed by the stage their latency elapses.
    wires_maturing_at_stage = {}  # stage num -> submodule output wires

    # Pipeline is done when
    def PIPELINE_DONE():
        # ALl outputs driven
        for output in logic.outputs:
            if (output not in wires_driven_by_so_far) or (
                wires_driven_by_so_far[output] is None
            ):
                if print_debug:
                    print("Pipeline not done, output seems never driven:", output)
                return False
            if print_debug:
                print("Output driven ", output, "<=", wires_driven_by_so_far[output])
        # Feedback wires
        for feedback_var in logic.feedback_vars:
            if (feedback_var not in wires_driven_by_so_far) or (
                wires_driven_by_so_far[feedback_var] is None
            ):
                if print_debug:
                    print("Pipeline not done, feedback var seems never driven:", feedback_var)
                return False
            if print_debug:
                print(
                    "Feedback var driven ",
                    feedback_var,
                    "<=",
                    wires_driven_by_so_far[feedback_var],
                )
        # ALl globals driven
        for state_reg in logic.state_regs:
            if logic.state_regs[state_reg].is_volatile == False:
                if (state_reg not in wires_driven_by_so_far) or (
                    wires_driven_by_so_far[state_reg] is None
                ):
                    # A reg with no wire_driven_by entry was never written: it holds its
                    # value via REG_VAR (VHDL emits REG_COMB_x <= REG_VAR_x := x).
                    # This is valid hardware (read-only init-value register); skip it.
                    if state_reg not in logic.wire_driven_by:
                        if print_debug:
                            print("Register holds value (never written):", state_reg)
                        continue
                    if print_debug:
                        print("Pipeline not done, state_reg seems never driven:", state_reg)
                    return False
                if print_debug:
                    print(
                        "state_reg driven ",
                        state_reg,
                        "<=",
                        wires_driven_by_so_far[state_reg],
                    )
        # All write only global var wires
        for global_wire in logic.write_only_global_wires:
            if (global_wire not in wires_driven_by_so_far) or (
                wires_driven_by_so_far[global_wire] is None
            ):
                if print_debug:
                    print("Pipeline not done, write only global seems never driven:", global_wire)
                return False
            if print_debug:
                print(
                    "Write only global driven ",
                    global_wire,
                    "<=",
                    wires_driven_by_so_far[global_wire],
                )
        # ALl voltatile globals driven
        # Some volatiles are read only - ex. valid indicator bit
        # And thus are never driven
        # Allow a volatile global wire not to be driven if logic says it is undriven
        for state_reg in logic.state_regs:
            if logic.state_regs[state_reg].is_volatile:
                volatile_global_wire = state_reg
                if volatile_global_wire in logic.wire_driven_by:
                    # Has a driving wire so must be driven for func to be done
                    if (volatile_global_wire not in wires_driven_by_so_far) or (
                        wires_driven_by_so_far[volatile_global_wire] is None
                    ):
                        if print_debug:
                            print(
                                "Pipeline not done, volatile global seems never driven:",
                                volatile_global_wire,
                            )
                        return False
                if print_debug:
                    print(
                        "Volatile driven ",
                        volatile_global_wire,
                        "<=",
                        wires_driven_by_so_far[volatile_global_wire],
                    )

        # All other wires driven?
        for wire in logic.wires:
            if wire not in wires_driven_by_so_far and not logic.WIRE_ALLOW_NO_DRIVEN_BY(
                wire, parser_state.FuncLogicLookupTable
            ):
                if print_debug:
                    print("Pipeline not done, wire seems never driven:", wire)
                return False
            if print_debug:
                driven_by = None
                if wire in wires_driven_by_so_far:
                    driven_by = wires_driven_by_so_far[wire]
                print("Wire driven ", wire, "<=", driven_by)
        if print_debug:
            print("Pipeline stages done...")
        return True

    # WHILE LOOP FOR MULTI STAGE/CLK
    start_stages = timing_params._submodule_to_start_stage
    stage_num = 0
    stage_info = StageInfo(stage_num)
    rv.stage_infos.append(stage_info)
    # Above constant and global wire prop
    # means might be done pipeline before even a single iteration
    # of below while loop that increments stage_num, and then stage_num-1 is used for stage count
    least_stages = timing_params._least_stages
    if PIPELINE_DONE() and least_stages <= 1:
        stage_num = 1
    while not PIPELINE_DONE() or stage_num < least_stages:
        # Print stuff and set debug if obviously wrong
        if stage_num >= 5000:
            # Pipeline too long? Past hard coded limit probably...
            print("Pipelining is failing to construct inputs->stages->outputs...")
            print("for inst_name:", inst_name)
            bad_inf_loop = True
            print_debug = True
        if stage_num >= 5001:
            sys.exit(-1)
        if est_total_latency is not None:
            if stage_num >= max_possible_latency_with_extra:
                print("Something is wrong here, infinite loop probably...")
                print("for inst_name:", inst_name)
                # print 0/0
                sys.exit(-1)
            elif stage_num >= max_possible_latency + 1:
                bad_inf_loop = True
                print_debug = True
        if print_debug:
            print("STAGE NUM =", stage_num)

        submodule_level = 0
        # DO WHILE LOOP FOR PER COMB LOGIC SUBMODULE LEVELS
        while True:  # DO
            submodule_level_info = SubmoduleLevelInfo(submodule_level)
            # submodule_level_text = ""

            if print_debug:
                print("SUBMODULE LEVEL", submodule_level)

            #########################################################################################
            # THIS WHILE LOOP FOLLOWS WIRES TO SUBMODULES
            # (BEWARE!: NO SUBMODULES MAY BE FULLY DRIVEN DUE TO MULTI CLK LATENCY)
            # First follow wires to submodules
            # print "wires_driven_by_so_far",wires_driven_by_so_far
            # print "wires_starting_level",wires_starting_level
            wires_to_follow = wires_starting_level[:]
            while len(wires_to_follow) > 0:
                # Sort wires to follow for easy debug of duplicates
                wires_to_follow = sorted(wires_to_follow)
                for driving_wire in wires_to_follow:
                    if bad_inf_loop:
                        print("driving_wire", driving_wire)

                    # Record driving wire as being driven?
                    if driving_wire not in wires_driven_by_so_far:
                        # What drives the driving wire?
                        # Dont know driving wire?
                        driver_of_driver = None
                        if driving_wire in logic.wire_driven_by:
                            driver_of_driver = logic.wire_driven_by[driving_wire]
                        RECORD_DRIVEN_BY(driver_of_driver, driving_wire)

                    # If driving wire is submodule output
                    # Then connect module wire to write pipe
                    if LOGIC.WIRE_IS_SUBMODULE_PORT(
                        driving_wire, logic
                    ):  # is output checked next
                        sub_out_toks = driving_wire.split(LOGIC.SUBMODULE_MARKER)
                        submodule_inst = sub_out_toks[0]
                        output_port = sub_out_toks[1]
                        submodule_inst_name = (
                            inst_name + LOGIC.SUBMODULE_MARKER + submodule_inst
                        )
                        submodule_logic = parser_state.LogicInstLookupTable[
                            submodule_inst_name
                        ]
                        # Make sure is output
                        if output_port in submodule_logic.outputs:
                            # Zero latency special case already in write pipe
                            submodule_latency_from_container_logic = (
                                timing_params.GET_SUBMODULE_LATENCY(
                                    submodule_inst_name,
                                    parser_state,
                                    TimingParamsLookupTable,
                                )
                            )
                            if submodule_latency_from_container_logic > 0:
                                stage_info.submodule_output_ports.append(driving_wire)

                    # Loop over what this wire drives
                    if driving_wire in logic.wire_drives:
                        driven_wires = logic.wire_drives[driving_wire]
                        # Sort for easy debug
                        driven_wires = sorted(driven_wires)
                        if bad_inf_loop:
                            print("driven_wires", driven_wires)

                        # Handle each driven wire
                        for driven_wire in driven_wires:
                            if bad_inf_loop:
                                print("handling driven wire", driven_wire)

                            if driven_wire not in logic.wire_driven_by:
                                # In
                                print(
                                    "!!!!!!!!!!!! DANGLING LOGIC???????",
                                    driven_wire,
                                    "is not driven!?",
                                )
                                continue

                            # Add driven wire to wires driven so far
                            # Record driving this wire, at this logic level offset
                            if (driven_wire in wires_driven_by_so_far) and (
                                wires_driven_by_so_far[driven_wire] is not None
                            ):
                                # Already handled this wire
                                continue
                            RECORD_DRIVEN_BY(driving_wire, driven_wire)

                            # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ DELAY ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
                            if has_delay:
                                delay_offset_when_driven[driven_wire] = (
                                    delay_offset_when_driven[driving_wire]
                                )
                            # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

                            # Follow the driven wire unless its a submodule input port
                            # Submodules input ports is handled at hierarchy cross later - do nothing later
                            if not LOGIC.WIRE_IS_SUBMODULE_PORT(
                                driven_wire, logic
                            ):
                                # Record reaching another wire
                                next_wires_to_follow.append(driven_wire)

                            # Driving of vol wires is delayed to last stage and done manually in other vhdl
                            # do not record the final driving of vol wires
                            if (
                                driven_wire in logic.state_regs
                                and logic.state_regs[driven_wire].is_volatile
                            ):
                                continue

                            # Record wire pair for rendering in vhdl
                            submodule_level_info.driver_driven_wire_pairs.append(
                                (driving_wire, driven_wire)
                            )

                wires_to_follow = next_wires_to_follow[:]
                next_wires_to_follow = []

            #########################################################################################

            # \/\/\/\/\/\/\/\/\/\/\/\/\/\/\/ GET FULLY DRIVEN SUBMODULES TO POPULATE SUBMODULE LEVEL \/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/
            # Have followed this levels wires to submodules
            # We only want to consider the submodules whose inputs have all
            # been driven by now in clock cycle to keep execution order
            #   ALSO:
            #     Slicing between submodules is done via artificially delaying when submodules are instantiated/connected into later stages
            fully_driven_submodule_inst_this_level_2_logic = {}
            # Loop over the submodules whose last prerequisite wire was driven
            # since the previous level (woken by RECORD_DRIVEN_BY), except
            # those held until a later stage, which stay ready
            held_submodules = {
                submodule_inst
                for submodule_inst in submodules_ready
                if start_stages.get(submodule_inst, 0) > stage_num
            }
            not_fully_driven_submodules_iter = sorted(
                submodules_ready - held_submodules
            )
            submodules_ready.clear()
            submodules_ready.update(held_submodules)
            for submodule_inst in not_fully_driven_submodules_iter:
                submodule_inst_name = (
                    inst_name + LOGIC.SUBMODULE_MARKER + submodule_inst
                )
                submodule_logic = parser_state.LogicInstLookupTable[submodule_inst_name]
                # Check submodule signals that need to be driven before submodule can be used
                # CLOCK ENABLE + INPUTS
                submodule_input_port_driving_wires = SUBMODULE_PREREQUISITE_WIRES(
                    submodule_inst
                )
                # Worklist invariant: a candidate is never already scheduled and
                # has every prerequisite driven. A candidate dropped here would
                # never be woken again, so fail loudly instead.
                undriven_wires = [
                    wire
                    for wire in submodule_input_port_driving_wires
                    if wire not in wires_driven_by_so_far
                ]
                if (
                    submodule_inst in fully_driven_submodule_inst_2_logic
                    or len(undriven_wires) > 0
                ):
                    raise Exception(
                        f"Pipeline map worklist bug in {inst_name}: submodule "
                        f"{submodule_inst} became ready but is already scheduled "
                        f"or has undriven prerequisites {undriven_wires}"
                    )

                # All inputs are driven
                fully_driven_submodule_inst_2_logic[submodule_inst] = submodule_logic
                fully_driven_submodule_inst_this_level_2_logic[submodule_inst] = (
                    submodule_logic
                )
                not_fully_driven_submodules.remove(submodule_inst)
                if bad_inf_loop:
                    print("submodule", submodule_inst, "HAS ALL INPUTS DRIVEN")

                # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ DELAY ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
                if has_delay:
                    # Record delay offset as max of driving wires
                    # Do zero_clk_submodule_start_offset INPUT OFFSET as max of input wires
                    # Start with 0 since submodule can have no inputs and this no input port delay offset
                    input_port_delay_offsets = [0]
                    for (
                        submodule_input_port_driving_wire
                    ) in submodule_input_port_driving_wires:
                        # Some inputs might be constant, dont contribute to delay offset
                        # Some inputs might also be global read wires, similar no delay
                        if (
                            submodule_input_port_driving_wire
                            not in rv.const_network_wire_to_upstream_vars
                            and submodule_input_port_driving_wire
                            not in rv.read_only_global_network_wire_to_upstream_vars
                        ):
                            delay_offset = delay_offset_when_driven[
                                submodule_input_port_driving_wire
                            ]
                            input_port_delay_offsets.append(delay_offset)
                    max_input_port_delay_offset = max(input_port_delay_offsets)

                    # All submodules should be driven at some offset right?
                    # print "wires_driven_by_so_far",wires_driven_by_so_far
                    # print "delay_offset_when_driven",delay_offset_when_driven
                    rv.zero_clk_submodule_start_offset[submodule_inst] = (
                        max_input_port_delay_offset
                    )

                    # Do  delay starting at the input offset
                    # This delay_offset_when_driven value wont be used
                    # until the stage when the output wire is read
                    # So needs delay expected in last stage
                    submodule_timing_params = TimingParamsLookupTable[
                        submodule_inst_name
                    ]
                    submodule_delay = parser_state.LogicInstLookupTable[
                        submodule_inst_name
                    ].delay
                    # End offset is start offset plus delay
                    # Ex. 0 delay in offset 0
                    # Starts and ends in offset 0
                    # Ex. 1 delay unit in offset 0
                    # ALSO STARTS AND ENDS IN STAGE 0
                    if submodule_delay > 0:
                        abs_delay_end_offset = (
                            submodule_delay
                            + rv.zero_clk_submodule_start_offset[submodule_inst]
                            - 1
                        )
                    else:
                        abs_delay_end_offset = (
                            rv.zero_clk_submodule_start_offset[submodule_inst]
                        )
                    rv.zero_clk_submodule_end_offset[submodule_inst] = (
                        abs_delay_end_offset
                    )

                    # Do PARALLEL submodules map with start and end offsets from each stage
                    # Dont do for 0 delay submodules, ok fine
                    if submodule_delay > 0:
                        start_offset = rv.zero_clk_submodule_start_offset[
                            submodule_inst
                        ]
                        end_offset = rv.zero_clk_submodule_end_offset[
                            submodule_inst
                        ]
                        for abs_delay in range(start_offset, end_offset + 1):
                            if abs_delay < 0:
                                print("<0 delay offset?")
                                print(start_offset, end_offset)
                                print(delay_offset_when_driven)
                                sys.exit(-1)
                            # Submodule isnts
                            if (
                                abs_delay
                                not in rv.zero_clk_per_delay_submodules_map
                            ):
                                rv.zero_clk_per_delay_submodules_map[
                                    abs_delay
                                ] = []
                            if (
                                submodule_inst
                                not in rv.zero_clk_per_delay_submodules_map[
                                    abs_delay
                                ]
                            ):
                                rv.zero_clk_per_delay_submodules_map[
                                    abs_delay
                                ].append(submodule_inst)

                # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

            # print "got input driven submodules, wires_driven_by_so_far",wires_driven_by_so_far
            if bad_inf_loop:
                print(
                    "fully_driven_submodule_inst_this_level_2_logic",
                    fully_driven_submodule_inst_this_level_2_logic,
                )
            # /\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\/\

            # Im dumb
            submodule_level_iteration_has_submodules = (
                len(fully_driven_submodule_inst_this_level_2_logic) > 0
            )

            ################## INSTANTIATIONS + OUTPUT WIRES FROM SUBMODULE LEVEL ###################################
            # Get list of output wires for this all the submodules in this level
            # by writing submodule connections / entity connections
            for submodule_inst in fully_driven_submodule_inst_this_level_2_logic:
                submodule_inst_name = (
                    inst_name + LOGIC.SUBMODULE_MARKER + submodule_inst
                )
                submodule_logic = parser_state.LogicInstLookupTable[submodule_inst_name]

                # Use submodule logic to write vhdl
                submodule_level_info.submodule_insts.append(submodule_inst)

                # Get latency
                submodule_latency_from_container_logic = (
                    timing_params.GET_SUBMODULE_LATENCY(
                        submodule_inst_name, parser_state, TimingParamsLookupTable
                    )
                )
                # Add output wires of this submodule to wires driven so far after latency
                for output_port in submodule_logic.outputs:
                    # Construct the name of this wire in the original logic
                    submodule_output_wire = (
                        submodule_inst + LOGIC.SUBMODULE_MARKER + output_port
                    )
                    if bad_inf_loop:
                        print("following output", submodule_output_wire)
                    # Add this output port wire on the submodule after the latency of the submodule
                    if bad_inf_loop:
                        print("submodule_output_wire", submodule_output_wire)
                    wire_to_remaining_clks_before_driven[submodule_output_wire] = (
                        submodule_latency_from_container_logic
                    )
                    wires_maturing_at_stage.setdefault(
                        stage_num + submodule_latency_from_container_logic, []
                    ).append(submodule_output_wire)

                    # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ DELAY ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
                    # Set delay_offset_when_driven for this output wire
                    if has_delay:
                        # Set delay offset for this wire
                        submodule_delay = parser_state.LogicInstLookupTable[
                            submodule_inst_name
                        ].delay
                        abs_delay_offset = rv.zero_clk_submodule_end_offset[
                            submodule_inst
                        ]
                        delay_offset_when_driven[submodule_output_wire] = (
                            abs_delay_offset
                        )
                        # ONly +1 if delay > 0
                        if submodule_delay > 0:
                            delay_offset_when_driven[submodule_output_wire] += (
                                1  # "+1" Was seeing stacked parallel submodules where they dont exist
                            )
                    # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
            ####################################################################################################################

            # END
            # SUBMODULE
            # LEVEL
            # ITERATION

            # This ends one submodule level iteration
            # Record text from this iteration
            submodule_level_prepend_text = (
                "  " + " " + "-- SUBMODULE LEVEL " + str(submodule_level) + "\n"
            )
            if not submodule_level_info.IS_EMPTY():
                stage_info.submodule_level_infos.append(submodule_level_info)

            # Sometimes submodule levels iterations dont have submodules as we iterate driving wires / for multiple clks
            # Only update counters if was real submodule level with submodules
            if submodule_level_iteration_has_submodules:
                # Update counters
                submodule_level = submodule_level + 1
            # else:
            # print "NOT submodule_level_iteration_has_submodules, and that is weird?"
            # sys.exit(-1)

            # Wires starting next level IS wires whose latency has elapsed just now
            wires_starting_level = []
            # Also are added to wires driven so far
            # (done per submodule level iteration since ALSO DOES 0 CLK SUBMODULE OUTPUTS)
            # (only bucketed submodule outputs can newly reach 0 remaining clks)
            wires_ready_now = sorted(wires_maturing_at_stage.pop(stage_num, ()))
            for wire in wires_ready_now:
                if wire_to_remaining_clks_before_driven[wire] == 0:
                    if wire not in wires_driven_by_so_far:
                        if bad_inf_loop:
                            print("wire remaining clks done, is driven now", wire)

                        driving_wire = None
                        if wire in logic.wire_driven_by:
                            driving_wire = logic.wire_driven_by[wire]
                        RECORD_DRIVEN_BY(driving_wire, wire)
                        wires_starting_level.append(wire)

            # WHILE CHECK for when to stop try for submodule levels in this stage
            if not (len(wires_starting_level) > 0):
                # Break out of this loop trying to do submodule level iterations for this stage
                break
            else:
                # Record these last wires starting level and loop again
                # This is dumb and probably doesnt work?
                if last_wires_starting_level == wires_starting_level:
                    print("Same wires starting level?")
                    print(wires_starting_level)
                    # if print_debug:
                    sys.exit(-1)
                    # print_debug = True
                    # sys.exit(-1)
                else:
                    last_wires_starting_level = wires_starting_level[:]

        # PER CLOCK
        # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~ DELAY ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
        if has_delay:
            # Get max delay
            if len(list(rv.zero_clk_per_delay_submodules_map.keys())) == 0:
                if print_debug:
                    print("No submodules with delay")
                rv.zero_clk_max_delay = 0
            else:
                rv.zero_clk_max_delay = (
                    max(rv.zero_clk_per_delay_submodules_map.keys()) + 1
                )  # +1 since 0 indexed
        # ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

        # Nothing is ready and nothing matures in a later stage: no further
        # stage can make progress (every newly driven wire goes through
        # RECORD_DRIVEN_BY), so report what is stuck instead of spinning
        # toward the stage limit
        if (
            len(submodules_ready) == 0
            and len(wires_maturing_at_stage) == 0
            and not PIPELINE_DONE()
        ):
            stuck_lines = []
            for submodule_inst in sorted(not_fully_driven_submodules):
                undriven_wires = [
                    wire
                    for wire in SUBMODULE_PREREQUISITE_WIRES(submodule_inst)
                    if wire not in wires_driven_by_so_far
                ]
                stuck_lines.append(
                    f"  submodule {submodule_inst} waits on: "
                    + ", ".join(
                        wire
                        if logic.wire_driven_by.get(wire) is None
                        else f"{wire} (driven by {logic.wire_driven_by[wire]})"
                        for wire in undriven_wires
                    )
                )
            for wire in sorted(logic.wires):
                if wire not in wires_driven_by_so_far and not logic.WIRE_ALLOW_NO_DRIVEN_BY(
                    wire, parser_state.FuncLogicLookupTable
                ):
                    stuck_lines.append(f"  wire {wire} is never driven")
            max_lines = 20
            if len(stuck_lines) > max_lines:
                stuck_lines = stuck_lines[:max_lines] + [
                    f"  ... {len(stuck_lines) - max_lines} more"
                ]
            raise Exception(
                f"Cannot construct pipeline map for {inst_name} ({logic.func_name}): "
                f"no progress possible after stage {stage_num}\n" + "\n".join(stuck_lines)
            )

        # PER CLOCK decrement latencies
        if print_debug:
            print("Current stage info...", len(rv.stage_infos))
        stage_num = stage_num + 1
        stage_info = StageInfo(stage_num)
        rv.stage_infos.append(stage_info)
        for wire in wire_to_remaining_clks_before_driven:
            # if wire_to_remaining_clks_before_driven[wire] >= 0:
            wire_to_remaining_clks_before_driven[wire] = (
                wire_to_remaining_clks_before_driven[wire] - 1
            )

        # Output might be driven

        # For 0 clk global funcs, and no global funcs
        # the output is always driven in the last stage / stage zero
        # But for volatile globals the return value might be driven before
        # all of the other logic driving the volatiles is done
        num_volatiles = 0
        for state_reg in logic.state_regs:
            if logic.state_regs[state_reg].is_volatile:
                num_volatiles += 1
        if num_volatiles == 0:
            if est_total_latency is not None:
                # Sanity check that output is driven in last stage
                my_total_latency = stage_num - 1
                if PIPELINE_DONE() and (my_total_latency != est_total_latency):
                    print("Seems like pipeline is done before or after last stage?")
                    print(
                        "inst_name",
                        inst_name,
                        timing_params.GET_HASH_EXT(
                            TimingParamsLookupTable, parser_state
                        ),
                    )
                    print(
                        "est_total_latency",
                        est_total_latency,
                        "calculated total_latency",
                        my_total_latency,
                    )
                    print("timing_params._slices", timing_params._slices)
                    print(0 / 0)
                    sys.exit(-1)
                    print_debug = True

    # *************************** End of while loops *****************************************************#

    # Save number of stages using stage number counter
    rv.num_stages = stage_num
    my_total_latency = rv.num_stages - 1

    # Sanity check against estimate
    if est_total_latency is not None:
        if est_total_latency != my_total_latency:
            print("BUG IN PIPELINE MAP!")
            print(
                "inst_name",
                inst_name,
                timing_params.GET_HASH_EXT(TimingParamsLookupTable, parser_state),
            )
            print(
                "est_total_latency",
                est_total_latency,
                "calculated total_latency",
                my_total_latency,
            )
            print("timing_params._slices5", timing_params._slices)
            sys.exit(-1)

    if print_debug:
        print("Stage infos count:", len(rv.stage_infos))

    return rv


def ADDED_LATENCY_BLOCKER(inst_name, parser_state):
    """Return the instance that cannot absorb compiler-added latency, or None.

    Only a directly tagged AUTO_PIPELINE call decouples its caller. A tag
    deeper in the hierarchy permits traversal, not registers on the way to it.
    User fixed-latency/self-timed children do not authorize compiler latency.
    """
    current = inst_name
    while current:
        logic = parser_state.LogicInstLookupTable[current]
        if not logic.CAN_HAVE_ADDED_LATENCY(parser_state):
            return current
        parent = LOGIC.GET_CONTAINER_INST(current)
        if parent is None:
            return None
        parent_logic = parser_state.LogicInstLookupTable[parent]
        if LOGIC.LEAF_NAME(current) in getattr(
            parent_logic, "sub_inst_to_auto_pipeline_latency", {}
        ):
            return None
        current = parent
    return None


def DESCRIBE_ADDED_LATENCY_BLOCKER(inst, blocker, parser_state):
    """Return (short reason, source-located explanation) for a blocker.

    An instance that blocks itself keeps its own WHY_NOT_SLICEABLE reason, so
    soft-floor reasons (state_regs, fixed_latency, ...) stay soft."""
    import SWEEP
    import AUTO_MULTI_CYCLE

    logic = parser_state.LogicInstLookupTable[blocker]
    why = SWEEP.WHY_NOT_SLICEABLE(logic, parser_state)
    if blocker == inst:
        reason = why
        message = (
            f"{inst} ({logic.func_name}"
            f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, logic.func_name)}) "
            f"cannot hold added pipeline latency ({why})"
        )
    else:
        reason = f"inside_{why}_container"
        caller_kind = "stateful" if why in ("state_regs", "feedback_vars") else why.replace("_", " ")
        message = (
            f"{inst} is called from {caller_kind} caller {logic.func_name}"
            f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, logic.func_name)} ({blocker}), "
            "which cannot absorb added pipeline latency"
        )
    paths = AUTO_MULTI_CYCLE.DESCRIBE_MCP_PATHS(logic)
    if paths:
        message += (
            f"; holds multi-cycle path {paths}, whose logic stays combinational; "
            "only its cycle count relaxes timing"
        )
    return reason, message


def CHECK_ADDED_LATENCY_CONTEXT(inst_name, parser_state):
    """Reject physical pipeline registers whose caller would drop their latency."""
    blocker = ADDED_LATENCY_BLOCKER(inst_name, parser_state)
    if blocker is not None:
        _, message = DESCRIBE_ADDED_LATENCY_BLOCKER(inst_name, blocker, parser_state)
        raise ValueError(f"Cannot add pipeline registers: {message}")


def CHECK_ADDED_LATENCY_CONTEXTS(parser_state, TimingParamsLookupTable):
    """Check physical registers before emission."""
    violations = []
    for inst, params in TimingParamsLookupTable.items():
        if not params.IS_EMPTY():
            blocker = ADDED_LATENCY_BLOCKER(inst, parser_state)
            if blocker is not None:
                _, message = DESCRIBE_ADDED_LATENCY_BLOCKER(inst, blocker, parser_state)
                violations.append(message)
    if violations:
        raise ValueError("Invalid added pipeline latency contexts:\n" + "\n".join(violations))


def CHECK_FIXED_LATENCY_BOUNDARY(inst_name, parser_state):
    """Reject added registers anywhere inside a user fixed-latency boundary."""
    fixed = getattr(parser_state, "func_fixed_latency", {})
    if not fixed:
        return
    current = inst_name
    while current:
        logic = parser_state.LogicInstLookupTable.get(current)
        if logic is not None and logic.func_name in fixed:
            raise ValueError(
                f"Cannot add pipeline registers to {inst_name}: "
                f"{current} has fixed latency {fixed[logic.func_name]}"
            )
        current, _, _ = current.rpartition(LOGIC.SUBMODULE_MARKER)


def _PINNED_AUTO_FSM_UNIT(logic, local_sub):
    """True for a pinned AUTO_FSM unit (AUTO_FSM._make_unit_tag): an internal
    AUTO_PIPELINE tag whose latency and placement come from its FSM's
    schedule. Region enforcement restores it (RESTORE_UNIT_PLACEMENT), so it is
    not a bottom-up value, and a different FSM schedule brings different ones."""
    constraint = logic.sub_inst_to_auto_pipeline_latency.get(local_sub)
    return constraint is not None and constraint.fsm_implementation is not None


# Todo just coarse for now until someone other than me care to squeeze performance?
# Course then fine - knowhaimsayin
def HARVEST_AUTO_PIPELINE_LATENCIES(parser_state, TimingParamsLookupTable):
    """Collect the discovered pipeline latency of every AUTO_PIPELINE-tagged
    submodule instance, grouped by binding: the tag's canonical latency-cache
    key (pypeline.AUTO_PIPELINE.canonical_key, recorded per local submodule in
    Logic.sub_inst_to_auto_pipeline_key by the Pypeline elaborator), or that
    key at the instance's MAIN's clock goal when the key is used at several
    goals (AUTO.AUTO_PIPELINE_BINDING): each goal gets its own depth. Pinned
    AUTO_FSM units are skipped (_PINNED_AUTO_FSM_UNIT): when a re-elaboration
    schedules a new FSM, its units must not read as changed latencies.

    Returns (latencies, divergences):
      latencies:   binding -> latency (int) for bindings whose instances
                   all agree
      divergences: binding -> {full inst path -> latency} for bindings
                   whose instantiations were given different stage counts by
                   the sweep -- legal per-instance in the framework, but
                   unrepresentable as the single .latency int the design's
                   Python reads, so the driver errors on these.
    Pure in-memory walk over already-computed sweep results: no synthesis, no
    file I/O -- a no-AUTO_PIPELINE design pays only this walk (returns ({},{})).

    Every cached latency/hash in the table is invalidated first (same
    rationale as WRITE_FINAL_FILES): a sweep changes submodules'
    registers after container totals were first memoized, so a memoized
    GET_TOTAL_LATENCY here can be stale -- e.g. a container whose memo was
    computed before its built-in div submodules received their own slices
    reports only its own cut count while the entity actually written (and
    confirmed by synthesis) is the deeper fresh total. The harvested value
    feeds .latency AND the native simulator's delay lines, both of which must
    match the VHDL actually built.
    """
    if TimingParamsLookupTable:
        for timing_params in TimingParamsLookupTable.values():
            timing_params.INVALIDATE_CACHE()
    key_to_inst_latencies = {}
    for inst_name, logic in parser_state.LogicInstLookupTable.items():
        if not logic.sub_inst_to_auto_pipeline_key:
            continue
        for local_sub, canonical_key in logic.sub_inst_to_auto_pipeline_key.items():
            if canonical_key is None or _PINNED_AUTO_FSM_UNIT(logic, local_sub):
                continue
            sub_inst = inst_name + LOGIC.SUBMODULE_MARKER + local_sub
            sub_timing_params = TimingParamsLookupTable.get(sub_inst)
            if sub_timing_params is None:
                continue
            latency = sub_timing_params.GET_TOTAL_LATENCY(
                parser_state, TimingParamsLookupTable
            )
            binding = AUTO.AUTO_PIPELINE_BINDING(
                parser_state, canonical_key, inst_name.split(LOGIC.SUBMODULE_MARKER)[0]
            )
            key_to_inst_latencies.setdefault(binding, {})[sub_inst] = latency
    latencies = {}
    divergences = {}
    for canonical_key, inst_latencies in key_to_inst_latencies.items():
        unique_latencies = set(inst_latencies.values())
        if len(unique_latencies) > 1:
            divergences[canonical_key] = dict(inst_latencies)
        else:
            latencies[canonical_key] = unique_latencies.pop()
    return latencies, divergences


# Concrete pipelines: a subtree's timing params as data, so a placement can be
# replayed exactly after re-elaboration or a delay-model refresh.


def REGISTER_PLACEMENT(params):
    """Where an instance's timing params put registers, as plain data.

    What copies, compares, stores or replays an instance's pipeline uses this and
    SET_REGISTER_PLACEMENT, so that a new way to place registers is added in these
    two only. The last two fields are absent when unset: records and digests made
    before they existed still compare equal."""
    placement = {
        "slices": list(params._slices),
        "input": params._has_input_regs,
        "output": params._has_output_regs,
    }
    start_stages = getattr(params, "_submodule_to_start_stage", None)
    if start_stages:
        placement["start_stages"] = dict(sorted(start_stages.items()))
    least_stages = getattr(params, "_least_stages", 1)
    if least_stages > 1:
        placement["least_stages"] = least_stages
    return placement


def SET_REGISTER_PLACEMENT(params, placement):
    """Give an instance the registers REGISTER_PLACEMENT described, and no others."""
    params._slices = list(placement["slices"])
    params._has_input_regs = placement["input"]
    params._has_output_regs = placement["output"]
    params._submodule_to_start_stage = dict(placement.get("start_stages", {}))
    params._least_stages = placement.get("least_stages", 1)
    params.INVALIDATE_CACHE()


def CAPTURE_CONCRETE_PIPELINE(root, table, parser_state):
    """Portable descendant parameters: no references to a prior parse's Logic."""
    marker = LOGIC.SUBMODULE_MARKER
    result = {}
    for inst in sorted(table):
        if inst != root and not inst.startswith(root + marker):
            continue
        tp = table[inst]
        logic = parser_state.LogicInstLookupTable[inst]
        result[inst[len(root) :]] = {
            "func": logic.func_name,
            "types": sorted(getattr(logic, "wire_to_c_type", {}).items()),
            **REGISTER_PLACEMENT(tp),
            "fixed": tp.params_are_fixed,
        }
    return result


def CONCRETE_PIPELINE_COMPATIBLE(root, snapshot, table, parser_state):
    """Same relative instances, functions and wire types under root."""
    if not snapshot:
        return False
    marker = LOGIC.SUBMODULE_MARKER
    current = {
        i[len(root) :] for i in table if i == root or i.startswith(root + marker)
    }
    if current != set(snapshot):
        return False
    for rel, record in snapshot.items():
        logic = parser_state.LogicInstLookupTable[root + rel]
        if (
            logic.func_name != record["func"]
            or sorted(getattr(logic, "wire_to_c_type", {}).items()) != record["types"]
        ):
            return False
    return True


def CONCRETE_PIPELINE_CONTAINS(main_snapshot, main_root, inst, concrete):
    """True if a MAIN-level capture realizes exactly this lock's interior.

    Boundary I/O banks are placed separately around locks, so only interior
    registers are compared.
    """
    if not main_snapshot or not concrete or not inst.startswith(main_root):
        return False
    prefix = inst[len(main_root) :]
    for rel, record in concrete.items():
        realized = main_snapshot.get(prefix + rel)
        if realized is None or realized["func"] != record["func"]:
            return False
        if any(
            realized.get(field) != record.get(field)
            for field in ("slices", "start_stages", "least_stages")
        ):
            return False
    return True


def RESTORE_CONCRETE_PIPELINE(root, snapshot, table, parser_state):
    if not CONCRETE_PIPELINE_COMPATIBLE(root, snapshot, table, parser_state):
        raise ValueError("Concrete pipeline no longer matches subtree " + root)
    for rel, record in snapshot.items():
        tp = table[root + rel]
        SET_REGISTER_PLACEMENT(tp, record)
        tp.params_are_fixed = record["fixed"]
    return table


class SeedReplayError(ValueError):
    """A tagged region's interior changed between passes, so the previous
    concrete implementation has no structural counterpart to replay."""


def SEED_TIMING_PARAMS_FROM_PREVIOUS(
    prev_parser_state,
    prev_TimingParamsLookupTable,
    parser_state,
    TimingParamsLookupTable,
):
    """Replay concrete instance parameters after latency-sized re-elaboration.

    AUTO_PIPELINE regions are matched by owning MAIN and canonical call-site
    key, then by relative descendant path. Empty instances are part of the
    implementation: never spread one nonempty helper's placement to all calls
    of that helper. Fixed flags travel with the registers. Renamed wrappers may use a function fallback only when all
    previous occurrences in that MAIN agree, including empty occurrences.

    A region prefers its exact previous path, then previous replicas with the
    same local call-site name. Same-key replicas share one harvested depth, so
    when their placements differ the most common one (then the first path) is
    replayed and reported. A region whose interior no longer matches any
    previous replica raises SeedReplayError before confirmation synthesis.
    Pinned AUTO_FSM units are not replayed as regions (_PINNED_AUTO_FSM_UNIT);
    REENFORCE_AUTO_PIPELINE_REGIONS restores them.

    Returns the table and tagged instances without a previous counterpart.
    """
    import bisect

    marker = LOGIC.SUBMODULE_MARKER

    def owner(inst):
        return inst.split(marker, 1)[0]

    def identity(logic):
        return (logic.func_name, tuple(sorted(logic.wire_to_c_type.items())))

    def values(tp):
        return (REGISTER_PLACEMENT(tp), getattr(tp, "params_are_fixed", False))

    def copy_params(inst, previous):
        if not previous.IS_EMPTY() and ADDED_LATENCY_BLOCKER(inst, parser_state) is not None:
            return
        current = TimingParamsLookupTable[inst]
        placement, current.params_are_fixed = values(previous)
        SET_REGISTER_PLACEMENT(current, placement)

    def regions(state):
        # Pinned AUTO_FSM units need no previous counterpart: region
        # enforcement restores them from their FSM's schedule, and a
        # re-elaboration that schedules a new FSM brings new ones
        for inst, logic in state.LogicInstLookupTable.items():
            for local, key in logic.sub_inst_to_auto_pipeline_key.items():
                if key is not None and not _PINNED_AUTO_FSM_UNIT(logic, local):
                    yield inst + marker + local, (owner(inst), key)

    def subtree(keys, table, root):
        # Descendant paths share the "root + marker" prefix, so they are one
        # contiguous run of the sorted keys (whole-table scans per region
        # replica are too slow at WireGuard scale).
        start = bisect.bisect_left(keys, root + marker)
        stop = bisect.bisect_left(keys, root + marker + "\U0010ffff")
        rows = {i: table[i] for i in keys[start:stop]}
        if root in table:
            rows[root] = table[root]
        return rows

    prev_keys = sorted(prev_TimingParamsLookupTable)
    keys = sorted(TimingParamsLookupTable)
    snapshots = {}

    def snapshot(old):
        if old not in snapshots:
            snapshots[old] = CAPTURE_CONCRETE_PIPELINE(
                old, subtree(prev_keys, prev_TimingParamsLookupTable, old), prev_parser_state
            )
        return snapshots[old]

    previous_regions = {}
    previous_by_func = {}
    for inst, tp in prev_TimingParamsLookupTable.items():
        logic = prev_parser_state.LogicInstLookupTable.get(inst)
        if logic is not None:
            previous_by_func.setdefault((owner(inst), identity(logic)), []).append(inst)
    for root, key in regions(prev_parser_state):
        if root in prev_TimingParamsLookupTable:
            previous_regions.setdefault(key, []).append(root)

    agreed = {}

    def agreed_previous(main, ident):
        # Function fallback: only a placement shared by every previous
        # occurrence in this MAIN (computed once per function identity).
        if (main, ident) not in agreed:
            olds = previous_by_func.get((main, ident), [])
            first = prev_TimingParamsLookupTable[olds[0]] if olds else None
            if first is not None and any(values(prev_TimingParamsLookupTable[o]) != values(first) for o in olds[1:]):
                first = None
            agreed[(main, ident)] = first
        return agreed[(main, ident)]

    covered = set()
    unseeded = []
    # Outer regions first: their relative mapping also owns all nested tags.
    for root, key in sorted(regions(parser_state), key=lambda row: (row[0].count(marker), row[0])):
        if root not in TimingParamsLookupTable or root in covered:
            continue
        logic = parser_state.LogicInstLookupTable[root]
        candidates = previous_regions.get(key, [])
        keyed = bool(candidates)
        if not candidates:
            # Older/C fixtures can lack canonical tags. This fallback still
            # requires the whole subtree to agree; it never selects a leaf's
            # first nonempty implementation.
            candidates = previous_by_func.get((owner(root), identity(logic)), [])
        if not candidates:
            unseeded.append(root)
            continue
        current = subtree(keys, TimingParamsLookupTable, root)
        matches = [old for old in sorted(candidates)
                   if CONCRETE_PIPELINE_COMPATIBLE(root, snapshot(old), current, parser_state)]
        if not matches:
            raise SeedReplayError(
                "AUTO_PIPELINE: cannot replay " + root + ": no previous-pass "
                "replica of this region has the same interior instances, "
                "functions and types. An AUTO_PIPELINE'd function's interior "
                "must not depend on .latency's own value."
            )
        if root in matches:
            chosen = root
        else:
            local = root.rsplit(marker, 1)[-1]
            narrowed = [old for old in matches if old.rsplit(marker, 1)[-1] == local] or matches
            groups = {}
            for old in narrowed:
                groups.setdefault(repr(snapshot(old)), []).append(old)
            if len(groups) > 1 and not keyed:
                # Untagged function fallback: no harvested depth ties these
                # candidates together, so any choice could change latency.
                raise SeedReplayError(
                    "AUTO_PIPELINE: cannot replay " + root + ": previous "
                    "occurrences of its function have different placements"
                )
            chosen = min(groups.values(), key=lambda olds: (-len(olds), olds[0]))[0]
            if len(groups) > 1:
                print(
                    f"AUTO_PIPELINE: {len(groups)} previous implementations of the "
                    f"same region (same depth) differ; replaying {chosen} "
                    f"({len(groups[repr(snapshot(chosen))])} of {len(narrowed)}) into {root}",
                    flush=True,
                )
        for rel in snapshot(chosen):
            inst = root + rel
            copy_params(inst, prev_TimingParamsLookupTable[chosen + rel])
            covered.add(inst)

    for inst, tp in TimingParamsLookupTable.items():
        if inst in covered:
            continue
        logic = parser_state.LogicInstLookupTable[inst]
        exact_logic = prev_parser_state.LogicInstLookupTable.get(inst)
        if inst in prev_TimingParamsLookupTable and exact_logic is not None and identity(exact_logic) == identity(logic):
            copy_params(inst, prev_TimingParamsLookupTable[inst])
            continue
        previous = agreed_previous(owner(inst), identity(logic))
        if previous is not None:
            copy_params(inst, previous)

    # No cache computed against the previous pass's state may survive into
    # this table: the SET_* setters above no-op (keeping cached
    # hash_ext/calcd_total_latency strings) when the seeded value equals the
    # current one, and cached hash chains embed child func names that pass-2
    # re-elaboration may have renamed. Stale strings here leak pass-1 entity
    # references into the final top/file list (the shared wireguard GHDL
    # "unit not found" failure). Lazily recomputed against current state.
    for timing_params in TimingParamsLookupTable.values():
        timing_params.INVALIDATE_CACHE()

    return TimingParamsLookupTable, sorted(unseeded)


def AUTO_PIPELINE_DIVERGENCE_EXIT(divergences):
    for key, inst_latencies in sorted(divergences.items()):
        print(f"AUTO_PIPELINE: {key}:")
        for sub_inst, lat in sorted(inst_latencies.items()):
            print(f"  {lat} clks : {sub_inst}")
    sys.exit(
        "AUTO_PIPELINE: ambiguous .latency: the above call site(s) are "
        "instantiated multiple times at one clock goal with different "
        "discovered stage counts, which a single .latency int cannot "
        "represent. Pin an explicit latency=N."
    )


def AUTO_PIPELINE_CONSTRAINTS_REALIZED_PROBLEMS(
    parser_state, TimingParamsLookupTable, memory_floors=False
):
    """Bounds violated by this concrete table, without printing or exiting.

    Source caps and fixed counts also cover C call sites without a
    latency-cache key. memory_floors adds the lower-goal latency memory floors
    (SWEEP.LATENCY_MEMORY_AP_FLOORS): MAIN replay checks them before
    confirmation. The final-table safety net does not, since a remembered
    depth is a reuse policy, never a reason a build fails.
    """
    import SWEEP

    if not TimingParamsLookupTable:
        return []
    marker = LOGIC.SUBMODULE_MARKER
    checks = []
    for inst_name, logic in parser_state.LogicInstLookupTable.items():
        for local_sub, constraint in logic.sub_inst_to_auto_pipeline_latency.items():
            key = logic.sub_inst_to_auto_pipeline_key.get(local_sub)
            if key is not None:
                key = AUTO.AUTO_PIPELINE_BINDING(
                    parser_state, key, inst_name.split(marker)[0]
                )
            floor = SWEEP.LATENCY_MEMORY_AP_FLOORS.get(key, 0) if memory_floors else 0
            if (constraint is None or constraint.upper_bound() is None) and not floor:
                continue
            sub_inst = inst_name + marker + local_sub
            if sub_inst in TimingParamsLookupTable:
                checks.append((sub_inst, constraint, floor))
    if not checks:
        return []
    for timing_params in TimingParamsLookupTable.values():
        timing_params.INVALIDATE_CACHE()
    problems = []
    for sub_inst, constraint, floor in checks:
        built = TimingParamsLookupTable[sub_inst].GET_TOTAL_LATENCY(
            parser_state, TimingParamsLookupTable
        )
        cap = constraint.upper_bound() if constraint is not None else None
        if cap is not None and (built > cap or (constraint.is_fixed() and built != cap)):
            problems.append(
                f"  {sub_inst}: {constraint.describe()} but {built} clks built"
            )
        elif built < floor:
            problems.append(
                f"  {sub_inst}: latency memory floor={floor} but {built} clks built"
            )
        if constraint is not None and constraint.fsm_implementation is not None:
            import AUTO_FSM

            AUTO_FSM.CHECK_UNIT_PLACEMENT(
                sub_inst,
                constraint.fsm_implementation,
                parser_state,
                TimingParamsLookupTable,
            )
    return problems


def CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED(parser_state, TimingParamsLookupTable):
    """Exit if a final/harvested table violates a source bound (latency=N,
    max_latency=M or C #pragma AUTOPIPELINE N): region enforcement guarantees
    them, so a violation is an internal error."""
    problems = AUTO_PIPELINE_CONSTRAINTS_REALIZED_PROBLEMS(
        parser_state, TimingParamsLookupTable
    )
    if problems:
        print("\n".join(problems), flush=True)
        sys.exit(
            "AUTO_PIPELINE: built latency violates the call site latency "
            "constraint(s) above (internal error)."
        )


def AUTO_PIPELINE_SERVED_VALUES_MATCH(served, latencies):
    """True when every .latency value the design's Python consumed (served:
    canonical_key -> set of values returned) already equals the stage count
    harvested for that key -- the design as elaborated is consistent with the
    hardware built, so no re-elaboration pass is needed. A read key with no
    harvested instance would be served the same value again next pass."""
    for key, values in served.items():
        if len(values) != 1:
            return False
        if key in latencies and latencies[key] not in values:
            return False
    return True


# One record per pin-and-confirm pass whose design execution read a bottom-up
# value: what each .latency read returned, what the sweep then built, and
# where in the design the value was read. SWEEP.WRITE_SWEEP_HISTORY writes it
# as sweep_history.json "latency_passes".
LATENCY_PASS_RECORDS = []


def _short_site(site):
    def short(path_line):
        path, _, line = path_line.rpartition(":")
        try:
            rel = os.path.relpath(path) if os.path.isabs(path) else path
        except ValueError:  # another drive than the working directory (Windows)
            rel = path
        return (path if rel.startswith("..") else rel) + ":" + line

    head, sep, via = site.partition(" (via ")
    return short(head) + (f" (via {short(via[:-1])})" if sep else "")


def RECORD_LATENCY_PASS(pass_number, built_auto_pipeline, built_auto_multi_cycle, outcome):
    """Print and record which bottom-up values the design's Python read during
    this pass's elaboration, what the build then realized for them, and where
    they were read -- the reason another pass is (or is not) needed."""
    import pypeline

    rows = []
    for kind, served, sites, built in (
        (
            "AUTO_PIPELINE",
            pypeline.AUTO_PIPELINE_SERVED_LATENCIES(),
            pypeline.AUTO_PIPELINE_READ_SITES(),
            built_auto_pipeline,
        ),
        (
            "AUTO_MULTI_CYCLE",
            pypeline.AUTO_MULTI_CYCLE_SERVED_LATENCIES(),
            pypeline.AUTO_MULTI_CYCLE_READ_SITES(),
            built_auto_multi_cycle,
        ),
    ):
        for key in sorted(served):
            values = sorted(served[key])
            built_value = built.get(key)
            rows.append(
                {
                    "kind": kind,
                    "key": key,
                    "read": values,
                    "built": built_value,
                    "matches": built_value is None or values == [built_value],
                    "read_at": sites.get(key, []),
                }
            )
    if not rows:
        return
    LATENCY_PASS_RECORDS.append({"pass": pass_number, "outcome": outcome, "reads": rows})
    print(
        f"Bottom-up values read during pass {pass_number} elaboration (read -> built):",
        flush=True,
    )
    for row in rows:
        read = row["read"][0] if len(row["read"]) == 1 else row["read"]
        built_text = "not built" if row["built"] is None else str(row["built"])
        flag = "" if row["matches"] else "  <- differs"
        print(f"  {row['kind']} {row['key']}: {read} -> {built_text}{flag}", flush=True)
        for site in row["read_at"]:
            print(f"      read at {_short_site(site)}", flush=True)
    print(f"  => {outcome}", flush=True)


def DO_AUTO_PIPELINE_LATENCY_PASSES(
    parser_state, multimain_timing_params, src_file, schedule_call_sites=None
):
    """AUTO_PIPELINE .latency pin-and-confirm passes (Pypeline designs only, see
    docs/AUTO_PIPELINE_DESIGN.md): if the design's Python read any AUTO_PIPELINE(...).latency,
    re-execute it with the discovered stage counts installed so those reads resolve to
    real values (e.g. for FIFO sizing), carrying the sweep's pipelining over as pinned
    seeds so only one confirmation synthesis is needed instead of a fresh sweep. A
    design with no AUTO_PIPELINE call sites, or one that never reads .latency, pays
    nothing beyond the in-memory harvest walk below. schedule_call_sites is
    AUTO_FSM.DO_SCHEDULE_PASSES' scheduler: a re-execution that sizes an AUTO_FSM's
    function from the new values creates a call site it schedules (AUTO_FSM.REPARSE)."""
    global CURRENT_LATENCY_PASS
    import pypeline
    import SWEEP

    latencies, divergences = HARVEST_AUTO_PIPELINE_LATENCIES(
        parser_state, multimain_timing_params.TimingParamsLookupTable
    )
    if divergences:
        AUTO_PIPELINE_DIVERGENCE_EXIT(divergences)
    CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED(
        parser_state, multimain_timing_params.TimingParamsLookupTable
    )
    # AUTO_MULTI_CYCLE counts ride the same passes: the sweep may have constrained a
    # multi-cycle path with a count the design's handshake wasn't built for
    auto_multi_cycle = AUTO_MULTI_CYCLE.HARVEST_AUTO_MULTI_CYCLE_NCYCLES(parser_state, multimain_timing_params)
    auto_multi_cycle_match = AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_BUILT_MATCHES_ELABORATED(parser_state, auto_multi_cycle)
    if auto_multi_cycle and auto_multi_cycle_match:
        print(
            "AUTO_MULTI_CYCLE: every .latency read matched the built multi-cycle count",
            flush=True,
        )
        AUTO_MULTI_CYCLE.PRINT_AUTO_MULTI_CYCLE_NCYCLES(auto_multi_cycle)
    if auto_multi_cycle_match and not (latencies and pypeline.AUTO_PIPELINE_LATENCY_WAS_READ()):
        RECORD_LATENCY_PASS(1, latencies, auto_multi_cycle, "every read matched what was built; no re-elaboration")
        return parser_state, multimain_timing_params
    if (
        auto_multi_cycle_match
        and pypeline.AUTO_PIPELINE_BUILD_MODE() is not None
        and (
            AUTO_PIPELINE_SERVED_VALUES_MATCH(
                pypeline.AUTO_PIPELINE_SERVED_LATENCIES(), latencies
            )
        )
    ):
        RECORD_LATENCY_PASS(1, latencies, auto_multi_cycle, "every read matched what was built; no re-elaboration")
        # Fixed latency=N call sites, a correct start_latency=S guess, or a
        # discovered 0: what the Python read is what was built.
        print(
            "AUTO_PIPELINE: every .latency read matched the built stage count; "
            "skipping pin-and-confirm pass 2",
            flush=True,
        )
        for key, lat in sorted(latencies.items()):
            print(f"AUTO_PIPELINE {key}: {lat} clks", flush=True)
        return parser_state, multimain_timing_params

    RECORD_LATENCY_PASS(1, latencies, auto_multi_cycle, "re-elaborate with the built values (pass 2)")
    print("AUTO_PIPELINE: timing in the current latency-sized hardware is provisional; re-elaboration and confirmation are required.", flush=True)
    import AUTO_FSM

    auto_pipeline_pass = 1
    # Passes ended by isolated MCP seeding ran no synthesis; they have their
    # own bound instead of using the confirmation-pass budget.
    mcp_seed_passes = 0
    consecutive_mcp_seed_passes = 0
    last_change_desc = None
    while True:
        auto_pipeline_pass += 1
        CURRENT_LATENCY_PASS = auto_pipeline_pass
        if consecutive_mcp_seed_passes > AUTO_PIPELINE_MAX_LATENCY_PASSES:
            sys.exit(
                f"AUTO_MULTI_CYCLE: isolated seeding changed consumed counts in "
                f"{consecutive_mcp_seed_passes} consecutive re-elaborations "
                f"(last change: {last_change_desc}). A multi-cycle count "
                f"that changes its own datapath cannot settle; pin latency=N "
                f"on the AUTO_MULTI_CYCLE."
            )
        if auto_pipeline_pass - mcp_seed_passes > AUTO_PIPELINE_MAX_LATENCY_PASSES:
            sys.exit(
                f"AUTO_PIPELINE: .latency did not settle within "
                f"{AUTO_PIPELINE_MAX_LATENCY_PASSES} passes "
                f"(last change: {last_change_desc}). A "
                f".latency-derived design change is perturbing timing "
                f"enough to change the discovered stage count itself. "
                f"Pin an explicit latency=N at the unstable call site "
                f"to break the loop."
            )
        print(
            f"================== AUTO_PIPELINE Pass {auto_pipeline_pass}: "
            f"Re-elaborating with Discovered Latencies ================================",
            flush=True,
        )
        for key, lat in sorted(latencies.items()):
            print(f"AUTO_PIPELINE {key}: {lat} clks", flush=True)
        AUTO_MULTI_CYCLE.PRINT_AUTO_MULTI_CYCLE_NCYCLES(auto_multi_cycle)
        prev_parser_state = parser_state
        prev_tpl = multimain_timing_params.TimingParamsLookupTable
        pypeline.SET_AUTO_PIPELINE_LATENCY_CACHE(latencies)
        pypeline.SET_AUTO_MULTI_CYCLE_LATENCY_CACHE(auto_multi_cycle)
        # The part the driver resolved (--part / --syn_tool / PART()) carries
        # over, as in the RAM plan re-parse below
        part = getattr(parser_state, "part", None)
        tool = getattr(parser_state, "syn_tool_name", None)
        parser_state = AUTO_FSM.REPARSE(src_file, part, tool, schedule_call_sites)
        WRITE_0_ADDED_CLKS_INIT_FILES(parser_state)
        parser_state = SYN.ADD_PATH_DELAY_TO_LOOKUP(parser_state)
        try:
            seeded_tpl, unseeded_ap_insts = SEED_TIMING_PARAMS_FROM_PREVIOUS(
                prev_parser_state,
                prev_tpl,
                parser_state,
                GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state),
            )
        except SeedReplayError as err:
            sys.exit(str(err))
        if unseeded_ap_insts:
            sys.exit(
                "AUTO_PIPELINE: the set of AUTO_PIPELINE call sites "
                "changed between passes -- Python control flow (or an "
                "AUTO_PIPELINE'd function's closure-captured values, "
                "which are encoded in its identity) must not depend "
                "on .latency's own value; only sizing outside "
                "AUTO_PIPELINE'd functions may. New instance(s) with "
                "no previous-pass counterpart: " + ", ".join(unseeded_ap_insts)
            )
        seeded_tpl = REENFORCE_AUTO_PIPELINE_REGIONS(parser_state, seeded_tpl)
        multimain_timing_params = MultiMainTimingParams()
        multimain_timing_params.TimingParamsLookupTable = seeded_tpl
        multimain_timing_params, met = SWEEP.DO_SEEDED_CONFIRM_OR_SWEEP(
            parser_state, multimain_timing_params
        )
        new_latencies, divergences = HARVEST_AUTO_PIPELINE_LATENCIES(
            parser_state, multimain_timing_params.TimingParamsLookupTable
        )
        if divergences:
            AUTO_PIPELINE_DIVERGENCE_EXIT(divergences)
        CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED(
            parser_state, multimain_timing_params.TimingParamsLookupTable
        )
        new_auto_multi_cycle = AUTO_MULTI_CYCLE.HARVEST_AUTO_MULTI_CYCLE_NCYCLES(parser_state, multimain_timing_params)
        converged = new_latencies == latencies and new_auto_multi_cycle == auto_multi_cycle
        RECORD_LATENCY_PASS(
            auto_pipeline_pass,
            new_latencies,
            new_auto_multi_cycle,
            "converged: every read matches what was built"
            if converged
            else f"re-elaborate with the built values (pass {auto_pipeline_pass + 1})",
        )
        if converged:
            # The .latency values this pass's Python consumed equal
            # the stage counts actually built -- converged. (Meeting
            # timing alone is NOT sufficient to stop: a fallback sweep,
            # constrained-region enforcement or an MCP count change can
            # alter what was built even on a passing confirmation, and
            # exiting then would build VHDL whose actual depth
            # contradicts every .latency-derived constant baked into
            # it, and desync the native simulator's latency emulation.)
            break
        last_change_desc = ", ".join(
            f"{key}: {latencies.get(key)} -> {new_latencies.get(key)} clks"
            for key in sorted(set(latencies) | set(new_latencies))
            if latencies.get(key) != new_latencies.get(key)
        )
        auto_multi_cycle_change_desc = ", ".join(
            f"AUTO_MULTI_CYCLE {key}: {auto_multi_cycle.get(key)} -> {new_auto_multi_cycle.get(key)} cycles"
            for key in sorted(set(auto_multi_cycle) | set(new_auto_multi_cycle))
            if auto_multi_cycle.get(key) != new_auto_multi_cycle.get(key)
        )
        last_change_desc = ", ".join(
            d for d in (last_change_desc, auto_multi_cycle_change_desc) if d
        )
        print(
            "AUTO_PIPELINE: "
            + {True: "slice realization", False: "fallback sweep", None: "isolated AUTO_MULTI_CYCLE seeding"}[met]
            + f" changed discovered latencies ({last_change_desc}); "
            "re-elaborating...",
            flush=True,
        )
        latencies = new_latencies
        auto_multi_cycle = new_auto_multi_cycle
        if met is None:
            mcp_seed_passes += 1
            consecutive_mcp_seed_passes += 1
        else:
            consecutive_mcp_seed_passes = 0

    return parser_state, multimain_timing_params


# Auto-pipelined RAMs: fixed-latency implementations measured by the
# ordinary throughput sweep, re-elaborating callers after each topology change.


@dataclass(frozen=True)
class RamPlan:
    input_regs: int = 0
    output_regs: int = 0
    split_depth: int = 0
    request_levels: int = 0
    response_levels: int = 0

    @property
    def latency(self):
        return (
            1
            + self.input_regs
            + self.output_regs
            + self.request_levels
            + self.response_levels
        )

    @property
    def write_stage(self):
        return self.input_regs + self.request_levels

    @property
    def read_after_write_gap(self):
        return 1 + self.write_stage

    @property
    def banks(self):
        return 1 << self.split_depth

    @property
    def fingerprint(self):
        return hashlib.sha256(repr(self).encode()).hexdigest()[:12]

    def record(self):
        return dict(
            asdict(self),
            latency=self.latency,
            banks=self.banks,
            read_after_write_gap=self.read_after_write_gap,
        )


def RAM_VALIDATE_CONSTRAINTS(latency, start_latency, max_latency):
    for name, value in (
        ("latency", latency),
        ("start_latency", start_latency),
        ("max_latency", max_latency),
    ):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 1
        ):
            raise ValueError(f"make_auto_pipeline_ram: {name} must be an integer >= 1")
    if latency is not None and (start_latency is not None or max_latency is not None):
        raise ValueError(
            "make_auto_pipeline_ram: latency cannot be combined with start_latency/max_latency"
        )
    if (
        start_latency is not None
        and max_latency is not None
        and start_latency > max_latency
    ):
        raise ValueError("make_auto_pipeline_ram: start_latency exceeds max_latency")


def RAM_VALIDATE_PORTS(ports):
    writers = sum(p != "r" for p in ports)
    if writers > 1 and (writers > 2 or len(ports) > 2):
        raise ValueError(
            "make_auto_pipeline_ram: unsupported BRAM port configuration; use one writer "
            "with any number of readers, or at most two physical rw/w/r ports"
        )


def RAM_MAX_SPLIT_DEPTH(size, width, ports, byte_write_enables, target="ecp5"):
    if target == "vivado":
        # RAMB36: true dual port through x36; x72 is simple dual port only.
        # Byte enables consume the 8 data bits of each 9-bit physical lane.
        sdp = (ports.count("w") == 1 and "rw" not in ports) or ports == ("r",)
        max_width = 72 if sdp else 36
        packed_width = ((width + 7) // 8) * 9 if byte_write_enables else width
        physical_width = next(
            (
                w
                for w in (1, 2, 4, 9, 18, 36, 72)
                if w >= packed_width and w <= max_width
            ),
            max_width,
        )
        depth = {1: 32768, 2: 16384, 4: 8192, 9: 4096, 18: 2048, 36: 1024, 72: 512}[
            physical_width
        ]
        return max(0, (size - 1).bit_length() - (depth.bit_length() - 1))
    if target != "ecp5":
        raise ValueError(f"unsupported automatic RAM target: {target}")
    # ECP5: 16K data bits; 9/18/36-bit configurations include parity lanes.
    # The 36-bit SDP mode does not provide independently enabled byte lanes.
    max_width = (
        36 if sum(p != "r" for p in ports) <= 1 and not byte_write_enables else 18
    )
    physical_width = next(
        (w for w in (1, 2, 4, 9, 18, 36) if w >= width and w <= max_width), max_width
    )
    depth = {1: 16384, 2: 8192, 4: 4096, 9: 2048, 18: 1024, 36: 512}[physical_width]
    return max(0, (size - 1).bit_length() - int(math.log2(depth)))


def RAM_CANDIDATES(
    size,
    width,
    ports,
    byte_write_enables,
    latency=None,
    start_latency=None,
    max_latency=None,
    target="ecp5",
):
    plans = [RamPlan(), RamPlan(output_regs=1), RamPlan(input_regs=1), RamPlan(1, 1)]
    for d in range(
        1, RAM_MAX_SPLIT_DEPTH(size, width, ports, byte_write_enables, target) + 1
    ):
        plans.extend(
            (
                RamPlan(1, 1, d, d - 1, d),
                RamPlan(1, 1, d, d, d - 1),
                RamPlan(1, 1, d, d, d),
            )
        )
    if latency is not None:
        plans = [
            replace(p, output_regs=p.output_regs + latency - p.latency)
            for p in plans
            if p.latency <= latency
        ]
        # Prefer useful routing stages to delay padding for the native default.
        plans.sort(
            key=lambda p: (
                -p.split_depth,
                -p.request_levels - p.response_levels,
                -min(p.input_regs, 1),
                p.output_regs,
            )
        )
    else:
        plans = [p for p in plans if max_latency is None or p.latency <= max_latency]
        if start_latency is not None:
            lower = [p for p in plans if p.latency < start_latency]
            plans = [p for p in plans if p.latency >= start_latency]
            if not plans or plans[0].latency > start_latency:
                start = (
                    RamPlan(1, start_latency - 2)
                    if start_latency >= 3
                    else RamPlan(0, start_latency - 1)
                )
                plans.insert(0, start)
            plans += lower  # start is a bootstrap guess, not a lower bound
    return list(dict.fromkeys(plans))


def RAM_COLLECT(parser_state):
    entries = getattr(parser_state, "auto_pipeline_rams", {})
    instances = getattr(parser_state, "FuncToInstances", {})
    return {name: entry for name, entry in entries.items() if instances.get(name)}


def RAM_PLANS_FROM_STATE(parser_state):
    return {entry["key"]: entry["plan"] for entry in RAM_COLLECT(parser_state).values()}


def RAM_VALIDATE_BACKEND(parser_state):
    import SYN
    import OPEN_TOOLS
    import VIVADO

    if (
        RAM_COLLECT(parser_state)
        and SYN.SYN_TOOL is not None
        and SYN.SYN_TOOL is not VIVADO
        and (
            SYN.SYN_TOOL is not OPEN_TOOLS
            or not str(parser_state.part).upper().startswith("LFE5")
        )
    ):
        raise ValueError(
            "make_auto_pipeline_ram: synthesis requires Vivado or ECP5 OPEN_TOOLS; "
            "other backends have not been validated"
        )


def RAM_TARGET(parser_state):
    import SYN
    import VIVADO

    tool = SYN.SYN_TOOL or SYN.PART_TO_TOOL(parser_state.part)
    return "vivado" if tool is VIVADO else "ecp5"


def RAM_PREPARE_TARGET(parser_state, src_file):
    """Resolve bootstrap geometry after CLI and source PART/tool reconciliation.

    Factory keys stay logical: a selected physical plan can be replayed by native
    simulation without an installed synthesis tool.
    """
    import pypeline
    import SYN
    import AUTO_FSM

    plans = {}
    for entry in RAM_COLLECT(parser_state).values():
        options = dict(entry["options"])
        if pypeline.AUTO_PIPELINE_BUILD_MODE() != "sweep" or SYN.SYN_TOOL is None:
            options["start_latency"] = None
        plans[entry["key"]] = RAM_CANDIDATES(
            **options, target=RAM_TARGET(parser_state)
        )[0]
    if plans != RAM_PLANS_FROM_STATE(parser_state):
        pypeline.SET_AUTO_PIPELINE_RAM_PLAN_CACHE(plans)
        part, tool = parser_state.part, parser_state.syn_tool_name
        parser_state = AUTO_FSM.REPARSE(src_file, part, tool)
    return parser_state


def RAM_REQUIRES_RELAXED_VHDL(parser_state):
    return any(
        sum(p != "r" for p in e["options"]["ports"]) == 2
        for e in RAM_COLLECT(parser_state).values()
    )


def RAM_PREPARE_NATIVE(cli_part=None, cli_tool=None):
    """Return the profile needing re-import, without requiring installed tools.

    Honor replayed/explicit plans. Only bootstrap plans are reconciled after
    the entire source import has declared its PART and synthesis tool.
    """
    import pypeline
    import SYN
    import VIVADO

    entries = pypeline._auto_pipeline_ram_served
    if not entries:
        return None
    part = SYN._RECONCILE(
        "FPGA part", cli_part, "--part", pypeline._part_registry, 'PART("...")'
    )
    tool_name = SYN._RECONCILE(
        "synthesis tool",
        cli_tool,
        "--syn_tool",
        pypeline._syn_tool_registry,
        'SYN_TOOL("...")',
    )
    tool = SYN.GET_TOOL_MODULE(tool_name) if tool_name else SYN.PART_TO_TOOL(part)
    if tool_name and part and not SYN.TOOL_MATCHES_PART(tool, part):
        raise ValueError(f"Part '{part}' contradicts synthesis tool '{tool_name}'")
    target = "vivado" if tool is VIVADO else "ecp5"
    plans = pypeline.AUTO_PIPELINE_RAM_PLAN_CACHE()
    changed = False
    for key, entry in entries.items():
        if entry["from_cache"]:
            continue
        options = dict(entry["options"], start_latency=None)
        plan = RAM_CANDIDATES(**options, target=target)[0]
        plans[key] = plan
        changed |= plan != entry["plan"]
    if changed:
        pypeline.SET_AUTO_PIPELINE_RAM_PLAN_CACHE(plans)
        return target
    return None


def RAM_RESOURCE_SCORE(resources):
    """Compare area within a backend; preserve raw counts in the history."""
    if any(key in resources for key in ("RAMB18", "RAMB36", "LUT", "FF")):
        return (
            resources.get("RAMB18", 0) + 2 * resources.get("RAMB36", 0),
            resources.get("LUT", 0),
            resources.get("FF", 0),
        )
    return (
        resources.get("DP16KD", 0),
        resources.get("LUT4", 0),
        resources.get("DFF", 0),
    )


def RAM_REPORT_PLANS(parser_state):
    return {
        entry["key"]: dict(
            entry["options"],
            **entry["plan"].record(),
            constraints={
                k: entry["options"][k]
                for k in ("latency", "start_latency", "max_latency")
            },
        )
        for entry in RAM_COLLECT(parser_state).values()
    }


def RAM_SEARCH(parser_state, args, src_file, build, schedule_call_sites=None):
    """Measure a bounded frontier, then trim each RAM against the whole design.

    Advancing all groups permits progress when several RAMs tie for the critical
    path. Per-group trim and same-latency probes recover unnecessary registers.
    Every probe uses the ordinary logic sweep, so RAM/operator timing is checked
    together. No fractional pipeline cut ever enters a memory. Plan re-parses
    schedule AUTO_FSM call sites new to the build with schedule_call_sites
    (AUTO_FSM.REPARSE).
    """
    import AUTO_FSM
    import SYN
    import SWEEP
    import pypeline

    RAM_VALIDATE_BACKEND(parser_state)
    entries = {e["key"]: e for e in RAM_COLLECT(parser_state).values()}
    choices = {
        key: RAM_CANDIDATES(**entry["options"], target=RAM_TARGET(parser_state))
        for key, entry in entries.items()
    }
    initial = RAM_PLANS_FROM_STATE(parser_state)
    history, measured = [], {}
    original_part = parser_state.part

    def evaluate(plans, state=None):
        signature = tuple(sorted(plans.items()))
        pypeline.SET_AUTO_PIPELINE_RAM_PLAN_CACHE(plans)
        if state is None:
            pypeline.SET_AUTO_PIPELINE_LATENCY_CACHE({})
            state = AUTO_FSM.REPARSE(
                src_file, original_part, schedule_call_sites=schedule_call_sites
            )
            if set(RAM_PLANS_FROM_STATE(state)) != set(initial):
                raise ValueError(
                    "auto-pipelined RAM call sites changed during plan re-elaboration"
                )
            WRITE_0_ADDED_CLKS_INIT_FILES(state)
        print(
            "AUTO_PIPELINE_RAM candidate: "
            + ", ".join(f"{k[:12]} {p.record()}" for k, p in sorted(plans.items())),
            flush=True,
        )
        state, timing = build(state)
        report = SYN.RUN_MULTIMAIN_SYN(
            state, timing, run_purpose="ram_candidate_validation"
        )
        clocks, _ = SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH(state)
        mhz = {
            clk: 1000.0 / path.path_delay_ns
            for clk, path in report.path_reports.items()
            if path.path_delay_ns
        }
        ratios = [
            frequency / clocks[clk] for clk, frequency in mhz.items() if clocks.get(clk)
        ]
        met = not getattr(timing, "sweep_timing_failures", []) and all(
            r >= 1.0 for r in ratios
        )
        resources = getattr(report, "ram_resources", {})
        record = dict(
            iteration=len(history),
            plans={k: p.record() for k, p in plans.items()},
            achieved_mhz=mhz,
            met=met,
            resources=resources,
        )
        history.append(record)
        # Prefer meeting the goal, fewer cycles, then lower area. On failure
        # retain the highest measured worst-clock/goal ratio.
        area = RAM_RESOURCE_SCORE(resources)
        score = (
            met,
            -sum(p.latency for p in plans.values())
            if met
            else min(ratios or [min(mhz.values(), default=0)]),
            tuple(-n for n in area),
            -sum(p.latency for p in plans.values()),
        )
        result = (score, dict(plans), state, timing, record)
        measured[signature] = result
        return result

    best = evaluate(initial, parser_state)
    has_goal = any(SYN.GET_TARGET_MHZ(main, best[2]) for main in best[2].main_mhz)
    if has_goal:
        for step in range(max(map(len, choices.values()))):
            plans = {
                key: options[min(step, len(options) - 1)]
                for key, options in choices.items()
            }
            signature = tuple(sorted(plans.items()))
            trial = measured.get(signature) or evaluate(plans)
            if trial[0] > best[0]:
                best = trial
            if best[0][0]:
                break
        if best[0][0]:
            # A passing joint trim reaches the minimum possible total latency
            # in one measured build. If it fails, retain the ordinary per-group
            # probes below: independently feasible reductions can still win.
            plans = {
                key: min(options, key=lambda p: p.latency)
                for key, options in choices.items()
            }
            signature = tuple(sorted(plans.items()))
            trial = measured.get(signature) or evaluate(plans)
            if trial[0] > best[0]:
                best = trial
            for key in sorted(choices):
                for plan in sorted(choices[key], key=lambda p: p.latency):
                    if plan.latency > best[1][key].latency:
                        continue
                    plans = dict(best[1], **{key: plan})
                    signature = tuple(sorted(plans.items()))
                    trial = measured.get(signature) or evaluate(plans)
                    if trial[0] > best[0]:
                        best = trial

    # Reinstall the winning graph and regenerate final files/history after
    # losing probes. Cached synthesis results make this confirmation cheap.
    winner = evaluate(best[1]) if history[-1] is not best[4] else best
    state, timing = winner[2], winner[3]
    pypeline.SET_AUTO_PIPELINE_RAM_PLAN_CACHE(best[1])
    if not winner[0][0]:
        reason = "auto-pipelined RAM latency limit or useful BRAM subdivision exhausted"
        print("AUTO_PIPELINE_RAM: " + reason, flush=True)
        timing.sweep_timing_failures = [
            (main, goal, achieved, reason + "; " + why)
            for main, goal, achieved, why in getattr(
                timing, "sweep_timing_failures", []
            )
        ]
    timing.auto_pipeline_ram_history = history
    output = os.path.join(SYN.SYN_OUTPUT_DIRECTORY, SYN.TOP_LEVEL_MODULE)
    os.makedirs(output, exist_ok=True)
    with open(os.path.join(output, "auto_pipeline_ram_history.json"), "w") as f:
        json.dump(
            dict(
                target=RAM_TARGET(state),
                part=state.part,
                selected=RAM_REPORT_PLANS(state),
                iterations=history,
            ),
            f,
            indent=2,
        )
    for key, plan in best[1].items():
        print(
            f"AUTO_PIPELINE_RAM {key}: {plan.latency} clocks, {plan.banks} banks, read_after_write_gap={plan.read_after_write_gap}",
            flush=True,
        )
    SWEEP.WRITE_SWEEP_HISTORY(state, timing, build_complete=True)
    return state, timing


def DO_SWEEP_AND_AUTO_PIPELINE(
    parser_state, args, src_file, _ram_search=True, schedule_call_sites=None
):
    """Measure delays, run the throughput sweep, then converge AUTO_PIPELINE
    .latency feedback -- i.e. everything between "here is an elaborated design"
    and "here is a pipelined design whose Python agrees with what was built".

    Factored out of DO_PIPELINED_BUILD because AUTO_FSM.DO_SCHEDULE_PASSES wraps this
    whole thing in an outer loop of its own (schedule the FSMs -> re-elaborate ->
    build; if an FSM is blamed for missing timing, reschedule it into more states and
    go again). Returns the final (parser_state, multimain_timing_params): the
    AUTO_PIPELINE loop below re-parses the design internally, so the parser_state
    handed in is not necessarily the one that comes back out. Those re-parses
    schedule AUTO_FSM call sites new to the build with schedule_call_sites, the
    AUTO_FSM loop's scheduler (AUTO_FSM.REPARSE).
    """
    import SWEEP

    if RAM_COLLECT(parser_state):
        RAM_VALIDATE_BACKEND(parser_state)
        if _ram_search and not args.comb and not args.yosys_json and not args.no_sweep:
            return RAM_SEARCH(
                parser_state, args, src_file,
                lambda state: DO_SWEEP_AND_AUTO_PIPELINE(
                    state, args, src_file, False, schedule_call_sites
                ),
                schedule_call_sites,
            )

    if not args.comb and not args.yosys_json:
        if src_file.endswith(".py"):
            # Before any synthesis time is spent on a design that can't work
            AUTO_MULTI_CYCLE.CHECK_AUTO_MULTI_CYCLE_TAGS_READ(parser_state)
        print(
            "================== Adding Timing Information from Synthesis Tool ================================",
            flush=True,
        )
        parser_state = SYN.ADD_PATH_DELAY_TO_LOOKUP(parser_state)

    print(
        "================== Beginning Throughput Sweep ================================",
        flush=True,
    )
    SWEEP.LOAD_LATENCY_MEMORY_LOCKS(parser_state)
    multimain_timing_params = SWEEP.TRY_LATENCY_MEMORY_REPLAY(parser_state, args)
    if multimain_timing_params is None:
        multimain_timing_params = SWEEP.DO_THROUGHPUT_SWEEP(
            parser_state,
            coarse_only=args.coarse,
            starting_guess_latency=args.start,
            do_incremental_guesses=not (args.sweep),
            comb_only=args.comb,
            stop_at_latency=args.stop,
        )

    if src_file.endswith(".py") and not args.comb and not args.yosys_json:
        parser_state, multimain_timing_params = DO_AUTO_PIPELINE_LATENCY_PASSES(
            parser_state, multimain_timing_params, src_file, schedule_call_sites
        )

    return parser_state, multimain_timing_params


def DO_PIPELINED_BUILD(parser_state, args, src_file):
    """Dispatch to the AUTO_FSM schedule-and-confirm loop when the design contains
    AUTO_FSM call sites, otherwise straight to the sweep + AUTO_PIPELINE convergence
    flow. Both paths return (parser_state, multimain_timing_params)."""
    auto_fsm_possible = (
        src_file.endswith(".py") and not args.comb and not args.yosys_json
    )
    if auto_fsm_possible:
        import AUTO_FSM

        auto_fsm_possible = AUTO_FSM.DESIGN_HAS_AUTO_FSM(parser_state)
    if auto_fsm_possible:
        import AUTO_FSM

        return AUTO_FSM.DO_SCHEDULE_PASSES(parser_state, args, src_file)
    return DO_SWEEP_AND_AUTO_PIPELINE(parser_state, args, src_file)


def WRITE_COMB_FINAL_FILES(parser_state):
    """Write the final top and file list for a --comb or --no_synth build.

    Every such build writes them, whichever synthesis tool is found: CI scripts
    read vhdl_files.txt from a --no_synth build (#407). Return the timing
    params for fixed latency regions. With no fixed latency above zero,
    WRITE_FINAL_FILES uses the zero-added-clocks table for None.
    """
    comb_timing_params = BUILD_FIXED_AUTO_PIPELINE_TIMING_PARAMS(parser_state)
    SYN.WRITE_FINAL_FILES(comb_timing_params, parser_state)
    return comb_timing_params


def SWITCH_TO_FIXED_ONLY_BUILD(parser_state, src_file):
    """No synthesis tool for the part: the build continues as --comb --no_synth.
    The design was elaborated for a sweep; without one, start_latency= values
    and starting latencies its Python already read no longer describe the
    hardware, so the build mode becomes "fixed_only", the starting latencies
    are dropped, and a .py design that was served one is re-elaborated (and
    its zero-clock files rewritten). Returns the (maybe re-parsed)
    parser_state."""
    import pypeline
    import PY_TO_LOGIC

    pypeline.SET_AUTO_PIPELINE_BUILD_MODE("fixed_only")
    seeds_applied = pypeline.LATENCY_SEEDS_APPLIED()
    pypeline.SET_LATENCY_SEEDS({})
    if src_file.endswith(".py") and (
        seeds_applied
        or any(
            ap.fixed_latency is None and value
            for ap, value in pypeline._auto_pipeline_served
        )
    ):
        print(
            "Re-elaborating: AUTO_PIPELINE start_latency= values and starting "
            "latencies read during parsing do not apply without a synthesis "
            "tool...",
            flush=True,
        )
        parser_state = PY_TO_LOGIC.PARSE_FILE(src_file)
        WRITE_0_ADDED_CLKS_INIT_FILES(parser_state)
    return parser_state


# Entity files WRITE_ALL_NON_ZERO_CLK_VHDL_FILES rendered in this process.
# Within one build an entity name fixes its rendered content (design source is
# frozen and the name carries the timing hash), so a file written earlier in
# the run is skipped. A file found on disk from an EARLIER run is not trusted:
# the timing hash covers names and slices, not every detail of a function body
# (swapped operands keep every name), so it is rendered again; VHDL's
# WRITE_TEXT_IF_CHANGED leaves it untouched when identical.
_NON_ZERO_CLK_FILES_WRITTEN = set()


def WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(
    TimingParamsLookupTable, parser_state, extra_insts=None
):
    CHECK_ADDED_LATENCY_CONTEXTS(parser_state, TimingParamsLookupTable)
    # extra_insts: additional instances to write even though their own timing
    # params are empty - ancestors of modified instances whose rendered
    # entity (names of instantiated children) changed (see
    # INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES)
    entities_written = set()
    for inst_name_to_wr in TimingParamsLookupTable:
        wr_logic = parser_state.LogicInstLookupTable[inst_name_to_wr]
        wr_timing_params = TimingParamsLookupTable[inst_name_to_wr]
        needs_write = not wr_timing_params.IS_EMPTY() or (
            extra_insts is not None and inst_name_to_wr in extra_insts
        )
        if needs_write:
            # Same skips as the syn file list (GET_VHDL_FILES_TCL_TEXT_AND_TOP)
            if (
                wr_logic.is_vhdl_func
                or wr_logic.is_vhdl_expr
                or wr_logic.func_name == LOGIC.VHDL_FUNC_NAME
                or wr_logic.is_clock_crossing
            ):
                continue
            entity_name = VHDL.GET_ENTITY_NAME(
                inst_name_to_wr, wr_logic, TimingParamsLookupTable, parser_state
            )
            if entity_name not in entities_written:
                entities_written.add(entity_name)
                wr_syn_out_dir = SYN.GET_OUTPUT_DIRECTORY(wr_logic)
                if not os.path.exists(wr_syn_out_dir):
                    os.makedirs(wr_syn_out_dir)
                wr_filename = wr_syn_out_dir + "/" + entity_name + ".vhd"
                if wr_filename not in _NON_ZERO_CLK_FILES_WRITTEN:
                    _NON_ZERO_CLK_FILES_WRITTEN.add(wr_filename)
                    VHDL.WRITE_LOGIC_ENTITY(
                        inst_name_to_wr,
                        wr_logic,
                        wr_syn_out_dir,
                        parser_state,
                        TimingParamsLookupTable,
                    )


def INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES(TimingParamsLookupTable, parser_state):
    # The zero clock timing params table is deep copied from a cached master
    # with latency/hash caches already computed. Adding slices invalidates the
    # caches of the sliced instances themselves, but instances ABOVE a
    # modified instance still carry stale zero clock hashes - their entity
    # names and rendered contents (names of instantiated children) must change
    # too. Invalidate all ancestors of any modified instance and return the
    # ancestor set so callers can (re)write their entity files.
    marker = LOGIC.SUBMODULE_MARKER
    ancestors = set()
    for inst_name, timing_params in TimingParamsLookupTable.items():
        if timing_params.IS_EMPTY():
            continue
        toks = inst_name.split(marker)
        for i in range(1, len(toks)):
            ancestors.add(marker.join(toks[0:i]))
    for ancestor_inst in ancestors:
        if ancestor_inst in TimingParamsLookupTable:
            TimingParamsLookupTable[ancestor_inst].INVALIDATE_CACHE()
    return ancestors


def SET_INITIAL_COARSE_LATENCY_GUESS(
    inst_name, target_mhz, inst_sweep_state, parser_state, starting_guess_latency
):
    logic = parser_state.LogicInstLookupTable[inst_name]
    # Reasonable starting guess and coarse throughput strategy is dividing each main up to meet target
    # Dont even bother running multimain top as combinatorial logic
    inst_sweep_state.coarse_latency = 0
    inst_sweep_state.initial_guess_latency = 0
    if starting_guess_latency is None:
        if logic.delay is None or logic.delay_is_estimated:
            # Leaf presynth mode no longer force-synthesizes mains - measure
            # on demand (stateful-subtree funcs are skipped by MEASURE_DELAYS
            # and use their estimated delay for the initial guess; the coarse
            # loop grows from below and self-corrects)
            SYN.MEASURE_DELAYS([logic.func_name], parser_state)
            logic = parser_state.FuncLogicLookupTable[logic.func_name]
            if logic.delay is None:
                # No estimate either - derive one now
                SYN.ESTIMATE_HIER_PATH_DELAYS([logic.func_name], parser_state)
                logic = parser_state.FuncLogicLookupTable[logic.func_name]
        # The clocks the slowest pipeline needs, as a starting guess
        for pipeline in _COARSE_PIPELINES(inst_name, parser_state):
            if pipeline.constraint.upper_bound() is None:
                scheduler = _SCHEDULER(
                    pipeline.func_name, parser_state, inst_sweep_state.schedulers
                )
                clks = scheduler.clocks_for_budget(1000.0 / target_mhz)
                inst_sweep_state.coarse_latency = max(
                    inst_sweep_state.coarse_latency, clks
                )
        inst_sweep_state.initial_guess_latency = inst_sweep_state.coarse_latency
    else:
        if FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
            logic.func_name, parser_state
        ):
            inst_sweep_state.coarse_latency = starting_guess_latency
            inst_sweep_state.initial_guess_latency = starting_guess_latency


def _COARSE_PIPELINES(inst, parser_state):
    """What a coarse sweep of `inst` gives registers, the inner pipelines first"""
    regions = COLLECT_AUTO_PIPELINE_REGIONS(parser_state, scope_inst=inst)
    subtrees = COLLECT_CUT_SUBTREES(inst, parser_state)
    return _INNER_FIRST(
        regions + COLLECT_PLANNED_PIPELINES(subtrees, regions, parser_state)
    )


def _PLACE_COARSELY(inst, latency, parser_state, tpl, schedulers):
    """Give the pipelines under `inst` registers for `latency` clocks: exactly that many
    where the longest stage stays the slowest of all, elsewhere as few as keep up with
    it. A latency= or max_latency= limits its own call site. Returns {pipeline: clocks}
    of those without a limit, the HeldPipeline of `inst` itself (None: it is none), and
    the clocks beyond which none shortens a stage of the slowest."""
    pipelines = [
        pipeline
        for pipeline in _COARSE_PIPELINES(inst, parser_state)
        if not (
            isinstance(pipeline, AutoPipelineRegion)
            and _TAKE_HELD_REGION(pipeline, parser_state, tpl)
        )
    ]
    limits = {pipeline: pipeline.constraint.upper_bound() for pipeline in pipelines}

    def all_of_them(pipeline):
        if pipeline.constraint.is_fixed():
            return limits[pipeline]
        return min(filter(lambda n: n is not None, (latency, limits[pipeline])))

    def schedule_each(clocks_for):
        held, scheduled = {}, {}
        for pipeline in pipelines:
            scheduler = _SCHEDULER(
                pipeline.func_name,
                parser_state,
                schedulers,
                held=_HELD_INSIDE(pipeline.inst, held),
            )
            schedule = scheduler.for_latency(clocks_for(pipeline, scheduler))
            scheduled[pipeline] = (schedule, scheduler)
            held[pipeline.inst] = SCHEDULED_AS_HELD(schedule, schedule.latency, 0)
        return scheduled

    longest_ns = {
        pipeline: schedule.longest_stage_ns()
        for pipeline, (schedule, _) in schedule_each(
            lambda pipeline, scheduler: all_of_them(pipeline)
        ).items()
    }
    slowest_ns = max(
        (longest_ns[p] for p in pipelines if limits[p] is None), default=0.0
    )

    def takes_all(pipeline):
        return pipeline.constraint.is_fixed() or (
            limits[pipeline] is None
            and longest_ns[pipeline] >= slowest_ns - SCHEDULE_SAME_NS
        )

    def enough_clocks(pipeline, scheduler):
        clocks = all_of_them(pipeline)
        if takes_all(pipeline):
            return clocks
        return min(clocks, scheduler.at_budget(slowest_ns).latency)

    clocks, itself, most_useful = {}, None, 0
    for pipeline, (schedule, scheduler) in schedule_each(enough_clocks).items():
        realized = schedule.latency
        if takes_all(pipeline):
            realized = max(realized, all_of_them(pipeline))
        _PLACE_PIPELINE(pipeline, schedule, realized, scheduler, parser_state, tpl)
        if limits[pipeline] is None:
            clocks[pipeline] = realized
            if takes_all(pipeline):
                most_useful = max(most_useful, scheduler.at_budget(0.0).latency)
        if pipeline.inst == inst:
            itself = SCHEDULED_AS_HELD(schedule, realized, realized)
    return clocks, itself, most_useful


def BUILD_AND_WRITE_COARSE_TIMING_PARAMS(
    inst_name, logic, inst_sweep_state, parser_state
):
    """The coarse sweep's next candidate, written to files: coarse_latency clocks for
    what is under this instance (_PLACE_COARSELY). Where @pipeline_latency calls inside
    take more already, coarse_latency becomes what was built."""
    print("Building timing params starting without added pipelining...", flush=True)
    # TODO dont need full copy of all other inst being zero clock too
    TimingParamsLookupTable = GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
    print(
        f"{logic.func_name}: placing registers for {inst_sweep_state.coarse_latency} "
        "clocks latency...",
        flush=True,
    )
    try:
        (
            clocks,
            inst_sweep_state.coarse_held,
            inst_sweep_state.most_useful_latency,
        ) = _PLACE_COARSELY(
            inst_name,
            inst_sweep_state.coarse_latency,
            parser_state,
            TimingParamsLookupTable,
            inst_sweep_state.schedulers,
        )
    except AutoPipelineLatencyInfeasible as err:
        sys.exit(str(err))
    if clocks:
        inst_sweep_state.coarse_latency = max(clocks.values())
    ancestor_insts = INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES(
        TimingParamsLookupTable, parser_state
    )

    # Fast one time loop writing only files that have non default,>0 latency
    print("Updating output files...", flush=True)
    WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(
        TimingParamsLookupTable, parser_state, ancestor_insts
    )
    # Write estimate of FF usage
    SYN.WRITE_REGISTERS_ESTIMATE_FILE(parser_state, TimingParamsLookupTable, inst_name)
    SYN.WRITE_AREA_ESTIMATE_FILE(parser_state, TimingParamsLookupTable, inst_name)

    return TimingParamsLookupTable


def COLLECT_CUT_SUBTREES(main_inst, parser_state):
    """Maximal subtrees whose callers can absorb compiler-added latency."""
    subtrees = []

    def rec(inst, logic, absorbing):
        if absorbing and logic.CAN_HAVE_ADDED_LATENCY(parser_state):
            if FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
                logic.func_name, parser_state
            ):
                subtrees.append(inst)
            return
        for local, func in logic.submodule_instances.items():
            if logic.SUB_HAS_AUTO_PIPELINE_IN_HIER(local, parser_state):
                rec(
                    inst + LOGIC.SUBMODULE_MARKER + local,
                    parser_state.FuncLogicLookupTable[func],
                    local in logic.sub_inst_to_auto_pipeline_latency,
                )

    rec(main_inst, parser_state.LogicInstLookupTable[main_inst], True)
    return subtrees


class PipelineStages:
    """Which stage of its pipeline each generated register ends, for timing reports.

    In the VHDL every function counts its own stages from 0. Here stage n is the
    whole pipeline's: its outermost function, a root of COLLECT_CUT_SUBTREES, has the
    same numbers in both. Make one per report, because latencies change between runs.
    """

    def __init__(self, parser_state, TimingParamsLookupTable):
        self.parser_state = parser_state
        self.lookup = TimingParamsLookupTable
        self.roots = {
            root
            for main_inst in getattr(parser_state, "main_mhz", {})
            for root in COLLECT_CUT_SUBTREES(main_inst, parser_state)
            # A combinational MAIN is a pipeline before it has registers. One that
            # holds state, at any depth, and has none isn't one.
            if root != main_inst
            or self.LATENCY(root)
            or not SYN.FUNC_SUBTREE_HAS_STATE(
                parser_state.LogicInstLookupTable[root].func_name, parser_state
            )
        }
        self._starts = {}  # instance -> START
        self._calls = {}  # instance -> {call in it: its own stage they start in}

    def PIPELINE(self, inst):
        """The outermost function of the pipeline that inst is part of, or None."""
        while inst and inst not in self.roots:
            inst = inst.rpartition(LOGIC.SUBMODULE_MARKER)[0]
        return inst or None

    def LATENCY(self, inst):
        params = self.lookup.get(inst)
        if params is None:
            return None
        return params.GET_TOTAL_LATENCY(self.parser_state, self.lookup)

    def START(self, inst):
        """The stage in which inst's inputs arrive. None outside a pipeline, and for
        a call in no stage: it computes a constant."""
        if inst not in self._starts:
            start = None
            if inst in self.roots:
                start = 0
            elif self.PIPELINE(inst) is not None:
                parent, _marker, call = inst.rpartition(LOGIC.SUBMODULE_MARKER)
                parent_start = self.START(parent)
                offset = self._CALL_STAGE(parent, call)
                if parent_start is not None and offset is not None:
                    start = parent_start + offset
            self._starts[inst] = start
        return self._starts[inst]

    def _CALL_STAGE(self, inst, call):
        if inst not in self._calls:
            pipeline_map = GET_PIPELINE_MAP(
                inst,
                self.parser_state.LogicInstLookupTable[inst],
                self.parser_state,
                self.lookup,
            )
            # Input registers come before the function's own stage 0.
            first = int(bool(self.lookup[inst]._has_input_regs))
            self._calls[inst] = {
                local: first + stage_info.stage_num
                for stage_info in pipeline_map.stage_infos
                for level_info in stage_info.submodule_level_infos
                for local in level_info.submodule_insts
            }
        return self._calls[inst].get(call)

    def REGISTER_STAGE(self, inst, kind, number=0):
        """The stage that a register of inst ends, or None. kind is "input" or
        "output" for a register at inst's edge, or "stage" for number n of
        REG_STAGE<n>_... and raw_hdl_pipeline(n)."""
        start = self.START(inst)
        if start is None:
            return None
        if kind == "input":
            return start
        if kind == "output":
            return start + self.LATENCY(inst) - 1
        return start + int(bool(self.lookup[inst]._has_input_regs)) + number


def COLLECT_PIPELINE_DELAY_REQUIREMENTS(parser_state, root_func_names=None):
    """Geometry dependency roots, measurable hierarchy, and its frontier sets.

    Atomic surroundings need estimates, not standalone hierarchy measurements.
    Their primitive dependencies are included without authorizing added latency.
    Explicit roots are independent consumers (fixed-latency regions or AUTO_FSM).
    """
    needed, eligible, frontier = set(), set(), set()
    visited = set()

    def rec(inst, absorbing, is_root=False, parent_has_state=False):
        logic = parser_state.LogicInstLookupTable[inst]
        needed.add(logic.func_name)
        needed.update(logic.submodule_instances.values())
        has_state = SYN.FUNC_SUBTREE_HAS_STATE(logic.func_name, parser_state)
        if absorbing and not has_state:
            eligible.add(logic.func_name)
            if is_root or parent_has_state:
                frontier.add(logic.func_name)
        context = (inst, absorbing)
        if context in visited:
            return
        visited.add(context)
        for local, func in logic.submodule_instances.items():
            child = parser_state.FuncLogicLookupTable[func]
            if SYN.LOGIC_IS_ZERO_DELAY(child, parser_state, allow_none_delay=True):
                continue
            can = child.CAN_HAVE_ADDED_LATENCY(parser_state)
            tagged = local in logic.sub_inst_to_auto_pipeline_latency
            child_absorbing = can and (absorbing or tagged)
            child_inst = inst + LOGIC.SUBMODULE_MARKER + local
            if child_absorbing and not SYN.FUNC_SUBTREE_HAS_STATE(func, parser_state):
                eligible.add(func)
                if has_state:
                    frontier.add(func)
            if (
                child.submodule_instances
                and child.vhdl_module_text is None
                and (
                    logic.SUB_HAS_AUTO_PIPELINE_IN_HIER(local, parser_state)
                    or (absorbing and can)
                )
            ):
                rec(child_inst, child_absorbing, parent_has_state=has_state)

    if root_func_names is None:
        for main in parser_state.main_mhz:
            if SYN.GET_TARGET_MHZ(main, parser_state, allow_no_syn_tool=True) is None:
                continue
            for inst in COLLECT_CUT_SUBTREES(main, parser_state):
                rec(inst, ADDED_LATENCY_BLOCKER(inst, parser_state) is None, True)
        # Goal-less MAINs still enforce explicit latency constraints and seeds.
        for region in COLLECT_AUTO_PIPELINE_REGIONS(parser_state):
            rec(region.inst, ADDED_LATENCY_BLOCKER(region.inst, parser_state) is None, True)
    else:
        for func in sorted(root_func_names):
            instances = parser_state.FuncToInstances.get(func, ())
            if instances:
                inst = sorted(instances)[0]
                rec(
                    inst,
                    parser_state.LogicInstLookupTable[inst].CAN_HAVE_ADDED_LATENCY(
                        parser_state
                    ),
                    True,
                )

    return needed, eligible, frontier


def FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(func_name, parser_state):
    # Immediate yes if is raw HDL with no submodules and is sliceable, has delay
    func_logic = parser_state.FuncLogicLookupTable[func_name]
    if len(func_logic.submodule_instances) == 0:
        return not SYN.LOGIC_IS_ZERO_DELAY(func_logic, parser_state, allow_none_delay=True)
    # Recurse into submodule if can use pipelining
    # Return true if any submodule is true
    if func_logic.CAN_USE_AUTOPIPELINING(parser_state):
        for sub_inst in func_logic.submodule_instances:
            sub_func_name = func_logic.submodule_instances[sub_inst]
            if FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL(
                sub_func_name, parser_state
            ):
                return True
    return False


_FUNC_SUBTREE_HAS_AUTO_PIPELINE_cache = {}


def FUNC_SUBTREE_HAS_AUTO_PIPELINE(func_name, parser_state):
    # Does this func (or anything below it) contain an AUTO_PIPELINE-tagged
    # call site? Such funcs are on the pipelining "estimate chain": slicing
    # descends through them, so their geometry (and thus submodule delays
    # along the way) is needed.
    if func_name in _FUNC_SUBTREE_HAS_AUTO_PIPELINE_cache:
        return _FUNC_SUBTREE_HAS_AUTO_PIPELINE_cache[func_name]
    logic = parser_state.FuncLogicLookupTable[func_name]
    rv = len(logic.sub_inst_to_auto_pipeline_latency) > 0
    if not rv:
        for sub_func_name in logic.submodule_instances.values():
            if sub_func_name in parser_state.FuncLogicLookupTable:
                if FUNC_SUBTREE_HAS_AUTO_PIPELINE(sub_func_name, parser_state):
                    rv = True
                    break
    _FUNC_SUBTREE_HAS_AUTO_PIPELINE_cache[func_name] = rv
    return rv


def BUILD_FIXED_AUTO_PIPELINE_TIMING_PARAMS(parser_state):
    """Timing params for builds that run no throughput sweep (--comb,
    --no_synth, --yosys_json): zero added pipelining everywhere EXCEPT fixed
    AUTO_PIPELINE(func, latency=N) call sites (and C `#pragma AUTOPIPELINE N`),
    which get exactly N registers -- a fixed latency is a functional contract
    (.latency reads N, native sim delays by N), not a timing hint, so every
    build honors it.

    Placing N registers well still needs delays, so only those call sites'
    subtrees are measured (ADD_PATH_DELAY_TO_LOOKUP rooted at their funcs) and
    planned with the sweep's own count-targeted region enforcement. Without a
    timing-capable tool (no tool installed for the PART, or --yosys_json) the
    PyRTL delay model is borrowed for that measurement: the latency is exact,
    the stage balance an estimate.

    Returns None -- today's zero-added-pipelining path, untouched -- when the
    design has no fixed latency > 0. Memoized on parser_state (a --comb build
    asks twice: final files, then the comb characterization synthesis)."""
    cached = getattr(parser_state, "_fixed_auto_pipeline_timing_params", None)
    if cached is not None:
        return cached
    regions = COLLECT_AUTO_PIPELINE_REGIONS(parser_state, fixed_only=True)
    if not any(region.constraint.latency > 0 for region in regions):
        return None
    previous_tool = SYN.SYN_TOOL
    SYN.PART_SET_TOOL(parser_state.part, allow_fail=True)
    borrowed_tool = SYN.SYN_TOOL is None or OPEN_TOOLS.YOSYS_JSON_ONLY
    if borrowed_tool:
        print(
            "WARNING: no timing-capable synthesis tool for this build; placing "
            "fixed AUTO_PIPELINE latency= registers using PyRTL delay estimates "
            "(the latency is exact, the stage balance is estimated).",
            flush=True,
        )
        SYN.SYN_TOOL = PYRTL
    try:
        print(
            "================== Measuring Delays for Fixed AUTO_PIPELINE "
            "Latencies ================================",
            flush=True,
        )
        SYN.ADD_PATH_DELAY_TO_LOOKUP(
            parser_state,
            root_func_names=sorted(
                {r.func_name for r in regions if r.constraint.latency > 0}
            ),
        )
        TimingParamsLookupTable = GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
        try:
            TimingParamsLookupTable = ENFORCE_AUTO_PIPELINE_REGIONS(
                regions, parser_state, TimingParamsLookupTable
            )
        except AutoPipelineLatencyInfeasible as err:
            sys.exit(str(err))
    finally:
        if borrowed_tool:
            SYN.SYN_TOOL = previous_tool
    # Written for the build's own tool, not the borrowed one (SYN.TOOL_USES_YOSYS)
    ancestor_insts = INVALIDATE_MODIFIED_INST_ANCESTOR_CACHES(
        TimingParamsLookupTable, parser_state
    )
    WRITE_ALL_NON_ZERO_CLK_VHDL_FILES(
        TimingParamsLookupTable, parser_state, ancestor_insts
    )
    CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED(parser_state, TimingParamsLookupTable)
    for region in regions:
        print(
            f"AUTO_PIPELINE {region.label()} ({region.constraint.describe()}): "
            f"{region.realized} clk(s) built at {region.inst}",
            flush=True,
        )
    multimain_timing_params = MultiMainTimingParams()
    multimain_timing_params.TimingParamsLookupTable = TimingParamsLookupTable
    parser_state._fixed_auto_pipeline_timing_params = multimain_timing_params
    return multimain_timing_params


def UPDATE_PIPELINE_MIN_PERIOD_CACHE(
    timing_report, TimingParamsLookupTable, parser_state, inst_name=None
):
    return  # Disabled for now - wasnt using anyway...
    # Make dir if needed
    cache_dir = SYN.GET_PATH_DELAY_CACHE_DIR(parser_state, "pipeline_min_period")
    if not os.path.exists(cache_dir):
        os.makedirs(cache_dir)

    # pipeline 'number' record in filename is size of largest slice 0..1.0
    # Find all pipelined cachable func instances
    cacheable_pipelined_instances = set()
    for func_inst, timing_params in TimingParamsLookupTable.items():
        func_logic = parser_state.LogicInstLookupTable[func_inst]
        # Cacheable non user code?
        if SYN.IS_USER_CODE(func_logic, parser_state):
            continue
        # Pipelined?
        if len(timing_params._slices) <= 0:
            continue
        # Func is inside the func inst being talked about?
        if inst_name:
            if func_inst.startswith(inst_name):
                cacheable_pipelined_instances.add(func_inst)
        else:
            cacheable_pipelined_instances.add(func_inst)

    # Organize timing report into main func -> period ns
    # Includes logic for inst name coarse or multi main top
    main_to_period = {}
    if len(parser_state.main_mhz) == 1:  # TODO --coarse like finding of main needed?
        the_main_inst = list(parser_state.main_mhz.keys())[0]
        if len(timing_report.path_reports) > 1:
            raise Exception("Should only be one path group in timing report!")
        main_to_period[the_main_inst] = list(timing_report.path_reports.values())[
            0
        ].path_delay_ns
    elif inst_name:
        the_main_inst = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
            inst_name, parser_state
        )
        if len(timing_report.path_reports) > 1:
            raise Exception("Should only be one path group in timing report!")
        main_to_period[the_main_inst] = list(timing_report.path_reports.values())[
            0
        ].path_delay_ns
    else:
        for reported_clock_group in timing_report.path_reports:
            path_report = timing_report.path_reports[reported_clock_group]
            some_main_insts = SYN.GET_MAIN_INSTS_FROM_PATH_REPORT(
                path_report, parser_state, TimingParamsLookupTable
            )
            for main_inst in some_main_insts:
                main_to_period[main_inst] = path_report.path_delay_ns

    # For each pipelined instance try to update cache with
    # period from its main func
    for func_inst in cacheable_pipelined_instances:
        timing_params = TimingParamsLookupTable[func_inst]
        func_logic = parser_state.LogicInstLookupTable[func_inst]
        main_inst = LOGIC.RECURSIVE_FIND_MAIN_FUNC_FROM_INST(
            func_inst, parser_state
        )
        # Sometimes, especally when finally meeting timing,
        # the timing report might not have a critical path through
        # a cacheable pipelined instance
        # Could assume met timing, but for now just skip...
        if main_inst not in main_to_period:
            continue
        period_ns = main_to_period[main_inst]
        # Try to update cache
        # What is slicing, specifically largest slice?
        slice_sizes = RAW_VHDL.SLICES_TO_SIZE_LIST(timing_params._slices)
        max_slice_size = max(slice_sizes)
        func_key = SYN.GET_CACHED_LOGIC_FILE_KEY(func_logic, parser_state)
        # Does the file exist?
        out_filepath = cache_dir + "/" + func_key + f"_{max_slice_size:.2f}.delay"
        if not os.path.exists(out_filepath):
            f = open(out_filepath, "w")
            f.write(str(period_ns))
            f.close()
        # Enforce monotonic smaller slicing always increases fmax in cache
        func_cache_files = Path(cache_dir).glob(f"{func_key}*")
        for func_cache_filepath in func_cache_files:
            func_cache_file = os.path.basename(str(func_cache_filepath))
            cached_slice_size = float(
                func_cache_file.replace(".delay", "").split("_")[-1]
            )
            # those with smaller slices than current
            if cached_slice_size < max_slice_size:
                # Should have better timing
                f = open(func_cache_filepath, "r")
                cached_period_ns = float(f.read())
                f.close()
                # Update if not...
                if period_ns < cached_period_ns:
                    f = open(func_cache_filepath, "w")
                    f.write(str(period_ns))
                    f.close()
            # Those with larger slices should not be fast
            elif cached_slice_size > max_slice_size:
                # Should not have better timing
                f = open(func_cache_filepath, "r")
                cached_period_ns = float(f.read())
                f.close()
                # Update as needed
                if cached_period_ns < period_ns:
                    f = open(out_filepath, "w")
                    f.write(str(cached_period_ns))
                    f.close()


def WRITE_ALL_ZERO_CLK_VHDL(parser_state, ZeroClkTimingParamsLookupTable):
    # All instances are zero clock so just pick any instance
    for func_name in parser_state.FuncLogicLookupTable:
        if func_name in parser_state.FuncToInstances:
            inst_name = list(parser_state.FuncToInstances[func_name])[0]
            logic = parser_state.FuncLogicLookupTable[func_name]
            # ONly write non vhdl
            if (
                logic.is_vhdl_func
                or logic.is_vhdl_expr
                or (logic.func_name == LOGIC.VHDL_FUNC_NAME)
            ):
                continue
            # Dont write clock cross funcs
            if logic.is_clock_crossing:
                continue
            # Dont write FSM funcs
            if logic.is_fsm_clk_func:
                continue
            # print("Writing function:", func_name, "...", flush=True)
            syn_out_dir = SYN.GET_OUTPUT_DIRECTORY(logic)
            if not os.path.exists(syn_out_dir):
                os.makedirs(syn_out_dir, exist_ok=True)
            VHDL.WRITE_LOGIC_ENTITY(
                inst_name,
                logic,
                syn_out_dir,
                parser_state,
                ZeroClkTimingParamsLookupTable,
            )

    # Include a zero clock multi main top too
    print("Writing multi main top level files...", flush=True)
    multimain_timing_params = MultiMainTimingParams()
    multimain_timing_params.TimingParamsLookupTable = ZeroClkTimingParamsLookupTable
    is_final_top = False
    VHDL.WRITE_MULTIMAIN_TOP(parser_state, multimain_timing_params, is_final_top)
    # And clock cross entities
    VHDL.WRITE_CLK_CROSS_ENTITIES(parser_state, multimain_timing_params)


def WRITE_0_ADDED_CLKS_INIT_FILES(parser_state):
    # print("Building map of logic to be pipelined...", flush=True)
    SYN.PART_SET_TOOL(
        parser_state.part, allow_fail=True
    )  # Comb logic only might not have tool set
    ZeroAddedClocksTimingParamsLookupTable = (
        GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
    )
    multimain_timing_params = MultiMainTimingParams()
    multimain_timing_params.TimingParamsLookupTable = (
        ZeroAddedClocksTimingParamsLookupTable
    )
    # Write dir first if needed
    output_directory = SYN.SYN_OUTPUT_DIRECTORY
    if not os.path.exists(output_directory):
        os.makedirs(output_directory)
    # Write report of floating point module use - hi Victor!
    SYN.WRITE_FLOAT_MODULE_INSTANCES_REPORT(multimain_timing_params, parser_state)
    # Integers too..
    SYN.WRITE_INTEGER_MODULE_INSTANCES_REPORT(multimain_timing_params, parser_state)
    print(
        "Writing VHDL files for all functions (before any added pipelining)...",
        flush=True,
    )
    WRITE_ALL_ZERO_CLK_VHDL(parser_state, ZeroAddedClocksTimingParamsLookupTable)
    print(
        "Writing the constant struct+enum definitions as defined from C code...",
        flush=True,
    )
    VHDL.WRITE_C_DEFINED_VHDL_STRUCTS_PACKAGE(parser_state)
    print("Writing global wire definitions as parsed from C code...", flush=True)
    VHDL.WRITE_GLOBAL_WIRES_VHDL_PACKAGE(parser_state)
    # A Pypeline build lists its clock crossings; the tool, set above, picks
    # an async FIFO's hardware
    if getattr(parser_state, "pypeline_emission_names", None) is not None:
        import PY_TO_LOGIC

        PY_TO_LOGIC.WRITE_CLOCK_CROSSING_REPORT(parser_state, output_directory)

    # Copy pipelinec vhdl directory to output so users can export output directory alone
    shutil.copytree(
        f"{REPO_ABS_DIR()}/src/vhdl",
        SYN.SYN_OUTPUT_DIRECTORY + "/built_in",
        dirs_exist_ok=True,
    )


# ─────────────────────────────────────────────
# Registers by schedule
#
# The stage each operator of a pipeline starts in, and how many stages an
# adder, compare or MUX spans (docs/AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule).
# PipelineScheduler.at_budget walks the dataflow graph and gives every operator
# the earliest stage it fits in, for one budget of ns per stage; for_latency
# searches for the budget that suits a number of registers. PLACE_SCHEDULE writes
# a schedule into TimingParams, and GET_PIPELINE_MAP builds the pipeline from it.
# ─────────────────────────────────────────────

# Delays closer than this are equal, in ns
SCHEDULE_SAME_NS = 1e-6
# for_latency stops when it knows the smallest budget this closely, in ns
SCHEDULE_RESOLUTION_NS = 0.01

# A pipeline that isn't the scheduler's to change, inside one that is: a mini-sweep
# lock, or an AUTO_PIPELINE call site with registers of its own. The clocks its caller
# counts for it (none for a call site), the longest path from the registers in front of
# it to its own first ones, and the longest from its last ones to its outputs (None:
# it has no registers, and input_ns goes from inputs to outputs)
HeldPipeline = namedtuple("HeldPipeline", ("latency", "input_ns", "output_ns"))


# An arrival: when a value is ready, in ns after the registers of its stage.
#   None               a constant, never waited for
#   a number           all of it at once
#   (number, {k: a})   part k (a struct field or array index) at a, itself an
#                      arrival, and every part not listed at the number


def _latest_arrival(arrival):
    """When all of the value is ready (None: it is constant)."""
    if type(arrival) is not tuple:
        return arrival
    times = [arrival[0]] + [_latest_arrival(part) for part in arrival[1].values()]
    return max((time for time in times if time is not None), default=None)


def _part_arrival(arrival, path):
    """When the part at `path`, a sequence of fields and indices, is ready."""
    for key in path:
        if type(arrival) is not tuple:
            break
        arrival = arrival[1].get(key, arrival[0])
    return arrival


def _arrival_with_part(arrival, path, part_arrival):
    """The arrival of a value whose part at `path` was replaced."""
    if not path:
        return part_arrival
    rest, parts = arrival if type(arrival) is tuple else (arrival, {})
    parts = dict(parts)
    parts[path[0]] = _arrival_with_part(
        parts.get(path[0], rest), path[1:], part_arrival
    )
    return (rest, parts)


def _arrival_per_part(function, arrivals):
    """function(arrivals), called apart for every part that differs in one of them."""
    parts = {}
    for arrival in arrivals:
        if type(arrival) is tuple:
            parts.update(arrival[1])
    rest = function([a[0] if type(a) is tuple else a for a in arrivals])
    if not parts:
        return rest
    return (
        rest,
        {
            k: _arrival_per_part(function, [_part_arrival(a, (k,)) for a in arrivals])
            for k in parts
        },
    )


def _registered_arrival(arrival):
    """The arrival of the same value one or more stages later."""
    return None if arrival is None else 0.0


def _hashable_arrival(arrival):
    if type(arrival) is not tuple:
        return arrival
    parts = sorted((str(k), _hashable_arrival(part)) for k, part in arrival[1].items())
    return (arrival[0], tuple(parts))


class _FunctionGraph:
    """One function's submodules in dataflow order, and what drives their inputs.

    A driver is (submodule, output port), or (None, wire) for what is ready when
    the function starts (an input, a register, a global read), or None for a
    constant. GET_PIPELINE_MAP decides the real stages by the same
    rules."""

    def __init__(self, logic, parser_state):
        marker = LOGIC.SUBMODULE_MARKER
        at_start = {LOGIC.CLOCK_ENABLE_NAME}.union(
            logic.inputs,
            logic.state_regs,
            logic.feedback_vars,
            logic.read_only_global_wires,
        )

        def driver(wire):
            while wire is not None and not LOGIC.WIRE_IS_CONSTANT(wire):
                if LOGIC.WIRE_IS_SUBMODULE_PORT(wire, logic):
                    return tuple(wire.rsplit(marker, 1))
                if wire in at_start:
                    return (None, wire)
                wire = logic.wire_driven_by.get(wire)
            return None

        self.input_drivers = {}  # {submodule: {input port: driver}}
        clock_enabled = set()
        for local, func_name in logic.submodule_instances.items():
            callee = parser_state.FuncLogicLookupTable[func_name]
            ports = list(callee.inputs)
            if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(callee, parser_state):
                ports.append(LOGIC.CLOCK_ENABLE_NAME)
                clock_enabled.add(local)
            self.input_drivers[local] = {
                port: driver(logic.wire_driven_by.get(local + marker + port))
                for port in ports
            }
        self.output_drivers = {
            port: driver(logic.wire_driven_by.get(port)) for port in logic.outputs
        }

        waits_for = {
            local: {
                d[0] for d in drivers.values() if d is not None and d[0] is not None
            }
            for local, drivers in self.input_drivers.items()
        }
        users = {}
        for local, drivers in waits_for.items():
            for driving in drivers:
                users.setdefault(driving, []).append(local)
        # Submodules no input port but constants reaches: outside the pipeline,
        # their outputs are ready in every stage
        self.constant = set()
        self.order = []  # Every other submodule, after those that drive it
        ready = sorted(local for local, drivers in waits_for.items() if not drivers)
        for local in ready:  # Grows in the loop
            drivers = self.input_drivers[local].values()
            if (
                drivers
                and local not in clock_enabled
                and all(d is None or d[0] in self.constant for d in drivers)
            ):
                self.constant.add(local)
            else:
                self.order.append(local)
            for user in sorted(users.get(local, ())):
                waits_for[user].discard(local)
                if not waits_for[user]:
                    ready.append(user)
        if len(ready) != len(waits_for):
            stuck = sorted(set(waits_for) - set(ready))
            raise Exception(
                f"{logic.func_name} has a combinational loop through {stuck}"
            )


def SPLIT_WIDTH(logic, parser_state):
    """The bits of an adder, compare or MUX that is worth splitting, else None.

    A MUX is, where its delay depends on its width: a piece's select drives only the
    piece's bits. Many tools' delays don't show that (SYN.GET_MUX_CACHE_KEY)."""
    kind = RAW_VHDL.GET_LEAF_SPLIT_KIND(logic)
    if (
        logic.submodule_instances
        or kind not in (RAW_VHDL.SPLIT_KIND_BITS, RAW_VHDL.SPLIT_KIND_MUX_BITS)
        or not logic.CAN_HAVE_ADDED_LATENCY(parser_state)
    ):
        return None
    width = RAW_VHDL.GET_LEAF_BIT_WIDTH(logic, parser_state)
    if kind == RAW_VHDL.SPLIT_KIND_MUX_BITS and (
        SYN.GET_MUX_CACHE_KEY(width) == SYN.GET_MUX_CACHE_KEY(1)
    ):
        return None
    return width


def _NARROWER_OPERATORS(logic, width):
    """The (operator, bits) whose delays price the pieces of a `width`-bit adder,
    compare or MUX: the same operator at 1 bit and at the powers of two from 8 up to
    three quarters of its width, so all widths of an operator share a few. These have
    two unsigned operands of that many bits. If its own are others (a 32-bit count plus
    a 4-bit step), then also at its whole width, to compare it with."""
    prefix = LOGIC.BIN_OP_LOGIC_NAME_PREFIX + "_"
    if logic.func_name.startswith(LOGIC.MUX_LOGIC_NAME):
        operator = LOGIC.MUX_LOGIC_NAME
    elif logic.func_name.startswith(prefix):
        operator = logic.func_name[len(prefix) :].split("_")[0]
    else:
        operator = LOGIC.BIN_OP_PLUS_NAME  # An accumulator
    narrower = [(operator, 1)]
    bits = 8
    while bits <= 0.75 * width:
        narrower.append((operator, bits))
        bits *= 2
    operands = [logic.wire_to_c_type[port] for port in logic.inputs[-2:]]
    if (
        operator != LOGIC.MUX_LOGIC_NAME
        and len(narrower) > 1
        and operands != [f"uint{width}_t"] * 2
    ):
        narrower.append((operator, width))
    return narrower


def TIME_NARROWER_OPERATORS(func_names, parser_state, run_tool=True):
    """{(operator, bits): ns} for the _NARROWER_OPERATORS of what these functions could
    split. Times those this tool and part's delay cache doesn't have, or without
    run_tool leaves them out."""
    narrower = set()
    for name in func_names:
        logic = parser_state.FuncLogicLookupTable[name]
        width = SPLIT_WIDTH(logic, parser_state)
        if width is not None:
            narrower.update(_NARROWER_OPERATORS(logic, width))
    if not run_tool:
        return SYN.CACHED_OPERATOR_WIDTH_DELAYS(sorted(narrower), parser_state)
    return SYN.OPERATOR_WIDTH_DELAYS(sorted(narrower), parser_state)


def _SCHEDULED_FUNCTIONS(func_name, parser_state):
    """The functions whose operators a schedule of this one places: its own and those it
    calls, but none that only a stateful function or a pipeline of its own contains"""
    functions = parser_state.FuncLogicLookupTable
    found, to_visit = {func_name}, [func_name]
    while to_visit:
        logic = functions[to_visit.pop()]
        for local, callee in logic.submodule_instances.items():
            if (
                callee not in found
                and local not in logic.sub_inst_to_auto_pipeline_latency
                and functions[callee].CAN_HAVE_ADDED_LATENCY(parser_state)
            ):
                found.add(callee)
                to_visit.append(callee)
    return found


def SLOWED_DELAY_NS(delay_ns, logic, slower, least_overhead):
    """An operator's delay if its logic is `slower` times slower than measured. Its
    launch and setup, or least_overhead where its report doesn't name them, stay."""
    overhead_ns = sum(least_overhead)
    if logic.delay_components is not None:
        overhead_ns = sum(
            logic.delay_components[name]
            for name in ("launch_clock_to_q_ns", "setup_ns")
        )
    return _SLOWED_NS(delay_ns, overhead_ns, slower)


def _SLOWED_NS(delay_ns, overhead_ns, slower):
    if slower == 1.0:
        return delay_ns
    overhead_ns = min(overhead_ns, delay_ns)
    return overhead_ns + (delay_ns - overhead_ns) * slower


class OperatorDelays:
    """What one operator adds to the stage it is in, from the delays measured
    with the timing tool (docs/AUTO_PIPELINE_DESIGN.md#operator-delays)."""

    def __init__(self, func_name, parser_state, run_tool=True):
        import SWEEP

        self.parser_state = parser_state
        self._narrowest_inputs = {}  # {function: its input ports of the fewest bits}
        self._delays_by_width = {}  # {function: [(bits, ns)]} of _piece_delays
        self.functions = SWEEP.SUBTREE_FUNCTIONS(func_name, parser_state)
        # {(operator, bits): ns}
        self._narrower_ns = TIME_NARROWER_OPERATORS(
            _SCHEDULED_FUNCTIONS(func_name, parser_state), parser_state, run_tool
        )
        # (launch, setup) of a lightly loaded register, in ns. After the runs above,
        # which may be the part's first to report them: the next build finds those
        # reports in the delay cache, and has to place the same registers.
        self._least_overhead = SYN.LEAST_LAUNCH_AND_SETUP_NS(
            self.functions, parser_state
        )

    def whole(self, logic, slower=1.0):
        """slower: how many times slower its logic is than measured. Its launch and
        setup are not."""
        return SLOWED_DELAY_NS(SYN.DELAY_NS(logic), logic, slower, self._least_overhead)

    def piece(self, logic, bits, width, slower=1.0):
        """`bits` of a `width`-bit operator: what the same operator takes at that
        width, as each stage of a split one starts from its bits and a registered
        carry or select. Between two measured widths it grows with log2(bits)."""
        delay_ns = self._piece_ns(logic, bits, width)
        return SLOWED_DELAY_NS(delay_ns, logic, slower, self._least_overhead)

    def budget(self, period_ns, slower):
        """The stage budget, by the measured delays, for all logic being `slower`:
        what of the period isn't launch and setup is divided."""
        overhead_ns = self._overhead_within(period_ns)
        return overhead_ns + (period_ns - overhead_ns) / slower if slower else math.inf

    def slower_for_budget(self, period_ns, budget_ns):
        """The `slower` that makes budget_ns the budget"""
        overhead_ns = self._overhead_within(period_ns)
        logic_ns = max(budget_ns - overhead_ns, SCHEDULE_RESOLUTION_NS)
        return (period_ns - overhead_ns) / logic_ns

    def _overhead_within(self, period_ns):
        overhead_ns = sum(self._least_overhead)
        return overhead_ns if overhead_ns < period_ns else 0.0

    def _piece_ns(self, logic, bits, width):
        delays = self._piece_delays(logic, width)
        low, low_ns = delays[0]
        if bits <= low:
            return low_ns
        for narrower, wider in zip(delays, delays[1:]):
            if bits <= wider[0]:
                return SYN.DELAY_BETWEEN_WIDTHS(narrower, wider, bits)
        return delays[-1][1]

    def _piece_delays(self, logic, width):
        """[(bits, ns)] of its pieces, by the _NARROWER_OPERATORS that were timed, and
        its own. Where the last of those is as wide as it is, its operands are others
        than theirs, and its logic is as many times slower at every width as there."""
        delays = self._delays_by_width.get(logic.func_name)
        if delays is None:
            # More bits never cost less, whatever the tool made of them
            timed, ns = [], 0.0
            for operator, bits in _NARROWER_OPERATORS(logic, width):
                if (operator, bits) in self._narrower_ns:
                    ns = max(ns, self._narrower_ns[operator, bits])
                    timed.append((bits, ns))
            whole_ns = self.whole(logic)
            overhead_ns, slower = sum(self._least_overhead), 1.0
            if timed and timed[-1][0] == width:
                timed.pop()
                if ns > overhead_ns:
                    slower = max(0.0, whole_ns - overhead_ns) / (ns - overhead_ns)
            delays = [
                (bits, min(whole_ns, _SLOWED_NS(ns, overhead_ns, slower)))
                for bits, ns in timed
            ]
            delays.append((width, whole_ns))
            self._delays_by_width[logic.func_name] = delays
        return delays

    def arrival(self, logic, inputs, delay_ns, behind_logic=1.0):
        """When its output is ready, for the arrival of each input port.

        delay_ns runs from register to register. Behind other logic of the same
        stage the operator adds only the part between its launch and its setup:
        a stage has one of each. behind_logic is the share of that part the tool
        leaves (PipelineScheduler._behind_logic)."""
        ready_ns = delay_ns
        for port, arrival in inputs.items():
            if arrival:  # Not a constant (None), and not straight from a register (0)
                added_ns = max(0.0, delay_ns - self._launch_and_setup_ns(logic, port))
                ready_ns = max(ready_ns, arrival + added_ns * behind_logic)
        return ready_ns

    def path_behind(self, arrival, path_ns, behind_logic):
        """ns of a path that takes path_ns from registers, behind logic instead"""
        if not arrival:
            return path_ns
        return arrival + max(0.0, path_ns - sum(self._least_overhead)) * behind_logic

    def _launch_and_setup_ns(self, logic, port):
        """The part of its delay that isn't added behind logic that drives `port`"""
        least_launch_ns, least_setup_ns = self._least_overhead
        components = logic.delay_components
        if components is None:
            return least_launch_ns + least_setup_ns
        launch_ns = components["launch_clock_to_q_ns"]
        if port in self._inputs_of_fewest_bits(logic):
            # Its few bits drive many gates (a MUX's select): what that adds to the
            # launch is there behind any logic
            launch_ns = min(launch_ns, least_launch_ns)
        return launch_ns + components["setup_ns"]

    def _inputs_of_fewest_bits(self, logic):
        ports = self._narrowest_inputs.get(logic.func_name)
        if ports is None:
            bits = {
                port: VHDL.C_TYPE_STR_TO_VHDL_SLV_LEN_NUM(
                    logic.wire_to_c_type[port], self.parser_state
                )
                for port in logic.inputs
            }
            fewest = min(bits.values(), default=0)
            ports = {port for port, n in bits.items() if n == fewest}
            if len(logic.inputs) == 1:
                ports = set()
            self._narrowest_inputs[logic.func_name] = ports
        return ports


class FunctionSchedule:
    """The stages of one function, for given arrivals of its inputs."""

    def __init__(self):
        self.latency = 0
        self.outputs = {}  # {output port: arrival in the last stage}
        # {submodule: (the stage it starts in, the one its outputs leave in)}
        self.stages = {}
        self.start_stages = {}  # {submodule: stage}, those held for a later stage only
        self.pieces = {}  # {submodule: number of pieces}, split ones only
        self.functions = {}  # {submodule: FunctionSchedule}
        # Per stage, the longest path that ends in it: (ns, the operator it ends
        # in as a path of submodules)
        self.longest_paths = [(0.0, ())]

    def finish(self, start_stage):
        """(last stage, ns in it) when all outputs are ready, for a start then"""
        ready = [_latest_arrival(arrival) for arrival in self.outputs.values()]
        ns = max((ns for ns in ready if ns is not None), default=0.0)
        return start_stage + self.latency, round(ns, 6)

    def note_path(self, stage, ns, path):
        while len(self.longest_paths) <= stage:
            self.longest_paths.append((0.0, ()))
        if ns > self.longest_paths[stage][0]:
            self.longest_paths[stage] = (ns, path)

    def longest_path(self):
        return max(self.longest_paths, key=lambda path: path[0])

    def longest_stage_ns(self):
        return self.longest_path()[0]


class PipelineScheduler:
    """Schedules one function and what it calls. Nothing outside it is looked at:
    the region's inputs are taken to come from registers."""

    def __init__(
        self, func_name, parser_state, func_delay_scale=None, held=(), run_tool=True
    ):
        self.func_name = func_name
        self.parser_state = parser_state
        # {function: multiplier for the delays inside it}, from sweep feedback
        self.func_delay_scale = func_delay_scale or {}
        # ((path of submodules, HeldPipeline), ...), sorted: pipelines to leave alone
        self.held = tuple(held)
        # Without run_tool, an operator is split only where the delay cache has a price
        # for the pieces
        self.delays = OperatorDelays(func_name, parser_state, run_tool)
        self._graphs = {}  # {function: _FunctionGraph}
        self._split_widths = {}  # {function: bit width, or None if it can't be split}
        self._shares_behind_logic = {}  # {measured function: share}, of _behind_logic
        self._for_latency = {}  # {clocks: FunctionSchedule}, of for_latency
        self._fewest_clocks = None  # Of _fewest_for_shortest_stage
        # Of the schedule being made:
        self._budget_ns = None
        self._as_measured = False
        # {(function, pipelines held inside, scale, share, arrivals): FunctionSchedule}
        self._schedules = {}

    def variant(self, func_delay_scale, held):
        """The scheduler of the same function for other sweep feedback and other held
        pipelines, sharing what doesn't depend on them"""
        other = copy.copy(self)
        other.func_delay_scale = func_delay_scale
        other.held = tuple(held)
        other._for_latency = {}
        other._fewest_clocks = None
        other._schedules = {}
        return other

    def at_budget(self, budget_ns, as_measured=False):
        """The schedule with each operator in the earliest stage where the path
        through it takes at most budget_ns. One that is longer by itself gets a
        stage of its own, or the pieces that shorten it most.

        as_measured: operators behind other logic add what the functions around
        them measured (_behind_logic), not what each one measured alone."""
        self._budget_ns = budget_ns + SCHEDULE_SAME_NS
        self._as_measured = as_measured
        self._schedules = {}
        logic = self.parser_state.FuncLogicLookupTable[self.func_name]
        registers = dict.fromkeys(logic.inputs, 0.0)
        return self._function(logic, registers, 1.0, 1.0, self.held)

    def for_latency(self, latency):
        """The schedule with the shortest longest stage that takes at most
        `latency` clocks. It takes more only where the @pipeline_latency calls and
        the held pipelines inside do, and holds no register of its own if they take
        all of them."""
        if latency not in self._for_latency:
            self._for_latency[latency] = self._find_for_latency(latency)
        return self._for_latency[latency]

    def clocks_for_budget(self, budget_ns):
        """The clocks that a stage budget needs, by the delays as measured.

        No synthesis corrects them in a --no_sweep build. If no number of clocks meets
        the budget there, it gets the fewest with the shortest longest stage."""
        import SWEEP

        if SWEEP.NO_SWEEP:
            schedule = self.at_budget(budget_ns, as_measured=True)
            if schedule.longest_stage_ns() > budget_ns + SCHEDULE_SAME_NS:
                return self._fewest_for_shortest_stage()
        return self._clocks_as_measured(budget_ns)

    def _clocks_as_measured(self, budget_ns):
        """The clocks of the schedule as measured. A function that is much slower than
        its operators add up to gets at least those that divide its own delay into
        stages of budget_ns, unless fewer make its longest stage as short as it gets."""
        clocks = self.at_budget(budget_ns, as_measured=True).latency
        logic = self.parser_state.FuncLogicLookupTable[self.func_name]
        # The pipelines held inside have registers for their part of a measured delay
        if self.held or not logic.delay or logic.delay_is_estimated:
            return clocks
        stages = (SYN.DELAY_NS(logic) - SCHEDULE_RESOLUTION_NS) / budget_ns
        if stages > clocks + 1:
            clocks = max(
                clocks, min(math.ceil(stages) - 1, self._fewest_for_shortest_stage())
            )
        return clocks

    def _fewest_for_shortest_stage(self):
        """The fewest clocks with the shortest longest stage"""
        if self._fewest_clocks is None:
            shortest_ns = self.at_budget(0.0).longest_stage_ns()
            self._fewest_clocks = self.at_budget(shortest_ns).latency
        return self._fewest_clocks

    def _find_for_latency(self, latency):
        best = self.at_budget(math.inf)
        if best.latency >= latency:
            return best
        too_small, enough = 0.0, best.longest_stage_ns()
        while enough - too_small > SCHEDULE_RESOLUTION_NS:
            budget_ns = (too_small + enough) / 2.0
            schedule = self.at_budget(budget_ns)
            if schedule.latency > latency:
                too_small = budget_ns
                continue
            longest_ns = schedule.longest_stage_ns()
            # Any budget from the longest stage up to this one gives the same
            # schedule. An operator longer than the budget says nothing about it.
            enough = min(budget_ns, longest_ns) if longest_ns > too_small else budget_ns
            if longest_ns <= best.longest_stage_ns() + SCHEDULE_SAME_NS:
                best = schedule
        return best

    def budget_for(self, latency):
        """The smallest budget that asks for at most `latency` registers, with the
        operators as measured: the clock goal to which that number belongs. If none
        asks for more, the largest that asks for as many as any does."""

        registers = self._clocks_as_measured
        logic = self.parser_state.FuncLogicLookupTable[self.func_name]
        unpipelined_ns = self.at_budget(math.inf, as_measured=True).longest_stage_ns()
        if logic.delay:
            unpipelined_ns = max(unpipelined_ns, SYN.DELAY_NS(logic))
        too_small, enough = 0.0, unpipelined_ns
        too_large = enough
        while enough - too_small > SCHEDULE_RESOLUTION_NS:
            budget_ns = (too_small + enough) / 2.0
            if registers(budget_ns) > latency:
                too_small = budget_ns
            else:
                enough = budget_ns
        if too_small == 0.0:
            most = registers(enough)
            while too_large - enough > SCHEDULE_RESOLUTION_NS:
                budget_ns = (enough + too_large) / 2.0
                if registers(budget_ns) < most:
                    too_large = budget_ns
                else:
                    enough = budget_ns
        return enough

    def _graph(self, logic):
        graph = self._graphs.get(logic.func_name)
        if graph is None:
            graph = self._graphs[logic.func_name] = _FunctionGraph(
                logic, self.parser_state
            )
        return graph

    def _behind_logic(self, logic, callers):
        """The share of its own added delay that an operator in this function keeps
        behind other logic, at most 1.

        Timed in one piece, a function is faster than its operators one after the
        other: an XOR joins the LUT of the adder it feeds, and the carries of two
        adders in a row run at once. The share makes the unpipelined function as
        long as it was measured. One that wasn't measured has its caller's."""
        if not self._as_measured:
            return 1.0
        if not logic.delay or logic.delay_is_estimated or not logic.submodule_instances:
            return callers
        name = logic.func_name
        share = self._shares_behind_logic.get(name)
        if share is None:
            measured_ns = SYN.DELAY_NS(logic)
            feedback, self.func_delay_scale = self.func_delay_scale, {}
            budget_ns, self._budget_ns = self._budget_ns, math.inf
            schedules = self._schedules

            def unpipelined_ns(share):
                self._shares_behind_logic[name] = share
                self._schedules = {}
                registers = dict.fromkeys(logic.inputs, 0.0)
                unpipelined = self._function(logic, registers, 1.0, share, ())
                return unpipelined.longest_stage_ns()

            share = 1.0
            if unpipelined_ns(share) > measured_ns:
                share = 0.0
                for bit in range(1, 15):
                    if unpipelined_ns(share + 0.5**bit) <= measured_ns:
                        share += 0.5**bit
            self._shares_behind_logic[name] = share
            self.func_delay_scale = feedback
            self._budget_ns = budget_ns
            self._schedules = schedules
        return share

    def _function(self, logic, inputs, scale, behind_logic, held):
        scale = max(scale, self.func_delay_scale.get(logic.func_name, 1.0))
        behind_logic = self._behind_logic(logic, behind_logic)
        key = (logic.func_name, held, scale, behind_logic) + tuple(
            _hashable_arrival(a) for a in inputs.values()
        )
        schedule = self._schedules.get(key)
        if schedule is not None:
            return schedule
        schedule = self._schedules[key] = FunctionSchedule()
        graph = self._graph(logic)
        functions = self.parser_state.FuncLogicLookupTable
        ready = {}  # {(submodule, output port): (stage, arrival)}

        def value(driver):
            """(stage, arrival) of what drives a wire; a constant is ready in stage 0"""
            if driver is None or driver[0] in graph.constant:
                return 0, None
            if driver[0] is None:
                return 0, inputs.get(driver[1], 0.0)
            return ready[driver]

        def arrival_in(stage, value):
            """The arrival of a value in `stage`, for one ready by then"""
            ready_stage, arrival = value
            return arrival if ready_stage == stage else _registered_arrival(arrival)

        for local in graph.order:
            callee = functions[logic.submodule_instances[local]]
            values = {p: value(d) for p, d in graph.input_drivers[local].items()}
            # Every input waits for the last one
            ready_stage = max((stage for stage, _ in values.values()), default=0)
            stage = ready_stage
            arrivals = {port: arrival_in(stage, v) for port, v in values.items()}
            inside = tuple((path[1:], h) for path, h in held if path[0] == local)
            if inside and not inside[0][0]:
                pipeline = inside[0][1]
                latest = max(
                    filter(None, map(_latest_arrival, arrivals.values())), default=0.0
                )
                path_ns = self.delays.path_behind(
                    latest, pipeline.input_ns, behind_logic
                )
                if latest and path_ns > self._budget_ns:
                    path_ns = pipeline.input_ns
                    stage += 1
                    schedule.start_stages[local] = stage
                schedule.note_path(stage, path_ns, (local,))
                stage += pipeline.latency
                if pipeline.output_ns is not None:
                    path_ns = pipeline.output_ns
                    schedule.note_path(stage, path_ns, (local,))
                outputs = dict.fromkeys(callee.outputs, path_ns)
            elif local in logic.sub_inst_to_auto_pipeline_latency:
                # A pipeline of its own, taken to have registers at both ends
                outputs = dict.fromkeys(callee.outputs, 0.0)
            elif not IS_WRITTEN_WHOLE(
                callee, self.parser_state
            ) and callee.CAN_HAVE_ADDED_LATENCY(self.parser_state):
                called = self._function(callee, arrivals, scale, behind_logic, inside)
                if called.latency and any(map(_latest_arrival, arrivals.values())):
                    # Started in the next stage it may finish as early, with fewer
                    # registers inside
                    registers = {p: _registered_arrival(a) for p, a in arrivals.items()}
                    later = self._function(
                        callee, registers, scale, behind_logic, inside
                    )
                    if later.finish(1) <= called.finish(0):
                        called = later
                        stage += 1
                        schedule.start_stages[local] = stage
                schedule.functions[local] = called
                for i, (ns, path) in enumerate(called.longest_paths):
                    schedule.note_path(stage + i, ns, (local,) + path)
                stage += called.latency
                outputs = called.outputs
            else:
                outputs = self._wiring(logic, local, callee, arrivals)
                if outputs is None:
                    waits, pieces, latency, outputs, paths = self._operator(
                        callee, arrivals, scale, behind_logic
                    )
                    if waits:
                        stage += 1
                        schedule.start_stages[local] = stage
                    if pieces > 1:
                        schedule.pieces[local] = pieces
                    for i, ns in enumerate(paths):
                        schedule.note_path(stage + i, ns, (local,))
                    stage += latency
            for port, arrival in outputs.items():
                ready[(local, port)] = (stage, arrival)
            starts = schedule.start_stages.get(local, ready_stage)
            schedule.stages[local] = (starts, stage)
            schedule.latency = max(schedule.latency, stage)
        schedule.note_path(schedule.latency, 0.0, ())
        for port, driver in graph.output_drivers.items():
            schedule.outputs[port] = arrival_in(schedule.latency, value(driver))
        return schedule

    def _wiring(self, logic, local, callee, arrivals):
        """{output port: arrival} of a constant field or index read, or of a struct or
        array put together from parts; None for any other submodule."""
        read = logic.ref_submodule_instance_to_ref_toks.get(local)
        driven = logic.ref_submodule_instance_to_input_port_driven_ref_toks.get(local)
        if (
            not read
            or driven is None
            or callee.delay
            or len(driven) != len(callee.inputs)
        ):
            return None
        if not all(
            isinstance(tok, (str, int)) for path in [read, *driven] for tok in path[1:]
        ):
            return None  # Indexed by a signal
        read = tuple(read[1:])
        arrival = None
        for port, path in zip(callee.inputs, driven):
            path = tuple(path[1:])
            if read[: len(path)] == path:
                arrival = _part_arrival(arrivals[port], read[len(path) :])
            else:
                arrival = _arrival_with_part(arrival, path[len(read) :], arrivals[port])
        return {callee.outputs[0]: arrival}

    def _split_width(self, logic):
        if logic.func_name not in self._split_widths:
            self._split_widths[logic.func_name] = SPLIT_WIDTH(logic, self.parser_state)
        return self._split_widths[logic.func_name]

    def _operator(self, logic, arrivals, scale, behind_logic):
        """Places one operator that is written whole.

        Returns (held: it starts in the stage after its last input, pieces,
        latency, {output port: arrival}, [ns of the path that ends in each of its
        stages])."""
        budget_ns = self._budget_ns
        delay_ns = self.delays.whole(logic, scale)
        latency = self.parser_state.func_fixed_latency.get(logic.func_name, 0)
        inputs = {port: _latest_arrival(arrival) for port, arrival in arrivals.items()}
        if delay_ns <= 0.0:
            latest = max((a for a in inputs.values() if a is not None), default=None)
            done = _registered_arrival(latest) if latency else latest
            return False, 1, latency, dict.fromkeys(logic.outputs, done), []

        path_ns = self.delays.arrival(logic, inputs, delay_ns, behind_logic)
        registers = {
            port: _registered_arrival(arrival) for port, arrival in inputs.items()
        }
        from_registers = not any(inputs.values())
        whole_ns = self.delays.arrival(logic, registers, delay_ns)
        if latency:
            # Which of its own registers bound the measured path isn't known:
            # both the first and the last stage are charged for all of it
            held = path_ns > budget_ns and not from_registers
            paths = [whole_ns if held else path_ns] + [delay_ns] * latency
            return held, 1, latency, dict.fromkeys(logic.outputs, delay_ns), paths
        if path_ns <= budget_ns:
            if logic.func_name.startswith(LOGIC.MUX_LOGIC_NAME):
                outputs = {
                    logic.outputs[0]: self._mux(logic, arrivals, delay_ns, behind_logic)
                }
            else:
                outputs = dict.fromkeys(logic.outputs, path_ns)
            return False, 1, 0, outputs, [path_ns]

        width = self._split_width(logic) or 1

        def split(first_inputs, pieces):
            return self._pieces(logic, first_inputs, pieces, width, scale, behind_logic)

        def fewest_pieces(first_inputs, limit_ns):
            """ns of the path that ends in each stage, for the fewest pieces that all
            take at most limit_ns, if any do. More pieces never take longer."""
            counts = range(2, width + 1)
            fewest = bisect.bisect_left(
                counts, True, key=lambda n: max(split(first_inputs, n)) <= limit_ns
            )
            return split(first_inputs, counts[fewest]) if fewest < len(counts) else None

        # (last stage, arrival in it, pieces, held, [ns per stage]): the lowest wins,
        # which finishes earliest with the fewest pieces
        choices = []

        def choose(held, paths):
            choices.append((held + len(paths) - 1, paths[-1], len(paths), held, paths))

        if not from_registers:
            paths = fewest_pieces(inputs, budget_ns)
            if paths:
                choose(False, paths)
        paths = [whole_ns]
        if whole_ns > budget_ns and width > 1:
            shortest_ns = max(split(registers, width)) + SCHEDULE_SAME_NS
            if shortest_ns < whole_ns:
                paths = fewest_pieces(registers, max(budget_ns, shortest_ns))
        if max(paths) <= budget_ns or not choices:
            choose(not from_registers, paths)
        _last_stage, done, pieces, held, paths = min(choices)
        return held, pieces, pieces - 1, dict.fromkeys(logic.outputs, done), paths

    def _pieces(self, logic, inputs, pieces, width, scale, behind_logic):
        """ns of the path that ends in each stage of an operator split in `pieces`"""
        bits = RAW_VHDL.GET_EQUAL_WIDTH_BITS_PER_STAGE_DICT(width, pieces - 1)
        delays = [
            self.delays.piece(logic, bits[i], width, scale) for i in range(pieces)
        ]
        # Every piece but the first starts from registers only
        first_ns = self.delays.arrival(logic, inputs, delays[0], behind_logic)
        return [first_ns] + delays[1:]

    def _mux(self, logic, arrivals, delay_ns, behind_logic):
        """Its select reaches every part of the output, its data only their own."""
        select, *data = logic.inputs
        selected = _latest_arrival(arrivals[select])

        def part(data_arrivals):
            inputs = dict(zip(data, data_arrivals))
            inputs[select] = selected
            return self.delays.arrival(logic, inputs, delay_ns, behind_logic)

        return _arrival_per_part(part, [arrivals[port] for port in data])


def PLACE_SCHEDULE(schedule, inst, latency, parser_state, TimingParamsLookupTable):
    """Gives region root `inst`, which has no registers yet, the schedule's, and
    empty stages after them up to `latency` clocks. Returns what it changed, for
    fingerprints and the placement trace: "hold:INSTANCE:STAGE" per held submodule,
    "split:INSTANCE:STAGES" per split operator and "stages:INSTANCE:STAGES" where
    empty stages follow."""
    marker = LOGIC.SUBMODULE_MARKER
    placements = []

    def place(inst, schedule):
        TimingParamsLookupTable[inst].SET_SUBMODULE_START_STAGES(schedule.start_stages)
        for local, stage in schedule.start_stages.items():
            placements.append(f"hold:{inst}{marker}{local}:{stage}")
        for local, pieces in schedule.pieces.items():
            operator = inst + marker + local
            logic = parser_state.LogicInstLookupTable[operator]
            width = RAW_VHDL.GET_LEAF_BIT_WIDTH(logic, parser_state)
            boundaries = RAW_VHDL.GET_EQUAL_WIDTH_BIT_BOUNDARIES(width, pieces - 1)
            TimingParamsLookupTable[operator].SET_SLICES(
                [b / float(width) for b in boundaries]
            )
            placements.append(f"split:{operator}:{pieces}")
        for local, called in schedule.functions.items():
            place(inst + marker + local, called)

    place(inst, schedule)
    if schedule.latency < latency:
        TimingParamsLookupTable[inst].SET_LEAST_STAGES(latency + 1)
        placements.append(f"stages:{inst}:{latency + 1}")
    return placements


def INSTANCE_STAGES(inst, schedule):
    """{instance: (the stage it starts in, the one its outputs leave in)}, for every
    call that a schedule of `inst` placed"""
    stages = {}

    def visit(inst, schedule, first):
        for local, (starts, leaves) in schedule.stages.items():
            callee = inst + LOGIC.SUBMODULE_MARKER + local
            stages[callee] = (first + starts, first + leaves)
            if local in schedule.functions:
                visit(callee, schedule.functions[local], first + starts)

    visit(inst, schedule, 0)
    return stages


def DESCRIBE_OPERATOR(inst, path, parser_state):
    """'32-bit MUX (multi_cycle.py:59)' for the operator at `path` below `inst`"""
    marker = LOGIC.SUBMODULE_MARKER
    caller = marker.join((inst,) + path[:-1])
    logic = parser_state.LogicInstLookupTable[marker.join((inst,) + path)]
    name = logic.func_name
    for prefix in (
        LOGIC.BIN_OP_LOGIC_NAME_PREFIX + "_",
        LOGIC.UNARY_OP_LOGIC_NAME_PREFIX + "_",
    ):
        if name.startswith(prefix):
            operand_type = "_" + logic.wire_to_c_type[logic.inputs[0]]
            name = name[len(prefix) :].partition(operand_type)[0]
    if name.startswith(LOGIC.MUX_LOGIC_NAME):
        name = LOGIC.MUX_LOGIC_NAME
    if name != logic.func_name:
        width = RAW_VHDL.GET_LEAF_BIT_WIDTH(logic, parser_state)
        name = f"{width}-bit {name}" if width is not None else name
    origins = parser_state.LogicInstLookupTable[
        caller
    ].submodule_instance_to_source_origins
    lines = sorted((str(o[0]), int(o[1])) for o in origins.get(path[-1], ()))
    return name + (f" ({os.path.basename(lines[0][0])}:{lines[0][1]})" if lines else "")


# ─────────────────────────────────────────────
# Planned pipelines
#
# What gets registers from a sweep: the AUTO_PIPELINE call sites that are pipelines
# of their own (AutoPipelineRegion), and the parts of a MAIN that can take latency
# (COLLECT_CUT_SUBTREES). The functions here turn a clock goal and the call sites'
# constraints into a number of clocks for each, have PipelineScheduler place the
# registers, feed timing failures back to a region, and snapshot/restore all of them
# with the sweep's best/met results (docs/AUTO_PIPELINE_DESIGN.md#6-constrained-auto_pipeline-regions-latency--start_latency--max_latency).
# ─────────────────────────────────────────────

# Scales this close to each other are the same (_NEAREST_SCALE)
SCALE_RESOLUTION = 1.001


class AutoPipelineLatencyInfeasible(Exception):
    """A constrained AUTO_PIPELINE call site's latency cannot be built."""


class PlannedPipeline:
    """One subtree of the design whose registers a schedule places."""

    # What an AUTO_PIPELINE call site has: limits on its clocks, the .latency they
    # bind to, the call sites that share it, and a number to start from
    constraint = LOGIC.AutoPipelineLatency()
    key = None
    group = None
    start_pending = False

    def __init__(self, inst, func_name):
        self.inst = inst
        self.func_name = func_name
        # Divides what of this pipeline's stage budget is for logic, on top of its
        # plan's global_scale
        self.scale = 1.0
        # (stage budget in ns, clocks): where start_latency= or a hint had it planned.
        # A smaller budget never gets fewer clocks than that, a larger one never more.
        self.anchor = None
        self.grow = False  # The next plan gives it more clocks than `realized`
        self.realized = 0  # Clocks built
        # Of those, the registers a sweep placed: not a lock's, nor those of the
        # @pipeline_latency calls inside
        self.cuts = 0
        self.placements = []
        # The longest stage by the delays as measured, in ns
        self.predicted_ns = 0.0

    def clocks_for(self, budget_ns, scheduler):
        """(clocks, fewest) for a stage budget: the clocks that meet it by the delays
        as measured, and those that the start or the latency memory wants in any case"""
        import SWEEP

        if self.constraint.is_fixed():
            return self.constraint.latency, self.constraint.latency
        clocks = scheduler.clocks_for_budget(budget_ns)
        fewest = SWEEP.LATENCY_MEMORY_AP_FLOORS.get(self.key, 0)
        if self.anchor is not None:
            start_budget_ns, start = self.anchor
            if budget_ns <= start_budget_ns + SCHEDULE_SAME_NS:
                clocks, fewest = max(clocks, start), max(fewest, start)
            else:
                clocks = min(clocks, start)
        most = self.constraint.upper_bound()
        if most is not None:
            clocks, fewest = min(clocks, most), min(fewest, most)
        return max(clocks, fewest), fewest

    def to_dict(self):
        return {
            "inst": self.inst,
            "realized_latency": self.realized,
            "cuts": self.cuts,
            "scale": round(self.scale, 4),
        }

    def snapshot(self):
        return copy.copy(self.__dict__)

    def restore(self, snapshot):
        self.__dict__.update(snapshot)


class AutoPipelineRegion(PlannedPipeline):
    """One independently planned AUTO_PIPELINE call site.

    The region is latency-decoupled from its container (GET_SUBMODULE_LATENCY
    reports tagged instances as 0), so it is scheduled and verified against its
    real GET_TOTAL_LATENCY on its own, and then locked (params_are_fixed): a
    schedule around it sees a HeldPipeline. Instances sharing a binding (one key
    at one clock goal) form one group and get one number of clocks, so the
    harvested .latency cannot diverge."""

    def __init__(self, inst, constraint, key, func_name):
        super().__init__(inst, func_name)
        self.constraint = constraint
        self.key = key  # .latency binding (AUTO.AUTO_PIPELINE_BINDING; None for C)
        self.group = key if key is not None else ("inst", inst)
        # start() is start_latency=, or a latency hint / latency memory seed
        self.start_pending = constraint.start() is not None
        self.at_limit = False  # Built with all the clocks its constraint allows
        self.rebalance_attempted = False

    def label(self):
        return self.key if self.key is not None else self.func_name

    def at_cap(self):
        return self.at_limit

    def to_dict(self):
        return {
            **super().to_dict(),
            "key": self.key,
            "constraint": self.constraint.describe(),
        }


def COLLECT_AUTO_PIPELINE_REGIONS(parser_state, scope_inst=None, fixed_only=False):
    """Independent AUTO_PIPELINE placement domains, sorted by instance.

    Explicit constraints/seeds always contribute. Eligible terminal tags also
    contribute under a MAIN with a clock goal, even without a starting hint:
    surrounding stateful geometry must not choose their internal registers.
    """
    marker = LOGIC.SUBMODULE_MARKER
    regions = []
    for inst_name in sorted(parser_state.LogicInstLookupTable):
        logic = parser_state.LogicInstLookupTable[inst_name]
        for local_sub in sorted(logic.sub_inst_to_auto_pipeline_latency):
            constraint = logic.sub_inst_to_auto_pipeline_latency[local_sub]
            if constraint is None:
                continue
            if fixed_only and not constraint.is_fixed():
                continue
            if not constraint.is_region():
                main = inst_name.split(marker, 1)[0]
                if main not in parser_state.main_mhz or SYN.GET_TARGET_MHZ(
                    main, parser_state, allow_no_syn_tool=True
                ) is None:
                    continue
            sub_inst = inst_name + marker + local_sub
            sub_logic = parser_state.LogicInstLookupTable.get(sub_inst)
            if sub_logic is None:
                continue
            if constraint.is_unconstrained() and not (
                sub_logic.CAN_HAVE_ADDED_LATENCY(parser_state)
                and not FUNC_SUBTREE_HAS_AUTO_PIPELINE(sub_logic.func_name, parser_state)
            ):
                # Such a callee cannot be an independent sliceable region.
                # Keep traversing toward its eligible inner tags instead.
                continue
            if scope_inst is not None and not (
                sub_inst == scope_inst or sub_inst.startswith(scope_inst + marker)
            ):
                continue
            key = logic.sub_inst_to_auto_pipeline_key.get(local_sub)
            if key is not None:
                key = AUTO.AUTO_PIPELINE_BINDING(
                    parser_state, key, inst_name.split(marker, 1)[0]
                )
            regions.append(
                AutoPipelineRegion(sub_inst, constraint, key, sub_logic.func_name)
            )
    return regions


def COLLECT_PLANNED_PIPELINES(subtrees, regions, parser_state):
    """The pipelines of these cut subtrees (COLLECT_CUT_SUBTREES) that are no region:
    each subtree, and the tagged call sites inside it that hold tagged calls of their
    own, whose clocks their caller doesn't count either."""
    marker = LOGIC.SUBMODULE_MARKER
    region_insts = {region.inst for region in regions}
    pipelines = []

    def collect(inst):
        logic = parser_state.LogicInstLookupTable[inst]
        if not FUNC_SUBTREE_HAS_AUTO_PIPELINE(logic.func_name, parser_state):
            return
        for local, func_name in logic.submodule_instances.items():
            sub_inst = inst + marker + local
            if sub_inst in region_insts:
                continue
            callee = parser_state.FuncLogicLookupTable[func_name]
            if (
                local in logic.sub_inst_to_auto_pipeline_latency
                and callee.CAN_HAVE_ADDED_LATENCY(parser_state)
            ):
                pipelines.append(PlannedPipeline(sub_inst, func_name))
            collect(sub_inst)

    for inst in subtrees:
        if inst not in region_insts:
            func_name = parser_state.LogicInstLookupTable[inst].func_name
            pipelines.append(PlannedPipeline(inst, func_name))
        collect(inst)
    return pipelines


def _INNER_FIRST(pipelines):
    """What a schedule holds inside is scheduled before it (HeldPipeline)"""
    return sorted(
        pipelines, key=lambda p: (-p.inst.count(LOGIC.SUBMODULE_MARKER), p.inst)
    )


def _INVALIDATE_REGION_CACHES(inst, TimingParamsLookupTable):
    marker = LOGIC.SUBMODULE_MARKER
    for name, timing_params in TimingParamsLookupTable.items():
        if (
            name == inst
            or name.startswith(inst + marker)
            or inst.startswith(name + marker)
        ):
            timing_params.INVALIDATE_CACHE()


# Notes already printed about registers that don't help, as (region label, latency):
# every sweep iteration and elaboration pass schedules the region again
_REGISTERS_DONT_HELP_NOTES = set()


def _NOTE_REGISTERS_DONT_HELP(region, schedule, scheduler, parser_state):
    """Say once that a latency=N region gets the same estimated clock from fewer
    registers, and what its longest stage is."""
    latency = region.constraint.latency
    note = (region.label(), latency)
    if note in _REGISTERS_DONT_HELP_NOTES:
        return
    ns, path = schedule.longest_path()
    enough = scheduler.at_budget(ns).latency
    if enough >= latency:
        return
    _REGISTERS_DONT_HELP_NOTES.add(note)
    if ns > 0.0:
        operator = DESCRIBE_OPERATOR(region.inst, path, parser_state)
        longest = f"its longest stage, a {operator}"
    else:
        longest = "a function without logic"
    if enough == latency - 1:
        extra = f"register {latency} doesn't"
    else:
        extra = f"registers {enough + 1} to {latency} don't"
    print(
        f"NOTE: AUTO_PIPELINE {region.label()} latency={latency}: {extra} shorten "
        f"{longest}. latency={enough} has the same estimated clock.",
        flush=True,
    )


def _SCHEDULER(func_name, parser_state, schedulers, func_delay_scale=None, held=()):
    """A PipelineScheduler from `schedulers`, a dict the caller keeps for as long as
    the measured delays stay the same: plans and call sites share them"""
    plain = schedulers.get(func_name)
    if plain is None:
        plain = schedulers[func_name] = PipelineScheduler(func_name, parser_state)
    inside = set(plain.delays.functions)
    scales = tuple(
        sorted((f, s) for f, s in (func_delay_scale or {}).items() if f in inside)
    )
    if not scales and not held:
        return plain
    key = (func_name, scales, held)
    if key not in schedulers:
        schedulers[key] = plain.variant(dict(scales), held)
    return schedulers[key]


def _HELD_INSIDE(inst, held):
    """What a schedule of `inst` can't change: ((path below inst, HeldPipeline), ...)
    of the instances in `held`, sorted"""
    prefix = inst + LOGIC.SUBMODULE_MARKER
    return tuple(
        sorted(
            (tuple(other[len(prefix) :].split(LOGIC.SUBMODULE_MARKER)), pipeline)
            for other, pipeline in held.items()
            if other.startswith(prefix)
        )
    )


def SCHEDULED_AS_HELD(schedule, clocks, counted):
    """A schedule built with `clocks` clocks, of which its caller counts `counted`,
    as schedules around it see it"""
    input_ns = schedule.longest_paths[0][0]
    if not clocks:
        return HeldPipeline(0, input_ns, None)
    # Stages after the last operator hold nothing but registers
    last_ns = schedule.finish(0)[1] if clocks == schedule.latency else 0.0
    return HeldPipeline(counted, input_ns, last_ns)


def _TAKE_HELD_REGION(region, parser_state, tpl):
    """True if something else decides the whole region's registers: AUTO_FSM, a
    mini-sweep lock on its root (SWEEP.APPLY_LOCKS, which runs first), or the region
    itself, a @pipeline_latency function."""
    implementation = region.constraint.fsm_implementation
    region.predicted_ns = 0.0
    if implementation is not None:
        import AUTO_FSM

        AUTO_FSM.RESTORE_UNIT_PLACEMENT(region.inst, implementation, parser_state, tpl)
        region.predicted_ns = implementation["worst_stage_du"] / SYN.DELAY_UNIT_MULT
    elif not (
        # A lock measured to meet the goal. Only an uncapped region takes one
        # (SWEEP.REGION_LOCK_BLOCKER).
        tpl[region.inst].params_are_fixed
        or region.func_name in parser_state.func_fixed_latency
    ):
        return False
    _INVALIDATE_REGION_CACHES(region.inst, tpl)
    region.placements = []
    region.realized = tpl[region.inst].GET_TOTAL_LATENCY(parser_state, tpl)
    region.cuts = region.realized if region.constraint.is_fixed() else 0
    if implementation is None:
        tpl[region.inst].params_are_fixed = True
    return True


def _PLACE_PIPELINE(pipeline, schedule, clocks, scheduler, parser_state, tpl):
    """Give a pipeline the registers of `schedule`, and empty stages up to `clocks`"""
    constraint = pipeline.constraint
    most = constraint.upper_bound()
    if most is not None and clocks > most:
        raise AutoPipelineLatencyInfeasible(
            f"AUTO_PIPELINE {pipeline.label()} ({constraint.describe()}) at "
            f"{pipeline.inst}"
            f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, pipeline.func_name)}: cannot build "
            f"the requested latency: the @pipeline_latency calls inside take "
            f"{schedule.latency} clocks already. Ask for at least that many."
        )
    pipeline.placements = PLACE_SCHEDULE(
        schedule, pipeline.inst, clocks, parser_state, tpl
    )
    _INVALIDATE_REGION_CACHES(pipeline.inst, tpl)
    pipeline.realized = tpl[pipeline.inst].GET_TOTAL_LATENCY(parser_state, tpl)
    if pipeline.realized != clocks:
        raise Exception(
            f"{pipeline.inst}{LOGIC.FUNC_SRC_LOC_STR(parser_state, pipeline.func_name)} "
            f"was scheduled in {clocks} clocks but takes {pipeline.realized}: "
            "PipelineScheduler and GET_PIPELINE_MAP disagree"
        )
    pipeline.cuts = clocks
    if constraint.is_fixed():
        _NOTE_REGISTERS_DONT_HELP(pipeline, schedule, scheduler, parser_state)
    else:
        pipeline.cuts -= scheduler.for_latency(0).latency
    if isinstance(pipeline, AutoPipelineRegion):
        tpl[pipeline.inst].params_are_fixed = True


def ENFORCE_AUTO_PIPELINE_REGIONS(regions, parser_state, tpl):
    """Place and lock regions in a build that plans no clock goal for them: latency=N
    gets N clocks, any other its start (start_latency=, a hint), else none.

    Raises AutoPipelineLatencyInfeasible when a constraint cannot be met. Returns the
    updated table."""
    schedulers = {}
    for region in regions:
        if _TAKE_HELD_REGION(region, parser_state, tpl):
            continue
        constraint = region.constraint
        clocks = constraint.latency if constraint.is_fixed() else constraint.start()
        _PLACE_REGION(region, clocks or 0, clocks or 0, parser_state, tpl, schedulers)
    return tpl


def _PLACE_REGION(region, clocks, fewest, parser_state, tpl, schedulers):
    """Place a region in at most `clocks` clocks, with empty stages up to `fewest`"""
    scheduler = _SCHEDULER(region.func_name, parser_state, schedulers)
    schedule = scheduler.for_latency(clocks)
    clocks = max(schedule.latency, fewest)
    _PLACE_PIPELINE(region, schedule, clocks, scheduler, parser_state, tpl)
    region.predicted_ns = schedule.longest_stage_ns()


def REENFORCE_AUTO_PIPELINE_REGIONS(parser_state, tpl):
    """Pin-and-confirm seeding (SEED_TIMING_PARAMS_FROM_PREVIOUS) copies
    registers by instance path or function name, which can hand a constrained
    region another call site's pipelining. Keep every region that still
    satisfies its constraint, place any that doesn't again (latency=N to N clocks,
    max_latency=M to at most M), and lock them all."""
    regions = COLLECT_AUTO_PIPELINE_REGIONS(parser_state)
    if not regions:
        return tpl
    for timing_params in tpl.values():
        timing_params.INVALIDATE_CACHE()
    marker = LOGIC.SUBMODULE_MARKER
    zero_tpl = None
    schedulers = {}
    for region in regions:
        realized = tpl[region.inst].GET_TOTAL_LATENCY(parser_state, tpl)
        cap = region.constraint.upper_bound()
        if region.constraint.fsm_implementation is not None:
            _TAKE_HELD_REGION(region, parser_state, tpl)
            continue
        violates = cap is not None and (
            realized > cap or (region.constraint.is_fixed() and realized != cap)
        )
        if not violates:
            tpl[region.inst].params_are_fixed = True
            continue
        if zero_tpl is None:
            zero_tpl = GET_ZERO_ADDED_CLKS_TIMING_PARAMS_LOOKUP(parser_state)
        for inst in list(tpl.keys()):
            if inst == region.inst or inst.startswith(region.inst + marker):
                tpl[inst] = zero_tpl[inst].DEEPCOPY()
        try:
            fewest = cap if region.constraint.is_fixed() else 0
            _PLACE_REGION(region, cap, fewest, parser_state, tpl, schedulers)
        except AutoPipelineLatencyInfeasible as err:
            sys.exit(str(err))
    for timing_params in tpl.values():
        timing_params.INVALIDATE_CACHE()
    return tpl


# What a plan decided for one pipeline: its schedule, the clocks to build it with, if
# its constraint allows no more, and the scheduler and stage budget they came from
_Planned = namedtuple(
    "_Planned", ("schedule", "clocks", "at_limit", "scheduler", "budget_ns")
)


def PLAN_REGISTERS(plans, parser_state, tpl, schedulers):
    """Decide the clocks of every pipeline in these plans (SWEEP.MainSweepPlan) for the
    next build, and place their registers in `tpl`, where the plans' locks are already.

    A pipeline gets the clocks that the delays as measured need for its stage budget:
    the clock period, its part for logic divided by the plan's and the pipeline's
    scales, and with the plan's func_delay_scale on the logic's delays, which is how
    failures were fed back. After a miss a plan never asks for the build it had: the
    smallest scale that changes the count is taken. trim_to asks for a count directly.
    The registers then go where that many balance best (PipelineScheduler.for_latency).

    A plan that replays its last build is left alone, unless a call site it shares with
    another plan gets more clocks there. schedulers: see _SCHEDULER."""
    replanned = [plan for plan in plans if not plan.replays()]
    open_pipelines = {}  # {plan: its pipelines to schedule, the inner ones first}
    for plan in plans:
        open_pipelines[plan] = _INNER_FIRST(
            pipeline
            for pipeline in plan.regions + plan.pipelines
            if not (
                isinstance(pipeline, AutoPipelineRegion)
                and _TAKE_HELD_REGION(pipeline, parser_state, tpl)
            )
        )

    at_least = {}  # {region group: clocks}, what another call site of it needs

    def schedules(plan, global_scale=None):
        return _SCHEDULES_FOR_PLAN(
            plan,
            open_pipelines[plan],
            plan.global_scale if global_scale is None else global_scale,
            at_least,
            parser_state,
            schedulers,
        )

    for plan in replanned:
        _SET_SCALES(plan, open_pipelines[plan], schedules, parser_state, schedulers)
    while True:
        planned = {plan: schedules(plan) for plan in replanned}
        needed = {}
        for pipelines in planned.values():
            for pipeline, decided in pipelines.items():
                if pipeline.group is not None:
                    needed[pipeline.group] = max(
                        needed.get(pipeline.group, 0), decided.clocks
                    )
        joining = []
        for plan in plans:
            if plan in planned:
                continue
            for region in plan.regions:
                if region.group not in needed or region not in open_pipelines[plan]:
                    continue
                if region.realized < needed[region.group]:
                    joining.append(plan)
                    break
                needed[region.group] = region.realized
        if needed == at_least and not joining:
            break
        at_least.update(needed)
        replanned += joining

    for plan, pipelines in planned.items():
        for pipeline, decided in pipelines.items():
            schedule, clocks, at_limit, scheduler, budget_ns = decided
            _PLACE_PIPELINE(pipeline, schedule, clocks, scheduler, parser_state, tpl)
            as_measured = scheduler.at_budget(budget_ns, as_measured=True)
            if as_measured.latency > clocks:  # The budget asks for more than it got
                budget_ns = scheduler.budget_for(clocks)
                as_measured = scheduler.at_budget(budget_ns, as_measured=True)
            pipeline.predicted_ns = as_measured.longest_stage_ns()
            pipeline.at_limit = at_limit
            pipeline.grow = False
        plan.trim_to = None
        plan.rebalancing = False
        plan.built_cuts = _REGISTERS_PLANNED(pipelines)
    return replanned


def _SCHEDULES_FOR_PLAN(
    plan, pipelines, global_scale, at_least, parser_state, schedulers
):
    """{pipeline: _Planned} with global_scale as the plan's scale"""
    tagged = {region.inst for region in plan.regions}
    held = {
        inst: lock.as_held()._replace(**({"latency": 0} if inst in tagged else {}))
        for inst, lock in plan.locked.items()
    }
    planned = {}
    for pipeline in pipelines:
        scheduler = _SCHEDULER(
            pipeline.func_name,
            parser_state,
            schedulers,
            plan.func_delay_scale,
            _HELD_INSIDE(pipeline.inst, held),
        )
        budget_ns = scheduler.delays.budget(
            plan.target_period_ns, global_scale * pipeline.scale
        )
        clocks, fewest = pipeline.clocks_for(budget_ns, scheduler)
        fewest = max(fewest, at_least.get(pipeline.group, 0))
        clocks = max(clocks, fewest)
        most = pipeline.constraint.upper_bound()
        at_limit = most is not None and clocks >= most
        # No more registers than the best schedule has use for
        schedule = scheduler.for_latency(clocks)
        clocks = max(schedule.latency, fewest)
        planned[pipeline] = _Planned(schedule, clocks, at_limit, scheduler, budget_ns)
        held[pipeline.inst] = SCHEDULED_AS_HELD(schedule, clocks, 0)
    return planned


def _REGISTERS_PLANNED(planned):
    """How many registers in a row these schedules have that a plan may take away"""
    return sum(
        decided.clocks - decided.scheduler.for_latency(0).latency
        for pipeline, decided in planned.items()
        if not pipeline.constraint.is_fixed()
    )


def _SET_SCALES(plan, pipelines, schedules, parser_state, schedulers):
    """Set the scales of a plan about to be scheduled: start its call sites where they
    are told to, give a missed goal more registers and a trim fewer.
    schedules(plan, global_scale): _SCHEDULES_FOR_PLAN"""
    period_ns = plan.target_period_ns
    for pipeline in pipelines:
        if not pipeline.start_pending:
            continue
        pipeline.start_pending = False
        clocks = pipeline.constraint.start()
        most = pipeline.constraint.upper_bound()
        clocks = clocks if most is None else min(clocks, most)
        scheduler = schedules(plan)[pipeline].scheduler
        budget_ns = max(scheduler.budget_for(clocks), SCHEDULE_RESOLUTION_NS)
        pipeline.anchor = (budget_ns, clocks)
        pipeline.scale = (
            scheduler.delays.slower_for_budget(period_ns, budget_ns) / plan.global_scale
        )

    def registers_at(global_scale):
        return _REGISTERS_PLANNED(schedules(plan, global_scale))

    if plan.trim_to is not None:
        at_most = max(plan.trim_to, registers_at(0.0))
        plan.global_scale = _NEAREST_SCALE(
            plan.global_scale, 0.5, lambda scale: registers_at(scale) <= at_most
        )
        return
    if not plan.missed_goal():
        return

    for pipeline in pipelines:
        if not pipeline.grow:
            continue

        def has_grown(scale):
            pipeline.scale = scale
            return schedules(plan)[pipeline].clocks > pipeline.realized

        pipeline.scale = _NEAREST_SCALE(
            pipeline.scale, 2.0, has_grown, period_ns / plan.global_scale
        )
    if plan.rebalancing or registers_at(plan.global_scale) != plan.built_cuts:
        return
    if not all(decided.at_limit for decided in schedules(plan).values()):
        plan.global_scale = _NEAREST_SCALE(
            plan.global_scale,
            2.0,
            lambda scale: registers_at(scale) != plan.built_cuts,
            period_ns,
        )


def _NEAREST_SCALE(scale, factor, holds, budget_ns=None):
    """The scale nearest `scale`, on the way of `factor` (above or below 1), where
    holds(scale) is true. It has to stay true from there on. budget_ns: the stage
    budget at scale 1. Where dividing it any further changes nothing, as every
    operator has a stage of its own, the answer is `scale`."""
    if holds(scale):
        return scale
    too_near, enough = scale, scale * factor
    while not holds(enough):
        if budget_ns is not None and budget_ns / enough < SCHEDULE_RESOLUTION_NS:
            holds(scale)
            return scale
        too_near, enough = enough, enough * factor
    while max(too_near, enough) / min(too_near, enough) > SCALE_RESOLUTION:
        middle = math.sqrt(too_near * enough)
        if holds(middle):
            enough = middle
        else:
            too_near = middle
    return enough


def REGION_FOR_HOTSPOT(hotspot_func, plan, parser_state):
    """The region group every in-plan instance of hotspot_func
    lies inside, else None."""
    if not plan.regions:
        return None
    marker = LOGIC.SUBMODULE_MARKER
    insts = sorted(
        inst
        for inst in parser_state.FuncToInstances.get(hotspot_func, ())
        if inst == plan.main_inst or inst.startswith(plan.main_inst + marker)
    )
    found = None
    for inst in insts:
        owner = next(
            (
                r
                for r in plan.regions
                if inst == r.inst or inst.startswith(r.inst + marker)
            ),
            None,
        )
        if owner is None or (found is not None and owner.group != found.group):
            return None
        if found is None:
            found = owner
    return found


def STOP_AT_AUTO_PIPELINE_LATENCY_LIMIT(plan, parser_state, capped_regions, hotspot_func=None):
    main_func_name = parser_state.LogicInstLookupTable[plan.main_inst].func_name
    seen = set()
    names = []
    for region in capped_regions:
        if region.group in seen:
            continue
        seen.add(region.group)
        names.append(
            f"{region.label()} ({region.constraint.describe()}, "
            f"{region.realized} clks built)"
        )
    names_str = ", ".join(names) if names else "?"
    where = (
        f" (critical path in {hotspot_func}"
        f"{LOGIC.FUNC_SRC_LOC_STR(parser_state, hotspot_func)})"
        if hotspot_func is not None
        else ""
    )
    print(
        f"[sweep] WARNING: {main_func_name} limited by AUTO_PIPELINE latency "
        f"constraint(s) {names_str}{where}: the constrained call site(s) cannot "
        "take more registers. Raise or remove latency= / max_latency=, or lower "
        "the clock goal. Keeping best result.",
        flush=True,
    )
    plan.stopped_reason = "auto_pipeline_latency_limit"
    plan.auto_pipeline_limit_blame = names_str


def _REGION_GROUP_PLANS(plan, region):
    """`plan` and each peer (a MAIN at the same clock goal, SWEEP.SHARE_LOCK)
    holding a member of `region`'s group, with those members: one group
    realizes one .latency, so a decision for it is made for every member."""
    result = []
    for owner in [plan] + list(getattr(plan, "peers", ())):
        members = [r for r in owner.regions if r.group == region.group]
        if members:
            result.append((owner, members))
    return result


def AUTO_PIPELINE_REGION_FEEDBACK(plan, region, hotspot_func, target_mhz, curr_mhz, parser_state):
    """Failing-timing feedback for a critical path inside a region, applied to
    every member of its group (_REGION_GROUP_PLANS): more clocks, or at its limit
    the same clocks once more, with the hotspot weighted heavier.
    Returns (action string, made_change)."""
    import SWEEP

    if region.constraint.fsm_implementation is not None:
        STOP_AT_AUTO_PIPELINE_LATENCY_LIMIT(plan, parser_state, [region], hotspot_func)
        return f"stop(AUTO_FSM owns pipeline placement {region.label()})", False
    step = min(
        max((target_mhz / curr_mhz) * 1.05, SWEEP.FUNC_SCALE_MIN_STEP),
        SWEEP.FUNC_SCALE_MAX_STEP,
    )
    group = _REGION_GROUP_PLANS(plan, region)
    if region.at_cap() and region.rebalance_attempted:
        STOP_AT_AUTO_PIPELINE_LATENCY_LIMIT(plan, parser_state, [region], hotspot_func)
        return f"stop(auto-pipeline latency limit {region.label()})", False
    for owner, members in group:
        for r in members:
            if region.at_cap():
                r.rebalance_attempted = True
            else:
                r.grow = True
            if hotspot_func == region.func_name:
                # All of it: heavier delays everywhere are a smaller stage budget
                r.scale *= step
        if hotspot_func != region.func_name:
            owner.func_delay_scale[hotspot_func] = (
                owner.func_delay_scale.get(hotspot_func, 1.0) * step
            )
        owner.rebalancing = region.at_cap()
        owner.needs_replan = True
    if region.at_cap():
        return (
            f"rebalance_auto_pipeline({region.label()} at "
            f"{region.constraint.describe()})",
            True,
        )
    scale = plan.func_delay_scale.get(hotspot_func, region.scale)
    return f"grow_auto_pipeline({region.label()} x{scale:.2f})", True


def RESET_REGION_CALIBRATION_AFTER_LOCK(plan, region):
    """A mini-sweep just locked a helper inside `region`'s group, in every
    member (SWEEP.SHARE_LOCK). The group's scale was calibrated
    (start_latency=) and grown without the lock, so plan what remains from the
    clock period."""
    for _owner, members in _REGION_GROUP_PLANS(plan, region):
        for r in members:
            r.scale = 1.0
            r.anchor = None
            r.start_pending = False
            r.grow = False


def SNAPSHOT_PIPELINES(plans):
    """What the last build gave each pipeline of these plans ({main: plan})"""
    return {
        main: [pipeline.snapshot() for pipeline in plan.regions + plan.pipelines]
        for main, plan in plans.items()
    }


def RESTORE_PIPELINES(plans, snapshot):
    for main, states in (snapshot or {}).items():
        for pipeline, state in zip(plans[main].regions + plans[main].pipelines, states):
            pipeline.restore(state)


# ─────────────────────────────────────────────
# Register lifetimes of a pipelined entity: global-wire timing, the aligned globals
# carried in the IO registers, and PiplineHDLParams (which stage each wire's register
# starts and ends in). VHDL.py renders the pipelined architecture text from these
# (see its "Pipelined VHDL architecture text" section) once the TimingParams are final.
# ─────────────────────────────────────────────


def GLOBAL_WIRE_TIMING(var_info):
    """Timing of a global wire inside the pipelined function that uses it: "legacy",
    "aligned" or "volatile" (LOGIC.VariableInfo.pipeline_timing). See
    docs/AUTO_PIPELINE_DESIGN.md "Global wires in pipelines"."""
    return getattr(var_info, "pipeline_timing", "legacy")


def ALIGNED_GLOBAL_READS(Logic, pipeline_hdl_params):
    """Declared read globals sampled with the function's args (stage 0, input regs)."""
    return [
        wire
        for wire, var_info in Logic.read_only_global_wires.items()
        if GLOBAL_WIRE_TIMING(var_info) == "aligned"
        and wire in pipeline_hdl_params.wire_to_reg_stage_start_end
    ]


def ALIGNED_GLOBAL_WRITES(Logic, parser_state):
    """Shared written globals published with the function's return (last stage, output regs)."""
    return [
        wire
        for wire, var_info in Logic.write_only_global_wires.items()
        if GLOBAL_WIRE_TIMING(var_info) == "aligned"
        and LOGIC.GLOBAL_VAR_IS_SHARED(wire, parser_state)
    ]


# Post processed version of pipeline map with info specific to how auto-pipelined HDL is rendered
class PiplineHDLParams:
    def __init__(
        self, inst_name, Logic, parser_state, TimingParamsLookupTable, pipeline_map
    ):
        self.pipeline_map = pipeline_map
        self.wire_to_reg_stage_start_end = {}  # Same as comb range too
        # These used just internally? \/
        self.stage_to_driver_wires = {}
        self.stage_to_driven_wires = {}

        # Not needed for no submodule things like raw hdl
        if (
            LOGIC.LOGIC_IS_RAW_HDL(Logic, parser_state)
            or Logic.is_vhdl_func
            or Logic.is_vhdl_expr
            or Logic.vhdl_module_text is not None
            or Logic.func_name in parser_state.func_marked_blackbox
        ):
            return
        timing_params = TimingParamsLookupTable[inst_name]

        # Not all netlist wires are vhdl wires
        for wire_name in Logic.wire_to_c_type:
            # Skip constants here
            if LOGIC.WIRE_IS_CONSTANT(wire_name):
                continue
            # Skip globals too
            # Dont skip volatile globals, they are like regular wires
            if (
                wire_name in Logic.state_regs
                and not Logic.state_regs[wire_name].is_volatile
            ):
                continue
            # Skip VHDL input wires
            if LOGIC.WIRE_IS_VHDL_EXPR_SUBMODULE_INPUT_PORT(
                wire_name, Logic, parser_state
            ):
                continue
            if LOGIC.WIRE_IS_VHDL_FUNC_SUBMODULE_INPUT_PORT(
                wire_name, Logic, parser_state
            ):
                continue
            self.wire_to_reg_stage_start_end[wire_name] = [None, None]

        # Arrange into list of driven(write) wires per stage, and list of driver(read) wires

        # Init non-stages stuff,
        #   inputs
        #   clockenable
        #   outputs
        #   volatiles being input in first state, output in final
        if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(Logic, parser_state):
            input_wires = [LOGIC.CLOCK_ENABLE_NAME]
        else:
            input_wires = []
        for input_port in Logic.inputs:
            input_wires.append(input_port)
        # Inputs written in first stage
        for input_wire in input_wires:
            if 0 not in self.stage_to_driven_wires:
                self.stage_to_driven_wires[0] = []
            self.stage_to_driven_wires[0].append(input_wire)
        # Outputs read in final stage
        for output_port in Logic.outputs:
            if self.pipeline_map.num_stages - 1 not in self.stage_to_driver_wires:
                self.stage_to_driver_wires[self.pipeline_map.num_stages - 1] = []
            self.stage_to_driver_wires[self.pipeline_map.num_stages - 1].append(
                output_port
            )
        # Aligned global writes are published with the return: read in final stage
        for global_wire in ALIGNED_GLOBAL_WRITES(Logic, parser_state):
            if global_wire not in self.wire_to_reg_stage_start_end:
                continue
            if self.pipeline_map.num_stages - 1 not in self.stage_to_driver_wires:
                self.stage_to_driver_wires[self.pipeline_map.num_stages - 1] = []
            self.stage_to_driver_wires[self.pipeline_map.num_stages - 1].append(
                global_wire
            )
        # Vol written at input read at output
        vol_state_regs = []
        for state_reg in Logic.state_regs:
            if Logic.state_regs[state_reg].is_volatile:
                vol_state_regs.append(state_reg)
        for state_reg in vol_state_regs:
            # Input write
            if 0 not in self.stage_to_driven_wires:
                self.stage_to_driven_wires[0] = []
            self.stage_to_driven_wires[0].append(state_reg)
            # Do final read of vol wire, includes driver wire of vol too
            driver_of_vol_wire = Logic.wire_driven_by[state_reg]
            if self.pipeline_map.num_stages - 1 not in self.stage_to_driver_wires:
                self.stage_to_driver_wires[self.pipeline_map.num_stages - 1] = []
            self.stage_to_driver_wires[self.pipeline_map.num_stages - 1].append(
                driver_of_vol_wire
            )
            self.stage_to_driver_wires[self.pipeline_map.num_stages - 1].append(
                state_reg
            )

        # Loop over all stages
        for stage in range(0, self.pipeline_map.num_stages):
            stage_info = pipeline_map.stage_infos[stage]
            if stage not in self.stage_to_driver_wires:
                self.stage_to_driver_wires[stage] = []
            if stage not in self.stage_to_driven_wires:
                self.stage_to_driven_wires[stage] = []
            # Sub output ports when module latency >0 pipeline wires are whats driven from submodule
            for submodule_output_port_wire in stage_info.submodule_output_ports:
                self.stage_to_driven_wires[stage].append(submodule_output_port_wire)
            # Driver driven pairs from each submodule level
            for submodule_level_info in stage_info.submodule_level_infos:
                # Driver driven pairs
                for (
                    driver_driven_wire_pair
                ) in submodule_level_info.driver_driven_wire_pairs:
                    driver_wire, driven_wire = driver_driven_wire_pair
                    if driven_wire in self.wires_to_decl:
                        self.stage_to_driven_wires[stage].append(driven_wire)
                    if driver_wire in self.wires_to_decl:
                        self.stage_to_driver_wires[stage].append(driver_wire)
                # Submodule instances
                for sub_inst in submodule_level_info.submodule_insts:
                    submodule_inst_name = (
                        inst_name + LOGIC.SUBMODULE_MARKER + sub_inst
                    )
                    sub_logic = parser_state.LogicInstLookupTable[submodule_inst_name]
                    # CE, inputs are read at instantiation
                    # In wires include ce
                    if LOGIC.LOGIC_NEEDS_CLOCK_ENABLE(sub_logic, parser_state):
                        sub_in_wires = [
                            sub_inst
                            + LOGIC.SUBMODULE_MARKER
                            + LOGIC.CLOCK_ENABLE_NAME
                        ]
                    else:
                        sub_in_wires = []
                    for input_port in sub_logic.inputs:
                        in_wire = sub_inst + LOGIC.SUBMODULE_MARKER + input_port
                        sub_in_wires.append(in_wire)
                    for in_wire in sub_in_wires:
                        if in_wire in self.wires_to_decl:
                            self.stage_to_driver_wires[stage].append(in_wire)
                    # HACK AF for VHDL expr and func since input wires dont get named
                    # So need to manually see reading of driver of input ports
                    # Mock Orange - Song in D
                    if sub_logic.is_vhdl_func or sub_logic.is_vhdl_expr:
                        for in_wire in sub_in_wires:
                            driver_of_in_wire = Logic.wire_driven_by[in_wire]
                            if driver_of_in_wire in self.wires_to_decl:
                                self.stage_to_driver_wires[stage].append(
                                    driver_of_in_wire
                                )
                    # Outputs are driven(written) if latency is 0
                    sub_latency = timing_params.GET_SUBMODULE_LATENCY(
                        submodule_inst_name, parser_state, TimingParamsLookupTable
                    )
                    if sub_latency == 0:
                        for out_port in sub_logic.outputs:
                            out_wire = sub_inst + LOGIC.SUBMODULE_MARKER + out_port
                            if out_wire in self.wires_to_decl:
                                self.stage_to_driven_wires[stage].append(out_wire)

        # Do passes over drivers and driven wires per stage to find range of use

        # If a wire is written in a stage then its registers before then arent needed
        # Because wires are only written once - should be true
        # If a wire is read in a stage then need need registers up to prev stage to read from
        # Reverse order hides fact that VHDL func+expr module driver wires are weird?
        for stage in range(self.pipeline_map.num_stages - 1, -1, -1):
            driver_wires = self.stage_to_driver_wires[stage]
            driven_wires = self.stage_to_driven_wires[stage]
            for driver_wire in driver_wires:
                curr_start, curr_end = self.wire_to_reg_stage_start_end[driver_wire]
                if curr_end is None:
                    curr_end = stage - 1
                    self.wire_to_reg_stage_start_end[driver_wire] = [
                        curr_start,
                        curr_end,
                    ]
            for driven_wire in driven_wires:
                curr_start, curr_end = self.wire_to_reg_stage_start_end[driven_wire]
                if curr_start is None:
                    curr_start = stage
                    self.wire_to_reg_stage_start_end[driven_wire] = [
                        curr_start,
                        curr_end,
                    ]

        # Extra try to find start for wires that are never driven (read only driver)
        # Extra try to find end for wires that are never drivers (write only driven)
        # Only needed for write only globals?
        for stage in range(self.pipeline_map.num_stages - 1, -1, -1):
            driver_wires = self.stage_to_driver_wires[stage]
            driven_wires = self.stage_to_driven_wires[stage]
            for driver_wire in driver_wires:
                curr_start, curr_end = self.wire_to_reg_stage_start_end[driver_wire]
                if curr_start is None or (stage < curr_start):
                    curr_start = stage
                    self.wire_to_reg_stage_start_end[driver_wire] = [
                        curr_start,
                        curr_end,
                    ]
            for driven_wire in driven_wires:
                curr_start, curr_end = self.wire_to_reg_stage_start_end[driven_wire]
                if curr_end is None or (stage - 1 > curr_end):
                    curr_end = stage - 1
                    self.wire_to_reg_stage_start_end[driven_wire] = [
                        curr_start,
                        curr_end,
                    ]

        # Adjust range of use for non vol read only global wire network
        # Entire network downstream from var needs to be read at same time
        upstream_var_to_earliest_stage = {}
        for wire in self.pipeline_map.read_only_global_network_wire_to_upstream_vars:
            upstream_vars = (
                self.pipeline_map.read_only_global_network_wire_to_upstream_vars[wire]
            )
            if wire not in self.wire_to_reg_stage_start_end:
                continue
            start_stage, end_stage = self.wire_to_reg_stage_start_end[wire]
            if start_stage is None:
                continue
            for upstream_var in upstream_vars:
                if upstream_var not in upstream_var_to_earliest_stage:
                    upstream_var_to_earliest_stage[upstream_var] = start_stage
                if start_stage < upstream_var_to_earliest_stage[upstream_var]:
                    upstream_var_to_earliest_stage[upstream_var] = start_stage
        for wire in self.wire_to_reg_stage_start_end:
            start_stage, end_stage = self.wire_to_reg_stage_start_end[wire]
            if start_stage is None:
                continue
            if wire in self.pipeline_map.read_only_global_network_wire_to_upstream_vars:
                upstream_vars = (
                    self.pipeline_map.read_only_global_network_wire_to_upstream_vars[
                        wire
                    ]
                )
                for upstream_var in upstream_vars:
                    ro_var_info = Logic.read_only_global_wires[upstream_var]
                    timing = GLOBAL_WIRE_TIMING(ro_var_info)
                    # Volatile: each consumer reads the live wire at its own stage
                    if ro_var_info.is_volatile or timing == "volatile":
                        continue
                    # Aligned: sampled with the args at stage 0, carried to every use.
                    # Legacy: sampled at the earliest use of the whole network.
                    if timing == "aligned":
                        earliest_start_stage = 0
                    else:
                        earliest_start_stage = upstream_var_to_earliest_stage[
                            upstream_var
                        ]
                    if earliest_start_stage < start_stage:
                        self.wire_to_reg_stage_start_end[wire] = (
                            earliest_start_stage,
                            end_stage,
                        )

        # Pass to clear all record of unused None,None
        wires_to_rm = []
        for wire in self.wire_to_reg_stage_start_end:
            curr_start, curr_end = self.wire_to_reg_stage_start_end[wire]
            # print("wire, curr_start, curr_end", wire, curr_start, curr_end)
            if curr_start is None and curr_end is None:
                # Constants handled special outside pipeline, wont have start end
                if (
                    not Logic.WIRE_DO_NOT_COLLAPSE(wire, parser_state)
                    and wire
                    not in self.pipeline_map.const_network_wire_to_upstream_vars
                    and wire
                    not in self.pipeline_map.read_only_global_network_wire_to_upstream_vars
                ):
                    wires_to_rm.append(wire)
        for wire_to_rm in wires_to_rm:
            self.wire_to_reg_stage_start_end.pop(wire_to_rm)

    @property
    def wires_to_decl(self):
        # Same wires, same order, as wire_to_reg_stage_start_end's keys
        return self.wire_to_reg_stage_start_end.keys()
