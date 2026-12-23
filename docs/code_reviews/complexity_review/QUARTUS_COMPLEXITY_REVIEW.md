# QUARTUS complexity review

Quartus adapter and LPM_MULT primitive rendering, called after Python elaboration through SYN. See [the backend contract](../../SYN_DESIGN.md#3-the-backend-contract).

Source: [QUARTUS.py](../../../src/QUARTUS.py). The timing-evidence paths were rechecked on the working tree based on `f5f07d17`; line counts and unrelated findings remain from the review snapshot based on `9eafa7d8`. Failure scenarios are hypotheses unless explicitly confirmed.

## Table of Contents

- [Measurements](#measurements)
- [Ranked hotspots](#ranked-hotspots)
- [Duplication and simplification](#duplication-and-simplification)
- [Validation](#validation)

## Measurements

| Physical lines | Lizard NLOC | Functions | Functions with CCN > 15 | Maximum function CCN |
|---:|---:|---:|---:|---:|
| 528 | 362 | 10 | 0 | 13 |

Highest-scoring functions: `__init__` (165–253, CCN 13); `SYN_AND_REPORT_TIMING_NEW` (289–455, CCN 8); `PART_TO_FAMILY` (29–42, CCN 6).

CCN is a branch-count heuristic, not a defect count. File hash and reproducible measurement method are in [the measurement record](METRICS.json) and [experiments](REVIEW_EXPERIMENTS.md#measurement-method).

## Ranked hotspots

1. **Path parsing/selection** — `PathReport.__init__` (165–253), `ParsedTimingReport.__init__` (148–161). TimeQuest tables place the latch edge label after two numeric columns. A compact report may put the value after the label. Both grammars are covered by `quartus_timing_unit_test`, including the rows from the Quartus Lite 20.1 float32 log. The parser compares same-clock slack per group. Mixing a launch-clock group with a crossing would let the crossing hide a real failure. `quartus_timing_unit_test` exercises both orders, malformed rows and the absence of a same-clock result. The current adapter retains raw and normalized nodes, launch/latch clocks and timing requirement/slack; it explicitly marks path ordering unavailable because the resource collection is unordered.
2. **Shared run scaffolding** — `SYN_AND_REPORT_TIMING_NEW` (289–455). Directory, entity/hash, constraints, manifest, reuse and script logic largely repeats other backends.
3. **Primitive latency** — `GET_PRIMITIVE_MODULE_TEXT` (51–127). LPM_MULT parameterization must agree with compiler latency and signedness; hardware-specific rules belong here.
4. **Constraint dependency** — this backend consumes the shared SYN clock writer. The three-clock separator defect is confirmed in [SYN's review](SYN_COMPLEXITY_REVIEW.md#duplication-and-simplification), not in this parser.

## Duplication and simplification

Extract generic run preparation/reuse into SYN and use a shared validated report record. Keep Quartus grammar and primitive rendering local. Build asynchronous clock constraints from a list of commands with one serialization boundary.

## Validation

The malformed shared SDC output was reproduced without Quartus. The parser fixtures exercise missing clock and slack fields. Test escaped endpoint names and signed/unsigned LPM_MULT latency before replacing its adapter.

See the [cross-module recommendations](REVIEW_COMPLEXITY.md).

