# Manual timing feedback planning

PypelineC should explain each synthesis result and **suggest where a
register could shorten the critical path**. Use the synthesis report to
locate the problem, the compiler's circuit graph to find places to split
the work, and component timing estimates to judge which split could help.

The reports belong in the ordinary `pypelinec` build. One timing path is
enough to start. The examples use [saved CPU builds](cpu_planning.md#standard-compiler-estimates)
and illustrative designs. The examples below describe the intended workflow.
The [user guide](README.md) documents the available command and reports.
The [synthesis design](SYN_DESIGN.md#timing-evidence-sidecars) covers the
implemented evidence and the limits of source and register attribution.
A graph-supported MUX candidate still needs the designer to verify the held
value and the selector. Precise bit-level splits and protocol equivalence
remain outside the verified advice.

## Table of Contents

- [What the user sees during a build](#what-the-user-sees-during-a-build)
  - [Multiple clock domains](#multiple-clock-domains)
- [Explain a single critical path](#explain-a-single-critical-path)
  - [Where to look in the source](#where-to-look-in-the-source)
  - [When synthesis has changed the names](#when-synthesis-has-changed-the-names)
- [Suggest where to add a register](#suggest-where-to-add-a-register)
  - [Identify the functions sharing a cycle](#identify-the-functions-sharing-a-cycle)
  - [Estimate the effect of a cut](#estimate-the-effect-of-a-cut)
  - [Find candidates in the circuit graph](#find-candidates-in-the-circuit-graph)
  - [Handle state and bypasses](#handle-state-and-bypasses)
  - [Show existing register boundaries](#show-existing-register-boundaries)
- [What the saved builds establish](#what-the-saved-builds-establish)
- [What the CPU search showed](#what-the-cpu-search-showed)
- [Share timing evidence with the compiler](#share-timing-evidence-with-the-compiler)
  - [Backend scope](#backend-scope)
  - [Proposed SYN.py contract](#proposed-synpy-contract)
- [Compiler integration](#compiler-integration)

## What the user sees during a build

Some sweep warnings already print `START` and `END` when a MAIN or function
cannot be pipelined. Other runs print only a frequency, a delay and a link to
the history. Use a common path explanation wherever a timing result becomes
available. Keep the sweep's explanation of what it tried and why it stopped.

An ordinary build would produce three kinds of feedback.

- **Console** — print the critical path for each clock that misses its design
  target, as soon as the run finishes. Identify the design or function being
  measured. For passing runs, print the result and where to find the files.
- **Files** — for each run, write a readable `.timing.log` and a versioned
  `.timing.json` beside the synthesis log, including for passes. A designer
  removing a register needs the passing path as a starting point.
- **End of build** — link to the reports for the implementation the compiler
  kept. When a failed trial causes the sweep to restore a previous result,
  the last report and the selected report can differ.

For example, a user could control console verbosity with one option.

```sh
./src/pypelinec design.py --out_dir build
./src/pypelinec design.py --out_dir build --timing_console all
./src/pypelinec design.py --out_dir build --timing_console off
```

The choices are `misses` (default), `all` and `off`. They control the
extra path text. Both files are available in all three modes. `all` includes
isolated measurements. Label the artificial constraint used to characterize
a component so that it cannot be mistaken for a failed design goal.

Keep the field order, units, precision and path order stable for a plain
diff. Put identifiers that vary per run in their own fields. Store source
paths relative to the project in JSON and record the base for resolving them.

### Multiple clock domains

Report each constrained clock under its own name and target. For example,
a run with one passing clock and one miss could print this summary and
expand the failing path below it.

```text
Timing report: whole design
  * clk_125p0_eth_rx   125 MHz    8.000 ns cycle    met by 0.310 ns
  * clk_100p0          100 MHz   10.000 ns cycle    late by 1.200 ns
```

- Use the same clock and goal lookup as the build
  (`SYN.GET_CLK_TO_MHZ_AND_CONSTRAINTS_PATH` and `GET_TARGET_MHZ`). Preserve
  both the constrained name and the tool's clock net. Two domains can have
  identical frequencies. Require an unambiguous mapping before assigning
  a target or advising a change. Show an absent result as unreported.
- Retain the launch and capture clocks, check type, edges and actual timing
  requirement when available. For a multi-cycle path show the allowed cycles
  and the check's slack. A per-cycle estimate is a separate value. Keep
  setup and hold checks distinct. Use the reported slack when present and
  label margins derived from a frequency estimate.
- For a timed path between clocks, show both clocks and the tool's explicit
  relationship or requirement. Keep asynchronous, unconstrained and unknown
  relationships separate from same-clock results. Stop cut suggestions at
  domain crossings. A path inside one side of a FIFO can still miss that
  side's target. A path through several MAINs can stay on a single clock.
- Resolve each instance using its own clock and measured pipeline variant.
  Two uses of the same function can have different depths. Keep isolated
  test clocks separate from both owners' design goals.

## Explain a single critical path

The Arty example uses Vivado 2019.2 synthesis for xc7a100tcsg324-1 at
100 MHz. The pico-ice example uses Open Tools for ICE40UP5K-SG48 at 12 MHz
with seed 1. Source lines refer to the saved builds. The sketches abbreviate
long endpoint names with `…`. Print the complete backend paths directly
after `Start` and `End` in the actual report.

### Where to look in the source

The Arty FSM trial `TRY_FSM_MEM_IN` added a register to the memory request.
The critical path still reaches the RAM enable from the calculation.

```text
Timing report: whole design
Clock: 100 MHz, clk_100p0
Cycle duration: 10.000 ns
Arrived late: 1.994 ns

Start: soc_main_0CLK_29c29025/…/decoded_reg[opcode][4]/C
  * Register: bit 4 of decoded.opcode
  * Core instance: include/pypeline/riscv/multi_cycle.py:381
Logic path:
  * Subtraction: include/pypeline/riscv/rv32i.py:394
    difference = left_ext - right_ext
End: soc_main_0CLK_29c29025/…/ram_mem_reg_0_0/ENARDEN
  * Data memory enable (RAMB36E1, port A)
  * Memory request: include/pypeline/riscv/fsm_core.py:293
  * The enable controls whether this port acts on the clock edge.
Where to look next:
  * No register separates the subtraction from the memory enable here.
  * Check which result feeds the enable logic.
```

Use a path that opens from the build's working directory in terminals such
as VS Code. Print `path/to/file.py:line` or `path/to/file.py:line:column`
with no trailing punctuation. Use an absolute path when a relative path
would be ambiguous. Use one-based editor positions, converting zero-based
columns from compiler metadata when reliable. A bare basename can lead to
the wrong file. Give the nearest user call site above generated code and
retain the definition, generated instance and full span in JSON.

Show a source expression only from the matching build. The example shortens
the typed assignment. Decode a pin using the tool, primitive and pin together.
Keep the original spelling when the role is uncertain.

### When synthesis has changed the names

```text
Timing report: whole design
Clock: 12 MHz, clk_12p0
Estimated maximum: 16.60 MHz (met)

Start: power_on_reset_0clk_e2ec40d7.reg_comb_s1_SB_DFF_Q_DFFLC.O
  * Power-on reset
End: …left_SB_DFFESR_Q_D_SB_LUT4_O_LC.CEN
  * Clock enable: controls whether the register loads a new value
  * Name matches logic at include/pypeline/operators/soft_cmp.py:431
  * Original register unknown
```

A packed cell can inherit an input's name. Here the pin identifies the
enable, while the source match only explains the surviving name. If the
tool supplies only frequency, show that result and indicate that endpoint
information is unavailable.

## Suggest where to add a register

### Identify the functions sharing a cycle

List the functions and operations in signal order, with the call site for
each instance. Where the backend gives ordered steps and the mapping is
specific enough, show the delay attributable to each. This illustrative
example has two functions in series.

```text
Logic path: 11.000 ns of data delay
  * subtract_offset   6.000 ns   filter.py:42
    delta = sample - offset
  * add_bias          4.000 ns   filter.py:43
    result = delta + bias
  * Other delay       1.000 ns   endpoints and wiring between functions
```

Use the backend's data path increments or arrival differences. Attribute
each step once to the most specific supported instance. Keep boundary
wiring, shared cells and uncertain steps separate. Show repeated visits in
path order. Exclude clock distribution and setup from the data total, and
reconcile the sum to the tool's precision. When a name survives only on a
few cells, identify those steps without claiming the full function delay.
If the ordering or split is unknown, omit the unsupported numbers. A set of
resource names alone gives neither order nor duration.

### Estimate the effect of a cut

Use existing isolated timing runs to answer **which operations could fit
in separate cycles?** The following example continues the illustrative
path above. The component measurements include their own test registers.
The stage predictions also account for surrounding logic on the design path.

```text
Clock: 100 MHz, clk_100p0
Cycle duration: 10.000 ns
Measured in isolation:
  * subtract_offset   6.400 ns
  * add_bias          4.500 ns
Suggested cut: register delta after subtract_offset at filter.py:42
  * Each function fits by itself. Together they miss the target.
  * Estimated stages: 6.900 ns, then 5.200 ns
  * Cost: one extra cycle. Delay bias and valid by one cycle too.
```

If a single calculation already exceeds the cycle budget, look for a
legal split inside it. For example, an isolated function with a matching
slow path could give this guidance.

```text
Clock budget: 10.000 ns
Measured in isolation: 12.000 ns through calculate at filter.py:60
Suggested cut: inside calculate after the multiply at filter.py:65
  * An output register would leave the whole calculation in one cycle.
```

Match the part or model, function variant, widths, existing cuts and
relevant ports or internal stage. A standalone worst path may use different
ports. Give the source of each number in JSON, including cached measurements
and composed estimates. Use combinational components when available and
charge launch and setup once per predicted stage. Never subtract a standalone
delay from a whole-design delay to infer the rest of the path. Omit stage
numbers when the model cannot price the proposed split.

### Find candidates in the circuit graph

Generate suggestions from the same graph and timing information used for
automatic pipelining. The report should be able to propose a cut even when
the user has yet to choose one.

1. **Locate the interval.** Resolve launch, capture and any intermediate
   matches in the measured configuration. Use `AUTO_PIPELINE.GET_PIPELINE_MAP`
   and register lifetimes to identify existing stages. Follow
   `Logic.wire_drives` from the launch and `wire_driven_by` from the capture
   through connected instance ports. Intersect the reachable logic within
   the cycle. Include select, enable and ready paths. Stop at state, memory
   and clock boundaries. A name match to an enclosing instance is only a
   starting point. [Pipeline stages](AUTO_PIPELINE_DESIGN.md#3-pipeline-stages-and-register-lifetimes)
2. **Find places to split the work.** Within eligible subtrees reuse
   `SWEEP.BUILD_SLICE_LANDSCAPE` and `PLAN_PIPELINE_PLACEMENTS` for legal
   operation outputs, internal splits and groups of parallel cuts. Match
   the proposed placements back to the interval and source expressions.
   The planner's zero-cut delay map describes possible placements. The
   measured stage map establishes which registers already exist. Respect
   fixed placements, latency limits and `AUTO_PIPELINE.ADDED_LATENCY_BLOCKER`.
   [Placement candidates](SWEEP_DESIGN.md#landscape-segments-and-typed-candidates)
3. **Estimate each candidate.** Reuse the planner's calibrated component
   delays and `PREDICTED_STAGE_NS` for the eligible subtree. Include logic
   sharing the affected cycles outside it when estimating the whole path.
   Sum non-overlapping serial delays and propagate the latest arrival at
   each join. Check parallel paths and operands that must stay aligned.
   An apparent halfway point on one route can leave another route intact.
4. **Rank and explain.** Prefer a split predicted to meet the target
   with the fewest added cycles, then the lowest worst stage delay. If no
   candidate meets the goal, explain the remaining bottleneck. Show the
   source value to register, related values that need matching delay, and
   whether an existing automatic region can place the cut. A prediction
   is a reason to try a placement. The next synthesis measures its effect.
5. **Handle gaps explicitly.** If the backend gives only endpoints, the
   graph can identify candidate routes. Label inferred operations and
   estimates. Recommend a cut common to the plausible routes when possible.
   If they disagree, show the competing branches and the source location
   where they diverge. Opaque logic or a missing delay is unknown cost.
   Use existing evidence in `--comb` builds as well as ordinary sweeps.
   [Scoped measurements](SYN_DESIGN.md#measurements-and-estimates)

### Handle state and bypasses

Stateful logic can require a design change that the automatic planner cannot
make. A manual suggestion should identify the dependency and the behavior
the designer must preserve. In the Arty trial, the request could see both the
saved result and the current calculation. If the compiler confirms both
routes, it could suggest using the existing register.

```text
Suggested cut: feed the memory request from the saved result
  * Select: include/pypeline/riscv/fsm_core.py:270
  * Request: include/pypeline/riscv/fsm_core.py:284
  * The current result can bypass the register and reach the RAM enable.
  * Issue the request when the saved address and controls are valid.
```

Check both inputs of the selector and the saved value's driver. The timing
report shows one route. The other needs graph evidence. Distinguish a
possible connection from a transfer that occurs in a particular state.
For feedback, handshake and memory control paths, explain any necessary
protocol change or unresolved dependency. A cut that changes when state
updates needs the designer's review.

### Show existing register boundaries

The automatic execute trial illustrates when further pipelining has little
support from the reported path.

```text
Execute unit: 1 cycle
  Input --> Calculation --> [Result register] --> Output
  * Input registers: 0
  * Internal registers added by the compiler: 0
  * Output registers: 1

Slowest path: instruction memory output register to data memory enable
  * Two cells match the execute unit's name.
  * Neither identifies a step inside the calculation.
Where to look next:
  * Trace the memory enable before increasing the calculation's depth.
```

Two LUT6 cells and two nets matched the wrapper. No step matched its
`func_stream` child. The isolated calculation took 6.848 ns between test
registers. Keep that result in its own report since the top path does not
establish a connection to that calculation.

Use the timing parameters in `AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE`
for compiler I/O registers. Associate explicit `Reg[T]`s introduced by
`make_auto_pipeline_with_io_regs` with their region at elaboration.
Count each serial boundary once. The forward latency excludes protocol
stalls. [Boundary registers](pypeline_guide.md#boundary-registers-around-an-auto_pipelined-call)

## What the saved builds establish

A read-only script checked the retained clock-worst row in each of the 24
standard CPU estimates. It used the saved histories, indexes and nextpnr
logs directly. The CPU results table's hand-written block descriptions and
configuration diagrams were excluded. The following is a recipe for repeating
the check on this corpus, including the weaker matches.

1. Select the path with `clock_worst` in `query_scopes` for the clock. Build
   maps from each `hierarchy` to its `scope` and from each parent scope and
   emitted child label to **all** its instance `source` spans in the name index.
2. For Vivado, take the start and end cell names. For these nextpnr logs take
   the clock's posedge-to-posedge table, excluding cross-domain sections.
   Read the `clk-to-q` and `setup` rows and check the setup pin against the
   last `Sink`. All eight matched. The first and last `Net` rows used by the
   current Open Tools parser describe nets. In the pico-ice example the last
   net name contains loop iteration 9 and the setup cell contains iteration 0.
3. Split off the leaf cell, normalize the MAIN's emitted clock/hash suffix and
   compare the full parent hierarchy case-insensitively in these artifacts.
   Resolve the child in its parent scope. For each Vivado data-path CARRY4
   strip the pin first and apply the same lookup. Keep generated call sites.
4. The parent hierarchy matched **32 of 32 Arty endpoints** and **14 of 16
   pico-ice endpoints**. One pico-ice match was a MAIN and another had two
   call sites. The two misses had extra components such as `return_output.stream`
   and `12282.0.5_RAM`. All 70 Vivado CARRY4 steps across eight paths matched
   the subtraction at `rv32i.py:394`. These counts measure surviving hierarchy
   and source labels. They leave exact register ownership open.

For spot checks, the Vivado input signature prefix for `TRY_FSM_MEM_IN`
is `e2826d51271e4f2d`. The automatic trial retains `5a485b9a03aa382c`.
The pico-ice staged example uses Open Tools input manifest
`24d3826dc71e1eb0`. That history has a null input signature, so a prototype
needs to verify artifact identity separately.

## What the CPU search showed

The search for the fastest configuration of each CPU core
([its results](cpu_planning.md#goal-2s-result)) used these reports to choose where
registers go. They located each limit. What they lacked was the step from a path to a
decision.

**Built: the hint for a path no transfer takes.** A core can wait at a register and still
pass on the live value beside it. Static timing then counts a path that no instruction
takes, and a register stage added elsewhere never cuts it. The report now names the MUX
that picks between the two:

```text
possible path no transfer takes, at include/pypeline/riscv/fsm_core.py:271
  This picks between the register alu_result and the live value.
  The path enters by the select.
  If the design always waits a clock edge here, read the register instead.
  A register stage added elsewhere will not cut this path.
```

- It finds the path that had limited the fastest FSM configuration, on one of 404 late
  paths. Reading the registers there raised the clock.
- It can't tell whether the design waits. In a core without the register stage, it named
  three MUXes on 67 late paths that instructions do take.
- It says nothing about a path made only of valid and ready logic, which has no such MUX.
  That is most of the staged core's control.

**Still missing,** most useful first:

1. **Say when a change cut nothing.** This cost the most. A new register stage was wired
   so that one kind of instruction skipped it. The next report had the same launch
   register, the same capture register and nearly the same delay, which means the stage
   isn't on the path. Nothing said so. The search took the stage to be useless, and
   ran about 30 more builds on the faulty core. Comparing each report with the previous
   one in the output directory, or with a build the user names, is enough:

   ```text
   The worst path has the same endpoints as in the previous build (17.23 ns, was 17.19).
   No register was added or removed since then.
   ```

2. **Group late paths by register, slowest first, and say what cutting a group gains.** The
   text report lists them bit by bit, in the order of their names. At a goal nothing
   meets, which is the right one for finding the highest clock, every path is late: one
   report ran to 46,000 lines, and the second path in it was a 2.4 ns counter bit instead
   of the next limit. The search printed this summary with a script after every build, and
   chose each next step from it. It also shows when nothing stands out and a configuration
   is finished:

   ```text
   Late paths, by start and end register:
      8.62 ns  x225  fetched.instr -> IMEM address
      8.02 ns  x96   fetched.instr -> register file write enable
      7.69 ns or less: everything else
   Cutting both raises the estimate from 116 to at most 130 MHz.
   ```

   It is a limit, not a promise: Vivado's query returns each endpoint's slowest start
   only, so a second register behind the same endpoint can hide.

3. **Measure the highest clock with one option.** A search for the fastest configuration
   isn't after a goal, but a build needs one, and the estimate depends on it: Vivado and
   some other tools try less hard at a low goal. The same core came out 11% slower with a
   goal at its own estimate than with 1 GHz, which is what the compiler uses to time a
   function (`SYN.INF_MHZ`). An option such as `--fmax` would set that goal on every
   clock and leave the design's rates alone, since a device may count its cycles from
   them. It would also bring advice and late paths, which cover only paths that miss the
   goal. Without the option, the report should warn when its estimate is close to the goal.
4. **Point out logic that could move ahead of the launch register.** The first half of the
   path that limited the three-cycle cores decoded the instruction word again, inside the
   trap unit, although the word had been in its register since fetch. Decoding it before
   that register added no cycle, and raised the clock by 11%. The report showed the trap
   unit and LUTs named after a CSR, and the source had to be read to see what they did.
   The compiler can tell: every input of that logic comes from one register. Vivado's
   `all_fanin -flat -startpoints_only` on each cell of the path gives the exact point where
   other registers join, which cell names don't, because Vivado moves the cells.

   ```text
   The first 4.5 of 8.6 ns depend only on the register fetched (fsm_core.py:130).
   Compute decode_system(instr) before that register to take them off this path.
   ```

5. **Name the library's own cut points.** A designer chooses among the register stages a
   configuration offers, and the report names cells and source lines. A library could
   label its stages (`FETCH$end`, `EXE$end`) for the report to print along the path,
   without the compiler knowing about this CPU.
6. **Say what stopped a graph trace.** `graph_interval_unresolved` is the status of nearly
   every path in a CPU. The JSON names the register, memory or feedback that stopped the
   trace, and the text report doesn't.
7. **Mark names that come from placement.** Vivado moves logic across the hierarchy, so
   decode and ALU cells appear under the IMEM's name. Print the source's owner apart from
   the cell's, and say when they differ.
8. **Give nextpnr reports the same evidence.** They hold one path, and the hint never
   applies to it. With `--report FILE --detailed-timing-report`, which the build doesn't
   pass today, nextpnr also writes the delay to every register input, though not where
   each path starts. For the fastest pico-ice core that shows the limit after the ALU:

   ```text
     46.69 ns  x101  core.alu_result
     36.78 ns  x23   report.char
     36.58 ns  x125  map.resp
   ```

   Yosys can also name a register after one of its readers: the `decoded` register
   appeared as part of the memory check, which made a real path through the ALU look like
   one that crosses a register stage. The netlist has the register's own name too, and
   `DEVICE_MODELS.MAPPED_ENDPOINT_ALIASES` reads it for `AUTO_FSM`'s reports only.

## Share timing evidence with the compiler

Resolve each path once against the design that produced it. Give internal
timing passes and report writers access to the same instance matches, graph
boundaries, alternative origins and reasons for uncertainty. This lets an
improvement to flattened endpoint recovery benefit both. Keep the decision
to change a placement in the sweep. A report can suggest a manual change
that would require the designer to adjust an interface.

- Reuse the emitted names, instance labels and call sites behind
  `SYN.WRITE_NAME_INDEX_LOG`. Use the measured timing variant and preserve
  escaped names. Extend the walk in `SYN.PATH_CELLS_BY_MAIN` to retain the
  deepest confirmed ancestor and unmatched suffix. Preserve multiple origins
  when synthesis merges logic. [Name index](SYN_DESIGN.md#build-output-name_indexlog)
- Use `SWEEP.PATH_MAIN_ROLES` to distinguish endpoint owners from other
  MAINs along a path when available. Its through-path classification says
  nothing about clock domains. Keep the signal's clock identity separately.
  Treat `RANK_PATH_FUNC_CANDIDATES` substring matches as possible origins.
  A sweep fallback that implicates a whole MAIN cannot identify a register.
  [Imported helper attribution](issues_inventory.md#issue-389)
- Share the verified netlist alias lookup currently in
  `AUTO_FSM._mapped_endpoint_aliases` through a public backend helper.
  Retain the digest check and all candidate names. Let AUTO_FSM add its
  knowledge of states and writers. Use
  `AUTO_MULTI_CYCLE.AUTO_MULTI_CYCLE_GROUP_FOR_PATH_REPORT` for existing
  multi-cycle constraints, including its endpoint pin checks.
- Keep evidence collection independent of console settings. Exercise existing
  sweep choices when sharing the lookup. If better source matches would
  change automatic placement, evaluate those changes against the current
  planner before using them to drive decisions.

### Backend scope

Start with the built-in device models, Vivado and as much of Open Tools as
the reports support. Quartus is a bonus.

| Backend | Evidence to use first | Limits to make visible |
|---|---|---|
| Device models | Read the ordered `critical_path` arcs, pins, loads and delays from the existing `*_timing.json`. Use its port names and mapped netlist for flattened designs. | The current sky130 flow reports one timing group. Map it to a design clock only when unambiguous. An input port can start the path. |
| Vivado | Use ordered `path_elements` on detailed paths, clock groups, requirements, slack, endpoint pins and primitive types. | Compact queries can lack intermediate steps. Use the labeled data breakdown for logic and routing. |
| Open Tools | Extend `OPEN_TOOLS.PathReport` to keep nextpnr source, sink, net and delay rows in order alongside the existing first and last net names. Keep the tool clock and its alias. | Packed cell names can hide the register. Older tables may supply only part of the path. Distinguish clock paths from cross-domain sections. |
| Quartus | Start with `QUARTUS.PathReport` clock, slack and endpoint names. Retain raw node names alongside normalized names. | The current parser rejects differing launch and latch clocks. The resource set gives no path order. |

The device model's existing `*_timing.json` is an input to the common
report. Keep the new `.timing.json` at a distinct path. Read the same
structured evidence on fresh builds and cache hits.
[Device model timing](DEVICE_MODELS_DESIGN.md#2-how-it-works)

### Proposed SYN.py contract

Keep the existing synthesis entry points and the clock-worst
`ParsedTimingReport.path_reports` contract. Let backends supply optional
evidence independently on each path. Even one Vivado report mixes detailed
clock paths with compact endpoint queries. A tool-wide support flag loses that
distinction. [Current backend contract](SYN_DESIGN.md#3-the-backend-contract)

| Evidence | Where to obtain it | Handling gaps |
|---|---|---|
| Timing | Existing delay, group, period, requirement, slack and data delay | Keep tool values and mark derived values. Preserve raw requirement and cycle count for multi-cycle paths alongside per-cycle delay. |
| Endpoints | Raw cell, pin, port, net, cell type and available aliases on each side | Identify the kind explicitly. A net-only endpoint stays a net. Allow just one known side. |
| Ordered steps | Backend arcs or path table rows | Keep phase, resource, cell or net, edge, increment and arrival where present. Retain unordered resources independently. |
| Delay components | Tool breakdown or DEVICE_MODELS clock-to-Q, combinational and setup components | Preserve the backend's definitions. Missing components stay unknown. |
| Context | Query scope, coverage, tool, part, mode, signatures, log and relative evidence location | Distinguish unavailable, truncated, parse error and a successful empty query. |
| Attribution | Compiler-side instance, source span, register or region, matching method and alternatives | Record evidence per claim. A known pin can coexist with an unresolved source. |
| Function delays | Ordered steps linked to a specific instance | Keep unassigned delay and distinguish measured steps from graph estimates. |
| Suggested cuts | Source location, affected values, added cycles, predicted stage delays, constraints and assumptions | Label design changes needing manual review. Leave unknown costs unset. |

In this proposed JSON fragment the compact query gives a pin and no ordered
steps. The reader can distinguish this from a failed parse.

```json
{
  "schema_version": 1,
  "clock": "clk_100p0",
  "launch_clock": "clk_100p0",
  "capture_clock": "clk_100p0",
  "check": "setup",
  "scope": "failing",
  "slack_ns": -1.994,
  "capture": {
    "kind": "cell_pin",
    "cell_type": "RAMB36E1",
    "pin": "ENARDEN",
    "pin_role": "port_a_enable",
    "source_match": "ancestor",
    "call_site": {"file": "include/pypeline/riscv/fsm_core.py", "line": 293}
  },
  "steps": null,
  "unavailable": {"steps": "compact_query"}
}
```

- In `SYN.py`, share the optional field extraction with
  `SERIALIZE_PATH_REPORT`. Include currently omitted information such as
  Vivado cell types and DEVICE_MODELS input ports and timing components.
  Read optional attributes defensively. Keep zero distinct from unknown.
  Give new report fields their own schema version and tolerate older histories.
  Preserve tool-specific details under a backend key with a reference to the
  original report. A reader can ignore unfamiliar fields.
- Feed the diagnostic view from `TIMING_REPORT_PATHS` before `DISTINCT_PATHS`
  drops individual pins. Keep the sweep's grouped rows and ranking semantics.
  Enrich a detailed path from a compact row only on a verified match of the
  same run, clock, check and endpoint pins. Keep contradictory records visible.
  For Vivado, parse the labeled data breakdown directly. The compact parser
  assigns total data delay to `logic_delay`, so that field alone cannot
  establish a logic/routing split.
- Preserve available evidence when optional parsing fails. Include the reason
  and a relative link to the original log. Reject stale or ambiguous joins.
  Let the existing backend decide whether a base timing result is valid.

## Compiler integration

1. **Prototype against saved reports.** A temporary program outside the
   repository can exercise the source lookup and text layout. Check the
   Arty subtraction and RAM enable, the ambiguous pico-ice name, a device
   model's ordered arcs, an isolated measurement and a frequency-only result.
   Use a small design with repeated instances to verify call-site attribution.
   Open a console link in VS Code from a build launched outside the source
   directory, including a path with spaces.
   Move the useful logic into the compiler and retire the standalone program.
2. **Emit one report per synthesis result.** Put shared normalization and
   output in `SYN.py`. Cover whole designs through `RUN_MULTIMAIN_SYN` and
   route per-instance backend results through a common helper. Include delay
   measurements, coarse and mini-sweeps, as-written checks, AUTO_FSM and
   AUTO_MULTI_CYCLE jobs, and final implementation runs that return timing.
   Capture each result before it is reduced to a scalar or a sweep decision.
   A sweep history alone misses isolated jobs.
   [Kinds of synthesis runs](SYN_DESIGN.md#4-kinds-of-synthesis-runs)
3. **Keep the right context.** Bind each path to its clock, scope, input
   signature when available, and the actual timing parameters of that run.
   Use a distinct file stem per run, for example
   `vivado_86c02a02_e2826d51271e4f2d.timing.json` and its matching
   `.timing.log`. Disambiguate repeated attempts and jobs without a log name.
   Publish each file atomically and print each path as one block so parallel
   jobs cannot mix output. Mark reused reports as cached. A scalar cache
   lookup has no path to print.
4. **Connect the reports to the build.** Record report references with
   `SWEEP.RECORD_SYNTHESIS_OBSERVATION`. Select the final references through
   `RETAINED_OBSERVATION` and the MAIN verdicts before the timing failure
   exit. Label provisional results and characterizations. Preserve the
   original timing verdict, sweep choices and fast up-to-date check.
   [Sweep history](SWEEP_DESIGN.md#plan)
5. **Check the clock assignments.** Extend the existing Open Tools and
   Vivado multi-clock cases with a pass and a miss in one run, a renamed
   clock net, distinct clocks at equal frequency and a FIFO path. Use the
   two-goal case to verify per-instance depth. Check a missing clock result
   and a timed multi-cycle path. [Multi-clock coverage](pypeline_TESTS.md#multi-clock-coverage)
6. **Validate the suggestions.** Use a chain of two functions and a parallel
   branch to check the proposed cut, alignment and predicted delays. Build
   the proposed variant to see whether it divides the intended path. Check
   both the live and held memory request designs. The held-only version
   should receive no bypass hint. Verify that a wrapper match alone cannot
   trigger advice to deepen a calculation. Measure reporting time, output
   size and peak memory on a large build against the existing build, using
   the same synthesis inputs and cache state.
