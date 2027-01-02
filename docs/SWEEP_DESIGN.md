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
- [2. Concepts: cut subtrees, stage budgets, floors and locks](#2-concepts-cut-subtrees-stage-budgets-floors-and-locks)
  - [A running example](#a-running-example)
  - [Cut subtree](#cut-subtree)
  - [From a clock goal to registers](#from-a-clock-goal-to-registers)
  - [Coarse sweeps](#coarse-sweeps)
  - [The placement trace](#the-placement-trace)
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
  - [Limits of the timing advice](#limits-of-the-timing-advice)
  - [No cut suggestion between registers that the designer wrote](#no-cut-suggestion-between-registers-that-the-designer-wrote)
- [History](#history)
  - [Pinned FSM regions and retained timing evidence](#pinned-fsm-regions-and-retained-timing-evidence)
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
| `src/SWEEP.py` | The common machinery: the plan of each MAIN, floor prediction, hotspot attribution, mini-sweeps and their locks, plan accounting, `sweep_history.json`, the latency memory (§5; a build's `INSTALL_LATENCY_HINTS` and `APPLY_LATENCY_MEMORY`), the end-of-build results (`WRITE_SWEEP_RESULTS`), and the drivers — `DO_THROUGHPUT_SWEEP` (entry point), `DO_PLANNED_THROUGHPUT_SWEEP` (the refinement loop), `DO_COARSE_THROUGHPUT_SWEEP` (`--coarse` and mini-sweeps), `DO_SEEDED_CONFIRM_OR_SWEEP` (the pin-and-confirm confirmation run). |
| `src/SYN.py` | The synthesis API the sweep calls: delay collection, single-instance and whole-design synthesis, parsed timing reports ([`SYN_DESIGN.md`](SYN_DESIGN.md)). |
| `src/AUTO_PIPELINE.py` | The pipeline representation the sweep edits (including the concrete-pipeline snapshots that locks replay), the scheduler that places registers, how many of them each pipeline gets (`PLAN_REGISTERS`, [§2](#from-a-clock-goal-to-registers)), and AUTO_PIPELINE-specific feedback: independent tag regions are planned and enforced on every iteration, including eligible unconstrained tags with clock goals ([`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md#6-constrained-auto_pipeline-regions-latency--start_latency--max_latency)). |
| `src/AUTO_MULTI_CYCLE.py` | AUTO_MULTI_CYCLE feedback: failing multi-cycle paths raise their cycle count ([`AUTO_MULTI_CYCLE_DESIGN.md`](AUTO_MULTI_CYCLE_DESIGN.md#3-sweep-feedback)). |
| `src/AUTO_FSM.py` | Wraps the whole sweep in its own schedule-and-confirm loop ([`AUTO_FSM_DESIGN.md`](AUTO_FSM_DESIGN.md#34-the-driver-loop)). |
| `src/PYRTL.py`, `src/DEVICE_MODELS.py` | The `SYN_TOOL` backends the delay model and fast sweeps are built on — see [`DEVICE_MODELS_DESIGN.md`](DEVICE_MODELS_DESIGN.md) for the real sky130 liberty STA backend (`PART("sky130...")` / `--syn_tool device_models`) and why it exists (PyRTL's own cost model has no fanout/load term at all). |

Vocabulary used throughout (each defined in detail later; the measurement
frontier and estimated delays are part of the delay model in
[`SYN_DESIGN.md`](SYN_DESIGN.md#5-scoped-synthesis-and-delay-estimates)):

| term | one-liner |
|---|---|
| **slice** | one serial register boundary inserted by pipelining, which adds a clock of latency. In `TimingParams` it is a raw leaf split into pieces (`_slices`), a submodule held until a later stage (`_submodule_to_start_stage`), an empty stage at the end (`_least_stages`) or an operation instance's input/output-register flag |
| **cut** | a slice that a plan placed. The `cuts` of a plan leave out the clocks of `@pipeline_latency` calls, and of locks inside a pipeline |
| **cut subtree** | the largest subtree registers may be added to (a comb MAIN, or each AUTO_PIPELINE-tagged region) |
| **absorbing** | an instance is sliceable and every untagged caller up to MAIN can absorb added latency; a directly AUTO_PIPELINE-tagged call stops the caller walk |
| **pipeline** | what a plan gives a number of clocks of its own: a cut subtree or an AUTO_PIPELINE region (`PlannedPipeline`) |
| **stage budget** | the longest path that a stage may have, from which a pipeline's clocks follow: the clock period, divided by what missed goals taught the plan |
| **schedule** | the stage each operator of a pipeline starts in and how many it is split over, for one stage budget or number of clocks ([scheduler](AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule)) |
| **floor** (legacy internal name) | estimated minimum stage period, or reciprocal frequency ceiling; never an fmax lower bound |
| **plan** | per-MAIN sweep state: cut subtrees, pipelines, learned scale factors, locks |
| **measurement frontier** | the outermost eligible fully combinational pipeline functions; their measured through-delays say how long a pipeline is without registers. Scoped fallback can measure eligible combinational descendants. AUTO_MCP endpoint reports and AUTO_FSM calibration are separate consumers. |
| **lock** | a mini-sweep result whose internal slices are frozen onto eligible instances of a func in the blamed MAIN and in every MAIN at the same clock goal (`params_are_fixed`, `SHARE_LOCK`); optional input/output banks are selected from each MAIN's parent dataflow rather than assumed per instance |
| **trim** | post-met iterations that retry with fewer cuts to prove the stage count is minimal |

## 2. Concepts: cut subtrees, stage budgets, floors and locks

### A running example

Every concept below is illustrated with this little design (PipelineC-style
pseudo code; delays are made-up round numbers in ns — `Logic.delay` counts
tenths of ns, `DELAY_UNIT_MULT`):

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
 |    |- MULT              measured   6 ns   (raw HDL leaf)
 |    '- ADD               measured   4 ns   (raw HDL leaf)
 |- acc                    estimated  5 ns   (stateful atomic span, width
 |                                            composed from primitive delays)
 '- mul_add    [inst 2]    MEASURED  10 ns   (same func, same one syn run)
```

`my_main`'s 25 ns estimate combines measured frontier totals with an
estimated atomic span. Inspectable stateful hierarchy gets no standalone
measurement. Opaque `vhdl()` text starts at zero estimated width;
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
That call decouples its caller. This is the **absorbing** context that
cut-subtree collection carries down the hierarchy.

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

`CHECK_ADDED_LATENCY_CONTEXT` guards the lowering of locks. Before any
nonzero-clock VHDL is written, `CHECK_ADDED_LATENCY_CONTEXTS` checks the entire
table: every instance with registers of its own must have an absorbing context.
Diagnostics name the blocking caller and source location, including its
multi-cycle launch/capture path when present.

### From a clock goal to registers

*How many registers does each part get, and where do they go?* The
**pipelines** of a plan (`COLLECT_PLANNED_PIPELINES`) are its AUTO_PIPELINE
regions, its cut subtrees, and in those any tagged call that holds tagged calls
of its own. For every build, `AUTO_PIPELINE.PLAN_REGISTERS` decides how many
clocks each one takes, and the
[scheduler](AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule) places that many
registers: it gives each operator the stage it starts in, and splits some of
them over several stages. The sweep never picks a place for a register itself.

```
clock goal --> stage budget --> number of clocks --> schedule --> synthesis
               the period, its  what the budget      the best         |
               logic part       needs, within the    places for       |
               over the scales  constraints          that many        |
                  ^                                                   |
                  '------------ a missed goal raises a scale ---------'
```

With a budget of 10 ns, the running example takes two clocks:

```
        stage 0                 stage 1           stage 2
x --[ MULT 6 ][ ADD 4 ]--- R --[ acc 5 ]--- R --[ MULT 6 ][ ADD 4 ]-->
     mul_add 1, 10 ns                            mul_add 2, 10 ns
```

`acc` doesn't fit behind the first `mul_add`, so it is held until stage 1.
Behind it there is no room for the second MULT, which no register can split,
so the whole second call waits for stage 2.

**Stage budget.** Every pipeline's budget is the clock period. The plan's
`global_scale` and the pipeline's own `scale` divide what of it is left for logic:
the launch and setup of a stage stay as measured (`OperatorDelays.budget`).
`func_delay_scale[function]` instead makes the logic inside one function
slower; where several of the functions around an operator have one, the
largest counts. All of them start at 1, and only feedback from failing timing
raises them ([§3](#3-the-refinement-loop)).

**Number of clocks** (`PlannedPipeline.clocks_for`):

- `latency=N` gets N clocks, whatever the budget.
- Any other pipeline gets the clocks of its schedule for the budget. Here the
  operators' delays are
  [scaled to the function's own measurement](AUTO_PIPELINE_DESIGN.md#from-a-clock-goal-to-a-number-of-registers),
  because the sum of what they measured alone would ask for too many.
- A start (`start_latency=`, a hint, a remembered depth) is turned into the
  budget that gives that many clocks (`budget_for`), and both become the
  pipeline's `anchor`. From there a smaller budget never gets fewer clocks and
  a larger one never more.
- `max_latency=M` is the most a pipeline gets. A remembered depth from a lower
  goal is the least (`LATENCY_MEMORY_AP_FLOORS`, [§5](#5-latency-memory)).
- Regions that share a key at one goal have one `.latency`, so all get the
  largest number that one of them needs.

**Where they go.** `for_latency(N)` finds the schedule for N clocks with the
shortest longest stage. N clocks are N registers in a row, between N + 1
stages. What the scheduler can't change inside a pipeline is placed first: a
region, or a mini-sweep lock. Around it the schedule sees a `HeldPipeline`: the
clocks that its caller counts (none for an AUTO_PIPELINE call), the longest
path up to its first registers, and the longest one after its last.

**What is built is what was scheduled.** `_PLACE_PIPELINE` writes the schedule
into `TimingParams` and compares its clocks with `GET_TOTAL_LATENCY`. A
difference is an internal error, so no register can vanish or merge with
another unnoticed.

**After a miss, no build is repeated.** Feedback raises a scale. If every
pipeline would still get as many clocks as before, the plan's scale rises
further, to the nearest value that changes a number (`_NEAREST_SCALE`). A
region that was told to grow gets at least one clock more than it had. A trim
goes the other way: `trim_to = K` lowers `global_scale` to the nearest value
that leaves at most K of the registers that a plan may take away
(`PLAN_TRIMMABLE_CUTS`, without those of `latency=N`).

### Coarse sweeps

`--coarse` and the mini-sweeps don't plan for a goal: they build one instance
with more and more clocks until it meets the goal by itself
(`DO_COARSE_THROUGHPUT_SWEEP`). `_PLACE_COARSELY` gives the slowest pipeline
under that instance exactly the number asked for, and every other one as few as
keep up with it. A `latency=` or `max_latency=` limits its own call site. The
first number is what the slowest pipeline needs for the goal; `--start N` sets
it.

Without `--stop`, the sweep also ends at the number of clocks beyond which no
register shortens a stage, because every operator then has a stage of its own
or as many pieces as help. It prints `more than N clocks of latency shorten no
stage`. That is how the sweep of a MAIN without a clock goal ends.

`DO_THROUGHPUT_SWEEP` selects `--coarse` by itself for a single MAIN with no
target MHz, but only if `FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL`
holds for it. The operators of a MAIN without a goal are timed only then, as
the delay collection before a sweep covers MAINs with a goal. A stateful main
(Reg/Feedback, no AUTO_PIPELINE below) cannot take added latency, so it goes to
the planned sweep, with or without a `@pipeline_latency` child. That skips
goal-less mains, has no plan, and characterizes the design as written with one
synthesis run and zero added latency. Explicit `--coarse` on such a main raises
the same "No main functions are elligible for pipelining" error as the
multi-main selection.

### The placement trace

Every planned run writes `<out>/top/placement_trace.json` (schema 8), which says
where the registers of the design that it kept are. For each MAIN:

| Field | Contents |
|---|---|
| `pipelines` | each cut subtree, with its `realized_latency`, `cuts`, `scale` and `placements` |
| `auto_pipeline_regions` | the same for each region, which is planned apart from its MAIN, with its `key` and `constraint` |
| `locked_instances` | every mini-sweep lock: the clocks inside it, its input and output register banks, the strategy that chose them and its total latency. A lock that the final table doesn't have is an error |
| `mini_sweep_boundary_diagnostics` | the alias-only direct edges between locks, the minimum-cost input/output cover, and any edge ineligible because a no-I/O pragma applied. `excluded_instances` maps in-MAIN instances left combinational to their blocking caller and reason |
| `iterations` | the first two fields and the locks (`mini_sweep_locks`), as each iteration planned them |
| `attempted_physical_fingerprints` | one per different implementation that was planned |

A placement says what the schedule does other than starting an operator as
early as its inputs allow:

| Placement | Meaning |
|---|---|
| `hold:INSTANCE:S` | the submodule waits for stage S of the function that calls it |
| `split:INSTANCE:P` | the adder, compare or MUX spans P stages, with an equal part of its bits in each |
| `stages:INSTANCE:S` | the function has S stages, more than its operators need: the last ones hold only registers |

The trace, the generated VHDL, the mapped netlist and the timing report together
are the evidence for a claim about placement; a requested number of registers
alone is not.

The preserved
[`divider_gate_clean_baseline_critical_paths.json`](../src/tests/pypeline_tests/qor/divider_gate_clean_baseline_critical_paths.json)
records what an earlier planner reached on the gate-Divider design (commit
`c81ca31f`): its winning paths at 66-73 slices all contain the same pre-loop
divide-by-zero compare/select cone, and additional slices beyond the point where
that cone is isolated buy zero fmax. This is evidence for a mapping/fanout
effect, not evidence that the repeated step itself needs more cuts — see
[`DEVICE_MODELS_DESIGN.md`](DEVICE_MODELS_DESIGN.md) for the frozen
compare/select recipe matrix this motivated.

### Floor

*Which operator might limit this subtree?* A stage is at least as long as the
longest operator that no register can split (`LONGEST_WHOLE_OPERATORS`). Its
delay is the predicted minimum stage delay — reported with a blamed instance
**before any synthesis run**.

In the running example that is a MULT, with 6 ns: a 167 MHz estimated ceiling
above the 100 MHz goal. Predictions above the goal are suppressed. An `acc` of
20 ns would instead predict a 50 MHz ceiling below that goal and be reported as
the blamed instance. These estimates are diagnostic hypotheses, not timing
proof. Not looked at are regions and locked helpers, which have registers of
their own, and adjustable MCP wrappers: their cycle-normalized module delay
mixes controller timing with a launch/capture budget that the sweep can change.
Their endpoint-qualified timing drives MCP feedback separately.

Floors come in two strengths:

- **hard** — pure comb logic no register can ever land in (multiplies and
  other operators of one logic level, raw VHDL text leaves, comb trapped
  *inside* a stateful container between its registers), when its delay is
  measured. Estimated operators are soft, including blocked combinational
  helpers. The early report never declares the goal
  impossible from this model alone. The sweep stops at a hard floor
  (`AT_EVIDENCED_HARD_FLOOR`) only when a result lands in the floor's band
  *and* the measured failing path can run through the blamed operator: its
  containing function appears in an endpoint or netlist resource name
  (`FAILING_PATH_REACHES_SPAN`). Otherwise it needs the soft-floor evidence:
  measured delays and a repeated result
  ([why](#hard-floors-need-path-evidence)).
- **soft** (estimated delays, `state_regs`, `feedback_vars`, `fixed_latency`,
  `mux`) — a stateful
  module's delay is its estimated through-delay, which mixes paths that
  boundary registers CAN cut with internal ones they can't, so it is a
  rough hint, not a ceiling (wireguard's `append_auth_tag` once carried a
  measured 31.4 ns yet the design met 12.5 ns). A `mux` stays whole only
  where one measured delay stands for MUXes of every width
  (`SYN.GET_MUX_CACHE_KEY`), so it isn't measured for this one. The sweep only
  stops at a soft floor *empirically* (achieved fmax stuck there for
  consecutive iterations).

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
predicts a ~20 MHz soft floor, then sits at exactly 52.07 MHz while
`global_scale` doubles with every build.
`SWEEP.AT_PLATEAU` never consults the prediction. It stops with
`stopped_reason = "plateau"` when all of these hold:

- the last `PLATEAU_STREAK` (3) unmet results are flat within noise (max−min
  under 1% of the target, the same rule as `same_mhz_count`);
- the cut count grew from the first of those results to the current one;
- the current plan used measured delays (the soft-floor gate: fallback done,
  no measurable eligible estimates in play, or `prim` mode).

The window may span the measured-delay fallback, because a synthesized fmax
is real whichever model planned it. Structural experiments restart it
(`plan.plateau_window_start`): an AUTO_MULTI_CYCLE count change, a deeper
lock or a locked-hotspot boundary strategy. Floor stops are checked first, and the
unpipelinable/locked-hotspot stops fire sooner (one repeat), so the plateau
catches only what nothing more specific explains. When a soft floor below the
goal exists, the warning and the `TIMING NOT MET` reason name it as the
likely limit. In the example, iterations 1–3 (52.07 MHz each, cuts 3 → 13)
stop the sweep after 3 syn runs.

**So does a sweep that added registers stop improving.** Placement noise is
often larger than 1% of the target, and the scheduler can nearly always put
another register somewhere, so results that never get better need not be flat:
on the same design with a Yosys lacking `abc -fast`, builds went from 81.5 MHz
with 3 registers to 199 registers, between 74 and 82 MHz, up to the build limit.
`SWEEP.STOPPED_IMPROVING` also stops with `plateau` when none of the last
`PIPELINE_GIVE_UP_AFTER` (4, `--pipeline_give_up_after`; 0 = off) builds beat
the best result before them, the current one has more registers than that best,
no result in the window met, and delays are measured. It uses the window above,
and a decision that reused an earlier build's measurement is not a build. With
a count of 3, a float32 multiply-add at 200 MHz through OpenXC7 would have
stopped at 7 builds (98, 102, 113, 195, 146, 177, 150 MHz); its 8th met.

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
`AUTO_PIPELINE.COPY_TIMING_PARAMS_LOOKUP`, which copies where each instance has
registers and shares its `Logic`. A region retry resets its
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
a module without a delay is no candidate for blame, so selection walks the plan's
subtrees and tag regions directly. Later fallback measurement reuses
these results. Minimality probes reuse previously measured candidate points;
they establish a bounded search result, not an exhaustive optimum.

A lock stores each descendant's timing parameters relative to the helper root
(`AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE`): split leaves, held submodules, empty
stages and register flags. Applying it replays that measured interior
directly (`AUTO_PIPELINE.RESTORE_CONCRETE_PIPELINE`): scheduling its number of
clocks again with a refreshed delay model could silently build a different
implementation. A model
mismatch is reported without changing the concrete lock. Input/output boundary
policies remain independent. The lock also keeps the longest paths up to its first
registers and after its last (`input_ns`, `output_ns`), which the schedule of the
logic around it starts from.

Compatible concrete locks carry across re-elaboration. The key is the owning
MAIN, the canonical function, the goal and the measured subtree delay model
(`SUBTREE_MODEL_FINGERPRINT`: each descendant function's wire types, and each
operator's delay, estimate flag and delay components); descendants are measured with
the same rules before minimizing and again before matching, so both sides of the key
see the same model. The delays of the functions around the operators aren't in it: a
build estimates one, or takes it from an earlier run of the same inputs, and the
mini-sweep leaves such a run of its helper in the store. A carried lock obeys the mini-sweep's own rules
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
hotspot (`PATH_INSIDE_LOCK`), no boundary register can split the path, and
boundary-only experiments are skipped. The interior met the goal alone but not in
the whole design, so `DEEPEN_LOCK` locks the helper again with as many more clocks
as it takes to shorten its longest stage, in every instance that shares the lock
(`refine(deeper lock F)`). Only when no register shortens that stage does the sweep
stop there. The stop describes a search limitation; it does not prove the target
impossible.

### Plan

`MainSweepPlan` (one per MAIN with a target MHz) holds the sweep's
per-main state. For the running example, mid-sweep after one failed
iteration that was attributed to `mul_add`, the plan would look like:

```python
MainSweepPlan(
  main_inst        = "my_main",
  target_mhz       = 100.0,
  subtrees         = ["my_main"],            # cut subtree roots
  regions          = [],                     # AUTO_PIPELINE regions, and the rest
  pipelines        = [PlannedPipeline("my_main", realized=2, cuts=2, scale=1.0)],
  whole_operators  = {"my_main": (MULT 6 ns, MULT 6 ns)},  # floor: longest, hard one
  # learned calibration, per-func where attribution allows:
  func_delay_scale = {"mul_add": 1.21},      # densify: delays inside mul_add now
                                             #  cost 1.21x stage budget
  global_scale     = 1.0,                    # divides the budgets' part for logic
  trim_to          = None,                   # trim: at most this many registers next
  locked           = {},                     # inst -> fixed interior
                                             #  + independently chosen I/O banks
  met_timing       = False,
  built_cuts       = 2,                      # what a new plan must differ from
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
      "action": "densify(mul_add x1.21)", "run": 1, "index": 0},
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

Only MAINs implicated by failing timing evidence are planned again.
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
concrete lock, a deeper one or a boundary policy) is not counted as
stagnant until that candidate has been synthesized, so the broad measured
fallback does not run ahead of it. Densify and global-scale feedback, which rely
on the delay model, still trigger the fallback.
Planning attempts and synthesis observations are therefore different counts.

```
                 +--------------------------------------------+
                 | place the locked helpers (APPLY_LOCKS)      |
                 | decide the clocks of every pipeline and     |
                 | schedule its registers (PLAN_REGISTERS)     |
                 | write VHDL                                  |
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
          |                    new or deeper lock, boundary policy or MCP repair;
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
   at estimated hard limit? / soft limit + stagnant? --> stop, keep best (timing failure)
          |
   fmax flat 3x (1% of target) while cuts grew, delays measured?
   or no result beat an earlier one for --pipeline_give_up_after builds?
          |-- yes --> stop(plateau), warn (blame soft floor if any), keep best
          |
   attribute critical path to a function (approximate; only this MAIN's
   names -- a path it only crosses never gets here, see above)
          |
   hotspot found:   func_delay_scale[hotspot] *= target/achieved  -> replan
                    (inside a region: at least one clock more for the region)
   same hotspot 2x: isolated mini-sweep, lock eligible instances in this MAIN
                    (the isolated probe measures that helper itself; also
                    inside an uncapped start_latency= region, never inside a
                    latency= / max_latency= one)
   hotspot locked:  both endpoints strictly inside the lock -> lock it deeper,
                    stop honestly if no register shortens its longest stage;
                    otherwise try bounded boundary policies
   hotspot cannot be auto-pipelined (no eligible in-MAIN instance, state regs,
   or nothing matched and every cell of the path here is in such logic):
                    rescale once (boundary registers may cut its IO paths),
                    then if fmax stagnates stop and tell the user PLAINLY:
                    "critical path is in function F, which cannot be
                    auto-pipelined (reason) - restructure F or lower the goal"
   no attribution:  global_scale *= target/achieved               -> replan
                    (a replan that would build the same numbers of registers
                    raises the scale to the nearest one that changes a number)
          |
   fmax stagnant (within 1% of target, twice) or out of ideas,
   estimates in play -> MEASURE_DELAYS eligible combinational functions (once), keep going
          |
   iteration cap (12) -> stop with warning, keep best result
```

Trimming can test removing the last optional cut, including around an already
pipelined helper. A trim sets `trim_to`, the most registers the plan may keep of
those it can take away. With `trim_to = 0`, only what nothing can take away
remains: locked helpers, `latency=N` regions at their required counts and
`@pipeline_latency` calls. A failing cut count is comparable only under the
same helper lock and boundary policy. Installing a concrete lock or selecting
its boundary banks clears that bound before the next measured implementation.
The bound and trim count both exclude fixed latency region cuts
(`PLAN_TRIMMABLE_CUTS`). A failed probe restores the actual previously passing
implementation. `trim_to` holds for one build: `PLAN_REGISTERS` clears it. A
concurrent MCP count repair then builds the trimmed registers again, and a
failing path in the plan itself raises the scale that the trim found.
A new concrete helper lock, a deeper one or a boundary refinement discovered
during a failed trim also gets tested before restoration; the passing snapshot
remains available if that candidate fails. Discovering a lock alone is not
evidence it was built.

**Escalation ladder for a stuck hotspot** — ordered to prefer a measured,
compact repeated-helper solution before global densification skips past it:

1. densify cuts in the attributed func (`func_delay_scale`) — replan;
2. still attributed to the same helper on the next full-design result →
   isolated **mini-sweep**: measure
   relevant estimated descendants and the hotspot, within the existing fully
   combinational measurement frontier (the coarse initial
   guess is the number of clocks that the delays ask for — an inflated estimate would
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
   `PLAN_REGISTERS` then takes from the lock (`_TAKE_HELD_REGION`). A region group is one key at one
   goal (`AUTO.AUTO_PIPELINE_BINDING`), so its other members are always in this MAIN
   or a peer. Its region-wide growth only
   places more registers by the same delay model, which can be far from the real
   paths (see History: *start_latency regions and mini-sweeps*). After the
   lock, `RESET_REGION_CALIBRATION_AFTER_LOCK` plans the rest of the region
   from the clock period;
3. locked, but still on the critical path → a deeper lock if the path runs
   between the helper's own registers (`DEEPEN_LOCK`), the next boundary policy
   if it doesn't ([Concrete hotspot locks](#concrete-hotspot-locks)). When
   neither is left and fmax stands still, stop with `locked_hotspot_limit`;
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

Every build starts from zero clocks: the loop places the registers of the whole
plan again, synthesizes, and adjusts;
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
2. the names of the functions that the plan's subtrees and regions call
   (`_PIPELINED_FUNCTIONS`: those with a delay; a locked or stateful one stands
   for everything it calls) are substring-matched, as *fragments*, against the
   report's register/netlist names (generated `REG_STAGEn_<wire>` FF names survive
   synthesis well) and ranked **by depth, not by name length** (`SWEEP.
   RANK_PATH_FUNC_CANDIDATES`): a candidate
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
stage budget applied to badly inflated estimated delays can "meet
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
[sweep]   chacha20_pipeline_shared: 19 slice(s) total (20 pipeline stages:
             comb regions separated by those slices)
[sweep]     chacha_shared_pipeline: 19 clk(s) deep x 1 instance(s) = 19 stage(s)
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
  far off. So does a sweep whose added registers have not beaten an earlier
  result for `--pipeline_give_up_after` builds;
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
  `APPLY_LOCKS`, `AUTO_PIPELINE.PLAN_REGISTERS` gives each constrained
  call site its register count along with the rest of the plan
  ([§2](#from-a-clock-goal-to-registers)). `ENFORCE_AUTO_PIPELINE_REGIONS` does it
  for those of MAINs without a plan, which get their `latency=` or start, or no
  register. `AUTO_PIPELINE.REGION_FOR_HOTSPOT` /
  `AUTO_PIPELINE_REGION_FEEDBACK` turn a hotspot inside a region into a region
  count change of at least one clock. At a cap, the same count is scheduled once
  more with the hotspot weighted heavier (`rebalance_auto_pipeline`), then
  `STOP_AT_AUTO_PIPELINE_LATENCY_LIMIT` stops. A
  repeated helper inside an uncapped `start_latency=` region gets the
  mini-sweep on its second consecutive attribution, as an untagged call site
  would (`TRY_HOTSPOT_MINISWEEP`).
  FSM-owned constrained regions restore their recorded concrete placement on
  every enforcement pass. Hotspot feedback leaves their count and boundaries
  fixed; only AUTO_FSM rescheduling chooses a different implementation.
  `PLAN_TOTAL_CUTS` / `PLAN_TRIMMABLE_CUTS` / `PLAN_PLACEMENT_FINGERPRINT` (here)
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
  ([PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md#global-instances-instf-fifot)). A
  [split instance](PY_TO_LOGIC_DESIGN.md#split-instances) has one for each part, and its links
  are async global FIFOs;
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
- **Async global FIFOs.** An async FIFO's hardware is one `clk_cross` instance for each of
  its streams, labeled with its crossing's name in the top level (`FIFO_CROSSINGS`, every
  `decl.crossings`; `<key>_FIFO` for a `Fifo[T]`), not one of its MAINs.
  `GET_MAIN_INSTS_FOR_PATH_REPORT` checks it before the instance MAINs: a path with both
  ends inside it (`SYN.PATH_ENDS_IN_INSTANCE`) goes to `FIFO_CROSSING_MAINS_FOR_PATH`:
  of the MAINs that write and read the crossing, the one whose clock is the path's group, or
  both without a path group. After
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
schedulers by root and intervals by both endpoints within a report. Advice is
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
So is any child, tagged or not, with registers of its own from the compiler:
IO registers, a split leaf, a held submodule or an empty stage
(`TimingParams.IS_EMPTY` is false). The graph traverses a
zero-cut wrapper and treats a tagged child with missing timing parameters
as a barrier. Forward and reverse
reachability identify the measured interval, including represented route
branches and reconvergence. Its record lists only the barriers and unresolved
inputs that touch the trace. The graph proves a cut only for registers at the
outputs of an instance, because bit-level path alignment inside an operator is
unknown. Leaf nodes use their measured combinational component
when available. Ordered measured-path steps fill an unpriced leaf only when
every logic increment has one instance owner, the complete step total
reconciles, and unassigned and routing delay are zero; otherwise that leaf
remains unpriced. Latest arrivals propagate through every represented parallel
route and reconvergence. If a represented route has an unpriced leaf, the
report keeps known arrivals but marks the full route estimate unavailable. The
[scheduler](AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule) gives per-stage
whole-root estimates, including launch/setup overhead: it schedules the function
around the path for the path's goal, as AUTO_PIPELINE would, from the delays
that are already cached (`run_tool=False`).
A separate
measured-path-only estimate is available when ordered steps, unique instance
attribution, zero unassigned and routing delay, and complete overhead
accounting reconcile; otherwise it names why the estimate is unavailable.
The outputs that the compiler can register (`_TIMING_GRAPH_CUT_CANDIDATES`) are
searched as one-cycle cut surfaces: every represented route crosses one selected output, and the cut surfaces are
ranked by lowest predicted worst stage, then by fewest registered outputs.
`TIMING_GRAPH_BEST_SINGLE_STAGE_CUTSET` never tries combinations of outputs,
which would double with every parallel lane: a surface's worst stage is the
largest of its nodes' own, so a binary search over those values finds the
lowest limit that still allows a cut, and a minimum cut (`_MINIMUM_CUT_SOURCE_SIDE`)
picks the fewest outputs under it. `_SINGLE_CROSSING_CUT_ARCS` makes going back
across the cut impossible, so no route crosses twice. The graph also evaluates the
outputs that the schedule registers on the interval (`_SCHEDULED_REGISTERS`) and
ranks candidates that meet the target first, then by
fewest added cycles and lowest predicted worst stage. If the schedule has both
ends of the interval in one stage, the surface with the fewest outputs
(`TIMING_GRAPH_MINIMUM_CUTSET`) is ranked in its place. If no candidate meets the
target, it uses added cycles and worst stage. A placement set whose routes cross
different numbers of boundaries is marked for alignment review and does not
receive a timing-pass verdict. Related
data and control inputs remain visible beside each cut. If the measured root
can't take registers, or has no delay, but its graph contains one usable AUTO_PIPELINE
region (or nested regions under one), that region can become the root that is scheduled.
The report retains the full measured root and labels the local analysis scope;
its stage estimate does not price logic around the region. When all
represented route costs are available, a separate measured-interval estimate
prices the candidate placements over the full interval. An operator that the
schedule splits is listed with its stage and bit boundaries (`bit_internal`) but is
not part of the graph cut proof. The graph does not model bit-level dependencies
inside operations ([limits](#limits-of-the-timing-advice)). A possible path that no transfer takes is reported at a MUX that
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
- `<out_dir>/latency_memory.json` uses schema 3, with independently reusable
  `pieces`. A verified piece replaces its `(digest, goal)` variant; other variants
  and failed MAINs' old records remain available.
- With `--syn_cache DIR`, each piece also goes into
  `DIR/latency/v3/<tool>/<part>/<kind>/<sha256(key)[:16]>.json`. Entries are keyed by
  digest and goal, bounded to 16 variants per piece file. The part directory uses
  `SYN.PART_CACHE_DIR_NAME` for filesystem safety.
- Store entries are independent of out_dir. WireGuard's 60 MHz directory can seed
  its 85 MHz directory, and designs sharing a library piece can share that record.
  Without a store, only the same out_dir's previous record is read.
- Memory of an older schema (the `latency/v1` and `latency/v2` directories of a
  store) is ignored, since other rules placed its registers. Cache invalidation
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
| `--coarse` | single-instance [coarse sweep](#coarse-sweeps) only (latency grown from timing reports); auto-selected for a single main with no target MHz **that can take added latency** (`FUNC_HAS_HIER_ALLOWING_ADDED_LATENCY_TO_RAW_VHDL`). A single stateful/unsliceable goal-less main is not coarse swept: the planned sweep characterizes it as written with one synthesis run and zero added latency. Explicit `--coarse` on such a main is a clear "No main functions are elligible for pipelining" error |
| `--start N` / `--stop N` / `--sweep` | coarse sweep controls (start latency, stop latency, +1 stepping). Without `--stop`, the sweep ends where another register shortens no stage |
| `--pipeline_min_effort N` | extra full-design syn iterations allowed to reduce stages after timing is met (default 2; 0 = accept the first met result, fastest but possibly over-pipelined); no effect with `--no_sweep` |
| `--pipeline_give_up_after N` | planned sweep, goal unmet: give up after N builds in a row that added registers without beating the best clock before them (default 4; 0 = leave it to the other stops and the 12-build limit); no effect with `--coarse` or `--no_sweep` |
| `--no_sweep` | write the sweep's first planned guess as final VHDL and stop -- zero sweep synthesis iterations, timing NOT verified. Works with both the default planned sweep and `--coarse`. |
| `--latency_hints FILE` | starting latencies for AUTO_PIPELINE / AUTO_MULTI_CYCLE tags, by tag key (repeatable; a later file wins; latency memory from the current goal wins over hints, and a deeper hint starts above a lower-goal floor). See [§5](#5-latency-memory) |
| `--no_latency_memory` | neither use nor update the latency memory (§5); `latency_profile.json` is still written |

## 7. Tests

[`added_latency_context_test.py`](../src/tests/pypeline_tests/inst/added_latency_context_test.py)
uses an elaborated two-MAIN design and synthetic delays to check per-MAIN locks,
all boundary strategies, fixed/auto MCP stage-zero interiors, caller-context
guards, renamed seeding, and the untagged-bridge gap.
[`minisweep_lock_test.py`](../src/tests/pypeline_tests/inst/minisweep_lock_test.py)
covers the boundary banks that locked helpers share, on synthetic hierarchies, and
a lock that gets deeper, on a scripted sweep.
[`cut_advice_test.py`](../src/tests/pypeline_tests/inst/cut_advice_test.py) covers the
registers that the timing advice takes from a schedule.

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
| `coarse_sweep_test.py` (build_report_pyrtl) | a MAIN without a clock goal: the sweep that a build selects by itself ends where another register shortens no stage, `--start 3 --stop 3` builds exactly 3, and `--coarse` builds every number up to `--stop` |
| `sweep_floor_detect_test.py` (build_report_device_models, sky130, 100 MHz; its unregistered `--syn_tool pyrtl` mode uses 50 MHz) | unreachable goal: floor predicted & blamed up front, sweep stops within `MAX_FULL_SYN_RUNS` syn runs with `plateau` (or `no_realized_change` on sky130 under plain `abc`) in `sweep_history.json`, results written with the kept build's timing report named, then `TIMING NOT MET` + non-zero exit |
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
no-cut-growth, short, met, or incomplete windows never stop. It also pins
`STOPPED_IMPROVING` (the plain-`abc` trace stops; reused measurements and met
results don't count; the default count lets the float32 build above go on) and
runs one scripted sweep that gives up after the `--pipeline_give_up_after` count.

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

Gaps in the timing models of all tools are collected in
[#352](https://github.com/JulianKemmerer/PipelineC/discussions/352), the scheduler's in
[Limits of the scheduler](AUTO_PIPELINE_DESIGN.md#limits-of-the-scheduler).

### Limits of the timing advice

[Timing-path advice](#4-feature-specific-feedback-in-the-loop) has a read-only
hierarchy graph, latest-arrival estimates over represented parallel routes, and
ranked legal instance-output cut surfaces. Its graph uses isolated
combinational components where available and measured data steps only when
unique ownership, complete step totals and zero unassigned/routing delay
reconcile; a missing cost on any represented route makes the full graph
estimate unavailable. The registers of the schedule for the path's goal are also
priced over the graph, and candidates are ranked by target attainment, added
cycles and worst stage. Related input ports stay visible for alignment review.

- **No cuts inside operators.** The graph cannot
  express bit-level operation dependencies, so an operator that the schedule splits is
  listed without a proof.
- **It doesn't know in which stage an operator is.** A path from one stage of a
  pipelined function to the next may therefore have a route with a register between two
  operators, in front of a held submodule, and that route counts as logic. Treating held
  submodules as barriers would be worse: many real paths start at exactly that register
  and run on through the submodule.
- **No edge into a register,** so
  that a register's old value never counts as this cycle's logic. A path that
  ends at a declared `Reg` therefore has no route in it and gets no cut
  suggestion, also when the functions before that register could be cut
  ([next section](#no-cut-suggestion-between-registers-that-the-designer-wrote)).
- **Hints, not proofs.** A possible path that no transfer takes is
  only a designer-review hint; memory requests, state updates and protocol
  alignment are not inferred. It finds only a register whose other choice is a
  live value: a state register chosen between constants gets no hint, and neither
  does a path made only of valid and ready logic.

### No cut suggestion between registers that the designer wrote

The timing report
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
- **What stops it.** The graph has no edge into a register
  ([above](#limits-of-the-timing-advice)), so
  `TIMING_GRAPH_INTERVAL` finds no route that ends at one. `ANALYZE_TIMING_EVIDENCE` also
  takes the places for a cut from a schedule (`PipelineScheduler`), which it makes only for
  functions that the compiler can pipeline.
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
(`src/SWEEP.py`) instead places registers by the measured delays of the
operators, starts from a
measurement-frontier-calibrated fewest-stages guess, and adds stages only
from synthesis feedback — typically far fewer syn runs, and a hard non-zero
exit on unmet timing rather than a silent pass. See §1's vocabulary table
for the terms this introduced. Its first planner still picked positions for
registers, on one axis of delay per subtree;
[a schedule replaced it](AUTO_PIPELINE_DESIGN.md#why-a-schedule-and-not-cut-positions).

### Mux select-fanout cliff

The select of a wide MUX drives every bit of it, and a register can't make that
load smaller. Two things follow, both measured on `soft_shift_rot` (sky130, real
liberty STA) with the planner that picked positions for registers:

- **A register that deepens nothing can cost a lot.** `GET_PIPELINE_MAP`
  schedules a shared downstream consumer by the max of its inputs' readiness, so
  a register on a select bus beside an already-registered, wider sibling adds no
  pipeline depth ([`AUTO_PIPELINE_DESIGN.md` §2](AUTO_PIPELINE_DESIGN.md#2-how-pipelines-physically-form)).
  A 7-cut plan with one measured 105.95 MHz with 4 max-capacitance violations;
  without it, 252.13 MHz at 6 cuts with none. The scheduler can't build such a
  register, because it chooses the stage of an operator and not a register.
- **A MUX in two halves has half the load.** Splitting the remaining wide selected
  banks as well reached 377.41 MHz, against 317.36 MHz at 8 cuts for the best that
  more registers alone gave, with fewer register banks. The scheduler splits a MUX
  like an adder, where the tool's delays show that a narrower one is faster
  ([`AUTO_PIPELINE_DESIGN.md` §9](AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule)).

### Divider acceptance and the 48-slice intermediate level

The divider meets its QoR target without any divider-specific naming rule,
exact-cut search, public slice cap, or required stage-sized helper function. The
acceptance record,
[`divider_qor_acceptance.json`](../src/tests/pypeline_tests/qor/divider_qor_acceptance.json),
tracked from [`pypeline_TESTS.md`](pypeline_TESTS.md#related), was taken with the
planner that picked positions for registers. The useful pipeline depths are
structural: one register per loop iteration gives 32 slices, two give 64, and a real
intermediate level exists at 48. There three stages hold two iterations: a subtract
with half of its MUX, the other half with the next subtract, then that one's MUX.

Sweeps of the arithmetic divider on sky130 (model v4), each checked by mapping its
final VHDL again and by 141 vectors in GHDL:

| Goal, MHz | Previous planner: slices, MHz | Scheduler: slices, MHz |
|---|---|---|
| 135.5 | 31, 148.64 | 32, 169.57 |
| 143 | 32, 152.96 | 32, 169.57 |
| 180 | 72, 190.74 | 48, 212.65 |
| 210 | 96, 258.67 | 48, 212.65 |

The two halves of a MUX matter at 48 slices: schedules that kept every MUX whole
reached 194.5 MHz there. Each half's select drives half as many bits
([above](#mux-select-fanout-cliff)).

A subtract is split into equal pieces although an isolated one says otherwise.
Measured at 48 slices with the previous planner: an isolated per-leaf model ranks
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

The planner of that time laid out helpers written in series on a shared struct one
after another, whatever their per-field dataflow. ChaCha's `block_step` calls
8 quarter rounds on the whole 16-word state, but every word passes through
only 2 of them. Measured with Vivado 2019.2 on xc7a200tffg1156-2:
- an isolated quarter round is 8.5 ns;
- a whole `block_step` is only 15.8 ns.

Its evenly spaced cuts therefore landed out of phase with the round boundaries:
- At 24 and at 33 cuts, the shared 70 MHz build kept the *same* failing
  15.88 ns quarter-round-to-quarter-round path.
- Own paths first met at 50 cuts (the private builds settled at 46).

The scheduler follows struct fields one by one and gives the same ChaCha one
round per stage, 19 clocks at 80 MHz, without a mini-sweep. Still, only a
mini-sweep measures a helper's real paths, so a hint must not rule it out.

The isolated mini-sweep measures real paths. On the same part at 80 MHz,
before the hint, it locked `block_step` at 1 cut with 9 shared output banks:
ChaCha 20 clks in 5 iterations.

A chain of six such steps in miniature, on sky130 at 120 MHz with the same
planner, showed what the rule cost:
- with the old rule, `start_latency=1` grew to 31 cuts and trimmed to 22, in
  5 syntheses;
- the untagged call site locked `step` and ended at 11 in 3;
- allowing mini-sweeps inside start-only regions recovered that same 11-clock
  implementation for the hinted call site.

The scheduler finds those 11 clocks in its first whole-design build. A chain only
needs a mini-sweep where the delays are wrong, so `auto_pipeline_region_minisweep_test`
runs with a delay cache whose logic is 8 times too fast. It permits five
whole-design checks, including two optional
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
through wrappers. `region_root_minisweep_design.py`, then a chain of six steps, with a
reset pin (sky130, 120 MHz, the compiler at `9fbd5d9f`) grew the directly tagged
region to 1583 cuts before trimming to 719, where the wrapper's mini-sweep
locked the function inside at 26.

A root now takes the same mini-sweep as an interior helper, and its lock is
the region's pipeline (`AUTO_PIPELINE._TAKE_HELD_REGION`).
`region_root_minisweep_test` checks, also with too fast delays, that the direct tag
and the wrapper reach the same depth, and on Vivado the Poly1305 body probe tagged directly
(`qor/poly1305/body.py -D HELPER=0`, 80 MHz) matches its helper variant:
7 slices in 3 whole-design syntheses. A path inside an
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
