# Throughput sweeps

How PypelineC uses the synthesis API to iterate toward a timing goal: the
planned sweep, the coarse sweep, and the seeded confirm-or-sweep. This is the
machinery every temporal AUTO feature shares; each feature's own feedback
into the loop is documented with that feature.

- Implementation: [`src/SWEEP.py`](../src/SWEEP.py).
- The synthesis runs, reports and delay model it drives:
  [`SYN_DESIGN.md`](SYN_DESIGN.md).
- What a pipeline *is* (slices, IO registers, the pipeline map, VHDL
  lowering) and the AUTO_PIPELINE build loop:
  [`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md).

> **Reference, not a logbook.** Describe the system as it is now, in the present
> tense. No dated entries, no session write-ups — `git log` is the change record.
> When behavior changes, edit the affected section in place; when the *reason* is
> worth keeping, revise the matching entry in this file's `History` section rather
> than appending a new one. See
> [documentation conventions](pypeline_DESIGN.md#documentation-conventions).

## Table of Contents

- [1. Who does what](#1-who-does-what)
- [2. Concepts: cut subtrees, landscapes, and cut planning](#2-concepts-cut-subtrees-landscapes-and-cut-planning)
  - [A running example](#a-running-example)
  - [Cut subtree](#cut-subtree)
  - [Landscape, segments, and typed candidates](#landscape-segments-and-typed-candidates)
  - [Flat functions, fixed placements, and traces](#flat-functions-fixed-placements-and-traces)
  - [Floor](#floor)
  - [Concrete hotspot locks](#concrete-hotspot-locks)
  - [Plan](#plan)
- [3. The refinement loop](#3-the-refinement-loop)
- [4. Feature-specific feedback in the loop](#4-feature-specific-feedback-in-the-loop)
- [5. Latency memory](#5-latency-memory)
  - [Untimed regions](#untimed-regions)
- [6. Command line](#6-command-line)
- [7. Tests](#7-tests)
- [8. Limitations and future work](#8-limitations-and-future-work)
- [History](#history)
  - [Why the planned sweep replaced the middle-out sweep](#why-the-planned-sweep-replaced-the-middle-out-sweep)
  - [Mux select-fanout cliff](#mux-select-fanout-cliff)
  - [Divider acceptance and the 48-slice intermediate level](#divider-acceptance-and-the-48-slice-intermediate-level)
  - [Hard floors need path evidence](#hard-floors-need-path-evidence)
  - [start_latency regions and mini-sweeps](#start_latency-regions-and-mini-sweeps)
  - [Region roots and one-line wrappers](#region-roots-and-one-line-wrappers)
  - [Locks shared by MAINs at one goal](#locks-shared-by-mains-at-one-goal)
  - [Cross-MAIN handshake paths](#cross-main-handshake-paths)

---

## 1. Who does what

| file | role in a sweep |
|---|---|
| `src/SWEEP.py` | The common machinery: cut subtrees, slice landscapes, floor prediction, cut planning and typed placement, applying placements to `TimingParams`, hotspot attribution and mini-sweeps, plan accounting, `sweep_history.json`, the latency memory (§5; a build's `INSTALL_LATENCY_HINTS` and `APPLY_LATENCY_MEMORY`), the end-of-build results (`WRITE_SWEEP_RESULTS`), and the drivers — `DO_THROUGHPUT_SWEEP` (entry point), `DO_PLANNED_THROUGHPUT_SWEEP` (the refinement loop), `DO_COARSE_THROUGHPUT_SWEEP` (`--coarse` and mini-sweeps), `DO_SEEDED_CONFIRM_OR_SWEEP` (the pin-and-confirm confirmation run). |
| `src/SYN.py` | The synthesis API the sweep calls: delay collection, single-instance and whole-design synthesis, parsed timing reports ([`SYN_DESIGN.md`](SYN_DESIGN.md)). |
| `src/AUTO_PIPELINE.py` | The pipeline representation the sweep edits (including the concrete-pipeline snapshots that locks replay), and AUTO_PIPELINE-specific feedback: independent tag regions are planned and enforced on every iteration, including eligible unconstrained tags with clock goals ([`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md#6-constrained-auto_pipeline-regions-latency--start_latency--max_latency)). |
| `src/AUTO_MULTI_CYCLE.py` | AUTO_MULTI_CYCLE feedback: failing multi-cycle paths raise their cycle count ([`AUTO_MULTI_CYCLE_DESIGN.md`](AUTO_MULTI_CYCLE_DESIGN.md#3-sweep-feedback)). |
| `src/AUTO_FSM.py` | Wraps the whole sweep in its own schedule-and-confirm loop ([`AUTO_FSM_DESIGN.md`](AUTO_FSM_DESIGN.md#34-the-driver-loop)). |
| `src/PYRTL.py`, `src/DEVICE_MODELS.py` | The `SYN_TOOL` backends the delay model and fast sweeps are built on — see [`DEVICE_MODELS_DESIGN.md`](DEVICE_MODELS_DESIGN.md) for the real sky130 liberty STA backend (`PART("sky130...")` / `--syn_tool device_models`) and why it exists (PyRTL's own cost model has no fanout/load term at all). |

Vocabulary used throughout (each defined in detail later; the measurement
frontier and estimated delays are part of the delay model in
[`SYN_DESIGN.md`](SYN_DESIGN.md#5-scoped-synthesis-and-delay-estimates)):

| term | one-liner |
|---|---|
| **slice** | one serial register boundary inserted by pipelining; it is represented either by a raw-leaf-local fraction in `TimingParams._slices` or by an operation instance's input/output-register flag |
| **cut** | a requested stage boundary on a whole *cut subtree*'s delay axis; typed planning resolves it to one or more concrete physical placements |
| **cut subtree** | the largest subtree registers may be added to (a comb MAIN, or each AUTO_PIPELINE-tagged region) |
| **absorbing** | an instance is sliceable and every untagged caller up to MAIN can absorb added latency; a directly AUTO_PIPELINE-tagged call stops the caller walk |
| **landscape** | the flattened delay axis of one cut subtree: where every nanosecond of logic lives and whether a cut may land there |
| **segment** | one leaf-most piece of that axis (sliceable / atomic / locked) |
| **placement** | one typed physical register location: an operation-instance input/output boundary or a genuine bit-internal leaf cut; `fixed` placements are retained by controlled internal experiments |
| **floor** (legacy internal name) | estimated minimum stage period, or reciprocal frequency ceiling; never an fmax lower bound |
| **plan** | per-MAIN sweep state: cut subtrees, landscapes, cuts, learned scale factors, locks |
| **measurement frontier** | the outermost eligible fully combinational pipeline functions; their measured through-delays calibrate placement geometry. Scoped fallback can measure eligible combinational descendants. AUTO_MCP endpoint reports and AUTO_FSM calibration are separate consumers. |
| **lock** | a mini-sweep result whose internal slices are frozen onto eligible instances of a func in the blamed MAIN and in every MAIN at the same clock goal (`params_are_fixed`, `SHARE_LOCK`); optional input/output banks are selected from each MAIN's parent dataflow rather than assumed per instance |
| **trim** | post-met iterations that retry with fewer cuts to prove the stage count is minimal |

## 2. Concepts: cut subtrees, landscapes, and cut planning

### A running example

Every concept below is illustrated with this little design (PipelineC-style
pseudo code; delays are made-up round numbers, 1 unit = 1 ns here — real
landscapes use tenths of ns, `DELAY_UNIT_MULT`):

```c
uint8_t mul_add(uint8_t x) { return x * 3 + 1; }   // comb: MULT then ADD

uint8_t acc(uint8_t x) {                            // stateful: Reg inside
    static uint8_t total;                           //  -> cannot be sliced
    total += x;
    return total;
}

#pragma MAIN_MHZ my_main 100.0                      // goal: 10 ns period
uint8_t my_main(uint8_t x) {
    uint8_t a = mul_add(x);                         // 10 ns of comb
    uint8_t s = acc(a);                             //  5 ns atomic span
    return mul_add(s);                              // 10 ns of comb again
}
```

Instance tree with per-func delays after the presynth wave (leaves measured
via synthesis + disk cache, hierarchy estimated except eligible combinational
frontiers; `acc` is composed from its primitive dependencies):

```
my_main                    estimated 25 ns   (state below via acc -> NEVER
 |                                            synthesized; estimate built
 |                                            from measured parts)
 |- mul_add    [inst 1]    MEASURED  10 ns   (topmost fully-comb func = the
 |    |                                       measurement frontier: one real
 |    |                                       syn run, through-delay by
 |    |                                       construction)
 |    |- MULT              measured   6 ns   (raw HDL leaf, geometry only)
 |    '- ADD               measured   4 ns   (raw HDL leaf, geometry only)
 |- acc                    estimated  5 ns   (stateful atomic span, width
 |                                            composed from primitive delays)
 '- mul_add    [inst 2]    MEASURED  10 ns   (same func, same one syn run)
```

`my_main`'s 25 ns estimate combines measured frontier totals with an
estimated atomic span. Inspectable stateful hierarchy gets no standalone
geometry measurement. Opaque `vhdl()` text starts at zero estimated width;
`RAW_VHDL.py` operators still supply measured primitive delays. On real
designs the frontier measurement is what deflates the wildly-inflated
leaf-sum estimates — wireguard's chacha comb subtree estimates ~1090 ns
but measures ~150 ns.

### Cut subtree

*Where is adding registers even allowed to start?* A **cut subtree** is a
maximal subtree that can accept added latency: the MAIN itself if it is pure
comb, otherwise each region reached through AUTO_PIPELINE-tagged call sites
underneath stateful containers. One plan per MAIN, one or more cut subtrees
per plan.

In the running example `my_main` is itself sliceable comb (the state lives
*inside* `acc`, which the descend rule below refuses to enter), so the whole
main is one cut subtree with root `my_main` — the left shape below. The right
shape is what real stream designs (wireguard) look like: the MAIN is an FSM,
so registers may only be added inside explicitly tagged regions:

```
 MAIN (pure comb)                    MAIN (FSM: Reg/Feedback -> not sliceable)
   = the whole MAIN is                 |
     one cut subtree                   +-- prep_fsm (stateful, no tag)   X no subtree
                                       |
                                       +-- wrapper (stateful)
                                             |
                                             +-- AUTO_PIPELINE(chacha_loop)(...)   <- TAG
                                                   |
                                                   chacha_loop = cut subtree root
```

Instead of discovering boundaries by trial synthesis, the cut subtrees are
computed once from the sliceability rules below.

`AUTO_PIPELINE.ADDED_LATENCY_BLOCKER` supplies the strict rule: the instance
itself must satisfy `CAN_HAVE_ADDED_LATENCY`, and every caller must also be
sliceable until the walk reaches MAIN or a directly AUTO_PIPELINE-tagged call.
That call decouples its caller. This is the **absorbing** context carried by
cut-subtree collection, landscape construction, and coarse slicing.

Traversal into a child is allowed when:

```
call site is AUTO_PIPELINE tagged (or contains a tag deeper)
OR (parent context is absorbing AND child is sliceable)
```

A tag deeper only licenses descending to find that tag. It never licenses a
cut or an output bank in an untagged comb bridge under a stateful caller.
The child's own context is `child.sliceable AND (direct_tag OR absorbing)`.
Sliceability itself (`CAN_HAVE_ADDED_LATENCY`): no fixed-latency/vhdl-text/
clock-crossing/state-regs/memory/blackbox/feedback. An MCP holder has state
registers, so its untagged interior remains combinational for both fixed
MULTI_CYCLE and AUTO_MULTI_CYCLE paths. User fixed-latency
`submodule_latencies_are_self_timed` does not decouple compiler-added latency.

`CHECK_ADDED_LATENCY_CONTEXT` guards lock and typed-placement lowering and raw
leaf slicing. Before any nonzero-clock VHDL is written,
`CHECK_ADDED_LATENCY_CONTEXTS` checks the entire table: leaf slices/exact bit
boundaries and all IO-register flags must have an absorbing context.
Non-leaf slices are bookkeeping. Diagnostics name the blocking caller and
source location, including its multi-cycle launch/capture path when present.

### Landscape, segments, and typed candidates

*Where inside a subtree may cuts land, and what does each stretch of delay
cost?* `BUILD_SLICE_LANDSCAPE` flattens a subtree onto its delay axis into
leaf-most **segments**:

- `sliceable` — `SPLIT_KIND_BITS` raw HDL leaf; cuts anywhere inside produce
  a register ([`AUTO_PIPELINE_DESIGN.md` §2](AUTO_PIPELINE_DESIGN.md#2-how-pipelines-physically-form): the leaf's own generator decides *how*, via an equal-width
  split, not the landscape), **capped** to at most `width - 1` legal units
  (`RAW_VHDL.GET_LEAF_BIT_WIDTH`, the effective operand width passed to the
  generator's `GET_BITS_PER_STAGE_DICT`; binary arithmetic uses its widest
  input rather than counting a widened carry output as another bit) — an
  N-bit leaf can hold at most N-1 interior registers (N
  stages); offering more legal positions than that would let `PLAN_CUTS`
  request cuts `GET_BITS_PER_STAGE_DICT` could only honor with **interior
  zero-bit stages** (bare registers around no logic — a 4-bit op spread over
  15 units would otherwise accept 14 cuts,
  `[0,1,0,0,0,1,0,0,0,1,0,0,0,1,0]` bits per stage). Backstopped by a hard
  error in `GET_BITS_PER_STAGE_DICT` itself if an interior zero-bit stage
  ever slips through anyway (a leading or trailing zero-bit stage is fine —
  an IO-boundary register with no logic on the outer side).
- `sliceable_1ll` — `SPLIT_KIND_1LL` and the initial-planner view of
  `SPLIT_KIND_MUX_BITS`; the operation-output boundary is legal and the
  interior blames like `atomic`. Ordinary planning therefore cannot waste a
  2nd/3rd cut inside one 1LL operation. A genuine `SPLIT_KIND_1LL` span's
  own reason is `1ll_atomic` and stays a hard floor; a `SPLIT_KIND_MUX_BITS`
  span's reason is `mux_packed_bank` and is a *soft* floor (in
  `SOFT_FLOOR_REASONS`) — it is only the unchunked estimate, and a selected
  wide bank is chunked into the genuinely bit-split lowering by default (see
  the `SPLIT_KIND_MUX_BITS` bullet in [`AUTO_PIPELINE_DESIGN.md` §2](AUTO_PIPELINE_DESIGN.md#2-how-pipelines-physically-form)); only the terminal, still-
  unregistered MUX split remains behind the bounded physical-neighbor
  refinement, reached after whole-design timing says the schedule is poor.
- `atomic` — unsliceable span (reason recorded: `state_regs`,
  `feedback_vars`, `vhdl_module_text`, `inside_X_container`, ...). An untagged
  span blocked by a caller is `inside_state_regs_container` (or that caller
  reason) and a hard floor, including gaps traversed toward a deeper tag.
- `locked` — `params_are_fixed` (a mini-sweep result); already pipelined
  internally, forbids new cuts, costs no stage budget.

For the running example the landscape's `segments` list is (fields
abbreviated — each `Segment` also carries `ancestor_funcs`, the set of
func names on its path, used for attribution):

```python
SliceLandscape(root="my_main", total_units=25, units_to_ns=1.0).segments = [
 Segment(inst="mul_add[1]/MULT", kind=SLICEABLE, start= 0, end= 6),
 Segment(inst="mul_add[1]/ADD",  kind=SLICEABLE, start= 6, end=10),
 Segment(inst="acc",             kind=ATOMIC,    start=10, end=15,
         reason="state_regs", hard=False),
 Segment(inst="mul_add[2]/MULT", kind=SLICEABLE, start=15, end=21),
 Segment(inst="mul_add[2]/ADD",  kind=SLICEABLE, start=21, end=25),
]
```

`finalize()` builds deterministic operation-output candidates plus provisional
bit-planning sites, deduplicates boundaries seen through more than one
hierarchy level, and rasterizes the segments into three per-unit arrays. Every
legal unit has either a concrete output candidate or a bit site that can be
materialized after the selected count for that leaf is known. `legal[u]`
answers "may a cut land on unit u?", `weight[u]` is that unit's cost toward
a stage budget (multiplied by the learned `func_delay_scale` during
densification), `blame[u]` points at the atomic segment covering an illegal
unit:

When every active segment has a structured timing sidecar, `weight[u]` uses
the measured combinational component rather than repeating clk-to-Q and setup
for every leaf in a hierarchical path. The root measurement supplies the
normalized combinational frontier total, and one root launch-plus-setup cost
is reserved for each proposed stage: `budget_units_for_period()` subtracts it
from the target period and `PREDICTED_STAGE_NS()` adds it back once. If any
active segment lacks component evidence, the whole landscape falls back to
the legacy full register-to-register weights; partial evidence is never mixed
into an apparently precise stage budget.

```
unit:    0    5    10   15   20   24
         |    |    |    |    |    |
axis:    MMMMMMAAAA sssss MMMMMMAAAA     M/A = mul_add MULT/ADD leaves
                    ^acc (atomic)        s   = acc, state_regs
legal:   1111111111 00000 1111111111
weight:  1111111111 11111 1111111111     (all 1.0 until densified)
blame:   .......... aaaaa ..........     (a -> the acc Segment)
```

`PLAN_CUTS` fills a per-stage budget of `target_period / global_scale`
weighted units — 10 ns here — in **three passes**, none of which has a
tolerance knob:

1. **Fewest cuts that fit.** Walk left to right and cut at the *furthest*
   legal unit whose stage still fits the budget; overshoot only when **no**
   legal unit fits (a genuine atomic run — that stage sets the floor). This
   is the classic exchange-argument greedy and is optimal for the cut
   *count*: starting a stage later can never make the remainder easier.
2. **Tighten for free.** Binary-search the smallest budget `W` that still
   needs only that many cuts, and emit pass 1's plan at `W`. Count is
   monotone non-increasing in `W`, so the predicate is monotone.
3. **Prefer real boundaries.** Among units that fit the tightened budget,
   prefer one carrying an `INSTANCE_OUTPUT` candidate over a provisional
   bit site — guarded by the cut count, so it can never trade registers for
   tidiness.

```
walk:  units 0..9 accumulate 10.0 -> unit 9 is the furthest legal that fits -> CUT@9
       units 10..19 accumulate 10.0 -> unit 19 likewise                     -> CUT@19
       units 20..24 = final stage (4 ns, no cut needed)

cuts = [9, 19]   ->  3 stages of ~10ns / ~10ns / ~4ns
```

Pass 3 is load-bearing, not polish. Pass 1 minimizes the cut *count* but not
the worst stage *at* that count: on the radix-2 divider at a 7.4 ns goal the
furthest fitting position sits ~0.23 ns **past** each iteration boundary — a
legal bit site 2 bits into a 34-bit subtractor — so passes 1–2 alone keep the
same 32 cuts while placing them as ragged mid-operation register banks
instead of on the clean MUX boundary.

A cut is never placed later than the budget allows: unlike a tolerance-based
snap to a preferred boundary, this algorithm cannot accumulate slack across
stages, so it cannot merge an iteration's tail, an inter-iteration MUX, and
the next iteration's head into one oversized stage the way a fixed-fraction
tolerance can at low cut counts.

`PLAN_CUTS` still chooses delay-axis units, preserving the existing budget,
floor, and feedback machinery. `PLAN_PIPELINE_PLACEMENTS` then
chooses an output candidate or provisional bit site at each unit. All selected
sites for one bit-splittable leaf are normally materialized together as
ordinals `1..K` of the exact `K+1` equal-width chunks emitted by `RAW_VHDL`;
typed exact groups retain explicitly requested integer boundaries instead. The
reported physical axes and local fractions are recomputed from those bit
boundaries rather than pretending the raster requests are hardware. Its
deterministic ranking prefers a coherent hierarchy/output boundary, then
shallower hierarchy and larger covered span, then local registered-bit cost
and a bit-internal site. The current bit cost is local rather than graph-wide,
so it is a late tie-break, not a claim to know the complete alignment-register
cost.

A plan is then judged on where its registers **actually land**, not where they
were requested. `MATERIALIZE_BIT_PLACEMENT_REQUESTS` emits equal-width bit
boundaries chosen from how many requests hit a leaf, so a lone request
anywhere in a 34-bit operation becomes a split at bit 17 — the real divider
asked for cuts at 3.9%, 11.8% and 51.3% of its subtractors and got the
midpoint for all three. The stage structure the planner costed then does not
exist, and the extra registers can buy nothing: at a 190 MHz goal that
produced 48 cuts whose realized worst stage was 7.00 ns, identical to the
32-cut boundary-only plan, for 16 more register banks. So
`PLAN_PIPELINE_PLACEMENTS` lowers several candidate plans and keeps the
best, ranked by `_PLAN_RANK`:

- the plan as first planned on the raster;
- **re-planned against the equal-width boundaries its own per-leaf cut counts
  imply** (`_LANDSCAPE_WITH_EQUAL_WIDTH_BIT_SITES`), iterated to a fixed
  point — the per-leaf count is almost always 1 or 2, so it settles at once.
  This is what stops a plan being relocated out from under the budget that
  chose it;
- the two *uniform* split families ("split every wide leaf once", "twice"),
  probed directly. A restriction derived from one plan only explores that
  plan's own family, which otherwise leaves the answer dependent on where the
  first raster plan happened to land — two nearby goals could pick different
  families and the **looser** goal end up with more registers;
- the plan using only real operation boundaries, whose positions cannot move;
- the incumbent re-planned at the worst stage it actually achieved, which
  drops registers that shorten nothing when the caller's budget is
  unreachable (the goal sits below the design's floor).

`_PLAN_RANK` is **meet the budget first, then fewest cuts**, with worst stage
deciding only when nothing meets it. Ranking on worst stage first is a bug
that silently destroys every intermediate pipeline depth: a 47-cut plan at
5.19 ns that comfortably meets a 190 MHz goal loses to a 63-cut plan at
3.85 ns — 33% more registers to beat a target already met — which collapses
the whole 32..64 range onto 64.

A selected delay-axis unit can require several synchronized physical
register banks to cut a parallel or reconvergent frontier.
`_PARALLEL_OUTPUT_FRONTIER` groups raw-operation outputs whose real intervals
strictly overlap and end in that unit. `_PARALLEL_BIT_FRONTIER` groups genuine
bit requests that strictly cross the same point, provided their equal-width
boundaries — assuming each leaf gets exactly one cut, the only count known
at formation time — all move to one common physical unit after
materialization. A coherent ancestor output remains preferable when it covers
the complete frontier with one bank. Every accepted group carries one
deterministic group identity, member list, physical unit, and aggregate
registered-bit cost: it is one logical cut even though lowering writes
several physical banks. Final realization checks and non-deepening cleanup
validate or remove these groups atomically.

The stamped physical unit is only that one-cut estimate, though: a leaf that
goes on to collect a second bit request (its own group's sibling frontier)
moves ALL of that leaf's requests together to a different, but still common,
equal-width boundary once `MATERIALIZE_BIT_PLACEMENT_REQUESTS` sees the real
per-leaf count — the group's *planned* unit is provisional diagnostic
metadata, not an invariant to hold the realized placements to.
`SUMMARIZE_PLACEMENT_GROUPS` therefore verifies every planned member realized
and that all realized members share one physical unit, records the realized
unit and whether it moved from the plan in `placement_trace.json`, and raises
only on a genuine loss (a missing member) or a genuine split (realized
members on different units) — not on a moved-but-coherent frontier.

Bit splitting therefore survives whenever it genuinely pays and is dropped
when it only looked like it would on the raster.

`APPLY_PIPELINE_PLACEMENTS` lowers the selected types directly. After the
pipeline map is rebuilt, `CHECK_PIPELINE_PLACEMENTS_REALIZED` verifies every
selected candidate materialized; a missing placement is a hard compiler error.
The resulting `N` serial register slices delimit `N + 1` combinational stages.

Parallel branches overlap on the axis, and that overlap decides legality: a
candidate is a real stage boundary only if **nothing uncuttable straddles its
position**. Segments are not a serial chain — the divider's `UNARY_OP_NOT`
reads `BIN_OP_MINUS`'s output and feeds `q_out`, so it runs *alongside* the
MUX that feeds `remainder`, not after it. Registering the NOT's output
therefore lands strictly inside the parallel MUX's atomic span: the NOT branch
gets a register while the MUX path crosses the same depth uncut, so no
pipeline stage is created. Left legal that silently inflates the cut count
without deepening the pipeline — the real divider planned 48 cuts and built
32 slices, 16 of them wasted on NOT outputs. `finalize()` therefore drops any
candidate straddled by an `atomic`/`sliceable_1ll` segment, comparing exact
positions (not units) and exempting a blocker's own end boundary, with one
raster unit of slack at the near edge: a candidate's nominal position is its
unit + 0.5 while the boundary it stands for is the segment's exact `.end`, so
an operation output whose true edge is where the next segment *begins* can
round to a hair inside it. Without that slack half the `BIN_OP_MINUS` outputs
would disappear, leaving the planner nothing to use between whole iterations.

`--coarse` (and the hotspot mini-sweep, which is a `--coarse` run in
isolation) uses `GET_BEST_GUESS_IDEAL_SLICES(n)` = n evenly spaced global
fractions with no landscape awareness — a cut at a blind fraction can land
inside an atomic span and be silently lost, exactly the failure class the
sliceability/descend-rule invariants above guard against for the planned
sweep. A landscape-aware, exact-cut-count replacement for `--coarse`
(`SEARCH_EXACT_CUT_COUNT`/`GET_EVEN_SLICES_OVER_LANDSCAPE`) was measured
against real sky130 synthesis on the divider design and consistently placed
cuts worse than the blind fractions it was meant to improve on (~16% lower
fmax at an equal, fixed cut count, holding every other change constant, with
no counter-example found) — not shipped.

`DO_THROUGHPUT_SWEEP` auto-selects `--coarse` for a single MAIN with no target
MHz only if `FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL` holds for it,
the same predicate `ADD_SLICES_DOWN_HIERARCHY_TIMING_PARAMS_AND_WRITE_VHDL_PACKAGES`
sanity-checks. A stateful main (Reg/Feedback, no AUTO_PIPELINE below) cannot take
added latency. It used to be forced into coarse slicing anyway and crash with
`Trying to slice into <main> for no reason`. That hit every single stateful goal-less
MAIN, whether or not it held a `@pipeline_latency` child. Such a design now falls through to
the planned sweep, which skips goal-less mains, has no plan, and characterizes the
design as written with one synthesis run and zero added latency. Explicit `--coarse`
on such a main raises the same "No main functions are elligible for pipelining"
error the multi-main selection already did.

Compatibility/coarse paths still use `CHECK_CUTS_VS_LATENCY` to compare a
fractional cut count against the leaf slices that actually materialized in
the subtree. Its strictness follows the landscape:

- **Zero leaf slices** while cuts were planned: always a hard error — every
  register vanishing is always a hard error.
- **Fully sliceable subtree** (every delay unit legal — pure comb, a
  register can go anywhere): fewer leaf slices than cuts is a hard error —
  nothing in the subtree may absorb a cut, so a shortfall means slicing
  descent itself is broken. *More* slices than cuts is normal even here:
  a cut is a stage-boundary line across the dataflow, and where it crosses
  parallel branches each branch materializes its own leaf register.
- **Subtree with unsliceable spans** (atomic/locked segments): cuts
  legitimately shift/merge around those spans on the way down, so a
  shortfall is expected — a one-line `[sweep] note:` only, no warning.

### Flat functions, fixed placements, and traces

Candidates are collected from combinational operation instances recursively,
not just user helper-function boundaries. A user may write one flat sequence
of operations and still expose the same legal physical locations as an
equivalent hierarchy. Source hierarchy is retained as metadata and a
coherence tie-break; it is not a requirement that the user predict one
clock's worth of logic per helper.

`PYPELINEC_INTERNAL_PLACEMENT_FILE` is an intentionally internal experiment
hook, not a command-line or source interface. Schema version 1 accepts generic
selectors (`candidate_id`, kind, function, ancestor, instance path/regex,
main/subtree, hierarchy depth, coherent-boundary flag, axis bounds, `all`, and
`limit`) plus exact candidate IDs and strictly increasing
`exact_bit_boundaries` groups for a named raw leaf. `replace` emits
only the fixed schedule; `seed` retains fixed positions while the ordinary
planner fills long remaining intervals. Unmatched or ambiguous selectors fail
loudly. This exists for controlled physical-placement A/B tests and must not
become a Divider-name rule or public slice-cap option.

Every planned run writes `<out>/top/placement_trace.json`. Trace schema 6 keeps
concrete output `candidates` separate from nonphysical bit `planning_sites`.
Per-iteration and final selections contain only physical placements; a bit
selection records its emitted width, boundary, split ordinal/count,
bits-per-stage, boundary mode/group, requested raster coordinate, actual
axis/local coordinate, and realization status. The trace also records
per-iteration physical fingerprints and whether the one bounded generic
chunked-MUX refinement was attempted (`same_depth_refinement.chunked_mux_attempted`),
plus instance/function metadata,
estimated registered bits, internal forced mode, boundary-register type, and
local stage assignment. Schema 6 adds `placement_groups`, summarizing each
synchronized frontier's planned and realized members, registered-bit total,
and atomic realization verdict. `planned_axis_unit` is the provisional
one-cut estimate the group was formed with; `realized_axis_unit` is the
actual common physical unit (`None` if the group did not realize to one
unit), and `moved_from_planned` says whether the two differ — a coherent
frontier is free to move as a whole (see above) and is not an error. A
`locked_instances` entry separately records every
coarse mini-sweep lock, including its fixed internal slices, selected input/
output banks, boundary strategy, rebuilt latency, and realization check.
`mini_sweep_boundary_diagnostics` records the alias-only direct edges, the
minimum-cost input/output cover, and any edge ineligible because a no-I/O
pragma applied. Its `excluded_instances` maps in-MAIN instances left combinational
to their blocking caller and reason. The trace, generated VHDL, mapped JSON, and STA report
together are the evidence for a placement claim; requested cut counts alone
are not.

The preserved
[`divider_gate_clean_baseline_critical_paths.json`](../src/tests/pypeline_tests/qor/divider_gate_clean_baseline_critical_paths.json)
records a clean, unmodified-planner baseline for the gate-Divider design
(commit `c81ca31f`, no handoff patch): its winning paths at 66-73 slices all
contain the same pre-loop divide-by-zero compare/select cone, and additional
slices beyond the point where that cone is isolated buy zero fmax. This is
evidence for a missing legal operation boundary and a mapping/fanout effect,
not evidence that the repeated step itself needs more cuts — see
[`DEVICE_MODELS_DESIGN.md`](DEVICE_MODELS_DESIGN.md) for the frozen
compare/select recipe matrix this motivated. Typed-placement results retain
their own modified-tree hashes and are not part of this baseline.

The generic typed planner and the production sky130 recipe meet the Divider
design's QoR target without a Divider-name rule, exact-cut search, public
slice cap, or required stage-sized helper function; see this file's History
section for how the acceptance result was reached and
[`pypeline_TESTS.md`](pypeline_TESTS.md#related) for the durable acceptance
record.

### Floor

*Which stage span might limit this subtree?* The longest run of illegal units
is the predicted minimum stage delay — reported with a blamed instance
**before any synthesis run**.

In the running example, `acc` contributes 5 ns: a 200 MHz estimated ceiling
above the 100 MHz goal. Predictions above the goal are suppressed. A 20 ns
span instead predicts a 50 MHz ceiling below that goal and is reported with
its blamed instance. These estimates are diagnostic hypotheses, not timing
proof. Adjustable MCP spans are excluded: their cycle-normalized module delay
mixes controller timing with a launch/capture budget that the sweep can change.
Their endpoint-qualified timing drives MCP feedback separately.

Floors come in two strengths:

- **hard** — pure comb spans no register can ever land in (raw VHDL text
  leaves, comb trapped *inside* a stateful container between its
  registers), when their widths have measured calibration. Estimated atomic
  spans are soft, including blocked combinational helpers. The early report never declares the goal
  impossible from this model alone. The sweep stops at a hard floor
  (`AT_EVIDENCED_HARD_FLOOR`) only when a result lands in the floor's band
  *and* the measured failing path can run through the blamed span: its
  containing function appears in an endpoint or netlist resource name
  (`FAILING_PATH_REACHES_SPAN`). Otherwise it needs the soft-floor evidence:
  measured delays and a repeated result
  ([why](#hard-floors-need-path-evidence)).
- **soft** (estimated widths, `state_regs`, `feedback_vars`, `fixed_latency`,
  `mux_packed_bank`) — a stateful
  module's span is its estimated through-delay, which mixes paths that
  boundary registers CAN cut with internal ones they can't, so it is a
  rough hint, not a ceiling (wireguard's `append_auth_tag` once carried a
  31.4 ns measured span yet the design met 12.5 ns). The sweep only stops
  at a soft floor *empirically* (achieved fmax stuck there for consecutive
  iterations).

**"At the floor" is a symmetric band, not a one-sided threshold.**
`SWEEP.AT_PREDICTED_FLOOR(curr_mhz, floor, target_mhz)` requires curr_mhz
within `[FLOOR_TOLERANCE*floor, floor/FLOOR_TOLERANCE]` — both a lower bound
*and* an upper bound. A curr_mhz far above the floor means the *prediction*
was wrong, not that a ceiling was reached, so it must not count as "at the
floor" — checking only the lower bound would let a sweep stop and report
`TIMING NOT MET` while sitting 73% above its own predicted floor and
comfortably beating its actual goal.

**A plateau stops the sweep even when the prediction is wrong.** The band
protects results that beat a wrong prediction, but on its own it lets a
sweep that is simply *stuck* above a pessimistic soft floor run to the
iteration cap. Under sky130, `sweep_floor_detect_design.py` at 100 MHz
predicts a ~37 MHz soft floor, then sits at exactly 51.42 MHz while cuts grow
25 → 64 and `global_scale` inflates: 12 iterations, `iteration_limit`.
`SWEEP.AT_PLATEAU` never consults the prediction. It stops with
`stopped_reason = "plateau"` when all of these hold:

- the last `PLATEAU_STREAK` (3) unmet results are flat within noise (max−min
  under 1% of the target, the same rule as `same_mhz_count`);
- the cut count grew from the first of those results to the current one;
- the current plan used measured delays (the soft-floor gate: fallback done,
  no measurable eligible estimates in play, or `prim` mode) and is a fresh plan, not a
  placement refinement. A refinement is a same-depth probe carried over
  from the previous plan. Under PyRTL, stopping on the post-fallback
  refinement's 15.11 MHz would have missed the next denser plan's
  15.82 MHz.

The window may span the measured-delay fallback, because a synthesized fmax
is real whichever model planned it. Structural experiments restart it
(`plan.plateau_window_start`): an AUTO_MULTI_CYCLE count change or a
locked-hotspot boundary strategy. Floor stops are checked first, and the
unpipelinable/locked-hotspot stops fire sooner (one repeat), so the plateau
catches only what nothing more specific explains. When a soft floor below the
goal exists, the warning and the `TIMING NOT MET` reason name it as the
likely limit. In the example, iterations 4–6 (50.60 / 51.42 / 51.42 MHz,
cuts 11 → 43) stop the sweep after 6 syn runs.

**Restoring the best-seen result must re-check whether it actually met
its goal.** When the sweep stops without the final iteration meeting
timing, it restores whichever earlier iteration had the best worst-case
achieved/target ratio (`best_tpl`/`best_score`) and writes that out instead.
`SWEEP.BEST_SNAPSHOT_MET_ALL_GOALS(best_score)` (`best_score >= 1.0`) then
re-derives `met_timing` for that restored snapshot — without it, a build
could restore a snapshot that measured well above its target and still exit
`TIMING NOT MET`, because `met_timing` was last written by a later, worse
iteration (e.g. one a floor-stop landed on afterward) and never re-checked
against the snapshot actually written out.

The best and met snapshots copy the timing-params table with
`AUTO_PIPELINE.COPY_TIMING_PARAMS_LOOKUP`, which copies each instance's
slices and register flags and shares its `Logic`. A region retry resets its
instances from the zero table the same way. `copy.deepcopy` would duplicate a
`Logic` graph per instance, about 30 KB and 14 ms each on the Poly1305 body,
and a later snapshot would copy those duplicates again.

Confirmation stdout prints one verdict per MAIN using its worst reported path.
Extra per-MCP paths contribute to that minimum after cycle normalization; they
are not printed as competing final MAIN frequencies. Their endpoint scope,
requirement and slack remain available in the observation's path evidence.

### Concrete hotspot locks

Before an isolated hotspot sweep, measurable combinational descendants are
characterized in deterministic order. The shared delay-consumer scope, caller
eligibility, stateful-subtree and hierarchy-mode restrictions of `MEASURE_DELAYS`
still apply. Blocked-only helpers and stateful surroundings remain estimated.
Opaque text is omitted from this broad descendant calibration. During a stalled
default sweep, `OPAQUE_PATH_DELAY_REFINEMENTS` can select opaque functions from
the failing path's endpoint/cell names within this plan's geometry consumers.
Only those text modules may replace zero estimates with standalone measurements;
zero-width modules have no landscape segment, so selection walks the plan's
subtrees and tag regions directly. Later fallback measurement reuses
these results. Minimality probes reuse previously measured candidate points;
they establish a bounded search result, not an exhaustive optimum.

A lock stores each descendant's timing parameters relative to the helper root
(`AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE`), including raw-leaf slices, exact
bit boundaries and register flags. Applying it replays that measured interior
directly (`AUTO_PIPELINE.RESTORE_CONCRETE_PIPELINE`). The coarse fractional
cuts are retained for diagnostics only: lowering them again against a
refreshed delay model can silently build a different implementation. A model
mismatch is reported without changing the concrete lock. Input/output boundary
policies remain independent.

Compatible concrete locks carry across re-elaboration. The key is the owning
MAIN, the canonical function, the goal and the measured subtree delay model
(`SUBTREE_MODEL_FINGERPRINT`: each descendant function's delay, estimate flag,
wire types and delay components); descendants are measured with the same rules
before minimizing and again before matching, so both sides of the key see the
same model. A carried lock obeys the mini-sweep's own rules
(`LOCK_BLOCKED_REASON`): only eligible instances in the owning MAIN, never a
subtree root or MAIN, never around an AUTO_PIPELINE region nor on or inside a
constrained one, and never nested in another lock. A region whose caller
cannot absorb latency is also its own cut subtree; region enforcement plans it,
not the subtree planner, so its root follows the region rules. A MAIN at the same goal that has no lock of its own
takes it (`SHARE_LOCK`, unless it replays a preserved implementation); a MAIN at
another goal never inherits it. Only the retained implementation's locks are stored. A MAIN
preserved from a failed confirmation keeps a carried lock only if its
preserved snapshot realizes exactly that interior
(`AUTO_PIPELINE.CONCRETE_PIPELINE_CONTAINS`). Old Logic objects are not
reused.

If both failing endpoints are strictly inside a locked instance of the blamed
hotspot, boundary-only experiments are skipped. The stop describes a search
limitation; it does not prove the target impossible. Reopening an interior
requires evidence from the same implementation in a context that fits the
device.

### Plan

`MainSweepPlan` (one per MAIN with a target MHz) holds the sweep's
per-main state. For the running example, mid-sweep after one failed
iteration that was attributed to `mul_add`, the plan would look like:

```python
MainSweepPlan(
  main_inst        = "my_main",
  target_mhz       = 100.0,
  subtrees         = ["my_main"],            # cut subtree roots
  landscapes       = {"my_main": <SliceLandscape above>},
  cuts             = {"my_main": [9, 19]},   # planned cut units per subtree
  # learned calibration, per-func where attribution allows:
  func_delay_scale = {"mul_add": 1.75},      # densify: mul_add units now
                                             #  cost 1.75x stage budget
  global_scale     = 1.0,                    # budget divisor
  zero_cut_probe   = False,                  # explicit last-cut trim experiment
  locked           = {},                     # inst -> fixed interior slices
                                             #  + independently chosen I/O banks
  met_timing       = False,
  last_failing_total_cuts = 2,               # optional cuts, current lock/boundary policy
  unpipelinable_blame     = None,
  history          = [ {...one dict per iteration...} ],
)
```

The history dumps to `<out_dir>/<top>/sweep_history.json` (`schema_version`
4). Each goal main has its iteration records **and a `final` record for the
design as built**. Read `final` for "what did this build achieve". The
iteration log alone can't answer that: an assumed-met final iteration, a
restored best/met snapshot and a [pin-and-confirm](AUTO_PIPELINE_DESIGN.md#5-latency-pin-and-confirm-loop-pypeline-designs-only) confirmation run are all not "the last
iteration".

```json
{"schema_version": 4, "build_complete": true,
 "mains": {"my_main": {
   "goal_mhz": 100.0,
   "iterations": [
     {"iter": 1, "main": "my_main", "goal_mhz": 100.0, "achieved_mhz": 87.0,
      "met": false, "cuts": 2, "main_latency": 2, "pipeline_stages": 3,
      "predicted_stage_ns": 10.0, "bottleneck": "mul_add",
      "action": "densify(mul_add x1.75)", "run": 1, "index": 0},
     {"iter": 2, "main": "my_main", "goal_mhz": 100.0, "achieved_mhz": null,
      "met": true, "cuts": 4, "pipeline_stages": 5,
      "action": "met(no failing path reported)", "run": 1, "index": 1}],
   "final": {"met": true, "achieved_mhz": null, "mhz_is_lower_bound": true,
     "lower_bound_mhz": 100.0, "met_basis": "no_failing_path_reported",
     "source": "planned_sweep", "run": 1, "iter": 2, "iteration_index": 1,
     "failure_reason": null, "auto_pipelined": true, "slices_built": 4,
     "pipeline_stages": 5, "stopped_reason": null, "cuts": 4,
     "locked_instances": 0}}}}
```

- **Iterations.** Records accumulate across every deciding run in the build:
  - planned sweeps, including a [pin-and-confirm](AUTO_PIPELINE_DESIGN.md#5-latency-pin-and-confirm-loop-pypeline-designs-only) fallback sweep
  - confirmation runs (`action: "confirm"`)

  Each record is tagged with its `run` number and its `index` in the list.
  Planless goal mains get `action: "as_written"` records.
- **A main no path report named.** When every report passed but none named
  this main (the report for its clock group showed another main's worst
  path), its record has `achieved_mhz: null`. Before schema 2 no record was
  written at all, so such a sweep's history ended one iteration early.
- **`final.source`** is `planned_sweep`, `confirmation_run`, `as_written`,
  `coarse_sweep` or `no_sweep`. `run`, `iter` and `iteration_index` name the
  record whose table was kept: a restored snapshot names its own iteration.
  `standalone_mhz` is null by default; explicit full-hierarchy diagnostics can
  populate it with an informational standalone as-written check.
- **`final.met`** is false for a measured failed MAIN. A MAIN without retained
  snapshot evidence is `null` (`unknown_in_retained_snapshot`), even if an earlier
  implementation passed or failed. Historical maxima never supply final MHz.
  The build fails if any goal fails; an unknown MAIN is not independently blamed.
  An Open Tools `--pins` build can also fail after this: the record describes the runs
  without the board's pins, not the final one (`FINAL_RUN_MEETS_TIMING`).
  `--no_sweep` and goal-less MAINs also have no verified verdict. A MAIN that
  met its goal only in an over-capacity retained netlist is `met: false`
  (`met_basis: "device_over_capacity"`), and the build fails.
- **`fit_status`** (top level) is the retained observation's utilization
  status: `within_reported_limits`, `over_capacity`, or `unknown` when no
  observation matches the final implementation. A newer log of a different
  implementation never supplies it.
- **`mhz_is_lower_bound`.** A met main with no measured MHz has
  `achieved_mhz: null` and `mhz_is_lower_bound: true`: the goal is a lower
  bound on its fmax, never the fmax itself.
- **Depth fields** (`auto_pipelined`, `slices_built`, `pipeline_stages`) are
  read off the final table through the same `MAIN_PIPELINE_DEPTH` as the
  printed `Pipeline depth summary`.
- **When it's written.** Each deciding run writes the file provisionally
  (`build_complete: false`), so a build that dies later still leaves data.
  `WRITE_SWEEP_RESULTS` rewrites it at *Writing Results* (`build_complete: true`)
  before the driver's TIMING NOT MET exit, so failing builds get it too. The
  final files and `latency_profile.json` follow it there. After several whole-design
  syntheses, `PRINT_KEPT_TIMING_REPORT` prints its `selected_timing_reports`: the
  report of the retained observation. A `--comb`
  characterization can also retain an observation without a verified goal verdict.

Schema 3 retains the schema-2 final field names. `observations` records each
actual backend call, its implementation/constraint signature, input signature,
cache origin, endpoints/coverage, utilization, and latency changes. AUTO_PIPELINE
depths are keyed `AUTO_PIPELINE:<owning MAIN>:<canonical key>`, which survives
re-elaboration; `auto_pipeline_instances` keeps each key's physical instance
paths, which latency-sized wrappers rename between passes. A previous value
that is missing therefore means the region did not exist, not that a renamed one was 0.
`retained_observation` identifies the final restored implementation, including
its MCP counts; it need not be the last synthesis. Decision records separately
identify `reused_observation` when feedback changed no realized implementation.
`build_complete: false` remains provisional, particularly when `.latency`
changes cause the next pass to build different hardware.

Schema 4 adds `latency_passes`, present when some pin-and-confirm pass's elaboration
read a bottom-up value. It has one record per such pass:
`{"pass": N, "outcome": "...", "reads": [...]}`. Each read entry holds:
- `kind`: `AUTO_PIPELINE` or `AUTO_MULTI_CYCLE`;
- `key`: the canonical key;
- `read`: the values `.latency` returned;
- `built`: what the build realized, or null if not built;
- `matches`;
- `read_at`: each `"file:line"` that read the value. A read inside a library factory
  appends `" (via design_file:line)"`. A read inside a hardware body names that body's
  file and line.

It is the machine-readable form of the table each pass prints. See
[AUTO_PIPELINE_DESIGN.md](AUTO_PIPELINE_DESIGN.md#5-latency-pin-and-confirm-loop-pypeline-designs-only).

Sweep cost records distinguish backend observations, new Vivado launches, cache reads,
and distinct implementations. Per-MAIN FF estimates expose estimated register growth
after iterations with no reported failure in that MAIN, within one elaboration pass.
These are compiler estimates, not measured mapped FF counts; latency-driven shape
changes across passes are recorded separately.


## 3. The refinement loop

Only MAINs implicated by failing timing evidence are nudged or densified.
Every other MAIN replays its previous concrete placement. An explicit trim
probe may reduce a previously passing MAIN. With optional multi-path reports,
independent MAINs and MCP groups receive feedback together; each MAIN's worst
pipelinable path is acted on first. Failing evidence is processed before
passing evidence: after a failing multi-cycle or pipelined path in one
observation, a later passing path never marks that MAIN met or replaces a
planless MAIN's verdict. Missing paths alone never prove a pass on
a failing clock. A passing base worst-path report supplies the clock's goal
lower bound to unnamed MAINs.

**A path a MAIN only crosses never re-pipelines it.** A path implicates every
MAIN with a cell on it. A valid/ready handshake between two registers of one
MAIN, though, can run through other MAINs' stream wrappers and FSMs, which
auto-pipelining cannot register. `PATH_MAIN_ROLES` therefore reads Vivado's
hierarchical names (`SYN.PATH_CELLS_BY_MAIN`): each name goes to its MAIN by
entity prefix, then to its deepest instance through a trie of VHDL instance
labels. Each implicated MAIN gets one of three roles:
- **endpoint**: it owns the start or end register.
- **through with reach**: some of its cells sit in an instance that can hold
  added latency (`AUTO_PIPELINE.ADDED_LATENCY_BLOCKER` is None).
- **crossing**: through, no such cell, and another MAIN with a goal owns an
  endpoint.

A crossing MAIN does not take the path as feedback:
- it does not count as that MAIN's driver path;
- it is kept on that MAIN's iteration record as `crossing_paths`, and a NOTE
  says once why;
- the endpoint owner reports the failure, its WARNING and failure reason
  naming the crossed MAINs and what blocks them.

The plan instead acts on its own worst path, which Vivado's per-MAIN
endpoint reports always supply. The pass-2 confirmation uses the same rule
(`PATH_OWNING_MAINS`): a crossed MAIN keeps its implementation. When only
MAINs with nothing cuttable failed, the confirmation does not fall back to a
sweep that could not change them.

Two cases keep the old behavior, so a failure is never dropped:
- names without hierarchy (PyRTL, sky130 instance names) give no roles at
  all. An unattributed sky130 path applies conservatively to every MAIN, just
  as a report without register names does. Flattened `$auto`/`$abc` names do
  not establish that only a built-in FIFO limits timing;
- a name continuing into hierarchy the trie does not know counts as
  reachable.

Seen for real in the shared WireGuard build at 70 MHz: a testbench
byte-source path (65.4 MHz) crossed the shared ChaCha wrapper and both
dataflows' FSMs.
- It drove ChaCha's growth (44→56 cuts) while ChaCha's own paths already met
  at 50.
- It stopped both dataflows as "unpipelinable", although their own paths met.

Before synthesis, the realized implementation signature
(`IMPLEMENTATION_SIGNATURE`: each MAIN's entity hash, its target clock and the
MCP counts) is compared against observations already made in this pass. If
unchanged, the existing report is fed to the next decision-ladder step, without
another backend call. More than eight successive unchanged decisions stop
honestly with `no_realized_change`.
A provisional MCP confirm-down trial is a backend run and counts against the
synthesis budget; a trial whose signature was already observed is reused.
A MAIN whose feedback just produced a new model-independent candidate (a fresh
concrete lock, a boundary policy or a same-depth refinement) is not counted as
stagnant until that candidate has been synthesized, so the broad measured
fallback does not run ahead of it. Densify and global-scale feedback, which rely
on the delay model, still trigger the fallback.
Planning attempts and synthesis observations are therefore different counts.

```
                 +--------------------------------------------+
                 | plan cuts per subtree (landscape + budget)  |
                 | apply locks, slice, write VHDL               |
                 +--------------------+-----------------------+
                                      |
                        one full-design synthesis run
                                      |
                     per clock group timing report
                                      |
        met? -- yes --> minimality proven and --pipeline_min_effort spent?
          |               not proven: retry with fewer cuts (trim) - bisect
          |                    between the last known FAILING cut count and
          |                    the met count (or probe ~12% below a count
          |                    that never had a failing data point). NOTE:
          |                    reported slack is NOT the signal - tools stop
          |                    optimizing at slack ~0, so met designs report
          |                    near-zero slack no matter how over-registered.
          |                    If the retry fails timing, first test any
          |                    new concrete lock/refinement or MCP repair;
          |                    otherwise restore the fewest-stage met result.
          |                    Measure the smaller implementation even when
          |                    the passing result has little timing margin:
          |                    cut-count ratios do not bound its frequency.
          |                    Stages can have unequal delays, and the worst
          |                    path can be in an unchanged subtree. The effort
          |                    budget bounds probe cost; zero accepts the first
          |                    passing result without probing.
          |               otherwise: done (Met timing...)
          |
          no
          |
   unused chunked-MUX physical neighbor available?
          |           (wide selected output banks are already chunked by
          |           default when the plan is built -- see
          |           CHUNK_SELECTED_MUX_OUTPUT_BANKS above the top of this
          |           diagram; this step only adds the still-unregistered
          |           terminal MUX and any narrower selected bank the
          |           default pass skipped)
          |-- yes --> try it once before any denser schedule
          |-- no/failed --> continue with ordinary feedback below
          |
   at estimated hard limit? / soft limit + stagnant? --> stop, keep best (timing failure)
          |
   fmax flat 3x (1% of target) while cuts grew, delays measured?
          |-- yes --> stop(plateau), warn (blame soft floor if any), keep best
          |
   attribute critical path to a function (approximate; only this MAIN's
   names -- a path it only crosses never gets here, see above)
          |
   hotspot found:   func_delay_scale[hotspot] *= target/achieved  -> replan
                    (inside a constrained region: grow the region's count)
   same hotspot 2x: isolated mini-sweep, lock eligible instances in this MAIN
                    (the isolated probe measures that helper itself; also
                    inside an uncapped start_latency= region, never inside a
                    latency= / max_latency= one)
   hotspot locked:  both endpoints strictly inside the lock -> stop honestly;
                    otherwise try bounded boundary policies
   hotspot cannot be auto-pipelined (no eligible in-MAIN instance, state regs,
   or nothing matched and every cell of the path here is in such logic):
                    rescale once (boundary registers may cut its IO paths),
                    then if fmax stagnates stop and tell the user PLAINLY:
                    "critical path is in function F, which cannot be
                    auto-pipelined (reason) - restructure F or lower the goal"
   no attribution:  global_scale *= target/achieved               -> replan
                    (a replan whose x1.1 nudges cannot change the cut count
                    -- saturated landscape -- drops those nudges again)
          |
   fmax stagnant (within 1% of target, twice) or out of ideas,
   estimates in play -> MEASURE_DELAYS eligible combinational functions (once), keep going
          |
   iteration cap (12) -> stop with warning, keep best result
```

Trimming can test removing the last optional cut, including around an already
pipelined helper. `zero_cut_probe` requests no optional placements: its
budget is infinite, fixed placement units remain, and fixed latency regions
keep their required counts. A failing cut count is comparable only under the
same helper lock and boundary policy. Installing a concrete lock or selecting
its boundary banks clears that bound before the next measured implementation.
The bound and trim count both exclude fixed latency region cuts. A failed
zero-cut probe restores the actual previously passing implementation.
The probe leaves `global_scale` unchanged and clears with `trim_pending` on
feedback, so a concurrent MCP count repair can replan with positive density.
A new concrete helper lock or boundary refinement discovered during a failed
trim also gets tested before restoration; the passing snapshot remains available
if that candidate fails. Discovering a lock alone is not evidence it was built.

**Escalation ladder for a stuck hotspot** — ordered to prefer a measured,
compact repeated-helper solution before global densification skips past it:

1. before synthesizing the denser plan, try one fingerprint-deduplicated
   chunked-MUX neighbor when the current schedule contains such
   operation-output boundaries; if it fails, retain the feedback calculated
   for the ordinary next step;
2. densify cuts in the attributed func (`func_delay_scale`) — replan;
3. still attributed to the same helper on the next full-design result →
   isolated **mini-sweep**: measure
   relevant estimated descendants and the hotspot, within the existing fully
   combinational measurement frontier (the coarse initial
   guess divides delay by target period — an inflated estimate would
   over-pipeline the lock from the start; a hotspot with state below keeps
   its estimate, the loop self-corrects), coarse-sweep upward from that
   guess, then **bisect downward** (`MINISWEEP_TRIM_PROBES` single-latency
   runs) between the last failing and first passing latency before locking
   — the lock retains the best tested passing latency, with bounded rather
   than exhaustive minimality evidence. Previously measured probe points are reused. A zero-cut isolated pass is deliberately not locked: adding
   IO registers alone would add latency without splitting the hot path.
   `MINISWEEP_LOCK_TARGETS` scopes probing, conflicts, and locks to eligible
   instances in the blamed MAIN. `SHARE_LOCK` then applies the lock to every
   eligible instance in the plan's `peers`, the MAINs at the same clock goal:
   an interior that meets the goal in one instance meets it in all, and a
   region group's members must realize one `.latency`. A peer selects its own
   boundary banks, replans, and takes no decision of its own for that hotspot
   in the same iteration (`decided_by_peer`, logged as `minisweep(f) from
   <MAIN>`). A carried or remembered lock fills a peer that has none. A MAIN at
   another goal keeps its own locks. Ineligible instances stay combinational
   and are named in the log and trace. No eligible
   in-MAIN instance makes the hotspot unpipelinable. A hotspot in an uncapped
   region, inside it or its root, takes this step too (`REGION_LOCK_BLOCKER`):
   a `start_latency=` hint is only a starting count, so the region must search
   like an untagged call site. A locked root holds the whole region, which
   `AUTO_PIPELINE._ENFORCE_ONE_AUTO_PIPELINE_REGION` then realizes from the lock. A region group is one key at one
   goal (`AUTO.AUTO_PIPELINE_BINDING`), so its other members are always in this MAIN
   or a peer. Its region-wide growth only
   spreads cuts over the delay model's layout, which can be far from the real
   paths (see History: *start_latency regions and mini-sweeps*). After the
   lock, `RESET_REGION_CALIBRATION_AFTER_LOCK` plans the rest of the region
   from the clock period.
4. fmax stuck while cuts grow and the targeted probe did not help → **measure**
   the remaining estimated delays for real and replan with true geometry.

A same-fmax comparison uses a *relative* tolerance (1% of target):
62.92 → 62.99 MHz is the same result, not progress.

**Judging a change to this loop is stated per latency, not per MHz target:**
a deeper pipeline at a given goal is an acceptable outcome; a slower
pipeline at a given stage count is not. Comparing two planner behaviors (or
two commits) means holding stage count fixed and comparing fmax, or holding
the MHz goal fixed and asking whether the reachable depth changed — never
comparing MHz-goal outcomes reached at two different stage counts as if
they were the same axis.

The loop resets to zero clocks, slices, synthesizes, and adjusts;
adjustment follows the escalation ladder above. The per-module coarse sweep
is also used in two other places: the `--coarse` CLI path, and as the
**mini-sweep** run on an attributed hotspot (streamsoc: fft attributed 3x →
`Isolated coarse sweep of hotspot: fft_2pt_pipeline_no_handshake` → met
129 MHz in isolation with 2 cuts → locked interior plus a parent-dataflow
boundary policy).

**Attribution is approximate by design.** Post-synthesis names below the
top-level MAIN are mangled differently by every tool, and keep/dont_touch
attributes bloat designs — so exact hierarchical matching is never
attempted. Instead:

1. MAINs resolve via entity-name prefixes (
   `GET_MAIN_INSTS_FROM_PATH_REPORT` — MAIN entities survive unmangled).
   A plan then sees only its own MAIN's names (`SCOPED_PATH_REPORT`):
   endpoints and cells of other MAINs are dropped. A shared helper has one
   function name in every MAIN, so an unscoped substring match can blame a
   plan for another MAIN's instance. Seen for real: the encrypt dataflow was
   blamed on `prep_auth_data_fsm` from a cell in the *decrypt* instance;
2. function-name *fragments* from the subtree's landscape (`SWEEP.
   RANK_PATH_FUNC_CANDIDATES`) are substring-matched against the report's
   register/netlist names (generated `REG_STAGEn_<wire>` FF names survive
   synthesis well) and ranked **by depth, not by name length**: a candidate
   whose name is a substring of *every available* endpoint name is a true
   common ancestor of the two registers (both endpoint names share their
   textual prefix down to their lowest common ancestor), so the deepest
   (rightmost) such match wins, longer name breaking ties — this finds the
   LCA without ever needing exact hierarchical matching. When no name
   matches an endpoint, an AUTO_PIPELINE region root is looked for by its
   instance's exact label path (`SYN.INSTANCE_LABEL_POSITION`, Vivado `/` and
   sky130 STA's flattened `.\` levels), with the same two tiers. The tagged
   call is labeled with the wrapped function's bare name, and an imported
   function's name is module-prefixed (`square` vs `imported_math_square`),
   so a root's name can be in no register name at all
   (`imported_auto_pipeline_attribution_test`). It comes after name matches
   so that a deeper function found by name still wins. A path inside an
   imported helper still goes to its region root
   ([#389](https://github.com/JulianKemmerer/PipelineC/issues/389)). Only when no
   candidate matches any endpoint name at all does it fall back to summing
   matched-substring length across every endpoint/resource string (the
   original scoring, kept as a last resort for tools that report resources
   but no usable register endpoint names). The subtree root and the main's
   own names are **excluded** — the flattened netlist prefixes every
   register with the top entity name, so the root would match everything
   and always win, a meaningless attribution;

   *Why length alone is wrong:* every ancestor func's name is itself a
   substring of a descendant register's fully-qualified name (each
   hierarchy level just prepends its own instance name), so a pure
   matched-length score carries no depth signal — it always favors
   whichever candidate name is longest. On wireguard-fpga's decrypt path a
   58-character auto-generated interface-func wrapper name
   (`if8040c842_decrypt_dataflow_core_..._inst18`) scores 14112 under
   length-alone and would beat the 29-character `chacha20_chacha20_
   block_step` at 7056, even though the actual timing report shows the
   critical path running entirely between two registers *inside* the
   latter, many levels deeper than the wrapper — depth-ranked matching
   attributes this correctly. `SWEEP.RESOLVE_PIPELINABLE_HOTSPOT`
   additionally guards a related case: the correctly-attributed deepest
   common ancestor can itself be unsliceable (state/feedback at its own
   level, e.g. a `feedback_vars` submodule threaded through an
   interface-func wrapper) while wrapping other, unrelated sliceable logic
   — before declaring the path unpipelinable it scans the remaining ranked
   candidates for the deepest one that auto-pipelining *can* help, so one
   stuck ancestor never masks a densifiable one on the same path;
3. entity-local `REG_STAGEn` stage numbers are logged only — stage indices
   are local to the entity the FF lives in, never global. Messages state what
   the attribution rests on (`ATTRIBUTION_BASIS`, recorded as
   `bottleneck_basis`):
   - the path "runs inside" a function whose name, or region root label
     path, is in both endpoints;
   - it "starts or ends in" one found in one endpoint;
   - it "passes through logic of" one matched only by netlist cell names.

   A cell-name match is a guess and is never printed as proof that the
   path is inside that function;
4. low confidence → no attribution → global rescale. PYRTL (the no-PART
   software timing model) reports a single fmax with no names at all and
   always takes this path — still floor-bounded and convergent.
5. mains never implicated in any *failing* report count as met once every
   reported path meets its goal (per clock group reports only show the
   group-worst path, which can live in a different main — same semantics as
   the coarse sweep).

Every iteration logs one line per main — a real one from WireGuard showing
targeted densification of the correctly-attributed interior hotspot:

```
[sweep] iter=1 main=chacha20_pipeline_shared_chacha20_pipeline_shared goal=80.00MHz
        got=47.91MHz (20.87ns) cuts=12 main_latency=0 pipeline_stages=13
        predicted_stage=12.25ns bottleneck=chacha20_chacha20_block_step
        action=densify(chacha20_chacha20_block_step x1.75)
```

Meeting timing in very few iterations is not automatically a good sign: a
cut budget computed against a badly-inflated estimated delay axis can "meet
timing in one iteration" by drowning the design in far more registers than
necessary. Meeting timing fast by over-pipelining is the failure mode that
makes people distrust HLS tools; a few more iterations converging from below
is always the better trade.

One from streamsoc (compare: a per-module coarse re-slice of the whole
design would cost far more synthesis runs to reach the same result):

```
[sweep] iter=1 main=fft_2pt_pipeline_no_handshake goal=110.00MHz got=98.86MHz
        (10.11ns) cuts=3 main_latency=4 pipeline_stages=5 predicted_stage=9.10ns
        bottleneck=fft_2pt_pipeline_no_handshake action=densify(fft_... x1.17)
```

**Unmet timing fails the build.** The best pipeline found is still written
out — those results are useful for debugging — but then the build prints an
unmissable per-main error block and exits non-zero; simulation and
bitstream generation are skipped. "Best" is decided by `SNAPSHOT_BETTER`, in
this order:
1. the largest worst-case achieved/target ratio across the whole design,
   where ratios within `SNAPSHOT_TIE_TOLERANCE` (1% of target, the
   `same_mhz_count` rule) are the same result;
2. then every plan's own paths met;
3. then the highest own-path ratio;
4. then fewer pipeline stages.

Meeting every goal is never a tie with missing one. Seen for real: every
WireGuard 70 MHz iteration failed on one testbench path at 65.407 vs
65.389 MHz.
- The old rule (ratio alone) restored the iteration whose ChaCha own path
  still failed. Its deeper Poly1305 body sized 7 multiplier lanes, 960 DSPs
  on a 740-DSP part.
- The tie rule keeps the iteration with every own path met and 5 lanes.

```
================== TIMING NOT MET ================================
ERROR: TIMING NOT MET: encrypt_dataflow achieved 73.01 MHz vs 80.00 MHz
       goal (unpipelinable_hotspot: poly1305_mac_instance, feedback_vars)
Results were written for debugging; skipping simulation/bitstream.
```

Silently continuing past unmet timing — writing results, running sim,
exiting 0 — would let a real timing failure go unnoticed, since simulation
only checks logical correctness, not fmax.

**Pipeline depth summary.** Right after the *Writing Results* banner, one
block reports how deeply each main ended up pipelined (total slices and stages,
see [`AUTO_PIPELINE_DESIGN.md` §2](AUTO_PIPELINE_DESIGN.md#2-how-pipelines-physically-form)), broken down by decoupled region — computed on the final emitted
table so it includes any depth the [pin-and-confirm](AUTO_PIPELINE_DESIGN.md#5-latency-pin-and-confirm-loop-pypeline-designs-only) re-elaboration added:

```
[sweep] Pipeline depth summary:
[sweep]   chacha20_pipeline_shared: 19 slice(s) total (20 pipeline stages)
[sweep]     chacha20_block_step: 1 internal slice x 10 + 9 shared output
[sweep]       boundaries = 19 slices
[sweep]     (decoupled regions above sum to the end-to-end pipeline depth
             when in series, as in a stream pipeline)
[sweep]   some_planless_main: not auto-pipelined (nothing sliceable; meets its
             goal as written if at all)
```

**When auto-pipelining cannot help at all**, the tool also says so
explicitly during the sweep:

- a MAIN with a timing goal but nothing cuttable (no sliceable logic, no
  AUTO_PIPELINE regions) is noted at planning time (a plain message, not a
  warning — this is a normal design shape): *"contains nothing auto-pipelining
  can help - the goal is met only if the design meets timing as written
  (checked below)"*. Its verdict comes from the required in-context full-design
  report, without a redundant standalone job. AUTO_MCP holders can still need
  targeted endpoint evidence for automatic count selection; that report does
  not assign a geometry delay. Explicit `--full_hier_syn` retains informational
  standalone diagnostics. If in-context timing fails, the message names the
  path endpoints and feeds the `TIMING NOT MET` failure exit above;
- a failing path attributed to an unpipelinable func stops the sweep with
  the culprit named and the reason (`unpipelinable_hotspot`);
- a failing path that is a reset's fanout stops each MAIN on it at once
  (`reset_distribution: reset <name> from <source>, to the registers it
  resets in <MAIN>`), with a WARNING printed once per path: pipeline
  registers cannot be added to a reset, since every register it resets sees
  it in the same cycle. The exception is a plan with an earlier iteration
  that achieved more (`RESET_PATH_STOPS_PLAN`): the fanout then grew with the
  registers added since, the earlier iteration shows the reset is not the
  MAIN's limit, and the path keeps the normal feedback (a region mini-sweep,
  say, can then find a better placement). `RESET_DISTRIBUTION_PATH` decides it from the path's
  ends: the end is in a MAIN with that reset (`ParserState.main_resets`),
  the start is the reset's pin (outside every MAIN, by its port or input
  buffer name, or the `start_port_name` a tool reports for a path with no
  start register) or is in the one MAIN driving the reset `Wire`. A source MAIN
  whose other global wires reach the reset MAIN, directly or through other
  MAINs (each taken as passing every wire it reads to every wire it writes in
  the same cycle; a MAIN that reads back a field of a wire it also drives reads that
  wire, so data it takes from another MAIN's field of it counts), could be carrying that
  data instead, so such a path keeps
  the normal feedback. The MAIN's iteration record carries the description
  as `reset_distribution`;
- a failing path between registers of a MAIN with nothing cuttable that only
  crosses other MAINs' unregisterable logic (`crossing`, above) fails under
  its owner. The reason is `nothing_auto_pipelinable: path crosses <MAIN>
  (<blocking func>: <why>), ...`. The crossed MAINs' own verdicts come from
  their own paths and carry the path in `crossing_paths`;
- a flat fmax while cuts keep growing stops with `plateau`, naming the soft
  floor (if any) as the likely limit, even when that floor's prediction is
  far off;
- generic stops (`iteration_limit`, `no_legal_adjustment`) repeat the last
  unpipelinable culprit if one was seen;
- the presynth wave still prints `Design likely limited to ~X MHz due to
  function: F` when a measured unpipelinable module is slower than a main's
  goal (soft number — its standalone critical path includes IO paths that
  boundary registers may cut in context).

## 4. Feature-specific feedback in the loop

The loop above is shared. Four features add their own steps, each owned by the
feature's module:

- **Constrained AUTO_PIPELINE regions.** Every iteration, right after
  `APPLY_LOCKS`, `AUTO_PIPELINE.ENFORCE_AUTO_PIPELINE_REGIONS` plans and locks each
  constrained call site to its register count; `AUTO_PIPELINE.REGION_FOR_HOTSPOT` /
  `AUTO_PIPELINE_REGION_FEEDBACK` turn a hotspot inside a region into a region
  count change, and `STOP_AT_AUTO_PIPELINE_LATENCY_LIMIT` stops at a cap. A
  repeated helper inside an uncapped `start_latency=` region gets the
  mini-sweep on its second consecutive attribution, as an untagged call site
  would (`TRY_HOTSPOT_MINISWEEP`).
  FSM-owned constrained regions restore their recorded concrete placement on
  every enforcement pass. Hotspot feedback leaves their count and boundaries
  fixed; only AUTO_FSM rescheduling chooses a different implementation.
  `PLAN_TOTAL_CUTS` / `PLAN_TRIMMABLE_CUTS` / `PLAN_FINGERPRINT_PLACEMENTS` (here)
  count region cuts along with the main's own.
- **AUTO_MULTI_CYCLE counts.** A failing path matched to an AUTO_MULTI_CYCLE group
  raises that group's count before any pipelining feedback for the main. An MCP
  path's only timing lever is its count; its untagged interior stays combinational.
  The Vivado backend rejects identifiable exception-coverage failures before
  returning timing to the sweep: a wrong requirement on named MCP endpoints or
  a DSP startpoint mapped into an untagged combinational MCP interior is an
  error, not evidence for changing a separate AUTO_PIPELINE body. Control paths
  and explicitly pipelined descendants are excluded from that diagnostic.
  See [MCP feedback](AUTO_MULTI_CYCLE_DESIGN.md#3-sweep-feedback).
- **The `.latency` pin-and-confirm loop.** After pass 1,
  `AUTO_PIPELINE.DO_AUTO_PIPELINE_LATENCY_PASSES` re-elaborates with the harvested
  latencies and calls `DO_SEEDED_CONFIRM_OR_SWEEP`: one confirmation synthesis of
  the seeded table, falling back to a full planned sweep only if it fails.
  `RECORD_CONFIRMATION_RESULTS` records it in `sweep_history.json`.
- **Global instance and FIFO MAINs.** Each Pypeline global instance and global FIFO
  is a compiler-made MAIN, `<key>_INST` or `<key>_FIFO`, and an async global FIFO two,
  `<key>_FIFO_wr` and `<key>_FIFO_rd`
  ([PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md#global-instances-instf-fifot));
  `GLOBAL_INST_MAINS` maps each MAIN name in `decl.main_names` to its declaration. It takes no added
  latency (`"global instance"` / `"global FIFO"` in `func_no_added_latency`), so
  the MAIN itself is planless; an AUTO_PIPELINE call inside an instance
  (`Inst[AUTO_PIPELINE(f)]`) is a region that still gets stages.
  `GET_MAIN_INSTS_FOR_PATH_REPORT` gives an instance MAIN the paths shown to be
  inside it alone: first, before any other attribution, a path whose start and end
  registers are both named under its instance goes to it alone
  (`SYN.PATH_ENDS_IN_MAIN`, which also reads sky130 STA's flattened
  `$flatten\rx_fifo_0clk_<hash>.\...` names). Every other path leaves out the
  instance MAINs in which nothing can take added latency
  (`GLOBAL_INST_MAIN_CAN_TAKE_LATENCY` is false: no instance under the MAIN clears
  `AUTO_PIPELINE.ADDED_LATENCY_BLOCKER`), such as every FIFO and every stateful
  module: a path with one end in one stays with the user MAIN at its other end, and
  the "all MAINs" fallbacks (no register names, sky130 cells with no hierarchy)
  leave them out too. An instance MAIN with an AUTO_PIPELINE region stays on such
  paths like any MAIN, so its region gets the feedback, scoped by
  `PATH_MAIN_ROLES`. So a path inside an instance is reported once.
- **Async global FIFOs.** An async FIFO's hardware is the `clk_cross` instance labeled
  `<key>_FIFO` in the top level (`decl.crossing`), not one of its MAINs.
  `GET_MAIN_INSTS_FOR_PATH_REPORT` checks it before the instance MAINs: a path with both
  ends inside it (`SYN.PATH_ENDS_IN_INSTANCE`) goes to `ASYNC_FIFO_SIDES_FOR_PATH`, the
  side MAIN whose clock is the path's group, or both sides without a path group. After
  the other attribution, a path that no MAIN claimed but that has one end inside the
  instance (`SYN.NAME_IN_INSTANCE`) goes there too: nextpnr can name the other end by a
  top-level net such as `global_to_module[101]`. The side MAINs are fixed (nothing in
  them takes latency), so the path fails as `global FIFO rx [top.py:14]` and is never
  dismissed by `SYN.GET_MAIN_INSTS_FROM_PATH_REPORT`'s "likely only limited by built in
  FIFO implementations" fallback, which stays for C crossings.
  `MAIN_DISPLAY_NAME` names an instance MAIN by its declaration,
  `global instance alu0 [top.py:5]` or `global FIFO rx [top.py:14]`, in the
  planless warning and in `PRINT_TIMING_FAILURES`, whose `TIMING NOT MET` line fails
  the build. After a `--pins` build's final run, a late clock whose path belongs to no
  MAIN fails under its own name. The user MAIN of a path out of an instance is often a handshake user
  (`"global FIFO handshake"`, `"global instance handshake"`), which is planless too.

Timing-path advice is a diagnostic callback, not another sweep feedback
rule. `SYN.SET_TIMING_PATH_ANALYZER` is connected by the build driver to
`ANALYZE_TIMING_EVIDENCE`, keeping `SYN.py` independent of `SWEEP.py`.
The callback consumes each ordered raw path alongside its own evidence row
and uses `SYN.TIMING_CLOCK_TARGET` for the goal. It reuses graphs and
landscapes by root and intervals by both endpoints within a report. Advice is
computed once for the paths that share their endpoint instances, goal and
`TIMING_ADVICE_INPUTS` (typically the bits of one bus), and the advice code
reads no other part of a path's evidence: a new input it needs goes into that
function. The
sweep's `AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT` pin checks also protect a
tagged path currently seeded at one cycle. The analyzer skips isolated
measurements, multi-cycle checks and ambiguous endpoint pairs. For an
unambiguous failing same-clock setup path, the analysis traces attributed
endpoints through a read-only graph built recursively from the Logic
hierarchy's `wire_driven_by` connections. It retains each connected child
input port and its driver, while conservatively treating every connected input
of a combinational child as a possible cause of each output. State, feedback,
memory, fixed-latency, clock-crossing and opaque-HDL children are barriers.
`AUTO_PIPELINE.HAS_PHYSICAL_REGISTERS` checks ordinary and tagged children
for compiler-generated IO registers and leaf splits. The graph traverses a
zero-cut wrapper and treats a tagged child with missing timing parameters
as a barrier. Forward and reverse
reachability identify the measured interval, including represented route
branches and reconvergence. Its record lists only the barriers and unresolved
inputs that touch the trace. The graph proves a cut only for legal
instance-output placements; one-boundary internal
split placements are listed as unverified alternatives because bit-level path
alignment is unknown. Leaf nodes use their measured combinational component
when available. Ordered measured-path steps fill an unpriced leaf only when
every logic increment has one instance owner, the complete step total
reconciles, and unassigned and routing delay are zero; otherwise that leaf
remains unpriced. Latest arrivals propagate through every represented parallel
route and reconvergence. If a represented route has an unpriced leaf, the
report keeps known arrivals but marks the full route estimate unavailable. The
planner gives per-stage whole-root estimates, including launch/setup overhead.
A separate
measured-path-only estimate is available when ordered steps, unique instance
attribution, zero unassigned and routing delay, and complete overhead
accounting reconcile; otherwise it names why the estimate is unavailable.
Eligible ungrouped output placements are searched as one-cycle cut surfaces:
every represented route crosses one selected output, and the cut surfaces are
ranked by lowest predicted worst stage, then by fewest registered outputs.
`TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET` never tries combinations of outputs,
which would double with every parallel lane: a surface's worst stage is the
largest of its nodes' own, so a binary search over those values finds the
lowest limit that still allows a cut, and a minimum cut (`_MINIMUM_CUT_SOURCE_SIDE`)
picks the fewest outputs under it. `_SINGLE_CROSSING_CUT_ARCS` makes going back
across the cut impossible, so no route crosses twice. The graph also evaluates the current
planner's output set and ranks candidates that meet the target first, then by
fewest added cycles and lowest predicted worst stage. If no candidate meets the
target, it uses added cycles and worst stage. A placement set whose routes cross
different numbers of boundaries is marked for alignment review and does not
receive a timing-pass verdict. Related
data and control inputs remain visible beside each cut. If the measured root
has no legal slice landscape but its graph contains one usable AUTO_PIPELINE
region (or nested regions under one), that region can become the planner root.
The report retains the full measured root and labels the local analysis scope;
its planner stage estimate does not price logic around the region. When all
represented route costs are available, a separate measured-interval estimate
prices the candidate placements over the full interval. Internal split
candidates may be shown beside a cut node but are not part of the graph cut
proof. The graph does not model bit-level dependencies inside operations or
grouped candidates. A possible path that no transfer takes is reported at a MUX that
picks between a register and a live value, when its selector and both data drivers
are established. The measured route enters by the live data input or, only when the
ordered measured functions name that MUX, by its selector (`entered_by` in the JSON:
`live value` or `select`); without that condition every clock-enabled register on a
possible route would match. The register's next value comes from this MUX, directly
or through later logic, found by searching backward from its state driver. The
graph records state drivers separately so a next-state input never creates an edge
through a register. If stateful children block the full interval, measured functions
can still identify a producer followed by a MUX. The path starts and ends at registers
inside its launch and capture blocks, so those may be of any kind, a RAM or opaque
HDL included; between them only a plain stateful wrapper becomes the producer. A
graph route must reach a specific input of the capture block via that MUX. This
narrower hint cannot justify a cut. That is a graph observation, not proof of state
or protocol semantics: a MUX that loads a register the design reads in the same cycle
has the same shape, so memory requests, state updates, feedback and handshake changes
still require designer review. Missing routes produce no cut candidate. None of this
analysis changes the live timing table or sweep choices.

The [auto-pipelined RAM search](AUTO_PIPELINE_DESIGN.md#ram-compiler-sweep-and-simulation) runs the loop from outside instead: it invokes
this sweep for each register/bank-tree candidate and restores the winning graph.
`sweep_history.json` records selected `auto_pipeline_rams` and measured
`auto_pipeline_ram_iterations`; `auto_pipeline_ram_history.json` also retains the
RAM frontier. An exhausted RAM latency/subdivision search propagates through the
same nonzero-exit timing-failure gate as an ordinary pipeline search.

## 5. Latency memory

Every cache saves synthesis runs: the synthesis store, `cache/delay|area`, output
files and latency memory. Reuse as many matching pieces as possible across partial
edits and goals. A lower-goal result starts a higher-goal build. Higher-goal pieces
never seed a lower goal; goal-independent leaf delays and exact synthesis store
hits remain usable. Every reused implementation is checked by synthesis. Missing,
invalid or stale memory leaves the normal build flow available; a cached build may
follow a different path to an equally valid implementation.

**Pieces and identities.** Each piece has a part, tool, key, digest and owning MAIN
goal. An AUTO_PIPELINE key used at several clock goals is one piece per goal: its key
is the binding (`AUTO.AUTO_PIPELINE_BINDING`, `key@50p0mhz`), and its instances there
are seeded from it alone (`pypeline._latency_seed` tries the binding, then a hints
file's plain key). A tag shared by MAINs has the *lowest* owner goal, and is recorded only when
all owners met timing (`measured` or `no_failing_path_reported`). A failure in an
unrelated MAIN does not discard a passing MAIN's depths or locks. Remember how a
result was reached, such as depth 8 from a mini-sweep of `poly1305_body`.

| Piece | Digest/key | Same goal | Lower goal |
|---|---|---|---|
| AUTO_PIPELINE depth | tag binding (key, or key at one goal) and callee subtree digest | serves `.latency` and region `seed` start | serves and starts at the remembered depth, or at a deeper hint; for a region, also a floor it never realizes below (`LATENCY_MEMORY_AP_FLOORS`, see [AUTO_PIPELINE_DESIGN.md](AUTO_PIPELINE_DESIGN.md)) |
| AUTO_MULTI_CYCLE count | tag key and capture callee subtree/cone digest | provisional seed, with confirm-down | floor start (or a deeper hint), never confirmed below the remembered count |
| mini-sweep lock | MAIN function / locked function and `SUBTREE_MODEL_FINGERPRINT` | loaded through `CARRIED_LOCKS` / `LOAD_CARRIED_LOCKS` | mini-sweep hint: skips the streak wait and starts coarse search at the old depth |
| MAIN implementation | MAIN function and MAIN subtree digest under the same served values | `CAPTURE_CONCRETE_PIPELINE` / `RESTORE_CONCRETE_PIPELINE`, confirmed by synthesis | never replayed |

`LATENCY_SUBTREE_DIGESTS` hashes each function's zero-clock VHDL text with SHA-256,
then hashes the ordered `(func_name, text hash)` pairs from `SUBTREE_FUNCTIONS`.
VHDL is rendered fresh in memory (`WRITE_LOGIC_ENTITY(return_text=True)`), so
synthesized ancestor entity files cannot contaminate the digest. Inline functions
and expressions use their zero-clock declarations/connections. These digests are
known before synthesis; no synthesis result or delay estimate enters them.
MCP identity follows the capture cone and callee digests, stopping at registers;
changing the count/ready controller does not invalidate that datapath piece.

**Storage.**

- `<out_dir>/latency_profile.json` is unchanged (schema 1). Every synthesizing
  build writes it, including failing builds and `--no_latency_memory` builds.
  Existing profile fields include source `constraint`, `mains`, highest owner
  `goal_mhz`, lowest measured `achieved_mhz`, `latency`, `verified`, `seed` and `shape`.
- `<out_dir>/latency_memory.json` uses schema 2, with independently reusable
  `pieces`. A verified piece replaces its `(digest, goal)` variant; other variants
  and failed MAINs' old records remain available.
- With `--syn_cache DIR`, each piece also goes into
  `DIR/latency/v2/<tool>/<part>/<kind>/<sha256(key)[:16]>.json`. Entries are keyed by
  digest and goal, bounded to 16 variants per piece file. The part directory uses
  `SYN.PART_CACHE_DIR_NAME` for filesystem safety.
- Store entries are independent of out_dir. WireGuard's 60 MHz directory can seed
  its 85 MHz directory, and designs sharing a library piece can share that record.
  Without a store, only the same out_dir's previous record is read.
- V1 memory and `latency/v1/<out_dir digest>` files are ignored. Cache invalidation
  is intentional. `SYN.SYNTHESIS_STORE_PRUNE` also covers latency files, which are
  touched on use and write.

**Resolution (sweep mode only).**

1. Parse normally with hints (`INSTALL_LATENCY_HINTS`, before the first parse) and
   `start_latency=`; resolve part, tool and goals.
2. Emit zero-clock VHDL and, in `APPLY_LATENCY_MEMORY`, select each piece: current goal first, otherwise the
   highest lower goal. A digest/part/tool mismatch or higher goal is ignored.
   Matching memory from the current goal beats hints. A lower-goal piece is only a
   floor at this goal, so a deeper hint starts the tag above it; otherwise the piece
   serves. At equal goals the out_dir record beats the store.
3. If selected served values differ, re-parse with them and re-check digests. Drop
   pieces whose digest changed and report the reason. Recompute identities and
   select newly matching dependent pieces: for example, a body depth changes the
   MCP callee's array size, so that MCP can require an extra parse. Every value
   served from memory has already matched its current identity, and a stale one
   is gone before any synthesis. Independent pieces
   normally need one memory re-parse; dependency chains may need more.
4. After delay characterization, match locks against their measured model. Load
   same-goal locks and lower-goal hints. `TRY_HOTSPOT_MINISWEEP` skips
   `MINISWEEP_HOTSPOT_STREAK` for a hint; `RUN_HOTSPOT_MINISWEEP` passes its depth as
   `starting_guess_latency`. Minimality bisect uses a failed guess as a known-failing
   lower bound.
5. Replay only when **every MAIN** matches; partial matches plan normally with
   their other matching pieces, so no confirmation is spent on a known mismatch.
   - **Matching.** Each MAIN's implementation piece matches and its concrete
     capture is compatible. `@wires` MAINs are skipped: they can't add latency,
     have no piece and keep their fresh zero-clock table, even with a clock.
   - **Bounds.** A constraint edit need not change zero-clock VHDL, so the restored
     table must still realize the current caps, fixed counts and lower-goal floors
     (`AUTO_PIPELINE_CONSTRAINTS_REALIZED_PROBLEMS(..., memory_floors=True)`),
     checked before any synthesis.
   - **Identical files.** An entity's VHDL depends only on its name and physical
     params, never on the planner's `params_are_fixed` flag
     ([VHDL_DESIGN.md](VHDL_DESIGN.md#entity-text-is-a-function-of-its-name)). A
     mini-sweep writes its winner before the lock marks it fixed, and the replay
     renders it fixed: both give the same bytes, so the confirmation's inputs match
     the recorded run and hit the synthesis store.
   - **Confirmation.** One run through `DO_SEEDED_CONFIRM_OR_SWEEP`; if it fails,
     its `confirmation_preserved_mains` path keeps the unaffected MAINs. A
     synthesis-store hit counts as confirmation, and served == built skips pass 2.
6. MAIN replay is skipped, with one NOTE, for RAM plan searches and AUTO_FSM, whose
   outer flows re-parse the design, and for `--coarse` builds, whose `--start` /
   `--stop` bound a search a remembered implementation may lie outside. Other
   pieces still apply.

`NORMALIZE_CONCRETE_PIPELINE` restores JSON wire-type lists to tuples, preserving
`CONCRETE_PIPELINE_COMPATIBLE`. Seeds never change keys, source constraints,
identity or labels. Harvested values supersede seeds during normal pin-and-confirm
passes. `seed`, `is_region()` and `start()` describe starting counts and explicit
constraints. The region collector also includes eligible unseeded terminal tags
with clock goals, so hints do not change their placement domains.

**Hints.** `--latency_hints FILE` accepts an unchanged `latency_profile.json`, a
legacy per-tag table, or `{"AUTO_PIPELINE": {key: N}, "AUTO_MULTI_CYCLE": {key: N}}`.
All hints are unconditional starts like `start_latency=`, including copied profiles.
A later hints file wins; malformed hints are an error. Unused hints are named in a
single NOTE, since one file may cover several design configurations. Unreadable
memory is ignored with a NOTE. Applied depths/counts print one line naming source
and recorded goal; locks also print depth and whether they are locks or hints.

**Disable.** `--no_latency_memory` (or the test harness's
`PYPELINEC_INTERNAL_NO_LATENCY_MEMORY=1`) skips reading/writing memory but keeps the
profile and explicit hints. Builds with no usable cache work normally.

### Untimed regions

A met MAIN only vouches for the paths synthesis timed. When synthesis removes a region
(its inputs are constants, or nothing uses its outputs), or the region sits between
unconstrained ports, the MAIN meets its goal at any depth and the trim removes the
region's stages. WireGuard's synthesized perf testbench did this: its decrypt MAC was
removed (52 LUTs and no DSPs, where encrypt's used 160 DSPs), the build met 80 MHz, and
the trim took the decrypt regions to 0 stages although their measured delays are 30.7 ns
and 37.1 ns.

`WARN_UNTIMED_REGIONS` runs in `WRITE_SWEEP_RESULTS`, after the over-capacity failures
are added. It looks at every AUTO_PIPELINE region, pinned AUTO_FSM units excluded, whose
MAIN met its goal. When the region's measured delay (not `delay_is_estimated`) divided by
its built stage count is more than `UNTIMED_REGION_PERIODS` (1.25) clock periods,
synthesis cannot have timed it. An even split is already the most optimistic placement,
and the 25% margin leaves room for optimization across the region's boundary. The same
check catches a depth that came from stale latency memory: one such piece started
WireGuard's decrypt coefficient region at 2 stages, and its 37.1 ns measured delay is
1.48 periods per stage at 80 MHz. For each such region, once per key:
- it prints a warning;
- `BUILD_LATENCY_PROFILE` records its profile entry as unverified;
- `BUILD_LATENCY_PIECES` records neither its piece nor a MAIN implementation or lock of a
  MAIN containing it. A timed region in the same MAIN is still recorded.

`--comb` builds skip the check. The remedy is to build the real top and simulate
testbenches on it ([Simulating built hardware](SIM_DESIGN.md#simulating-built-hardware)).

## 6. Command line

| flag | meaning |
|---|---|
| (default) | planned sweep per MAIN with a target MHz |
| `--comb` | no pipelining; one syn run reporting comb fmax per clock |
| `--coarse` | single-instance coarse sweep only (evenly-spaced global fractions, `GET_BEST_GUESS_IDEAL_SLICES`; latency grown from timing reports); auto-selected for a single main with no target MHz **that can take added latency** (`FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL`). A single stateful/unsliceable goal-less main is not coarse swept: the planned sweep characterizes it as written with one synthesis run and zero added latency. Explicit `--coarse` on such a main is a clear "No main functions are elligible for pipelining" error |
| `--start N` / `--stop N` / `--sweep` | coarse sweep controls (start latency, stop latency, +1 stepping) |
| `--pipeline_min_effort N` | extra full-design syn iterations allowed to reduce stages after timing is met (default 2; 0 = accept the first met result, fastest but possibly over-pipelined); no effect with `--no_sweep` |
| `--no_sweep` | write the sweep's first planned guess as final VHDL and stop -- zero sweep synthesis iterations, timing NOT verified. Works with both the default planned sweep and `--coarse`. |
| `--latency_hints FILE` | starting latencies for AUTO_PIPELINE / AUTO_MULTI_CYCLE tags, by tag key (repeatable; a later file wins; latency memory from the current goal wins over hints, and a deeper hint starts above a lower-goal floor). See [§5](#5-latency-memory) |
| `--no_latency_memory` | neither use nor update the latency memory (§5); `latency_profile.json` is still written |

## 7. Tests

[`added_latency_context_test.py`](../src/tests/pypeline_tests/inst/added_latency_context_test.py)
uses an elaborated two-MAIN design and synthetic delays to check per-MAIN locks,
all boundary strategies, fixed/auto MCP stage-zero interiors, caller-context
guards, renamed seeding, and the untagged-bridge gap.
`typed_pipeline_placement_test.py` covers the mini-sweep target filter and
boundary-bank selection on synthetic hierarchies.

Fast tests in `src/tests/pypeline_tests/inst/`; see
[`pypeline_TESTS.md`](pypeline_TESTS.md) for categories. Feature-specific
end-to-end tests are listed with their features
([AUTO_PIPELINE](AUTO_PIPELINE_DESIGN.md#7-tests),
[AUTO_MULTI_CYCLE](AUTO_MULTI_CYCLE_DESIGN.md#6-tests),
[AUTO_FSM](AUTO_FSM_DESIGN.md#5-tests)).

They run under
`--syn_tool device_models` (DEVICE_MODELS, seconds per synth run; see
[pypeline_TESTS.md](pypeline_TESTS.md#choosing-a-synthesis-tool)) unless marked.
The plain design files are registered in `synth_tests.py`, and the `*_test.py`
wrappers that assert on build output in `build_report_tests.py`:

| test | proves |
|---|---|
| `sweep_comb_test.py` | pure comb MAIN: planner places cuts, meets timing |
| `sweep_two_mains_test.py` | two MAINs: per-main plans, no-attribution fallback |
| `sweep_fsm_auto_pipeline_test.py` | Reg-FSM main + AUTO_PIPELINE region (via `make_auto_pipeline_with_io_regs`): cut subtree is the tagged child, FSM latency stays 0 |
| `sweep_stateful_boundary_test.py` | comb→stateful→comb: cuts stop at the stateful boundary |
| `sweep_floor_detect_test.py` (build_report_device_models, sky130, 100 MHz; its unregistered `--syn_tool pyrtl` mode uses 50 MHz) | unreachable goal: floor predicted & blamed up front, sweep stops within 6 syn runs with `plateau` (sky130, prediction off) / `empirical_floor` (PyRTL, prediction matches) in `sweep_history.json`, results written with the kept build's timing report named, then `TIMING NOT MET` + non-zero exit |
| `async_fifo_path_unit_test.py` (unit) | a parsed async FIFO design with fake path reports: a path inside `clk_cross_rx_FIFO` goes to the side MAIN of its path group (both without one), a path with one end in the instance and the other on a net to the FIFO, a side→consumer path to the consumer; `GLOBAL_INST_MAINS` over the side MAINs; `VHDL.CLK_CROSS_USES_XPM` |
| `multi_clock_open_tools_test.py` (multi_clock, ECP5) | a sweep of a two-clock design cuts the user MAIN and not the FIFO side MAINs; an async FIFO missing its read clock's goal inside the FIFO ends `TIMING NOT MET: global FIFO mon [...]` |
| `global_fifo_path_unit_test.py` (unit) | a parsed global FIFO design with fake path reports: Vivado-style and sky130-flattened paths inside the FIFO go to its MAIN alone, a FIFO→consumer path to the consumer, unattributable paths to the user MAINs; `WHY_NOT_SLICEABLE` reasons; the `TIMING NOT MET` line names `global FIFO rx [...]` |
| `sweep_unpipelinable_test.py` | stateful MAIN with a goal but nothing cuttable: told plainly that auto-pipelining cannot help (planning time + failing full-design report; no standalone as-written job), one full syn run, `TIMING NOT MET` + non-zero exit, and `sweep_history.json` `final` agrees (not met, same MHz, a failure reason) |
| `sweep_planless_test.py` | stateful MAIN with a met goal but nothing cuttable: no standalone as-written synthesis, one full syn run, exit 0, `sweep_history.json` `final` is a met `as_written` record with null `standalone_mhz` |
| `sweep_float32_test.py` (registered once per backend, **every** `--syn_tool`) | the sweep still runs end to end on each synthesis tool: one part-neutral float32 adder MAIN, each tool supplying its own `DEFAULT_PART` and clock goal. See [pypeline_TESTS.md](pypeline_TESTS.md#per-syn_tool-sweep-coverage) |

Every build that synthesizes the top level writes a `sweep_history.json`
iteration record, **including `--comb`** (`action: "comb"`, 0 cuts): that is
the unpipelined measurement every sweep starts from, and the reference point
`sweep_float32_tool_compare.py` plots each tool's curve against. A `--comb`
build never pursued the goal, so its `final` record is
`met: null` / `met_basis: "unverified"`, like `--no_sweep`.

In-process: `sweep_history_record_unit_test.py`
(registered in `unit_tests.py`) pins the `sweep_history.json` `final`
semantics: an assumed-met main is a goal lower bound, a timing failure
overrides the outcome, a confirmation run supersedes the sweep, a restored
snapshot keeps its iteration, and unverified builds get `met: null`.
`sweep_plateau_unit_test.py` (also `unit_tests.py`) pins `AT_PLATEAU`: the
sky130 trace stops at iteration 6 and not 5; still-improving,
no-cut-growth, short, met, or incomplete windows never stop.

`sweep_cross_main_test.py` (also `unit_tests.py`) works from the WireGuard
shared 70 MHz evidence. The real clock-worst testbench path's Vivado names
run on a fake hierarchy.
- **Roles and attribution:**
  - roles (endpoint / crossing, with the blocking functions);
  - the encrypt plan's scoped attribution never blames the decrypt
    instance's `prep_auth_data_fsm`;
  - attribution basis labels.
- **Scripted sweeps:**
  - a crossing path never re-pipelines the plans it crosses and fails under
    its owner;
  - without hierarchy evidence the old behavior is kept;
  - best-result ties go to met own paths: this one fails under the old
    rule;
  - the pass-2 confirmation keeps crossed MAINs and skips a fallback that
    could not help.
- **Regions:**
  - region lock rules (unconstrained and start-only allowed, also when the region's key
    has a member at another goal, which is another group; `latency=` and
    `max_latency=` refused);
  - a lock reaches every same-goal peer's instances, not another goal's;
    region-group decisions cover every same-goal member;
  - a scripted shared region locked once for both MAINs;
  - the mini-sweep streak;
  - the start bootstrap skipped over existing locks;
  - a scripted start-only region that grows, then mini-sweeps.

## 8. Limitations and future work

Items 2-6 are collected with the other timing-model gaps in [#352](https://github.com/JulianKemmerer/PipelineC/discussions/352).

1. **The coarse path crashes on narrow leaves** ([#365](https://github.com/JulianKemmerer/PipelineC/issues/365)). `--coarse --sweep` can
   raise `GET_BITS_PER_STAGE_DICT: interior zero-bit stage ... for a 2-bit
   op` on a design with many narrow (1-3 bit) leaves at a high cut count —
   reproducible independent of which design triggers it. The leaf-bit-width
   cap that prevents this exists only in the planned sweep
   (`BUILD_SLICE_LANDSCAPE`, §2), not `--coarse`, which consults only
   `LEAF_MAX_SPLIT_SLICES` (`None`/uncapped for `SPLIT_KIND_BITS`). Suggested
   fix: port the cap into the coarse path, or make `LEAF_MAX_SPLIT_SLICES`
   return `width-1` for `SPLIT_KIND_BITS`.
2. **The 0.1 ns delay raster (`DELAY_UNIT_MULT = 10.0`) is coarse for narrow
   leaves.** Every sub-0.1 ns leaf collapses to the same weight, so e.g. a
   3-bit add and a 1-bit XOR are indistinguishable to `PLAN_CUTS`. Not a live
   risk for sky130 at ordinary widths (measured leaf delays sit comfortably
   above the raster floor), but the strongest argument that a soft
   operator's own internal chunk width should be tuned per target rather
   than assumed fixed. Suggested fix: raise `DELAY_UNIT_MULT` and round
   rather than truncate.
3. **Component-aware stage budgeting requires complete timing sidecars.**
   When every active segment has clk-to-Q, combinational, and setup fields,
   the planner packs combinational work and reserves launch/setup exactly
   once per proposed stage. If even one active segment lacks those fields,
   the landscape deliberately falls back to legacy full register-to-register
   weights instead of mixing incompatible costs. This preserves correctness
   and reproducibility, but newly measured or non-sky130 designs can retain
   depth-proportional over-prediction until their sidecars are complete.
4. **Parallel-frontier grouping is deliberately conservative.** Output and
   bit frontiers require strict interval overlap (an antichain), and grouped
   bit requests must materialize their equal-width boundaries — predicted
   assuming one cut per leaf, at formation time — in one common physical
   unit. The planner refuses to *form* the group when peers do not overlap
   under that one-cut prediction, or a coherent ancestor output already cuts
   the frontier more cheaply. This avoids inventing latency, but can miss a
   true graph cut whose raster intervals do not expose that geometry. A group
   that *did* form can still see its realized unit move once
   `MATERIALIZE_BIT_PLACEMENT_REQUESTS` learns a leaf's real request count
   (e.g. a sibling group on the same leaf); `SUMMARIZE_PLACEMENT_GROUPS`
   accepts that move as long as the whole group still lands on one common
   unit, and only raises when realized members genuinely split across
   different units or a member is lost.
5. **Frontier discovery is local to one landscape unit.** It synchronizes
   the operation-output and bit-internal candidates already represented at
   that unit; it does not construct a complete dependency DAG or schedule a
   multi-unit rank globally. More complex fork/join geometries can therefore
   still require graph scheduling if local typed placement cannot express the
   useful physical boundary. Timing-path advice has a separate read-only
   hierarchy graph, latest-arrival estimates over represented parallel routes,
   and ranked legal instance-output cut surfaces. Its graph uses isolated
   combinational components where available and measured data steps only when
   unique ownership, complete step totals and zero unassigned/routing delay
   reconcile; a missing cost on any represented route makes the full graph
   estimate unavailable. The current planner's output set is also priced over
   the graph, and candidates are ranked by target attainment, added cycles and
   worst stage. Related input ports stay visible for alignment review.
   One-boundary internal splits remain unverified because the graph cannot
   express bit-level operation dependencies. Grouped output candidates are not
   part of the fallback graph search. The graph has no edge into a register, so
   that a register's old value never counts as this cycle's logic. A path that
   ends at a declared `Reg` therefore has no route in it and gets no cut
   suggestion, also when the functions before that register could be cut (item 8).
   A possible path that no transfer takes is
   only a designer-review hint; memory requests, state updates and protocol
   alignment are not inferred. It finds only a register whose other choice is a
   live value: a state register chosen between constants gets no hint, and neither
   does a path made only of valid and ready logic.
6. **Whether raw HDL leaves should support genuinely uneven bit-split
   boundaries** (rather than always equal-width, [`AUTO_PIPELINE_DESIGN.md` §2](AUTO_PIPELINE_DESIGN.md#2-how-pipelines-physically-form)) is open. Measured
   evidence so far favors equal-width — real per-width delay is monotonic
   and concave, so minimizing the worst stage at a given stage count means
   equal-width chunks — but the constraint itself has not been revisited
   since.
7. **A hierarchy measured as a whole is scaled uniformly
   ([#390](https://github.com/JulianKemmerer/PipelineC/issues/390)).** Both the landscape
   and the coarse slicer place its children in proportion to their standalone
   delays, shrunk to the whole's measured delay.
   - **The misprediction.** Inside the Poly1305 body (Vivado,
     xc7a200tffg1156-2), a 34×34 inferred multiply measured at 8.4 ns on its own
     sits at 1.85 ns. At 80 MHz (`qor/poly1305/body.py`), region growth needed
     32–34 cuts and the isolated mini-sweep 10. Region growth was what a
     directly tagged root got before roots were mini-swept (`-D HELPER=0`,
     compiler at `9fbd5d9f`); both `HELPER` settings now take the mini-sweep.
     Every worst path ran from a register through the pre-adds and a leaf into
     the following subtract.
   - **A tried fix.** Keeping variable multiplies at their measured delay and
     shrinking the rest helped the mini-sweep: 81.73 MHz at 4 cuts on its own,
     but 79.61 MHz in the whole design, after which a locked hotspot stops the
     sweep. In the landscape it plateaued at 59.7 MHz, because no cut separated
     the further-compressed pre-adds from the leaf. It was not kept. A deeper
     relock when a lock's own path misses in context would be needed first.
   - **Also affected.** AUTO_FSM's pinned-unit placements use the same landscape
     (`AUTO_FSM_DESIGN.md#6-limitations-and-future-work`).
8. **No cut suggestion between registers that the designer wrote.** The timing report
   suggests a cut only for a path inside a function that the compiler pipelines. It could
   also name the values to save in a `Reg` on an ordinary path. The designer decides this
   today from the late paths by register, the comparison with the last build and the logic
   that could run earlier
   ([SYN_DESIGN.md](SYN_DESIGN.md#timing-evidence-sidecars)). That was enough for the
   RISC-V core's search for its fastest configurations.
   - **Example.** Two functions of two 16-bit additions each, between registers:

     ```python
     mixed = mix(sample, offset)
     result = fold(mixed, bias)   # sample, offset, bias and result are Regs
     ```

     Saving `mixed` and `bias` in registers cuts the worst path from 9.50 to 5.67 ns on
     sky130 and from 12.04 to 7.06 ns on iCE40 (`ICE40HX8K-CT256`), in `--comb` builds with
     a 200 MHz goal. The report should name those two values. It names none on sky130,
     iCE40 or Vivado, nor when the registers are inside the functions at each end, nor when
     the `@MAIN` has no registers.
   - **What stops it.** The graph has no edge into a register (item 5), so
     `TIMING_GRAPH_INTERVAL` finds no route that ends at one. `ANALYZE_TIMING_EVIDENCE` also
     takes the places for a cut from `BUILD_SLICE_LANDSCAPE`, which covers only functions
     that the compiler can pipeline.
   - **What to reuse.** `EARLY_LOGIC` already finds the logic between any two such registers,
     with `_GRAPH_INTO_STATEFUL_CALLS` and the graph's `state_drivers`.
     `TIMING_GRAPH_MINIMUM_CUTSET` picks a smallest set of values that every route crosses,
     from any list of allowed places.
   - **What it can name.** Only results of calls and operators in the design's own files:
     nobody can add a `Reg` inside a library function. The path's own steps tell where its
     middle is on Vivado and nextpnr. sky130's cells have generated names, so there it could
     only list the places.
   - **Loops.** A register inside an accumulator, or on a path back to a ready signal,
     changes what the design does. The report should say that the path is a loop and suggest
     nothing.

## History

Why things are the way they are. Entries are keyed by **topic, not date** —
when something changes, revise the entry that owns that topic rather than
adding a new one. Keep a fact here only if it still changes a decision
today: an alternative someone would otherwise retry, a measurement that is
still a live regression reference, or the reason a default is what it is.
Numbers carry the conditions they were measured under, not the date they
were taken.

### Pinned FSM regions and retained timing evidence

FSM-owned regions retain their selected placement while the surrounding design is swept. Timing observations keep ordered Vivado arcs alongside endpoint evidence and implementation signatures, so local FSM repair reads the retained implementation rather than a discarded candidate.

### Why the planned sweep replaced the middle-out sweep

The original auto-pipelining sweep grew pipeline depth via four interacting
multiplier knobs (`best_guess_sweep_mult`, `hier_sweep_mult`, and two more)
against evenly-spaced "best guess" register placements, synthesizing every
hierarchy level up front (a full wireguard build cost roughly 16 full
synthesis runs) and silently exiting 0 on unmet timing. The planned sweep
(`src/SWEEP.py`) instead builds a static delay model of where delay actually
lives (the *landscape*) and where cuts are legal, starts from a
measurement-frontier-calibrated fewest-stages guess, and adds stages only
from synthesis feedback — typically far fewer syn runs, and a hard non-zero
exit on unmet timing rather than a silent pass. See §1's vocabulary table
for the terms this introduced.

### Mux select-fanout cliff

A single mux select bus registered on top of an already-registered, wider
parallel sibling can materialize a real register while adding zero pipeline
depth, since `GET_PIPELINE_MAP` schedules a shared downstream consumer by
the max of its inputs' readiness — a short branch's register is free once a
slower sibling already bounds that max ([`AUTO_PIPELINE_DESIGN.md` §2](AUTO_PIPELINE_DESIGN.md#2-how-pipelines-physically-form)). Found on `soft_shift_rot`
(sky130, real liberty STA): a 7-cut plan with this placement measured
105.95 MHz with 4 max-capacitance violations, where dropping the
non-deepening placement alone reached 252.13 MHz at 6 cuts with none, and
additionally chunking the remaining wide selected banks by default reached
377.41 MHz — beating even the escalation ladder's own best result on that
design (317.36 MHz at 8 cuts), with fewer register banks.
`DROP_NON_DEEPENING_PLACEMENTS` ([`AUTO_PIPELINE_DESIGN.md` §2](AUTO_PIPELINE_DESIGN.md#2-how-pipelines-physically-form)) is the fix, and defaulting wide
selected-mux banks to chunked lowering is now unconditional, not gated
behind hitting this cliff first.

### Divider acceptance and the 48-slice intermediate level

The generic typed planner meets the divider design's QoR target without any
divider-specific naming rule, exact-cut search, public slice cap, or
required stage-sized helper function; the durable acceptance record is
[`divider_qor_acceptance.json`](../src/tests/pypeline_tests/qor/divider_qor_acceptance.json),
tracked from [`pypeline_TESTS.md`](pypeline_TESTS.md#related). The reachable
pipeline depths are structural: one register per loop iteration gives 32
slices, two gives 64, and a real intermediate level exists at 48 (cut at one
subtract's output, the next subtract's midpoint, then that MUX's output —
three cuts per two iterations) — but reaching it needs the bit-boundary
lowering to land exactly on the equal-width split the leaf generator will
actually emit (§2) *and* realized-plan judging to rank by
budget-met-then-fewest-cuts rather than raw worst stage (§2, `_PLAN_RANK`);
getting either wrong collapses the plan back onto 32 or 64. The packed-MUX
physical-neighbor refinement (chunk selected integer MUXes, including the
terminal one) is what the sweep tries automatically after a full-design
miss, before densifying further — this is what lets 48 slices reach its
full potential fmax rather than plateauing well below the 64-slice level;
[`divider_continuity_bench.py`](pypeline_TESTS.md#related)
confirms the terminal MUX is the entire effect (chunking every *other*
selected bank first buys +0.3%; adding the terminal one reaches 194.22 MHz
at 50 stages).

A **phase variant** realizes the same worst stage as a coarser accepted
plan — registers spent without moving fmax, landing within one delay-raster
unit of it — where a **real level** is a genuinely different stage
structure at a measurably different fmax (the 48→50-slice step above is a
real level; a same-worst-stage restructuring at 49 slices would be a phase
variant of one of its neighbors). This is exactly what realized-plan
judging exists to reject: ranking by budget-met-then-fewest-cuts rather
than raw worst stage (above, `_PLAN_RANK`) means a phase variant loses to
the plan it duplicates on cut count, not fmax. The negative A/B evidence
behind the 48-slice/49-stage control is the concrete reason to trust that
control rather than retry its neighbors: an isolated per-leaf model ranks
an exact-bit subtract boundary as the *best* modeled fmax of the group, but
built into the full divider it is one of the *worst* full schedules
(144.43 MHz vs. the equal-width control's 164.69 MHz) — full-design fanout
and max-capacitance dominate in a way no isolated leaf measurement sees
(neighboring exact boundaries also lose: 152.06, 162.99; an explicit
stage-local ripple-borrow subtract is far worse still, 99.16). Isolated
leaf delay is a planning heuristic, not a QoR prediction — this is the
concrete instance to point to when that distinction needs defending.

### Hard floors need path evidence

"Hard" means no legal register placement exists in a span, while the span's
delay can still be an estimate. The standalone WireGuard encrypt build
(Vivado 2019.2, xc7a200tffg1156-2, 80 MHz goal) blamed a 46.5 MHz hard
ceiling on a MAC state MUX and then measured 81.5 MHz. A ChaCha path landing
near 46.5 MHz on the way would have stopped the search at that estimate, so
`AT_EVIDENCED_HARD_FLOOR` also requires the measured failing path to reach the
blamed span (`FAILING_PATH_REACHES_SPAN`).

### start_latency regions and mini-sweeps

`start_latency=S` was meant to save iterations. It also turned its call site
into a constrained region, and region interiors refused mini-sweep locks, so
a repeated helper inside could only grow with the whole region.

The delay model lays out helpers written in series on a shared struct one
after another, whatever their per-field dataflow. ChaCha's `block_step` calls
8 quarter rounds on the whole 16-word state, but every word passes through
only 2 of them. Measured with Vivado 2019.2 on xc7a200tffg1156-2:
- an isolated quarter round is 8.5 ns;
- a whole `block_step` is only 15.8 ns.

Evenly spaced cuts therefore land out of phase with the round boundaries:
- At 24 and at 33 cuts, the shared 70 MHz build kept the *same* failing
  15.88 ns quarter-round-to-quarter-round path.
- Own paths first met at 50 cuts (the private builds settled at 46).

The isolated mini-sweep measures real paths. On the same part at 80 MHz,
before the hint, it locked `block_step` at 1 cut with 9 shared output banks:
ChaCha 20 clks in 5 iterations.

`auto_pipeline_region_minisweep_test` reproduces this in miniature on sky130
at 120 MHz:
- with the old rule, `start_latency=1` grew to 31 cuts and trimmed to 22, in
  5 syntheses;
- the untagged call site locks `step` and ends at 11 in 3;
- allowing mini-sweeps inside start-only regions recovered that same 11-clock
  implementation for the hinted call site.

The current regression permits five whole-design checks, including two optional
trim probes now that unseeded clock-driven tags also have independent regions.
A lock found by a failing trim must be tested and retained; restoring the previous
passing but deeper implementation would discard this improvement.

Fixed and capped regions still never lock inside: their count is the
constraint's, and a recount resets the interior.

### Region roots and one-line wrappers

The region root was excluded twice: mini-sweeps were offered only to a hotspot
other than `region.func_name`, and `LOCK_BLOCKED_REASON` refused a lock on the
root (and, when the root's caller cannot absorb latency, on it as a cut
subtree root). A root tagged directly could only grow with its region, so
designs tagged a one-line local wrapper and let the sweep mini-sweep the real
function inside it ([#387](https://github.com/JulianKemmerer/PipelineC/issues/387)).
An imported root was also never attributed: its call is labeled with the
function's bare name, its function name is module-prefixed.

The cost was large. WireGuard tagging `poly1305_body` directly built the
bodies 6 and 12 deep and overflowed the device's DSPs, against 8 and 8
through wrappers. `region_root_minisweep_design.py` with a reset pin
(sky130, 120 MHz, the compiler at `9fbd5d9f`) grew the directly tagged
region to 1583 cuts before trimming to 719, where the wrapper's mini-sweep
locked the function inside at 26.

A root now takes the same mini-sweep as an interior helper, and its lock is
the region's pipeline (`AUTO_PIPELINE._ENFORCE_ONE_AUTO_PIPELINE_REGION`).
`region_root_minisweep_test` checks that the direct tag and the wrapper reach
the same depth, and on Vivado the Poly1305 body probe tagged directly
(`qor/poly1305/body.py -D HELPER=0`, 80 MHz) now matches its helper variant:
10 slices in 3 whole-design syntheses, against 34 in 7. A path inside an
imported helper is still attributed to the root around it, not the helper
([#389](https://github.com/JulianKemmerer/PipelineC/issues/389)).

### Locks shared by MAINs at one goal

Locks and region-group decisions used to belong to one MAIN, and a region
group with members in another MAIN refused interior locks: group members must
realize one `.latency`, and a lock in one MAIN's member only would split them.
WireGuard's shared 256-bit top then instantiated one `poly1305_pair_coefficient`
group from both `encrypt_dataflow` and `decrypt_dataflow`, at 80 MHz on
xc7a200tffg1156-2 with Vivado 2019.2. With interior locks refused, only
region-wide growth was left. It took the group from 10 to 18 cuts while both
MAINs stayed at 59.7 MHz, with the coefficient body holding none of the
registers. With one group per direction, at the same depths and with per-MAIN
locks allowed, the encrypt dataflow had met 81.7 MHz.

A module meets a goal with a given interior in every instance at that goal, so
a lock and a group decision now apply to every same-goal MAIN (`peers`,
`SHARE_LOCK`, `AUTO_PIPELINE._REGION_GROUP_PLANS`). Only a member at another
goal still blocks an interior lock.

### Cross-MAIN handshake paths

Implicating every MAIN with a cell on a path (`GET_MAIN_INSTS_FROM_PATH_REPORT`)
is right for the failure, but wrong for feedback. In the shared WireGuard
70 MHz build, a testbench byte-source handshake (both registers in
`encrypt_syn_tb`) became the clock-worst path at 65.4 MHz from iteration 4.
As the only report carrying netlist cells, it implicated:
- ChaCha's stream wrapper (4 cells);
- the encrypt dataflow (6 cells);
- the decrypt dataflow (10 cells).

Failing and longest, it was each plan's first evidence:
- ChaCha grew 44→50→56 and was stopped as `plateau`, although its own
  arithmetic met at 50.
- Both dataflows, whose own paths passed at 71.7 MHz, were stopped as
  `unpipelinable_hotspot`. The blame went to `prep_auth_data_fsm`, matched in
  the *decrypt* instance's cells.

`PATH_MAIN_ROLES` keeps that path as the owner's failure and as recorded
crossing evidence. Only its owner acts on it.
