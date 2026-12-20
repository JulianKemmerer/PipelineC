# Manual timing feedback planning

A designer who misses a clock target needs to know where a signal starts,
what it passes through, and where it has to arrive by the next clock edge.
The next decision is often whether to change the logic, put a register between
two operations, or adjust a pipeline that already exists.

The proposal is to explain the critical path **as part of each synthesis run
in `pypelinec`**. The first useful report should work with a single path.
The examples below use [saved CPU builds](cpu_planning.md#standard-compiler-estimates).
The compiler should need only the design and the synthesis results to produce
them. Command names, defaults and formats below are proposals.

## Table of Contents

- [What the user sees during a build](#what-the-user-sees-during-a-build)
- [Explain a single critical path](#explain-a-single-critical-path)
  - [Where to look in the source](#where-to-look-in-the-source)
  - [When synthesis has changed the names](#when-synthesis-has-changed-the-names)
- [Would another pipeline stage help?](#would-another-pipeline-stage-help)
  - [Show where the registers are](#show-where-the-registers-are)
  - [Show where the time went](#show-where-the-time-went)
  - [Use the circuit graph to check a proposed cut](#use-the-circuit-graph-to-check-a-proposed-cut)
  - [When a component estimate changes the next step](#when-a-component-estimate-changes-the-next-step)
- [What the saved builds establish](#what-the-saved-builds-establish)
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

The proposed choices are `misses` (default), `all` and `off`. They control the
extra path text. Both files are available in all three modes. `all` includes
isolated measurements. Label the artificial constraint used to characterize
a component so that it cannot be mistaken for a failed design goal.

Use a consistent field order, units, precision and source paths relative to
the design. Keep the steps in path order. Put run identifiers and raw tool
names in their own fields so that a plain diff of two logs or formatted JSON
files shows the design changes clearly.

## Explain a single critical path

The following examples use Vivado 2019.2 synthesis for xc7a100tcsg324-1
at 100 MHz and Open Tools for ICE40UP5K-SG48 at 12 MHz with seed 1.
Source lines refer to those builds. These are sketches of the proposed
output. The [artifact check](#what-the-saved-builds-establish) describes
which matches a script recovered.

### Where to look in the source

In the Arty FSM trial `TRY_FSM_MEM_IN`, the designer added a register to
the memory request. The timing report can show why it is worth checking
which value feeds the memory enable.

```text
The design missed 100 MHz on clk_100p0.

One clock cycle lasts 10.000 ns.
The signal arrived 1.994 ns late.

Where the signal starts
  A register holding bit 4 of decoded.opcode.
  The enclosing core is instantiated at multi_cycle.py:381.

What the signal passes through
  A subtraction at rv32i.py:394
      difference = left_ext - right_ext

Where the signal must arrive
  The enable input of the data memory at fsm_core.py:293.
  This input tells the memory whether to act on the clock edge.

Where to look next
  There is no register between the subtraction and the memory enable
  on this path. Check which result feeds the enable logic.
```

Use source names the designer wrote. When a generated instance is the
closest match, walk up to the nearest user call site. Link the exact instance,
definition, source span and original tool names in the log and JSON. Show a
source expression only when the matching build supplies it. The expression
above is abbreviated from the typed assignment.

Explain unfamiliar hardware terms at the point where they matter. The log
could expand the same path as follows.

```text
The starting register is a flip-flop (FDRE).
  Vivado names its clock pin decoded_reg[opcode][4]/C.
  The stored bit appears at the Q output after the clock edge.

The subtraction uses a chain of nine CARRY4 cells.
  Each cell passes carry information between bits of the arithmetic.

The destination is a block RAM (RAMB36E1).
  Vivado calls its port A enable pin ENARDEN.
  The memory instance is at multi_cycle.py:280.
```

Decode a pin using the backend, primitive and pin together. A memory address,
data input and enable can lead the designer to different code. Keep an
unrecognized pin's spelling. A tool that gives only frequency can still
report the target, achieved frequency and absence of endpoint information.

### When synthesis has changed the names

In the pico-ice staged build the packed cell's name includes a comparison
helper. The pin is identifiable even though the original register is uncertain.

```text
The design met 12 MHz on clk_12p0.
The tool estimated a maximum of 16.60 MHz.

The path starts in power_on_reset.
It ends at a clock enable (CEN).
  This input controls whether a register takes a new value.

The tool's cell name matches logic at soft_cmp.py:431.
The original register could not be identified.
```

Here a packed cell can inherit the name of one of its inputs. Keep the
evidence for the enable and for the source match separate. Include the
original tool clock and full pin name in the files.

## Would another pipeline stage help?

### Show where the registers are

Use the measured configuration, even if the sweep later selects another one.
Show a small diagram for the relevant data path. Explain what a register does
before showing the compiler's names for the stages. This example uses the
Arty FSM automatic execute trial.

```text
The execute unit takes one clock cycle to produce its result.

  Input  -->  Calculation  -->  [Result register]  -->  Output

The input goes straight into the calculation.
The compiler added no registers inside the calculation.
The result is stored on the next clock edge.

The slowest path starts at the instruction memory output register
and ends at the data memory enable.

Two logic cells on this path have names inside the execute unit.
Neither name identifies a step inside the calculation itself.
Check how the memory enable is generated before adding a stage
to the calculation.
```

The detailed evidence is two LUT6 cells and two nets under the pipeline
wrapper, with no reported step matching its `func_stream` child. The diagram
shows the forward data path. The timing path may follow control logic.
A match to the enclosing instance alone cannot tell us which register
would divide that path.

Use the measured region's actual depth and timing parameters, including
compiler I/O cuts as in `AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE`. Explicit
`Reg[T]`s in `make_auto_pipeline_with_io_regs` are separate state. Record their
association with the region at elaboration if needed. Count serial boundaries
once and identify constraints such as fixed depth. A forward latency says
how long the calculation takes. Transaction time can also depend on stalls
and other state. [Boundary registers](pypeline_guide.md#boundary-registers-around-an-auto_pipelined-call)

### Show where the time went

An ordered path can answer a more specific question than the name of the
slowest operation. In the Arty memory request example, the designer can see
how much logic and wiring still follow the carry chain.

```text
Time spent on the data path

  Before the first carry cell          3.116 ns
  Through the nine carry cells         1.584 ns
  From there to the memory enable      6.767 ns
                                      ---------
  Total                               11.467 ns

More than half the delay comes after the carry chain.
Check the logic that selects the result and enables the memory.
```

These intervals come from Vivado's arrival times. Subtract the arrival at
the launch clock pin from the arrival just before the first carry cell,
then take successive differences through the last carry output and the RAM
enable. Include the starting register's clock-to-output delay in the first
interval. Exclude clock distribution and capture setup from this breakdown.
The tool also gives 3.892 ns of logic and 7.575 ns of estimated routing.
Clock and setup terms explain why the reported lateness differs from
11.467 ns minus the 10 ns period.

The carry cells are only part of the subtraction's implementation. Label
the boundaries the report actually identifies. A region can appear several
times along a path. Show each contiguous span and leave uncertain steps
unassigned. Check the sum against the tool's data delay within its printed
precision. Omit numerical splits when the tool gives only endpoints or the
steps cannot be reconciled.

### Use the circuit graph to check a proposed cut

In this CPU trial, the memory request could select either the saved result
or the current calculation. The current value still had a path to the RAM
enable. A useful compiler hint, **if the graph confirms both connections**,
would look like this.

```text
The memory request can get its value two ways.

  Current result ---+--------------------> Select --> Memory request
                    |                        ^
                    +--> [Saved result] -----+

The upper route skips the register.
Check the choice of alu_result at fsm_core.py:270 and its use
in the memory request at fsm_core.py:284.
```

The saved timing path shows only one route. The compiler would need to
establish the other route from the circuit graph before giving this hint.

1. Match endpoints and intermediate cells to the measured design. Follow
   `Logic.wire_driven_by` backwards and `wire_drives` forwards across connected
   ports. Include mux selects, data, enables and other control dependencies.
2. Use `AUTO_PIPELINE.GET_PIPELINE_MAP`, register lifetimes and the actual
   state and memory boundaries to stop a same-cycle walk at registers.
   At a selector, inspect the other input separately to identify a saved
   version of the same value. Require evidence for both routes before drawing
   them. [Pipeline stages](AUTO_PIPELINE_DESIGN.md#3-pipeline-stages-and-register-lifetimes)
3. Distinguish a route in the compiler graph from a route observed in the
   mapped design. A connection can be optimized away or its selection can
   depend on protocol state. If several routes fit, show the common facts
   and where the ambiguity begins. Leave the choice of a legal change to
   the designer.

### When a component estimate changes the next step

Use an isolated measurement to answer a design question when the tool gives
too little detail to divide the path. For example, suppose a matching
combinational calculation takes longer by itself than one target cycle.
The following numbers are illustrative.

```text
Your clock allows 10 ns per cycle.
The calculation alone took about 12 ns between test registers.

The reported path crosses this calculation.
Try splitting the calculation internally. Adding another register
at its output would still leave that calculation in a single cycle.
```

Show this hint only for the same implementation and relevant input-to-output
span, with the test register overhead accounted for and a legal internal cut.
If an isolated block fits but the integrated path misses, use the graph to
locate operations sharing the cycle before and after the block. If the
compiler can show a long chain of such operations, point to the boundary
where the designer could separate them. A short isolated delay by itself
does not identify the cause of a miss.

Use component delays already collected by the ordinary sweep to estimate
the relative cost of operations on a candidate route. Sum compatible
non-overlapping spans in series. Follow the latest arrival at a join.
Keep estimates distinct from tool measurements. Never subtract a standalone
worst delay from the top's delay to infer the time outside a region. The
two paths may use different ports, registers or logic.

For instance, the automatic execute trial's isolated calculation took
6.848 ns between test registers. The top path only matched the enclosing
unit. Leave that number in the component report. Its 1 ns test constraint
and the planner's soft ceiling give the designer no reason to change the
execute depth. A `--comb` run honors fixed latencies and skips timing-driven
pipelining. Use whatever evidence exists for that run without launching
additional synthesis. [Scoped measurements](SYN_DESIGN.md#measurements-and-estimates)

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

For a general solution use the compiler's emitted identifiers and matching
timing variant, including escaped names. Reuse the hierarchy walk in
`SYN.PATH_CELLS_BY_MAIN` where applicable. Keep the deepest confirmed ancestor
and the unmatched suffix. A MAIN fallback for sweep ownership cannot establish
the source of a register. Preserve all origins of merged logic and distinguish
a generated source from the user's instantiation. If hierarchy disappears,
try explicit aliases or connectivity in a matching saved netlist. Stop at the
last supported fact. Never infer a source statement from a suggestive LUT
name, or order a set of resources alphabetically to reconstruct a path.
[Imported helper attribution](issues_inventory.md#issue-389)

## Proposed SYN.py contract

Keep the existing synthesis entry points and the clock-worst
`ParsedTimingReport.path_reports` contract. Let backends supply optional
evidence independently on each path. Even one Vivado report mixes detailed
clock paths with compact endpoint queries. A tool-wide support flag loses that
distinction. [Current backend contract](SYN_DESIGN.md#3-the-backend-contract)

| Evidence | Where to obtain it | Handling gaps |
|---|---|---|
| Timing | Existing delay, group, period, requirement, slack and data delay | Keep tool values and mark derived values. Preserve raw requirement and cycle count for multi-cycle paths alongside per-cycle delay. |
| Endpoints | Raw cell, pin, port, net, cell type and available aliases on each side | Identify the kind explicitly. A net-only endpoint stays a net. Allow just one known side. |
| Ordered steps | Vivado `path_elements`, optional nextpnr table rows | Keep phase, resource, cell or net, edge, increment and arrival where present. Retain unordered resources independently. |
| Delay components | Tool breakdown or DEVICE_MODELS clock-to-Q, combinational and setup components | Preserve the backend's definitions. Missing components stay unknown. |
| Context | Query scope, coverage, tool, part, mode, signatures, log and relative evidence location | Distinguish unavailable, truncated, parse error and a successful empty query. |
| Attribution | Compiler-side instance, source span, register or region, matching method and alternatives | Record evidence per claim. A known pin can coexist with an unresolved source. |

In this proposed JSON fragment the compact query gives a pin and no ordered
steps. The reader can distinguish this from a failed parse.

```json
{
  "schema_version": 1,
  "clock": "clk_100p0",
  "scope": "failing",
  "slack_ns": -1.994,
  "capture": {
    "kind": "cell_pin",
    "cell_type": "RAMB36E1",
    "pin": "ENARDEN",
    "pin_role": "port_a_enable",
    "source_match": "ancestor",
    "call_site": "fsm_core.py:293"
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
- In `OPEN_TOOLS.PathReport`, optionally retain the ordered table and actual
  cell pins alongside the current net fields. Preserve the tool clock and the
  compiler clock alias. Accept older layouts with partial evidence. A PyRTL
  result with only Fmax can still show frequency and derived period.
- Preserve available evidence when optional parsing fails. Include the reason
  and a relative link to the original log. Reject stale or ambiguous joins.
  Let the existing backend decide whether a base timing result is valid.

## Compiler integration

1. **Prototype against saved reports.** A temporary program outside the
   repository can exercise the source lookup and text layout. Check the
   Arty carry span and RAM enable, the ambiguous pico-ice name, an isolated
   measurement and a frequency-only result. Use a small design with repeated
   instances to check that the output also works outside the CPU examples.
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
5. **Add design guidance where the evidence supports it.** Start with pin
   explanations and known register boundaries. Check the graph inference
   on both the live and held memory request designs. The held-only version
   should receive no bypass hint. Verify that a wrapper match alone cannot
   trigger advice to deepen a calculation. Measure reporting time, output
   size and peak memory on a large build against the existing build, using
   the same synthesis inputs and cache state.
