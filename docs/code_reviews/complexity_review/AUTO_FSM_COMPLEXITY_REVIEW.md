# AUTO_FSM complexity review

Resource sharing, scheduling, register allocation, feedback and generated FSMs for Python HDL. [AUTO_FSM design](../../AUTO_FSM_DESIGN.md) is necessary context: this is not the legacy C coroutine frontend.

Source: [AUTO_FSM.py](../../../src/AUTO_FSM.py). The pinned-unit reporting path and mapped-endpoint helper were rechecked on the working tree based on `f5f07d17`; line counts and unrelated findings remain from the structural snapshot based on `9eafa7d8`, including concurrent multi-clock changes. Function names are the stable navigation aid. Suspected failure cases are not confirmed bugs unless explicitly labeled.

## Table of Contents

- [Measurements](#measurements)
- [Ranked hotspots](#ranked-hotspots)
- [Duplication and simplification](#duplication-and-simplification)
- [Validation](#validation)

## Measurements

| Physical lines | Lizard NLOC | Functions | Functions with CCN > 15 | Maximum function CCN |
|---:|---:|---:|---:|---:|
| 8,080 | 5,977 | 190 | 26 | 108 |

Highest-scoring functions: `generate` (6999–7557, CCN 108); `_BUILD_SCHEDULE` (3383–3754, CCN 75); `_SWEEP_MIN_AREA_SCHEDULE` (4238–4672, CCN 53).

CCN is a branch-count heuristic, not a defect count. File hash and reproducible measurement method are in [the measurement record](METRICS.json) and [experiments](REVIEW_EXPERIMENTS.md#measurement-method).

## Ranked hotspots

1. **Schedule construction** — `_BUILD_SCHEDULE` (3383–3754). Purity, graph cleanup, decomposition, unit pipeline choices, mux/control timing snapshots, resource binding and latency constraints converge in one routine. A schedule must obey dependencies, unit occupancy, select arrival and output-register conventions simultaneously.
2. **Area search with timing constraints** — `_SWEEP_MIN_AREA_SCHEDULE` (4238–4672), `SCHEDULE_DAG`, `ESTIMATE_SCHEDULE_AREA`. Open, unshare, pipeline, merge and fuse moves are scored by rescheduling the whole graph. Shared dictionaries encode both a candidate and measurement history. A stale timing snapshot or an incompletely copied candidate can make a later score depend on exploration order. A search's inputs are also implicit (found on the tree after commit `259575a7`): it reads tables other call sites fill — candidate tables keyed by built-in or shape (`_CANDIDATE_TABLES`), operand-mux delays that exist only when some scheduled FSM instantiates the shape (`AUTO._measured_mux_du`) and `AUTO._resolve_delay_du`'s per-parse memo — and nothing in the code marks which entities an elaboration prepared and which a search materialized. The persistent search cache therefore digests each call site's closure and records the rest while the search runs (`HARVEST_AUTO_FSM_SCHEDULES`); `inst/auto_fsm_independence_test.py` checks that a search reads nothing else. Explicit search inputs would replace that record. Suspected, not reproduced: `_resolve_delay_du` memoizes per entity a bottom-up sum computed with the first caller's `delays`, so a call site searched after another could see the other's snapshot.
3. **FSM emission** — emitter `generate` (6999–7557). Register allocation, input-storage reduction, rolling output packs, state encoding, operand selection, pipelined functional units and stream valid behavior are emitted together. Read-old/write-next ordering and the optional output register are cycle semantics, not formatting details.
4. **Selector equivalence and mux factoring** — `_selection_chains`, operand-equivalence/factor plans, `_emit_operand_factor_plan`. Predicate exclusivity and cast preservation justify balanced selection and shared operands. An incorrect default for an out-of-range selector or loss of an intermediate cast changes hardware even when the scheduled arithmetic is unchanged.
5. **Outer schedule/confirm loop** — `DO_SCHEDULE_PASSES` and timing attribution. A new FSM changes elaboration, its latency-derived surroundings and the pipeline sweep. Failure can come from arithmetic, control/mux fanout or an unrelated crossed MAIN. Changing the schedule based on the wrong path creates growth without progress. Pinned-unit workers now pass reports through `SYN.RUN_INST_SYN_AND_REPORT_TIMING`; mapped Q/QN alias discovery is public on DEVICE_MODELS (`MAPPED_ENDPOINT_ALIASES`). Diagnostic source/cut advice does not change FSM schedule decisions. `_attribute_path` reads the shared `path_elements` list, which Open Tools reports also fill, but accepts only elements with a Vivado `delay_type`: a backend that starts reporting ordered steps would otherwise change schedules. Two keys coexist (tree after `edfb902a`): per-call-site tables (`GET_TAGS`, schedules, source identities, provenance, rejections, elaborators) are keyed by the tag's `binding_key`, while the passthrough is named from `canonical_key`; they differ only when objects of one key are used at different clock goals, so single-goal tests do not catch a mix-up. `COLLECT_AUTO_FSM_KEYS` scans every function's Logic, including functions no MAIN reaches, while the budget comes from instance owners (`pypeline_auto_owner_mains`), so an unreached call site is scheduled unconstrained; narrowing the scan breaks `REPARSE` and `CHECK_SCHEDULES_APPLIED`, which expect a schedule for every elaborated call site.
   Every parse prepares the candidates again (`_PREPARE_CANDIDATES`, the bootstrap
   and each scheduled pass), and a new process cannot reuse them: AUTO_COMB_OPT's
   plan cache `_PLANS` is process-local, unlike the persisted schedule searches.
   WireGuard's shared default profile spent 11.9 s of its 31.5 s first parse there
   (soft and split equivalents; the comb-opt search was 0.05 s), and
   `built_hardware_core_design.py` 20.9 s of 22 s (the comb-opt search of one small
   AUTO_FSM). Wall-clock timers, working tree on `f0471102`.

## Duplication and simplification

Hierarchy predicates duplicate AUTO_PIPELINE's traversal. Schedule identity/preparation and source emission overlap with AUTO/AUTO_COMB_OPT, although the shared `_GraphCodegen` already removes some duplication. Keep that existing sharing.

The measurement parser states are shallow copies of the design's with their own instance tables (`_unit_isolated_tree`, `_measure_entities`; tree after commit `25a92c18`). Their `main_mhz` names a root instance (`auto_fsm_measure_<hash>`, `auto_fsm_characterize_<hash>`), not a MAIN function, while every other `ParserState` keys `main_mhz` by MAIN function names. They reach the backends' per-instance synthesis, so code there that indexes `FuncLogicLookupTable` by a `main_mhz` key fails on them: `SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP` used to evaluate `VHDL.NEEDS_GLOBAL_WIRES_VHDL_PACKAGE` before checking for an instance, which raised a `KeyError` once that predicate read the MAINs' Logic (`synth_device_models:auto_fsm_no_pins_test`). A measurement state that named its root in its own field, or a per-instance synthesis call that takes no `ParserState` MAIN tables, would remove the trap.

Use explicit immutable records for graph, binding, schedule, storage allocation and observations. Verify a schedule before emission: dependencies available, no illegal resource overlap, storage lifetime respected, output timing explicit. Pass a finished allocation/control plan to a simpler emitter. Make each search move a data transformation with a rejection reason. The area search's step loop now does this for building and judging: each move is an (opened, unshared, pipelined, merged, fused) tuple that one path builds and rejects, which is what lets `_map_forked` build a step's moves in parallel. `test_area_search_is_the_same_at_any_jobs` (`inst/auto_fsm_unit_test.py`) checks the result does not depend on where a move is built. Generating the moves is still four separate loops.

Longer term, emit a scheduled IR directly. CIRCT scheduling infrastructure is a candidate for comparing scheduling kernels, but Pypeline's measured mux costs, pipeline placements, register sharing and iterative tool feedback still require custom policy. Replacing only the list scheduler will not remove most of this file.

## Validation

No new wrong FSM was reproduced. Use existing purity, resource, tighten, stream and QoR tests; add differential schedule interpretation versus emitted HDL for representative binary/onehot control, zero-work graphs, narrowed operands, output-register choices and stalls. Check cold/warm passes produce the same pinned circuit and that a failed trial restores the complete passing schedule.

See the [cross-module recommendations](REVIEW_COMPLEXITY.md).

