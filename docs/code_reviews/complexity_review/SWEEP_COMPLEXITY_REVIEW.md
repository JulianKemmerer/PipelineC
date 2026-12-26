# SWEEP complexity review

The largest concentration of decision complexity: physical placement planning, report attribution, timing refinement, trimming, locks and latency memory. [SWEEP design](../../SWEEP_DESIGN.md) documents the intended decision order and conservative treatment of missing evidence.

Source: [SWEEP.py](../../../src/SWEEP.py). The timing-evidence paths were rechecked on the working tree based on `f5f07d17`; line counts and unrelated findings remain from the review snapshot based on `9eafa7d8`. Failure scenarios are hypotheses unless explicitly confirmed.

## Table of Contents

- [Measurements](#measurements)
- [Ranked hotspots](#ranked-hotspots)
- [Duplication and simplification](#duplication-and-simplification)
- [Validation](#validation)

## Measurements

| Physical lines | Lizard NLOC | Functions | Functions with CCN > 15 | Maximum function CCN |
|---:|---:|---:|---:|---:|
| 9,446 | 7,281 | 183 | 37 | 339 |

Highest-scoring functions: `DO_PLANNED_THROUGHPUT_SWEEP` (6596–8337, CCN 339); `RESOLVE_INTERNAL_PIPELINE_PLACEMENTS` (2545–2801, CCN 71); `finalize` (846–1089, CCN 60).

CCN is a branch-count heuristic, not a defect count. File hash and reproducible measurement method are in [the measurement record](METRICS.json) and [experiments](REVIEW_EXPERIMENTS.md#measurement-method).

## Ranked hotspots

1. **Refinement orchestration** — `DO_PLANNED_THROUGHPUT_SWEEP` (6596–8337, 1,742 lines, CCN 339). Plans, planless MAINs, regions, MCP counts, trim probes, snapshots, repeated implementations, fallback measurements, budgets and final reports coexist. Many `best_*` and `met_snapshot_*` variables must be restored together. A partial rollback can report timing from one implementation while emitting another.
   - Observed on the tree based on `9fbd5d9f`: a lock found during post-met trim probing is kept even when it is deeper than the best met implementation. `region_root_minisweep_design.py` on sky130 at 120 MHz, reset-free, both `REGION_ROOT_WRAPPER` settings and the unchanged baseline compiler: iteration 3 met at 23 cuts (130.95 MHz), the trim at 13 failed and blamed the region, its mini-sweep locked 26 cuts, and the build ended at 26 slices (122.9 MHz). The rule exists so a shallower lock found by a failing trim is not discarded (`SWEEP_DESIGN.md#start_latency-regions-and-mini-sweeps`). Suspected gap: no comparison of the lock's depth with the best met result before keeping it.
2. **Landscape and placement geometry** — `SliceLandscape.finalize` (846–1089), `RESOLVE_INTERNAL_PIPELINE_PLACEMENTS` (2545–2801), boundary-cover planning and `APPLY_PIPELINE_PLACEMENTS`. Continuous delay estimates become discrete legal bit/operation boundaries. Reconvergent paths require coherent placement; requested cut count differs from actual added latency.
3. **Path ownership and decisions** — MAIN role queries, failure classification and synthesis observations. A path can cross a MAIN without being repairable by adding latency there. The current crossing/endpoint distinction is valuable. Its repeated use in feedback, confirmation and reporting creates opportunities for inconsistent interpretations. Timing-linked advice remains a separate read-only callback and does not feed the sweep policy (rechecked on the working tree based on `3a3d411e`). Its recursive graph retains input-port drivers and route branches, and priced leaf components propagate latest arrivals through parallel routes. It ranks legal ungrouped one-cycle output cut surfaces by predicted worst stage, evaluates the current planner output set, and retains related inputs for alignment review. Candidate ranking puts target-meeting placements first, then minimizes added cycles and worst stage. The graph traverses zero-cut AUTO_PIPELINE wrappers. It shares `HAS_PHYSICAL_REGISTERS` with the lowering guard for ordinary and tagged children, including exact bit boundaries. Hierarchy bookkeeping slices alone provide no proof of a register. When the measured root has no legal landscape, one usable AUTO_PIPELINE region can be analyzed as a separate scope, with the surrounding logic left unpriced unless the full interval can be priced independently. A missing leaf cost makes the complete graph estimate unavailable; ordered steps fill one only when attribution and contribution totals fully reconcile with no unassigned or routing delay. Bit-level operation dependencies and grouped fallback candidates remain outside the graph model. The state-driver map in `TIMING_DEPENDENCY_GRAPH` checks who updates a register without inventing a combinational edge through it. Selector entry is accepted only when the ordered measured function list names that MUX; the graph can trace the update through downstream logic and start at a stateful memory boundary. The resulting no-transfer-path hint remains advisory because it cannot establish instruction state or handshake semantics. `timing_attribution_unit_test` covers selector entry, downstream update MUXes, a memory launch boundary, unrelated state and held-only rejection.
   - Function attribution (`RANK_PATH_FUNC_CANDIDATES`, `ATTRIBUTION_BASIS`) finds function names as substrings of register names, but registers are named by instance labels: the name a call uses, not the function's module-qualified name. A function reached through an import or an alias is never found by name. Evidence (tree `9fbd5d9f`): on WireGuard's Poly1305 body, `feedback_mul_add_mod_…` labels an instance of `poly1305_math_residue_mul_add_mod_inferred`. An AUTO_PIPELINE root also carries the wrapped function's bare name, so before region roots were also matched by label path (`SYN.INSTANCE_LABEL_POSITION`, a fallback after name matches), WireGuard tagged one-line local wrappers to be attributed and mini-swept ([#387](https://github.com/JulianKemmerer/PipelineC/issues/387)).
   - The fallback keeps every name-matched attribution as it was. Imported helpers remain unattributed ([#389](https://github.com/JulianKemmerer/PipelineC/issues/389)). The emitted hierarchy (`SYN._VHDL_INSTANCE_TRIE`, already used for MAIN roles) would attribute exactly, but replacing name matching changes what wrapper designs blame, so it needs sweep A/B evidence first.
4. **Persistent latency evidence** — `RESOLVE_LATENCY_MEMORY`, subtree digests, hints and concrete locks. Reparse changes instance labels and sometimes types. Reusable memory needs semantic compatibility, while an exact lock needs physical compatibility. Restoring either by an insufficient key can silently overconstrain a new design.
5. **Accounting and termination** — `RECORD_SYNTHESIS_OBSERVATION` (9237–9403), implementation signatures and synthesis budgets. Planning attempts, actual tool calls and reused observations are distinct. A repeated physical implementation should not consume unnecessary tool runs or falsely imply progress.
   - Observed on the working tree on top of `deac5d21`: the plateau stop (`AT_PLATEAU`) needs a flat fmax, so a falling one does not end the sweep. The case was `sweep_floor_detect_design.py` on sky130, built with a reset pin under `reset_registers="all"` (`-D SWEEP_FLOOR_DETECT_MHZ=100`).
   - fmax went 49.78 → 44.94 → 34.54 → 23.10 MHz while cuts grew 26 → 65: each replan's registers lengthened the reset pin's fanout net, which was the critical path. `RESET_DISTRIBUTION_PATH` names those paths, but `RESET_PATH_STOPS_PLAN` keeps the feedback, as iteration 5 did better.
   - Eight more replans then reused the same implementation without a tool run, and the sweep stopped at iteration 17 (`no_realized_change`).
   - The best result, 49.78 MHz, was kept. The cost was three wasted, growing syntheses (1:16, 1:48 and 3:14) and eight planning iterations.
   - Suspected gap: no stop for "more cuts, lower fmax" over consecutive iterations, for whatever net (a reset, a clock enable, a select) grows with the register count.

## Duplication and simplification

The large opportunity is to reduce independent state variables, not split the 1,742-line function into arbitrary helpers. Define a complete `Candidate` snapshot (timing table, placements, locks, regions, MCP counts, identity), an immutable `Observation`, and an explicit action such as refine, measure, trim, restore or stop. A pure decision function returns the next action; one executor applies it.

Use one path-classification result for feedback, confirmation and history. Keep typed placement objects; the older scalar-cut vocabulary should remain only where required as an adapter. Consolidate repeated floor calculations and landscape traversal, but preserve the semantic difference between optimistic estimates and hard legality bounds.

**Timing diagnostics and the planner** (working tree based on `3a3d411e`). `ANALYZE_TIMING_EVIDENCE` and the `TIMING_GRAPH_*` functions added about 2,000 lines here. They already use `BUILD_SLICE_LANDSCAPE`, `PLAN_PIPELINE_PLACEMENTS` and `PREDICTED_STAGE_DELAYS_NS`, and keep their own recursive instance graph (`TIMING_DEPENDENCY_GRAPH`), latest-arrival estimate (`TIMING_GRAPH_ARRIVAL_ESTIMATE`), stage estimate (`TIMING_GRAPH_PLACEMENT_STAGE_ESTIMATE`) and minimum-cut search. `SYN.TIMING_PATH_ATTRIBUTION` matches report names to instances beside the sweep's `RANK_PATH_FUNC_CANDIDATES`. This overlap with the AUTO features is expected. Future work can combine and reorganize it, for example as one graph with arrival times and one name-to-instance match that the planner, the other AUTO features and the report all read. One loop body holds the whole analysis of a path, so what an advice record depends on is stated apart, in `TIMING_ADVICE_INPUTS` and `SYN.TIMING_STEP_INPUTS`, which have to follow what the estimates and `TIMING_STEP` read. `EARLY_LOGIC` and `REGISTER_BYPASSES` (working tree based on `e9ab5311`) read the same graph with traversals of their own; `_GRAPH_INTO_STATEFUL_CALLS` joins the graphs of nested calls because the graph itself stops at calls with registers.

Moving the internal placement experiment interface out of the main planner improves navigation but does not itself reduce total code. Remove obsolete policy paths only after proving that current callers and benchmark use no longer need them. MLIR does not replace the vendor feedback policy here.

## Validation

No new failing sweep was reproduced. Replay recorded observations through extracted decisions and require identical actions, not just identical final MHz. Test rollback restores the whole implementation; unrelated passing MAINs retain placement; missing paths cannot establish success; repeated signatures do not trigger duplicate synthesis. Compare QoR and tool-run counts on identical cold/warm baselines before deleting a policy branch.

See the [cross-module recommendations](REVIEW_COMPLEXITY.md).

